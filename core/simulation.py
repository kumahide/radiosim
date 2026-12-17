"""
simulation.py
=============
ViewModel 相当のオーケストレーター。

責務:
  - 標高取得（別スレッド）のスケジューリング
  - models.py の各計算関数を順番に呼び出す
  - 結果を LinkBudgetResult として View に返す
  - 保存パッケージ（PNG / CSV / JSON / TXT）の生成

View はこのモジュールを呼ぶだけでよく、計算や I/O の詳細を知らない。
"""

import copy
import csv
import json
import logging
import os
import queue
import threading
from datetime import datetime
from typing import Any, Callable

import numpy as np

from core import calc_profile
from core import config
from core import coords
from core import dem
from core import dem_sources
from core import disclosure
from core import failure
from core import i18n
from core import models
from core import output_contract
from core import terrain_grid
from core import units
from core import verdict

logger = logging.getLogger("radiosim")


# ============================================================
# シミュレーションパラメータ
# ============================================================
def resolve_samples(
    lat_tx: float, lon_tx: float, lat_rx: float, lon_rx: float, level: str,
    *, profile: str = calc_profile.DEFAULT_PROFILE,
) -> tuple[int, float]:
    """2 地点と解像度の段階から `(点数, 地形の刻み[m])` を返す（I-069）。

    🔑 **画面の読み取り欄と実行が、同じ値を同じ経路で得るための唯一の口**。
    ⚠️ 見せる側が自前で `path_sample_fractions` を呼ぶと、**画面に出た N と実際に
    使われた N がずれる余地**ができる（しかも「ずれた」ことは誰にも見えない）。

    🔴 **2 つめの戻り値の意味が変わった**（B-150）＝以前は「実効間隔（距離÷点数−1）」。
    「高」「中」は **DEM 画素の縁**に標本を置くので**等間隔ではなく**、平均の間隔を
    出すと*等間隔で刻んだ*と読める（B-139 と同じ「読み方の案内が誤っている」形）。
    ⇒ 実際に効いている量＝**その緯度での 1px の寸法**を出す。
    「低」は等間隔のままなので、従来どおり目標間隔が返る。
    どちらを名乗るかは `terrain_grid.samples_are_pixel_edges` が答える。

    ⚠️ **天井（`SAMPLES_CEILING`）で等間隔へ落ちた実行も「画素の縁」ではない**
    （B-159）＝`samples_are_pixel_edges` は点数も見て判定するので、そこへ委ねる。
    ⚠️ **点数は計算プロファイルで変わる**（v2 は双線形の置き方・B-339）＝画面は開いている
    プロジェクトの方式を渡す（渡さないと出した N が実行と食い違う）。
    """
    fracs = terrain_grid.path_sample_fractions(
        lat_tx, lon_tx, lat_rx, lon_rx, level,
        bilinear=calc_profile.reads_bilinear(profile))
    n = len(fracs)
    if terrain_grid.samples_are_pixel_edges(level, n):
        return n, terrain_grid.grid_step_m((lat_tx + lat_rx) / 2.0, level)
    dist_m = models.horizontal_distance_km(
        lat_tx, lon_tx, lat_rx, lon_rx) * units.KM_TO_M
    return n, terrain_grid.effective_spacing_m(dist_m, n)


def effective_spacing(params: "SimParams") -> float:
    """**その実行が実際に刻んだ**地形の刻み [m]（B-137 / B-150）。

    🔑 `resolve_samples` との違いは**どちらを正典にするか**＝あちらは*入力の段階*
    から点数を解く口（画面の読み取り欄と実行が同じ答えを得るため）、こちらは
    **確定した実行から出す**口。⚠️ **見せる側が段階から計算し直すと、
    段階を経由しない実行（固定 N＝回帰コーパスの生成器・探針）で
    実際と食い違う**（実測＝800 点で刻んだのに「10.02m 間隔」と表示していた）。
    ⇒ *やったこと*を見せる面は、必ずこちらを通す。

    ⚠️ **段階を名乗る実行では画素の寸法**（B-150）＝画素の縁で刻む以上「N 点を
    等間隔で」という読み方が成り立たない。固定 N は等間隔なので従来どおり。
    """
    if terrain_grid.samples_are_pixel_edges(params.resolution, params.num):
        return terrain_grid.grid_step_m(
            (params.lat_tx + params.lat_rx) / 2.0, params.resolution)
    dist_m = models.horizontal_distance_km(
        params.lat_tx, params.lon_tx, params.lat_rx, params.lon_rx) * units.KM_TO_M
    return terrain_grid.effective_spacing_m(dist_m, params.num)


#: 点数と刻みを出す字のキー（`compact` の別に**両方**）。⚠️ 欄の幅を決める側が
#: ここを読む作り（旧画面の `sampling_field_width`＝4.0 で撤去）＝字を足したらこの表に
#: 足す。足し忘れると**その字だけ欄からはみ出す**（B-149 と同じ形）。
SAMPLING_READOUT_KEYS: dict[bool, tuple[str, str]] = {
    True:  ("res_fixed_value", "res_fixed_value_pixel"),   # 凍結バー（狭い）
    False: ("res_readout",     "res_readout_pixel"),       # ランチャーの読み取り欄
}


def sampling_readout(params: "SimParams", compact: bool = True) -> str:
    """点数と地形の刻みの 1 行（**名乗りを決める唯一の口**・B-150）。

    ⚠️ **面ごとに条件を書かない**＝「等間隔で刻んだのか／画素の縁で刻んだのか」で
    名乗る語が変わるので、面ごとに書くと**片方の面だけ古い名乗り**になる
    （B-137 で実際に起きた形）。`compact` は幅の都合だけ（凍結バーは狭い）。
    """
    plain, pixel = SAMPLING_READOUT_KEYS[bool(compact)]
    base = pixel if terrain_grid.samples_are_pixel_edges(
        params.resolution, params.num) else plain
    return i18n.t(base).format(
        n=params.num, spacing=units.format_spacing(effective_spacing(params)))


class SimParams:
    """
    View から渡される実行パラメータ。
    文字列の設定値を型変換して保持する。

    🔑 **地形の標本数（`num`）はここで解く**（I-069）＝画面からは「解像度の段階」
    しか来ない。**距離は座標から地形取得の前に分かる**ので、`SimParams` が
    組み上がった時点で点数は確定できる。

    ⚠️ **この 1 か所で解くことに意味がある**＝バッチと中継は共通設定の段階を
    行／区間が引き継ぎ、`SimParams` は**行ごと・区間ごとに作られる**。だから
    「500m の行にも 20km の行にも同じ 200 点が当たる」という以前の形が、
    呼び出し側を 1 行も変えずに解消する（→ `report.batch._make_params`）。
    """
    def __init__(self, c: dict[str, str]) -> None:
        s_parts = c["start"].split(",")
        e_parts = c["end"].split(",")
        self.lat_tx:      float = float(s_parts[0].strip())
        self.lon_tx:      float = float(s_parts[1].strip())
        self.lat_rx:      float = float(e_parts[0].strip())
        self.lon_rx:      float = float(e_parts[1].strip())
        self.h_tx:        float = float(c["h_tx"])
        self.h_rx:        float = float(c["h_rx"])
        self.freq_mhz:    float = float(c["freq"])
        self.p_tx:        float = float(c["p_tx"])
        self.gain_tx:     float = float(c["gain_tx"])
        self.gain_rx:     float = float(c["gain_rx"])
        self.sens:        float = float(c["sens"])
        self.veg_h:       float = float(c["veg_h"])
        self.k_factor:    float = float(c["k_factor"])
        # 解像度の段階 → 点数。**段階が来ていればそれが正典**（画面はこちらだけ）。
        # ⚠️ `samples` は**再現のための固定入力**の口として残す（回帰コーパスの
        # 生成器・保存済みの解決後 N を読み戻す経路）。画面からは決して来ない
        # ＝「同じことを言う入口が 2 つ」にはならない（入口は段階ただ 1 つ）。
        # 🔴 **固定 N モードでは段階を名乗らない**（B-137・2026-08-29 の独立レビュー）
        #    ＝以前はここで `resolution` を既定値（`medium`）で埋めていたため、
        #    **800 点で刻んだ実行が「中」を名乗り**、①`settings.json` に書いた段階を
        #    読み戻すと点数が別物になり（800 → 288）②帳票の実効間隔が段階から
        #    計算し直されて実際と食い違い（3.60m を 10.02m と表示）③**B-128 の刻印が
        #    使っていない段階を名乗った**。空にすると `models.scope_notes` の
        #    「知らない語・空なら刻印を出さない」と噛み合う＝*言えないなら名乗らない*。
        # 🔑 **持つのは「どこで標高を読むか」の並び**（B-150）＝点数はその長さ。
        #    以前は点数だけを持ち、位置は使う側が `linspace` で作り直していた。
        #    画素の縁で刻むと位置は等間隔でなくなるので、**位置そのものを運ぶ**
        #    （作り直す面が 1 つでも残ると、そこだけ別の場所の標高を並べる）。
        # 計算プロファイル（4.0 ステージ3）＝画面の入力ではなくプロジェクトの属性
        # （`report/project.py` の `ProjectDoc.calc_profile`）。来なければ今の既定。
        # ⚠️ **標本の位置より先に決める**（B-339）＝v2 は双線形の置き方で刻む。
        self.calc_profile: str  = calc_profile.require(
            c.get("calc_profile", calc_profile.DEFAULT_PROFILE))
        bilinear = calc_profile.reads_bilinear(self.calc_profile)
        level = str(c.get("resolution", "") or "")
        if level:
            self.resolution: str = level
            self.sample_fracs: list[float] = terrain_grid.path_sample_fractions(
                self.lat_tx, self.lon_tx, self.lat_rx, self.lon_rx, self.resolution,
                bilinear=bilinear)
            # 表示専用（B-160）＝断面図が画素の弦の両端 2 点をそのまま折れ線で結ぶと
            # 階段状に見える。物理には使わない対応表なので固定 N のときは持たない。
            self.sample_pixel_groups: "list[int] | None" = terrain_grid.sample_pixel_groups(
                self.lat_tx, self.lon_tx, self.lat_rx, self.lon_rx, self.resolution,
                bilinear=bilinear)
        else:
            self.resolution = ""
            n = max(terrain_grid.SAMPLES_MIN, int(c["samples"]))
            self.sample_fracs = [i / (n - 1) for i in range(n)]
            self.sample_pixel_groups = None
        self.num: int = len(self.sample_fracs)
        # ⚠️ **旧名 `deygout` はここで受ける**（入力の境目 1 か所・B-130）＝
        #    5 フローすべてがこの `SimParams` を通るので、ここだけで全部が揃う。
        self.diff_method: str   = models.normalize_diff_method(
            c.get("diff_method", models.DIFF_METHOD_MULTI))
        self.env_type:    str   = c.get("env_type", models.ENV_DEFAULT)
        self.rain_rate:   float = float(c.get("rain_rate", "0.0"))
        # DEM ソース（3.4 ステージ1・I-147）＝`core/dem_sources.py` の `source_id`。
        # 未知の値（利用者が宣言ファイルから削除済み等）は `dem_sources.resolve()`
        # が国土地理院へフォールバックする＝ここでは文字列のまま持ち回るだけ。
        self.dem_source:  str   = c.get("dem_source", dem_sources.GSI_DEM.source_id)


# ============================================================
# 標高取得スレッド
# ============================================================
# DEM 並列取得の最大ワーカー数。
# GSI サーバーへの過負荷とタイルキャッシュのロック競合を避けるため上限を設ける。
_MAX_FETCH_WORKERS: int = 8

# 打ち切りの敷居（B-025 ②）。**最後の成功から通信の失敗がこの数だけ続いたら
# 中止する**。並列度と同じ数＝「1 巡ぶんが続けて全滅した」ことを意味する。
#
# なぜ「続けて」で数えるか：数点の失敗は日常的に起こり得る（タイル 1 枚の
# タイムアウト、混雑時の 429）。それで経路全体を落とすと、従来動いていた実行が
# 突然エラーになる。**打ち切りたいのは「外へ出られていない」場合だけ**
# （Proxy 未設定・NW 断）で、その形は「失敗が途切れずに続く」になる。
# ⚠️ **「成功 0 件のまま」では数えない**（B-370）＝以前はそう数えていたので、
# 片端の地形がキャッシュ済みの経路をオフラインで計算すると、最初の数標本が
# 取れただけで条件が二度と閉じず、残りの標本を 1 つずつ通信で試し続けた。
# ⚠️ **連続を断つのは通信が答えた標本だけ**（`dem.network_answered`）＝キャッシュ
# から読めた標本は数えない（読めても外へ出られている証拠にはならない）。
#
# ⚠️ 敷居を上げると待ち時間がそのまま伸びる＝1 点あたり最大 15 秒
# （timeout 5 秒 × レイヤ 3 段）。8 点は並列に走るので、実測の体感は「1 巡 ＝
# 最大 15 秒で打ち切り」。従来は全点ぶん繰り返していた（200 点なら数十分）。
_DEM_FAILURE_LIMIT: int = _MAX_FETCH_WORKERS


class DemUnreachableError(failure.UserFacingError, RuntimeError):
    """DEM をまったく取得できずに打ち切ったことを表す（B-025 ②）。

    **平坦な地形を正常値の顔で返さない**ための唯一の出口。3 フロー（単一・
    バッチ・条件探索）とも `on_error` がダイアログへ出すので、これを投げれば
    どのフローでもユーザーに届く。

    ⚠️ **`UserFacingError` を継承しているのは「文が既に型に乗っている」印**
    （I-100）＝`dem_unreachable_message()` は何が起きた／なぜ止めた／次の一手を
    全部持つ。これが無いと、受け側が「実行を完了できませんでした」でもう 1 枚
    包み、**同じことを 2 回言う**。
    """


def dem_unreachable_message() -> str:
    """DEM を取れずに打ち切ったときの文（型の出所＝I-100）。

    以前は 1 キー（`err_dem_unreachable`）に 3 段落を焼き込んでいた。次の一手
    `fix_network` を更新の確認（I-178）と分け合うため、`failure.message` で組む。
    """
    return failure.message(what=i18n.t("fail_dem_unreachable"),
                           why=i18n.t("fail_why_flat_terrain"),
                           hint=i18n.t("fix_network"))


class Cancelled(RuntimeError):
    """呼び出し側が取り消した（4.0 ステージ6・呼び口の取り消し）＝失敗ではない。

    画面は黙って捨てる（古い入力の取得・実行を止めただけ）。取り消した地形はキャッシュに
    載せない＝途中までの標高を次の計算へ出さない。
    """


def raise_if_cancelled(cancel: "threading.Event | None") -> None:
    """`cancel` が立っていれば `Cancelled` を投げる（1 件・1 標本ごとに見る口）。"""
    if cancel is not None and cancel.is_set():
        raise Cancelled("cancelled by the caller")


def sample_coords(params: SimParams) -> tuple[np.ndarray, np.ndarray]:
    """各標本の緯度・経度（`(lats, lons)`）＝**経路の定義はここ 1 か所**（B-150）。

    標高を読む側（`fetch_elevations`）と、その経路を描く側（帳票の地図）が
    **同じ点**を指すために通す口。⚠️ 見せる側が `linspace` で作り直すと、
    *標高を読んだ場所*と*地図に描いた線*が別物になる。
    """
    t = np.asarray(params.sample_fracs, dtype=float)
    return (params.lat_tx + (params.lat_rx - params.lat_tx) * t,
            params.lon_tx + (params.lon_rx - params.lon_tx) * t)


def terrain_hash(params: SimParams, terrain: models.TerrainProfile) -> str:
    """その実行が使った地形のハッシュ（経路の定義は `sample_coords` の 1 か所）。"""
    lats, lons = sample_coords(params)
    return calc_profile.terrain_hash(lats, lons, terrain.raw_elevs)


def provenance_line(runs) -> str:
    """帳票 1 枚ぶんの出所の 1 行（`disclosure.provenance_line` へ渡す値を揃える口）。

    Args:
        runs: `(params, terrain)` の並び。`params` が `None` の行（入力が解けなかった行）は
            CSV の `input_hash` も空なので数えない。`terrain` が `None` の行（地形を
            取れなかった行）は地形のハッシュにだけ入らない。
    """
    known = [(p, t) for p, t in runs if p is not None]
    return disclosure.provenance_line(
        [p.calc_profile for p, _ in known],
        [calc_profile.input_hash(p) for p, _ in known],
        [terrain_hash(p, t) for p, t in known if t is not None],
    )


def fetch_elevations(
    params: SimParams,
    on_progress: Callable[[int], None],
    on_complete: Callable[[np.ndarray], None],
    on_error: Callable[[Exception], None],
    cancel: "threading.Event | None" = None,
) -> None:
    """
    GSI DEM から標高を並列取得する。別スレッドで実行すること。

    `cancel` が立つと、ワーカーは次の標本から取りに行かず、`on_error(Cancelled)` で終わる
    （4.0 ステージ6＝古い入力の取得を止める・哲学④）。`on_complete` は呼ばない。

    固定 `_MAX_FETCH_WORKERS` 本の常駐ワーカーがキューから標本を引いて取得し、
    完了した件数を on_progress に通知する。結果は座標インデックス順に整列して返す。

    🔑 **ワーカーは常駐＝点ごとに新規 OS スレッドを作らない**（B-152）＝
    以前は 1 点 1 スレッド（`sem.acquire()` の後に `threading.Thread(...).start()`）
    だったため、キャッシュ命中でネットワーク待ちが無くても**スレッド生成そのものが
    N に比例するコスト**になっていた（実測：N=60,000 で取得コストを 0 にしても
    機構だけで数秒）。ワーカー数は固定のまま変えていない。

    Args:
        params:      シミュレーションパラメータ
        on_progress: 1サンプル完了するたびに呼ばれる (完了済み件数: int)
        on_complete: 全取得完了時に呼ばれる (raw_elevs: np.ndarray)
        on_error:    例外発生時に呼ばれる
    """
    def _run() -> None:
        try:
            logger.info(
                "Simulation started: start=(%s,%s) end=(%s,%s) freq=%.1f MHz samples=%d",
                params.lat_tx, params.lon_tx,
                params.lat_rx, params.lon_rx,
                params.freq_mhz, params.num,
            )
            # ⚠️ **標本の位置は `params` が持っている**（B-150）＝ここで
            #    `linspace` を作ると、画素の縁で刻んだ位置と食い違う。
            lats, lons = sample_coords(params)

            # 3.4 ステージ1（I-147）＝1 回の計算につき 1 ソースを解決する（ループの
            # 外で 1 回だけ）。未知の source_id は国土地理院へフォールバック
            # （`dem_sources.resolve` の契約）。
            dem_source = dem_sources.resolve(params.dem_source)
            bilinear = calc_profile.reads_bilinear(params.calc_profile)   # B-339

            raw_elevs: list[float] = [0.0] * params.num
            # 標本ごとに「標高を返したタイル」＝出所刻印「取得日」の根拠（B-213）
            source_tiles: list["tuple | None"] = [None] * params.num
            # 標本ごとの事情（I-247）＝値あり・404・無効画素・通信の失敗。取れずに終わった
            # 標本（例外）は安全側の `FETCH_FAILED` のまま。
            statuses = np.full(params.num, int(dem.ElevStatus.FETCH_FAILED), dtype=np.int8)
            completed  = 0
            failures   = 0
            # 最後の成功からの連続失敗（B-370）＝打ち切りはこれで判断する。
            # 失敗の総数（`failures`）は件数のログにだけ使う。
            failure_streak = 0
            no_data    = 0         # 通信は通ったが値が無い（海上・域外・欠損画素）
            lock       = threading.Lock()
            abort      = threading.Event()

            worker_error: list[Exception] = []

            def _fetch_one(idx: int, la: float, lo: float) -> None:
                nonlocal completed, failures, failure_streak, no_data
                failed = True          # 何が起きても finally で参照できる初期値
                answered = False       # 通信が答えたか（B-370 ②）
                try:
                    raw_elevs[idx] = dem.get_elevation(la, lo, dem_source,
                                                       bilinear=bilinear)
                    # 「取れなかった」は戻り値に出ない（0.0 は海抜 0m と同じ顔）。
                    # 直後に聞くのが唯一の判別手段＝B-025 ②。
                    failed = dem.network_failed()
                    answered = dem.network_answered()
                    source_tiles[idx] = dem.last_source_tile()
                    statuses[idx] = int(dem.last_elevation_status())
                except Exception as e:
                    failed = True
                    with lock:
                        worker_error.append(e)
                finally:
                    with lock:
                        completed += 1
                        if failed:
                            failures       += 1
                            failure_streak += 1
                        else:
                            # 連続を断つのは**通信が答えた**標本だけ（B-370 ②）＝
                            # キャッシュから読めた標本は外へ出られている証拠ではない。
                            if answered:
                                failure_streak = 0
                            # 0.0 は `get_elevation` が値を見つけられなかった印
                            # （有効な値は 0.0 以外しか返さない）
                            if raw_elevs[idx] == 0.0:
                                no_data += 1
                        on_progress(completed)
                        # ⚠️ 「成功が 0 件のまま」で数えない（B-370）＝片端がキャッシュ
                        #   済みだと最初の数標本で条件が二度と閉じず、残りを 1 つずつ
                        #   通信で試し続けた。
                        if failure_streak >= _DEM_FAILURE_LIMIT:
                            abort.set()

            # 未取得の (idx, lat, lon) を積んだキュー＋ワーカー数ぶんの終了印。
            # 常駐ワーカーがここから引き続ける＝スレッド生成は起動時の
            # `_MAX_FETCH_WORKERS` 本だけ（点数に比例しない）。
            work: "queue.Queue[tuple[int, float, float] | None]" = queue.Queue()
            for i, (la, lo) in enumerate(zip(lats, lons)):
                work.put((i, la, lo))
            for _ in range(_MAX_FETCH_WORKERS):
                work.put(None)

            def _worker() -> None:
                while True:
                    item = work.get()
                    if item is None:
                        return
                    if abort.is_set() or (cancel is not None and cancel.is_set()):
                        continue           # これ以上取得しない（待ち時間を捨てる）
                    _fetch_one(*item)

            workers = [
                threading.Thread(target=_worker, daemon=True)
                for _ in range(_MAX_FETCH_WORKERS)
            ]
            for w in workers:
                w.start()
            for w in workers:
                w.join()

            if cancel is not None and cancel.is_set():
                logger.info("Terrain fetch cancelled after %d of %d samples",
                            completed, params.num)
                raise_if_cancelled(cancel)
            if worker_error:
                raise worker_error[0]

            if abort.is_set():
                logger.error(
                    "Terrain fetch aborted: %d consecutive DEM failures since the "
                    "last success (%d failures in total, check proxy settings). "
                    "start=(%.6f,%.6f) end=(%.6f,%.6f)",
                    failure_streak, failures, params.lat_tx, params.lon_tx,
                    params.lat_rx, params.lon_rx,
                )
                raise DemUnreachableError(dem_unreachable_message())

            # 標本ごとの行の代わりに、理由ごとに 1 行（B-343）
            if no_data:
                logger.warning(
                    "DEM had no data for %d of %d samples (sea, outside coverage "
                    "or missing pixels), used 0.0 m", no_data, params.num,
                )
            if failures:
                logger.warning(
                    "DEM fetch failed for %d of %d samples after network trouble",
                    failures, params.num,
                )
            logger.info("Terrain fetch complete: %d samples", params.num)
            # 同じスレッドで直後に呼ぶ on_complete へだけ渡す（`last_dem_acquired`）
            _fetch_local.dem_acquired = _acquired_range(source_tiles)
            _fetch_local.dem_status = statuses
            on_complete(np.array(raw_elevs))

        except Exception as ex:
            on_error(ex)

    threading.Thread(target=_run, daemon=True).start()


# ============================================================
# 地形キャッシュ
# ============================================================
# 地形取得に影響するパラメータをキーとして raw_elevs を保持する。
# lat_tx / lon_tx / lat_rx / lon_rx / num / dem_source が一致すれば再取得しない。
# k_factor は raw_elevs に影響しない（曲率補正は calculate_terrain_profile で適用）
# ため、キャッシュキーには含めない。
# ⚠️ **DEM ソースも鍵に入れる**（B-225）＝ソースを切り替えても前回ソースの
# 地形を使い回してしまい、選んだソースと違う地形で計算結果が出る。
# ⚠️ **読み方も鍵に入れる**（B-339）＝v1 と v2 は同じ位置でも標高が違う（最近傍と双線形）。
_TerrainCacheKey = tuple[float, float, float, float, int, str, str, bool]
# 値は (raw_elevs, 取得日の範囲, 取得を始めたときの `dem._cache_epoch`, 標本ごとの
# `dem.ElevStatus`)＝**取得日と標本の事情は標高と同じ項目に持つ**（B-213・I-247）。
# 別の辞書に分けると寿命が別になり、片方だけ消える・上書きされる。
# 世代（B-288）＝タイルの無効化（強制再取得の置き換え・範囲削除・全削除）は
# `dem._cache_epoch` を進める。引くときに今の世代と違う項目は使わない＝無効化より
# 前に取った地形も、無効化と並んで取った地形も、無効化のあとの計算に出てこない。
# ⚠️ 無効化の口ごとにこの辞書を消す形にしない＝強制再取得の口が抜けていた（B-288）し、
# 消しても並んで走っていた計算が完了後に登録し直す。
_terrain_cache: dict[_TerrainCacheKey,
                     "tuple[np.ndarray, tuple[str, str] | None, int, np.ndarray | None]"] = {}
_terrain_cache_lock = threading.Lock()


def _dem_epoch() -> int:
    """タイルの無効化の世代（`dem._cache_epoch`）を読む。

    ⚠️ `_terrain_cache_lock` と重ねて取らない＝無効化の側は `dem._cache_lock` を
    持ったまま `clear_terrain_cache` へは来ないが、順序を作らないのが安全。
    """
    with dem._cache_lock:
        return dem._cache_epoch


def _terrain_cache_key(params: SimParams) -> _TerrainCacheKey:
    # ⚠️ **段階も鍵に入れる**（B-150）＝点数は同じでも標本の**位置**が違う実行が
    # あり得る（段階で解いた並びと固定 N の等間隔）。位置が違えば標高も違う。
    # ⚠️ **DEM ソースは解決後の source_id を鍵にする**（B-225）＝未知の
    # source_id は `dem_sources.resolve()` が国土地理院へフォールバックして
    # 取得する（実際に fetch_elevations_cached が使うのと同じ解決規則）ため、
    # 生の params.dem_source をそのまま鍵にすると同じ地形なのに別キー扱いになる。
    resolved_source = dem_sources.resolve(params.dem_source).source_id
    # ⚠️ **プロファイルの字ではなく読み方を鍵にする**＝読みの同じ方式どうし（v2 と将来の
    # v3 など）は同じ地形を使い回せる。
    return (params.lat_tx, params.lon_tx, params.lat_rx, params.lon_rx,
            params.num, params.resolution, resolved_source,
            calc_profile.reads_bilinear(params.calc_profile))


# 出所刻印「取得日」（3.3 ステージ4e）＝**標高を取った時点で確定させ、標高と一緒に
# 運ぶ**（B-213）。保存時に座標からタイルを引き直すと、標高を返したのとは別の
# タイルの日付を答え得る（`dem.last_source_tile` の註）。
# 🔴 **鍵で引ける共有の辞書に置かない**（Codex 99 巡目）＝初版の修正は地形と同じ鍵の
# 別辞書に置いたため、結果のウィンドウを開いたままプロキシ設定の OK（`clear_terrain_cache`）を
# 押すと、後で保存した report.txt から行が消えた。**値は結果（`TerrainProfile`）が
# 持つ**＝取得スレッドから `on_acquired` で呼び出し側へ渡し、ウィンドウがそれを抱える。
_fetch_local = threading.local()


def _acquired_range(source_tiles) -> "tuple[str, str] | None":
    """標本ごとの「標高を返したタイル」から取得日の範囲（最古〜最新）を確定する。

    日付はタイルごとに 1 回だけ引く（標本は数万点あり得るがタイルは数枚）。
    1 枚も分からなければ None（全点が取れなかった・ディスクに実体が無いなど）。
    """
    dates = [d for d in (dem.tile_acquired_date(k)
                         for k in {k for k in source_tiles if k is not None})
             if d is not None]
    return (min(dates), max(dates)) if dates else None


def last_dem_acquired() -> "tuple[str, str] | None":
    """直前に `fetch_elevations` が `on_complete` を呼んだ取得の取得日の範囲。

    **`on_complete` の中から（同じスレッドで）だけ読む**＝取得スレッドに固有の値
    （`dem.network_failed()` / `dem.last_source_tile()` と同じ口）。読んだら消す＝
    偽の取得（テストの差し替え）が別のスレッドで `on_complete` を呼んでも、前の
    取得の値を持ち越さない。
    """
    value = getattr(_fetch_local, "dem_acquired", None)
    _fetch_local.dem_acquired = None
    return value


def last_dem_status() -> "np.ndarray | None":
    """直前に `fetch_elevations` が `on_complete` を呼んだ取得の、標本ごとの
    `dem.ElevStatus`（`int8` の配列・I-247）。読み方と寿命は `last_dem_acquired` と同じ。"""
    value = getattr(_fetch_local, "dem_status", None)
    _fetch_local.dem_status = None
    return value


def _is_total_dem_failure(raw_elevs: np.ndarray) -> bool:
    """全点が通信の失敗（`nan`）＝DEM が 1 点も取れなかった形か。

    🔴 **3.2 で `== 0.0` から `nan` 判定へ変えた**（ISSUES.md B-025 ①）＝
    `dem.get_elevation` が全レイヤ失敗時に「取れなかった」を `nan` で返せる
    ようになったので、こちらも「たまたま全部 0.0」ではなく「全部が通信の
    失敗」を条件にできる。以前は 404（国土地理院に元々データが無い＝海上・
    日本域外を含む）で全滅した場合も `0.0` しか無く区別できなかったため、
    「全点 0.0」を失敗の代理指標にしていた。

    Proxy 未設定などで取得が全滅すると、その値が地形キャッシュへ焼き付いて
    「Proxy を直してもアプリを再起動するまで直らない」状態になる（ISSUES.md
    B-025）ので、キャッシュしない条件をここで判定する。

    海上だけを通る経路は 404 の全滅＝`nan` にならず `0.0` のままなので、
    ここには当たらない（通信は成功しているのでキャッシュしてよい＝正しい）。
    """
    return raw_elevs.size > 0 and bool(np.all(np.isnan(raw_elevs)))


def fetch_elevations_cached(
    params: SimParams,
    on_progress: Callable[[int], None],
    on_complete: Callable[[np.ndarray], None],
    on_error: Callable[[Exception], None],
    on_acquired: "Callable[[tuple[str, str] | None], None] | None" = None,
    on_status: "Callable[[np.ndarray | None], None] | None" = None,
    cancel: "threading.Event | None" = None,
) -> None:
    """
    キャッシュ付き標高取得。`cancel` は `fetch_elevations` へ渡す（取り消した地形は
    `on_complete` を通らないので、キャッシュにも載らない）。

    TX/RX 座標とサンプル数が前回と同じであれば DEM を再取得せず、
    キャッシュした raw_elevs を即座に on_complete へ渡す。
    変更があった場合は fetch_elevations を呼び出してキャッシュを更新する。

    Args:
        on_acquired: その標高の DEM 取得日の範囲（`_acquired_range`・無ければ None）を
                     受け取る。**`on_complete` の直前に同じスレッドで 1 回だけ**呼ぶ
                     （B-213＝取得日は標高と一緒に結果へ運ぶ。保存時に引き直さない）。
        on_status:   標本ごとの `dem.ElevStatus`（`int8` の配列・I-247）を受け取る。呼ぶ時機と
                     運び方は `on_acquired` と同じ（受け手は `TerrainProfile.dem_status` へ載せる）。
                     取得を差し替えた試験などで分からなければ None。
    """
    key = _terrain_cache_key(params)

    with _terrain_cache_lock:
        cached = _terrain_cache.get(key)
    # ⚠️ 世代は**引いた後に**読む（B-289）＝先に読むと、引くまでの間に終わった
    # 無効化を見ずに古い項目へ命中する。引いた後なら、ここでまだ世代が進んでいない
    # 命中は無効化より前に答えたのと同じ。取得に使う世代も同じ値（取得より前）。
    epoch = _dem_epoch()
    if cached is not None and cached[2] != epoch:
        # タイルが無効化された後＝古い地形（B-288）。引いてからここまでに別の計算が
        # 登録し直した項目は消さない。
        with _terrain_cache_lock:
            if _terrain_cache.get(key) is cached:
                del _terrain_cache[key]
        cached = None

    if cached is not None:
        logger.info(
            "Terrain cache hit: start=(%.6f,%.6f) end=(%.6f,%.6f) samples=%d",
            params.lat_tx, params.lon_tx,
            params.lat_rx, params.lon_rx,
            params.num,
        )
        elevs, acquired, _, status = cached
        # プログレスバーを満杯にしてから完了通知（UI の一貫性のため）
        on_progress(params.num)
        # 命中した地形を取った回の値＝同じタイルで計算しているので正しい
        if on_status is not None:
            on_status(None if status is None else status.copy())
        if on_acquired is not None:
            on_acquired(acquired)
        on_complete(elevs.copy())
        return

    # キャッシュミス → 実取得してキャッシュに保存
    def _on_complete_and_cache(raw_elevs: np.ndarray) -> None:
        acquired = last_dem_acquired()
        status = last_dem_status()
        if _is_total_dem_failure(raw_elevs):
            # 取得が全滅した結果は保持しない（B-025）。結果自体は今までどおり
            # 返す＝ここで握り潰すと「何も起きない」になるため。呼び出し側への
            # 失敗の伝播と画面での提示は別途（B-025 の ②③）。
            logger.warning(
                "Terrain NOT cached: every sample is 0.0 — DEM fetch likely failed "
                "for the whole path (check proxy settings). "
                "start=(%.6f,%.6f) end=(%.6f,%.6f) samples=%d",
                params.lat_tx, params.lon_tx,
                params.lat_rx, params.lon_rx,
                params.num,
            )
        elif _dem_epoch() != epoch:
            # 取っている間にタイルが無効化された＝この結果は今回だけ使う（B-288）。
            # 登録すると、無効化の後に始まった計算の新しい登録を上書きし得る。
            logger.info("Terrain NOT cached: DEM tiles were invalidated during the fetch")
        else:
            with _terrain_cache_lock:
                _terrain_cache[key] = (raw_elevs.copy(), acquired, epoch,
                                       None if status is None else status.copy())
        if on_status is not None:
            on_status(status)
        if on_acquired is not None:
            on_acquired(acquired)
        on_complete(raw_elevs)

    # 取り消しの無い呼び出しは 3.9 と同じ 4 引数で呼ぶ（差し替えた取得もそのまま受ける）
    extra = {} if cancel is None else {"cancel": cancel}
    fetch_elevations(params, on_progress, _on_complete_and_cache, on_error, **extra)


def clear_terrain_cache() -> None:
    """地形キャッシュを全消去する（テスト・デバッグ用）。

    ⚠️ 開いている結果の取得日は消えない＝値は結果（`TerrainProfile.dem_acquired`）が
    持っている（B-213・Codex 99 巡目）。
    """
    with _terrain_cache_lock:
        _terrain_cache.clear()


def _resolve_level_samples(p: SimParams) -> None:
    """`p.resolution` と `p.calc_profile` から標本の位置を解き直す（`p` を書き換える）。

    ⚠️ **複製にだけ使う**＝`SimParams.__init__` の段階ありの枝と同じ解き方。
    段階が空（固定 N）なら位置は方式に依らないので触らない。
    """
    if not p.resolution:
        return
    bilinear = calc_profile.reads_bilinear(p.calc_profile)
    p.sample_fracs = terrain_grid.path_sample_fractions(
        p.lat_tx, p.lon_tx, p.lat_rx, p.lon_rx, p.resolution, bilinear=bilinear)
    p.sample_pixel_groups = terrain_grid.sample_pixel_groups(
        p.lat_tx, p.lon_tx, p.lat_rx, p.lon_rx, p.resolution, bilinear=bilinear)
    p.num = len(p.sample_fracs)


def with_calc_profile(params: SimParams, profile: str) -> SimParams:
    """`params` の計算プロファイルだけを `profile` へ替えた複製を返す（元は変えない）。

    🔑 **属性の書き換えでは足りない**（B-339）＝v2 は双線形の置き方で刻むので、
    方式を替えたら標本の位置（`sample_fracs`・`sample_pixel_groups`・`num`）も
    解き直す。プロジェクトを開いたとき、開いている窓の共通設定へ方式を運ぶ口。
    """
    alt = copy.copy(params)
    alt.calc_profile = calc_profile.require(profile)
    _resolve_level_samples(alt)
    return alt


def fetch_elevations_sync(
    params: SimParams,
    on_progress: "Callable[[int], None] | None" = None,
    *,
    cancel: "threading.Event | None" = None,
    on_acquired: "Callable[[tuple[str, str] | None], None] | None" = None,
    on_status: "Callable[[np.ndarray | None], None] | None" = None,
) -> np.ndarray:
    """`fetch_elevations_cached` を待って標高の配列を返す（失敗と `Cancelled` は投げる）。

    バッチ・中継・条件探索・解像度の軸が同じ形で書いていた同期化の 1 か所（4.0 ステージ6）。
    ⚠️ **渡された引数だけを渡す**＝取得を差し替える試験の偽物は `on_status`・`cancel` を
    受けないものがある。
    """
    out: list[np.ndarray] = []
    err: list[Exception] = []
    done = threading.Event()

    def _on_complete(elevs: np.ndarray) -> None:
        out.append(elevs)
        done.set()

    def _on_error(ex: Exception) -> None:
        err.append(ex)
        done.set()

    extra: dict[str, Any] = {k: v for k, v in (("on_acquired", on_acquired),
                                               ("on_status", on_status),
                                               ("cancel", cancel)) if v is not None}
    fetch_elevations_cached(params, on_progress or (lambda n: None),
                            _on_complete, _on_error, **extra)
    done.wait()
    if err:
        raise err[0]
    return out[0]


def fetch_elevations_for_resolution(params: SimParams, level: str) -> np.ndarray:
    """`params` の座標で、`level`（`terrain_grid.RESOLUTION_KEYS`）の解像度の標高配列を
    同期取得する（3.4 ステージ4・感度計算の「解像度」軸専用）。

    `params` 自体は変更しない（別解像度用の複製を作って渡す）。キャッシュ付きの取得を
    通すので、DEM タイル自体は既にキャッシュ済みなら再取得は起きない。
    """
    alt = copy.copy(params)
    alt.resolution = level
    _resolve_level_samples(alt)   # 基準と同じ読み（B-339）
    return fetch_elevations_sync(alt)


# ============================================================
# 計算（スライダー変更時など随時呼び出し）
# ============================================================
def run_calculation(
    terrain: models.TerrainProfile,
    h_tx: float,
    h_rx: float,
    params: SimParams,
    rain_rate: float | None = None,
) -> models.LinkBudgetResult:
    """
    TerrainProfile と現在のアンテナ高から LinkBudgetResult を返す。
    GUI スレッドから直接呼んでよい（純粋計算のみ）。

    Args:
        rain_rate: None のとき params.rain_rate を使用。
                   グラフのスライダーから直接渡す場合は float を指定。
    """
    _rain = params.rain_rate if rain_rate is None else rain_rate
    prop   = models.calculate_propagation(
        terrain     = terrain,
        h_tx        = h_tx,
        h_rx        = h_rx,
        freq_mhz    = params.freq_mhz,
        veg_h       = params.veg_h,
        initial_k   = params.k_factor,
        diff_method = params.diff_method,
        env_type    = params.env_type,
        rain_rate   = _rain,
        profile     = params.calc_profile,
    )
    result = models.calculate_link_budget(
        prop     = prop,
        freq_mhz = params.freq_mhz,
        p_tx     = params.p_tx,
        gain_tx  = params.gain_tx,
        gain_rx  = params.gain_rx,
        sens     = params.sens,
    )
    # 🔑 判定の口は 1 つ（4.0 ステージ6・判断点 ②）＝語はここで載せ、単一・バッチ・条件探索・
    # 中継の各区間は `status` を読むだけ。
    result.verdict = verdict.judge(terrain, h_tx, h_rx, params, _rain, result.actual_margin)
    result.status = result.verdict.word
    return result


# ============================================================
# 保存パッケージ
# ============================================================
def save_package(
    terrain: models.TerrainProfile,
    result: models.LinkBudgetResult,
    params: SimParams,
    h_tx: float,
    h_rx: float,
    coord_format: str = "dd",
) -> str:
    """
    結果一式をタイムスタンプ付きディレクトリに保存する。
    保存先ディレクトリのパスを返す。

    coord_format は **人が読む report.txt の座標表記のみ**に効く（"dd"|"dms"）。
    settings.json は再読込のため常に DD（[[feedback-radiosim-rules]] のデータ=DD原則）。
    既定 DD なのでヘッドレス呼び出しは表示設定に非依存。
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    save_dir  = os.path.join(config.RESULTS_DIR, timestamp)
    os.makedirs(save_dir, exist_ok=True)

    _save_settings(params, h_tx, h_rx, save_dir)
    _save_terrain_csv(terrain, save_dir, params)
    _save_report(result, params, h_tx, h_rx, save_dir, coord_format, terrain)

    logger.info("Package saved: %s", save_dir)
    return save_dir


def _save_settings(
    params: SimParams,
    h_tx: float,
    h_rx: float,
    save_dir: str,
) -> None:
    settings = {
        "start"       : f"{params.lat_tx}, {params.lon_tx}",
        "end"         : f"{params.lat_rx}, {params.lon_rx}",
        "h_tx"        : h_tx,
        "h_rx"        : h_rx,
        "freq"        : params.freq_mhz,
        "p_tx"        : params.p_tx,
        "gain_tx"     : params.gain_tx,
        "gain_rx"     : params.gain_rx,
        "sens"        : params.sens,
        "veg_h"       : params.veg_h,
        "k_factor"    : params.k_factor,
        # 🔑 **入力（段階）と結果（点数）の両方を残す**（I-069）＝読み戻すのは
        # `resolution` の側（`config.select_sim` が拾うのはこちらだけ）。`samples`
        # は**その実行が実際に何点で刻んだか**の記録で、入力としては使われない。
        # ⚠️ **段階が無い実行（固定 N）では書かない**（B-137）＝空でも書くと、
        # 読み戻したときに「段階がある」側の枝へ落ちて**点数が別物になる**。
        # ⚠️ **これで「製品から再現できる」わけではない**（B-140＝この直しの申告が
        # 広すぎた）＝画面の「パラメータ読込」は `config.select_sim` を通り、
        # `samples` は `SIM_KEYS` に無いので捨てられる。固定 N を読み戻せるのは
        # `SimParams` を直に組む側（生成器・探針）だけ＝**入口は段階ただ 1 つ**
        # という I-069 の決定そのもの。
        **({"resolution": params.resolution} if params.resolution else {}),
        "samples"     : params.num,
        "diff_method" : params.diff_method,
        "env_type"    : params.env_type,
        "rain_rate"   : params.rain_rate,
        "dem_source"  : params.dem_source,
        # どの方式で計算したかの記録（`config.select_sim` は拾わない＝読み戻さない）。
        "calc_profile": params.calc_profile,
    }
    path = os.path.join(save_dir, "settings.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=4, ensure_ascii=False)


def _save_terrain_csv(
    terrain: models.TerrainProfile, save_dir: str, params: SimParams,
) -> None:
    # 3.4 ステージ1（I-147）＝**実際に使われたソース**を書く。`params.dem_source` は
    # 利用者が宣言ファイルから削除済みの値かもしれない（`fetch_elevations` は
    # `dem_sources.resolve()` で国土地理院へフォールバックして取得している）ので、
    # ここでも同じ解決を通し、実際に効いたソースの `source_id` と一致させる。
    source_id = dem_sources.resolve(params.dem_source).source_id
    digest = calc_profile.input_hash(params)
    path = os.path.join(save_dir, "terrain_profile.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        # 見出しは出力契約が単一ソース（→ core/output_contract.py）。
        writer.writerow(list(output_contract.TERRAIN_CSV_COLUMNS))
        for d, h in zip(terrain.d_km_axis, terrain.raw_elevs):
            # 🔴 **3.3 で `Elevation_m` の意味を変えた**（規約2＝3.2 で予告済み・
            # core/output_contract.py）＝取れなかった（nan）点は `0.0` ではなく
            # 空欄（CSV の空フィールド＝pandas は NaN として読む）を書く。
            unavailable = bool(np.isnan(h))
            writer.writerow([
                round(units.km_to_m(float(d)), 1),
                "" if unavailable else round(float(h), 2),
                "unavailable" if unavailable else source_id,
                params.calc_profile, digest,
            ])


def _format_dem_acquired_line(acquired: "tuple[str, str] | None") -> str:
    """`TerrainProfile.dem_acquired` を report.txt の1行にする（無ければ空文字）。

    同一日なら単一の日付、幅があれば "A to B" にする（経路が広域だとタイルが
    別日にまたがり得る）。
    """
    if acquired is None:
        return ""
    oldest, newest = acquired
    value = oldest if oldest == newest else f"{oldest} to {newest}"
    return f"DEM Acquired  : {value}\n"


def _format_dem_source_line(dem_source_id: str) -> str:
    """report.txt の「DEM ソース」出所刻印（3.4 ステージ1・I-147）。

    国土地理院のみだった 3.3 まではソース名を刻む意味が薄かった（唯一なので）。
    利用者が宣言ファイルで足したソースが計算に効き得るようになった以上、
    **どのソース（宣言のどの版）で計算したか**を成果物に残す必要がある。

    ⚠️ **外部ソースだけ宣言内容のハッシュを末尾に添える**（I-147 残り(a)）＝
    `source_id` を変えずに `dem_sources.toml` の URL・デコード方式だけ書き換えても
    別物と分かるように（`core/dem_sources.py:definition_fingerprint` と同じ値）。
    """
    src = dem_sources.resolve(dem_source_id)
    if src.source_id == dem_sources.GSI_DEM.source_id:
        return f"DEM Source    : {src.display_name} ({src.attribution})\n"
    fp = dem_sources.definition_fingerprint(src)
    return f"DEM Source    : {src.display_name} ({src.attribution}) [{fp}]\n"


def _save_report(
    result: models.LinkBudgetResult,
    params: SimParams,
    h_tx: float,
    h_rx: float,
    save_dir: str,
    coord_format: str = "dd",
    terrain: "models.TerrainProfile | None" = None,
) -> None:
    tx_site = coords.format_pair(params.lat_tx, params.lon_tx, coord_format)
    rx_site = coords.format_pair(params.lat_rx, params.lon_rx, coord_format)
    # ⚠️ **段階からではなく、実際に刻んだ点数から出す**（B-137）。
    spacing = effective_spacing(params)
    text = (
        "=== RADIO LINK REPORT ===\n\n"
        f"Date: {datetime.now()}\n\n"
        "[SITE INFO]\n"
        f"TX Site       : {tx_site}\n"
        f"RX Site       : {rx_site}\n"
        f"TX Height     : {h_tx:.1f} m\n"
        f"RX Height     : {h_rx:.1f} m\n\n"
        "[RADIO SETTINGS]\n"
        f"Frequency     : {params.freq_mhz} MHz\n"
        f"TX Power      : {params.p_tx} dBm\n"
        f"TX Ant. Gain  : {params.gain_tx} dBi\n"
        f"RX Ant. Gain  : {params.gain_rx} dBi\n"
        f"Sensitivity   : {params.sens} dBm\n\n"
        "[LINK BUDGET]\n"
        f"Diff Model    : {result.diff_method}\n"
        f"Env Type      : {result.env_type}\n"
        # 桁は `units.format_db` が単一ソース（0.1 dB＝持っている精度）。
        f"EIRP          : {units.format_db(result.eirp, unit='dBm')}\n"
        f"FSPL          : {units.format_db(result.fspl, unit='dB')}\n"
        f"Diffraction   : {units.format_db(result.diff_loss, unit='dB')}\n"
        f"Vegetation    : {units.format_db(result.veg_loss, unit='dB')}\n"
        f"Env Loss      : {units.format_db(result.env_loss, unit='dB')}\n"
        f"Rain Loss     : {units.format_db(result.rain_loss, unit='dB')}\n"
        f"Gas Loss      : {units.format_db(result.gas_loss, unit='dB')}\n"
        f"Total Loss    : {units.format_db(result.total_loss, unit='dB')}\n"
        f"RX Level      : {units.format_db(result.p_rx, unit='dBm')}\n"
        f"Sensitivity   : {units.format_db(params.sens, unit='dBm')}\n"
        f"Act Margin    : {units.format_db(result.actual_margin, unit='dB')}\n"
        f"Status        : {result.status}\n\n"
        "[ENVIRONMENT]\n"
        f"Initial K     : {params.k_factor:.2f}\n"
        f"F1 Obstruct   : {units.format_blocked_ratio(result.blocked_ratio)}\n"
        f"F1 Depth      : {units.format_f1_depth(result.blocked_ratio)}\n"
        f"Slant Dist    : {units.format_distance(result.slant_dist_km)}\n"
        # どれだけ細かく地形を見た答えなのか（I-069）。**段階だけでは足りない**
        # ＝天井に張り付くと「高」でも実効間隔は粗くなる（数字のほうが正典）。
        # ⚠️ 段階を経由しない実行（固定 N）は**段階を名乗らない**（B-137）。
        f"Terrain Res   : {params.resolution or '(fixed sample count)'}\n"
        # ⚠️ **「間隔」ではなく「刻み」**（B-150）＝段階を名乗る実行は DEM 画素の縁で
        # 刻むので等間隔ではない。出す数字は*画素の寸法*（→ `effective_spacing`）。
        f"Samples       : {params.num} "
        f"({units.format_spacing(spacing)} m "
        f"{'DEM pixel' if terrain_grid.samples_are_pixel_edges(params.resolution, params.num) else 'spacing'})"
        "\n"
        # DEM 取得の失敗率（3.2 ステージ7・ISSUES.md B-025 ③）＝CSV 出力契約の
        # `dem_fail_pct` と同じ単一ソース（`models.TerrainProfile.fail_pct`）。
        + (f"DEM Fail Rate : {units.format_fail_pct(terrain.fail_pct)}\n"
           if terrain is not None else "")
        # DEM の取得日（3.3 ステージ4e＝出所刻印の最後の要素）＝実行日（上の Date:）
        # ではなく、地形標本が実際に使ったタイルがいつキャッシュされたか。
        # 値は**標高を取った時点で確定し、地形と一緒に運ばれてきたもの**を読むだけ
        # （B-213）＝ここでタイルもキャッシュも引き直さない。
        + _format_dem_acquired_line(
            terrain.dem_acquired if terrain is not None else None)
        + _format_dem_source_line(params.dem_source)
        + "\n"
        # 「結果の取扱に関する補足」（3.0a1）＝HTML の帳票と**同じ 1 本**を引く
        # （report.txt だけ開示を持たない、が起きないように）。
        + disclosure.handling_text(
            models.scope_notes(
                params.freq_mhz,
                diff_method=result.diff_method,
                rain_rate=params.rain_rate,
                veg_h=params.veg_h,
                resolution=params.resolution,
                profile=params.calc_profile,
                reflection_off_plane=bool(getattr(result.verdict, "reflection_off_plane", False)),
                elev_deg=disclosure.verdict_elevations(result.verdict),
                gain_dbi=(params.gain_tx, params.gain_rx),
            ),
            dem_source_ids=params.dem_source,
            provenance=provenance_line([(params, terrain)]),
            verdicts=[result.verdict],
        )
    )
    path = os.path.join(save_dir, "report.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
