"""
dem.py
======
国土地理院 DEM PNG タイルの**1 点の標高取得**・ディスクキャッシュ I/O・
淡色地図タイル取得を担う。

  - HTTP セッション / プロキシ管理
  - GSI DEM PNG タイル取得（優先順位降下）と標高デコード
  - 淡色地図タイル取得（レポート添付の経路地図用）
  - タイル座標変換（順変換）・タイルキャッシュの読み書き（原子的）

⚠️ **「1px が何 m か／何点で刻むか」はここに無い**＝純粋な層
（[core/terrain_grid.py](terrain_grid.py)）へ独立させた（I-069）。
⚠️ **面での事前取得はここに無い**＝[core/dem_prefetch.py](dem_prefetch.py)
（B-141）。**キャッシュの棚卸し・カバレッジ表示・削除もここに無い**＝
[core/dem_cache.py](dem_cache.py)（3.3 ステージ4a）。切り口はどちらも*関心事*＝
「いま要る 1 点」（ここ）と「すでに在るものの管理／これから要る面」は寿命が
違う。

ネットワーク（requests）・PIL・numpy への依存はここに閉じ込める。ロギングだけは
アプリ共通の logger（config.py）を借りる（config → dem の一方向依存・逆流なし）。
"""

import enum
import hashlib
import io
import math
import os
import queue
import threading
import time
import urllib.request
from typing import NamedTuple, Protocol
from datetime import date

__lazy_modules__ = ["requests", "requests.adapters"]  # 起動の経路で読まない（I-232＝3.15 の遅延 import・初めて使うときに読む）

import numpy as np
import requests
from PIL import Image
from requests.adapters import HTTPAdapter

from core import dem_sources
from core import terrain_grid
from core import tile_sources
from core import version
from core.assumptions import GUARD, Assumption
from core.config import logger, shared_cache_base_dir

#: 式（標高の復号）の前提（I-239・器と 3 値の意味は `core/assumptions.py`）。
ASSUMPTIONS: tuple[Assumption, ...] = (
    Assumption("network_failure_yields_no_value", "通信の失敗で取れなかった標本は値を出さない（`nan`＝海抜 0 m と混ぜない）",
               GUARD, ("get_elevation", "network_failed"),
               "tests/test_dem.py::TestFailedTileNegativeCache"
               "::test_unexpected_exception_returns_nan_and_sets_network_failed"),
    Assumption("zero_is_told_apart_from_sea_level",
               "404（海上・日本域外）と無効画素の標本は `0.0` を返すが、標本ごとの `ElevStatus` で海抜 0 m の"
               "値と見分ける（判定での扱いは `verdict.ASSUMPTIONS`＝I-247）",
               GUARD, ("ElevStatus", "last_elevation_status"),
               "tests/test_dem.py::TestElevationStatus::test_status_follows_the_invariant"),
    Assumption("bilinear_stays_in_one_layer",
               "双線形の 4 近傍は、点を含む画素と同じ層からだけ取る（欠けた近傍は重みから外し、別の層で埋めない）",
               GUARD, ("_bilinear_in_layer",),
               "tests/test_dem_bilinear.py::TestBilinearRead"
               "::test_a_missing_neighbour_tile_is_not_filled_from_another_layer"),
)

# ============================================================
# DEM タイルキャッシュのルートディレクトリ
#   基準は config.shared_cache_base_dir()（ポータブル＝exe／スクリプトの位置、
#   非ポータブル＝%LOCALAPPDATA%\RadioSim＝Pro 3.9 と共有）で cwd に依存しない（B-014）。
#   テストは dem.CACHE_DIR を monkeypatch して一時ディレクトリへ差し替える。
# ============================================================
CACHE_DIR = os.path.join(shared_cache_base_dir(), "terrain_cache")

# ============================================================
# DEM タイルクライアント
# ============================================================

# 利用する DEM レイヤーの優先順位リスト（高精度順）
# (layer_id, zoom)
#   layer_id は国土地理院タイルの正式 ID（末尾 _png が必須）
#   参照: https://maps.gsi.go.jp/development/ichiran.html
#
#   dem5a_png : 5m メッシュ（航空レーザ測量）  zoom=15  最優先
#   dem5b_png : 5m メッシュ（写真測量）        zoom=15  dem5a_png より広域
#   dem_png   : 10m メッシュ（基盤地図情報）   zoom=14  全国カバー
#
# ※ dem1a_png（1m）はカバレッジが限定的で取得失敗が頻発するため除外
#
# 🔑 **単一ソースの正典は [core/dem_sources.py](dem_sources.py) の
# `GSI_DEM`**（3.3 ステージ4c＝DEM ソースの宣言ファイル）＝ここはその写し。
DEM_LAYERS: list[tuple[str, int]] = list(dem_sources.GSI_DEM.layers)
# ⚠️ **この層構成から導かれる「1px が何 m か」と「何点で刻むか」は
# [core/terrain_grid.py](terrain_grid.py)** ＝純粋な層として独立させてある
# （設定層がネットワーク依存なしに引けるようにするため・I-069）。
#
# ==============================================================================
# 📜 **標高ソースを増やす前に固定する規則**（3.3 ステージ4b・国土地理院以外の
# ソースを [core/dem_sources.py](dem_sources.py)（ステージ4c）へ足す前の設計拘束）
# ==============================================================================
# 🔑 **「1 回の計算で標高ソースを混ぜない」**＝1 本の経路の標高取得（`get_elevation`
# の 1 回の呼び出し列＝`DEM_LAYERS` の降下）の中で、**基準面（datum・ジオイド）の
# 違う複数ソースを使い分けてはならない**。
#
# なぜか＝現行の 5a→5b→10m の降下は「点ごとに」フォールバックするので、基準面が
# 揃っている（同じ国土地理院）うちは実害が無いが、**基準面の違う外部ソースが
# 混ざると 1 本の経路の中で標高の基準がすり替わる**。この製品は地形の**相対形状**
# で判定する（回折損の計算は経路上の高低差を見る）ので、経路全体で一様なオフセット
# なら実害は小さいが、**点ごとに基準がすり替わる混在は直接効く**（山の裏に回り込んだ
# ように見えたり、その逆が起きたりする＝地形のシルエットそのものが歪む）。
#
# ⚠️ **この規則が禁じるのは「標高ソースのすり替え」であって「レイヤの重ね合わせ」
# ではない**（2026-09-06 の検討で書き分けた）。禁じているのは**1 本の経路の中で
# 標高の基準がすり替わること**であって、**同じ基準の地表面の上に別の量を積むこと**
# ではない。例＝入力の忠実度のために建物・樹冠・clutter を DEM へ焼き込まず**別
# レイヤで保持する**のは「重ねる」であって「混ぜる」ではないので、この規則の対象外
# （このどちらも 3.3 時点では未実装＝標高ソースは国土地理院のみ、レイヤ合成もまだ
# 無い。ここは 4c 以降の実装が従うべき拘束を先に書いただけ）。
#
# 実装への指示＝将来 `DEM_LAYERS` 相当の構成を複数プロバイダへ拡張するときは、
# **1 回の `get_elevation` 呼び出し列（＝1 経路の標高取得）の中では単一ソースの
# レイヤ群のみを降下する**（プロバイダをまたいだ降下フォールバックをしない）。

_MAX_PREFETCH_WORKERS: int = 8

# ディスクキャッシュのタイルを読むときの粘り（B-123）。
# `os.replace` が走っている一瞬だけ Windows は置換先を開かせないので、
# そこで諦めるとその点が 0.0 に化ける。置換は数ミリ秒で終わる。
_TILE_READ_ATTEMPTS: int = 3
_TILE_READ_RETRY_S: float = 0.01

# 背景地図（レポート添付の経路オーバーレイ地図 = report_map.py が使用）。
# DEM レイヤーと違いズームが可変なので、キャッシュパスにズームを含めて
# 異なるズームの同一 (x, y) が衝突しないようにする（DEM は層ごとズーム固定）。
BASEMAP_LAYER:  str = "pale"
BASEMAP_SUBDIR: str = "basemap_pale"

#: `"pale"` 以外の背景地図ソース（B-248）のキャッシュ置き場＝
#: `CACHE_DIR/BASEMAP_EXTRA_SUBDIR/<source_id>/`。既存の `BASEMAP_SUBDIR`
#: （`"pale"` 専用）とは別の名前空間なので、両方を合わせて数える／消す側
#: （`dem_cache.get_basemap_cache_stats`／`delete_all_tile_cache`）はこの
#: 定数を読むこと。
BASEMAP_EXTRA_SUBDIR: str = "basemap"

# 組み込み背景地図の URL テンプレート（B-248）。⚠️ **表示名・出典表記は
# `report/map_graphics.py` の `ATTR_KEYS` が i18n 越しに持つ**
# （言語追従が要る）ので、ここは URL 解決専用＝重複はこの非対称のため意図的
# （`core/tile_sources.py` の docstring と同じ理由）。
_BASEMAP_BUILTIN_URLS: dict[str, str] = {
    "pale":  "https://cyberjapandata.gsi.go.jp/xyz/pale/{z}/{x}/{y}.png",
    "photo": "https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/{z}/{x}/{y}.jpg",
}

#: 組み込み背景地図（`pale`/`photo`）の最大ズーム（B-279）。地図ウィンドウの
#: 組み込みレイヤと同じ値。
_BASEMAP_BUILTIN_MAX_ZOOM: int = 18

#: `source_id` は "pale" 予約（既存キャッシュ `basemap_pale/` を動かさない）。
_RESERVED_BASEMAP_CACHE_SOURCE_ID = "pale"


class _UrlSource(Protocol):
    """`_fetch_tile` が読む面（`url_template`/`source_id`）だけの構造的型。

    `dem_sources.DemSourceSpec` はこの 2 属性を持つのでそのまま適合する。
    `_BasemapSourceRef` はフル spec を組み立てずに済ませるための軽量実装
    （B-248 実装方針 ③）。⚠️ **読み取り専用の `@property` で宣言する**＝
    フィールドのまま書くと pyright が「書き込み可能なプロトコル」と見なし、
    frozen dataclass（`DemSourceSpec`）も NamedTuple（`_BasemapSourceRef`）も
    互換と判定しない（値を書き換えられない点は両者とも同じなのに）。
    """
    @property
    def url_template(self) -> str: ...
    @property
    def source_id(self) -> str: ...


class _BasemapSourceRef(NamedTuple):
    """`_UrlSource` の軽量実装（`dem_sources.DemSourceSpec` 互換の使い捨て）。

    ⚠️ **使う側が要る項目は宣言から落とさない**（B-279＝`max_zoom` を持たせず、
    帳票が宣言の上限を超えるズームを要求して地図が消えた）。
    """
    url_template: str
    source_id: str
    max_zoom: int = _BASEMAP_BUILTIN_MAX_ZOOM


def _resolve_basemap_source(source_id: str) -> "_BasemapSourceRef":
    """背景地図の `source_id` → `(url_template, cache_key, max_zoom)`。

    組み込み（`pale`/`photo`）→ 利用者の宣言ソース（`tile_sources.all_sources()`）
    の順に探し、未知の `source_id`（宣言を消した後など）は `"pale"` へ
    フォールバックする。
    """
    builtin_url = _BASEMAP_BUILTIN_URLS.get(source_id)
    if builtin_url is not None:
        return _BasemapSourceRef(builtin_url, source_id)
    for spec in tile_sources.all_sources():
        if spec.source_id == source_id:
            return _BasemapSourceRef(spec.url, spec.source_id, spec.max_zoom)
    return _BasemapSourceRef(
        _BASEMAP_BUILTIN_URLS[_RESERVED_BASEMAP_CACHE_SOURCE_ID],
        _RESERVED_BASEMAP_CACHE_SOURCE_ID,
    )


def basemap_max_zoom(source_id: str) -> int:
    """背景地図ソースが提供する最大ズーム（B-279＝帳票のズーム上限に使う）。

    解決の順とフォールバックは `_resolve_basemap_source` と同じ。
    """
    return _resolve_basemap_source(source_id).max_zoom

# ============================================================
# HTTP セッション管理
# ============================================================
_proxy_url: str = ""
_http_session: "requests.Session | None" = None
_session_lock = threading.Lock()
_POOL_MAXSIZE: int = 32   # 接続の置き場（ホストごと・B-395）＝既定の 10 は同時の本数（地形 8＋先取り 8＋画面のタイル 6 ほど＋更新 1）に足りず、あふれた接続を捨てて警告していた


def set_proxy(url: str) -> None:
    """プロキシURLを設定してセッションをリセットする。空文字はOSのプロキシ設定を使う。"""
    global _proxy_url, _http_session
    _proxy_url = url.strip()
    with _session_lock:
        if _http_session is not None:
            _http_session.close()
        _http_session = None
    with _cache_lock:
        _failed_tiles.clear()
    logger.info("Proxy configured: %r", _proxy_url or "(system)")


def _trust_os_certificates() -> None:
    """初めての通信の直前に truststore を入れる（社内のプロキシの証明書を OS のストアで信じる）。
    起動では入れない（I-232＝注入が `urllib3`・`requests` を読み WMI へ問う＝約 0.13 秒）。"""
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:                                    # 無くても動く（OS の既定で信じる）
        pass


def _get_session() -> "requests.Session":
    global _http_session
    with _session_lock:
        if _http_session is None:
            _trust_os_certificates()
            s = requests.Session()
            for scheme in ("https://", "http://"): s.mount(scheme, HTTPAdapter(pool_maxsize=_POOL_MAXSIZE))
            s.headers.update({"User-Agent": version.USER_AGENT})
            s.proxies = {"http": _proxy_url, "https": _proxy_url} if _proxy_url else urllib.request.getproxies() or {}
            _http_session = s
        return _http_session


def http_session() -> "requests.Session":
    """アプリの**プロキシ設定と `USER_AGENT` に従う**共有セッション（公開の入口）。

    DEM 以外の問い合わせ（更新の確認＝I-178）もここを通す＝設定 > プロキシ設定 が
    効く通信を 1 本にする（別に `requests.get` を書くと、プロキシが要る職場でだけ
    黙って届かない）。
    """
    return _get_session()


# キャッシュキーは (layer_id, xtile, ytile) の 3 要素
# _cache_lock は _tile_cache と _failed_tiles の両方を保護する。
# ロック保持中にネットワーク取得を行ってはいけない（並列化が無効になる）。
# ガード: tests/test_dem.py::TestGetElevation
#         ::test_network_fetch_runs_without_holding_the_cache_lock
_tile_cache: dict[tuple, np.ndarray] = {}
_cache_lock = threading.Lock()

# メモリの写しを無効化した回数（B-286）。_cache_lock で保護する。
#   無効化の口（`_fetch_tile` の置き換え・`dem_cache` の範囲削除／全削除）は
#   ロックの中でこれを 1 つ進める。`get_elevation` はキャッシュを見たときの値を
#   覚えておき、載せる時点で変わっていたら**載せない**＝無効化より前に読んだ
#   古い配列が、無効化より後にメモリへ戻って居座らない。
#   上の層の写し（`simulation._terrain_cache`）も同じ値で古さを判定する（B-288）。
# ガード: tests/test_dem.py::TestPrefetchTilesGenericSource
#         ::test_stale_read_racing_a_force_refetch_does_not_win
#         tests/test_simulation.py::TestFetchElevationsCached
#         ::test_force_refetch_reaches_the_next_calculation
_cache_epoch = 0

# 恒久的に存在しないタイル（HTTP 404）のセット。再リクエスト防止のための
# 負キャッシュ。_cache_lock で保護する。
#   ★ここに入れてよいのは「取得しても永久に無い」タイルだけ（日本域外・海上で
#     GSI が 404 を返すもの）。タイムアウト・接続エラー・5xx/429 のような
#     "一時失敗" を入れてはならない（回復後もそのタイルを無視し続け、標高が
#     0.0 や粗レイヤ値に化けたまま黙って誤るため = B-010）。登録は _fetch_tile が
#     HTTP ステータスを見て 404 のときだけ行う（唯一ステータスを知る場所）。
# ガード: tests/test_dem.py::TestFailedTileNegativeCache
_failed_tiles: set[tuple] = set()

# タイルの「読める/壊れている」検証結果のメモ（B-143）。
# キー=キャッシュパス、値=((mtime_ns, size), 読めたか)。_cache_lock で保護する。
#
# 存在だけ見る走査（dem_cache._scan_cached_positions）は速いが、壊れたタイルを取得済み
# として扱う（B-143）。かといって走査のたびに毎回 Image.open で検証すると
# 対話 UI（パン/ズームのたび）に対して重すぎる（2026-08-29 実測: 536 枚で
# +169ms・1 万枚で約 3.2 秒）。⇒ 検証結果を (mtime_ns, size) 付きで憶えておき、
# stat が前回と一致する限り再検証しない。ファイルは書くときだけ変わる
# （タイルは URL=内容で不変・上書きは壊れタイルの置換のみ）ので、通常運用は
# 「一度読めば以後はほぼ existence-only 相当」に落ち着く。
# ガード: tests/test_dem.py::TestScanCachedPositions::test_broken_tile_excluded
_tile_validity_memo: dict[str, tuple[tuple[int, int], bool]] = {}


def _is_tile_readable_memoized(cache_path: str, st: "os.stat_result") -> bool:
    """`cache_path` が読めるかを (mtime_ns, size) 付きメモで判定する（B-143）。

    stat が前回検証時と変わっていなければメモの結果をそのまま返す＝
    Image.open による復号（重い）を省く。変わっていた（新規/上書き）ときだけ
    実際に読んで検証し、メモを更新する。
    """
    key = (st.st_mtime_ns, st.st_size)
    with _cache_lock:
        cached = _tile_validity_memo.get(cache_path)
    if cached is not None and cached[0] == key:
        return cached[1]
    valid = _read_cached_tile(cache_path) is not None
    with _cache_lock:
        _tile_validity_memo[cache_path] = (key, valid)
    return valid


# ------------------------------------------------------------
# 「取れなかった」を知らせる口（B-025 ②③・当初は戻り値を変えずに知らせていたが
# 3.2 で `get_elevation` の戻り値そのものが `nan` を返せるようになった＝③参照）
# ------------------------------------------------------------
# `get_elevation` は通信の失敗が絡む「取れなかった」を `nan` で返す（3.2）。
# 呼び出し側が「取れなかった」ことに気づけないと、Proxy 未設定の環境で**平坦な
# 地形を正しい顔で配り続ける**。戻り値（`nan` かどうか）だけでも判別できるが、
# **直前の呼び出しが通信の失敗で終わったか**をスレッドローカルにも置いておく
# （B-025 ②の打ち切り判定・③の `nan` 分岐が両方ここを読む＝二重に持たない）。
#
# なぜスレッドローカルか：標高取得は 1 点 1 スレッドで並列に走る（simulation の
# ワーカー）ので、モジュール変数だと隣の点の結果を読む。呼ぶ側は自分のスレッドで
# `get_elevation` → `network_failed()` と続けて読むだけでよい。
#
# ⚠️ **記録するのは通信の失敗だけ**（タイムアウト・接続エラー・5xx/429）。
# **404 は含めない**＝あれは「そこに標高データが永久に無い」＝海上・日本域外で
# 正常に起きることで、通信は成功している。ここを混ぜると**海の上を通る経路が
# 「ネットワーク異常」として打ち切られる**（B-010 で負キャッシュに一時失敗を
# 混ぜたのと鏡像の誤り）。
#
# 🔑 **不変条件**（3.2）＝`get_elevation()` が `nan` を返す ⟺ 直後の
# `network_failed()` が真。どちらか一方だけを直す変更をしないこと。
_network_trouble = threading.local()


def network_failed() -> bool:
    """**このスレッドの直前の `get_elevation`** が通信の失敗で終わったか。

    3.2 以降はこれと同じ答えを `math.isnan(get_elevation(...))` でも得られる
    （不変条件＝上のコメント）。既存の打ち切りロジック（B-025 ②）は
    こちらを読み続ける。
    """
    return bool(getattr(_network_trouble, "flag", False))


# 🔑 **直前の `get_elevation` が値を返したタイル**（B-213）＝出所刻印「取得日」の
# 根拠。`network_failed()` と同じくスレッドローカルで、呼ぶ側は自分のスレッドで
# `get_elevation` → `last_source_tile()` と続けて読む。
# ⚠️ **保存時に座標からタイルを引き直さない**＝一時失敗は負キャッシュしない
# （B-010）ので、先の標本が 10m で計算されても、後の標本で 5m が取れていると
# 引き直しは 5m を答える（3.3 ステージ4e の初版で実際に起きた）。
_source_tile = threading.local()


# 🔑 **直前の `get_elevation` で、通信が相手の答え（200 か 404）を得たか**（B-370 ②）。
# 打ち切り（`simulation.fetch_elevations`）が「外へ出られている」証拠に数えるのは
# これだけ＝キャッシュ（メモリ・ディスク）から読めた値は数えない。数えると、片端の
# 地形がキャッシュ済みの経路をオフラインで計算したとき、読めた標本が失敗の連続を
# 断ち切り続けて打ち切りが働かない。
# ⚠️ 先の層が通信に失敗し、後の層をキャッシュから読めた標本は**立たない**＝値は
# 正しいが、外へ出られている証拠ではない。記録は `_fetch_tile` が 200／404 を
# 受けたときだけ、消すのは `get_elevation` の入口だけ（取得・キャッシュの挙動は変えない）。
_network_answer = threading.local()


def network_answered() -> bool:
    """**このスレッドの直前の `get_elevation`** で、通信が 200 か 404 の答えを得たか。"""
    return bool(getattr(_network_answer, "flag", False))


class ElevStatus(enum.IntEnum):
    """標本 1 点の標高が**どう決まったか**（I-247・4.0 ステージ4）。

    `get_elevation` の戻り値は `0.0` で 3 つの事情を同じ顔にする（海抜 0 m の正当な値を
    含む）＝戻り値の意味は変えず、事情はこちらで持つ。判定へ渡すのは 4.0 ステージ6。
    🔑 **不変条件**＝`FETCH_FAILED` ⟺ 戻り値が `nan` ⟺ `network_failed()`。
    `NO_TILE`／`INVALID_PIXEL` ⟺ 戻り値が `0.0`。`VALUE` ⟺ それ以外。
    ⚠️ **`INVALID_PIXEL` は「陸の欠損」と言い切れない**＝国土地理院の無効値の画素は
    海岸のタイルの海の部分にも使われる（`_decode_gsi_dem`）。有効な画素の値がちょうど
    `0.0` の点もここに入る（`elev != 0.0` で次の層へ降りる規則のまま）。
    ⚠️ 値は CSV へ出さない（`elev_source` は変えない＝変更規約 2）＝内部と判定にだけ使う。
    """
    VALUE = 0          # どこかの層で有効な画素が取れた
    NO_TILE = 1        # (a) 全層でタイルが無い（404＝海上・日本域外）・通信の失敗なし
    INVALID_PIXEL = 2  # (b) どこかの層でタイルは取れたが、取れた層の画素がすべて無効値
    FETCH_FAILED = 3   # 通信の失敗・想定外の例外（戻り値は `nan`）


# 🔑 **直前の `get_elevation` の `ElevStatus`**（I-247）＝`network_failed()` と同じ口。
_elev_status = threading.local()


def last_elevation_status() -> ElevStatus:
    """**このスレッドの直前の `get_elevation`** の標本の事情（`ElevStatus`）。

    まだ 1 度も呼んでいないスレッドでは `FETCH_FAILED`（安全側＝値が無い）。
    """
    return getattr(_elev_status, "value", ElevStatus.FETCH_FAILED)


def last_source_tile() -> "tuple | None":
    """**このスレッドの直前の `get_elevation`** が標高を返したタイルのキー
    `(layer_id, xtile, ytile)`。値を返さなかった（`nan`/`0.0`）なら None。"""
    return getattr(_source_tile, "key", None)


# 🔑 **式の本体は `terrain_grid`**（B-150 で移した）＝*どの画素を読むか*は「格子の
# 事実」の側で、標本の置き方（`path_sample_fractions`）が同じ式を要る。ここは
# **別名**＝写しではないので、片方だけ動くことがない。タイル選択（`_tile_coords`）と
# レポート地図（`report_map.py`）の経路端点ピクセル投影は従来どおりこの名前を引く。
lonlat_to_pixel = terrain_grid.lonlat_to_pixel


def _tile_coords(lat: float, lon: float, zoom: int) -> tuple[int, int, int, int]:
    """緯度・経度・ズームレベルからタイル座標とタイル内ピクセル座標を返す。"""
    n       = 2.0 ** zoom
    wx, wy  = lonlat_to_pixel(lat, lon, zoom)
    xtile_f = wx / 256.0
    ytile_f = wy / 256.0
    xtile = min(int(xtile_f), int(n) - 1)
    ytile = min(int(ytile_f), int(n) - 1)
    px    = min(255, max(0, int((xtile_f - xtile) * 256)))
    py    = min(255, max(0, int((ytile_f - ytile) * 256)))
    return xtile, ytile, px, py


#: 外部 DEM ソース（3.4 ステージ1・I-147）のキャッシュ置き場＝
#: `CACHE_DIR/DEM_EXTERNAL_SUBDIR/<source_id>/<定義のハッシュ>/<layer_id>/`。
#: **B-274**＝以前は `source_id` を `CACHE_DIR` 直下にそのまま使っており、
#: 利用者が組み込みの置き場と同じ名前（`dem5a_png`／`dem5b_png`／`dem_png`）を
#: `source_id` に選ぶと、その削除が国土地理院のキャッシュまで巻き込んでいた。
#: 専用の名前空間の下へ分離すれば衝突は原理的に起きない（`BASEMAP_EXTRA_SUBDIR`
#: ＝B-248 で背景地図の外部ソースに使った形と同じ設計）。⚠️ **既存の外部ソースの
#: キャッシュは置き場が変わる**＝移行しないので取り直しになる。宣言 DEM ソースは
#: 3.4 から配布しているので、3.5 以前の旧置き場を持つ利用者はいる＝旧置き場は
#: 読まないが、**消す側の対象には含める**（B-278＝`_legacy_source_root`）。
DEM_EXTERNAL_SUBDIR: str = "external"


def _legacy_source_root(src: "dem_sources.DemSourceSpec") -> str | None:
    """3.5 以前の外部ソースの置き場（`CACHE_DIR/<source_id>/`）。無ければ None。

    B-278＝B-274 で置き場を `DEM_EXTERNAL_SUBDIR` の下へ移したあと、旧置き場は
    読まれないまま残り、ソース単位の削除からも外れて容量だけを占めていた。
    ⚠️ **`source_id` が組み込みの置き場の名前と同じなら None**＝旧置き場は
    組み込みのタイルと混ざっており、消すと B-274 そのものを再発させる。
    """
    if src.source_id == dem_sources.GSI_DEM.source_id:
        return None
    builtin_dirs = {layer_id for layer_id, _z in dem_sources.GSI_DEM.layers}
    builtin_dirs |= {BASEMAP_SUBDIR, BASEMAP_EXTRA_SUBDIR, DEM_EXTERNAL_SUBDIR}
    if src.source_id in builtin_dirs:
        return None
    return os.path.join(CACHE_DIR, src.source_id)


def source_layer_dir(src: "dem_sources.DemSourceSpec", layer_id: str) -> str:
    """レイヤ 1 つぶんのディスクキャッシュの根（3.4 ステージ1＝ソースごとに分離）。

    🔑 **国土地理院は現状の場所のまま**（`CACHE_DIR/<layer_id>/`）＝既存の
    キャッシュを移さない（I-147 完了条件①）。それ以外のソースは
    `CACHE_DIR/DEM_EXTERNAL_SUBDIR/<source_id>/<定義のハッシュ>/<layer_id>/`
    へ分ける（B-274）＝利用者の宣言した `source_id`／`layer_id` が国土地理院の
    置き場（`dem5a_png` 等）や他ソースと衝突してもファイルが混ざらない。
    **定義のハッシュ**（B-236）＝`source_id` は同じまま `dem_sources.toml` の
    URL・デコード方式・無効値だけ書き換えても、旧タイルを新しい解釈で読み直さ
    ないための自動無効化（旧ディレクトリは残るが二度と読まれない）。
    `core/dem_cache.py` のカバレッジ走査もここを通る。
    """
    if src.source_id == dem_sources.GSI_DEM.source_id:
        return os.path.join(CACHE_DIR, layer_id)
    return os.path.join(
        CACHE_DIR, DEM_EXTERNAL_SUBDIR, src.source_id,
        dem_sources.definition_fingerprint(src), layer_id,
    )


def source_delete_roots(src: "dem_sources.DemSourceSpec") -> list[str]:
    """そのソースのタイルを**消す**ときに掃くディレクトリ（B-268）。

    ⚠️ **`source_layer_dir` の列挙では足りない**＝外部ソースの置き場は
    `CACHE_DIR/DEM_EXTERNAL_SUBDIR/<source_id>/<定義のハッシュ>/<layer_id>/`
    で、ハッシュは宣言を書き換えるたびに変わる。**読むときは今のハッシュだけが
    正しい**（B-236 の自動無効化）が、**消すときに今のハッシュだけを見ると、
    書き換える前のタイルが永久に残る**（画面からは選べないので利用者は消せない）。
    ⇒ **外部ソースは `DEM_EXTERNAL_SUBDIR/<source_id>` 直下を丸ごと**返す
    （B-274＝この名前空間の下は国土地理院・他ソースと衝突しないので、丸ごと
    消しても巻き込みが起きない）。3.5 以前の旧置き場も同じ理由で足す（B-278）。

    国土地理院は `CACHE_DIR/<layer_id>/` に直に置く（既存キャッシュを移さない
    という I-147 の完了条件）ので、**レイヤのディレクトリを列挙**して返す
    ＝`CACHE_DIR` 自体を返すと他のソースと背景地図まで巻き込む。
    """
    if src.source_id == dem_sources.GSI_DEM.source_id:
        return [source_layer_dir(src, layer_id) for layer_id, _z in src.layers]
    roots = [os.path.join(CACHE_DIR, DEM_EXTERNAL_SUBDIR, src.source_id)]
    legacy = _legacy_source_root(src)
    if legacy is not None:
        roots.append(legacy)
    return roots


def _cache_subdir_for(src: "dem_sources.DemSourceSpec", layer_id: str, xtile: int) -> str:
    """タイル 1 枚ぶんのディスクキャッシュ置き場（`source_layer_dir` の下の x 桁）。"""
    return os.path.join(source_layer_dir(src, layer_id), str(xtile))


def _layer_tile(
    src: "dem_sources.DemSourceSpec", layer_id: str, zoom: int, xtile: int, ytile: int,
) -> "np.ndarray | None":
    """層 1 つのタイル 1 枚の画素配列（メモリ→ディスク→通信の順）。取れなければ None。

    ⚠️ **ロックの中で通信しない**（`_cache_lock` の註）＝辞書を見るときだけ持つ。
    負キャッシュへの登録は `_fetch_tile` の側（404 のときだけ＝B-010）。
    """
    tile_key     = (src.source_id, layer_id, xtile, ytile)
    cache_subdir = _cache_subdir_for(src, layer_id, xtile)
    cache_path   = os.path.join(cache_subdir, f"{ytile}.png")

    # ── キャッシュ確認（ロック保持は辞書参照のみ）────────────
    with _cache_lock:
        if tile_key in _failed_tiles:
            return None
        cached = _tile_cache.get(tile_key)
        epoch = _cache_epoch
    if cached is not None:
        return cached

    # ── キャッシュミス：ロックを解放してネットワーク取得 ─────
    arr = _fetch_tile(layer_id, zoom, xtile, ytile, cache_subdir, cache_path, src)
    if arr is None:
        logger.debug(
            "DEM layer '%s' unavailable at tile(%d,%d), trying next",
            layer_id, xtile, ytile,
        )
        return None
    with _cache_lock:
        # 読んでいる間に無効化があったら載せない（B-286）＝この 1 回だけ使う。
        if _cache_epoch == epoch:
            _tile_cache.setdefault(tile_key, arr)  # 競合時は先着優先
    return arr


def _bilinear_in_layer(
    src: "dem_sources.DemSourceSpec", layer_id: str, zoom: int,
    lat: float, lon: float, home: tuple[int, int], home_arr: np.ndarray, home_elev: float,
) -> float:
    """その層の 4 近傍の画素の中心から双線形で読む（計算プロファイル v2・B-339）。

    🔑 **画素の値は画素の中心の点の値**（国土地理院の数値標高モデル＝メッシュの中心点の
    標高）＝中心を格子点とみなして間を補間する。
    ⚠️ **層をまたいで混ぜない**＝隣のタイルも同じ層だけを引く（`DEM_LAYERS` 直後の規則と
    同じ根＝1 点の値の中で基準がすり替わる）。
    ⚠️ **無効な近傍（欠損の画素・取れない隣のタイル）は重みから外して残りで割る**＝点を
    含む画素（`home`）は有効と分かっていて、重みは必ず 1/4 以上ある（点は自分の画素の
    中心から縦横に半画素以内）。⚠️ 隣のタイルが通信の失敗で取れなかった標本は、その回だけ
    近傍が欠けた値になる（取れた側の値で読む＝`nan` にはしない）。
    """
    wx, wy = lonlat_to_pixel(lat, lon, zoom)
    limit = TILE_SIDE * (2 ** zoom) - 1
    u, w = wx - 0.5, wy - 0.5
    i0, j0 = math.floor(u), math.floor(w)
    fx, fy = u - i0, w - j0
    total = 0.0
    weight = 0.0
    for di, dj, wt in ((0, 0, (1.0 - fx) * (1.0 - fy)), (1, 0, fx * (1.0 - fy)),
                       (0, 1, (1.0 - fx) * fy), (1, 1, fx * fy)):
        if wt <= 0.0:
            continue
        gx = min(max(i0 + di, 0), limit)
        gy = min(max(j0 + dj, 0), limit)
        tile = (gx // TILE_SIDE, gy // TILE_SIDE)
        arr = home_arr if tile == home else _layer_tile(src, layer_id, zoom, *tile)
        if arr is None:
            continue
        elev = _decode_elevation(arr[gy % TILE_SIDE, gx % TILE_SIDE], src)
        if elev == 0.0:
            continue
        total += wt * elev
        weight += wt
    # 丸めの端で自分の画素の重みが 0 に落ちた（理屈では起きない）ときは v1 の値。
    return total / weight if weight > 0.0 else home_elev


#: タイル 1 辺の画素数（`terrain_grid.TILE_PIXELS` と同じ値＝写しではなく別名）。
TILE_SIDE: int = terrain_grid.TILE_PIXELS


def get_elevation(
    lat: float, lon: float,
    source: "dem_sources.DemSourceSpec | None" = None,
    *, bilinear: bool = False,
) -> float:
    """
    DEM PNG タイルから標高 [m] を取得する。

    Args:
        source: 標高ソース（3.4 ステージ1・I-147）。省略時は国土地理院（`GSI_DEM`）＝
            **単一の計算経路の中で降下するのは常にこの 1 ソースの `layers` だけ**
            （`core/dem.py` の `DEM_LAYERS` 直後の規則＝プロバイダをまたいだ
            降下フォールバックをしない）。
        bilinear: 双線形で読むか（計算プロファイル v2・B-339）。偽＝点を含む画素の値
            （最近傍・v1）。🔑 **どの層が答えるかは両方で同じ**＝点を含む画素がその層で
            有効なら、その層の中で読む（`_bilinear_in_layer`）。`nan`／`0.0` の規約も同じ。
            ⚠️ 製品の経路は必ず渡す（`calc_profile.reads_bilinear`）＝既定は試験と探針のため。

    `source.layers` の順（高精度 → 低精度）に試み、
    タイル取得成功かつデコード値が有効（!= 0.0）なら返す。

    🔑 **不変条件＝`nan` を返すのは `network_failed()` が真のときだけ**
    （3.2 / ISSUES.md B-025 ①）。全レイヤ消尽・例外のどちらでも、**通信の失敗
    （タイムアウト・5xx・429・例外）が絡んでいた場合だけ** `nan`（＝「取れな
    かった」）を返す。**404（国土地理院に元々データが無い＝海上・日本域外）で
    全滅した場合や、通信は成功して単に無効ピクセルだった場合は従来どおり
    `0.0`** を返す＝海抜 0m の正当な値・正常な海上経路を `nan` に巻き込まない
    （B-010 の鏡像の誤りをまた作らない）。

    ⚠️ **戻り値の `0.0` はいまも「海抜 0m」と「404 で取れなかった」と「無効画素」を
    区別しない**（出力契約の `Elevation_m` の意味は変えない）。区別は直後の
    `last_elevation_status()`（`ElevStatus`・I-247）が持つ。呼ぶ側は `get_elevation()` → `network_failed()` と
    続けて読めば、返ってきた値が `nan` かどうかと**同じ答え**が得られる
    （B-025 ②で先に立てた `network_failed()` をそのまま契約の判定に使い回す）。
    """
    src = source if source is not None else dem_sources.GSI_DEM
    _network_trouble.flag = False
    _network_answer.flag = False
    _source_tile.key = None
    _elev_status.value = ElevStatus.FETCH_FAILED   # 安全側から始め、決まった所で書く
    saw_tile = False       # どこかの層でタイルが取れたか（I-247 の (a)／(b) の分かれ目）
    try:
        for layer_id, zoom in src.layers:
            xtile, ytile, px, py = _tile_coords(lat, lon, zoom)
            arr = _layer_tile(src, layer_id, zoom, xtile, ytile)
            if arr is None:
                continue
            saw_tile = True
            elev = _decode_elevation(arr[py, px], src)
            if elev != 0.0:
                if bilinear:
                    elev = _bilinear_in_layer(src, layer_id, zoom, lat, lon,
                                              (xtile, ytile), arr, elev)
                # 別レイヤ（や隣のタイル）で通信に失敗していても、値が取れたなら失敗ではない。
                _network_trouble.flag = False
                _source_tile.key = (src.source_id, layer_id, xtile, ytile)
                _elev_status.value = ElevStatus.VALUE
                return elev
            logger.debug(
                "DEM layer '%s' returned invalid pixel at (%.6f,%.6f), trying next",
                layer_id, lat, lon,
            )

        # ⚠️ **標本ごとの行は debug**（B-343）＝海をまたぐ回線では標本の数だけ
        # 出る（1 分で 9406 行の実例）。件数は呼ぶ側（`simulation.fetch_elevations`）
        # が 1 回の計算につき理由ごと 1 行に畳んで warning で書く。
        if _network_trouble.flag:
            logger.debug(
                "All DEM layers exhausted for lat=%.6f lon=%.6f after network "
                "trouble, returning nan", lat, lon,
            )
            return math.nan
        logger.debug(
            "All DEM layers exhausted for lat=%.6f lon=%.6f (no network trouble, "
            "likely no coverage), returning 0.0", lat, lon,
        )
        # (b) タイルはあったが画素が無効値／(a) 全層でタイルが無い（I-247）
        _elev_status.value = (ElevStatus.INVALID_PIXEL if saw_tile
                              else ElevStatus.NO_TILE)
        return 0.0

    except Exception as e:
        # ⚠️ **不変条件を保つ**＝ここで返す値が `nan` である以上
        # `network_failed()` も真にする（B-025 ①）。デコード周りの想定外の
        # 例外は「通信は成功したが値が海抜0m」より「取れなかった」に近い
        # ＝安全側（見せない）に倒す。
        _network_trouble.flag = True
        logger.error(
            "Elevation decode error: lat=%.6f lon=%.6f error=%s", lat, lon, e
        )
        return math.nan


def tile_acquired_date(tile_key: tuple) -> "str | None":
    """タイル `(source_id, layer_id, xtile, ytile)`（＝`last_source_tile()` の答え・
    3.4 ステージ1でソース識別子が先頭に加わった）の**取得日**（ISO 8601 の日付・
    ローカルタイムゾーン）。3.3 ステージ4e＝出所刻印「取得日」の値。

    🔑 **「実行日」ではなく「タイルを取った日」**＝DEM はディスクキャッシュ経由
    なので、キャッシュヒットでは過去の日付になり得る。それこそが「このレポートの
    地形データが実際にはいつのものか」という監査上の答え（実行日は report.txt の
    `Date:` 行が別に持っている）。根拠はディスクのファイルの mtime（メモリの配列は
    いつ書かれたかを持たない）。

    ⚠️ **引数は座標ではなくタイル**（B-213）＝座標からタイルを引き直すと、
    標高を返したのとは別のタイルを答え得る（`last_source_tile` の註）。
    ⚠️ **ネットワークへは出ない**。ディスクに実体が無ければ None。
    """
    source_id, layer_id, xtile, ytile = tile_key
    # ⚠️ **いま解決できる定義でしか探せない**（B-236）＝利用者が宣言ファイルを
    # 書き換えた後にこの関数を呼ぶと、旧定義のハッシュのディレクトリが分から
    # ず見つからない（None）ことがある。誤った日付を返すよりは安全な劣化。
    src = dem_sources.resolve(source_id)
    cache_path = os.path.join(_cache_subdir_for(src, layer_id, xtile), f"{ytile}.png")
    try:
        mtime = os.path.getmtime(cache_path)
    except OSError:
        return None
    return date.fromtimestamp(mtime).isoformat()


def _read_cached_tile(cache_path: str) -> "np.ndarray | None":
    """ディスクキャッシュのタイルを読む。**読めなければ None＝キャッシュミス扱い**。

    キャッシュは常に捨てて取り直せるものなので、**読み取りの失敗を致命にしない**。
    ここで例外を上へ投げると `get_elevation` の except に握られて **0.0**（＝海抜
    0m と区別されない）になる＝B-123 で塞いだ穴を読み側に開け直すことになる。

    ⚠️ **書き込みを原子的にしても、Windows には読めない一瞬が残る**（2026-08-24 に
    冷えたキャッシュ 61 タイルの実測で `[Errno 13] Permission denied` が 1 点＝
    その点が 0.0 になった）: `os.replace` が走っている最中、置換先を開こうとした
    スレッドは共有違反で弾かれる。**内容は壊れていない**ので、数ミリ秒おいて
    読み直せばまず取れる。⇒ 短く粘ってから諦める（諦めても呼び出し側は
    ネットワーク取得へ落ちるだけで、値は正しく埋まる）。
    """
    for attempt in range(_TILE_READ_ATTEMPTS):
        try:
            return np.array(Image.open(cache_path).convert("RGB"))
        except (OSError, ValueError) as e:
            # PIL の UnidentifiedImageError は OSError 派生。
            if attempt == _TILE_READ_ATTEMPTS - 1:
                logger.debug(
                    "cached tile unreadable (treated as cache miss): path=%s error=%s",
                    cache_path, e,
                )
                return None
            time.sleep(_TILE_READ_RETRY_S)
    return None


def _write_tile_atomic(cache_path: str, img_data: bytes, *,
                       replace_broken: bool = False) -> bool:
    """タイル画像を**原子的に**ディスクキャッシュへ書く（B-123）。

    戻り値＝`cache_path` がこの内容になったか（既に在って書かなかった場合も真＝
    同じ URL のタイル）。偽は書き込みか置き換えに失敗したとき（B-287＝強制再取得は
    これを見て、置き換えられなかったタイルを「取得した」と数えない）。

    同一ディレクトリの一時ファイルへ書いてから `os.replace` する。⇒ 他のスレッド
    から見える `cache_path` は**常に「無いか、完全か」のどちらか**になる。

    なぜ必要か（2026-08-24 に実測）: 隣り合う標高サンプルは同じタイルを共有する
    ので、並列取得では**同じタイルを別スレッドが同時に要求する**。素の
    `open(path, "wb")` だと、書き込み途中（0 バイト〜途中まで）のファイルを
    `_fetch_tile` 冒頭の `Image.open` が掴み、復号に失敗する。失敗した点は
    `get_elevation` の except に握られて **0.0**（＝海抜 0m と区別されない）になり、
    落ちも止まりもせず**結果が黙って楽観側へ振れる**（26 回線で 4 点）。

    ⛔ ロックでは直さない（タイル取得は並列であることに意味がある）。⚠️ 一時ファイル
    名はプロセス／スレッドで衝突してはならない（`.tmp` 固定だと同じ競合を別の場所に
    作るだけ）。⚠️ 書けなかったこと自体は**致命ではない**（次回また取りに行くだけ）
    ので、失敗は握って記録に留める＝ここで例外を上げると `get_elevation` の except に
    落ちて**通信は成功しているのに 0.0 になる**（直す当の欠陥を別経路で作る）。

    ⚠️ **Windows は「読まれている最中のファイル」への置換を拒む**（WinError 5・
    2026-08-24 に冷えたキャッシュ 61 タイルの実測）。別スレッドが先に書き終えた同じ
    タイルを `_fetch_tile` 冒頭が開いている最中に起きる＝**内容は同じ**なので失う
    情報は無い。⇒ ①既に在るなら**書きに行かない** ②それでも競合したら **debug** へ
    （正常運用で warning を鳴らさない）。本当に書けない側〔ディスクフル・権限〕は
    `cache_path` が不在のまま残るので warning で区別できる。⚠️ **この①は「読めない」
    相手には成り立たない**（B-136＝壊れたキャッシュが永久に居座る）ので、**読み側が**
    読めないと確定した時だけ置換を許す（`replace_broken`）。
    """
    if os.path.exists(cache_path) and not replace_broken:
        # 同じ URL のタイル＝同じ内容。上書きしても得るものが無く、競合だけ増える。
        return True

    tmp_path = f"{cache_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "wb") as f:
            f.write(img_data)
        os.replace(tmp_path, cache_path)
        return True
    except OSError as e:
        # ⚠️ **握り潰してよいのは中身が読める時だけ**（B-136・置換の回は必ず在る）。
        if os.path.exists(cache_path) and _read_cached_tile(cache_path) is not None:
            logger.debug(
                "tile cache write skipped (already written by another thread): "
                "path=%s error=%s", cache_path, e,
            )
        else:
            logger.warning("tile cache write failed: path=%s error=%s", cache_path, e)
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return False


def _fetch_tile(
    layer_id: str,
    zoom: int,
    xtile: int,
    ytile: int,
    cache_subdir: str,
    cache_path: str,
    source: "_UrlSource | None" = None,
    force: bool = False,
) -> "np.ndarray | None":
    """タイル画像を取得して numpy 配列で返す。失敗時は None。

    失敗には2種類あり、負キャッシュ（_failed_tiles）の扱いが異なる:
      - 恒久欠落（HTTP 404）: このタイルは取得しても永久に無い（日本域外・
        海上）。_failed_tiles に登録し、以後の再リクエストを抑止する。
      - 一時失敗（タイムアウト・接続エラー・5xx/429 等）: 回復し得るので
        _failed_tiles には登録しない。登録すると回復後もそのタイルを無視し
        続け、標高が誤る（= B-010）。

    Args:
        source: URL テンプレートの出所（3.4 ステージ1）。省略時は国土地理院
            （淡色地図＝`BASEMAP_LAYER` の取得もここを通るので既定にしてある）。
        force: 読めるキャッシュがあっても取り直して上書きする（B-280＝地図の
            強制再取得）。⚠️ **`force` を受けた層は必ずここまで渡す**＝渡さないと
            読めるキャッシュを返して「取得した」と数える。取れなかったとき
            （通信失敗）は None＝キャッシュへは戻らない（B-284）。取れても
            ディスクを置き換えられなかったときも None（B-287）。
    """
    global _cache_epoch
    src = source if source is not None else dem_sources.GSI_DEM
    url = src.url_template.format(layer=layer_id, z=zoom, x=xtile, y=ytile)
    if force:
        # 取れた内容で上書きする＝書き側の「既に在るなら書かない」を外す。
        replace_existing = True
    else:
        # 読めなければ None＝ここでは return せず、そのまま取得へ落ちる（B-123）。
        # **読めなかったことは書き側へ持ち越す**＝壊れた相手だけ置換してよい（B-136）。
        cached = _read_cached_tile(cache_path) if os.path.exists(cache_path) else None
        if cached is not None:
            return cached
        replace_existing = os.path.exists(cache_path)   # 在るのに読めない＝壊れている

    try:
        logger.debug("Fetching tile: layer=%s zoom=%d x=%d y=%d", layer_id, zoom, xtile, ytile)
        res = _get_session().get(url, timeout=5)

        if res.status_code in (200, 404):
            _network_answer.flag = True     # 相手が答えた（B-370 ②）

        if res.status_code == 200:
            img_data = res.content
            arr = np.array(Image.open(io.BytesIO(img_data)).convert("RGB"))
            os.makedirs(cache_subdir, exist_ok=True)
            written = _write_tile_atomic(cache_path, img_data, replace_broken=replace_existing)
            # B-283＝ディスクを差し替えたら、メモリ側の古い写しも落とす
            #   （範囲削除 `dem_cache.delete_tile_cache` と同じ無効化）。落とさないと
            #   `get_elevation` は `_tile_cache` を先に見るので、強制再取得のあとも
            #   同じ起動のうちは古い標高を返す。取れた以上 404 の印も外す。
            #   世代も進める（B-286）＝並んで古いディスクを読んだ計算が戻せないように。
            tile_key = (src.source_id, layer_id, xtile, ytile)
            with _cache_lock:
                _failed_tiles.discard(tile_key)
                if replace_existing and written:
                    _tile_cache.pop(tile_key, None)
                    _cache_epoch += 1
            if force and not written:
                # B-287＝置き換えられなかった＝ディスクは古いまま。取り直したとは
                # 数えない（B-284 の通信失敗と同じ扱い・古いキャッシュは残す）。
                logger.warning(
                    "tile: force refetch could not replace the cached file: path=%s",
                    cache_path,
                )
                return None
            return arr

        if res.status_code == 404:
            # 恒久欠落 = 負キャッシュに登録して再リクエストを抑止。
            with _cache_lock:
                _failed_tiles.add((src.source_id, layer_id, xtile, ytile))
            logger.debug("tile absent (404) layer=%s tile=(%d,%d)", layer_id, xtile, ytile)
            return None

        # 404 以外の非 200（5xx/429 等）は一時失敗として扱い、負キャッシュには
        # 登録しない（次回リトライで取得し直せるようにする）。
        logger.warning("tile: unexpected status %d layer=%s tile=(%d,%d)",
                       res.status_code, layer_id, xtile, ytile)
        _network_trouble.flag = True
        return None

    except requests.RequestException as e:
        # 一時失敗。負キャッシュには登録しない。
        logger.warning("tile download failed: layer=%s tile=(%d,%d) error=%s", layer_id, xtile, ytile, e)
        # ⚠️ `force` では古いキャッシュを返さない（B-284）＝呼び出し側は
        #   非 None を「取り直せた」と数えるので、更新できなかったタイルまで
        #   成功に入る。キャッシュ自体は消さずに残る。
        if not force and os.path.exists(cache_path):
            cached = _read_cached_tile(cache_path)
            if cached is not None:
                return cached
        _network_trouble.flag = True
        return None


def _decode_elevation(
    rgb: np.ndarray,
    source: "dem_sources.DemSourceSpec | None" = None,
) -> float:
    """RGB ピクセル値から標高 [m] をデコードする。省略時は国土地理院
    （`dem_sources.GSI_DEM`）。デコード式そのものは [core/dem_sources.py](dem_sources.py)
    の宣言（3.3 ステージ4c／3.4 ステージ1）が単一ソース。"""
    src = source if source is not None else dem_sources.GSI_DEM
    r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
    # B-229＝宣言された無効値ピクセルは、GSI の自前処理（_decode_gsi_dem）と
    # 同じ「取れなかった」規約（0.0＝呼び出し側が次レイヤ/次経路へ回す）に
    # 合流させる。デコーダへそのまま渡すと、無効値が異常な標高として採用される。
    if src.invalid_rgb is not None and (r, g, b) == src.invalid_rgb:
        return 0.0
    return dem_sources.decode(src.decode, r, g, b)


# ============================================================
# 淡色地図（basemap）タイル取得 — レポート添付の経路地図用
# ============================================================

def _basemap_url_fingerprint(url_template: str) -> str:
    """背景地図の URL テンプレートから短いハッシュを作る（B-281）。

    DEM 側の `dem_sources.definition_fingerprint`（B-236）と同じ考え方＝
    `source_id` は同じまま `tile_sources.toml` の URL だけ書き換えても、
    旧プロバイダのタイルを読まない（旧ディレクトリは残るが二度と読まれず、
    `BASEMAP_EXTRA_SUBDIR` ごと消す全削除と総量の走査には含まれる）。
    """
    return hashlib.sha256(url_template.encode("utf-8")).hexdigest()[:12]


def _basemap_tile_path(
    src: "_BasemapSourceRef", zoom: int, x: int, y: int,
) -> tuple[str, str]:
    """背景地図タイルのキャッシュ (subdir, path) を返す（ズーム別ディレクトリ）。

    `"pale"` は既存キャッシュ `basemap_pale/` をそのまま使う（後方互換・
    既存キャッシュを動かさない）。それ以外は `basemap/<source_id>/<URL の
    ハッシュ>/`（DEM ソース・タイルソースの `_RESERVED_SOURCE_IDS` に
    `pale`/`photo` が予約済みなので新設の名前空間と衝突しない。ハッシュは
    B-281＝利用者が書き換えられる定義を名前だけで鍵にしない）。
    """
    if src.source_id == _RESERVED_BASEMAP_CACHE_SOURCE_ID:
        base = os.path.join(CACHE_DIR, BASEMAP_SUBDIR)
    else:
        base = os.path.join(CACHE_DIR, BASEMAP_EXTRA_SUBDIR, src.source_id,
                            _basemap_url_fingerprint(src.url_template))
    subdir = os.path.join(base, str(zoom), str(x))
    return subdir, os.path.join(subdir, f"{y}.png")


def fetch_basemap_tiles(
    tiles: list[tuple[int, int]], zoom: int, source_id: str = "pale",
) -> dict[tuple[int, int], np.ndarray]:
    """背景地図タイル群 (x, y) を **並列** 取得し {(x, y): RGB配列} を返す。

    レポート保存（メインスレッド）から呼ばれるため、逐次取得で GUI を固めない
    よう prefetch_tiles と同じワーカープール方式で並列化する。取得・キャッシュ
    の所在（layer/subdir/path）はこの層が所有する（呼び出し側は座標だけ渡す）。
    取得できなかったタイルは結果に含めない（呼び出し側が欠損として扱う）。

    Args:
        source_id: 地図ウィンドウの選択に追従する背景地図ソース（B-248）。
            組み込み `"pale"`/`"photo"` または宣言した外部ソースの
            `source_id`。既定は `"pale"`（旧来の固定挙動と同じ）。
    """
    results: dict[tuple[int, int], np.ndarray] = {}
    if not tiles:
        return results
    src = _resolve_basemap_source(source_id)
    lock   = threading.Lock()
    work_q: queue.Queue = queue.Queue()
    for t in tiles:
        work_q.put(t)

    def _worker() -> None:
        while True:
            try:
                x, y = work_q.get_nowait()
            except queue.Empty:
                return
            try:
                subdir, path = _basemap_tile_path(src, zoom, x, y)
                arr = _fetch_tile(src.source_id, zoom, x, y, subdir, path, src)
                if arr is not None:
                    with lock:
                        results[(x, y)] = arr
            except Exception as e:
                logger.warning("basemap tile worker error: %s", e)
            finally:
                work_q.task_done()

    num_workers = min(_MAX_PREFETCH_WORKERS, len(tiles))
    threads = [threading.Thread(target=_worker, daemon=True) for _ in range(num_workers)]
    for th in threads:
        th.start()
    work_q.join()
    return results


def basemap_tile_png(source_id: str, z: int, x: int, y: int) -> "tuple[str, bytes | None]":
    """背景地図の 1 枚を PNG のまま `(語, PNG)` で返す（新しい画面の `/tile/`＝外へ出るのはここ）。
    語＝`cache`／`fetched`／`absent`（世界の外・404＝永久に無い）／`failed`（通信の失敗）。⚠️ 404 との
    見分けはこのスレッドの印で（`_failed_tiles` の鍵はズームを持たず、別のズームの 404 と混ざる）。"""
    src = _resolve_basemap_source(source_id)
    if not (0 <= z <= src.max_zoom and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        return "absent", None
    subdir, path = _basemap_tile_path(src, z, x, y)
    word = "cache"
    if not os.path.isfile(path):
        _network_trouble.flag, word = False, "fetched"
        try:
            arr = _fetch_tile(src.source_id, z, x, y, subdir, path, src)
        except Exception:   # noqa: BLE001 ─ 復号の失敗も「取れなかった」に畳む
            arr, _network_trouble.flag = None, True
        if arr is None:
            return ("failed" if _network_trouble.flag else "absent"), None
    try:
        with open(path, "rb") as f:
            return word, f.read()
    except OSError:
        return "failed", None
