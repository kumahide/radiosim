"""
webui/native_files.py
=====================
Windows の「名前を付けて保存」「開く」の画面を **Python 側から**出し、ファイルを読み書きする（B-424）。

なぜ Edge に任せないか＝組織のポリシーのある Edge は、ファイルの API（`showSaveFilePicker`）・
ダウンロード・ファイルを選ぶ画面を、それぞれ断れる（`DefaultFileSystemWriteGuardSetting`・
`DownloadRestrictions`・`AllowFileSelectionDialogs` ほか）。会社 PC では Link の保存が 1 つも
できなかった。Python は Edge のポリシーの外にいる＝Windows ではいつもこちらで読み書きする。

- 画面は `comdlg32` の `GetSaveFileNameW`／`GetOpenFileNameW`（ctypes だけ・足す依存なし）。
- 持ち主の窓＝Link の窓（`Dialogs(owner=...)` が探す＝`edge.app_window`）＝画面は Link の窓の
  前に出て、閉じるまで Link の窓を止める（モーダル）。⚠️ 前面の窓を持ち主にしない＝押した直後に
  別のアプリへ移ると、そのアプリが止まる（試しで見つけた穴・B-424）。見つからなければ持ち主なし。
- 同時に開く画面は 1 つ（2 つ目は `DialogBusy`）。
- 書くのは同じフォルダの一時ファイルへ書いてから差し替える（途中で失敗しても元のファイルを壊さない）。

試験は `Dialogs` の偽物を `WebServer(dialogs=...)` へ渡す（本物は画面を出して止まる）。
"""

from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
import threading
from typing import Callable

#: 拡張子＝`.` と英数字だけ（画面のフィルタと既定の拡張子に入れる）
_EXT_RE = re.compile(r"^\.[A-Za-z0-9]{1,12}$")
#: ファイル名に使えない字（Windows）と制御文字
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MAX_PATH_BUF = 32768
#: 開いて読むファイルの上限（`.rsproj`・設定の JSON＝送り先の口が 1 MiB で断る）
MAX_OPEN_BYTES = 16 * 1024 * 1024


class DialogError(Exception):
    """画面を出せない・読み書きできない＝`str(e)` は Windows の言葉（画面の 1 文に埋める）。"""


class DialogBusy(DialogError):
    """もう 1 つ画面が開いている。"""


def valid_ext(ext: object) -> bool:
    return isinstance(ext, str) and bool(_EXT_RE.match(ext))


def safe_name(name: object, ext: str) -> str:
    """保存の画面に最初に入れておく名前＝フォルダを外し、使えない字を `_` に。空なら `file<ext>`。"""
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = _BAD_NAME.sub("_", base).strip().rstrip(". ")
    return base[:200] or f"file{ext}"


def _filter(ext: str, desc: str) -> str:
    """`説明 (*.ext)\\0*.ext\\0すべて (*.*)\\0*.*\\0\\0`。"""
    desc = _BAD_NAME.sub(" ", desc or ext[1:].upper())[:64].strip() or ext[1:].upper()
    return f"{desc} (*{ext})\0*{ext}\0*.*\0*.*\0\0"


def write_bytes(path: str, data: bytes) -> None:
    """同じフォルダの一時ファイルへ書いてから差し替える。失敗は `DialogError`（一時ファイルは消す）。

    一時ファイルの名前は書くたびに別（`mkstemp`）＝同じ先への保存が重なっても、互いの一時
    ファイルを上書きしない（B-426＝保存先と pid だけで名付けていた）。名前の頭は短い固定の字＝
    長い保存名でも名前の上限（255 字）を超えない（B-429＝保存名を丸ごと頭にしていた）。
    """
    tmp = ""
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix="~rs", suffix=".rstmp")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except OSError as e:
        if tmp:                                          # 作れていたら消す（作る前の失敗は消す物が無い）
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise DialogError(e.strerror or str(e)) from e


def read_text(path: str) -> str:
    """UTF-8（BOM 付きも）で読む。大きすぎ・読めない・字が化けるは `DialogError`。"""
    try:
        if os.path.getsize(path) > MAX_OPEN_BYTES:
            raise DialogError(f"> {MAX_OPEN_BYTES // (1024 * 1024)} MiB")
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise DialogError(e.strerror or str(e)) from e
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise DialogError(str(e)) from e


class Dialogs:
    """本物＝Windows の画面。`available` が偽（Windows の外）なら画面は Edge に任せる。"""

    def __init__(self, owner: "Callable[[], int | None] | None" = None) -> None:
        self._lock = threading.Lock()
        #: 画面の持ち主の窓を返す（Link の窓・無ければ None）。None なら持ち主なしで出す
        self._owner = owner
        self.available = sys.platform == "win32" and _load() is not None

    def ask_save(self, name: str, ext: str, desc: str) -> "str | None":
        """保存先のフルパス。閉じたら None。"""
        return self._run(save=True, name=name, ext=ext, desc=desc)

    def ask_open(self, ext: str, desc: str) -> "str | None":
        """開くファイルのフルパス。閉じたら None。"""
        return self._run(save=False, name="", ext=ext, desc=desc)

    def _run(self, *, save: bool, name: str, ext: str, desc: str) -> "str | None":
        if not self.available:
            raise DialogError("no native dialog")
        if not self._lock.acquire(blocking=False):
            raise DialogBusy("busy")
        try:
            return _show(save, name, ext, desc, self._find_owner())
        finally:
            self._lock.release()

    def _find_owner(self) -> int:
        if self._owner is None:
            return 0
        try:
            return int(self._owner() or 0)
        except Exception:                                # 探せない＝持ち主なしで出す（保存は止めない）
            logging.getLogger("radiosim").exception("native dialog: owner lookup failed")
            return 0


# ---- Windows の画面（ctypes） ---------------------------------------------------
_api = None


def _load():
    """`(comdlg32, ole32, OPENFILENAMEW)`。読めなければ None。"""
    global _api
    if _api is not None:
        return _api
    try:
        import ctypes
        from ctypes import wintypes
        comdlg32 = ctypes.WinDLL("comdlg32")
        ole32 = ctypes.WinDLL("ole32")
    except (ImportError, AttributeError, OSError):
        return None

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE), ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR), ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR), ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", ctypes.c_void_p), ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    for fn in (comdlg32.GetSaveFileNameW, comdlg32.GetOpenFileNameW):
        fn.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
        fn.restype = wintypes.BOOL
    comdlg32.CommDlgExtendedError.restype = wintypes.DWORD
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    _api = (comdlg32, ole32, OPENFILENAMEW)
    return _api


_OFN_OVERWRITEPROMPT = 0x2
_OFN_HIDEREADONLY = 0x4
_OFN_NOCHANGEDIR = 0x8
_OFN_PATHMUSTEXIST = 0x800
_OFN_FILEMUSTEXIST = 0x1000
_OFN_EXPLORER = 0x80000
_FNERR_INVALIDFILENAME = 0x3002


def _show(save: bool, name: str, ext: str, desc: str, owner: int = 0) -> "str | None":
    import ctypes
    api = _load()
    if api is None:
        raise DialogError("no native dialog")
    comdlg32, ole32, OPENFILENAMEW = api
    hr = ole32.CoInitializeEx(None, 0x2)                 # 単一スレッドのアパートメント（画面の約束）
    try:
        for first in ((safe_name(name, ext) if save else ""), ""):   # 名前が断られたら空で出し直す
            buf = ctypes.create_unicode_buffer(first, _MAX_PATH_BUF)
            filt = ctypes.create_unicode_buffer(_filter(ext, desc))
            defext = ctypes.create_unicode_buffer(ext[1:])
            ofn = OPENFILENAMEW()
            ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
            ofn.hwndOwner = owner or None                # Link の窓（0＝持ち主なし）
            ofn.lpstrFilter = ctypes.cast(filt, ctypes.c_wchar_p)
            ofn.nFilterIndex = 1
            ofn.lpstrFile = ctypes.cast(buf, ctypes.c_wchar_p)
            ofn.nMaxFile = _MAX_PATH_BUF
            ofn.lpstrDefExt = ctypes.cast(defext, ctypes.c_wchar_p)
            ofn.Flags = (_OFN_EXPLORER | _OFN_HIDEREADONLY | _OFN_NOCHANGEDIR | _OFN_PATHMUSTEXIST
                         | (_OFN_OVERWRITEPROMPT if save else _OFN_FILEMUSTEXIST))
            ok = (comdlg32.GetSaveFileNameW if save else comdlg32.GetOpenFileNameW)(ctypes.byref(ofn))
            if ok:
                return buf.value
            code = comdlg32.CommDlgExtendedError()
            if code == 0:                                # 取り消した
                return None
            if code != _FNERR_INVALIDFILENAME or not first:
                raise DialogError(f"CommDlgExtendedError 0x{code:04X}")
        return None
    finally:
        if hr in (0, 1):                                 # S_OK・S_FALSE＝対にして閉じる
            ole32.CoUninitialize()
