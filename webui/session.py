"""
webui/session.py
================
新しい画面の**入力を次の起動へ持ち越す**（B-414・2026-12-11 経営者「入力と表の両方」）。

- 入力の集合＝`config.save_sim` で設定ファイル（`radiosim_conf.json`）の sim の鍵へ。旧画面と同じ置き場
  ＝起動の `AppState(config.select_sim(cfg))` がそのまま読む。
- 作業面＝今の面と面ごとの入力（複数経路の表・条件探索・中継）を、設定ファイルと同じフォルダの
  `radiosim_session.json` へ。起動の `restore` が読み、面ごとに `sheets.check` を通った分だけ戻す
  （壊れた面・知らない面は捨てて既定のまま＝ほかの面は戻す）。
- 計算方式（`calc_profile`）は持ち越さない＝欄ではなく開いたファイルの属性。持ち越すと 3.x の
  `.rsproj` を一度開いただけで v1 が起動のたびに残り、画面に既定へ戻す道が無い（旧画面も持ち越さなかった）。

🔑 **書くのは版が進んだときだけ**＝`Saver` が 1 秒ごとに版を見て、進んでいれば書く（欄を打つたびに
書かない）。閉じるときは入口（`__main__`）が最後に 1 回 `save_if_changed` を呼ぶ。書き方は
`config.save_config` と同じ原子的な置き換え（途中で落ちても前のファイルが丸ごと残る）。
⚠️ 書けなくても止めない（設定の保存と同じ＝ログに出すだけ）。
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from typing import Any

from core import config
from webui import sheets as sheets_mod
from webui.state import AppState

logger = logging.getLogger("radiosim")

#: 作業面の持ち越しのファイル（設定ファイルと同じフォルダ＝ポータブル版は展開したフォルダ）。
SESSION_FILE = os.path.join(os.path.dirname(config.CONFIG_FILE), "radiosim_session.json")

#: ファイルの形の版（形を変えたら上げる＝違う版は読まない）。
FORMAT = 1


def load(path: str = SESSION_FILE) -> "tuple[str | None, dict[str, Any]]":
    """持ち越しのファイル → (面 か None, {面: 検査を通った入力})。無い・読めないときは (None, {})。"""
    if not os.path.exists(path):
        return None, {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("Session load error: %s", e)
        return None, {}
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        logger.warning("Session load error: unknown format")
        return None, {}
    workspace = data.get("workspace")
    if workspace not in sheets_mod.WORKSPACES:
        workspace = None
    sheets: dict[str, Any] = {}
    raw = data.get("sheets")
    for name, value in (raw.items() if isinstance(raw, dict) else ()):
        try:
            sheets[name] = sheets_mod.check(name, value)
        except sheets_mod.SheetError as e:          # 壊れた面だけ捨てる（ほかは戻す）
            logger.warning("Session load error: %s", e)
    return workspace, sheets


def restore(state: AppState, path: str = SESSION_FILE) -> None:
    """起動の直後（計算のスレッドより先）に、持ち越した作業面を戻す。無ければ何もしない。"""
    workspace, sheets = load(path)
    if workspace is not None or sheets:
        state.update({}, workspace=workspace, sheets=sheets)


def _write(data: dict, path: str) -> bool:
    """`config.save_config` と同じ原子的な書き方（同じフォルダの一時ファイル → `os.replace`）。"""
    directory = os.path.dirname(os.path.abspath(path))
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".radiosim_session-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception as e:
        logger.warning("Session save error: %s", e)
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False
    return True


class Saver:
    """版が進んだら、入力の集合と作業面を書く（計算のスレッドとは別の 1 本＋閉じるときの 1 回）。"""

    def __init__(self, state: AppState, *, conf_path: str = config.CONFIG_FILE,
                 session_path: str = SESSION_FILE, interval: float = 1.0) -> None:
        self.state = state
        self._conf_path, self._session_path = conf_path, session_path
        self._interval = interval
        self._lock = threading.Lock()
        self._saved = state.version          # 起動した時の姿＝読んだものなので書かない

    def save_if_changed(self) -> bool:
        """版が最後に試した時から進んでいれば書く。両方書けたら True。

        書けなかった版を毎秒書き直さない＝書けないフォルダでログが 1 秒ごとに積もる。次に版が
        進んだときに書き直す（閉じる前の最後の 1 回も同じ）。
        """
        with self._lock:
            version, inputs, workspace, sheets = self.state.session()
            if version == self._saved:
                return False
            self._saved = version
            ok_conf = config.save_sim(inputs, self._conf_path)
            ok_session = _write({"format": FORMAT, "workspace": workspace, "sheets": sheets},
                                self._session_path)
            return ok_conf and ok_session

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.wait(self._interval):
            try:
                self.save_if_changed()
            except Exception:
                logger.exception("webui: 入力の持ち越しの保存に失敗")
