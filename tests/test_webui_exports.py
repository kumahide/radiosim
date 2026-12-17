"""
tests/test_webui_exports.py
===========================
新しい画面の**作業面の成果物の保存**（Link 1.0 ステージ10d）＝`Worker.sheet_run` が今の版の
全件の結果を持ち、`webui.exports.sheet_csv` が旧画面と同じ書き手で出力契約の CSV を作る。
`/api/sheet/csv` は全件そろう前は 409。判断点 ②＝CSV の件数と語が画面の表と同じ。
KML（`summary.kml`）は複数経路だけ＝旧画面と同じ。REVIEW は自分のフォルダ（紫）。
選んだ行の `path.kml`（1 回線の面で保存できた形・I-263）は本物の計算コアで
`test_webui_review_contract.py` が縛る。
地図の画像は画面の地図と同じ線を帳票と同じ絵で焼く（`/api/image/map`＝判定の前は 409・背景が無ければ 503）。
"""

from __future__ import annotations

import csv
import http.client
import base64
import io
import json
import threading
import xml.etree.ElementTree as ET

import pytest

from core import disclosure
from core import output_contract
from core import verdict as vd
from report import report_common
from webui import exports
from webui import server as webserver
from webui.state import AppState
from webui.worker import Worker

_ROW = {"id": "A1", "start": "34.40, 132.45", "end": "34.42, 132.50", "h_tx": "10", "h_rx": "5"}
_WAYPOINTS = [{"name": "", "coord": "34.40, 132.45", "h": "10"},
              {"name": "中継", "coord": "34.41, 132.47", "h": "15"},
              {"name": "終点", "coord": "34.42, 132.50", "h": "5"}]


class _Terrain:
    horiz_dist_km = 5.0
    fail_pct = 0.0
    raw_elevs = (20.0, 30.0)                                     # KML の線の高さ（両端）


class _Res:
    """書き手が読む欄をそろえた結果（語は送信の高さで決める）。"""
    verdict = None
    eirp = fspl = diff_loss = veg_loss = env_loss = rain_loss = gas_loss = total_loss = 0.0
    slant_dist_km, blocked_ratio = 5.0, 10.0

    def __init__(self, h_tx: float) -> None:
        self.status = {10.0: vd.OK, 15.0: vd.REVIEW}.get(h_tx, vd.NG)
        self.actual_margin, self.p_rx = h_tx, -80.0


def _worker(st):
    return Worker(st, fetch=lambda p, cb, cancel: _Terrain(),
                  key=lambda p: (p.lat_tx, p.lon_tx, p.lat_rx, p.lon_rx),
                  calc=lambda t, p: _Res(float(p.h_tx)), profile=lambda t, p: None)


def _run(workspace, sheet, **changes):
    st = AppState()
    st.update(changes, workspace=workspace, sheets={workspace: sheet})
    w = _worker(st)
    w.step()
    return st, w


def _got(w):
    got = w.sheet_run()
    assert got is not None
    return got


def _rows(text):
    assert "\r\n" in text                                        # 旧画面と同じ行末
    return list(csv.DictReader(io.StringIO(text, newline="")))


def test_the_batch_csv_has_one_row_per_table_row_with_the_same_words():
    st, w = _run("batch", [_ROW, {**_ROW, "id": "B2", "h_tx": "abc", "note": "打ちかけ"},
                           {**_ROW, "id": "C3", "h_tx": "15"}])
    name, text = exports.sheet_csv(*_got(w))
    assert name == "summary.csv"
    assert text.splitlines()[0].split(",") == list(output_contract.SUMMARY_CSV_COLUMNS)
    rows = _rows(text)
    items = st.headline()["items"]
    assert [r["id"] for r in rows] == [it["label"] for it in items]          # 件数と順が画面と同じ
    assert [r["status"] for r in rows] == [it["word"] for it in items] == [vd.OK, vd.ERROR, vd.REVIEW]
    bad = rows[1]
    assert bad["h_tx"] == bad["h_rx"] == "" and "abc" in bad["error"] and bad["note"] == "打ちかけ"
    assert rows[0]["h_tx"] == "10.0" and rows[0]["horiz_m"] != ""


def _scope_text(cell):
    """CSV の `scope_notes` の値を、帯と同じ字へ戻す（空欄は前提なし）。"""
    return disclosure.handling_lines(cell.split(report_common.SCOPE_NOTES_SEP)) if cell else []


def test_the_csv_scope_notes_are_the_band_scope_row_by_row():
    """B-393＝帳票の無い Link では、前提を帯と CSV が名乗る＝同じ行に同じ前提（計算の無い行は空）。"""
    st, w = _run("batch", [_ROW, {**_ROW, "id": "B2", "h_tx": "abc"}], resolution="low")
    _, text = exports.sheet_csv(*_got(w))
    rows, items = _rows(text), st.headline()["items"]
    assert [_scope_text(r["scope_notes"]) for r in rows] == [it.get("scope", []) for it in items]
    keys = rows[0]["scope_notes"].split(report_common.SCOPE_NOTES_SEP)
    assert {"dem_surface", "resolution_low"} <= set(keys)               # 常に出る前提と、選んだ解像度
    assert rows[1]["scope_notes"] == ""                                  # 解けなかった行


def test_a_scenario_row_names_the_assumptions_of_its_own_condition():
    """条件探索は 1 条件ごとの上書き（周波数・回折）で前提が変わる＝ベースの前提を写さない。"""
    st, w = _run("scenario", {"compare": [{"diff_method": "single"}, {"diff_method": "bullington"}]},
                 diff_method="single")
    _, text = exports.sheet_csv(*_got(w))
    rows, items = _rows(text), st.headline()["items"]
    # 1 行目はベース（single）＝比較の 2 条件はその後ろ
    assert ["diff_bullington" in r["scope_notes"] for r in rows] == [False, False, True]
    assert [_scope_text(r["scope_notes"]) for r in rows] == [it["scope"] for it in items]


def test_the_relay_csv_is_hops_csv_one_row_per_hop():
    st, w = _run("multihop", {"path_id": "R1", "waypoints": _WAYPOINTS, "hop_rf": [{}, {}]})
    name, text = exports.sheet_csv(*_got(w))
    rows = _rows(text)
    assert name == "hops.csv" and [r["hop_index"] for r in rows] == ["1", "2"]
    assert [r["status"] for r in rows] == [it["word"] for it in st.headline()["items"]]
    assert {r["group_id"] for r in rows} == {"R1"} and rows[0]["to"] == "中継"


def test_the_scenario_csv_is_one_row_per_condition():
    st, w = _run("scenario", {"compare": [{"h_tx": "15"}, {"h_tx": "40"}]}, h_tx="10")
    name, text = exports.sheet_csv(*_got(w))
    rows = _rows(text)
    assert name == "scenario.csv"
    assert [r["status"] for r in rows] == [it["word"] for it in st.headline()["items"]]
    assert [r["h_tx"] for r in rows] == ["10", "15", "40"]


def test_no_run_before_the_step_or_after_an_edit():
    st = AppState()
    st.update({}, workspace="batch", sheets={"batch": [_ROW]})
    w = _worker(st)
    assert w.sheet_run() is None
    w.step()
    assert w.sheet_run() is not None
    st.update({}, sheets={"batch": [_ROW, {**_ROW, "id": "B2"}]})   # 版が進んだ＝古い結果は出さない
    assert w.sheet_run() is None


_KML = "{http://www.opengis.net/kml/2.2}"


def _kml_folders(text):
    """フォルダ名 → その中の (Placemark 名, 線があるか) の並び。"""
    out = {}
    for f in ET.fromstring(text).iter(_KML + "Folder"):
        out[f.findtext(_KML + "name")] = [
            (pm.findtext(_KML + "name"), pm.find(_KML + "LineString") is not None)
            for pm in f.iter(_KML + "Placemark")]
    return out


def _kml(w):
    made = exports.sheet_kml(*_got(w))
    assert made is not None
    return made


def test_the_batch_kml_sorts_rows_into_the_four_words_with_review_in_purple():
    st, w = _run("batch", [_ROW, {**_ROW, "id": "B2", "h_tx": "abc"},
                           {**_ROW, "id": "C3", "h_tx": "15"}, {**_ROW, "id": "D4", "h_tx": "3"}])
    name, text = _kml(w)
    assert name == "summary.kml"
    folders = _kml_folders(text)
    assert list(folders) == ["OK", "REVIEW", "NG", "Error"]
    assert folders == {"OK": [("A1", True)], "REVIEW": [("C3", True)], "NG": [("D4", True)],
                       "Error": [("B2", False)]}                 # 座標の無い誤りの行は線を引かない
    assert "ff9a1b6a" in text and "nan" not in text.lower()
    # 判断点 ②＝件数と語が画面の表と同じ
    words = {"OK": vd.OK, "REVIEW": vd.REVIEW, "NG": vd.NG, "Error": vd.ERROR}
    got = {pm: words[f] for f, pms in folders.items() for pm, _ in pms}
    assert got == {it["label"]: it["word"] for it in st.headline()["items"]}


def test_the_relay_and_scenario_sheets_have_no_kml_as_in_the_old_screen():
    _, w = _run("multihop", {"path_id": "R1", "waypoints": _WAYPOINTS, "hop_rf": [{}, {}]})
    assert exports.sheet_kml(*_got(w)) is None
    _, w = _run("scenario", {"compare": [{"h_tx": "15"}]}, h_tx="10")
    assert exports.sheet_kml(*_got(w)) is None


def test_the_map_lines_are_the_screen_lines_with_the_words():
    st, _ = _run("batch", [_ROW, {**_ROW, "id": "B2", "h_tx": "abc"}, {**_ROW, "id": "C3", "h_tx": "15"}])
    lines = exports.map_lines(st.headline())
    # 座標の無い誤りの行は描かない（画面と同じ）・語と名前は表の行
    assert [(w, n) for _, _, w, n in lines] == [(vd.OK, "A1"), (vd.REVIEW, "C3")]
    assert lines[0][:2] == ((34.40, 132.45), (34.42, 132.50))
    st, _ = _run("scenario", {"compare": [{"h_tx": "15"}, {"h_tx": "40"}]}, h_tx="10")
    got = st.headline()
    lines = exports.map_lines(got)
    assert len(lines) == 1 and lines[0][2] == got["overall"]    # 条件探索は 1 本を全体の語で
    # B-391＝画面で件を選んでいれば、その件の語と名前（画面の地図の線と同じ）。表の外の番号は全体の語
    it = got["items"][2]
    assert exports.map_lines(got, 2) == [(tuple(it["tx"]), tuple(it["rx"]), it["word"], it["label"])]
    assert exports.map_lines(got, 9) == lines


def test_no_map_lines_before_the_sheet_is_complete_or_without_a_verdict():
    assert exports.map_lines({"kind": "computing"}) is None
    got = {"kind": "sheet", "workspace": "batch", "done": 1, "total": 2,
           "items": [{"label": "A1", "word": vd.OK, "tx": [34.4, 132.45], "rx": [34.42, 132.5]}]}
    assert exports.map_lines(got) is None
    got = {**got, "done": 1, "total": 1, "items": [{"label": "B2", "word": vd.ERROR}]}
    assert exports.map_lines(got) is None                        # 描ける線が無い


def test_the_map_png_is_the_report_paths_map(monkeypatch):
    from PIL import Image

    from report import report_map
    got = {}

    def fake(specs, basemap_source_id):
        got["specs"], got["basemap"] = specs, basemap_source_id
        return Image.new("RGB", (4, 2))
    monkeypatch.setattr(report_map, "render_paths_map", fake)
    png = exports.map_png([((34.4, 132.45), (34.42, 132.5), vd.REVIEW, "A1")], "std")
    assert png.startswith(b"\x89PNG") and got["basemap"] == "std"
    assert got["specs"] == [report_map.PathSpec(tx=(34.4, 132.45), rx=(34.42, 132.5),
                                                status=vd.REVIEW, label="A1")]
    # 見出しの帯（B-394）＝絵の上に白い帯を足す（絵は帯の下にそのまま）
    import io
    with Image.open(io.BytesIO(exports.map_png([((34.4, 132.45), (34.42, 132.5), vd.OK, "")], "std",
                                               "計算プロファイル：v1"))) as im:
        assert im.size == (4, 2 + exports._CAPTION_PX)
    monkeypatch.setattr(report_map, "render_paths_map", lambda specs, basemap_source_id: None)
    assert exports.map_png([((0.0, 0.0), (0.0, 0.1), vd.OK, "")], "pale") is None


@pytest.fixture
def web():
    st = AppState()
    srv = webserver.WebServer(_worker(st), tile=lambda s, z, x, y: ("absent", None),
                              map_png=lambda lines, basemap, caption: b"PNG:" + repr((lines, caption)).encode())
    th = threading.Thread(target=srv.httpd.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.httpd.shutdown()
    srv.httpd.server_close()


def _post_csv(srv, path="/api/sheet/csv", body=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    conn.request("POST", path, body=json.dumps(body or {}).encode("utf-8"), headers={
        "Host": f"127.0.0.1:{srv.port}", "X-Token": srv.token, "Content-Type": "application/json"})
    resp = conn.getresponse()
    out = (resp.status, json.loads(resp.read() or b"{}"))
    conn.close()
    return out


def test_the_api_answers_409_until_the_sheet_is_complete_then_the_csv(web):
    code, body = _post_csv(web)
    assert code == 409 and body["message"]                       # まだ計算していない
    web.worker.submit({}, workspace="batch", sheets={"batch": [_ROW]})
    web.worker.step()
    code, body = _post_csv(web)
    assert code == 200 and body["name"] == "summary.csv"
    assert _rows(body["text"])[0]["status"] == vd.OK


def test_the_kml_api_answers_for_the_batch_sheet_only(web):
    code, body = _post_csv(web, "/api/sheet/kml")
    assert code == 409 and body["message"]                       # 結果が無い
    web.worker.submit({}, workspace="multihop",
                      sheets={"multihop": {"path_id": "R1", "waypoints": _WAYPOINTS, "hop_rf": [{}, {}]}})
    web.worker.step()
    code, body = _post_csv(web, "/api/sheet/kml")
    assert code == 409 and body["message"] != _post_csv(web)[1].get("message")   # 面が違う旨
    web.worker.submit({}, workspace="batch", sheets={"batch": [_ROW]})
    web.worker.step()
    code, body = _post_csv(web, "/api/sheet/kml")
    assert code == 200 and body["name"] == "summary.kml"
    assert _kml_folders(body["text"])["OK"] == [("A1", True)]


def test_the_row_kml_api_takes_a_row_that_was_computed(web):
    # I-263＝選んだ行の `path.kml`。番号の形が違えば 400・計算できなかった行は 409＋1 文
    # （中身の線と地形は本物の計算コアで `test_webui_review_contract.py` が縛る）
    from core import i18n
    web.worker.submit({}, workspace="batch", sheets={"batch": [_ROW, {**_ROW, "id": "B2", "h_tx": "abc"}]})
    web.worker.step()
    for bad in ({"item": "0"}, {"item": -1}, {"item": True}, {"item": 0.5}):
        assert _post_csv(web, "/api/sheet/kml", bad)[0] == 400, bad
    for item in (1, 9):                                          # 誤りの行・表の外
        code, body = _post_csv(web, "/api/sheet/kml", {"item": item})
        assert code == 409 and body["message"] == i18n.t("webui_no_path_kml"), item
    assert webserver.labels()["save_path_kml"] and webserver.labels()["no_path_kml"]


def test_the_map_api_answers_409_before_a_result_503_without_tiles_then_the_png(web):
    code, body = _post_csv(web, "/api/image/map")
    assert code == 409 and body["message"]                       # まだ判定が無い
    web.worker.submit({}, workspace="batch", sheets={"batch": [_ROW]})
    web.worker.step()
    code, body = _post_csv(web, "/api/image/map")
    assert code == 200 and body["name"] == "map.png"
    png = base64.b64decode(body["png"])
    assert png.startswith(b"PNG:") and b"'A1'" in png
    # B-394＝絵の上に計算方式（画面の帯と同じ語）
    from core import calc_profile, i18n
    assert repr(i18n.t("webui_calc_profile").format(id=calc_profile.DEFAULT_PROFILE)).encode() in png
    for bad in ({"item": "0"}, {"item": -1}, {"item": True}):
        assert _post_csv(web, "/api/image/map", bad)[0] == 400, bad
    assert _post_csv(web, "/api/image/map", {"item": 0})[0] == 200
    web._map_png = lambda lines, basemap, caption: None          # 背景のタイルが取れない
    code, body = _post_csv(web, "/api/image/map")
    assert code == 503 and body["message"]


def test_the_labels_carry_the_save_words():
    labels = webserver.labels()
    assert labels["save_csv"] and labels["save_kml"] and "{path}" in labels["file_saved"]
    assert labels["save_map_png"] and labels["save_profile_png"] and labels["no_profile"]


# ---- 外から足す成果物（`webui/addons.py`・Link 1.0 ステージ13a） ----------------------
# 🔒 縛るもの＝何も登録しなければ画面へ何も渡らず口は 400（Lite は今のまま）・登録すれば
# その面でだけ書き手が今の版の全件の結果と画面の状態を受け取り、本文を返す・
# 全件そろう前と面違いは 409＋1 文・書き手の失敗は 500＋1 文（画面は止まらない）。


@pytest.fixture
def registry(monkeypatch):
    from webui import addons
    monkeypatch.setattr(addons, "_EXPORTS", [])
    return addons


def test_nothing_is_offered_when_nothing_is_registered(web, registry):
    assert web.state_payload(0, timeout=0)["sheet_exports"] == []
    web.worker.submit({}, workspace="batch", sheets={"batch": [_ROW]})
    web.worker.step()
    assert _post_csv(web, "/api/sheet/export", {"key": "report"})[0] == 400


def test_a_registered_export_writes_from_the_current_results(web, registry):
    from core import i18n
    seen = []

    def write(workspace, run, ctx):
        seen.append((workspace, run, ctx))
        return f"<html>{len(run)}</html>"

    registry.register_sheet_export(registry.SheetExport(
        key="report", label_key="webui_save_csv", workspaces=("batch", "multihop"), write=write,
        filenames={"batch": "report_all.html", "multihop": "route.html", "scenario": "unused.html"}))
    offered = web.state_payload(0, timeout=0)["sheet_exports"]
    assert offered == [{"key": "report", "label": i18n.t("webui_save_csv"),
                        "workspaces": ["batch", "multihop"], "mime": "text/html",
                        "suffix": ".html", "description": "HTML",
                        # 保存先を先に選ばせる名前（登録した面の分だけ渡す）
                        "filenames": {"batch": "report_all.html", "multihop": "route.html"}}]
    code, body = _post_csv(web, "/api/sheet/export", {"key": "report"})
    assert code == 409 and body["message"] == i18n.t("webui_no_result")   # まだ計算していない
    web.project_meta.update(project_name="案件", memo="メモ")
    web.app_cfg["coord_format"] = "dms"
    web.worker.submit({}, workspace="batch", sheets={"batch": [_ROW]})
    web.worker.step()
    code, body = _post_csv(web, "/api/sheet/export", {"key": "report"})
    assert code == 200 and body == {"text": "<html>1</html>", "name": "report_all.html"}
    workspace, run, ctx = seen[-1]
    assert workspace == "batch" and run[0].row.path_id == "A1"
    assert (ctx.project_name, ctx.memo, ctx.coord_format) == ("案件", "メモ", "dms")
    # 登録した面の外は 409（条件探索）・知らない鍵と形の誤りは 400
    web.worker.submit({}, workspace="scenario")
    assert _post_csv(web, "/api/sheet/export", {"key": "nope"})[0] == 400
    assert _post_csv(web, "/api/sheet/export", {"key": 1})[0] == 400


def test_an_export_that_fails_answers_one_sentence(web, registry):
    from core import i18n

    def write(workspace, run, ctx):
        raise RuntimeError("図を焼けない")

    registry.register_sheet_export(registry.SheetExport(
        key="report", label_key="webui_save_csv", workspaces=("batch",), write=write,
        filenames={"batch": "r.html"}))
    web.worker.submit({}, workspace="batch", sheets={"batch": [_ROW]})
    web.worker.step()
    code, body = _post_csv(web, "/api/sheet/export", {"key": "report"})
    assert code == 500 and body["message"] == i18n.t("webui_export_failed").format(error="図を焼けない")


def test_an_export_is_refused_on_another_sheet(web, registry):
    from core import i18n
    registry.register_sheet_export(registry.SheetExport(
        key="report", label_key="webui_save_csv", workspaces=("scenario",),
        write=lambda w, r, c: "", filenames={"scenario": "x.html"}))
    web.worker.submit({}, workspace="batch", sheets={"batch": [_ROW]})
    web.worker.step()
    code, body = _post_csv(web, "/api/sheet/export", {"key": "report"})
    assert code == 409 and body["message"] == i18n.t("webui_export_not_here")


def test_the_registry_refuses_a_second_key_and_unknown_sheets(registry):
    ok = registry.SheetExport(key="report", label_key="k", workspaces=("batch",),
                              write=lambda w, r, c: "", filenames={"batch": "r.html"})
    registry.register_sheet_export(ok)
    with pytest.raises(ValueError):
        registry.register_sheet_export(ok)
    # 名前の無い面・拡張子の違う名前・拡張子だけの名前も断る（画面は保存先をこの名前で先に選ばせる）
    for bad in (dict(key="Report"), dict(key=""), dict(workspaces=()), dict(workspaces=("single",)),
                dict(filenames={}), dict(filenames={"batch": "r.csv"}), dict(filenames={"batch": ".html"})):
        fields = {"key": "other", "label_key": "k", "workspaces": ("batch",),
                  "write": lambda w, r, c: "", "filenames": {"batch": "r.html"}, **bad}
        with pytest.raises(ValueError):
            registry.register_sheet_export(registry.SheetExport(**fields))
    assert [e.key for e in registry.sheet_exports()] == ["report"]
    assert webserver.labels()["export_busy"]


def test_slow_saves_pick_the_file_before_the_server_works():
    """サーバーが時間をかけて作るもの（帳票・地図の PNG）は、押した直後に保存先を選ばせる。

    `showSaveFilePicker` は押してから数秒しか窓を出せない＝作るのを待ってから出すと
    「Must be handling a user gesture」で断られる（13a・経営者の Edge で帳票が保存できなかった）。
    """
    import re
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "webui" / "static" / "app.js").read_text(encoding="utf-8")
    for fn, url in (("saveSheetExport", "/api/sheet/export"), ("saveMapPng", "/api/image/map")):
        body = re.search(rf"async function {fn}\(.*?\n}}\n", js, re.S).group(0)
        assert body.index("pickThenSave(") < body.index(f'post("{url}"'), fn
        assert "saveTextFile(" not in body, fn
        assert "await flushAll()" not in body[:body.index("pickThenSave(")], fn
