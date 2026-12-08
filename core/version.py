"""
version.py
==========
アプリケーション名・バージョン・著作権の一元管理。

バージョンを上げる際はここだけ編集すればよい。
"""

import re

APP_NAME    = "RadioSim Link"
APP_VERSION = "1.0RC1"
APP_FULL    = f"{APP_NAME} {APP_VERSION}"
COPYRIGHT   = "© 2026 BearValley AI Craftworks. All rights reserved."
USER_AGENT  = f"Mozilla/5.0 RadioSim/{APP_VERSION}"

# GitHub のタグの頭（判断点 ⑯）＝タグは「製品名の小文字-版の字」（`link-1.0`・
# `link-1.0RC1`・`link-1.0.1`・`v` なし）。製品名は `APP_VERSION` に入れない。
# 🔑 同じリポジトリに Pro 3.9.x（接頭辞なしの `3.9.1`・`v3.9RC1`）と Field・Drone の
# タグが並ぶ＝更新の確認はこの頭のタグだけを読む（`core/update_check.py`）。
TAG_PREFIX  = "link-"

# 正式版に与える 4 つ目の数。**プレリリースの通し番号より必ず大きい**こと以外に
# 意味は無い（RC は 1 桁台なので、桁を分けておけば衝突しない）。
_FINAL_RANK = 9999


def set_app_name(name: str) -> None:
    """製品名を差し替える（Link 1.0 ステージ11c・上に載る非公開の層が起動の最初に呼ぶ）。

    窓の題（`webui/server.py` が `index.html` の `<title>` に入れる）・「設定」の枠の版の表示・
    `APP_FULL` が変わる。⚠️ 保存先のフォルダ（`core.config.PRODUCT_DIR_NAME`）・タグの頭・
    `USER_AGENT` は変えない＝同じ AppId で Lite を置き換え、設定とキャッシュを引き継ぐ
    （2026-11-09 経営者の決定）。読む側は `version.APP_NAME` を毎回引く（`from` で写さない）。
    """
    global APP_NAME, APP_FULL
    APP_NAME = name
    APP_FULL = f"{APP_NAME} {APP_VERSION}"


def version_tuple(v: str = APP_VERSION) -> tuple[int, int, int, int]:
    """版の字を Windows の 4 数字バージョンへ直す（`buildtools/build_link.py` の version.txt＝インストーラの版比べが使う）。

    `'2.0'` → `(2, 0, 0, 9999)` ／ `'2.1.3'` → `(2, 1, 3, 9999)` ／
    `'2.0RC2'` → `(2, 0, 0, 2)` ／ `'3.0a1'` `'3.0b1'` → `(3, 0, 0, 0)`。

    🔴 **4 つ目は「段階の順番」で、正式版が最大**（B-162）。以前は正式版を 0 に
    しており、**`3.0RC3`＝(3,0,0,3) のほうが `3.0`＝(3,0,0,0) より新しい**と
    読める状態だった＝**文字列の版は正しいのに数字の版だけが逆走**していた
    （Windows の資産管理・配布ツールが見るのはこの 4 数字のほう）。
    ⚠️ **a/b は 0 のまま**＝配布しない段階なので RC より下で順序として正しい。

    🔴 **文法は全体で縛る（`fullmatch`）**＝先頭一致だと `'3.0RCx'` や
    `'3.0-preview1'` が **`'3.0'` として通り、正式版の最高位を名乗る**。
    ⚠️ **正式を最大にしたことで、緩さの被害が重くなった**＝以前は同じ緩さでも
    タイプミスは最下位（0）に落ちるだけだった。**知らない字は `(0,0,0,0)`**
    ＝ビルドは止めず、いちばん古い版として出す（版の字の検査はここの仕事ではない）。
    """
    m = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?(?:RC(\d+)|[ab](\d+))?", v)
    if not m:
        return (0, 0, 0, 0)
    if m.group(4) is not None:           # RC＝通し番号をそのまま
        rank = int(m.group(4))
    elif m.group(5) is not None:         # alpha / beta＝配布しないので最下位
        rank = 0
    else:
        rank = _FINAL_RANK               # 正式
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0), rank)


def is_final(v: str = APP_VERSION) -> bool:
    """正式版か（RC・alpha・beta・読めない字は偽）。更新の確認が「RC も知らせるか」に使う。"""
    return version_tuple(v)[3] == _FINAL_RANK
