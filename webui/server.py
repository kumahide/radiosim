"""
webui/server.py
===============
新しい画面の **HTTP サーバー**＝`127.0.0.1` の空きのポートだけで待つ。

守り（試作 `experiments/ui_proto/common/server.py` から）:
- `Host` が `127.0.0.1:<port>` でなければ 403（DNS の付け替えで外のページから届くのを断つ）
- `/api/*` は起動ごとの鍵が要る＝`X-Token` の頭。`sendBeacon` の `/api/bye` だけは
  頭を付けられないので URL の `?t=<鍵>`
- 静的ファイルは `webui/static/` の外へ出ない（`normpath` して根で始まるか）
- 本文は 1 MiB まで（複数経路の表を丸ごと送る＝1 行 150 バイトほどで数千行）。ファイルの中身を
  受ける `/api/file/write` だけ 512 MiB まで

口:
    GET  /                       … `static/index.html`（`<title>` は `version.APP_NAME`・`<html lang>` は画面の言語＝`titled_page`）
    GET  /<静的ファイル>
    GET  /api/state?after=N      … 長いポーリング（変化の数が N を越えたら返る）
    POST /api/inputs             … `{"changes": {鍵: 値}}`＝変えた欄だけ。作業面（ステージ10a）は
                                   `"workspace": 面` と `"sheets": {面: 入力}`（面ごとに丸ごと）も
                                   受ける。窓を閉じるときだけ `"batch_rows": {"n", "rows"}`＝
                                   複数経路の表の直した行だけ（B-417・行数が違えば 400）。
                                   4 つのどれか 1 つは要る・形の誤りは 400
    POST /api/project/save       … 今の入力と面を `.rsproj` の文字列で返す `{"text", "name", "warnings"}`
                                   （ここでは書かない＝書くのは `/api/file/*`〔Windows〕か画面の Edge の API）
    POST /api/settings           … `{"key", "value"}`＝「設定」の枠の 1 項目を保存して効かせる
                                   `{"settings", "reload"}`（知らない鍵・選べる値の外は 400・I-257）
    POST /api/settings/load_sim  … `{"text"}`＝パラメータ読込（sim の鍵だけ）`{"message", "version"}`
    POST /api/settings/load_app  … `{"text"}`＝アプリ設定読込 `{"message", "settings", "reload"}`
                                   （読めない JSON は 422＋画面の 1 文・I-257 の C）
    POST /api/lang_template      … 訳のひな形を `USER_LANG_DIR` へ書いてフォルダを開く `{"message"}`
    POST /api/cache/breakdown    … 全キャッシュ削除の確認の中身（ソースが 2 つ以上なら選ばせる）
    POST /api/cache/delete       … `{"sources": [ID…] | null, "basemap": 真偽}` `{"message"}`
    POST /api/cache/form         … 「地図のキャッシュ」の枠（I-267・`webui/map_cache.py`）の字・ソース・色
    POST /api/cache/overlay      … `{"bounds", "zoom", "source"}`＝見えている範囲の取得済みのセルと外周
    POST /api/cache/ask          … `{"action", "bounds", "source"}`＝確かめの 1 文（上限を超えたら 422）
    POST /api/cache/start        … 取得・取り直しを背景で始める（走っている間の 2 本目は 409）
    POST /api/cache/progress     … 進み具合（終わった 1 文は 1 度だけ）
    POST /api/cache/cancel       … 取得を取り消す
    POST /api/cache/delete_area  … 見えている範囲の取得済みを消す（取得の最中は 409）
    POST /api/help/docs          … 説明書を開く（`webui/docs.py`・無ければ 422＋画面の 1 文）＝別窓で `/docs/…` を開く
    POST /api/help/check_updates … 更新の確認 `{"message"}`（答えを得られなければ 422）
    POST /api/help/diagnostics   … 診断パッケージの小区画の中身（字・項目・結果の一覧・名前）
    POST /api/help/diagnostics/zip … `{"facts": [..], "results": [..]}` → `{"zip"（base64）}`
                                   （一覧の外の名前は 400＝結果フォルダの外を読ませない）
    POST /api/project/open       … `{"text"}`＝`.rsproj` の本文で入力と面を差し替える（読めなければ 422）
    POST /api/sheet/csv          … 今の版の作業面の結果を出力契約の CSV で返す `{"text", "name"}`
                                   （全件そろっていなければ 409＋画面の 1 文 `message`）
    POST /api/sheet/kml          … 同じく KML（複数経路だけ・ほかの面は 409）。`{"item": 番号}` を
                                   送れば選んだ行の `path.kml`（その行が計算できていなければ 409）・
                                   送らなければ全件の `summary.kml`（I-263）
    POST /api/sheet/export       … `{"key"}`＝外から足した成果物（`webui/addons.py`・ステージ13a）`{"text", "name"}`
                                   （知らない鍵は 400・全件そろっていない・その面に無いは 409・
                                   書き手の失敗は 500＋画面の 1 文 `message`）
    POST /api/image/map          … 今の版の地図の PNG `{"png"（base64）, "name"}`（帳票と同じ絵＝
                                   判定が出る前は 409・背景が取れなければ 503＋画面の 1 文）
    GET  /tile/<src>/<z>/<x>/<y>.png … `dem.basemap_tile_png`
    GET  /docs/<名前>            … 最後に開いた説明書の一式（`docs.DocSite`・I-269）
    POST /api/file/pick_save     … `{"name", "ext", "desc"}`＝Windows の保存の画面を出す（B-424）
                                   `{"id", "path"}`（閉じたら `{"cancelled": true}`・もう 1 つ開いていれば 409）
    POST /api/file/write?id=<id> … 本文（中身そのもの）を選んだ先へ書く `{"path"}`（書けなければ 422）
    POST /api/file/pick_open     … `{"ext", "desc"}`＝Windows の開く画面を出して読む `{"text", "path"}`
                                   ＝Windows ではいつもこの 3 つ（組織のポリシーのある Edge はファイルの
                                   API・ダウンロード・選ぶ画面を断れる）。`/api/state` の最初の 1 回の
                                   `native_files` が偽（Windows の外）なら画面は Edge のファイルの API
    POST /api/bye?t=<鍵>          … 窓を閉じた。2 秒のうちに次のページが来なければ終わる
"""

from __future__ import annotations

import base64
import csv
import html
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from core import config
from core import dem
from core import dem_sources
from core import i18n
from core import models
from core import terrain_grid
from core import units
from core import version
from webui import addons
from webui import docs as docs_mod
from webui import exports
from webui import files as files_mod
from webui import map_cache
from webui import native_files
from webui import project_io
from webui import settings as settings_mod
from webui import sheets as sheets_mod
from webui import support
from webui.edge import Listener
from webui.sheets import SheetError
from webui.state import UnknownKeyError
from webui.worker import Worker

logger = logging.getLogger("radiosim")

STATIC_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
_MAX_BODY = 1024 * 1024
#: `/api/file/write` の本文（ファイルの中身そのもの＝帳票の束・診断の ZIP・地図の PNG）の上限
_MAX_FILE_BODY = 512 * 1024 * 1024
#: 選んだ保存先を覚えておく数（選んだのに書かなかった〔作れなかった〕分は古い順に捨てる）
_MAX_PICKS = 16
_POLL_TIMEOUT_S = 20.0
_LEAVE_GRACE_S = 2.0
_TILE_RE = re.compile(r"^/tile/([a-z0-9_]+)/(\d{1,2})/(\d{1,7})/(\d{1,7})\.png$")


#: 入力の列（Link 1.0 ステージ9a）＝(群の見出しの鍵, 欄の並び)。
#: 🔑 どの群も畳まない（I-265＝2026-12-06 経営者「たかが2項目を▶▼で隠す必要性を感じない」）。
#: 欄＝(入力の鍵, 欄の語の鍵, 吹き出しの鍵)。選択式の欄は `_choices` が選択肢を返す。
#: 🔑 `k_factor` は出さない（ステージ6 の決定④）＝入力の集合には残る（`state.AppState`）。
#: 🔑 端点と空中線高は出さない＝行（点）が持つ（Link 1.0 ステージ11j・I-263＝1 回線の面をなくし、
#: 左の列はどの面でも無線機と環境だけ）。条件探索のベースの端点は表の「ベース」行（`sheet_spec`）。
_FORM = (
    ("grp_radio_settings", (
        ("freq", "lbl_freq", "tip_freq"),
        ("p_tx", "lbl_p_tx", "tip_p_tx"),
        ("gain_tx", "lbl_gain_tx", "tip_gain_tx"),
        ("gain_rx", "lbl_gain_rx", "tip_gain_rx"),
        ("sens", "lbl_sens", "tip_sens"),
    )),
    ("grp_environment", (
        ("env_type", "lbl_env_type", "tip_env_type"),     # 利用者の仮定と名乗る（I-261）
        ("veg_h", "lbl_veg_h", "tip_veg_h"),
        ("rain_rate", "lbl_rain", "tip_rain_rate"),
    )),
    ("webui_grp_advanced", (
        ("diff_method", "lbl_diff_method", "tip_diff_method"),
        ("resolution", "lbl_resolution", "tip_resolution"),
        ("dem_source", "lbl_dem_source", None),
    )),
)

#: 空にしたとき座標の欄に薄字で出す書式の例（I-237＝2026-11-08 経営者の選択「座標の 2 欄だけ」）。
#: 左の列から座標の欄が無くなった（I-263）＝表の送信・受信座標の列（`sheet_spec` の `hint`）へ。
#: 数の欄は単位が語に・範囲が吹き出しにある＝付けない（⑧ 二度言わない）。
_HINTS = {"start": "webui_hint_start", "end": "webui_hint_end"}

#: 損失の内訳（入力の列の下）＝(見出しの鍵, 字の鍵, 単位)。上から足し引きの順。
_BREAKDOWN = (
    ("eirp", "pl_eirp", "dBm"),
    ("fspl", "pl_fspl", "dB"),
    ("diff_loss", "pl_diff_loss", "dB"),
    ("veg_loss", "pl_veg_loss", "dB"),
    ("env_loss", "pl_env_loss", "dB"),
    ("rain_loss", "pl_rain_loss", "dB"),
    ("gas_loss", "pl_gas_loss", "dB"),
    ("total_loss", "pl_total_loss", "dB"),
    ("gain_rx", "pl_rx_ant_g", "dBi"),
    ("p_rx", "pl_rx_level", "dBm"),
    ("sens", "pl_threshold", "dBm"),
    ("margin", "pl_act_margin", "dB"),
)

#: 内訳の主な数値の短い説明（I-261＝初めての人向け・指したときだけ出す）＝見出し → 字の鍵。
#: 🔑 説明を足しすぎない（⑧）＝式で言える 3 つだけ。損失の項は名前が意味を言う。
_BREAKDOWN_TIPS = {"eirp": "tip_pl_eirp", "fspl": "tip_pl_fspl", "margin": "tip_pl_margin"}

#: 距離の項目（リンクバジェットの下の別の表）＝(見出しの鍵, 字の鍵, 単位)。
#: リンクバジェットの足し引きの項ではないので、同じ表に混ぜない（2026-11-10 経営者の指示）。
_DISTANCES = (
    ("slant", "pl_slant_dist", "m"),
    ("horiz", "pl_horiz_dist", "m"),
)

#: アンテナの向きの項目（距離の表の下の別の表・B-436）＝(見出しの鍵, 字の鍵, 単位)。
#: 3.9 の帳票の「TX指向 (AZ/EL)」と同じ語。値は「真方位 / 仰角」の 1 つの字。
_AIMS = (
    ("aim_tx", "pl_aim_tx", "°"),
    ("aim_rx", "pl_aim_rx", "°"),
)


def _choices(key: str) -> "list[list[str]] | None":
    """選択式の欄の [値, 語] の並び。文字で打つ欄は None。"""
    if key == "env_type":
        return [[k, i18n.t(f"env_{k}")] for k in models.ENV_KEYS]
    if key == "diff_method":
        return [["bullington", i18n.t("diff_opt_bullington")],
                ["single", i18n.t("diff_opt_single")]]
    if key == "resolution":
        return [[k, i18n.t(f"res_{k}")] for k in terrain_grid.RESOLUTION_KEYS]
    if key == "dem_source":
        return [[s.source_id, s.display_name] for s in dem_sources.all_sources()]
    return None


def form() -> "list[dict[str, Any]]":
    """入力の列の表（JS はこれを並べるだけ＝欄の順と語をここ 1 か所で持つ）。

    - 選べる DEM ソースが 1 つなら DEM の欄を出さない（I-153）＝値は入力の集合に残る。
    - 吹き出しの鍵が無い欄は吹き出しを付けない。
    """
    groups = []
    for title, rows in _FORM:
        fields = []
        for key, label, tip in rows:
            options = _choices(key)
            if key == "dem_source" and options is not None and len(options) < 2:
                continue
            field: dict[str, Any] = {"key": key, "label": i18n.t(label)}
            if tip is not None:
                field["tip"] = i18n.t(tip)
            if options is not None:
                field["options"] = options
            else:
                field["mode"] = "decimal"
            fields.append(field)
        groups.append({"title": i18n.t(title).strip(), "fields": fields})
    return groups


def breakdown() -> "list[dict[str, Any]]":
    """損失の内訳の行の表（値は見出しの同じ名前の欄・桁は `units.DB_DECIMALS`）。"""
    rows = [{"name": n, "label": i18n.t(k), "unit": u, "digits": units.DB_DECIMALS}
            for n, k, u in _BREAKDOWN]
    for r in rows:
        if r["name"] in _BREAKDOWN_TIPS:
            r["tip"] = i18n.t(_BREAKDOWN_TIPS[r["name"]])
    return rows


def distances() -> "list[dict[str, Any]]":
    """距離の項目の行の表（値は見出しの同じ名前の欄）。

    見出しには整形済みの字（`units.format_distance`＝桁区切りあり）が載る＝`text` の行は
    JS が桁をそろえずそのまま出す。
    """
    return [{"name": n, "label": i18n.t(k), "unit": u, "text": True}
            for n, k, u in _DISTANCES]


def aims() -> "list[dict[str, Any]]":
    """アンテナの向きの項目の行の表（値は見出しの同じ名前の欄＝整形済みの字・B-436）。

    行を指すと出る説明＝真北が基準であることと、磁石のコンパスとのずれ（3.9 と同じ注記）。
    """
    tip = i18n.t("tip_aim")
    return [{"name": n, "label": i18n.t(k), "unit": u, "text": True, "tip": tip}
            for n, k, u in _AIMS]


def labels() -> "dict[str, str]":
    """画面の字の表（JS に日本語を直書きしない）。"""
    return {
        "budget": i18n.t("panel_link_budget"),
        "distance": i18n.t("webui_distance"),
        "aim": i18n.t("webui_aim"),
        "computing": i18n.t("webui_computing"),
        "fetching_pct": i18n.t("status_fetching_pct"),
        "input": i18n.t("webui_input"),
        "terrain": i18n.t("webui_no_terrain"),
        "error": i18n.t("webui_error"),
        # 計算の処理とのつながり（B-388）＝帯の語と理由の 1 文
        "link_word": i18n.t("webui_link_word"),
        "link_down": i18n.t("webui_link_down"),
        "link_stale": i18n.t("webui_link_stale"),
        "link_unsent": i18n.t("webui_link_unsent"),
        "link_rejected": i18n.t("webui_link_rejected"),
        "save_unsent": i18n.t("webui_save_unsent"),
        "profile_later": i18n.t("webui_profile_later"),
        "auto_calc": i18n.t("webui_auto_calc"),          # 実行ボタンは無い（I-261）＝行を選ぶ前の断面図に
        # 判定の帯（語の横の数・前提を振った幅）
        "margin": i18n.t("pl_act_margin"),
        "p_rx": i18n.t("pl_rx_level"),
        "row_range": i18n.t("webui_row_range"),          # 作業面の選んだ行（B-384）
        "calc_profile": i18n.t("webui_calc_profile"),    # 計算方式を常に名乗る（B-383）
        "calc_profile_v1": i18n.t("webui_calc_profile_v1"),
        "scope_summary": i18n.t("webui_scope_summary"),  # この結果の前提（B-393）
        # 断面図（帳票と同じ語＝成果物の語を画面でも使う）
        "legend_terrain": i18n.t("legend_terrain"),
        "legend_vegetation": i18n.t("legend_vegetation"),
        "legend_los": i18n.t("legend_los"),
        "legend_fresnel": i18n.t("legend_fresnel"),
        "dist_axis": i18n.t("graph_dist_axis"),
        "alt_axis": i18n.t("graph_alt_axis"),
        # 地図から地点を置くメニュー（3 つの面とも）＝TX／RX は旧画面の右クリックのメニューと同じ語
        "place_tx": i18n.t("map_menu_place_tx"),
        "place_rx": i18n.t("map_menu_place_rx"),
        "map_new_row": i18n.t("webui_map_new_row"),
        "map_point_limit": i18n.t("webui_map_point_limit"),
        # 作業面（ステージ10c）＝旧画面と同じ語を使う（成果物と取扱説明書の語に合わせる）
        "sheet_progress": i18n.t("webui_sheet_progress"),
        "pick_row": i18n.t("webui_pick_row"),
        "col_verdict": i18n.t("webui_col_verdict"),
        # 表の読み取り（I-259）＝左の列は共通設定・帯は全体の集計・断面図は選んだ行と名乗る
        "common_settings": i18n.t("webui_common_settings"),
        "results": i18n.t("webui_results"),              # 左の列の下半分＝選んだ行の結果（設定と分ける）
        "band_all_batch": i18n.t("webui_band_all_batch"),
        "band_all_scenario": i18n.t("webui_band_all_scenario"),
        "band_all_multihop": i18n.t("webui_band_all_multihop"),
        "profile_selected": i18n.t("webui_profile_selected"),
        # 長い処理の終わりの知らせ（I-236）＝窓の題の頭の印と、ブラウザの通知の 1 文
        "title_done": i18n.t("webui_title_done"),
        "title_failed": i18n.t("webui_title_failed"),
        "notify_sheet_done": i18n.t("webui_notify_sheet_done"),
        "notify_sheet_failed": i18n.t("webui_notify_sheet_failed"),
        "notify_cache_done": i18n.t("webui_notify_cache_done"),
        "notify_cache_failed": i18n.t("webui_notify_cache_failed"),
        # 画面の大きさ・キーボード・読み上げ（I-260）
        "split_lower": i18n.t("webui_split_lower"),
        "split_sheet": i18n.t("webui_split_sheet"),
        "cell_label": i18n.t("webui_cell_label"),
        "profile_alt": i18n.t("webui_profile_alt"),
        "add_row": i18n.t("btn_add_row"),
        "del_row": i18n.t("menu_del"),
        "del_target": i18n.t("webui_del_target"),  # 削除のボタンが消す対象を名乗る（B-389）
        # 複数経路の選んだ行を条件探索で調べる（I-270）＝写すのは端点と空中線高だけ。行だけの上書きの名前
        "to_scenario": i18n.t("webui_to_scenario"),
        "to_scenario_done": i18n.t("webui_to_scenario_done"),
        "to_scenario_rest": i18n.t("webui_to_scenario_rest"),
        "list_sep": i18n.t("webui_list_sep"),
        "import_csv": i18n.t("btn_import_csv"),
        # `.rsproj` の開く・保存（ステージ10d）＝旧画面のメニューと同じ語
        "open_project": i18n.t("menu_open_project"),
        "save_project": i18n.t("menu_save_project"),
        "proj_filetype": i18n.t("proj_filetype"),
        "proj_saved": i18n.t("proj_saved"),
        # 作業面の成果物の保存（ステージ10d）
        "save_csv": i18n.t("webui_save_csv"),
        "save_kml": i18n.t("webui_save_kml"),
        "save_path_kml": i18n.t("webui_save_path_kml"),  # 選んだ行の `path.kml`（I-263）
        "no_path_kml": i18n.t("webui_no_path_kml"),
        "save_map_png": i18n.t("webui_save_map_png"),
        "save_profile_png": i18n.t("webui_save_profile_png"),
        "no_profile": i18n.t("webui_no_profile"),
        "file_saved": i18n.t("webui_file_saved"),
        "export_busy": i18n.t("webui_export_busy"),      # 外から足した成果物（13a）を作っている間
        "tab_compare": i18n.t("scn_tab_compare"),
        "tab_sweep": i18n.t("scn_tab_sweep"),
        "add_cond": i18n.t("scn_add_cond"),
        "del_cond": i18n.t("scn_del_cond"),
        "base": i18n.t("scn_base"),
        "cond_n": i18n.t("scn_cond_n"),
        "axis": i18n.t("scn_axis"),
        "from": i18n.t("scn_from"),
        "to": i18n.t("scn_to"),
        "points": i18n.t("scn_points"),
        "add_point": i18n.t("mh_add_point"),
        "del_point": i18n.t("mh_del_point"),
        "route_id": i18n.t("mh_route_id"),
        "note": i18n.t("col_note"),
        "waypoints": i18n.t("mh_waypoints").strip(),
        "hops": i18n.t("mh_hops_group").strip(),
        "hint_inherit": i18n.t("mh_hint_inherit"),
        "section": i18n.t("mh_col_section"),
    }


#: 作業面の切り替え（上の並び）＝(面, 語の鍵)。並びは `sheets.WORKSPACES` と同じ（試験が縛る）。
_WORKSPACE_LABELS = (
    ("batch", "batch_window_title"),
    ("scenario", "scn_mode"),
    ("multihop", "mh_window_title"),
)

#: 複数経路の表に出す列（旧画面の表と同じ 9 列）。CSV のほかの列（実測など）は表に出さず持つだけ。
_BATCH_SHOWN = ("id", "start", "end", "h_tx", "h_rx", "freq", "gain_tx", "gain_rx", "note")

#: 中継の点の欄と区間の欄＝(面の入力の鍵, 語の鍵)。
_WAYPOINT_COLS = (("name", "mh_col_name"), ("coord", "mh_col_coord"), ("h", "mh_col_height"))
_HOP_COLS = (("freq", "col_freq"), ("gain_tx", "col_gain_tx"), ("gain_rx", "col_gain_rx"))

#: 条件探索の上書きと掃引の軸の単位（I-259＝列見出しと開始・終了に付ける）。字の鍵 `scn_axis_*` は
#: 帳票にも出る語なので替えず、画面が後ろに単位を足す。単位の無い軸（選択式・ライス K）は載せない。
_AXIS_UNITS = {
    "freq_mhz": "MHz", "p_tx": "dBm", "gain_tx": "dBi", "gain_rx": "dBi", "sens": "dBm",
    "h_tx": "m", "h_rx": "m", "veg_h": "m", "rain_rate": "mm/h",
}

#: 条件探索の上書きの鍵 → 選択式の欄（入力の列と同じ選択肢）。
_OVERRIDE_CHOICES = {"env_type": "env_type", "diff_method": "diff_method"}
#: 条件探索の上書きの鍵のうち、入力の集合と名前が違うもの（`scenario._apply` の読み替えと同じ）。
_OVERRIDE_INPUTS = {"freq_mhz": "freq"}


def sheet_spec() -> "dict[str, Any]":
    """作業面の切り替えと表の列（JS はこれを並べるだけ＝列の順と語をここ 1 か所で持つ）。"""
    from core import scenario as scn

    def cols(pairs: "tuple[tuple[str, str], ...]") -> "list[dict[str, str]]":
        return [{"key": k, "label": i18n.t(lab)} for k, lab in pairs]

    compare = []
    for key in scn.OVERRIDABLE:
        # `input`＝基準の行に出す入力の集合の鍵（空欄の薄字にも使う）
        col: dict[str, Any] = {"key": key, "label": i18n.t(f"scn_axis_{key}"),
                               "input": _OVERRIDE_INPUTS.get(key, key)}
        if key in _OVERRIDE_CHOICES:
            col["options"] = _choices(_OVERRIDE_CHOICES[key])
        compare.append(col)
    def hinted(columns: "list[dict[str, str]]") -> "list[dict[str, str]]":
        for c in columns:                                # 座標の列に書式の例（I-237）
            if c["key"] in _HINTS:
                c["hint"] = i18n.t(_HINTS[c["key"]])
        return columns

    return {
        "workspaces": [{"key": k, "label": i18n.t(lab)} for k, lab in _WORKSPACE_LABELS],
        "batch": hinted(cols(tuple((k, f"col_{k}") for k in _BATCH_SHOWN))),
        # 条件探索の「ベース」行の端点と空中線高（I-263）＝入力の集合の鍵へ書く（列の語は複数経路と同じ）
        "base_ends": hinted(cols(tuple((k, f"col_{k}") for k in sheets_mod.ENDPOINT_KEYS))),
        # 複数経路の行だけが持てる上書きの名前（I-270＝条件探索へ写さないものを 1 文で知らせる）
        "row_overrides": {"freq": i18n.t("scn_axis_freq_mhz"), "gain_tx": i18n.t("scn_axis_gain_tx"),
                          "gain_rx": i18n.t("scn_axis_gain_rx"),
                          "feeder_loss_db": i18n.t("webui_feeder_loss"),
                          "env_class": i18n.t("scn_axis_env_type")},
        "compare": compare,
        "sweep_axes": [[k, i18n.t(f"scn_axis_{k}")] for k in scn.SWEEP_AXES],
        "units": dict(_AXIS_UNITS),
        "waypoints": cols(_WAYPOINT_COLS),
        "hops": cols(_HOP_COLS),
        # 足すボタンを止める数（越えた本文はサーバーが 400 で断る＝画面は手前で止める）
        "limits": {"compare": scn.MAX_COMPARE_CONDITIONS, "waypoints": sheets_mod.MAX_WAYPOINTS},
    }


def resolve_static(path: str, root: str = STATIC_ROOT) -> "str | None":
    """URL の道 → `root` の下のファイル。外へ出る道・無いファイルは None。"""
    rel = path.lstrip("/") or "index.html"
    full = os.path.normpath(os.path.join(root, rel))
    if not full.startswith(os.path.normpath(root) + os.sep):
        return None
    return full if os.path.isfile(full) else None


_TITLE_RE = re.compile(rb"<title>[^<]*</title>")
#: `Content-Length` の値＝数字だけ（B-430）
_DIGITS_RE = re.compile(r"[0-9]{1,12}")
_HTML_TAG_RE = re.compile(rb"<html(?=[\s>])[^>]*>")


def titled_page(page: bytes) -> bytes:
    """`index.html` の `<title>`（＝Edge の窓の題）を `version.APP_NAME` にし、`<html lang>` を画面の言語にする。

    Pro は起動の最初に `version.set_app_name` で名前を差し替える＝静的なファイルは Lite の名前のまま（ステージ11c）。
    `lang` が無いと Edge が字から言語を推し、自分の言語と違えば翻訳の吹き出しを出す（B-401）。
    言語を替えると画面は読み直す（`app.js` の `location.reload`）ので、配るたびに今の言語を書けば足りる。
    ただし Edge は名乗りより字の中身の判定を優先することがあり、日本語の画面でも吹き出しが出た
    （B-402）＝アプリの画面は訳すものではないので `translate="no"` も付ける（`index.html` の
    `<meta name="google" content="notranslate">` と対）。
    """
    title = "<title>" + html.escape(version.APP_NAME) + "</title>"
    page = _TITLE_RE.sub(title.encode("utf-8"), page, count=1)
    tag = '<html lang="' + html.escape(i18n.t("html_lang")) + '" translate="no">'
    return _HTML_TAG_RE.sub(tag.encode("utf-8"), page, count=1)


class WebServer:
    """サーバー本体。`serve_forever` は呼び出し側のスレッドで回す。"""

    def __init__(self, worker: Worker, *, basemap: str = "pale",
                 on_quit: "Callable[[], None] | None" = None,
                 tile: "Callable[..., tuple[str, bytes | None]]" = dem.basemap_tile_png,
                 map_png: "Callable[[list, str, str], bytes | None]" = exports.map_png,
                 listener: "Listener | None" = None,
                 app_cfg: "dict[str, str] | None" = None,
                 opener: "Callable[[str], None] | None" = None,
                 doc_window: "Callable[[str], object] | None" = None,
                 dialogs: "native_files.Dialogs | None" = None) -> None:
        self.worker = worker
        #: Windows の保存・開く画面（B-424＝組織のポリシーのある Edge はファイルの API を断れる）
        #: ＝試験は偽物を渡す。`available` が偽なら画面は Edge のファイルの API に任せる
        self.dialogs = dialogs if dialogs is not None else native_files.Dialogs()
        #: 保存の画面で選んだ先＝`{鍵: フルパス}`（選ぶ→作る→書くの間だけ・`_MAX_PICKS` まで）
        self._picks: "dict[str, str]" = {}
        self._picks_lock = threading.Lock()
        #: フォルダや文書を開く（訳のひな形・説明書）＝試験は偽物を渡す
        self.opener: "Callable[[str], None]" = opener or getattr(os, "startfile", lambda p: None)
        #: 文書を Edge のアプリモードの別窓で開く（I-269・`webui/__main__.py` が渡す）。
        #: 無い・起こせない（OSError）ときは `opener`（既定のブラウザ）へ URL を渡す
        self.doc_window = doc_window
        #: 最後に開いた文書の一式（`/docs/…` で配る）
        self.doc_site: "docs_mod.DocSite | None" = None
        #: アプリの設定（`config.load_config()` の写し）＝「設定」の枠が書き換えて保存する
        self.app_cfg: dict[str, str] = app_cfg if app_cfg is not None else {}
        self._settings_lock = threading.Lock()
        #: 「地図のキャッシュ」の枠の背景の取得（I-267）＝走るのはいつも 1 本
        self.cache_job = map_cache.CacheJob(on_change=lambda: self.worker.forget_terrain())
        lis = listener or Listener()
        self.token = lis.token
        self.basemap = basemap
        self._on_quit = on_quit
        self._tile = tile
        self._map_png = map_png
        self._page_serial = 0
        self._serial_lock = threading.Lock()
        #: 開いた `.rsproj` の案件名とメモ（画面に欄は無い＝保存で持ち越すだけ）
        self.project_meta: dict[str, str] = {}
        self.httpd = ThreadingHTTPServer(lis.address, _make_handler(self), bind_and_activate=False)
        self.httpd.socket.close()                        # 先に待ち始めた受け口へ差し替える
        self.httpd.socket = lis.sock
        self.httpd.server_address = lis.address
        self.httpd.server_name, self.httpd.server_port = lis.address
        self.httpd.daemon_threads = True
        self.port = lis.address[1]

    def map_image(self, selected: "int | None" = None) -> "tuple[int, dict[str, Any]]":
        """今の版の地図の PNG（`/api/image/map` の `(状態, 本文)`）。

        `selected`＝画面で選んだ件（条件探索の 1 本の語と名前を画面に合わせる・B-391）。
        絵の上の帯に計算方式を書く（B-394＝画面の帯と同じ語）。
        """
        version, inputs = self.worker.state.snapshot()
        head = self.worker.state.headline()
        lines = exports.map_lines(head, selected) if head.get("version") == version else None
        if lines is None:
            return 409, {"message": i18n.t("webui_no_result")}
        caption = i18n.t("webui_calc_profile").format(id=inputs.get("calc_profile", ""))
        png = self._map_png(lines, self.basemap, caption)
        if png is None:
            return 503, {"message": i18n.t("html_map_unavailable")}
        return 200, {"png": base64.b64encode(png).decode("ascii"), "name": "map.png"}

    def sheet_export(self, key: Any) -> "tuple[int, dict[str, Any]]":
        """外から足した成果物（`webui/addons.py`・ステージ13a）の `(状態, 本文)`。"""
        export = addons.find(key)
        if export is None:
            return 400, {"error": "unknown export"}
        got = self.worker.sheet_run()
        if got is None:                                  # 計算中・入力待ち・古い版
            return 409, {"message": i18n.t("webui_no_result")}
        if got[0] not in export.workspaces:
            return 409, {"message": i18n.t("webui_export_not_here")}
        with self._settings_lock:
            coord_format = self.app_cfg.get("coord_format", "dd")
        ctx = addons.ExportContext(project_name=self.project_meta.get("project_name", ""),
                                   memo=self.project_meta.get("memo", ""),
                                   basemap=self.basemap, coord_format=coord_format)
        try:
            text = export.write(got[0], got[1], ctx)
        except Exception as e:                           # 書き手の失敗＝画面に 1 文（traceback はログへ）
            logger.exception("webui: 成果物 %s を作れない", export.key)
            return 500, {"message": i18n.t("webui_export_failed").format(error=e)}
        return 200, {"text": text, "name": export.filenames[got[0]]}

    @property
    def url(self) -> str:
        """Edge に渡す URL（鍵は断片＝サーバーへは送られない・JS が読む）。"""
        return f"http://127.0.0.1:{self.port}/#{self.token}"

    def host_ok(self, host: "str | None") -> bool:
        return host == f"127.0.0.1:{self.port}"

    def page_seen(self) -> None:
        with self._serial_lock:
            self._page_serial += 1

    def page_left(self) -> None:
        """窓が閉じた（または読み直した）。2 秒のうちに次のページが来なければ終わる。"""
        with self._serial_lock:
            seen = self._page_serial

        def check() -> None:
            with self._serial_lock:
                if self._page_serial != seen:
                    return                               # 読み直しだった
            self.quit()

        timer = threading.Timer(_LEAVE_GRACE_S, check)
        timer.daemon = True
        timer.start()

    def quit(self) -> None:
        if self._on_quit is not None:
            self._on_quit()
        threading.Thread(target=self.httpd.shutdown, daemon=True).start()

    def state_payload(self, after: int, timeout: float = _POLL_TIMEOUT_S) -> "dict[str, Any]":
        snap = self.worker.state.wait(after, timeout)
        if after == 0:                                   # 最初の 1 回だけ字の表を付ける
            snap["labels"] = labels()
            snap["form"] = form()
            snap["breakdown"] = breakdown()
            snap["distances"] = distances()
            snap["aims"] = aims()
            snap["sheet_spec"] = sheet_spec()
            snap["db_digits"] = units.DB_DECIMALS
            snap["basemap"] = self.basemap_payload()
            snap["settings"] = self.settings_payload()
            snap["sheet_exports"] = addons.payload(i18n.t)   # 外から足した成果物（13a・無ければ空）
            snap["native_files"] = bool(self.dialogs.available)   # 保存・開くは Windows の画面（B-424）
        return snap

    # ---- Windows の保存・開く画面（B-424） ------------------------------------
    def _dialog_args(self, body: "dict[str, Any]") -> "tuple[str, str] | None":
        ext, desc = body.get("ext"), body.get("desc", "")
        if not isinstance(ext, str) or not native_files.valid_ext(ext) or not isinstance(desc, str):
            return None
        return ext, desc

    def pick_save(self, body: "dict[str, Any]") -> "tuple[int, dict[str, Any]]":
        """`/api/file/pick_save`＝保存の画面を出す。選んだら `{"id", "path"}`・閉じたら `{"cancelled"}`。
        書くのは `write_picked`（作るのに時間のかかるものは、選んでから作る）。"""
        args = self._dialog_args(body)
        if args is None or not isinstance(body.get("name", ""), str):
            return 400, {"error": "bad body"}
        try:
            path = self.dialogs.ask_save(body.get("name", ""), *args)
        except native_files.DialogBusy:
            return 409, {"message": i18n.t("webui_file_busy")}
        except native_files.DialogError as e:
            return 422, {"message": i18n.t("webui_file_dialog_failed").format(error=e)}
        if path is None:
            return 200, {"cancelled": True}
        key = secrets.token_urlsafe(12)
        with self._picks_lock:
            self._picks[key] = path
            while len(self._picks) > _MAX_PICKS:         # 選んだのに書かなかった分（作れなかった）
                self._picks.pop(next(iter(self._picks)))
        return 200, {"id": key, "path": path}

    def write_picked(self, key: str, data: bytes) -> "tuple[int, dict[str, Any]]":
        """`/api/file/write?id=鍵`＝選んだ先へ本文をそのまま書く（鍵は 1 回きり）。"""
        with self._picks_lock:
            path = self._picks.pop(key, None)
        if path is None:
            return 400, {"error": "unknown id"}
        try:
            native_files.write_bytes(path, data)
        except native_files.DialogError as e:
            return 422, {"message": i18n.t("webui_file_write_failed").format(error=e)}
        return 200, {"path": path}

    def drop_picked(self, key: str, error: str) -> "tuple[int, dict[str, Any]]":
        """本文を読み切れなかった `/api/file/write`（長さが不正・上限超え・途中で切れた）＝何も書かずに
        鍵を捨てる（B-425・B-427）。`error` は画面の 1 文に埋める訳。"""
        with self._picks_lock:
            path = self._picks.pop(key, None)
        if path is None:
            return 400, {"error": "unknown id"}
        return 413, {"message": i18n.t("webui_file_write_failed").format(error=error)}

    def pick_open(self, body: "dict[str, Any]") -> "tuple[int, dict[str, Any]]":
        """`/api/file/pick_open`＝開く画面を出して読む。`{"text", "path"}`・閉じたら `{"cancelled"}`。"""
        args = self._dialog_args(body)
        if args is None:
            return 400, {"error": "bad body"}
        try:
            path = self.dialogs.ask_open(*args)
        except native_files.DialogBusy:
            return 409, {"message": i18n.t("webui_file_busy")}
        except native_files.DialogError as e:
            return 422, {"message": i18n.t("webui_file_dialog_failed").format(error=e)}
        if path is None:
            return 200, {"cancelled": True}
        try:
            text = native_files.read_text(path)
        except native_files.DialogError as e:
            return 422, {"message": i18n.t("webui_file_read_failed").format(error=e)}
        return 200, {"text": text, "path": path}

    def basemap_payload(self) -> "dict[str, Any]":
        """画面の地図のタイルの元＝`{id, attribution, max_zoom}`（起動時と背景地図を替えたとき）。"""
        return {"id": self.basemap, "attribution": exports.map_attribution(self.basemap),
                "max_zoom": dem.basemap_max_zoom(self.basemap)}

    def settings_payload(self) -> "dict[str, Any]":
        with self._settings_lock:
            return settings_mod.payload(self.app_cfg)

    def apply_setting(self, key: Any, value: Any) -> "tuple[int, dict[str, Any]]":
        """`/api/settings` の `(状態, 本文)`。知らない鍵・選べる値の外は 400。"""
        if not isinstance(key, str):
            return 400, {"error": "bad body"}
        with self._settings_lock:
            try:
                reload = settings_mod.apply(self.app_cfg, key, value)
            except settings_mod.SettingError as e:
                return 400, {"error": str(e)}
            body = {"settings": settings_mod.payload(self.app_cfg), "reload": reload}
            if key == "basemap_layer":                   # 地図の PNG（`map_image`）もこの値を読む
                self.basemap = self.app_cfg[key]
                body["basemap"] = self.basemap_payload()
            return 200, body


    def open_docs(self) -> None:
        """説明書を開く（I-269）＝描いた一式を `/docs/…` で配り、アプリと同じ見た目の別窓で開く。
        `markdown` が無い・描けないときは `.md` を OS の既定のアプリで開く。"""
        got = docs_mod.load_docs()
        if isinstance(got, str):
            self.opener(got)
            return
        self.doc_site = got
        url = f"http://127.0.0.1:{self.port}/docs/{got.entry}"
        if self.doc_window is not None:
            try:
                self.doc_window(url)
                return
            except OSError as e:                         # Edge を起こせない＝既定のブラウザへ
                logger.warning("webui: 文書の窓を起こせない: %s", e)
        self.opener(url)

    def file_action(self, path: str, body: "dict[str, Any]") -> "tuple[int, dict[str, Any]]":
        """「設定」の枠の「ファイル」の口（I-257 の C）。失敗は 422＋画面の 1 文 `message`。"""
        text = body.get("text")
        try:
            if path == "/api/settings/load_sim":
                if not isinstance(text, str):
                    return 400, {"error": "bad body"}
                version = self.worker.submit(files_mod.sim_changes(text))
                return 200, {"message": i18n.t("dlg_settings_ok"), "version": version}
            if path == "/api/settings/load_app":
                if not isinstance(text, str):
                    return 400, {"error": "bad body"}
                values = config.select_app(files_mod.load_object(text))
                with self._settings_lock:
                    applied, reload = settings_mod.apply_many(self.app_cfg, values)
                    if applied:
                        self.basemap = self.app_cfg.get("basemap_layer", self.basemap)
                    payload = settings_mod.payload(self.app_cfg)
                word = "dlg_app_settings_ok" if applied else "dlg_app_settings_none"
                return 200, {"message": i18n.t(word), "settings": payload, "reload": reload,
                             "basemap": self.basemap_payload()}
            if path == "/api/lang_template":
                return 200, {"message": files_mod.write_lang_template(self.opener)}
            if path == "/api/cache/breakdown":
                return 200, files_mod.cache_breakdown()
            if path == "/api/cache/delete":
                ids = body.get("sources")
                if not (ids is None or (isinstance(ids, list) and all(isinstance(i, str) for i in ids))):
                    return 400, {"error": "bad body"}
                return 200, {"message": files_mod.cache_delete(ids, bool(body.get("basemap", True)))}
            if path in _CACHE_PATHS:
                return 200, _CACHE_PATHS[path](self, body)
            if path == "/api/help/docs":
                self.open_docs()
                return 200, {"message": ""}
            if path == "/api/help/check_updates":
                with self._settings_lock:
                    cfg = dict(self.app_cfg)
                return support.check_updates(cfg)
            if path == "/api/help/diagnostics":
                return 200, support.diagnostics_form()
            if path == "/api/help/diagnostics/zip":
                return support.diagnostics_zip(body.get("facts"), body.get("results"))
        except files_mod.FileError as e:
            return 422, {"message": str(e)}
        except map_cache.CacheRequestError as e:
            return e.code, e.body
        return 404, {"error": "not found"}


#: 「地図のキャッシュ」の枠の口（I-267・`webui/map_cache.py`）。
_CACHE_PATHS: "dict[str, Callable[[WebServer, dict[str, Any]], dict[str, Any]]]" = {
    "/api/cache/form": lambda app, body: map_cache.form(),
    "/api/cache/overlay": lambda app, body: map_cache.overlay(body),
    "/api/cache/ask": lambda app, body: map_cache.ask(body),
    "/api/cache/start": lambda app, body: app.cache_job.start(body),
    "/api/cache/progress": lambda app, body: app.cache_job.progress(),
    "/api/cache/cancel": lambda app, body: app.cache_job.cancel(),
    "/api/cache/delete_area": lambda app, body: app.cache_job.delete(body),
}

#: `file_action` が受ける口。
_FILE_PATHS = frozenset({*_CACHE_PATHS, "/api/settings/load_sim", "/api/settings/load_app",
                         "/api/lang_template", "/api/cache/breakdown", "/api/cache/delete",
                         "/api/help/docs", "/api/help/check_updates", "/api/help/diagnostics",
                         "/api/help/diagnostics/zip"})


def _make_handler(app: WebServer) -> type:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "RadioSim"
        _raw: "bytes | None" = None                      # その要求の本文＝`do_POST` の頭で読む

        def log_message(self, format: str, *args: Any) -> None:   # noqa: A002
            logger.debug("webui: " + format, *args)

        # ---- 応答 ----------------------------------------------------------
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: Any) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _deny(self) -> None:
            self.close_connection = True                 # 断った相手とは続けない
            self._send(403, b"forbidden", "text/plain; charset=utf-8")

        def _token_ok(self, query: dict) -> bool:
            given = self.headers.get("X-Token") or (query.get("t") or [""])[0]
            return secrets.compare_digest(given, app.token)

        def _read_raw(self) -> "bytes | None":
            """本文を、どの口へ振り分けるより先に読み切る（B-411）。

            読まずに応答すると 2 つ壊れる＝①閉じる口〔403〕は、受け口に本文が残ったまま閉じるので
            Windows がリセットを送り、送り手が応答を読む前に `WinError 10053` で切られる
            ②閉じない口〔404・`/api/bye`・長さの不正〕は、残った本文が同じ接続の次の要求として読まれる。
            読めない長さ（不正・上限超え）は None＝接続を閉じる。宣言より短く切れた本文も None
            （B-427＝切れた中身で保存先を上書きしない）。訳は `_raw_error`。
            """
            self._raw_error = ""
            if self.headers.get("Transfer-Encoding"):    # 分割送り（chunked）は読まない＝空と取り違えない（B-428）
                self.close_connection = True
                self._raw_error = "Transfer-Encoding not supported"
                return None
            lengths = self.headers.get_all("Content-Length") or []
            if not lengths and urlsplit(self.path).path == "/api/file/write":
                self.close_connection = True             # 長さの無い中身を空のファイルとして書かない（B-428）
                self._raw_error = "no Content-Length"
                return None
            # 長さは数字だけの 1 つ（B-430＝空の値・符号・`1_0`・2 つの見出しを長さと読まない）
            if not lengths:
                n = 0
            elif len(lengths) == 1 and _DIGITS_RE.fullmatch(lengths[0]):
                n = int(lengths[0])
            else:
                n = -1
            # ファイルの中身そのものを受ける口だけ上限を広げる（B-424）
            limit = _MAX_FILE_BODY if urlsplit(self.path).path == "/api/file/write" else _MAX_BODY
            if n < 0 or n > limit:
                self.close_connection = True
                self._raw_error = f"> {limit // (1024 * 1024)} MiB" if n > limit else "bad Content-Length"
                return None
            data = self.rfile.read(n)
            if len(data) != n:                           # 送り手が途中で切れた
                self.close_connection = True
                self._raw_error = f"incomplete body ({len(data)}/{n} bytes)"
                return None
            return data

        def _body(self) -> "dict | None":
            if self._raw is None:
                return None
            try:
                obj = json.loads(self._raw or b"{}")
            except ValueError:
                return None
            return obj if isinstance(obj, dict) else None

        # ---- GET -----------------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            if not app.host_ok(self.headers.get("Host")):
                return self._deny()
            parts = urlsplit(self.path)
            query = parse_qs(parts.query)
            if parts.path == "/api/state":
                if not self._token_ok(query):
                    return self._deny()
                try:
                    after = int((query.get("after") or ["0"])[0])
                except ValueError:
                    after = 0
                if after == 0:
                    app.page_seen()
                return self._json(200, app.state_payload(after))
            if parts.path == "/api/profile":
                if not self._token_ok(query):
                    return self._deny()
                try:
                    version = int((query.get("v") or [""])[0])
                    item = int((query.get("item") or [""])[0])
                except ValueError:
                    return self._json(400, {"error": "bad query"})
                shape = app.worker.profile_for(version, item)
                if shape is None:                        # 版が古い・その件に地形が無い
                    return self._json(404, {"error": "no profile"})
                return self._json(200, {"version": version, "item": item, "profile": shape})
            m = _TILE_RE.match(parts.path)
            if m:
                return self._serve_tile(m)
            if parts.path.startswith("/api/"):
                return self._deny()
            if parts.path.startswith("/docs/"):          # 説明書の一式（I-269）＝載った名前だけ
                got = app.doc_site.get(parts.path[len("/docs/"):]) if app.doc_site else None
                if got is None:
                    return self._send(404, b"not found", "text/plain; charset=utf-8")
                return self._send(200, *got)
            full = resolve_static(parts.path)
            if full is None:
                return self._send(404, b"not found", "text/plain; charset=utf-8")
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as f:
                body = f.read()
            if os.path.basename(full) == "index.html":
                body = titled_page(body)
            self._send(200, body, ctype)

        def _serve_tile(self, m: "re.Match[str]") -> None:
            src, z, x, y = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
            try:
                word, png = app._tile(src, z, x, y)
            except Exception:
                logger.exception("webui: 地図のタイルで予期しない例外")
                word, png = "failed", None
            if png:
                return self._send(200, png, "image/png")
            code = 404 if word == "absent" else 502
            self._send(code, word.encode("ascii", "replace"), "text/plain; charset=utf-8")

        # ---- POST ----------------------------------------------------------
        def do_POST(self) -> None:  # noqa: N802
            self._raw = self._read_raw()                 # 断る・知らない口でも先に読み切る（B-411）
            if not app.host_ok(self.headers.get("Host")):
                return self._deny()
            parts = urlsplit(self.path)
            query = parse_qs(parts.query)
            if not self._token_ok(query):
                return self._deny()
            if parts.path == "/api/bye":
                app.page_left()
                return self._send(204, b"", "text/plain; charset=utf-8")
            if parts.path == "/api/inputs":
                body = self._body()
                if body is None or not ({"changes", "workspace", "sheets", "batch_rows"} & set(body)):
                    return self._json(400, {"error": "bad body"})
                changes = body.get("changes", {})
                workspace = body.get("workspace")
                if not isinstance(changes, dict) or not (workspace is None
                                                         or isinstance(workspace, str)):
                    return self._json(400, {"error": "bad body"})
                try:
                    version = app.worker.submit(changes, workspace=workspace,
                                                sheets=body.get("sheets"),
                                                batch_rows=body.get("batch_rows"))
                except UnknownKeyError as e:
                    return self._json(400, {"error": f"unknown: {e}"})
                except SheetError as e:
                    return self._json(400, {"error": f"sheet: {e}"})
                return self._json(200, {"version": version})
            if parts.path == "/api/batch_csv":
                body = self._body()
                text = body.get("text") if body is not None else None
                if not isinstance(text, str):
                    return self._json(400, {"error": "bad body"})
                try:
                    rows = sheets_mod.batch_from_csv(text)
                except csv.Error as e:
                    return self._json(422, {"message": str(e)})
                except ValueError as e:                  # 見出し・必須列・空＝画面の字
                    return self._json(422, {"message": str(e)})
                version = app.worker.submit({}, sheets={"batch": rows})
                return self._json(200, {"version": version, "rows": len(rows)})
            if parts.path == "/api/project/save":
                inputs, sheets, profile = app.worker.state.document()
                text, warnings = project_io.dump(inputs, sheets, app.project_meta, profile)
                # 保存されないものがあれば、画面はファイルを選ぶ前に枠で全文を見せる（B-390）
                return self._json(200, {"text": text, "name": project_io.filename(app.project_meta),
                                        "warnings": warnings,
                                        "confirm": i18n.t("proj_warn_confirm"),
                                        "go": i18n.t("btn_save_diagnostics"),
                                        "cancel": i18n.t("btn_cancel")})
            if parts.path == "/api/sheet/csv":
                got = app.worker.sheet_run()
                if got is None:                          # 計算中・入力待ち・古い版
                    return self._json(409, {"message": i18n.t("webui_no_result")})
                name, text = exports.sheet_csv(*got)
                return self._json(200, {"text": text, "name": name})
            if parts.path == "/api/sheet/kml":
                body = self._body()
                item = (body or {}).get("item")          # 選んだ行の `path.kml`（I-263）
                if body is None or not (item is None or (type(item) is int and item >= 0)):
                    return self._json(400, {"error": "bad body"})
                got = app.worker.sheet_run()
                if got is None:
                    return self._json(409, {"message": i18n.t("webui_no_result")})
                if got[0] not in exports.KML_WORKSPACES:  # 中継・条件探索＝旧画面にも無い
                    return self._json(409, {"message": i18n.t("webui_no_kml")})
                made = exports.sheet_kml(*got, item=item)
                if made is None:                         # 選んだ行が計算できていない
                    return self._json(409, {"message": i18n.t("webui_no_path_kml")})
                return self._json(200, {"text": made[1], "name": made[0]})
            if parts.path == "/api/sheet/export":
                body = self._body()
                if body is None:
                    return self._json(400, {"error": "bad body"})
                return self._json(*app.sheet_export(body.get("key")))
            if parts.path == "/api/image/map":
                body = self._body()
                item = (body or {}).get("item")          # 画面で選んだ件（B-391）
                if body is None or not (item is None or (type(item) is int and item >= 0)):
                    return self._json(400, {"error": "bad body"})
                return self._json(*app.map_image(item))
            if parts.path == "/api/settings":
                body = self._body()
                if body is None or "key" not in body or "value" not in body:
                    return self._json(400, {"error": "bad body"})
                return self._json(*app.apply_setting(body["key"], body["value"]))
            if parts.path == "/api/file/write":            # 本文＝ファイルの中身そのもの（JSON でない）
                key = (query.get("id") or [""])[0]
                if self._raw is None:                    # 長さが不正・上限超え・途中で切れた＝書かない（B-425・B-427）
                    return self._json(*app.drop_picked(key, self._raw_error))
                return self._json(*app.write_picked(key, self._raw))
            if parts.path in ("/api/file/pick_save", "/api/file/pick_open"):
                body = self._body()
                if body is None:
                    return self._json(400, {"error": "bad body"})
                pick = app.pick_save if parts.path == "/api/file/pick_save" else app.pick_open
                return self._json(*pick(body))
            if parts.path in _FILE_PATHS:
                body = self._body()
                if body is None:
                    return self._json(400, {"error": "bad body"})
                return self._json(*app.file_action(parts.path, body))
            if parts.path == "/api/project/open":
                body = self._body()
                text = body.get("text") if body is not None else None
                if not isinstance(text, str):
                    return self._json(400, {"error": "bad body"})
                from report.project import ProjectError
                try:
                    inputs, sheets, meta, profile = project_io.load(text)
                except ProjectError as e:
                    return self._json(422, {"message": str(e)})
                app.project_meta = meta
                version = app.worker.submit(inputs, sheets=sheets, profile=profile)
                return self._json(200, {"version": version})
            self._send(404, b"not found", "text/plain; charset=utf-8")

    return Handler
