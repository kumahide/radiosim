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

import logging
import os
import secrets
import socket
import subprocess
import threading
import time
from typing import Callable

_HANDOFF_S = 3.0
_NO_OCCLUSION = "--disable-features=CalculateNativeWinOcclusion"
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

    `_NO_OCCLUSION`＝Edge が「ほかの窓に隠れている」と見て描くのを止める仕掛けを切る（B-413＝
    裏で開いた窓が、前に来ても灰色のまま描かれず、動かすと描かれた）。
    """
    place = ([f"--window-position={bounds[0]},{bounds[1]}", f"--window-size={bounds[2]},{bounds[3]}"]
             if bounds else [])
    return [
        edge, f"--app={url}", f"--user-data-dir={profile_dir}",
        "--no-first-run", "--no-default-browser-check", "--disable-sync",
        _NO_OCCLUSION,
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
    """アプリの窓を起こすだけ（待たない）＝サーバーが応え始める前に起こしてよい（接続は待ち行列で待つ）。

    窓が見えたら前へ出す（B-413＝インストーラの「起動する」から起こすと、起こす側が前に
    いないので Windows が前に出させず、裏で開いて灰色のまま描かれないことがあった）。
    """
    os.makedirs(profile_dir, exist_ok=True)
    return _open_forward(edge_command(edge, url, profile_dir), profile_dir, "app-window-forward")


def _open_forward(cmd: "list[str]", profile_dir: str, name: str) -> Window:
    """Edge を起こし、裏のスレッドで新しく見えたそのプロファイルの窓を前へ出す。"""
    before = {hwnd for hwnd, _ in top_windows()}
    win = Window(subprocess.Popen(cmd))
    threading.Thread(target=bring_forward, args=(win.proc, before, profile_dir), daemon=True,
                     name=name).start()
    return win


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
    return _open_forward(edge_command(edge, url, docs, maximized=False, bounds=side_bounds()),
                         docs, "doc-window-forward")


# ── 窓を前へ出す（B-404・B-412・B-413）────────────────────────────────────────
# 文書の窓を起こすのは裏のサーバー（前にいないプロセス）なので、Windows は新しい窓を前に
# 出させず、アプリの窓の裏で開いた。アプリの窓も、前にいないプロセス（インストーラの
# 「起動する」）から起こされると同じく裏で開く（B-413）。窓が見えたら、前面の窓の入力に
# つないで前へ出す。
# ⚠️ そのプロファイルの Edge が既に開いていると、起こした親はすぐ終わり、窓はその Edge へ
# 渡される。その Edge は前の起動（アプリを閉じても文書の窓は残る）が起こしたこともある＝pid
# では見分けられない。**そのプロファイルで動く Edge か**をコマンドラインで見分ける（B-412）。

_EDGE_CLASS = "Chrome_WidgetWin_1"
_FORWARD_S = 10.0
_KEEP_S = 3.0                                          # 前へ出した後に見張る長さ（B-413）
_TRIES = 3


def command_line(pid: int) -> str:
    """プロセスのコマンドライン。取れなければ空（Windows の外・権限が無い・もう無い）。

    `NtQueryInformationProcess` の `ProcessCommandLineInformation`（60・Windows 8.1 から）。
    """
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32                # type: ignore[attr-defined]
        ntdll = ctypes.windll.ntdll                      # type: ignore[attr-defined]
    except (ImportError, AttributeError, OSError):
        return ""
    kernel32.OpenProcess.restype = wintypes.HANDLE
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    handle = kernel32.OpenProcess(0x1000, False, pid)    # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = ctypes.c_ulong(0)
        ntdll.NtQueryInformationProcess(wintypes.HANDLE(handle), 60, None, 0, ctypes.byref(size))
        if not size.value:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if ntdll.NtQueryInformationProcess(wintypes.HANDLE(handle), 60, buf, size, ctypes.byref(size)) != 0:
            return ""

        class _Text(ctypes.Structure):                   # UNICODE_STRING（字は buf の中を指す）
            _fields_ = [("length", ctypes.c_ushort), ("maximum", ctypes.c_ushort), ("buffer", ctypes.c_void_p)]

        text = _Text.from_buffer(buf)
        return ctypes.wstring_at(text.buffer, text.length // 2) if text.buffer else ""
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))


def runs_profile(cmd: str, profile_dir: str) -> bool:
    """コマンドラインがこのプロファイルの Edge か（大文字小文字と `/` `\\` の違いは見ない）。

    ⚠️ アプリの窓のプロファイル（`edge_profile`）は文書の（`edge_profile_docs`）の頭と同じ
    ＝引数の終わり（空白・引用符・行末）まで見る。
    ⚠️ 値だけを引用符で囲んだ形（`--user-data-dir="D:\\…\\edge_profile"`）も認める＝渡された先の
    Edge（既に動いていたもの）のコマンドラインはこの形だった（2026-12-12 開発機・B-424）。
    """
    path = os.path.normcase(os.path.normpath(profile_dir))
    text = os.path.normcase(cmd)
    for flag in (f"--user-data-dir={path}", f'--user-data-dir="{path}"'):
        i = text.find(flag)
        while i >= 0:
            end = i + len(flag)
            if end == len(text) or text[end] in ' "':
                return True
            i = text.find(flag, end)
    return False


def top_windows() -> "list[tuple[int, int]]":
    """見えている最上位の Edge の窓（持ち主の窓の無いもの）＝`(hwnd, pid)` を前から順に。Windows の外は空。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32                    # type: ignore[attr-defined]
    except (ImportError, AttributeError, OSError):
        return []
    found: "list[tuple[int, int]]" = []
    buf = ctypes.create_unicode_buffer(64)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):     # GW_OWNER
            user32.GetClassNameW(hwnd, buf, len(buf))
            if buf.value == _EDGE_CLASS:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                found.append((int(hwnd), int(pid.value)))
        return True

    user32.EnumWindows(each, 0)
    return found


def app_window(profile_dir: str, windows: "list[tuple[int, int]] | None" = None,
               cmdline: "Callable[[int], str] | None" = None) -> "int | None":
    """そのプロファイル（`profile_dir`）で動く Edge の、見えている最上位の窓のうち、いちばん前の 1 つ。

    保存・開く画面の持ち主にする（B-424）＝前面の窓を持ち主にすると、押した直後に別の
    アプリへ移ったとき、そのアプリが画面の閉じるまで止まる。無ければ None（持ち主なしで出す）。
    `windows`・`cmdline` は試験が偽物を渡す口。
    """
    cmdline = cmdline or command_line
    seen: "dict[int, bool]" = {}
    for hwnd, pid in (top_windows() if windows is None else windows):
        if pid not in seen:
            seen[pid] = runs_profile(cmdline(pid), profile_dir)
        if seen[pid]:
            return hwnd
    return None


def new_window(windows: "list[tuple[int, int]]", before: "set[int]",
               ours: "Callable[[int], bool]") -> "int | None":
    """起こす前に無かった窓のうち、起こした Edge（起こした親か、渡された先）のもの＝いちばん前の 1 つ。"""
    for hwnd, pid in windows:
        if hwnd not in before and ours(pid):
            return hwnd
    return None


def raise_window(hwnd: int) -> bool:
    """窓を前へ出す。前面の窓のスレッドの入力につないでから出す（つながないと Windows が黙って断る）。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32                    # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32                # type: ignore[attr-defined]
    except (ImportError, AttributeError, OSError):
        return False
    user32.GetForegroundWindow.restype = wintypes.HWND
    target = wintypes.HWND(hwnd)
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    me = kernel32.GetCurrentThreadId()
    attached = bool(fg_tid and fg_tid != me and user32.AttachThreadInput(me, fg_tid, True))
    try:
        if user32.IsIconic(target):
            user32.ShowWindow(target, 9)                 # SW_RESTORE
        user32.BringWindowToTop(target)
        if user32.SetForegroundWindow(target):
            return True
        user32.SwitchToThisWindow(target, True)          # 断られたら Alt+Tab と同じ口で（B-413）
        return foreground() == hwnd
    finally:
        if attached:
            user32.AttachThreadInput(me, fg_tid, False)


def foreground() -> int:
    """いま前面の窓（無い・Windows の外は 0）。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32                    # type: ignore[attr-defined]
    except (ImportError, AttributeError, OSError):
        return 0
    user32.GetForegroundWindow.restype = wintypes.HWND
    return int(user32.GetForegroundWindow() or 0)


def describe(hwnd: int, title: bool = False) -> str:
    """ログ用の窓の名札＝`クラス名/pid`（前面が無ければ `none`）。

    `title`＝題も付ける。⚠️ 利用者のほかの窓の題（メールの件名など）をログへ書かないよう、
    このアプリの窓のときだけ付ける。
    """
    if not hwnd:
        return "none"
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32                    # type: ignore[attr-defined]
    except (ImportError, AttributeError, OSError):
        return str(hwnd)
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(wintypes.HWND(hwnd), buf, len(buf))
    cls = buf.value
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, len(buf))
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return f"{cls}/{pid.value}[{buf.value[:30]}]" if title else f"{cls}/{pid.value}"


def keep_forward(hwnd: int, keep: float = _KEEP_S, tries: int = _TRIES) -> "list[str]":
    """窓を前へ出し、`keep` 秒のあいだ見張る＝前面がほかへ移ったら出し直す（`tries` 回まで）。

    B-413＝起こした直後は、起こした側（インストーラ）の窓の閉じなどで前面が動く。1 回出して
    終わりにしない。返り値＝ログに残す出来事（いつ・どこから・出せたか）。
    """
    events: "list[str]" = []
    start = time.monotonic()
    done = 0
    while True:
        now = time.monotonic() - start
        fg = foreground()
        if fg != hwnd and done < tries:
            done += 1
            ok = raise_window(hwnd)
            events.append(f"{now:.1f}s from {describe(fg)} -> {'ok' if ok else 'refused'}")
        if now >= keep:
            break
        time.sleep(0.1)
    events.append(f"front at {keep:.1f}s: {'yes' if foreground() == hwnd else 'no (' + describe(foreground()) + ')'}")
    return events


def bring_forward(proc: "subprocess.Popen[bytes]", before: "set[int]", profile_dir: str,
                  timeout: float = _FORWARD_S, keep: float = _KEEP_S) -> "int | None":
    """起こした窓が見えるまで待ち、前へ出す。出した窓（見つからなければ None）。

    窓の持ち主は、起こした親か、そのプロファイル（`profile_dir`）で開いている Edge
    （起こした親が窓を渡した先＝前の起動が起こしたものでもよい・B-412）。
    """
    pid = getattr(proc, "pid", None)
    if pid is None:
        return None
    seen: "dict[int, bool]" = {pid: True}

    def ours(p: int) -> bool:
        if p not in seen:
            seen[p] = runs_profile(command_line(p), profile_dir)
        return seen[p]

    log = logging.getLogger("radiosim")
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        hwnd = new_window(top_windows(), before, ours)
        if hwnd is not None:
            seen_at = time.monotonic() - start
            events = keep_forward(hwnd, keep)
            log.info("window forward (%s): seen at %.1fs; %s", os.path.basename(profile_dir),
                     seen_at, "; ".join(events))
            return hwnd
        time.sleep(0.1)
    # 見つからなかった＝訳をログで追えるように、その場の様子を残す（B-413）
    windows = top_windows()
    fresh = [f"{describe(h, title=True)} ours" if ours(p) else f"{describe(h)} cmd={len(command_line(p))}"
             for h, p in windows if h not in before]
    poll = getattr(proc, "poll", None)
    log.info("window forward (%s): no new window in %.0fs; launched pid=%s exit=%s; edge windows=%d; new=[%s]",
             os.path.basename(profile_dir), timeout, pid, poll() if poll else "?", len(windows), "; ".join(fresh))
    return None


def wait_window(win: Window, closed: threading.Event) -> None:
    """窓が閉じるまで待つ。`closed` はページの側の閉じ（`/api/bye`）で立つ。"""
    proc, started = win.proc, win.started
    while not closed.wait(0.5):
        if proc.poll() is not None:
            break
    if not closed.is_set() and time.monotonic() - started <= _HANDOFF_S:
        closed.wait()                                    # 別の Edge へ渡された＝ページの閉じを待つ
