"""
webui/edge.py
=============
Edge を**専用プロファイルのアプリモード**で開き、閉じたら戻る（試作 `b_edge_app/main.py`）。

⚠️ 既に同じプロファイルの Edge が開いていると、起こした親はすぐ終わって窓は別の Edge へ
渡される＝親の終わりでは閉じたと分からない。そこで `_HANDOFF_S` より早く親が終わったら、
窓の閉じはページの `/api/bye`（`WebServer.page_left`）で知る。

起こす（`open_window`）と待つ（`wait_window`）を分けてある＝入口は core を読む前に窓を
起こし、読み込みと Edge の立ち上がりを重ねる（`webui/__main__.py`・I-232）。
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import threading
import time

_HANDOFF_S = 3.0
_EDGE_REL = os.path.join("Microsoft", "Edge", "Application", "msedge.exe")
_APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"


def find_edge() -> "str | None":
    """msedge.exe の場所。App Paths（HKLM→HKCU）→既定の置き場の順。無ければ None。"""
    try:
        import winreg
    except ImportError:                                  # Windows の外
        return None
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, _APP_PATHS) as k:
                path, _ = winreg.QueryValueEx(k, "")
        except OSError:
            continue
        if path and os.path.isfile(path):
            return path
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            path = os.path.join(base, _EDGE_REL)
            if os.path.isfile(path):
                return path
    return None


def edge_command(edge: str, url: str, profile_dir: str, maximized: bool = True,
                 bounds: "tuple[int, int, int, int] | None" = None) -> "list[str]":
    """`maximized=False`＝文書の別窓（I-269＝アプリの窓と横に並べて読む）。

    `bounds`＝`(x, y, 幅, 高さ)`（DIP）。⚠️ 効くのは、その Edge が新しく立ち上がるときだけ
    （開いている Edge へ渡すと無視される＝B-400）。
    """
    place = ([f"--window-position={bounds[0]},{bounds[1]}", f"--window-size={bounds[2]},{bounds[3]}"]
             if bounds else [])
    return [
        edge, f"--app={url}", f"--user-data-dir={profile_dir}",
        "--no-first-run", "--no-default-browser-check", "--disable-sync",
    ] + (["--start-maximized"] if maximized else []) + place


def doc_profile(profile_dir: str) -> str:
    """文書の別窓のプロファイル（アプリの窓のと別＝B-400）。"""
    return profile_dir + "_docs"


def side_bounds() -> "tuple[int, int, int, int] | None":
    """主の画面の作業領域（タスクバーを除く）の右半分＝`(x, y, 幅, 高さ)`（DIP）。取れなければ None。

    DIP に直すのは、Edge が窓の大きさの引数を DIP で読むから（拡大 150% の画面で、物理の画素の
    ままだとはみ出す）。DPI を知らない子でも知る子でも、作業領域と DPI は同じ物差しで返る。
    """
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32                    # type: ignore[attr-defined]
    except (ImportError, AttributeError, OSError):       # Windows の外
        return None
    rect = wintypes.RECT()
    if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):   # SPI_GETWORKAREA
        return None
    try:
        dpi = int(user32.GetDpiForSystem()) or 96
    except (AttributeError, OSError):                    # Windows 10 の 1607 より前
        dpi = 96
    left, top = rect.left * 96 // dpi, rect.top * 96 // dpi
    width, height = (rect.right - rect.left) * 96 // dpi, (rect.bottom - rect.top) * 96 // dpi
    if width < 2 or height < 1:
        return None
    half = width // 2
    return left + half, top, width - half, height


class Listener:
    """`127.0.0.1` の空きのポートで**待ち始めた**受け口と、起動ごとの鍵。

    core を読む前に作れる（標準ライブラリだけ）＝入口はこれの URL で先に Edge を起こし、
    サーバー（`WebServer`）が応え始めるまでの接続は待ち行列で待たせる。
    """

    def __init__(self) -> None:
        self.sock = socket.create_server(("127.0.0.1", 0))
        host, port = self.sock.getsockname()[:2]
        self.address: "tuple[str, int]" = (host, port)
        self.token = secrets.token_urlsafe(24)

    @property
    def url(self) -> str:
        """Edge に渡す URL（鍵は断片＝サーバーへは送られない・JS が読む）。"""
        return f"http://127.0.0.1:{self.address[1]}/#{self.token}"


class Window:
    """起こした Edge の親プロセスと、起こした時刻（渡しの見分けに使う）。"""

    def __init__(self, proc: "subprocess.Popen[bytes]") -> None:
        self.proc = proc
        self.started = time.monotonic()


def open_window(edge: str, url: str, profile_dir: str) -> Window:
    """アプリの窓を起こすだけ（待たない）＝サーバーが応え始める前に起こしてよい（接続は待ち行列で待つ）。"""
    os.makedirs(profile_dir, exist_ok=True)
    return Window(subprocess.Popen(edge_command(edge, url, profile_dir)))


def open_doc_window(edge: str, url: str, profile_dir: str) -> Window:
    """文書の別窓（I-269）を、画面の右半分に最大化せずに起こす（待たない）。

    ⚠️ **プロファイルをアプリの窓と分ける**（B-400）＝同じプロファイルだと、起こした Edge は
    開いているアプリの窓の Edge へ渡され、新しい窓はいま前にある窓（最大化したアプリの窓）の
    状態を受け継いで最大化で開く。渡した先では大きさ・位置の引数も無視され、ページの
    `window.open` の小窓も同じく最大化で開いた（2026-12-08 開発機の Edge で試した）。
    `profile_dir` はアプリの窓のもの（文書のは `doc_profile` で隣に作る）。
    """
    docs = doc_profile(profile_dir)
    os.makedirs(docs, exist_ok=True)
    return Window(subprocess.Popen(edge_command(edge, url, docs, maximized=False, bounds=side_bounds())))


def wait_window(win: Window, closed: threading.Event) -> None:
    """窓が閉じるまで待つ。`closed` はページの側の閉じ（`/api/bye`）で立つ。"""
    proc, started = win.proc, win.started
    while not closed.wait(0.5):
        if proc.poll() is not None:
            break
    if not closed.is_set() and time.monotonic() - started <= _HANDOFF_S:
        closed.wait()                                    # 別の Edge へ渡された＝ページの閉じを待つ
