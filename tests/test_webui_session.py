"""
tests/test_webui_session.py
===========================
新しい画面の入力を次の起動へ持ち越す（B-414・`webui/session.py`）。

起動の入口（`webui/__main__.py`）と同じ順で組み立てる＝設定ファイルの sim の鍵で `AppState` を作り、
`session.restore` で作業面を戻す。
"""

from __future__ import annotations

import json

from core import calc_profile
from core import config
from webui import session
from webui import sheets
from webui.state import AppState


def _start(tmp_path) -> AppState:
    """起動の入口と同じ組み立て（`AppState(config.select_sim(cfg))` → `session.restore`）。"""
    cfg = config.load_config(str(tmp_path / "radiosim_conf.json"))
    state = AppState(config.select_sim(cfg))
    session.restore(state, str(tmp_path / "radiosim_session.json"))
    return state


def _saver(state: AppState, tmp_path) -> session.Saver:
    return session.Saver(state, conf_path=str(tmp_path / "radiosim_conf.json"),
                         session_path=str(tmp_path / "radiosim_session.json"))


def _edited_sheets(state: AppState) -> dict:
    _, _, _, current = state.session()
    rows = current["batch"]
    rows[0]["start"] = "35.1, 139.1"
    rows.append({**rows[0], "id": "2", "end": "35.3, 139.3"})
    return {
        "batch": rows,
        "scenario": {"mode": "sweep", "compare": [],
                     "sweep": {"axis": current["scenario"]["sweep"]["axis"],
                               "from": "1", "to": "9", "points": "5"}},
        "multihop": {"path_id": "R1", "note": "memo",
                     "waypoints": [{"name": "A", "coord": "35, 139", "h": "10"},
                                   {"name": "B", "coord": "35.1, 139.1", "h": "12"}],
                     "hop_rf": [{"freq": "", "gain_tx": "", "gain_rx": ""}]},
    }


def test_inputs_and_tables_come_back_at_the_next_start(tmp_path):
    """閉じたときの入力の集合・3 つの面の表・開いていた面が、次の起動で戻る（B-414 の本体）。"""
    state = _start(tmp_path)
    saver = _saver(state, tmp_path)                   # 入口と同じ＝起動した直後に作る
    edited = _edited_sheets(state)
    state.update({"freq": "2450", "p_tx": "7"}, workspace="multihop", sheets=edited)
    assert saver.save_if_changed()

    again = _start(tmp_path)
    _, inputs, workspace, restored = again.session()
    assert inputs["freq"] == "2450" and inputs["p_tx"] == "7"
    assert workspace == "multihop"
    assert restored == {name: sheets.check(name, value) for name, value in edited.items()}


def test_saving_the_inputs_keeps_the_app_settings(tmp_path):
    """sim の鍵だけを書く＝同じファイルの言語・地図・プロキシは消さない。"""
    conf = tmp_path / "radiosim_conf.json"
    config.save_config({**config.DEFAULT_CONFIG, "lang": "ja", "proxy_url": "http://p:8080"}, str(conf))
    state = _start(tmp_path)
    saver = _saver(state, tmp_path)
    state.update({"freq": "920"})
    assert saver.save_if_changed()
    saved = config.load_config(str(conf))
    assert (saved["lang"], saved["proxy_url"], saved["freq"]) == ("ja", "http://p:8080", "920")


def test_nothing_is_written_until_the_input_changes(tmp_path):
    """起動した姿は読んだものそのもの＝版が進むまで書かない（1 秒ごとの確かめで毎回書かない）。"""
    state = _start(tmp_path)
    saver = _saver(state, tmp_path)
    assert not saver.save_if_changed()
    assert not (tmp_path / "radiosim_session.json").exists()
    state.update({"freq": "920"})
    assert saver.save_if_changed()
    assert not saver.save_if_changed()                 # 同じ版は二度書かない


def test_the_calculation_method_is_not_carried_over(tmp_path):
    """計算方式はファイルの属性＝持ち越すと 3.x の v1 が起動のたびに残る。次の起動は既定。"""
    state = _start(tmp_path)
    saver = _saver(state, tmp_path)
    other = next(p for p in calc_profile.PROFILES if p != calc_profile.DEFAULT_PROFILE)
    state.update({"freq": "920"}, profile=other)
    assert saver.save_if_changed()
    assert _start(tmp_path).document()[2] == calc_profile.DEFAULT_PROFILE


def test_a_broken_sheet_is_dropped_and_the_others_come_back(tmp_path):
    """壊れた面だけ既定のまま・ほかの面と開いていた面は戻す（1 か所の誤りで全部を捨てない）。"""
    fresh = _start(tmp_path).session()[3]
    (tmp_path / "radiosim_session.json").write_text(json.dumps({
        "format": session.FORMAT, "workspace": "scenario",
        "sheets": {"batch": [{"id": 5}],                      # 文字列でない値＝形の誤り
                   "multihop": {"path_id": "R9", "note": "", "waypoints": [], "hop_rf": []},
                   "nope": []},                              # 知らない面
    }), encoding="utf-8")
    _, _, workspace, restored = _start(tmp_path).session()
    assert workspace == "scenario"
    assert restored["batch"] == fresh["batch"]
    assert restored["multihop"]["path_id"] == "R9"


def test_an_unreadable_file_starts_as_before(tmp_path):
    """読めない・形の版が違うファイルは無いのと同じ＝今までの起動の姿（落ちない）。"""
    fresh = _start(tmp_path).session()
    for text in ("{", json.dumps({"format": session.FORMAT + 1, "workspace": "multihop"}), "[]"):
        (tmp_path / "radiosim_session.json").write_text(text, encoding="utf-8")
        assert _start(tmp_path).session()[1:] == fresh[1:]


def test_a_failed_write_does_not_raise_and_is_tried_again_on_the_next_change(tmp_path):
    """書けないフォルダでも止めない。同じ版は毎秒書き直さず、版が進んだら書き直す。"""
    state = _start(tmp_path)
    missing = tmp_path / "gone"
    saver = session.Saver(state, conf_path=str(missing / "c.json"),
                          session_path=str(missing / "s.json"))
    state.update({"freq": "920"})
    assert not saver.save_if_changed()
    assert not saver.save_if_changed()                 # 同じ版＝試さない（ログを積もらせない）
    missing.mkdir()
    state.update({"freq": "921"})
    assert saver.save_if_changed()


def test_the_entry_saves_once_more_on_close():
    """入口が閉じるときに最後の 1 回を書く（1 秒の見張りの間に閉じた入力を落とさない）。"""
    import inspect
    from webui import __main__ as entry
    src = inspect.getsource(entry.main)
    finally_part = src[src.rindex("finally:"):]
    assert "saver.save_if_changed()" in finally_part
    assert src.index("session.restore(state)") < src.index("Worker(state)")


def test_what_the_page_sends_comes_back_at_the_next_start(tmp_path):
    """画面と同じ口（`POST /api/inputs`）で送った欄と表が、保存 → 起動し直しで戻る（症状の通しの確かめ）。"""
    import http.client
    import threading

    from webui import server as webserver
    from webui.worker import Worker

    state = _start(tmp_path)
    saver = _saver(state, tmp_path)
    worker = Worker(state, fetch=lambda p, cb, cancel: "terrain", key=lambda p: None,
                    calc=lambda t, p: None, profile=lambda t, p: None)
    srv = webserver.WebServer(worker, tile=lambda s, z, x, y: ("absent", None))
    threading.Thread(target=srv.httpd.serve_forever, daemon=True).start()
    row = {**state.session()[3]["batch"][0], "id": "A1", "start": "35.5, 139.5"}
    try:
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
        conn.request("POST", "/api/inputs", body=json.dumps({
            "changes": {"freq": "430"}, "workspace": "scenario",
            "sheets": {"batch": [row]}}).encode("utf-8"), headers={
            "Host": f"127.0.0.1:{srv.port}", "X-Token": srv.token,
            "Content-Type": "application/json"})
        assert conn.getresponse().status == 200
        conn.close()
    finally:
        srv.httpd.shutdown()
        srv.httpd.server_close()
    assert saver.save_if_changed()
    _, inputs, workspace, restored = _start(tmp_path).session()
    assert (inputs["freq"], workspace) == ("430", "scenario")
    assert restored["batch"] == [sheets.check("batch", [row])[0]]
