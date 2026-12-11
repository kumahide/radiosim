"""
B-424＝Windows の保存・開く画面を Python 側から出して読み書きする口（`webui/native_files.py`・
`/api/file/*`）。組織のポリシーのある Edge はファイルの API・ダウンロード・選ぶ画面を断れる
（会社 PC で Link の保存が 1 つもできなかった）。

本物の画面は出して止まる＝ここでは `Dialogs` の偽物を渡す。
"""

from __future__ import annotations

import http.client
import json
import os
import re
import threading

import pytest

from webui import native_files
from webui import server as webserver
from webui.state import AppState
from webui.worker import Worker

_APP_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "webui", "static", "app.js")


class _FakeDialogs:
    available = True

    def __init__(self) -> None:
        self.answer: "str | None | Exception" = None
        self.asked: list = []

    def _give(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def ask_save(self, name, ext, desc):
        self.asked.append(("save", name, ext, desc))
        return self._give()

    def ask_open(self, ext, desc):
        self.asked.append(("open", ext, desc))
        return self._give()


@pytest.fixture
def web():
    st = AppState()
    w = Worker(st, fetch=lambda p, cb, cancel: "terrain", key=lambda p: None,
               calc=lambda t, p: None, profile=lambda t, p: None)
    dialogs = _FakeDialogs()
    srv = webserver.WebServer(w, tile=lambda s, z, x, y: ("absent", None), opener=lambda p: None,
                              dialogs=dialogs)
    srv.fake = dialogs
    th = threading.Thread(target=srv.httpd.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.httpd.shutdown()
    srv.httpd.server_close()


def _post(srv, path, body=None, raw=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    headers = {"Host": f"127.0.0.1:{srv.port}", "X-Token": srv.token}
    if raw is not None:
        data = raw
        headers["Content-Type"] = "application/octet-stream"
    else:
        data = json.dumps(body or {}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    conn.request("POST", path, body=data, headers=headers)
    resp = conn.getresponse()
    status, payload = resp.status, resp.read()
    conn.close()
    return status, (json.loads(payload) if payload.startswith(b"{") else payload)


# ---- 保存 -----------------------------------------------------------------------
def test_a_picked_path_gets_the_body_written_once(web, tmp_path):
    target = str(tmp_path / "out.png")
    web.fake.answer = target
    code, d = _post(web, "/api/file/pick_save", {"name": "map.png", "ext": ".png", "desc": "PNG"})
    assert code == 200 and d["path"] == target
    assert web.fake.asked == [("save", "map.png", ".png", "PNG")]
    data = bytes(range(256)) * 8192                      # 2 MiB＝JSON の口の上限 1 MiB を越える中身
    code, d = _post(web, f"/api/file/write?id={d['id']}", raw=data)
    assert code == 200 and d["path"] == target
    with open(target, "rb") as f:
        assert f.read() == data
    assert [p for p in os.listdir(tmp_path) if p.endswith(".rstmp")] == []   # 一時ファイルが残らない
    code, _ = _post(web, "/api/file/write?id=x", raw=b"again")             # 知らない鍵
    assert code == 400


def test_a_key_is_used_only_once(web, tmp_path):
    web.fake.answer = str(tmp_path / "a.csv")
    key = _post(web, "/api/file/pick_save", {"name": "a.csv", "ext": ".csv"})[1]["id"]
    assert _post(web, f"/api/file/write?id={key}", raw=b"1")[0] == 200
    assert _post(web, f"/api/file/write?id={key}", raw=b"2")[0] == 400
    with open(tmp_path / "a.csv", "rb") as f:
        assert f.read() == b"1"


def test_old_picks_that_were_never_written_are_dropped(web, tmp_path):
    web.fake.answer = str(tmp_path / "x.csv")
    keys = [_post(web, "/api/file/pick_save", {"name": "x.csv", "ext": ".csv"})[1]["id"]
            for _ in range(webserver._MAX_PICKS + 1)]
    assert _post(web, f"/api/file/write?id={keys[0]}", raw=b"old")[0] == 400
    assert _post(web, f"/api/file/write?id={keys[-1]}", raw=b"new")[0] == 200


def test_closing_the_save_dialog_writes_nothing(web):
    web.fake.answer = None
    assert _post(web, "/api/file/pick_save", {"name": "a.csv", "ext": ".csv"}) == (200, {"cancelled": True})


def test_a_second_dialog_is_refused_with_one_sentence(web):
    web.fake.answer = native_files.DialogBusy("busy")
    code, d = _post(web, "/api/file/pick_save", {"name": "a.csv", "ext": ".csv"})
    assert code == 409 and d["message"]


def test_a_dialog_that_cannot_open_is_one_sentence(web):
    web.fake.answer = native_files.DialogError("CommDlgExtendedError 0x0002")
    code, d = _post(web, "/api/file/pick_save", {"name": "a.csv", "ext": ".csv"})
    assert code == 422 and "0x0002" in d["message"]
    code, d = _post(web, "/api/file/pick_open", {"ext": ".json"})
    assert code == 422 and "0x0002" in d["message"]


@pytest.mark.parametrize("body", [{"name": "a", "ext": "csv"}, {"name": "a", "ext": ".c/v"},
                                  {"name": "a"}, {"name": 3, "ext": ".csv"},
                                  {"name": "a", "ext": ".csv", "desc": 1}])
def test_a_bad_save_request_is_400(web, body):
    assert _post(web, "/api/file/pick_save", body)[0] == 400
    assert web.fake.asked == []


def test_a_write_that_fails_is_one_sentence_and_leaves_no_temp(web, tmp_path):
    folder = tmp_path / "taken"
    folder.mkdir()                                       # フォルダへは差し替えられない
    web.fake.answer = str(folder)
    key = _post(web, "/api/file/pick_save", {"name": "a.csv", "ext": ".csv"})[1]["id"]
    code, d = _post(web, f"/api/file/write?id={key}", raw=b"x")
    assert code == 422 and d["message"]
    assert [p for p in os.listdir(tmp_path) if p.endswith(".rstmp")] == []


# ---- 開く -----------------------------------------------------------------------
def test_open_reads_utf8_with_or_without_bom(web, tmp_path):
    path = tmp_path / "p.rsproj"
    path.write_bytes("﻿{\"名前\": 1}".encode("utf-8"))
    web.fake.answer = str(path)
    code, d = _post(web, "/api/file/pick_open", {"ext": ".rsproj", "desc": "RadioSim"})
    assert code == 200 and d == {"text": "{\"名前\": 1}", "path": str(path)}
    assert web.fake.asked == [("open", ".rsproj", "RadioSim")]


def test_open_that_cannot_decode_is_one_sentence(web, tmp_path):
    path = tmp_path / "p.json"
    path.write_bytes(b"\xff\xfe\x00bad")
    web.fake.answer = str(path)
    code, d = _post(web, "/api/file/pick_open", {"ext": ".json"})
    assert code == 422 and d["message"]


def test_closing_the_open_dialog_reads_nothing(web):
    web.fake.answer = None
    assert _post(web, "/api/file/pick_open", {"ext": ".json"}) == (200, {"cancelled": True})


# ---- 画面への知らせ・名前 ------------------------------------------------------------
def test_the_first_state_tells_the_page_to_use_the_windows_dialogs(web):
    assert web.state_payload(0, timeout=0)["native_files"] is True
    web.dialogs.available = False
    assert web.state_payload(0, timeout=0)["native_files"] is False


@pytest.mark.parametrize("name,want", [("map.png", "map.png"), ("..\\..\\x.csv", "x.csv"),
                                       ("a/b:c?.kml", "b_c_.kml"), ("", "file.csv"), ("x. ", "x")])
def test_the_suggested_name_has_no_folder_and_no_bad_letters(name, want):
    assert native_files.safe_name(name, ".csv") == want


def test_the_real_dialogs_say_whether_they_can_open():
    assert native_files.Dialogs().available == (os.name == "nt")


# ---- 画面の口のクラス点検 ----------------------------------------------------------
def test_every_edge_file_picker_is_behind_the_windows_dialogs():
    """壊れた不変条件＝「Windows では、どの保存・開くも Edge のファイルの API を通らない」（B-424）。
    Edge の API（`showSaveFilePicker`／`showOpenFilePicker`）を呼ぶ関数は、どれも先に
    `nativeFiles` で Windows の画面へ分かれる。"""
    with open(_APP_JS, encoding="utf-8") as f:
        js = f.read()
    starts = [m.start() for m in re.finditer(r"^(?:async )?function \w+", js, re.M)]
    callers = []
    for i, s in enumerate(starts):
        body = js[s:starts[i + 1] if i + 1 < len(starts) else len(js)]
        call = re.search(r"window\.show(?:Save|Open)FilePicker\(", body)
        if call:
            name = re.match(r"(?:async )?function (\w+)", body).group(1)
            callers.append(name)
            assert "if (nativeFiles)" in body[:call.start()], name
    assert set(callers) >= {"saveTextFile", "pickThenSave", "openProject", "pickJsonText"}


# ---- 画面の持ち主の窓（B-424 の試しで見つけた穴） -------------------------------------
# 壊れた不変条件＝「保存・開く画面が止める（モーダル）のは Link の窓だけ」。前面の窓を持ち主に
# すると、押した直後に別のアプリへ移ったとき、そのアプリが画面を閉じるまで止まる。
_PROFILE = r"C:\Users\u\AppData\Local\RadioSim\edge_profile"
_CMDS = {
    10: r'"msedge.exe" --app=http://127.0.0.1:1/ --user-data-dir=' + _PROFILE + " --no-first-run",
    20: r'"msedge.exe" --app=http://127.0.0.1:1/docs --user-data-dir=' + _PROFILE + "_docs",
    30: r'"msedge.exe"',                                 # 利用者のふだんの Edge
}


def test_the_owner_is_the_frontmost_link_window_not_another_edge():
    from webui import edge
    windows = [(1, 30), (2, 20), (3, 10), (4, 10)]       # 前から順＝ふだんの Edge・文書の窓・Link・Link
    assert edge.app_window(_PROFILE, windows, lambda pid: _CMDS.get(pid, "")) == 3
    assert edge.app_window(_PROFILE, [(1, 30), (2, 20)], lambda pid: _CMDS.get(pid, "")) is None
    assert edge.app_window(_PROFILE, [], lambda pid: "") is None


def _real_dialogs(monkeypatch, owner):
    got = []
    monkeypatch.setattr(native_files, "_show", lambda *a: got.append(a[-1]) or "x")
    d = native_files.Dialogs(owner=owner)
    d.available = True
    return d, got


def test_the_dialog_gets_the_owner_the_finder_returns(monkeypatch):
    d, got = _real_dialogs(monkeypatch, lambda: 1234)
    assert d.ask_save("a.csv", ".csv", "CSV") == "x" and d.ask_open(".json", "JSON") == "x"
    assert got == [1234, 1234]


@pytest.mark.parametrize("owner", [None, lambda: None, lambda: 1 / 0])
def test_no_link_window_or_a_failed_lookup_opens_without_an_owner(monkeypatch, owner):
    d, got = _real_dialogs(monkeypatch, owner)
    assert d.ask_save("a.csv", ".csv", "CSV") == "x"
    assert got == [0]


def test_the_owner_is_never_the_foreground_window():
    """前面の窓を持ち主にする口を残さない（`GetForegroundWindow` を native_files で使わない）。
    起動の口は Link の窓を探す関数を渡す。"""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "webui", "native_files.py"), encoding="utf-8") as f:
        assert "GetForegroundWindow" not in f.read()
    with open(os.path.join(here, "webui", "__main__.py"), encoding="utf-8") as f:
        assert "Dialogs(owner=lambda: edge.app_window(profile))" in f.read()


# ---- 188 巡目の指摘（B-425・B-426） ---------------------------------------------------
def test_a_body_that_was_not_read_does_not_empty_the_chosen_file(web, tmp_path):
    """B-425＝長さが不正・上限超えの本文は読まない（None）＝それを空の中身として上書きしない。"""
    target = tmp_path / "keep.csv"
    target.write_bytes(b"old")
    web.fake.answer = str(target)
    key = _post(web, "/api/file/pick_save", {"name": "keep.csv", "ext": ".csv"})[1]["id"]
    conn = http.client.HTTPConnection("127.0.0.1", web.port, timeout=10)
    conn.putrequest("POST", f"/api/file/write?id={key}", skip_host=True, skip_accept_encoding=True)
    conn.putheader("Host", f"127.0.0.1:{web.port}")
    conn.putheader("X-Token", web.token)
    conn.putheader("Content-Length", "-1")
    conn.endheaders()
    resp = conn.getresponse()
    code, d = resp.status, json.loads(resp.read())
    conn.close()
    assert code == 413 and d["message"]
    assert target.read_bytes() == b"old"
    assert _post(web, f"/api/file/write?id={key}", raw=b"x")[0] == 400   # 鍵は捨てた


def test_each_write_uses_its_own_temporary_file(tmp_path, monkeypatch):
    """B-426＝同じ先への保存が重なっても、一時ファイルを取り合わない（名前が書くたびに別）。"""
    used = []
    real = os.replace
    monkeypatch.setattr(native_files.os, "replace", lambda a, b: used.append(a) or real(a, b))
    target = str(tmp_path / "same.png")
    native_files.write_bytes(target, b"1")
    native_files.write_bytes(target, b"2")
    assert len(set(used)) == 2 and all(os.path.dirname(u) == str(tmp_path) for u in used)
    assert open(target, "rb").read() == b"2"
    assert [p for p in os.listdir(tmp_path) if p.endswith(".rstmp")] == []


def test_a_body_cut_short_does_not_replace_the_chosen_file(web, tmp_path):
    """B-427＝宣言より短く切れた本文（送り手が途中で閉じた）で保存先を上書きしない。"""
    import socket
    target = tmp_path / "keep.png"
    target.write_bytes(b"old")
    web.fake.answer = str(target)
    key = _post(web, "/api/file/pick_save", {"name": "keep.png", "ext": ".png"})[1]["id"]
    head = (f"POST /api/file/write?id={key} HTTP/1.1\r\nHost: 127.0.0.1:{web.port}\r\n"
            f"X-Token: {web.token}\r\nContent-Length: 100\r\n\r\n").encode("ascii")
    with socket.create_connection(("127.0.0.1", web.port), timeout=10) as s:
        s.sendall(head + b"partial")
        s.shutdown(socket.SHUT_WR)
        reply = b""
        while chunk := s.recv(65536):
            reply += chunk
    assert reply.startswith(b"HTTP/1.0 413") or reply.startswith(b"HTTP/1.1 413"), reply[:80]
    assert b"7/100" in reply
    assert target.read_bytes() == b"old"


# ---- 190 巡目の指摘（B-428・B-429） ---------------------------------------------------
def _raw_write(web, key, headers: str, body: bytes) -> bytes:
    import socket
    head = (f"POST /api/file/write?id={key} HTTP/1.1\r\nHost: 127.0.0.1:{web.port}\r\n"
            f"X-Token: {web.token}\r\n{headers}\r\n").encode("ascii")
    with socket.create_connection(("127.0.0.1", web.port), timeout=10) as s:
        s.sendall(head + body)
        s.shutdown(socket.SHUT_WR)
        reply = b""
        while chunk := s.recv(65536):
            reply += chunk
    return reply


@pytest.mark.parametrize("headers,body", [
    ("Transfer-Encoding: chunked\r\n", b"3\r\nnew\r\n0\r\n\r\n"),     # 分割送り
    ("", b""),                                                       # 長さの見出しが無い
])
def test_a_body_without_a_length_does_not_empty_the_chosen_file(web, tmp_path, headers, body):
    """B-428＝長さの分からない本文を、空の中身として書かない。"""
    target = tmp_path / "keep.kml"
    target.write_bytes(b"old")
    web.fake.answer = str(target)
    key = _post(web, "/api/file/pick_save", {"name": "keep.kml", "ext": ".kml"})[1]["id"]
    reply = _raw_write(web, key, headers, body)
    assert b" 413 " in reply.split(b"\r\n", 1)[0], reply[:80]
    assert target.read_bytes() == b"old"


def test_an_empty_file_with_a_zero_length_is_still_saved(web, tmp_path):
    """B-428 の直しの裏＝長さ 0 と言った空の中身は、正しく空のファイルとして書く。"""
    target = tmp_path / "empty.csv"
    target.write_bytes(b"old")
    web.fake.answer = str(target)
    key = _post(web, "/api/file/pick_save", {"name": "empty.csv", "ext": ".csv"})[1]["id"]
    assert _post(web, f"/api/file/write?id={key}", raw=b"")[0] == 200
    assert target.read_bytes() == b""


def test_the_temporary_name_stays_short_for_a_long_file_name(tmp_path, monkeypatch):
    """B-429＝保存名を一時ファイルの頭に使わない＝長い保存名でも名前の上限（255 字）を超えない。"""
    used = []
    real = os.replace
    monkeypatch.setattr(native_files.os, "replace", lambda a, b: used.append(a) or real(a, b))
    native_files.write_bytes(str(tmp_path / ("n" * 60 + ".png")), b"1")
    assert len(os.path.basename(used[0])) < 30


# ---- 191 巡目の指摘（B-430） ---------------------------------------------------------
@pytest.mark.parametrize("headers", [
    "Content-Length: \r\n",                                          # 空の値
    "Content-Length: +0\r\n",                                        # 符号
    "Content-Length: 0_0\r\n",                                       # int() が読む区切り
    "Content-Length: 0\r\nContent-Length: 0\r\n",                    # 見出しが 2 つ
])
def test_a_length_that_is_not_plain_digits_does_not_empty_the_chosen_file(web, tmp_path, headers):
    """B-430＝数字だけの 1 つの長さでなければ、長さ 0 と読んで空で上書きしない。"""
    target = tmp_path / "keep.csv"
    target.write_bytes(b"old")
    web.fake.answer = str(target)
    key = _post(web, "/api/file/pick_save", {"name": "keep.csv", "ext": ".csv"})[1]["id"]
    reply = _raw_write(web, key, headers, b"")
    assert b" 413 " in reply.split(b"\r\n", 1)[0], reply[:80]
    assert target.read_bytes() == b"old"
