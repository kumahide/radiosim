"""
tests/test_claude_hooks.py
==========================
`.claude/` のローカルフック（Claude Code 用の道具）の検証。

**なぜ必要か**: `.claude/` は Python 800 行超あるのに**テストが 1 件も無く**、しかも
全ファイルが `.gitignore` 対象で CI のチェックアウトに存在しない。さらに各フックは
「例外は握りつぶして常に exit 0」（セッション開始/終了を妨げないため）という設計なので、
**壊れても誰も気づかない**のが既定の失敗モードだった。実際 2026-07-25 の 1 セッションで
`session_context.py` から**項目が黙って注入から落ちる欠陥が 2 件**見つかっている：

1. 状態トークンに註釈が付く書き方（`未着手（2.5 前段スライス）`）で正規表現が括弧ごと
   飲み込み、`OPEN_STATES` と一致せず落ちていた（I-009 / I-011 が長期間不可視）。
2. 「ID 000 は記入例テンプレ」として `-000` を除外していたが、記入例の見出しは
   `B-0XX` / `I-0XX`（数字でない）で元々一致せず、**実在の I-000 だけを消していた**。

どちらも「出力の件数を数える」以外に発見手段が無い形＝散文の注意書きでは守れない。
ここを Tier-0（テスト）へ落とすのがこのファイルの役割。

**CI では skip される**（対象が git-ignore で存在しないため）。テスト本体は追跡され、
対象だけが非追跡という構成。実効性はローカルの pytest が担保する＝**2026-09-13
（I-154）以降、Stop フックの決定論ゲート（`tools/qa-hook/gate.mjs`）は毎ターン
「変更が正当化する範囲」だけを回す**（`.claude/` を触った回はこのファイルが
その範囲に入る＝`tools/qa-hook/gate-scope.json` の対応表）。**フル実行は commit/push
の直前に 1 回**（`tools/qa-hook/pre-commit-gate.mjs`）が最後の砦になる。
"""

import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import time

import pytest

from conftest import structural_skip

_HOOK_DIR = os.path.join(os.path.dirname(__file__), "..", ".claude")
_HOOK_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "session_context.py"))

pytestmark = pytest.mark.skipif(
    not os.path.exists(_HOOK_PATH),
    reason=structural_skip(".claude/ は git-ignore（CI には存在しない）。ローカルのみ検証する。"),
)


def _load_hook():
    """`.claude/session_context.py` を単体モジュールとして読み込む。

    `.claude` はパッケージでなく import 可能なパス上にも無いので spec から直接ロードする。
    """
    spec = importlib.util.spec_from_file_location("_session_context", _HOOK_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_session_context"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def hook():
    return _load_hook()


def _doc(*blocks: str) -> list[str]:
    """課題台帳の断片から行列を作る（parse_issues は純関数なのでファイル不要）。"""
    return "\n".join(blocks).splitlines()


_ARCHIVE_HEAD = "## ✅ 確認済み・対応済み（アーカイブ）"


def _item(iid: str, state: str, title: str = "タイトル", resp: str = "") -> str:
    body = f"### ★ {iid}: {title}\n\n- ★ **状態**: {state}\n"
    if resp:
        body += f"- **対応**: {resp}\n"
    return body


# ============================================================
# 未対応項目の抽出（欠陥 1・2 の回帰ガード）
# ============================================================
class TestOpenItems:
    @pytest.mark.parametrize("state", ["未着手", "対応中", "保留"])
    def test_open_states_are_listed(self, hook, state):
        items, _, _ = hook.parse_issues(_doc(_item("B-001", state)))
        assert len(items) == 1 and items[0].startswith(f"B-001({state})")

    @pytest.mark.parametrize("state", ["済", "却下"])
    def test_closed_states_are_not_listed(self, hook, state):
        items, _, _ = hook.parse_issues(_doc(_item("B-001", state, resp="`abc1234`")))
        assert items == []

    @pytest.mark.parametrize("written", [
        "未着手",
        "未着手（2.5 前段スライス＝A-1/A-2 の着手ゲートを閉じる前に実施）",  # 欠陥1
        "`未着手`",
        "保留（設計判断待ち）",                                          # 欠陥1
        "未着手 （全角スペース前置き）",
    ])
    def test_state_annotations_do_not_hide_the_item(self, hook, written):
        """状態トークンの後ろに註釈・バッククォートが付いても拾うこと。

        これを取りこぼすと項目が**警告もなく**注入から消える（I-009/I-011 の実害）。
        """
        items, _, _ = hook.parse_issues(_doc(_item("I-009", written)))
        assert len(items) == 1, f"{written!r} を状態として認識できていない"

    def test_full_width_colon_is_accepted(self, hook):
        items, _, _ = hook.parse_issues(_doc("### ★ B-001: t\n\n- ★ **状態**：未着手\n"))
        assert len(items) == 1

    @pytest.mark.parametrize("iid", ["I-000", "B-000"])
    def test_id_000_is_a_real_item_not_a_template(self, hook, iid):
        """ID 000 を除外してはいけない（欠陥2）。記入例は `B-0XX` で数字ではない。"""
        items, _, _ = hook.parse_issues(_doc(_item(iid, "保留")))
        assert len(items) == 1 and items[0].startswith(iid)

    def test_template_placeholder_is_ignored(self, hook):
        """記入例テンプレ（`B-0XX`/`I-0XX`）は項目として数えないこと。"""
        items, _, _ = hook.parse_issues(_doc(
            "### ★ B-0XX: （症状を一言で）\n\n- ★ **状態**: 未着手 / 対応中 / 済\n"
        ))
        assert items == []

    def test_long_titles_are_truncated_but_id_and_state_survive(self, hook):
        items, _, _ = hook.parse_issues(_doc(_item("B-001", "未着手", "あ" * 80)))
        assert items[0].startswith("B-001(未着手) ") and items[0].endswith("…")

    def test_multiple_items_keep_document_order(self, hook):
        items, _, _ = hook.parse_issues(_doc(
            _item("B-013", "未着手"), _item("B-012", "対応中"), _item("I-011", "保留"),
        ))
        assert [i.split("(")[0] for i in items] == ["B-013", "B-012", "I-011"]

    def test_missing_state_line_does_not_leak_into_the_next_item(self, hook):
        """状態欄が無い項目の直後の項目を取り違えないこと。"""
        items, _, _ = hook.parse_issues(_doc(
            "### ★ B-001: 状態欄なし\n\n- **対象**: UI\n",
            _item("B-002", "未着手"),
        ))
        assert [i.split("(")[0] for i in items] == ["B-002"]


# ============================================================
# 済のアーカイブセクションへの移動（規則がコメントだけで守られなかった件のガード）
# ============================================================
class TestArchivePlacement:
    def test_done_outside_archive_is_flagged(self, hook):
        _, stale, _ = hook.parse_issues(_doc(
            "## 🐞 バグ", _item("B-004", "済", resp="2.4a1 / `abc1234`"), _ARCHIVE_HEAD,
        ))
        assert stale == ["B-004"]

    def test_done_inside_archive_is_not_flagged(self, hook):
        _, stale, _ = hook.parse_issues(_doc(
            "## 🐞 バグ", _item("B-013", "未着手"),
            _ARCHIVE_HEAD, _item("B-004", "済", resp="2.4a1 / `abc1234`"),
        ))
        assert stale == []

    def test_open_items_inside_archive_are_still_listed(self, hook):
        """アーカイブセクションに未対応が紛れていても見落とさない（置き場より状態を優先）。"""
        items, stale, _ = hook.parse_issues(_doc(
            _ARCHIVE_HEAD, _item("B-004", "未着手"),
        ))
        assert len(items) == 1 and stale == []

    # --- 置き場の規則の**逆向き**（2026-08-12・I-016 で実際に踏んだ）------------
    #
    # 🔴 **規則は双方向なのに、検査は片方しか無かった。** 上の 3 本が見るのは
    # 「済なのに本文セクション」だけで、「未対応なのにアーカイブセクション」は誰も見ていない。
    # ⇒ 実際に **I-016 がアーカイブセクションの中で「未着手」のまま**置かれていた（2.8 へ
    # 復活させたとき、状態欄だけ直して物理移動が漏れた）。⚠️ **見つけたのは偶然**＝
    # 版割りの突き合わせ（I-085）が台帳側を 1 件少なく数えたので気づいた。

    def test_open_item_inside_archive_is_flagged_as_misplaced(self, hook):
        """未対応がアーカイブセクションにあれば鳴ること（I-016 の形）。"""
        assert hook.misplaced_open_items(_doc(
            "## 🐞 バグ", _item("B-013", "未着手"),
            _ARCHIVE_HEAD, _item("I-016", "未着手"),
        )) == ["I-016"]

    def test_open_item_in_the_body_is_not_flagged(self, hook):
        """本文セクションの未対応は正しい置き場＝鳴らないこと。"""
        assert hook.misplaced_open_items(_doc(
            "## 💡 改善案", _item("I-016", "未着手"), _ARCHIVE_HEAD,
        )) == []

    def test_done_inside_archive_is_not_misplaced(self, hook):
        """済がアーカイブセクションにあるのは正しい＝鳴らないこと（毎回鳴る網にしない）。"""
        assert hook.misplaced_open_items(_doc(
            _ARCHIVE_HEAD, _item("B-004", "済", resp="2.4a1 / `abc1234`"),
        )) == []

    def test_misplaced_reads_the_same_state_words_as_the_forward_check(self, hook):
        """状態語の読み方が順方向と揃っていること（強調・註釈つきでも拾う）。

        ⚠️ ここが揃っていないと、**同じ 1 つの規則が方向によって別の基準になる**。
        実データの状態欄は `**未着手**（✅ 2.8 確定＝…）` の形が普通。
        """
        assert hook.misplaced_open_items(_doc(
            _ARCHIVE_HEAD,
            _item("I-016", "**未着手**（✅ 2.8 確定＝2026-08-12 ユーザー決定）"),
        )) == ["I-016"]

    # --- 状態語の読み取り（2026-08-05・このゲートが「一度も落ちなかった」件）-----
    #
    # 実データの状態欄は強調・註釈・同義語が付く。旧実装はそれを状態語として
    # 認識できず、該当項目が**未対応にも済にも数えられずに消えていた**。実害＝
    # B-031/B-034/B-035/I-039/I-059 が本文セクションに滞留し、下の実データテストは緑のまま。
    # ⇒ ゲートの壊れ方 3 点（[[feedback-promote-recurring-checks]]）を全部通す。

    @pytest.mark.parametrize("written", [
        "**済（2.7a1・2026-08-04）**＝旧 `.venv` を削除し、再発ガードも入れた",  # B-038
        "**対応済み（2.6RC1）**＝独立レビュー（Codex）由来",                      # B-035
        "**対応済み（2.6RC1・`coords.py`）**＝RC1 のビルド前 QA で発見",          # B-034
        "**済**（2.6b・2026-08-02・実機 `2.6RC2` で画面確認 OK）",               # B-031
        "**済（2.5 の後・ドキュメントのみ）**。⚠️ 配布済み `2.5` の同梱 README",  # I-039
        "済",
    ])
    def test_壊れ方1_強調や同義語で済を見落とさない(self, hook, written):
        """①実データと同じ書き方の「済」が本文セクションにあれば必ず鳴ること。"""
        _, stale, _ = hook.parse_issues(_doc(
            "## 🐞 バグ", _item("B-004", written, resp="`abc1234`"), _ARCHIVE_HEAD,
        ))
        assert stale == ["B-004"], f"{written!r} を済として認識できていない"

    @pytest.mark.parametrize("written", [
        "未着手",
        "未着手（**調査完了・処方確定 2026-08-02／実施は 3.2**）",
        "未着手 ／ **✅ 対象版 = 2.7 確定（2026-08-04 ユーザー）**",
        "**対応中**。**②＝対応済み（実機確認待ち・2.6a2）／④＝済（2.6a1）**",
    ])
    def test_壊れ方2_未対応を済と誤らない(self, hook, written):
        """②註釈の中に「済」が現れても、宣言された状態（先頭）を採ること。

        ここを取り違えると**未対応の項目が注入から消える**＝I-009/I-011 と同じ実害。
        """
        items, stale, _ = hook.parse_issues(_doc("## 🐞 バグ", _item("B-004", written)))
        assert stale == [], f"{written!r} を済と誤判定している"
        assert len(items) == 1, f"{written!r} が未対応として注入に載っていない"

    def test_壊れ方3_置き場ではなく状態を見ている(self, hook):
        """③「本文セクションにある」ことではなく「済である」ことを条件にしていること。

        本文セクションの未対応で鳴り、アーカイブセクションの済で鳴らない——この差が付かなければ、
        規則は場所だけを見ていることになる。
        """
        _, stale_open, _ = hook.parse_issues(_doc("## 🐞 バグ", _item("B-004", "未着手")))
        _, stale_arc, _ = hook.parse_issues(_doc(
            _ARCHIVE_HEAD, _item("B-004", "**済（2.6RC1）**", resp="`abc1234`"),
        ))
        assert stale_open == [] and stale_arc == []


# ============================================================
# 状態語が語彙の外＝項目が丸ごと注入から消える（2026-09-09・I-129 で実際に踏んだ）
# ============================================================
#
# 🔴 **2026-08-05 の事故（上の「壊れ方1〜3」）と同じ実害が、別の扉から再発した。**
# あのとき塞いだのは*強調記号と同義語*で、`normalize_state` は「読めた語」を正しく
# 畳むようになった。しかし**読めなかったとき何も起きない**ままだった＝`parse_issues`
# の `flush()` は `cur_state is None` で早期 return するので、**未対応にも済にも
# 数えられず、件数にすら現れない**。
# ⇒ 実害＝**I-129** の状態欄が `**未解決（3.2 ステージ2 で調査したが再現せず）**` で始まって
# おり、`STATE_TOKENS` の 7 語のどれとも一致しなかった。**注入は「未対応 11 件」と
# 言い続けたが台帳には 12 件あり**、差の 1 件は誰も見ていない。`ISSUES.md` は
# git-ignore＝この注入が唯一の発見経路なので、**守りが語彙の外側で無効になっていた**。
# ⇒ 語彙を足して塞ぐと次の語でまた開く。**「読めなかったこと自体を鳴らす」**へ昇格した
# （[[feedback-promote-recurring-checks]]）。
class TestUnreadableState:
    @pytest.mark.parametrize("written", [
        "**未解決（`3.2` ステージ2 で調査したが再現せず）**＝リリース QA を止めていない",  # I-129 の原文
        "**再現待ち**",
        "調査中",
        "**要ユーザー確定**",
    ])
    def test_壊れ方1_語彙の外の状態語で鳴ること(self, hook, written):
        """①語彙外の語が書かれたら必ず鳴ること（＝一度も落ちないゲートにしない）。"""
        doc = _doc("## 🐞 バグ", _item("I-129", written))
        assert hook.unreadable_state_items(doc) == ["I-129(語なし)"], \
            f"{written!r} が語彙の外なのに鳴っていない"

    def test_壊れ方1_症状そのものも測る(self, hook):
        """①-b **鳴るだけでなく、実際に注入から消えていること**を同じ回で測る。

        ⚠️ 「ゲートが鳴った」は*仕掛けが働いた*ことしか言っていない
        （[[feedback-verification]]）。ここで測るのは**症状**＝語彙の外の語を
        書いた項目が `parse_issues` の未対応リストから落ちること。これが成立して
        いなければ、そもそもこのゲートは要らない。
        """
        ok = _doc("## 🐞 バグ", _item("I-129", "保留（再現待ち）"))
        ng = _doc("## 🐞 バグ", _item("I-129", "**未解決**"))
        assert len(hook.parse_issues(ok)[0]) == 1
        assert len(hook.parse_issues(ng)[0]) == 0, \
            "語彙外でも注入に載るなら、この事故は起きていないはず（前提が崩れている）"

    @pytest.mark.parametrize("written", [
        "未着手", "対応中", "保留", "済", "却下",
        "**保留（再現待ち）**＝⏳ 行き先＝次に発火した版",          # I-129 の直したあと
        "**未着手**（✅ **行き先＝`3.2` のフェーズB＝2026-09-09 ユーザー決定**）",  # B-203
        "**対応済み（2.6RC1）**＝独立レビュー（Codex）由来",        # 同義語も読める
    ])
    def test_壊れ方2_正しく書けている項目で鳴らないこと(self, hook, written):
        """②毎回鳴る網にしない（凡例の 5 語＋同義語＋註釈つきは全部通る）。"""
        doc = _doc("## 🐞 バグ", _item("B-004", written, resp="`abc1234`"))
        assert hook.unreadable_state_items(doc) == [], f"{written!r} で誤検知している"

    def test_壊れ方3_状態欄そのものが無い項目も同じ扱い(self, hook):
        """③要求しているものが正しいか＝見ているのは「語」ではなく**読めるか**。

        ★必須の状態欄が丸ごと無い項目も、結果は同一（項目が注入から消える）。
        語だけを見る実装だとここが素通りする＝*間違ったものを要求している*ゲートになる。
        """
        doc = _doc("## 🐞 バグ", "### ★ B-004: 状態欄を書き忘れた項目\n\n- **重要度**: 中\n")
        assert hook.unreadable_state_items(doc) == ["B-004(欄なし)"]

    def test_アーカイブセクションでも見ること(self, hook):
        """置き場に関係なく「読めない＝見えない」は同じ形で成立する。"""
        doc = _doc(_ARCHIVE_HEAD, _item("B-004", "**未解決**"))
        assert hook.unreadable_state_items(doc) == ["B-004(語なし)"]

    def test_記入例テンプレでは鳴らないこと(self, hook):
        """テンプレの見出しは `B-0XX`（数字でない）＝最初から拾わない。

        ⚠️ ここが鳴ると**毎セッション必ず鳴る**（テンプレは常にファイルの中にいる）＝
        壊れ方②に直行する。`parse_issues` が同じ理由で `\\d{3}` を使っているのと同じ形。
        """
        doc = _doc("### ★ B-0XX: （症状を一言で）\n\n- ★ **状態**: 未着手 / 対応中 / 済\n")
        assert hook.unreadable_state_items(doc) == []

    def test_実台帳が今この穴を持っていないこと(self, hook):
        """実データ回帰＝いま `ISSUES.md` に読めない状態欄が 1 件も無いこと。

        ⚠️ 他の実データテストと同じく、CI では `ISSUES.md` が存在せず skip になる
        （git-ignore）。**このゲートがローカルでしか回らないことを承知で置いている**＝
        守りが注入 1 本しかない台帳なので、その 1 本の健全性はローカルで測るしかない。
        """
        lines = hook.ledger_lines()
        if not lines:
            pytest.skip(structural_skip("ISSUES.md も git-ignore（CI には存在しない）"))
        assert hook.parse_issues(lines)[0], "未対応が 0 件＝パーサが壊れている可能性が高い"
        found = hook.unreadable_state_items(lines)
        assert found == [], f"状態語が読めず注入から消えている項目がある: {found}"


# ============================================================
# 済の裏取り（対応版＋コミット参照。18件中4件しか守られていなかった規則）
# ============================================================
class TestDoneEvidence:
    @pytest.mark.parametrize("resp", [
        "2.4b3 / `3a5b75a`。配色をテーマから取る。",
        "2.4b2 / `40e7254`（PR#44 `88283c4`）。",
        "2.4a1。PR#45 で対応。",
    ])
    def test_commit_reference_satisfies_the_rule(self, hook, resp):
        _, _, weak = hook.parse_issues(_doc(_ARCHIVE_HEAD, _item("B-001", "済", resp=resp)))
        assert weak == []

    def test_missing_commit_reference_is_flagged(self, hook):
        _, _, weak = hook.parse_issues(_doc(
            _ARCHIVE_HEAD, _item("B-001", "済", resp="2.4a1。メニューへテーマ色を適用した。"),
        ))
        assert weak == ["B-001"]

    def test_explicit_opt_out_is_respected(self, hook):
        """参照が原理的に無い項目は明記でオプトアウトできる（B-000 の実例）。

        「書き忘れ」と「参照が無いと判断した」を区別するための逃げ道。
        """
        _, _, weak = hook.parse_issues(_doc(
            _ARCHIVE_HEAD,
            _item("B-000", "済", resp="実行時バリデーションで実害は解消。**コミット参照なし**。"),
        ))
        assert weak == []

    @pytest.mark.parametrize("resp", [
        "2.3b2 で最小距離ガードを追加予定（append 前に距離チェック）。",  # B-000 の旧記述
        "2.4RC2（コード修正済み・**未コミット**／ビルドは配布パスで）。",   # B-010 の旧記述
        "2.3b2 で対応予定。",
    ])
    def test_unfulfilled_wording_is_flagged(self, hook, resp):
        """「予定」「未コミット」が残る済は裏取りが弱い（誰も実施を確認しない）。"""
        _, _, weak = hook.parse_issues(_doc(_ARCHIVE_HEAD, _item("B-000", "済", resp=resp)))
        assert weak == ["B-000"]

    def test_quoting_a_corrected_old_wording_is_not_a_false_positive(self, hook):
        """過去の誤りを「」で引用して訂正した文で誤検知しないこと。

        誤検知が出ると毎セッション警告が出て読まれなくなる＝ガードの価値が消えるため、
        実データ（B-000/B-010 の訂正文）と同じ形を固定する。
        """
        _, _, weak = hook.parse_issues(_doc(
            _ARCHIVE_HEAD,
            _item("B-010", "済", resp=(
                "2.4RC2 / `a15801f`。旧記述「未コミット／ビルドは RC2 の配布パスで」は"
                "実態へ更新。旧記述「2.3b2 で追加予定」は予定のまま実施されず。"
            )),
        ))
        assert weak == []

    def test_open_items_are_never_flagged_for_evidence(self, hook):
        """未対応に裏取りを求めない（対応前なのでコミットが無いのは当然）。"""
        _, _, weak = hook.parse_issues(_doc(_item("B-013", "未着手")))
        assert weak == []


# ============================================================
# 実データ（現在の ISSUES.md）が清浄であること
# ============================================================
class TestDuplicateIds:
    """**1 項目 1 ID** が守られていること（2026-08-12 新設）。

    実際に衝突させた＝新しいバグを起票するとき**未対応セクションの最大値だけを見て
    `B-072` を採った**が、`B-072` はアーカイブセクションに既にあった。台帳は ID 降順で
    未対応セクションが上なので、**上から読むと済んだ番号が見えない**＝衝突は「うっかり」
    ではなく並び方が構造的に誘発する。

    ゲートの壊れ方 3 点（[[feedback-promote-recurring-checks]]）:
    - **一度も落ちない**: 下の `test_a_collision_across_sections_is_flagged` が、
      実際に起きた形（本文セクションとアーカイブセクションに同じ ID）で赤くなることを確かめる。
    - **毎回鳴る**: 本文の相互参照とテンプレでは鳴らないことを 2 件で固定する。
      例外表は持たない（実データで 0 件＝下の実データ検査）。
    - **間違ったものを要求している**: 要求は「同じ ID の**項目**が 2 つ無い」こと
      だけ。番号が連番であることも、順に並んでいることも要求しない。
    """

    def test_a_collision_across_sections_is_flagged(self, hook):
        """実際に起きた形＝本文セクションの新項目とアーカイブセクションの済が同じ ID。"""
        doc = _doc("## 🐞 バグ", _item("B-072", "未着手"),
                   _ARCHIVE_HEAD, _item("B-072", "済", resp="`abc1234`"))
        assert hook.duplicate_ids(doc) == ["B-072"]

    def test_distinct_ids_are_not_flagged(self, hook):
        doc = _doc("## 🐞 バグ", _item("B-074", "未着手"),
                   _ARCHIVE_HEAD, _item("B-072", "済", resp="`abc1234`"))
        assert hook.duplicate_ids(doc) == []

    def test_a_reference_in_the_body_is_not_a_second_item(self, hook):
        """本文が他の項目を**指す**のは名乗りではない（毎回鳴るゲートにしない）。

        実データにこの形がある＝B-065 の状態欄が `B-074 (a) と束ねて直す` と書く。
        参照まで数えると、正しく相互参照するほど赤くなる。
        """
        doc = _doc("## 🐞 バグ", _item("B-065", "未着手"),
                   "- 🔑 **B-065 と B-074 は同じ面**（B-065 の状態欄から参照）",
                   _item("B-074", "未着手"))
        assert hook.duplicate_ids(doc) == []

    def test_the_template_is_not_counted(self, hook):
        """記入例テンプレ（HTML コメント内）は項目ではない。

        ⚠️ **例を実データの形へ直した**（2026-09-19・B-250）＝ここは元々
        `### ★ B-001:` と**数字入り**で書いていたが、実データのテンプレは
        `B-0XX`（数字でない）。B-250 で「コメントが数字入りの ID 見出しを飲み込んで
        いたら閉じ忘れとして落とす」検査を入れたので、数字入りの例は**規約違反の側**
        になった（→ `TestUnclosedCommentIsNotSwallowed`）。
        """
        doc = _doc("## 🐞 バグ",
                   "<!--", "### ★ B-0XX: （症状を一言で）", "-->",
                   _item("B-001", "未着手"))
        assert hook.duplicate_ids(doc) == []

    def test_next_free_id_looks_at_every_section(self, hook):
        """空き番号は**全セクション**の最大値＋1（未対応セクションだけ見ると衝突する）。

        🔑 **これが衝突の原因そのものを消す部分**＝検出は事後にしか鳴らない。
        アーカイブ側のほうが大きい番号を持つ状況を作って固定する。
        """
        doc = _doc("## 🐞 バグ", _item("B-060", "未着手"), _item("I-010", "未着手"),
                   _ARCHIVE_HEAD, _item("B-072", "済", resp="`abc1234`"))
        assert hook.next_free_ids(doc) == {"B": "B-073", "I": "I-011"}


class TestUnclosedCommentIsNotSwallowed:
    """閉じていない `<!--` を**黙って飲み込まない**こと（2026-09-19 新設・B-250）。

    実際に起きた形＝アーカイブセクションにテンプレの案内文だけを写した `<!--` が 2 本、
    閉じの `-->` 無しで残り、そこから後ろの見出しが**まるごと走査から落ちた**。
    `next_free_ids` は使用済みの `B-236` を「次の空き」と答え、**その番号に従って
    実際に衝突した**（I-160 が I-159 と重複起票）。1 か月近く誰も気づかなかったのは、
    走査が**何も言わずに**見出しを捨てていたため。

    ゲートの壊れ方 3 点（[[feedback-promote-recurring-checks]]）:
    - **一度も落ちない**: 下の 1 件目が、実際に起きた形（案内文だけのコメントの直後に
      実在の項目が続く）で例外になることを確かめる。
    - **毎回鳴る**: 正しく閉じたテンプレ（`B-0XX`＝数字でない）と、コメント内の
      **見出しでない** ID 参照では鳴らないことを固定する。
    - **間違ったものを要求している**: 要求は「コメントが項目の見出しを飲み込んで
      いない」ことだけ。コメントの位置も、本数も、中身も要求しない。
    """

    def test_an_unclosed_comment_swallowing_an_item_raises(self, hook):
        doc = _doc("## 🐞 バグ", _item("B-074", "未着手"),
                   "<!-- 新しいバグは、下のテンプレ（このコメント内）を複製して追記する。",
                   "     項目は常に降順（新しい ID が上）。",
                   "",
                   _item("B-072", "済", resp="`abc1234`"))
        with pytest.raises(ValueError) as e:
            hook.issue_id_headings(doc)
        assert "閉じていません" in str(e.value)

    def test_a_properly_closed_template_is_still_silent(self, hook):
        """テンプレ本体（`B-0XX`＝数字でない）は従来どおり黙って飛ばす。"""
        doc = _doc("## 🐞 バグ",
                   "<!--", "### ★ B-0XX: （症状を一言で）", "-->",
                   _item("B-074", "未着手"))
        assert hook.issue_id_headings(doc) == ["B-074"]

    def test_a_reference_inside_a_comment_is_not_a_swallowed_item(self, hook):
        """コメント内の ID **参照**（見出しでない）では鳴らない。

        実データにこの形がある＝欠番の断り書き（`<!-- ID B-030 は欠番 … -->`）や、
        起票の由来をまとめた注記（`<!-- ⬇️ B-125〜B-128 は … -->`）。
        """
        doc = _doc("## 🐞 バグ",
                   "<!-- ID B-030 は欠番（改善案 I-053 へ再分類）。再利用しない。 -->",
                   _item("B-074", "未着手"))
        assert hook.issue_id_headings(doc) == ["B-074"]


class TestAssignmentAudit:
    """未対応項目に**行き先が書いてあるか**（2026-08-12 新設）。

    きっかけ＝ユーザーの「現状の issue はすべて版に割り振り済みですか？」。答えは
    **No** で、**素の漏れ 2 件**（I-081・I-016）と**決定済みなのに在庫へ積み忘れ
    1 件**（I-078）が出た。⇒ 聞かれたときだけ数えるのでは遅い。

    🔴 **最初に書いた監査スクリプトは静かに間違えた**＝`対象版` 欄を版割りとして
    読み、**B-025 を 2.5**（実際は 3.2／`2.5RC2` は*発生元*）、**B-032 と I-077 を
    「行き先なし」**（実際はどちらも 3.0）と出した。**静かに間違える監査は、監査が
    無いより悪い**ので、その形を下の 2 つのテストで名指しで固定する。
    """

    def test_the_origin_version_field_is_not_the_destination(self, hook):
        """⛔ `発生版` 欄を行き先として読まないこと（実データの形で固定）。

        B-025 の実データ＝`発生版` は `2.5RC2（以前から同構造）`＝**発生元**で、
        直すのは状態欄が言う 3.2。欄を読むと 2.5 に振り分けてしまう。
        """
        doc = _doc(
            "### ★ B-025: DEM 取得が全滅しても黙って完走する",
            "",
            "- ★ **状態**: **対応中**。①③は ✅ 3.2 確定（呼び出し側と出力契約に触る）",
            "- **発生版**: 2.5RC2（以前から同構造）",
        )
        audit = hook.assignment_audit(doc)
        assert audit["assigned"] == {"3.2": ["B-025"]}, audit
        assert audit["undeclared"] == []

    @pytest.mark.parametrize("state", [
        "未着手 ／ **✅ 版割り確定＝3.0・処方は「直す」（2026-08-05 ユーザー）**",   # B-032
        "未着手（**3.0＝出力契約の回**。units.py が既にその線を書いている）",        # I-077
        "未着手（**✅ 3.0 確定＝2026-08-11 ユーザー決定**。理由＝出力契約に触れる）",  # B-071
        "未着手 ／ **✅ 対象版 = 3.0 確定（2026-08-05 ユーザー）**",                 # I-069
        "未着手（**調査完了・処方確定 2026-08-02／実施は 3.0**）",                   # B-033
    ])
    def test_the_many_prose_forms_of_a_destination_are_all_read(self, hook, state):
        """行き先の書き方は実データで 5 通り以上ある。**全部「書いてある」側**。

        ⚠️ ここが取りこぼされると、**版割り済みの項目が「漏れ」として毎回鳴る**＝
        正しく運用しているほど警告が増える（毎回鳴るゲート）。
        """
        doc = _doc("### ★ B-001: t", "", f"- ★ **状態**: {state}")
        audit = hook.assignment_audit(doc)
        assert audit["undeclared"] == [], f"{state!r} を未記入と誤判定"
        assert audit["assigned"] == {"3.0": ["B-001"]}, audit

    def test_a_destination_without_a_number_is_pending_not_missing(self, hook):
        """🔑 **番号が無いことと、行き先が無いことは別**（2026-08-24）。

        [[project-roadmap]] の `+0.1` の受け皿は**番号を後から決める**器なので、
        「受け皿へ入れると決めたが番号は未定」は*正規の運用*。これを取りこぼし
        （`undeclared`）として鳴らすと、**規約どおり運用するほど鳴る**ゲートになる。
        """
        doc = _doc("### ★ B-120: t", "",
                   "- ★ **状態**: 未着手（**✅ 次のマイナー〔`+0.1` の受け皿〕へ"
                   "＝2026-08-24 ユーザー決定。版番号未定**＝切るときに決める）")
        audit = hook.assignment_audit(doc)
        assert audit["undeclared"] == [], audit
        assert audit["pending"] == ["B-120"], audit

    def test_a_bare_open_item_is_flagged(self, hook):
        """行き先も判断待ちも書いていない項目は鳴ること（I-081・I-016 の形）。"""
        doc = _doc("### ★ I-081: 公開文書に旧番号の版が残っている", "",
                   "- ★ **状態**: 未着手")
        assert hook.assignment_audit(doc)["undeclared"] == ["I-081"]

    @pytest.mark.parametrize("state", [
        "未着手（**版割り未決**＝`+0.1` か 3.0 か）",          # I-075
        "保留（**設計判断待ち＝既存の決定を蒸し返すか**）",     # I-080
    ])
    def test_declared_indecision_is_not_a_miss(self, hook, state):
        """**決めていないと書いてある**なら漏れではない（版より前の段階）。

        ⚠️ ここを鳴らすと「まだ決めない」という正当な状態を持てなくなり、
        版を埋めるためだけの嘘の割り振りを誘発する。
        """
        doc = _doc("### ★ I-075: t", "", f"- ★ **状態**: {state}")
        audit = hook.assignment_audit(doc)
        assert audit["undeclared"] == [] and audit["pending"] == ["I-075"]

    def test_the_four_buckets_partition_every_open_item(self, hook):
        """4 分類の合計が未対応の総数になること（＝どれかに必ず入り、重複しない）。

        🔴 **この検査が無いと、報告が矛盾して見える**（2026-08-12 ユーザー指摘）＝
        `undeclared` は「行き先が**無い**」ではなく「行き先の**宣言**が無い」なので、
        **`pending` の項目も行き先は無い**。両者を並べて「行き先なし 0 件／判断待ち
        3 件」と報告すると読み手には矛盾に見える。⇒ **分類は分割（partition）で
        あって、名前はその分割のどこを指すかを言っていなければならない。**
        """
        doc = _doc(
            "### ★ B-001: 版が 1 つ", "", "- ★ **状態**: 未着手（✅ 3.0 確定）",
            "### ★ B-002: 候補が 2 つ", "", "- ★ **状態**: 未着手（2.8＝器の都合。3.0＝出力契約の都合）",
            "### ★ B-003: 決めていないと明記", "", "- ★ **状態**: 保留（**設計判断待ち**）",
            "### ★ B-004: 何も書いていない", "", "- ★ **状態**: 未着手",
            "### ★ B-005: 済は対象外", "", "- ★ **状態**: 済",
        )
        a = hook.assignment_audit(doc)
        assert sorted(v for ids in a["assigned"].values() for v in ids) == ["B-001"]
        assert a["ambiguous"] == ["B-002"]
        assert a["pending"] == ["B-003"]
        assert a["undeclared"] == ["B-004"]
        total = (sum(len(v) for v in a["assigned"].values())
                 + len(a["ambiguous"]) + len(a["pending"]) + len(a["undeclared"]))
        assert total == 4, f"4 分類の合計が未対応の総数と合わない: {total}"

    def test_two_candidates_in_one_state_line_go_to_ambiguous(self, hook):
        """**候補が 2 つ残る**ものは人に読ませる（機械で当てにいかない）。

        片方を選ぶ実装は、選び方を間違えても緑になる。⇒ どちらも肯定形で
        名指ししている欄は、機械が決めない。
        """
        doc = _doc("### ★ B-065: t", "",
                   "- ★ **状態**: 未着手（**2.8 の器に載る**。3.0 の契約にも関わる）")
        audit = hook.assignment_audit(doc)
        assert audit["ambiguous"] == ["B-065"] and audit["undeclared"] == []

    def test_a_version_that_is_ruled_out_is_not_a_candidate(self, hook):
        """🔴 **否定された版は「2 つ目の候補」ではない**（2026-08-24・I-111）。

        旧実装は「版が 2 つ見える」で曖昧に倒していたが、実データの 2 つ目は
        **ほぼ常に「その版では直さない理由」**だった（B-065・B-119・I-109）。
        ⇒ *選ぶ*のではなく、**候補でないものを候補から外す**。これは
        「片方を選ぶ実装は間違えても緑になる」という旧方針と矛盾しない。

        ⚠️ **この欄はブロッキングのゲートも読む**（`check_memory` の在庫照合）＝
        ここを曖昧に倒すと、行き先でない版の在庫に積めと要求してリリースを止める
        （2026-08-24 に実際に止まり、**台帳の日本語を削って**緑にした）。
        """
        doc = _doc("### ★ B-065: t", "",
                   "- ★ **状態**: 未着手（**行き先＝2.8**。2.7 では直さない）")
        audit = hook.assignment_audit(doc)
        assert audit["assigned"] == {"2.8": ["B-065"]}, audit
        assert audit["ambiguous"] == [] and audit["undeclared"] == []

    def test_the_destination_form_wins_over_versions_named_as_timing(self, hook):
        """🔴 **リリースを 2 度目に止めた実データ**をそのまま固定する（2026-09-05・I-127）。

        I-127 の行き先は `3.2` で、状態欄は **`行き先＝3.2`** と*いちばん明示的な形*で
        そう書いていた。ところがその形が宣言形として登録されておらず、二段目
        （否定されていないセクションの版を拾う）へ落ちて、**同じ欄に時期として出てくる
        `3.1`**（「`3.1RC2` の受け入れ中は main を動かさない」「`3.1` 正式の公開後に
        マージする」）まで行き先として読んだ。⇒ `3.1` 正式の Tier-0 が止まった。

        🔑 **否定語では防げない**＝この 2 文はどちらも否定形ではない（*行き先でない
        版を、否定せずに名指しする*形が実在する）。⇒ **肯定形の宣言を増やすほうで直す。**
        ⚠️ **版は backtick で囲まれ得る**（実データがそう書いている）。
        """
        doc = _doc("### ★ I-127: t", "",
                   "- ★ **状態**: **対応中**（実装・検証済み）＝行き先＝`3.2`。"
                   "`3.1RC2` の受け入れ中に main を動かさないため feature ブランチに"
                   "置いてある。**3.1 正式の公開後にマージする**")
        audit = hook.assignment_audit(doc)
        assert audit["assigned"] == {"3.2": ["I-127"]}, audit
        assert audit["ambiguous"] == [] and audit["undeclared"] == []

    def test_a_pending_state_word_needs_no_mark(self, hook):
        """`保留` は台帳の凡例が「設計判断待ち」と定義している＝語だけで判断待ち。

        実データ＝B-119（`保留（… 2.9 では直さない …Tk 9 の評価待ち）`）を、
        旧実装は **2.9 行き**と読んでいた。2.9 は出荷済みなので、台帳は
        *済んだ版に未対応項目がぶら下がって見える*状態だった。
        """
        doc = _doc("### ★ B-119: t", "",
                   "- ★ **状態**: 保留（既知の制限・2.9 では直さない＝Tk 9 の評価待ち）")
        audit = hook.assignment_audit(doc)
        assert audit["pending"] == ["B-119"], audit
        assert audit["assigned"] == {}, audit

    def test_closed_items_are_not_audited(self, hook):
        """済・却下に行き先は要らない。"""
        doc = _doc(_ARCHIVE_HEAD, _item("B-001", "済", resp="`abc1234`"))
        a = hook.assignment_audit(doc)
        assert a["undeclared"] == [] and a["assigned"] == {}

    def test_the_template_is_not_audited(self, hook):
        doc = _doc("<!--", "### ★ B-0XX: （症状を一言で）",
                   "- ★ **状態**: 未着手 / 対応中 / 済", "-->")
        assert hook.assignment_audit(doc)["undeclared"] == []


class TestTheVersionVocabularyComesFromTheRoadmap:
    """🔴 **どの世代が実在するかをコードに焼き込まない**（2026-09-22・B-263）。

    旧実装は版番号を `[23]\\.\\d` と書いていた＝**2.x と 3.x しか版と認めない**。
    [[project-roadmap]] に §4.x を起こした**翌日**から、`行き先＝4.0 に確定` と
    正しく記入した項目が **毎セッション「行き先未記入」として名指しされ**、
    `ledger.py version 4.0` は該当なしを返していた（実データ＝B-262）。

    🔑 **これは「4 を足し忘れた」ではなく、*語彙をどこが持つか*の誤り**＝版を増やす
    作業はロードマップに見出しを起こすことなので、**道具の側に世代を書けば必ず遅れる。**
    ⇒ 語彙は `known_versions()` がロードマップから読む。下の 3 つは、その構造が
    崩れたら（＝誰かがまた世代をコードへ書いたら）落ちる形で固定してある。
    """

    def test_a_generation_the_code_has_never_seen_needs_no_code_change(self, hook):
        """**コードが一度も見たことのない世代**が、ロードマップだけで通ること。

        ここが本体＝`[234]` のように*足して回る*直し方に戻ると、このテストが落ちる。
        """
        roadmap = ["## ⬜ 9.x — 架空の世代", "", "### ⬜ 9.3 — 架空の版", "本文の 9.4 は拾わない"]
        vocab = hook.known_versions(roadmap)
        assert vocab == frozenset({"9.3"}), vocab
        assert hook.declared_versions("未着手（**9.3＝出力契約の回**）", vocab) == ["9.3"]

    def test_the_real_roadmap_supplies_the_generation_in_flight(self, hook):
        """実データ＝いま在る版がそのまま語彙になること（4.x を含む）。

        ⚠️ 済んだ版のセクションは 2026-09-23 から `archive/project_roadmap.md` に居る
        ＝製品（`_known_versions`）と同じく本体＋アーカイブを読む。本体だけだと
        台帳が名指しする 3.0〜3.5 が語彙から消え、行き先の監査が誤る（実際に落ちた）。
        """
        path = hook.MEM_DIR / "project_roadmap.md"
        if not path.exists():
            pytest.skip(structural_skip("メモリは git 管理外（CI には存在しない）"))
        vocab = hook.known_versions(hook._roadmap_lines() + hook._archived_roadmap_lines())
        assert {"3.0", "3.5", "4.0"} <= vocab, sorted(vocab)

    def test_the_first_4x_destination_is_read(self, hook):
        """B-263 の実データの形をそのまま固定する（状態欄は 1 行・版は 2 つ出る）。"""
        doc = _doc("### ★ B-262: 植生減衰の係数が 1 GHz と 6 GHz で不連続", "",
                   "- ★ **状態**: 対応中（✅ **行き先＝4.0 に確定＝2026-09-22 ユーザー選択**"
                   "＝処方は対応案 5。**3.5 には入らない**＝3.5 のテーマゲートが"
                   "「⛔ 計算の数字は動かさない」）")
        audit = hook.assignment_audit(doc, frozenset({"3.5", "4.0"}))
        assert audit["assigned"] == {"4.0": ["B-262"]}, audit
        assert audit["undeclared"] == [] and audit["ambiguous"] == []


class TestThreeDigitVersionsAreReadWhole:
    """🔴 **版の字を読む所は、`version.py` が名乗りうる版の字をすべて読める**（I-248・2026-11-07）。

    3.9.1 を出した日から、`\\d+\\.\\d+` を書き写した 17 か所が 3 桁の版を `3.9` に丸めるか
    読めなかった＝`destination_of("✅ 3.9.1 確定")` が `3.9` 行き・現在地表の `3.9.1` の行を
    どの検査も飛ばしていた。⇒ 字面を両ファイルに 1 つ（`VER_LIT`）置いて組み立て直した。
    下は読む口ごとに 1 つずつ＝字面を 2 桁へ戻すと全部落ちる（変異で確かめた）。
    🔑 `Link 1.0`（判断点 ⑯＝§4.x の改番の先）も見出しと表の版として読む。
    """

    def test_the_literal_is_one_and_the_copies_agree(self, hook, memcheck):
        assert hook.VER_LIT == memcheck._VER_LIT
        assert hook.VER_PRODUCT == memcheck._VER_PRODUCT

    def test_a_three_digit_declaration_is_its_own_destination(self, hook):
        """I-248 の再現手順の期待結果そのもの。"""
        assert hook.destination_of("✅ 3.9.1 確定") == ("assigned", ["3.9.1"])
        assert hook.declared_versions("行き先＝`3.9.1`", frozenset()) == ["3.9.1"]

    def test_a_unit_after_three_digits_does_not_backtrack_to_two(self, hook):
        """単位で落ちたとき、後戻りして頭の `3.9` を版として拾わない。"""
        assert hook.declared_versions("3.9.1 GHz 確定", frozenset({"3.9"})) == []

    def test_the_current_version_keeps_its_patch(self, hook, memcheck):
        assert memcheck._version_base("3.9.1") == "3.9.1"
        assert memcheck._version_base("3.9.1RC1") == "3.9.1"
        assert memcheck._version_base("4.0a1") == "4.0"
        assert memcheck._VERSION_STAGE_RE.match("3.9.1RC1").groups() == ("3.9.1", "RC", "1")
        assert hook._VERSION_STAGE.match("3.9.1").group(1) == "3.9.1"

    def test_dashboard_rows_and_headings_read_three_digits_and_link(self, hook, memcheck):
        assert memcheck._row_version("**3.9.1**") == "3.9.1"
        assert memcheck._row_version("Link 1.0") == "4.0"      # 系列の版で読む（判断点 ⑯）
        assert memcheck._row_version("3.0〜3.5") is None
        assert memcheck._heading_version("## ✅ 3.9.1 — 開発終了") == "3.9.1"
        assert memcheck._heading_version("## 🚧 Link 1.0 — 判定契約 v2") == "4.0"
        assert memcheck._FMT_VERSION_H2_RE.match("## 🚧 Link 1.0 — 判定契約 v2")
        assert hook._NEXT_VERSION_HEADING.match("## 🔜 Link 1.0.1 — x").group(1) == "1.0.1"
        assert memcheck.roadmap_section(
            ["## 🚧 Link 1.0 — 判定", "本文", "## ⬜ Link 1.x — 先"], "4.0") == ["## 🚧 Link 1.0 — 判定", "本文"]

    def test_the_dashboard_row_of_a_three_digit_version_is_checked(self, memcheck):
        """現在地表の `3.9.1` の行が、段階の検査に掛かること（以前は版の形に合わず黙った）。"""
        rows = [(23, "| 3.9.1 | 🚧 ベータ | — |")]
        got = memcheck.check_dashboard_stage(rows, "3.9.1", published=True)
        assert got and "3.9.1" in got[0], got

    def test_a_patch_row_does_not_demand_its_own_section(self, memcheck):
        """3 桁の版は次のマイナーのセクションの行で追う設計＝H2 が無くても鳴らさない。"""
        rows = [(23, "| 3.9.1 | 🚧 RC | — |"), (24, "| 4.0 | 🚧 アルファ | — |")]
        headings = [(30, "## 🚧 4.0 — 判定"), (90, "## 🗄 アーカイブ")]
        assert memcheck.check_section_placement(rows, headings, 90) == []

    def test_prose_readers_take_three_digits_whole(self, memcheck):
        assert memcheck._RELEASE_ENUM_RE.search("3.9.1 リリース済").group(0).startswith("3.9.1")
        assert memcheck._DONE_EVIDENCE_RE.search("対応: 3.9.1 で直した").group(0) == "3.9.1"
        assert memcheck._GROUNDWORK_RE.search("⏳布石（3.9.1）: x").group(2) == "3.9.1"
        assert memcheck._TRIGGER_RES[0].search("確定は §3.9.1 の公開で").group(1) == "3.9.1"
        assert memcheck._TRIGGER_RES[1].search("3.9.1 の公開で決める").group(1) == "3.9.1"


class TestLinkVersionsReadAsLineage:
    """🔑 **`Link X.Y` は数で比べるとき系列の版 `(X+3).Y` で読む**（判断点 ⑯・2026-11-08）。

    台帳と版計画を `Link 1.0` へ改番すると、`1.0` のまま比べる口は 3.x より古い版と読み、
    済んだ版の印・先の版の除外・布石・判断の期限が逆を向く。⇒ 入口で読み替え、表示だけ戻す。
    ⚠️ check 24（改番の旧い意味）だけは生の行を読む＝`Link 1.0 ステージ` を旧い `4.0` と鳴らさない。
    """

    def test_the_copies_agree(self, hook, memcheck):
        assert hook.LINK_OFFSET == memcheck._LINK_OFFSET
        assert hook.LINK_VER_PAT == memcheck._LINK_VER_PAT

    def test_to_lineage_and_back(self, hook, memcheck):
        for raw, want in (("Link 1.0", "4.0"), ("`Link 1.0a1`", "`4.0a1`"),
                          ("Link 1.0.1 確定", "4.0.1 確定"), ("## ⬜ Link 1.x — 先", "## ⬜ 4.x — 先"),
                          ("3.9.1 と RadioSimLink 1.0", "3.9.1 と RadioSimLink 1.0")):
            assert hook.to_lineage(raw) == want and memcheck._to_lineage(raw) == want
            assert hook.to_lineage(want) == want            # 何度かけても同じ
        assert hook.to_product("4.0a1") == "Link 1.0a1"
        assert hook.to_product("3.9.1") == "3.9.1"

    def test_the_app_version_of_link_is_the_lineage(self, hook):
        link = 'APP_NAME    = "RadioSim Link"\nAPP_VERSION = "1.0a1"\n'
        pro = 'APP_NAME    = "RadioSim Pro"\nAPP_VERSION = "4.0a1"\n'
        assert hook.app_lineage_version(link, "1.0a1") == "4.0a1"
        assert hook.app_lineage_version(pro, "4.0a1") == "4.0a1"

    def test_a_link_destination_is_the_lineage(self, hook):
        assert hook.destination_of("未着手（✅ 行き先＝`Link 1.0` に確定）") == ("assigned", ["4.0"])
        assert hook.declared_versions("Link 1.0 で直す", frozenset({"4.0"})) == ["4.0"]
        assert "4.0" in hook.known_versions(["## 🔜 Link 1.0 — 新しい画面"])

    def test_the_index_shows_the_product_and_marks_past_versions(self, hook):
        doc = _doc(_item("B-002", "対応中（行き先＝`3.9`）"),
                   _item("B-001", "未着手（✅ 行き先＝Link 1.0 に確定）"))
        block = hook.ledger_index(doc, known=frozenset({"3.9", "4.0"}), current="4.0a1")
        rows = {r.split(" | ")[0].strip("| "): r.split(" | ")[3]
                for r in block if r.startswith("| ") and not r.startswith("| ID ")}
        assert rows == {"B-002": "⚠️ 3.9（済んだ版）", "B-001": "Link 1.0"}

    def test_comparing_readers_take_link_as_later_than_3x(self, memcheck):
        assert memcheck._names_version("## 🔜 Link 1.0 — x", "4.0")
        assert memcheck.check_stale_triggers(["- 確定は Link 1.0 の a→b"], "4.0a1") == []
        assert memcheck.check_stale_triggers(["- 確定は Link 1.0 の a→b"], "4.0")

    def test_the_renumber_check_reads_raw_lines(self, memcheck):
        roadmap = ["| 新 | 中身 | 旧 | 旧番号のまま残ると誤読する語 |", "|---|---|---|---|",
                   "| Link 1.0 | 新しい画面 | 4.0 | `ステージ` |", "",
                   "- Link 1.0 ステージ8 を進める", "- 4.0 ステージ8 を進める"]
        got = memcheck.check_renumber_leftovers(roadmap, {})
        assert len(got) == 1 and ":6 " in got[0], got


class TestStrongAndWeakEvidenceAskForDifferentThings:
    """**宣言形は語彙を要求しない／素の言及は語彙で裏を取る**（2026-09-22・B-263）。

    語彙を*両方*に要求すると、**ロードマップにセクションを起こす前に行き先を決める**
    という正規の順序（版割りが先・セクションは着手時）が「未記入」で鳴る＝
    [[feedback-promote-recurring-checks]] の**壊れ方③（間違ったものを要求している）**。
    逆に*どちらにも*要求しないと、同じ欄に出てくる数が行き先に化ける（旧実装の弱点）。
    """

    def test_a_declaration_does_not_wait_for_its_roadmap_section(self, hook):
        """①宣言形＝人が名指しした強い証拠。ロードマップに §4.2 が無くても通す。"""
        doc = _doc("### ★ B-001: t", "",
                   "- ★ **状態**: 未着手（✅ **行き先＝4.2**＝セクションは着手時に起こす）")
        audit = hook.assignment_audit(doc, frozenset({"3.5", "4.0"}))
        assert audit["assigned"] == {"4.2": ["B-001"]}, audit

    def test_a_bare_number_that_is_not_a_version_is_not_a_destination(self, hook):
        """②素の言及＝弱い証拠。実在する版でなければ採らない。

        実データ＝B-262 の裏取りに出る `誤差 0.3〜9.9%`。旧実装は `[23]` に当たらず
        たまたま助かっていたが、世代を開くと**そのまま行き先になる**数だった。
        """
        doc = _doc("### ★ B-001: t", "",
                   "- ★ **状態**: 未着手（当てはめの誤差 0.3〜9.9%）")
        audit = hook.assignment_audit(doc, frozenset({"3.5", "4.0"}))
        assert audit["assigned"] == {} and audit["undeclared"] == ["B-001"], audit

    def test_the_placeholder_plus_zero_one_is_not_version_0_1(self, hook):
        """`+0.1` は**番号を後で決める器**であって版番号ではない（実データに 10 件）。

        ⚠️ 語彙は `0.1` を**わざと入れてある**＝落としているのが語彙ではなく
        `+` の判定であることを示すため（語彙で隠れると、器を版と読む欠陥が残る）。
        """
        vocab = frozenset({"0.1", "3.5"})
        assert hook.declared_versions("未着手（`+0.1` の受け皿へ入れる）", vocab) == []

    def test_a_quantity_that_looks_like_a_version_is_not_one(self, hook):
        """`2.4 GHz` は版 2.4 ではない。

        🔑 **語彙では落とせない**＝2.4 も 3.5 も*実在する版*なので、量の側を見る層が
        要る。⚠️ **今日の台帳では 1 件も落としていない**（実在しない数は語彙が先に
        落とす）＝これから効く保険であって、いま何かを止めている層ではない。
        """
        vocab = frozenset({"2.4", "3.5"})
        assert hook.declared_versions("未着手（**2.4 GHz の実測で決める**）", vocab) == []
        assert hook.declared_versions("未着手（**3.5 dB の差**）", vocab) == []

    def test_an_unreadable_vocabulary_is_not_a_silent_pass(self, hook, monkeypatch):
        """⛔ 語彙が読めないときに「未記入 0 件」で黙らない（I-166 と同じ面）。

        ここで空集合のまま進むと、**行き先が書いてある項目まで未記入として鳴る**か、
        呼び方次第では*検査したつもりの緑*になる。⇒ 呼び出し側に言わせる。
        """
        monkeypatch.setattr(hook, "_roadmap_lines", lambda: [])
        monkeypatch.setattr(hook, "_KNOWN_VERSIONS", None)
        doc = _doc("### ★ B-001: t", "", "- ★ **状態**: 未着手（✅ **3.5＝出力契約の回**）")
        with pytest.raises(RuntimeError):
            hook.assignment_audit(doc)


def test_real_ledger_has_every_open_item_assigned(hook):
    """実データ＝行き先の無い未対応が 0 件であること（2026-08-12 に 2 件あり解消）。"""
    lines = hook.ledger_lines()
    if not lines:
        pytest.skip(structural_skip("ISSUES.md も git-ignore（CI には存在しない）"))
    audit = hook.assignment_audit(lines)
    total = (sum(len(v) for v in audit["assigned"].values())
             + len(audit["pending"]) + len(audit["ambiguous"]) + len(audit["undeclared"]))
    assert total, "未対応が 0 件＝パーサが壊れている可能性が高い"
    assert audit["undeclared"] == [], (
        f"行き先が未記入の未対応がある: {audit['undeclared']}"
    )


def test_real_ledger_has_no_duplicate_ids(hook):
    """実際の台帳に ID の衝突が無いこと（2026-08-12 に 1 件あり、振り直した）。"""
    lines = hook.ledger_lines()
    if not lines:
        pytest.skip("ISSUES.md も git-ignore（CI には存在しない）")
    assert hook.issue_id_headings(lines), "ID が 1 つも採れていない＝パーサが壊れている"
    assert hook.duplicate_ids(lines) == [], (
        f"同じ ID の項目が 2 つ以上ある: {hook.duplicate_ids(lines)}"
    )


def test_real_ledger_has_no_outstanding_warnings(hook):
    """実際の台帳に「未移動」「裏取りが弱い」が溜まっていないこと。

    2026-07-25 に済 18 件を移動しコミット参照を backfill した状態を固定する。
    ここが落ちたら**掃除をサボった**という意味なので、警告どおり直す。
    """
    lines = hook.ledger_lines()
    if not lines:
        pytest.skip("ISSUES.md も git-ignore（CI には存在しない）")
    items, stale, weak = hook.parse_issues(lines)
    assert items, "未対応項目が 0 件＝パーサが壊れている可能性が高い"
    assert stale == [], f"閉じた（済・却下）のに本体に残っている: {stale}"
    assert weak == [], f"済だが裏取りが弱い: {weak}"
    assert hook.unquoted_user_items(lines) == [], "人由来なのに原文の引用が無い項目がある"
    assert not hook.ledger_archive_missing(), "本体はあるのにアーカイブが無い"


# ============================================================
# 原文の引用（2026-08-01 新設・言い換えのずれを検出可能にする）
# ============================================================
def _sourced(iid: str, source: str, quote: str = "", state: str = "未着手") -> str:
    """出所欄（と任意の原文欄）を持つ項目の断片。"""
    body = f"### ★ {iid}: タイトル\n\n- ★ **状態**: {state}\n"
    if quote:
        body += f"- ★ **原文（出所の言葉のまま・言い換えない）**: 「{quote}」\n"
    body += f"- **提案日・出所**: {source}\n"
    return body


class TestQuoteTheSource:
    """人の報告を Claude が言い換えて書くとき、**原文が残っていないとずれが検出できない**。

    2026-08-01 の 1 セッションで 3 件ずれた（I-052＝問いのすり替え／B-031＝「語が誤り」を
    「数字が誤り」に読み替え／B-029・B-030＝「バグ」を Claude の定義で適用）。**どれも
    ユーザーが読み返して初めて出た**＝台帳の中に原文が無い限り機械にも人にも見えない。
    ここが見張るのは**欄の欠落**だけ（中身の一致は機械で判定できないが、欄さえあれば
    人が突き合わせられる）。
    """

    def test_user_sourced_item_without_quote_is_flagged(self, hook):
        assert hook.unquoted_user_items(
            _doc(_sourced("I-100", "2026-08-01（2.6b1 試用のユーザー要望）"))
        ) == ["I-100"]

    def test_manager_sourced_item_without_quote_is_flagged(self, hook):
        """O-012＝記録で人を「経営者」と書くようになった＝出所の語が呼称に追いつかないと黙って鳴らない。"""
        assert hook.unquoted_user_items(
            _doc(_sourced("I-100", "2026-10-25（経営者の指摘）"))
        ) == ["I-100"]

    def test_quote_satisfies_the_rule(self, hook):
        assert hook.unquoted_user_items(
            _doc(_sourced("I-100", "2026-08-01（2.6b1 試用のユーザー要望）",
                          quote="・保存ボタン大きすぎ"))
        ) == []

    def test_explicit_opt_out_is_respected(self, hook):
        """Claude/Codex 由来で引く原文が無いときの逃げ道（「書き忘れ」と区別する）。"""
        doc = _doc(_sourced("I-100", "2026-08-01（実機試用で気づいた・ユーザー報告ではない）")
                   .replace("- **提案日", "- ★ **原文**: **原文なし**（Claude 起票）\n- **提案日"))
        assert hook.unquoted_user_items(doc) == []

    @pytest.mark.parametrize("source", [
        "2026-07-30（独立レビュー Codex 由来）",
        "B-009 のクラス掃き出し",
        "2026-08-01（Codex レビュー由来・版区切り整合 WF の検算）",
    ])
    def test_non_human_sources_are_not_required_to_quote(self, hook, source):
        assert hook.unquoted_user_items(_doc(_sourced("I-100", source))) == []

    @pytest.mark.parametrize("source", [
        "2026-07-27（2.5RC1 試用のユーザー要望・スクリーンショット添付）",
        "2026-07-25（2.4RC2 試用のユーザー要望）",
    ])
    def test_items_older_than_the_rule_are_exempt(self, hook, source):
        """規則の開始日より前は対象外＝原文はもう手元に無い（遡ると全件が警告に載る）。"""
        assert hook.unquoted_user_items(_doc(_sourced("I-100", source))) == []

    def test_template_inside_html_comment_is_ignored(self, hook):
        """記入例テンプレは見出しの体裁が同じなので、コメント内は丸ごと飛ばす。"""
        doc = _doc(
            "<!-- テンプレ",
            _sourced("I-0XX", "2026-08-01（ユーザー要望）"),
            _sourced("I-101", "2026-08-01（2.6b1 試用のユーザー要望）"),
            "-->",
            _sourced("I-102", "2026-08-01（2.6b1 試用のユーザー要望）", quote="原文"),
        )
        assert hook.unquoted_user_items(doc) == []


# ============================================================
# check_memory.py check 9 ＝ 現在地表の衛生（2026-07-26 / 実証5-b）
# ============================================================
_CHECK_MEMORY_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "check_memory.py"))


def _load_check_memory():
    spec = importlib.util.spec_from_file_location("_check_memory", _CHECK_MEMORY_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_check_memory"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def memcheck():
    if not os.path.exists(_CHECK_MEMORY_PATH):
        pytest.skip("check_memory.py は git-ignore（CI には存在しない）")
    return _load_check_memory()


def test_check_numbers_are_unique():
    """`check_memory.py` の検査番号（セクション見出し `# ── check N:`）が重複しない。

    2026-09-12・I-148＝check 12 と check 17 がそれぞれ 2 つの別の検査を名乗って
    いた（後から足した側が空き番号を確かめずに振った）。「check 17 が鳴った」と
    書いても、どちらの保証の話か読み手に区別がつかない。番号は手で振るので、
    採番の仕組みを持つ `B-/I-` や Codex の巡目と違い、衝突を止めるものが無かった。
    """
    if not os.path.exists(_CHECK_MEMORY_PATH):
        pytest.skip("check_memory.py は git-ignore（CI には存在しない）")
    with open(_CHECK_MEMORY_PATH, encoding="utf-8") as fh:
        nums = re.findall(r"^# ── check (\d+):", fh.read(), flags=re.MULTILINE)
    assert nums, "セクション見出しの形が変わった＝この検査が何も見ていない"
    dup = sorted({n for n in nums if nums.count(n) > 1}, key=int)
    assert not dup, f"同じ番号を 2 つ以上の検査が名乗っている: check {', '.join(dup)}"


class TestRoadmapDashboardHygiene:
    """ロードマップ現在地表の「片方のセルだけ古い」を機械で拾う。

    2026-07-26 の実例＝「次の一手」セルを公開済みに更新したのに、同じ行の
    「状態」セルが「ビルド未実施」のまま残った。原因は表の様式違反（1 セルが
    2,290 字まで肥大し、誰も全体を読まなくなっていた）。散文を置くなという
    ルールは置ける限り破られるので、**分量そのものを測る**。
    """

    def test_contradictory_state_words_in_one_row(self, memcheck):
        """今回の事故そのもの＝未実施と公開済みが同居する行を拾う。"""
        row = (1, "| 2.5 | 🚧 2.5RC1（ビルド未実施） | ✅ 公開済み＝gh release 実施 |")
        found = memcheck.check_dashboard_rows([row])
        assert any("食い違い" in f for f in found)

    def test_long_cell_is_flagged(self, memcheck):
        """散文の蓄積そのもの（＝食い違いを生む条件）を検出する。"""
        row = (1, "| 2.5 | 🚧 進行中 | " + "あ" * 400 + " |")
        found = memcheck.check_dashboard_rows([row])
        assert any("散文が溜まっている" in f for f in found)

    def test_waiting_is_not_a_contradiction(self, memcheck):
        """「公開済み＋試用待ち」は正常＝待ち/未定で誤検知しないこと。"""
        row = (1, "| 2.5 | 🚧 2.5RC1 公開済み／実機試用待ち | 指摘があれば RC2 |")
        assert memcheck.check_dashboard_rows([row]) == []

    def test_real_roadmap_dashboard_is_clean(self, memcheck):
        """実データで誤検知ゼロ（ノイズを出すゲートは読まれなくなる）。"""
        rows = memcheck._dashboard_rows()
        assert rows, "現在地表を 1 行も拾えていない＝パーサが壊れている可能性"
        assert memcheck.check_dashboard_rows(rows) == []


class TestRoadmapHeadingMatchesRow:
    """現在地表の状態と、その版の H2 見出しが食い違っていないか。

    check 9 が拾うのは「1 行の中の」食い違い。こちらはその 1 段外側＝表は
    リリース済みと言っているのに、その版のセクションの見出しが 🚧 のまま、という形。

    2026-07-30 の実例＝2.5 の正式リリースで、現在地表とセクション内の「現在地」行は
    更新したのに `## 🚧 2.5（RC 進行中…）` を直し忘れ、ユーザーの指摘で発覚した。
    「同じ事実が 2 か所にあって片方だけ直る」の 4 例目なので、心がけではなく
    ここで測る。
    """

    def test_shipped_row_with_in_progress_heading_is_flagged(self, memcheck):
        """今回の事故そのもの。"""
        rows = [(1, "| 2.5 | ✅ リリース済み（tag `2.5`） | — |")]
        headings = [(9, "## 🚧 2.5（RC 進行中・確定 2026-07-11）— テーマ「条件探索」")]
        found = memcheck.check_heading_matches_row(rows, headings)
        assert any("見出しに" in f for f in found)

    def test_matching_pair_is_not_flagged(self, memcheck):
        rows = [(1, "| 2.5 | ✅ リリース済み（tag `2.5`） | — |")]
        headings = [(9, "## ✅ 2.5（リリース済み・2026-07-30 tag `2.5`）")]
        assert memcheck.check_heading_matches_row(rows, headings) == []

    def test_unreleased_version_keeps_its_in_progress_heading(self, memcheck):
        """未リリースの版が 🔜 の見出しを持つのは正常＝誤検知を出さない。"""
        rows = [(1, "| 2.6 | 🔜 確定・未着手 | 着手ゲート＝中継方式の決定 |")]
        headings = [(9, "## 🔜 2.6（確定 2026-07-11）— テーマ「中継点」")]
        assert memcheck.check_heading_matches_row(rows, headings) == []

    def test_version_token_does_not_match_a_longer_number(self, memcheck):
        """2.5 の行が『12.5』や『2.50』の見出しに当たらないこと。"""
        rows = [(1, "| 2.5 | ✅ リリース済み | — |")]
        headings = [(9, "## 🚧 12.5（RC 進行中）"), (10, "## 🚧 2.50（進行中）")]
        assert memcheck.check_heading_matches_row(rows, headings) == []

    def test_real_roadmap_is_clean(self, memcheck):
        """実データで誤検知ゼロ。"""
        rows, headings = memcheck._dashboard_rows(), memcheck._roadmap_headings()
        assert rows and headings, "パーサが何も拾えていない"
        assert memcheck.check_heading_matches_row(rows, headings) == []

    # -- 状態は「欄の先頭の記号」で読む（I-093）-----------------------------
    #
    # 🔴 実際に踏んだ誤検知＝2.8 の欄に「（消化した項目も同じセクションに ✅ で残す）」と
    # 注記を書いたら、**その版がリリース済みと読まれて鳴った**。表の欄は状態の
    # ダッシュボードだが、括弧書きの注記が入ることは普通にある。
    # ⛔ 「欄に ✅ を書くな」で直さない＝ゲートに合わせて書き方を狭める形（壊れ方③）。

    def test_a_check_mark_inside_a_note_is_not_a_release(self, memcheck):
        """今回の誤検知そのもの＝**文中**の `✅` を状態と読まないこと。"""
        rows = [(1, "| 2.8 | 🔜 **着手（`2.8a1`）**（消化済みも同セクションに ✅ で残す） | … |")]
        headings = [(9, "## 🔜 2.8（着手中）— テーマ「利用者の手に開く版」")]
        assert memcheck.check_heading_matches_row(rows, headings) == []

    def test_a_leading_check_mark_still_means_released(self, memcheck):
        """⚠️ 本来の欠陥は**引き続き**捕まること（誤検知を消して網ごと殺さない）。"""
        rows = [(1, "| 2.5 | ✅ **リリース済み**（注記に 🔜 の字を含む） | — |")]
        headings = [(9, "## 🔜 2.5（RC 進行中）")]
        assert memcheck.check_heading_matches_row(rows, headings) != []

    def test_a_row_without_a_mark_falls_back_to_the_word(self, memcheck):
        """記号を付けない書き方でも読めること（様式が変われば黙って全行無視、を避ける）。"""
        assert memcheck.row_says_released("リリース済み（tag `2.2`）")
        assert not memcheck.row_says_released("着手（`2.8a1`）")

    def test_the_mark_reader_looks_only_at_the_head(self, memcheck):
        """判定そのものの単体検査（分岐ごとに 1 本＝B-078 の教訓）。"""
        assert memcheck.row_says_released("✅ リリース済み")
        assert memcheck.row_says_released("**✅ リリース済み**")
        assert not memcheck.row_says_released("🔜 着手（✅ 済みの項目も残す）")
        assert not memcheck.row_says_released("⬜ 骨子確定（✅ 着手順も確定）")


class TestRoadmapSectionPlacement:
    """版を切り替えたときに、版のセクションを並べ替えたか（check 17）。

    ロードマップ自身の様式が決めている 2 つの配置＝①リリースしたら §アーカイブ
    へ落とす ②現役の版のセクションは表のすぐ下に置く。**2026-08-24 の版の切り替わりで
    2 つとも破れた**（2.9 がアーカイブの外に残り、次の版の 3.0 は §3.x の中の
    H3 のままだった＝どちらもユーザー指摘）。版あたり 1 回しか来ない工程なので
    想起では守れない＝位置だけを機械で見る。
    """

    _ARCHIVE = 100
    _RELEASED_ROW = [(9, "| 2.9 | ✅ リリース済 | — |")]
    _NEXT_ROW = [(9, "| 3.0 | 🔜 **次の版** | 結果の信頼性と出力契約 |")]

    def test_released_section_left_above_the_archive_is_flagged(self, memcheck):
        """事故その 1＝出し終えた版のセクションが現役の位置に残っている。"""
        headings = [(1, "## 現在地"), (44, "## ✅ 2.9（リリース済み）"),
                    (self._ARCHIVE, "## 🗄 アーカイブ")]
        found = memcheck.check_section_placement(
            self._RELEASED_ROW, headings, self._ARCHIVE)
        assert any("アーカイブ" in f for f in found)

    def test_next_version_without_its_own_section_is_flagged(self, memcheck):
        """事故その 2＝次の版が §3.x の中の H3 のままで、表の直下に居ない。"""
        headings = [(1, "## 現在地"), (50, "## ⬜ 3.x — 哲学「製品成熟」"),
                    (self._ARCHIVE, "## 🗄 アーカイブ")]
        found = memcheck.check_section_placement(
            self._NEXT_ROW, headings, self._ARCHIVE)
        assert any("繰り上げ" in f for f in found)

    def test_next_version_buried_in_the_archive_is_flagged(self, memcheck):
        headings = [(1, "## 現在地"), (self._ARCHIVE, "## 🗄 アーカイブ"),
                    (120, "## 🔜 3.0 — 結果の信頼性と出力契約")]
        found = memcheck.check_section_placement(
            self._NEXT_ROW, headings, self._ARCHIVE)
        assert any("戻す" in f for f in found)

    def test_unpublished_official_version_in_the_archive_is_flagged(self, memcheck):
        """🔴 **実際に起きた形**（2026-09-23・ユーザー指摘）＝`3.5` はまだ公開して
        いないのにセクションが §アーカイブ の中に落ちていた。⚠️ **この枝は
        `🔜 次の版` の行にしか効いておらず**、`🚧 正式（未公開）` も `🚧 RC` も
        素通りしていた（ゲートの壊れ方①＝一度も落ちない）。
        """
        rows = [(9, "| 3.5 | 🚧 正式（未公開） | ④公開（gh release create） |")]
        headings = [(1, "## 現在地"), (self._ARCHIVE, "## 🗄 アーカイブ"),
                    (120, "## ✅ 3.5 — ソースの拡張と画面の整理")]
        found = memcheck.check_section_placement(rows, headings, self._ARCHIVE)
        assert any("戻す" in f for f in found), (
            "未公開の版がアーカイブに落ちていても鳴らない")

    def test_rc_stage_version_in_the_archive_is_flagged(self, memcheck):
        """同じクラス＝RC の版も、出し終えていないのでアーカイブの外に居る。"""
        rows = [(9, "| 3.5 | 🚧 RC | 実機確認 |")]
        headings = [(1, "## 現在地"), (self._ARCHIVE, "## 🗄 アーカイブ"),
                    (120, "## 🚧 3.5 — ソースの拡張と画面の整理")]
        assert memcheck.check_section_placement(rows, headings, self._ARCHIVE) != []

    def test_correct_placement_is_silent(self, memcheck):
        headings = [(1, "## 現在地"), (44, "## 🔜 3.0 — 結果の信頼性と出力契約"),
                    (self._ARCHIVE, "## 🗄 アーカイブ"),
                    (110, "## ✅ 2.9（リリース済み）")]
        rows = self._RELEASED_ROW + self._NEXT_ROW
        assert memcheck.check_section_placement(rows, headings, self._ARCHIVE) == []

    def test_a_version_mentioned_in_a_heading_is_not_that_version_section(
            self, memcheck):
        """⛔ 見出しに版の字が含まれるかで見ない＝§次のマイナーの見出しは
        「§2.9 を切って器を再設置」を含み、2.9 のセクションに化ける。"""
        headings = [(1, "## 現在地"),
                    (44, "## 🧺 次のマイナー（2026-08-14 に §2.9 を切って器を再設置）"),
                    (self._ARCHIVE, "## 🗄 アーカイブ")]
        assert memcheck.check_section_placement(
            self._RELEASED_ROW, headings, self._ARCHIVE) == []

    def test_a_released_version_without_any_section_is_silent(self, memcheck):
        """古い版は §アーカイブ の中で 1 行に畳まれ H2 セクションを持たないことがある。"""
        headings = [(1, "## 現在地"), (self._ARCHIVE, "## 🗄 アーカイブ")]
        assert memcheck.check_section_placement(
            self._RELEASED_ROW, headings, self._ARCHIVE) == []

    def test_骨子確定_rows_are_not_treated_as_the_current_version(self, memcheck):
        """⬜ の行（3.1〜3.5）は H3 のままで正しい＝毎回鳴らせない。"""
        rows = [(9, "| 3.1 | ⬜ 骨子確定 | 配布の信頼性 |")]
        headings = [(1, "## 現在地"), (50, "## ⬜ 3.x"),
                    (self._ARCHIVE, "## 🗄 アーカイブ")]
        assert memcheck.check_section_placement(rows, headings, self._ARCHIVE) == []

    def test_the_next_mark_reader_looks_only_at_the_head(self, memcheck):
        """判定そのものの単体検査（row_says_released と同じ読み方＝I-093）。"""
        assert memcheck.row_says_next("🔜 **次の版**")
        assert not memcheck.row_says_next("✅ リリース済（🔜 の字を含む注記）")
        assert not memcheck.row_says_next("⬜ 骨子確定")

    def test_real_roadmap_is_clean(self, memcheck):
        """実データで誤検知ゼロ＝パーサが何も拾えていない形にもならないこと。"""
        headings = memcheck._roadmap_headings()
        rows = memcheck._dashboard_rows()
        assert rows and headings, "パーサが何も拾えていない"
        assert memcheck._archive_lineno(headings), "§アーカイブ を見つけられていない"
        assert memcheck.check_section_placement(
            rows, headings, memcheck._archive_lineno(headings)) == []


class TestMemoryIndexLineLength:
    """MEMORY.md の索引行が「要約」に留まっているかを機械で測る。

    check 9 と同じ失敗の 1 段上。MEMORY.md は毎セッション読み込まれるので
    知識ベースで最も読まれる面だが、ロードマップの索引行が約 1,000 字の
    ミニ版履歴に育ち、2026-07-26 に本体だけ更新されて索引が stale 化した
    （同日 3 件目の「同じ事実が 2 か所にあり片方だけ直る」）。
    """

    def test_long_index_line_is_flagged(self, memcheck):
        line = "- [x.md（長い）](x.md) — " + "あ" * 500
        found = memcheck.check_index_line_length([line])
        assert any("索引に詳細が溜まっている" in f for f in found)

    def test_normal_index_line_is_not_flagged(self, memcheck):
        line = "- [x.md（ふつう）](x.md) — " + "あ" * 100
        assert memcheck.check_index_line_length([line]) == []


# ============================================================
# session_budget.py ＝ トークン予算の計測（2026-07-27）
# ============================================================
_BUDGET_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "session_budget.py"))


@pytest.fixture(scope="module")
def budget():
    if not os.path.exists(_BUDGET_PATH):
        pytest.skip("session_budget.py は git-ignore（CI には存在しない）")
    spec = importlib.util.spec_from_file_location("_session_budget", _BUDGET_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_session_budget"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _not_relay(monkeypatch):
    """リレーの環境（I-186）を既定で外す＝**リレーのセッションが回す pytest は
    `RADIOSIM_RELAY=1` を継ぐ**ので、外さないと対話前提のテストが落ちる（2026-09-27 に踏んだ）。"""
    for name in ("RADIOSIM_RELAY", "RADIOSIM_RELAY_HANDOFF", "RADIOSIM_RELAY_TRIPS"):
        monkeypatch.delenv(name, raising=False)


class TestRoundtripCounting:
    """1 回の API 応答を 1 回として数えられているかを固定する。

    2026-07-27、最初の計測はこれを取り違えて結論を誤らせかけた。jsonl は 1 回の
    応答を content ブロックごとに複数行へ分割して記録し、**分割された各行が同じ
    usage を持ち回る**。行単位で数えると入力トークンが最大 3 倍に膨らみ（236M と
    出た値の実体は 175M）、並列ツール呼び出しも「並列度 1.00」に潰れて見える。
    施策の効果測定がこの数字に乗っているので、静かに壊れると判断ごと狂う。
    """

    def _write(self, tmp_path, entries):
        p = tmp_path / "t.jsonl"
        p.write_text(
            "\n".join(json.dumps(e, ensure_ascii=False) for e in entries),
            encoding="utf-8",
        )
        return p

    def _assistant(self, mid, cache_read):
        return {
            "type": "assistant",
            "message": {
                "id": mid,
                "content": [{"type": "text", "text": "x"}],
                "usage": {"cache_read_input_tokens": cache_read},
            },
        }

    def test_split_message_counts_once(self, budget, tmp_path):
        """同一 message.id が 3 行に分割されても 1 往復・1 回ぶんのトークン。"""
        path = self._write(tmp_path, [self._assistant("msg_A", 1000)] * 3)
        trips, total = budget.count_roundtrips(path)
        assert trips == 1
        assert total == 1000

    def test_distinct_messages_accumulate(self, budget, tmp_path):
        path = self._write(
            tmp_path,
            [self._assistant("msg_A", 1000), self._assistant("msg_B", 2500)],
        )
        assert budget.count_roundtrips(path) == (2, 3500)

    def test_non_assistant_and_broken_lines_are_ignored(self, budget, tmp_path):
        """記録には user 行や壊れた行が混ざる＝落ちずに読み飛ばすこと。"""
        p = tmp_path / "t.jsonl"
        p.write_text(
            json.dumps({"type": "user", "message": {"content": "hi"}})
            + "\n{ broken json\n\n"
            + json.dumps(self._assistant("msg_A", 700)),
            encoding="utf-8",
        )
        assert budget.count_roundtrips(p) == (1, 700)

    def test_non_index_lines_are_ignored(self, memcheck):
        """見出しや説明文は対象外（索引エントリだけを見る）。"""
        assert memcheck.check_index_line_length(["## " + "あ" * 500]) == []

    def test_real_index_is_clean(self, memcheck):
        """実データで誤検知ゼロ（ノイズを出すゲートは読まれなくなる）。"""
        assert memcheck.check_memory_index_lines() == []


class TestGroundworkDeadline:
    """**将来の版のための布石**が、その版に入っても未了なら知らせること。

    2026-08-01：ロードマップとドローン応用メモの両方に「2.6 で waypoint の
    トポロジーを鎖で決め打ちせず点列＋接続規則で持つ（今ならほぼゼロ・後だと
    作り直し）」と書いてあったのに、2.6 の A-3 実装は鎖の決め打ちで通り、
    ユーザーの「スター型は配慮されている?」で初めて発覚した。決定は実在し
    正しかったが、**その版の作業リストに現れなかったので打たれなかった**。

    通常の仕組みが拾えなかった理由＝①布石はドローンの話題の下にあり、2.6 の
    作業順（テーマ＝A-3 から作った）に入らなかった ②版区切り整合WF は
    **リリース時**に走る＝着手時に要る布石には一巡遅い。⇒ 対象版を機械可読に
    書き、**時計のほうを機械に見張らせる**。
    """

    def _memo(self, tmp_path, text):
        p = tmp_path / "project_x.md"
        p.write_text(text, encoding="utf-8")
        return p

    def _run(self, memcheck, tmp_path, monkeypatch, ver):
        monkeypatch.setattr(memcheck, "MEM_DIR", tmp_path)
        return memcheck.check_groundwork(ver)

    def test_due_groundwork_is_flagged(self, memcheck, tmp_path, monkeypatch):
        self._memo(tmp_path, "- ⏳布石(2.6): waypoint を点列＋接続規則で持つ\n")
        found = self._run(memcheck, tmp_path, monkeypatch, "2.6a3")
        assert any("布石(2.6)" in f and "waypoint" in f for f in found)

    def test_future_groundwork_is_silent(self, memcheck, tmp_path, monkeypatch):
        """まだ先の版の布石では鳴らない（着手した版だけを見る＝ノイズを出さない）。"""
        self._memo(tmp_path, "- ⏳布石(3.2): 出力契約に版を持たせる\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.6a3") == []

    def test_done_groundwork_is_silent(self, memcheck, tmp_path, monkeypatch):
        self._memo(tmp_path, "- ✅布石(2.6): waypoint を点列＋接続規則で持つ\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.6a3") == []

    def test_it_keeps_nagging_after_the_target_version(self, memcheck, tmp_path,
                                                       monkeypatch):
        """**版を跨いでも鳴り続ける**＝打ち忘れたまま次の版へ進ませない。"""
        self._memo(tmp_path, "- ⏳布石(2.6): 打ち忘れたもの\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.7a1")

    def test_half_width_parens_are_accepted(self, memcheck, tmp_path, monkeypatch):
        """記法の揺れ（全角/半角の括弧）で黙らないこと。"""
        self._memo(tmp_path, "- ⏳布石(2.6): x\n- ⏳布石（2.6）: y\n")
        assert len(self._run(memcheck, tmp_path, monkeypatch, "2.6a3")) == 2

    def test_notation_quoted_in_prose_is_ignored(self, memcheck, tmp_path,
                                                 monkeypatch):
        """記法を**説明している行**では鳴らないこと（宣言 vs 言及）。

        ⚠️ 実際に踏んだ誤検知（2026-08-01・実装直後）＝この check の説明文
        「`⏳布石(2.6)` … を拾い」が検出された。**check 11 でも同じ罠を踏んで
        いる**（本文中の日付は引用であることが多い）。同じクラスなので対策も
        同じ＝インラインコードを落とし、行頭付近の宣言だけを数える。
        """
        self._memo(
            tmp_path,
            "# 説明\n"
            "- メモリ全体から `⏳布石(2.6)` 形式のマーカーを拾い、版に達したら警告する\n"
            "- 長い前置きがずっと続く文章の途中に ⏳布石(2.6): が出てくる場合も言及\n",
        )
        assert self._run(memcheck, tmp_path, monkeypatch, "2.6a3") == []

    def test_real_memory_has_no_overdue_groundwork(self, memcheck):
        assert memcheck.check_groundwork(memcheck._current_version() or "0.0") == []


class TestVersionSyncIgnoresDeltaNotation:
    """版番号の**増分**表記（`+0.1` / `+1.0`）を版番号と読み違えないこと。

    2026-08-01 の誤検知＝ロードマップに「`+0.1` の受け皿」という見出しを足した
    ところ、`0.1` を版と読み current `2.6b1` より古い＝stale と鳴った。`+0.1`/
    `+1.0` は [[feedback-branch-strategy]]「見つけたものをどの版で直すか」の
    用語で**今後も見出しに現れる**ので、その場しのぎの言い換えでは再発する。

    check 11（本文の日付）・check 20（布石の記法）と**同じクラス**＝
    パターンが一致しただけの「言及」を「宣言」と取り違える誤検知。
    """

    def _memo(self, tmp_path, text):
        (tmp_path / "project_x.md").write_text(text, encoding="utf-8")

    def _run(self, memcheck, tmp_path, monkeypatch, ver):
        monkeypatch.setattr(memcheck, "MEM_DIR", tmp_path)
        return memcheck.check_version_sync(ver)

    def test_delta_notation_is_not_a_version(self, memcheck, tmp_path, monkeypatch):
        self._memo(tmp_path, "## 次のマイナー（番号未定）— `+0.1` の受け皿\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.6b1") == []

    def test_major_delta_notation_is_not_a_version(self, memcheck, tmp_path,
                                                   monkeypatch):
        self._memo(tmp_path, "## 約束が変わるなら +1.0 へ割り振る\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.6b1") == []

    def test_a_genuinely_stale_heading_is_still_flagged(self, memcheck, tmp_path,
                                                        monkeypatch):
        """除外を入れたせいで**本来の検出まで黙らない**こと（対の確認）。"""
        self._memo(tmp_path, "## 2.4 の作業中\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.6b1")


class TestVersionSyncFlagsClaimsNotMentions:
    """古い版の**言及**で鳴らず、古い版を**現役だと主張**したときだけ鳴ること。

    2026-08-15 に判定を反転した。旧設計は「歴史を語る語」を列挙して黙らせる形で、
    その列挙を **2 度伸ばして 2 度漏れた**（`+0.1` の増分表記／「〜から更新」
    「初回使用は」）。後者は毎セッション 3 件鳴り続けており、
    [[feedback-promote-recurring-checks]] の**壊れ方②「毎回鳴る」**そのものだった。

    🔑 この検査は**古い版にしか反応しない**。そして見出し・description に出る
    古い版はほぼ全部が記録（更新履歴・取得時点）なので、除外側を数え上げる
    設計が逆だった。⇒ 「いま現役だ」と主張する語があるときだけ鳴らす。

    ⚠️ 取り逃し（現役と言わずに陳腐化した行）は設計上の受容。鳴りっぱなしで
    advisory ごと読み飛ばされるより総量が小さい、という判断。
    """

    def _memo(self, tmp_path, text):
        (tmp_path / "project_x.md").write_text(text, encoding="utf-8")

    def _run(self, memcheck, tmp_path, monkeypatch, ver):
        monkeypatch.setattr(memcheck, "MEM_DIR", tmp_path)
        return memcheck.check_version_sync(ver)

    # --- ① 黙るべきもの＝実データで実際に鳴っていた 3 つの形 -------------------
    def test_a_superseded_condition_quoted_as_history_is_silent(
            self, memcheck, tmp_path, monkeypatch):
        """「『2.6 の後』から更新」＝更新履歴（project_radiosim_for_drone L87）。"""
        self._memo(
            tmp_path,
            "## 4. 着手タイミング＝**3.x で要件が整ったら**"
            "（2026-08-01 ユーザー決定・**「2.6 の後」から更新**）\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.8b3") == []

    def test_a_description_recording_an_update_is_silent(
            self, memcheck, tmp_path, monkeypatch):
        """description の更新履歴（project_radiosim_for_drone L3）。"""
        self._memo(
            tmp_path,
            "description: 着手は 2026-08-01 に「2.6 の後」→"
            "「3.x で要件が整ったら」へ更新。未着手。\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.8b3") == []

    def test_a_first_observed_at_stamp_is_silent(
            self, memcheck, tmp_path, monkeypatch):
        """「初回使用は `2.6RC2`」＝取得時点の記録（project_real_world_env_vdi L38）。"""
        self._memo(
            tmp_path,
            "## 💻 別 FHD 実機の素性"
            "（2026-08-03 ユーザー確認・初回使用は `2.6RC2` の実機確認）\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.8b3") == []

    # --- ② 鳴るべきもの（変異検証）＝反転で本来の検出を失っていないこと -------
    def test_calling_an_older_version_current_is_flagged(
            self, memcheck, tmp_path, monkeypatch):
        """⛔ これがこの検査の存在理由＝見出しが「現役は 2.6」のまま置き去り。"""
        self._memo(tmp_path, "## 現役は 2.6（テーマ「中継点」）\n")
        found = self._run(memcheck, tmp_path, monkeypatch, "2.8b3")
        assert found and "2.6" in found[0]

    def test_each_currency_word_fires(self, memcheck, tmp_path, monkeypatch):
        """語を 1 つ増やしたつもりで**効いていない**のを防ぐ（空振りの自衛）。"""
        for word in ("現役", "現在", "現行", "最新", "今は", "進行中", "作業中", "着手中"):
            self._memo(tmp_path, f"## {word} 2.6 の話\n")
            assert self._run(memcheck, tmp_path, monkeypatch, "2.8b3"), \
                f"currency word not wired: {word}"

    # --- ③ 間違ったものを要求していないこと -----------------------------------
    def test_a_currency_claim_on_the_current_version_is_silent(
            self, memcheck, tmp_path, monkeypatch):
        """現役の版を現役だと言うのは正常（向きの除外が生きていること）。"""
        self._memo(tmp_path, "## 🚧 現役は 2.8（進行中）\n")
        assert self._run(memcheck, tmp_path, monkeypatch, "2.8b3") == []

    def test_real_memory_is_clean(self, memcheck):
        """実データで誤検知ゼロ（①の 3 件が実際に黙っていること）。"""
        assert memcheck.check_version_sync(
            memcheck._current_version() or "0.0") == []


class TestUpdatedStampFreshness:
    """本文の「最終更新 YYYY-MM-DD」がファイル更新日より古くないこと。

    2026-07-26、現在地表を書き換えた（2.5RC1 公開）のに見出しの
    「最終更新 2026-07-25」を直し忘れた＝同日 5 件目の「同じ事実が 2 か所に
    あり片方だけ直る」。frontmatter の `modified:` は通常のファイル書き込みでは
    更新されず当てにならないので、**mtime だけが嘘をつかない**。
    """

    def _memo(self, tmp_path, text, mtime_date):
        import datetime
        p = tmp_path / "project_x.md"
        p.write_text(text, encoding="utf-8")
        ts = datetime.datetime.combine(mtime_date, datetime.time(12, 0)).timestamp()
        os.utime(p, (ts, ts))
        return p

    def _run(self, memcheck, tmp_path, monkeypatch):
        monkeypatch.setattr(memcheck, "MEM_DIR", tmp_path)
        return memcheck.check_updated_stamps()

    def test_stale_stamp_is_flagged(self, memcheck, tmp_path, monkeypatch):
        import datetime
        self._memo(tmp_path, "## 現在地（最終更新 2026-07-25）\n", datetime.date(2026, 7, 26))
        found = self._run(memcheck, tmp_path, monkeypatch)
        assert any("直し忘れ" in f for f in found)

    def test_same_day_edit_is_not_flagged(self, memcheck, tmp_path, monkeypatch):
        import datetime
        self._memo(tmp_path, "## 現在地（最終更新 2026-07-26）\n", datetime.date(2026, 7, 26))
        assert self._run(memcheck, tmp_path, monkeypatch) == []

    def test_latest_stamp_wins(self, memcheck, tmp_path, monkeypatch):
        """セクションごとの古い日付だけでは鳴らない（最新の記載と比べる）。"""
        import datetime
        self._memo(
            tmp_path,
            "## A（最終更新 2026-06-01）\n## B（最終更新 2026-07-26）\n",
            datetime.date(2026, 7, 26),
        )
        assert self._run(memcheck, tmp_path, monkeypatch) == []

    def test_stamp_quoted_in_prose_is_ignored(self, memcheck, tmp_path, monkeypatch):
        """本文で過去の事故を引用しているだけの日付では鳴らないこと。

        ⚠️ 実際に踏んだ誤検知（2026-07-26）＝この check 自体の説明文に
        「見出しが『最終更新 2026-07-25』のままだった」と書いた行が拾われた。
        **ファイルが自分の更新日を宣言するのは見出し**で、本文中の日付は
        たいてい何かの引用（宣言 vs 言及）。
        """
        import datetime
        self._memo(
            tmp_path,
            "# メモ\n- 契機＝見出しが「最終更新 2026-07-25」のままだった\n",
            datetime.date(2026, 7, 26),
        )
        assert self._run(memcheck, tmp_path, monkeypatch) == []

    def test_memo_without_stamp_is_ignored(self, memcheck, tmp_path, monkeypatch):
        import datetime
        self._memo(tmp_path, "# 日付を持たないメモ\n", datetime.date(2026, 7, 26))
        assert self._run(memcheck, tmp_path, monkeypatch) == []

    def test_real_memory_is_clean(self, memcheck):
        assert memcheck.check_updated_stamps() == []


class TestDashboardStageMatchesVersion:
    """現在地表の現行版の行が version.py の段階と一致すること（check 18・I-145）。

    2026-09-12、version.py は `3.3b1` なのに表の 3.3 の行は「🔜 次の版／`3.3a1`
    着手」のままだった＝a1 に入ったときも b1 に上がったときも追従していなかった。
    """

    @staticmethod
    def _rows(*rows):
        return list(enumerate(rows, start=26))

    def test_beta_row_left_as_next_is_flagged(self, memcheck):
        """実際に起きた形＝段階を言わず、次の一手が a1 のまま。"""
        found = memcheck.check_dashboard_stage(
            self._rows("| 3.3 | 🔜 次の版 | `3.3a1` 着手（在庫精査） |"), "3.3b1")
        assert any("ベータ" in f for f in found)
        assert any("3.3a1" in f for f in found)

    def test_row_that_names_its_stage_passes(self, memcheck):
        rows = self._rows("| 3.2 | ✅ リリース済 | — |",
                          "| 3.3 | 🚧 ベータ | ステージ9（開発機確認）→ RC1 |")
        assert memcheck.check_dashboard_stage(rows, "3.3b1") == []

    def test_each_stage_needs_its_own_word(self, memcheck):
        row = self._rows("| 3.3 | 🚧 ベータ | RC1 の準備 |")
        assert memcheck.check_dashboard_stage(row, "3.3a1") != []
        assert memcheck.check_dashboard_stage(row, "3.3RC1") != []
        rc = self._rows("| 3.3 | 🚧 RC | 試用 |")
        assert memcheck.check_dashboard_stage(rc, "3.3RC2") == []

    def test_release_needs_leading_check_mark(self, memcheck):
        """正式は先頭の ✅ で読む（row_says_released と同じ・I-093）。"""
        assert memcheck.check_dashboard_stage(
            self._rows("| 3.3 | 🚧 RC | 公開 |"), "3.3") != []
        assert memcheck.check_dashboard_stage(
            self._rows("| 3.3 | ✅ リリース済 | — |"), "3.3") == []

    def test_official_stage_before_publishing_must_not_say_released(self, memcheck):
        """🔴 **実際に起きた形**（2026-09-23・ユーザー指摘）＝`3.5` の工程①で
        `version.py` を正式へ上げた時点で、このゲートが現在地表へ「✅ リリース済」を
        要求し、**公開の何時間も前にロードマップが「リリース済み」になった**。
        さらにそれを読んだ check 17 が §アーカイブ への移動まで要求し、
        **工程が終わっていない版のセクションがアーカイブへ落ちた**。
        ⇒ 正式段階では**タグの有無**で「作り終えた」と「公開した」を分ける。
        """
        released = self._rows("| 3.5 | ✅ リリース済 | — |")
        assert memcheck.check_dashboard_stage(released, "3.5", published=False) != []
        assert memcheck.check_dashboard_stage(released, "3.5", published=True) == []

    def test_official_stage_before_publishing_wants_the_unpublished_word(self, memcheck):
        """未公開なら状態欄に「未公開」と書かせる（表だけ見た人が誤読しないため）。"""
        vague = self._rows("| 3.5 | 🚧 正式 | 公開の準備 |")
        assert memcheck.check_dashboard_stage(vague, "3.5", published=False) != []
        ok = self._rows("| 3.5 | 🚧 正式（未公開） | ④公開（gh release create） |")
        assert memcheck.check_dashboard_stage(ok, "3.5", published=False) == []
        # 公開したのに「未公開」のままなら、今度は逆向きに鳴る。
        assert memcheck.check_dashboard_stage(ok, "3.5", published=True) != []

    def test_earlier_tag_of_same_version_is_flagged(self, memcheck):
        """前の段階のタグが次の一手に残っていたら鳴る。今の段階・次の段階は鳴らない。"""
        stale = self._rows("| 3.3 | 🚧 RC | `3.3RC1` の試用結果待ち |")
        assert any("3.3RC1" in f for f in
                   memcheck.check_dashboard_stage(stale, "3.3RC2"))
        ahead = self._rows("| 3.3 | 🚧 ベータ | `3.3RC1` を作る |")
        assert memcheck.check_dashboard_stage(ahead, "3.3b1") == []

    def test_other_versions_tags_are_ignored(self, memcheck):
        """別の版（13.3・3.30 等）のタグを現行版と取り違えない。"""
        rows = self._rows("| 3.3 | 🚧 ベータ | `13.3a1` と `3.30a1` は無関係 |")
        assert memcheck.check_dashboard_stage(rows, "3.3b1") == []

    def test_published_is_read_from_tags_not_from_version_py(self, memcheck):
        """公開の証跡は**正式版のタグ**（`v` 無し）。プレリリースのタグは数えない。"""
        assert memcheck.release_is_published("3.5", ["3.4", "v3.5RC1"]) is False
        assert memcheck.release_is_published("3.5", ["3.4", "v3.5RC1", "3.5"]) is True
        # タグを引けなかった（`_git` が空を返した）ときは「未公開」へ倒す。
        assert memcheck.release_is_published("3.5", []) is False

    def test_the_real_entry_point_asks_git_for_tags(self, memcheck, monkeypatch):
        """⛔ **入口が既定の `published=True` に落ちていないこと**。

        ここが落ちると「版を上げた瞬間にリリース済みを要求する」古い挙動へ
        黙って戻る＝このゲートの直しが丸ごと無効になる（変異検証のための 1 本）。
        """
        asked: list[list[str]] = []

        def fake_git(args):
            asked.append(args)
            return []                      # タグ無し＝未公開

        monkeypatch.setattr(memcheck, "_current_version", lambda: "3.5")
        monkeypatch.setattr(memcheck, "_git", fake_git)
        monkeypatch.setattr(
            memcheck, "_dashboard_rows",
            lambda: [(22, "| 3.5 | ✅ リリース済 | — |")])
        found = memcheck.check_roadmap_stage()
        assert ["tag", "--list"] in asked, "入口が git にタグを聞いていない"
        assert any("未公開" in f for f in found), (
            "タグが無いのに「リリース済」が素通りした＝入口が published を渡していない")

    def test_link_tags_are_read_as_the_lineage_version(self, memcheck, monkeypatch):
        """判断点 ⑯＝Link 1.0 の公開の証跡は `link-1.0`・系列の版は `4.0`。"""
        assert memcheck._lineage_tags(
            ["3.9.1", "v3.9RC1", "link-1.0", "link-1.0RC1", "field-2.0"]) == [
            "3.9.1", "v3.9RC1", "4.0", "4.0RC1"]
        monkeypatch.setattr(memcheck, "_current_version", lambda: "4.0")
        monkeypatch.setattr(memcheck, "_dashboard_rows",
                            lambda: [(22, "| Link 1.0 | ✅ リリース済 | — |")])
        monkeypatch.setattr(memcheck, "_git", lambda args: ["3.9.1", "link-1.0"])
        assert not any("未公開" in f for f in memcheck.check_roadmap_stage())
        monkeypatch.setattr(memcheck, "_git", lambda args: ["3.9.1", "field-4.0"])
        assert any("未公開" in f for f in memcheck.check_roadmap_stage())

    def test_missing_row_is_flagged(self, memcheck):
        rows = self._rows("| 3.2 | ✅ リリース済 | — |")
        assert any("行が無い" in f for f in
                   memcheck.check_dashboard_stage(rows, "3.3a1"))

    def test_real_memory_is_clean(self, memcheck):
        assert memcheck.check_roadmap_stage() == []


class TestLedgerIdsForVersion:
    """`ledger.py version` が読む未対応台帳の行き先抽出（`ledger_ids_for_version`）。

    2026-09-16、`3.5` の在庫精査で B-233 が取りこぼされていた。原因は状態欄が
    `**一部対応**` と書かれていたこと＝台帳の凡例が定める 5 語
    （未着手／対応中／済／保留／却下）の外で、`_OPEN_STATE_RE` が拾えない
    （I-129 と同型＝語彙の外を書くと未対応の数から黙って消える）。
    """

    def test_in_vocabulary_state_with_a_destination_is_picked_up(self, memcheck):
        lines = ["### ★ B-001: t", "",
                 "- ★ **状態**: 対応中（配線そのものは未着手＝行き先＝`3.5`）"]
        assert memcheck.ledger_ids_for_version(lines, "3.5") == ["B-001"]

    def test_out_of_vocabulary_state_word_is_invisible_even_with_a_destination(
            self, memcheck):
        """🔴 実際に起きた形＝`一部対応` は 5 語の外なので拾われない（B-233 の再発防止）。"""
        lines = ["### ★ B-002: t", "",
                 "- ★ **状態**: **一部対応**（配線そのものは未着手＝行き先＝`3.5`）"]
        assert memcheck.ledger_ids_for_version(lines, "3.5") == []

    def test_destination_pointing_elsewhere_is_not_pulled_in(self, memcheck):
        lines = ["### ★ B-003: t", "",
                 "- ★ **状態**: 対応中（保留＝較正の判断点〔番号未定・実測待ち〕）"]
        assert memcheck.ledger_ids_for_version(lines, "3.5") == []

    def test_pending_item_is_not_pulled_in_by_a_version_in_its_history(self, memcheck):
        """🔴 実際に起きた形（2026-09-24）＝一覧は「判断待ち」と読むのに、経緯の `3.4 で測る` で
        `version 3.4` に出ていた（B-128・B-132・I-114 等）。分類は一覧と同じ `destination_of`。"""
        lines = ["### ★ B-004: t", "",
                 "- ★ **状態**: 対応中（✅ 3.0 の刻印は済／**3.4 で測る**／"
                 "較正の判断点〔番号未定・実測待ち〕で採否）"]
        assert memcheck.ledger_ids_for_version(lines, "3.4") == []
        assert memcheck.ledger_ids_for_version(lines, "3.0") == []


class TestRoadmapDashboardBlocksStop:
    """日付と表の食い違いは advisory でなく Stop を止めること（I-145）。

    advisory は次の SessionStart でしか読まれない＝直し忘れた回には届かない。
    """

    def _run_main(self, memcheck, monkeypatch, capsys, finding, gate=None,
                  source="check_updated_stamps"):
        monkeypatch.setattr(memcheck, "_current_version", lambda: "3.3b1")
        for name in dir(memcheck):
            if name.startswith("check_") and callable(getattr(memcheck, name)):
                monkeypatch.setattr(memcheck, name, lambda *a, **k: [])
        monkeypatch.setattr(memcheck, source, lambda: [finding])
        monkeypatch.setattr(memcheck, "PENDING_ADVISORY",
                            memcheck.PROJ_DIR / ".claude" / ".pending_advisory.test")
        if gate is None:
            monkeypatch.delenv("MEMORY_GATE", raising=False)
        else:
            monkeypatch.setenv("MEMORY_GATE", gate)
        monkeypatch.setattr(sys, "argv", ["check_memory.py"])
        try:
            memcheck.main()
        finally:
            memcheck.PENDING_ADVISORY.unlink(missing_ok=True)
        return json.loads(capsys.readouterr().out)

    def test_stale_stamp_blocks(self, memcheck, monkeypatch, capsys):
        out = self._run_main(memcheck, monkeypatch, capsys, "日付の直し忘れ")
        assert out.get("decision") == "block"
        assert "日付の直し忘れ" in out["reason"]

    def test_escape_hatch_keeps_it_as_advisory(self, memcheck, monkeypatch, capsys):
        out = self._run_main(memcheck, monkeypatch, capsys, "日付の直し忘れ",
                             gate="advisory")
        assert "decision" not in out
        assert "日付の直し忘れ" in out["systemMessage"]

    def test_format_finding_blocks(self, memcheck, monkeypatch, capsys):
        """書式の外れ（check 19・I-146）も同じく Stop を止める。"""
        out = self._run_main(memcheck, monkeypatch, capsys, "ステージの行の型の外れ",
                             source="check_roadmap_format_real")
        assert out.get("decision") == "block"
        assert "ステージの行の型の外れ" in out["reason"]

    @pytest.mark.parametrize("source", ["check_dashboard_rules_real",
                                        "check_inventory_real",
                                        "check_renumber_real",
                                        "check_decided_capabilities_real"])
    def test_roadmap_self_contradictions_block(self, memcheck, monkeypatch, capsys, source):
        """check 22〜24（I-157）と check 29（I-244）も Stop を止める。"""
        out = self._run_main(memcheck, monkeypatch, capsys, "自己矛盾", source=source)
        assert out.get("decision") == "block"

    def test_unfinished_capability_is_only_advisory(self, memcheck, monkeypatch, capsys):
        """check 29 の「未実装なのに錨が見つかる」は作っている途中なので止めない。"""
        out = self._run_main(memcheck, monkeypatch, capsys, "作っている途中",
                             source="check_decided_capabilities_advice_real")
        assert "decision" not in out and "作っている途中" in out["systemMessage"]

    # ── I-254: 止めるのは「この会話がこの番で動かしたもの」だけ ─────────────
    class _FakeScope:
        def __init__(self, mine):
            self._mine = set(mine)

        def mine(self, key):
            return key in self._mine

        def others(self, key):
            return set() if key in self._mine else {"0ther-session"}

        def mine_matching(self, keys, pattern):
            return False

    def _run_scoped(self, memcheck, monkeypatch, capsys, mine, untriaged=(),
                    source=None, finding="外れ"):
        import types
        monkeypatch.setattr(memcheck, "_current_version", lambda: "3.3b1")
        for name in dir(memcheck):
            if name.startswith("check_") and callable(getattr(memcheck, name)):
                monkeypatch.setattr(memcheck, name, lambda *a, **k: [])
        monkeypatch.setattr(memcheck, "check_untriaged_paths", lambda: list(untriaged))
        if source:
            monkeypatch.setattr(memcheck, source, lambda: [finding])
        recorded = []
        fake = types.SimpleNamespace(
            load=lambda *a, **k: self._FakeScope(mine),
            record=lambda *a, **k: recorded.append(k.get("passed")))
        monkeypatch.setattr(memcheck, "_turn_scope_mod", lambda: fake)
        monkeypatch.setattr(memcheck, "_hook_input", lambda: {"session_id": "s1"})
        monkeypatch.setattr(memcheck, "_watched_keys", lambda: set())
        monkeypatch.setattr(memcheck, "PENDING_ADVISORY",
                            memcheck.PROJ_DIR / ".claude" / ".pending_advisory.test")
        monkeypatch.delenv("MEMORY_GATE", raising=False)
        monkeypatch.setattr(sys, "argv", ["check_memory.py"])
        try:
            memcheck.main()
        finally:
            memcheck.PENDING_ADVISORY.unlink(missing_ok=True)
        out = capsys.readouterr().out
        return (json.loads(out) if out.strip() else {}), recorded

    def test_only_own_untriaged_paths_block(self, memcheck, monkeypatch, capsys):
        out, recorded = self._run_scoped(memcheck, monkeypatch, capsys, mine={"own.py"},
                                         untriaged=["own.py", "webui/exports.py"])
        assert out.get("decision") == "block"
        stop_part, advice_part = out["reason"].split("[メモリの検査 — 助言]")
        assert "own.py" in stop_part and "webui/exports.py" not in stop_part
        assert "webui/exports.py" in advice_part     # 黙って消さない
        assert recorded == []            # 止めた番は控えを進めない

    def test_other_sessions_paths_go_to_advice(self, memcheck, monkeypatch, capsys):
        out, recorded = self._run_scoped(memcheck, monkeypatch, capsys, mine=set(),
                                         untriaged=["webui/exports.py"])
        assert "decision" not in out
        assert "webui/exports.py" in out["systemMessage"] and "I-254" in out["systemMessage"]
        assert recorded == [True]        # 通した番は控えを今へ進める

    def test_roadmap_length_blocks_only_if_this_turn_moved_it(self, memcheck, monkeypatch,
                                                              capsys):
        """伸びている途中のロードマップ（別の会話）では止めない・自分で動かしたら止める。"""
        theirs, _ = self._run_scoped(memcheck, monkeypatch, capsys, mine=set(),
                                     source="check_roadmap_format_real", finding="60039 字")
        assert "decision" not in theirs and "60039 字" in theirs["systemMessage"]
        mine, _ = self._run_scoped(memcheck, monkeypatch, capsys,
                                   mine={"~mem/project_roadmap.md"},
                                   source="check_roadmap_format_real", finding="60039 字")
        assert mine.get("decision") == "block" and "60039 字" in mine["reason"]

    def test_stale_stamp_is_scoped_per_file(self, memcheck, monkeypatch, capsys):
        out, _ = self._run_scoped(memcheck, monkeypatch, capsys,
                                  mine={"~mem/feedback_writing.md"},
                                  source="check_updated_stamps",
                                  finding="project_roadmap.md の「最終更新 …」が古い")
        assert "decision" not in out

    def test_stale_trigger_is_only_advisory(self, memcheck, monkeypatch, capsys):
        """check 25 は言い回しの揺れで取りこぼすので止めない。"""
        monkeypatch.setattr(memcheck, "_current_version", lambda: "3.3b1")
        for name in dir(memcheck):
            if name.startswith("check_") and callable(getattr(memcheck, name)):
                monkeypatch.setattr(memcheck, name, lambda *a, **k: [])
        monkeypatch.setattr(memcheck, "check_stale_triggers_real", lambda v: ["古い引き金"])
        monkeypatch.setattr(memcheck, "PENDING_ADVISORY",
                            memcheck.PROJ_DIR / ".claude" / ".pending_advisory.test")
        monkeypatch.delenv("MEMORY_GATE", raising=False)
        monkeypatch.setattr(sys, "argv", ["check_memory.py"])
        try:
            memcheck.main()
        finally:
            memcheck.PENDING_ADVISORY.unlink(missing_ok=True)
        out = json.loads(capsys.readouterr().out)
        assert "decision" not in out and "古い引き金" in out["systemMessage"]


# ============================================================
# 存在しないモジュール参照（check 6）— I-072
# ============================================================
class TestStaleModuleRefs:
    """**除外が「場所」に依存していた**ことで死んだ検査を、宣言へ寄せ直した回。

    元の実装は「リポジトリを歩いて見つかった `.py` は実在」とし、docstring は
    除外理由に `map_widget.py`（tkintermapview）を名指ししていた。**venv が
    リポジトリの外へ出た**（`RADIOSIM_PYTHON`＝2.6a1／旧 `.venv` の削除＝2.7a1）
    ことでライブラリが視野から消え、**毎セッション同じ 2 行を報告し続けた**。

    ⚠️ ここで守るのは 2 つで、**片方だけでは意味がない**:
      ① ライブラリの名前で鳴らない（＝直したこと）
      ② **自分のモジュールの drift ではまだ鳴る**（＝検出力を捨てていないこと）
    ①だけを検証すると「全部黙らせる」変異が緑で通る（壊れ方①）。
    """

    def _memo(self, tmp_path, body: str):
        (tmp_path / "project_x.md").write_text(body, encoding="utf-8")

    def _run(self, memcheck, tmp_path, monkeypatch):
        monkeypatch.setattr(memcheck, "MEM_DIR", tmp_path)
        return memcheck.check_stale_module_refs()

    def test_library_module_outside_the_repo_is_not_flagged(
        self, memcheck, tmp_path, monkeypatch
    ):
        """宣言された venv に在るライブラリのモジュールでは鳴らない（I-072 の本題）。"""
        if not os.environ.get("RADIOSIM_PYTHON"):
            pytest.skip("RADIOSIM_PYTHON 未宣言＝この環境ではライブラリを解決しない")
        # 例は宣言（requirements.txt）にある部品から取る＝撤去した部品（旧例の
        # tkintermapview の `map_widget.py`）は venv から外したので在らない（I-284）
        self._memo(tmp_path, "- `pyplot.py` の描画の後始末に注意\n")
        assert self._run(memcheck, tmp_path, monkeypatch) == []

    def test_a_module_that_exists_nowhere_is_still_flagged(
        self, memcheck, tmp_path, monkeypatch
    ):
        """**検出力を捨てていない**＝リポジトリにも venv にも無い名前は鳴る。"""
        self._memo(tmp_path, "- `infrastructure.py` が設定と DEM を抱えている\n")
        found = self._run(memcheck, tmp_path, monkeypatch)
        assert any("infrastructure.py" in f for f in found)

    def test_repo_module_is_not_flagged(self, memcheck, tmp_path, monkeypatch):
        """リポジトリに在る名前は従来どおり鳴らない（venv を見に行く前に解決する）。"""
        self._memo(tmp_path, "- `map_window.py` は単一インスタンス\n")
        assert self._run(memcheck, tmp_path, monkeypatch) == []

    def test_undeclared_interpreter_falls_back_to_repo_only(
        self, memcheck, tmp_path, monkeypatch
    ):
        """`RADIOSIM_PYTHON` 未設定なら従来の挙動（CI・新規 clone を壊さない）。

        ⚠️ **推測しない**＝ここで PATH の python を拾うと、別環境のライブラリ名で
        「実在する」ことになり、このプロジェクトに無い名前まで免除されてしまう。
        """
        monkeypatch.delenv("RADIOSIM_PYTHON", raising=False)
        assert memcheck._declared_venv_py_basenames() == set()
        self._memo(tmp_path, "- `map_widget.py` の話\n")
        found = self._run(memcheck, tmp_path, monkeypatch)
        assert any("map_widget.py" in f for f in found)

    def test_real_memory_is_clean(self, memcheck):
        """実メモリで鳴らないこと（②毎回鳴るの回帰ガード＝この項目の出発点）。"""
        if not os.environ.get("RADIOSIM_PYTHON"):
            pytest.skip("RADIOSIM_PYTHON 未宣言＝この環境ではライブラリを解決しない")
        assert memcheck.check_stale_module_refs() == []


class TestModulesParkedOnAnotherBranch:
    """**視野がチェックアウト 1 つぶんしかない**ことで、並行開発中に毎回鳴った回。

    付加アプリ（Field）を feature ブランチに置いたまま本体を `main` で進めると、
    メモリが名指しする `apps/field/*.py` は作業ツリーのどこにも無い。歩く先が
    1 チェックアウトなので、**drift ではないものが毎セッション 4 件報告された**
    （実測＝`main` で `pytest` が 1 本だけ赤）。これは壊れ方②「毎回鳴る」で、
    読み飛ばす習慣に入ると本物の drift も一緒に見えなくなる。

    ⚠️ ここも 2 つを対で守る:
      ① **ローカルのブランチ先端に在る名前では鳴らない**（＝直したこと）
      ② **どの先端にも無い名前ではまだ鳴る**（＝検出力を捨てていないこと）
    ①だけなら「全部黙らせる」変異（例＝`--all` で履歴まで見る）が緑で通る。
    消したモジュールは**どの先端にも居ない**ので、先端だけを見るのが境目。
    """

    def _repo(self, tmp_path):
        """作業ツリーに `here.py`、別ブランチの先端にだけ `parked.py` を持つ repo。"""
        repo = tmp_path / "repo"
        repo.mkdir()
        run = lambda *a: subprocess.run(  # noqa: E731
            ["git", *a], cwd=repo, capture_output=True, text=True, check=True
        )
        run("init", "-b", "main")
        run("config", "user.email", "t@example.com")
        run("config", "user.name", "t")
        (repo / "here.py").write_text("", encoding="utf-8")
        run("add", "-A")
        run("commit", "-m", "base")
        run("checkout", "-b", "feature/parked")
        (repo / "parked.py").write_text("", encoding="utf-8")
        run("add", "-A")
        run("commit", "-m", "parked")
        run("checkout", "main")          # parked.py は作業ツリーから消える
        assert not (repo / "parked.py").exists()
        return repo

    def _run(self, memcheck, monkeypatch, repo, mem_dir, body: str):
        mem_dir.mkdir()
        (mem_dir / "project_x.md").write_text(body, encoding="utf-8")
        monkeypatch.setattr(memcheck, "PROJ_DIR", repo)
        monkeypatch.setattr(memcheck, "MEM_DIR", mem_dir)
        return memcheck.check_stale_module_refs()

    def test_helper_sees_the_other_branch_tip(self, memcheck, tmp_path, monkeypatch):
        repo = self._repo(tmp_path)
        monkeypatch.setattr(memcheck, "PROJ_DIR", repo)
        assert "parked.py" in memcheck._other_branch_py_basenames()

    def test_a_module_parked_on_another_branch_is_not_flagged(
        self, memcheck, tmp_path, monkeypatch
    ):
        """①並行開発の本題＝別ブランチに置いたアプリのモジュールで鳴らない。"""
        found = self._run(
            memcheck, monkeypatch, self._repo(tmp_path), tmp_path / "mem",
            "- `parked.py` が測定セッションを持つ\n",
        )
        assert found == []

    def test_a_module_on_no_branch_tip_is_still_flagged(
        self, memcheck, tmp_path, monkeypatch
    ):
        """②検出力＝どの先端にも無い名前は従来どおり鳴る。"""
        found = self._run(
            memcheck, monkeypatch, self._repo(tmp_path), tmp_path / "mem",
            "- `infrastructure.py` が設定と DEM を抱えている\n",
        )
        assert any("infrastructure.py" in f for f in found)

    def test_git_failure_falls_back_to_the_repo_walk(
        self, memcheck, tmp_path, monkeypatch
    ):
        """git が使えない環境（新規 clone 前・CI の一部）で例外にしない。

        ⚠️ 黙って *全部実在* にもしない＝空集合を返して従来の挙動へ戻す。
        """
        not_a_repo = tmp_path / "bare"
        not_a_repo.mkdir()
        monkeypatch.setattr(memcheck, "PROJ_DIR", not_a_repo)
        assert memcheck._other_branch_py_basenames() == set()

    # ── check 29（決定済みの機能の錨）も同じ視野（2026-10-24 の再発）──────
    _CANON = [
        "| 決定済みの機能 | 状態 | 錨 |",
        "|---|---|---|",
        "| 測る | 実装済み | `{glob}` に `{token}` |",
    ]

    def _capabilities(self, memcheck, monkeypatch, repo, glob, token):
        monkeypatch.setattr(memcheck, "PROJ_DIR", repo)
        lines = [ln.format(glob=glob, token=token) for ln in self._CANON]
        return memcheck.check_decided_capabilities(
            lines, {}, {}, repo, elsewhere=memcheck._anchor_on_branch_tip)[0]

    def test_an_anchor_parked_on_another_branch_is_not_flagged(
        self, memcheck, tmp_path, monkeypatch
    ):
        """①`main` を開いていても、Field のブランチの先端に在る錨では止めない。"""
        repo = self._repo(tmp_path)
        # 字句は中身で探す＝先端の parked.py に書いた字句で確かめる
        run = lambda *a: subprocess.run(  # noqa: E731
            ["git", *a], cwd=repo, capture_output=True, text=True, check=True
        )
        run("checkout", "feature/parked")
        (repo / "parked.py").write_text("def measure(): pass\n", encoding="utf-8")
        run("commit", "-am", "anchor")
        run("checkout", "main")
        assert self._capabilities(memcheck, monkeypatch, repo, "*.py", "def measure(") == []

    def test_an_anchor_on_no_branch_tip_is_still_flagged(
        self, memcheck, tmp_path, monkeypatch
    ):
        """②検出力＝どの先端にも無い錨は従来どおり止める。"""
        found = self._capabilities(
            memcheck, monkeypatch, self._repo(tmp_path), "*.py", "def vanished(")
        assert len(found) == 1 and "def vanished(" in found[0]


# ============================================================
# turn_scope.py ＝ 番の初めの控えと、別の会話の書き込みの帰属（I-254）
# ============================================================
_TURN_SCOPE_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "turn_scope.py"))


@pytest.fixture
def turnscope():
    if not os.path.exists(_TURN_SCOPE_PATH):
        pytest.skip("turn_scope.py は git-ignore（CI には存在しない）")
    spec = importlib.util.spec_from_file_location("_turn_scope", _TURN_SCOPE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestTurnScope:
    def _setup(self, tmp_path):
        proj, mem, tr = tmp_path / "proj", tmp_path / "mem", tmp_path / "tr"
        for d in (proj, mem, tr):
            d.mkdir()
        return proj, mem, tr, tmp_path / "state.json"

    def _transcript(self, tr, session, path, ts):
        entry = {"type": "assistant", "timestamp": ts, "sessionId": session,
                 "message": {"content": [{"type": "tool_use", "name": "Edit",
                                          "input": {"file_path": str(path)}}]}}
        with (tr / f"{session}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def _now(self, offset=0.0):
        import datetime
        t = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=offset)
        return t.isoformat().replace("+00:00", "Z")

    def test_moved_new_and_untouched(self, turnscope, tmp_path):
        proj, mem, tr, state = self._setup(tmp_path)
        (proj / "old.py").write_text("a")
        (mem / "project_roadmap.md").write_text("r")
        keys = {"old.py", "~mem/project_roadmap.md"}
        assert turnscope.record("s", keys, mem, passed=False, state=state, proj_dir=proj)
        (proj / "new.py").write_text("n")
        (mem / "project_roadmap.md").write_text("r2")
        sc = turnscope.load("s", str(tr / "s.jsonl"), mem, state=state, proj_dir=proj)
        assert sc is not None
        assert sc.mine("new.py") and sc.mine("~mem/project_roadmap.md")
        assert not sc.moved("old.py")

    def test_only_another_session_wrote_it(self, turnscope, tmp_path):
        proj, mem, tr, state = self._setup(tmp_path)
        turnscope.record("s", set(), mem, passed=False, state=state, proj_dir=proj)
        (proj / "webui").mkdir()
        target = proj / "webui" / "exports.py"
        target.write_text("x")
        self._transcript(tr, "relay", target, self._now(+1))
        sc = turnscope.load("s", str(tr / "s.jsonl"), mem, state=state, proj_dir=proj)
        assert sc.moved("webui/exports.py") and not sc.mine("webui/exports.py")
        assert sc.others("webui/exports.py") == {"relay"}
        # この会話も書いた → 自分の分
        self._transcript(tr, "s", target, self._now(+1))
        sc = turnscope.load("s", str(tr / "s.jsonl"), mem, state=state, proj_dir=proj)
        assert sc.mine("webui/exports.py")

    def test_a_transcript_too_long_to_reach_the_turn_start_attributes_nothing(
            self, turnscope, tmp_path):
        """I-274＝末尾 4 MiB が番の初めまで届かなければ、自分の書き込みが範囲外かもしれない
        ＝別の会話の記録だけが見えても自分の分として止める。"""
        proj, mem, tr, state = self._setup(tmp_path)
        turnscope.record("s", set(), mem, passed=False, state=state, proj_dir=proj)
        target = proj / "a.py"
        target.write_text("x")
        self._transcript(tr, "s", target, self._now(+1))      # 自分の書き込み（この後ろに 5 MiB）
        filler = json.dumps({"type": "user", "timestamp": self._now(+2), "sessionId": "s",
                             "message": {"content": "x" * 1000}}) + "\n"
        with (tr / "s.jsonl").open("a", encoding="utf-8") as f:
            f.write(filler * (5 * 1024))
        self._transcript(tr, "relay", target, self._now(+3))
        sc = turnscope.load("s", str(tr / "s.jsonl"), mem, state=state, proj_dir=proj)
        assert sc.mine("a.py") and sc.others("a.py") == set()

    def test_writes_before_the_turn_are_not_attributed(self, turnscope, tmp_path):
        proj, mem, tr, state = self._setup(tmp_path)
        target = proj / "a.py"
        self._transcript(tr, "relay", target, self._now(-3600))
        turnscope.record("s", set(), mem, passed=False, state=state, proj_dir=proj)
        target.write_text("x")
        sc = turnscope.load("s", str(tr / "s.jsonl"), mem, state=state, proj_dir=proj)
        assert sc.mine("a.py")

    def test_baseline_is_kept_after_a_turn_that_did_not_pass(self, turnscope, tmp_path):
        """止まった・中断された番の書きかけを、次の番の初めで帳消しにしない。"""
        proj, mem, tr, state = self._setup(tmp_path)
        turnscope.record("s", set(), mem, passed=False, state=state, proj_dir=proj)
        (proj / "half.py").write_text("x")
        assert not turnscope.record("s", {"half.py"}, mem, passed=False, state=state,
                                    proj_dir=proj)
        sc = turnscope.load("s", None, mem, state=state, proj_dir=proj)
        assert sc.mine("half.py")
        # 通した後の番の初めは今を起点にする
        turnscope.record("s", {"half.py"}, mem, passed=True, state=state, proj_dir=proj)
        assert turnscope.record("s", {"half.py"}, mem, passed=False, state=state,
                                proj_dir=proj)
        sc = turnscope.load("s", None, mem, state=state, proj_dir=proj)
        assert not sc.mine("half.py")

    def test_no_baseline_means_full_check(self, turnscope, tmp_path):
        proj, mem, tr, state = self._setup(tmp_path)
        assert turnscope.load("s", None, mem, state=state, proj_dir=proj) is None
        assert turnscope.load("", None, mem, state=state, proj_dir=proj) is None


# ============================================================
# check_memory.py check 13 ＝ 台帳の版割り ⇔ ロードマップの在庫（I-085）
# ============================================================
# 「割り振りを決める」と「在庫へ積む」は**別の手**なので、後者だけ落ちても
# どちらのファイルを読んでも矛盾が見えない。実際に 1 日で 2 件落ちた
# （I-078＝8/10 確定→積み忘れ／I-084＝8/12 確定→同じ日の棚卸しで再発）。


class TestVersionInventorySync:
    """台帳で版を確定した未対応が、ロードマップの在庫にも現れること。"""

    _LEDGER = [
        "## 💡 改善案",
        "### ★ I-100: 何かの改善",
        "- ★ **状態**: 未着手（**✅ 2.8 確定＝2026-08-12 ユーザー決定**）",
        "### ★ I-101: 別の改善",
        "- ★ **状態**: 未着手（**✅ 3.0 確定**）",
        "## ✅ 確認済み・対応済み（アーカイブ）",
        "### ★ I-102: 済んだ改善",
        "- ★ **状態**: **済**（`2.8a1`・`abc1234`）",
    ]
    _ROADMAP = ["## 🔜 2.8 — 受け皿", "1. **I-100 何かの改善**", "## 🔜 3.0 — 出力契約"]

    def test_an_assigned_item_missing_from_the_inventory_is_flagged(self, memcheck):
        """在庫に積み忘れた項目が鳴ること（この項目の出発点そのもの）。"""
        roadmap = ["## 🔜 2.8 — 受け皿", "1. 何も積んでいない", "## 🔜 3.0"]
        found = memcheck.check_ledger_matches_inventory(self._LEDGER, roadmap, "2.8")
        assert found and "I-100" in found[0]

    def test_an_item_present_in_the_inventory_is_silent(self, memcheck):
        """積んであれば鳴らないこと（②毎回鳴るを避ける）。"""
        assert memcheck.check_ledger_matches_inventory(
            self._LEDGER, self._ROADMAP, "2.8") == []

    def test_other_versions_are_not_demanded(self, memcheck):
        """別の版に割り振った項目を、この版の在庫に要求しないこと。"""
        assert "I-101" not in "".join(
            memcheck.check_ledger_matches_inventory(self._LEDGER, self._ROADMAP, "2.8"))

    def test_done_items_are_not_demanded(self, memcheck):
        """済んだ項目は在庫に無くてよい（積む義務があるのは未対応だけ）。"""
        assert "I-102" not in "".join(
            memcheck.check_ledger_matches_inventory(self._LEDGER, self._ROADMAP, "2.8"))

    def test_the_reverse_direction_is_not_checked(self, memcheck):
        """⛔ **逆向き（在庫にあり台帳に無い）は鳴らさないこと。**

        在庫には ID を持たない項目が正当に居る（`B-061 の残留リスク`・
        `表示言語の利用者拡張`）。両方向にすると毎回鳴る網になる。
        """
        roadmap = self._ROADMAP + ["2. **B-061 の残留リスク**", "3. **I-999 台帳に無い**"]
        assert memcheck.check_ledger_matches_inventory(self._LEDGER, roadmap, "2.8") == []

    def test_a_version_named_only_to_rule_it_out_is_not_demanded(self, memcheck):
        """🔴 **リリースを止めた実データ**をそのまま固定する（2026-08-24・I-111）。

        I-109 の行き先は 3.1 で、状態欄には「**⚠️ `2.9` には入れない**」と
        *入れない理由*が書いてあった。旧実装はこれを「2.9 と確定した」と読み、
        **2.9 の在庫の欠け**として正式リリース工程の Tier-0 を止めた。
        ⇒ そのとき緑にした手は**台帳の日本語を削ること**だった（応急を 2 回）。

        ⚠️ この検査は**在庫セクションが存在する**状態で書く＝セクションが無いと
        `inventory_ids_for_version` が `None` を返して**丸ごと黙る**ので、
        通っても何も言っていないことになる（*一度も落ちないゲート*）。
        """
        ledger = [
            "## 💡 改善案",
            "### ★ I-109: 追加言語のキー一覧が配布版の手元に無い",
            "- ★ **状態**: 未着手（**✅ 3.1 確定＝ユーザー決定**＝配布のコアと一致する。"
            "⚠️ **`2.9` には入れない**＝新しい約束が 1 つ増えるので `+0.1` の器ではない）",
        ]
        roadmap = ["## 🔜 2.9 — 直せるようにする版", "1. **I-098 地図で直せる**",
                   "## 🔜 3.1 — 配布"]
        assert memcheck.check_ledger_matches_inventory(ledger, roadmap, "2.9") == [], \
            "行き先でない版の在庫に積めと要求している（I-111 の再発）"
        # ⚠️ 対で見る＝**本当の行き先では鳴る**こと（上だけだと「常に黙る」で緑になる）
        found = memcheck.check_ledger_matches_inventory(ledger, roadmap, "3.1")
        assert found and "I-109" in found[0], "行き先の在庫の欠けを見逃している"

    def test_version_token_matching_has_boundaries(self, memcheck):
        """`2.8` が `12.8` や `2.85` に当たらないこと（版の取り違え）。"""
        assert memcheck._names_version("2.8a1 で直す", "2.8")
        assert not memcheck._names_version("12.8 の話", "2.8")
        assert not memcheck._names_version("2.85 の話", "2.8")

    def test_missing_inventory_section_is_silent(self, memcheck):
        """その版のセクションがまだ無いなら黙ること（版を切る前に鳴らさない）。"""
        assert memcheck.check_ledger_matches_inventory(self._LEDGER, ["## 🔜 3.0"], "2.8") == []

    def test_real_data_is_clean(self, memcheck):
        """実データで鳴らないこと（②毎回鳴るの回帰ガード）。"""
        assert memcheck.check_version_inventory() == []

    def test_ids_next_to_japanese_are_seen(self, memcheck):
        """🔴 **在庫の ID が日本語に直に接していても拾うこと**（B-078 と同型）。

        `\\b` で境界を取っていたころは `クラスI-100` が見えず、**積んであるのに
        「積み忘れ」と鳴った**。実データのロードマップで 19 件が不可視だった。
        """
        roadmap = ["## 🔜 2.8 — 受け皿", "1. クラスI-100を直す", "## 🔜 3.0"]
        assert memcheck.check_ledger_matches_inventory(
            self._LEDGER, roadmap, "2.8") == []


# ============================================================
# check_memory.py check 16 ＝ 状態欄と対応欄の食い違い（I-016）
# ============================================================


class TestStateContradictsResponse:
    """「状態＝未着手」なのに対応欄が実施を語る項目を鳴らす。

    出発点は I-016＝作業は `2.7a2` で終わっていたのに状態欄が「未着手」のまま残り、
    **棚卸しが済んだ仕事に版を割り振った**（人も機械も古い方を信じた）。
    ⚠️ check 13 では捕まらない＝あちらは状態欄を*正*として在庫と突き合わせるので、
    状態欄そのものが古いときは静かになる。
    """

    def _item(self, state: str, resp: str) -> list[str]:
        return ["## 💡 改善案", "### ★ I-100: 何かの改善",
                f"- ★ **状態**: {state}", f"- **対応**: {resp}"]

    def test_the_original_defect_is_caught(self, memcheck):
        """I-016 の実際の形（未着手なのに版とコミットが書いてある）。"""
        found = memcheck.check_state_contradicts_response(
            self._item("未着手（**✅ 2.8 確定**）", "**2.7a2 / `d2a256c`（2026-08-08）**"))
        assert found and "I-100" in found[0]

    def test_a_plain_open_item_is_silent(self, memcheck):
        """まだ手を付けていない項目では鳴らないこと（②毎回鳴る）。"""
        assert memcheck.check_state_contradicts_response(
            self._item("未着手（**✅ 2.8 確定**）", "未")) == []

    def test_a_destination_version_is_not_evidence(self, memcheck):
        """⛔ 「対応: 未（3.0）」は**行き先**であって実施記録ではない。

        絞らないと実データで B-071・I-077 が鳴る（＝毎回鳴る網になる）。
        """
        assert memcheck.check_state_contradicts_response(
            self._item("未着手", "未（3.0）")) == []

    def test_in_progress_items_may_carry_a_record(self, memcheck):
        """「対応中」は部分実施の記録を持ってよい（B-025 が実例）。"""
        assert memcheck.check_state_contradicts_response(
            self._item("対応中（一部のみ）", "`2.7a2` で①だけ実施")) == []

    def test_archived_items_are_not_checked(self, memcheck):
        """アーカイブセクションは「済＋実施記録」が普通の形なので対象外。"""
        lines = ["## ✅ 確認済み・対応済み（アーカイブ）", "### ★ I-102: 済んだ改善",
                 "- ★ **状態**: 未着手", "- **対応**: `2.7a2` / `abc1234`"]
        assert memcheck.check_state_contradicts_response(lines) == []

    def test_real_data_is_clean(self, memcheck):
        """実データで鳴らないこと（I-016 を直したので 0 件）。"""
        assert memcheck.check_ledger_state_consistency() == []


# ============================================================
# check_memory.py check 21 ＝ ステージの完了マーク ⇔ 台帳の状態（I-143）
# ============================================================
# 2026-09-10・I-143 は ISSUES.md では「済」になったのに、ロードマップの
# `ステージ1` 行には完了マークが付かないまま残った＝手順は進んだのにロードマップが
# 追従しなかった。check 13・16 のどちらも見ていない向き（台帳の状態は正しく
# 「済」だった＝矛盾はロードマップの側にだけある）。


class TestStageMarksSync:
    """ステージの行が参照する課題が全部「済」なら、行にも完了マークを要求する。"""

    _DONE_ISSUE = ["## ✅ 確認済み・対応済み（アーカイブ）",
                   "### ★ I-143: 何かの改善", "- ★ **状態**: **済**（`3.3a1` / `3f8acdf`）"]
    _OPEN_ISSUE = ["## 💡 改善案", "### ★ I-140: 別の改善", "- ★ **状態**: 未着手"]

    def test_a_done_issue_without_a_completion_mark_is_flagged(self, memcheck):
        """I-143 の実際の形（ステージの行に完了マークが無いまま「済」が確定）。"""
        states = memcheck.issue_states_by_id(self._DONE_ISSUE)
        roadmap = ["## 🔜 3.3 — 版", "- **ステージ1（帳票・a1 の枠）**＝[[I-143]]（台帳 9 列）。"]
        found = memcheck.check_roadmap_stage_marks_stale(roadmap, states, "3.3")
        assert found and "I-143" in found[0]

    def test_a_completion_mark_silences_it(self, memcheck):
        """完了マーク（行の先頭の ✅）が付いていれば鳴らないこと（②毎回鳴るを避ける）。"""
        states = memcheck.issue_states_by_id(self._DONE_ISSUE)
        roadmap = ["## 🔜 3.3 — 版",
                   "- ✅ **ステージ1（帳票・a1 の枠）**（2026-09-10）＝[[I-143]]。"]
        assert memcheck.check_roadmap_stage_marks_stale(roadmap, states, "3.3") == []

    def test_an_in_progress_mark_is_flagged(self, memcheck):
        """先頭が 🚧 のままなら鳴る（I-146＝旧実装は先頭に記号がある行を拾っていなかった）。"""
        states = memcheck.issue_states_by_id(self._DONE_ISSUE)
        roadmap = ["## 🔜 3.3 — 版",
                   "- 🚧 **ステージ1（帳票・a1 の枠）**（2026-09-10〜）＝[[I-143]]。"]
        found = memcheck.check_roadmap_stage_marks_stale(roadmap, states, "3.3")
        assert found and "I-143" in found[0]

    def test_the_word_zumi_in_the_body_is_not_a_mark(self, memcheck):
        """本文の「済」は完了マークではない（I-146＝ステージの本文は「確認済み」等を普通に含む）。"""
        states = memcheck.issue_states_by_id(self._DONE_ISSUE)
        roadmap = ["## 🔜 3.3 — 版",
                   "- 🚧 **ステージ1（帳票）**（2026-09-10〜）＝[[I-143]]。実測は確認済み。"]
        assert memcheck.check_roadmap_stage_marks_stale(roadmap, states, "3.3")

    def test_a_still_open_issue_is_not_demanded(self, memcheck):
        """参照する課題がまだ未着手/対応中なら、完了マークは要らない（①一度も鳴らないを避けつつ）。"""
        states = memcheck.issue_states_by_id(self._OPEN_ISSUE)
        roadmap = ["## 🔜 3.3 — 版", "- **ステージ5（配布摩擦）**＝[[I-140]] の調査。"]
        assert memcheck.check_roadmap_stage_marks_stale(roadmap, states, "3.3") == []

    def test_a_partially_done_stage_is_not_demanded(self, memcheck):
        """一部だけ済んだステージは対象外（実データに実例あり＝3.1 ステージ2）。"""
        states = memcheck.issue_states_by_id(
            self._DONE_ISSUE + ["### ★ I-140: 別の改善", "- ★ **状態**: 対応中"])
        roadmap = ["## 🔜 3.3 — 版", "- **ステージ9（混在）**＝I-143 は済、I-140 はコード済。"]
        assert memcheck.check_roadmap_stage_marks_stale(roadmap, states, "3.3") == []

    def test_other_versions_are_not_demanded(self, memcheck):
        """別の版のセクションにあるステージは対象外。"""
        states = memcheck.issue_states_by_id(self._DONE_ISSUE)
        roadmap = ["## 🔜 3.0 — 版", "- **ステージ1（帳票）**＝[[I-143]]。", "## 🔜 3.3 — 版"]
        assert memcheck.check_roadmap_stage_marks_stale(roadmap, states, "3.3") == []

    def test_real_data_is_clean(self, memcheck):
        """実データで鳴らないこと（今回の抜けを直したので 0 件）。"""
        assert memcheck.check_stage_sync() == []


# ============================================================
# check_memory.py check 26 ＝ ステージの完了マーク ⇔ 台帳の状態（逆方向・I-176）
# ============================================================
# check 21（TestStageMarksSync）は「台帳が済なのにロードマップの ✅ が付いて
# いない」片方向だけを見る。2026-09-24・3.6 のステージ1〜5 で逆方向が実際に
# 起きた＝ロードマップは ✅（済）と書いているのに、参照する B-248・I-171・
# I-172・I-174 の ISSUES.md 状態欄が「対応中」のまま据え置かれていた。


class TestStageMarksAheadOfLedger:
    """ステージの行が ✅ なのに、参照する課題の状態欄がまだ閉じていない形を検出する。"""

    _OPEN_ISSUE = ["### ★ B-248: 何かの不具合", "- ★ **状態**: 対応中（行き先＝3.6）"]
    _CLOSED_ISSUE_WITH_MARKS = [
        "### ★ B-248: 何かの不具合",
        "- ★ **状態**: ✅ **対応済み**（`3.6a1` / `d1a423f`）",
    ]

    def test_a_done_stage_referencing_an_open_issue_is_flagged(self, memcheck):
        """I-176 の実際の形（ステージ行は ✅ だが、参照先の状態欄が対応中のまま）。"""
        states = memcheck.issue_states_by_id(self._OPEN_ISSUE)
        roadmap = ["## 🔜 3.6 — 版",
                   "- ✅ **ステージ1（帳票）**（2026-09-24・`d1a423f`）＝[[B-248]]。"]
        found = memcheck.check_stage_marks_ahead_of_ledger(roadmap, states, "3.6")
        assert found and "B-248" in found[0]

    def test_a_closed_issue_silences_it(self, memcheck):
        """状態欄が「✅ **対応済み**」（記号・強調付き）なら鳴らない（①誤検知を避ける）。"""
        states = memcheck.issue_states_by_id(self._CLOSED_ISSUE_WITH_MARKS)
        roadmap = ["## 🔜 3.6 — 版",
                   "- ✅ **ステージ1（帳票）**（2026-09-24・`d1a423f`）＝[[B-248]]。"]
        assert memcheck.check_stage_marks_ahead_of_ledger(roadmap, states, "3.6") == []

    def test_a_not_yet_done_stage_is_not_checked(self, memcheck):
        """ステージ行の先頭が ✅ でなければ、そもそも突き合わせの対象外。"""
        states = memcheck.issue_states_by_id(self._OPEN_ISSUE)
        roadmap = ["## 🔜 3.6 — 版",
                   "- 🚧 **ステージ1（帳票）**（2026-09-24〜）＝[[B-248]]。"]
        assert memcheck.check_stage_marks_ahead_of_ledger(roadmap, states, "3.6") == []

    def test_an_unknown_issue_id_is_skipped(self, memcheck):
        """台帳に見当たらない ID（アーカイブ側で読めなかった等）は突き合わせようがないので無視。"""
        states: dict[str, str] = {}
        roadmap = ["## 🔜 3.6 — 版",
                   "- ✅ **ステージ1（帳票）**（2026-09-24）＝[[B-248]]。"]
        assert memcheck.check_stage_marks_ahead_of_ledger(roadmap, states, "3.6") == []

    def test_other_versions_are_not_checked(self, memcheck):
        """別の版のセクションにあるステージは対象外。"""
        states = memcheck.issue_states_by_id(self._OPEN_ISSUE)
        roadmap = ["## 🔜 3.0 — 版",
                   "- ✅ **ステージ1（帳票）**（2026-09-24）＝[[B-248]]。",
                   "## 🔜 3.6 — 版"]
        assert memcheck.check_stage_marks_ahead_of_ledger(roadmap, states, "3.6") == []

    def test_a_decision_mark_naming_an_open_issue_is_not_checked(self, memcheck):
        """O-005＝判断点・宿題の `- ✅` は「決めた」の印＝開いた課題を挙げても鳴らない
        （4.0 の判断点 14 件を誤検知して a1 の宣言が止まった実例）。"""
        states = memcheck.issue_states_by_id(self._OPEN_ISSUE)
        roadmap = ["## 🔜 3.6 — 版",
                   "- ✅ ① REVIEW の範囲＝全組み合わせで動かす（[[B-248]]）",
                   "- ✅ **REVIEW の範囲**＝材料＝[[B-248]]"]
        assert memcheck.check_stage_marks_ahead_of_ledger(roadmap, states, "3.6") == []

    def test_a_pending_stage_line_is_not_checked(self, memcheck):
        """O-005＝ステージの行でも ⬜ なら突き合わせない（`_is_stage_line()` と完了の印の両方が要る）。"""
        states = memcheck.issue_states_by_id(self._OPEN_ISSUE)
        roadmap = ["## 🔜 3.6 — 版",
                   "- ⬜ **ステージ1（x）**＝[[B-248]]"]
        assert memcheck.check_stage_marks_ahead_of_ledger(roadmap, states, "3.6") == []

    def test_real_data_is_clean(self, memcheck):
        """実データで鳴らないこと（B-248・I-171・I-172・I-174 を対応済みへ書き換えたので 0 件）。"""
        assert memcheck.check_stage_ahead_real() == []


# ============================================================
# check_memory.py check 27 ＝ 台帳の未対応状態 ⇔ 実際のコミット履歴（I-176）
# ============================================================
# check 26 はロードマップの ✅ ステージ行が挙げる ID だけを見るので、ステージの
# 番号付き手順に載らない相乗りの小物（I-171・I-172・I-174 のように、そもそも
# ロードマップの ✅ ステージ行に ID が出てこない課題）は素通りする。こちらは
# コミットの件名（`fix: …（B-248）` の慣習）に ID が載っているのに、ISSUES.md
# の状態欄がまだ閉じていない形を、ロードマップの構造に頼らずに見る。


class TestLedgerLagsCommits:
    """コミットの件名に載った ID の状態欄が、まだ閉じていない形を検出する。"""

    def test_a_commit_citing_an_open_issue_is_flagged(self, memcheck):
        """I-176 の実際の形（コミットは入ったが、台帳の状態欄を書き換え忘れる）。"""
        states = {"B-248": "対応中（行き先＝3.6）"}
        commits = [("d1a423f", "fix: 帳票の経路地図を…に従わせる（B-248）")]
        found = memcheck.check_ledger_lags_commits(states, commits)
        assert found and "B-248" in found[0] and "d1a423f" in found[0]

    def test_a_closed_issue_is_not_flagged(self, memcheck):
        """状態欄が既に閉じていれば、同じコミットがあっても鳴らない。"""
        states = {"B-248": "✅ **対応済み**（`3.6a1` / `d1a423f`）"}
        commits = [("d1a423f", "fix: 帳票の経路地図を…に従わせる（B-248）")]
        assert memcheck.check_ledger_lags_commits(states, commits) == []

    def test_an_open_issue_whose_state_cites_the_commit_is_not_flagged(self, memcheck):
        """一部の作業だけのコミット（B-306 の案内だけの `99a0a47`）を状態欄が挙げていれば鳴らない。"""
        states = {"B-306": "未着手（行き先＝`3.8`。`3.7` は案内だけ＝`99a0a47`）"}
        commits = [("99a0a47", "docs: … CHANGELOG に案内する（B-306）")]
        assert memcheck.check_ledger_lags_commits(states, commits) == []

    def test_an_open_issue_citing_a_different_commit_is_still_flagged(self, memcheck):
        """状態欄が別のコミットを挙げているだけなら、新しいコミットは鳴る。"""
        states = {"B-306": "未着手（`3.7` は案内だけ＝`1234567`）"}
        commits = [("99a0a47", "docs: … CHANGELOG に案内する（B-306）")]
        found = memcheck.check_ledger_lags_commits(states, commits)
        assert found and "99a0a47" in found[0]

    def test_multiple_ids_in_one_commit_subject_are_all_checked(self, memcheck):
        """1 コミットの件名に複数 ID（`・`区切り）が載る形（I-171・I-172 の相乗り）。"""
        states = {"I-171": "対応中", "I-172": "対応中"}
        commits = [("75fd2f7", "chore: 直下の捨てログを掃除する（I-171・I-172）")]
        found = memcheck.check_ledger_lags_commits(states, commits)
        assert len(found) == 2
        ids_mentioned = {"I-171" if "I-171" in f else "I-172" for f in found}
        assert ids_mentioned == {"I-171", "I-172"}

    def test_no_matching_commit_is_not_flagged(self, memcheck):
        """コミットの件名がその ID を名指ししていなければ、未対応のままでも鳴らない。"""
        states = {"B-248": "対応中"}
        commits = [("abc1234", "fix: 関係ない不具合を直す（B-999）")]
        assert memcheck.check_ledger_lags_commits(states, commits) == []

    def test_an_unrelated_state_word_is_not_mistaken_for_closed(self, memcheck):
        """「保留」「未着手」は _is_closed_state の対象外＝閉じていない扱いのまま鳴る。"""
        states = {"B-248": "保留（再現待ち）"}
        commits = [("d1a423f", "fix: 帳票の経路地図を…に従わせる（B-248）")]
        found = memcheck.check_ledger_lags_commits(states, commits)
        assert found and "B-248" in found[0]

    def test_a_commit_older_than_the_issue_is_not_flagged(self, memcheck):
        """起票より前のコミットは番号の衝突（B-297＝`72ca0f7` の I-176 と、翌日起票の I-176）。"""
        states = {"I-176": "未着手"}
        commits = [("72ca0f7", "test: check 26・27 にテストを足す（I-176）", "2026-09-24")]
        found_dates = {"I-176": "2026-09-25"}
        assert memcheck.check_ledger_lags_commits(states, commits, found_dates) == []

    def test_a_commit_on_or_after_the_found_date_is_still_flagged(self, memcheck):
        """発見日の当日以降のコミットは、これまでどおり鳴る（日付の判定は取りこぼしの側へ倒さない）。"""
        states = {"B-248": "対応中"}
        commits = [("d1a423f", "fix: 帳票の経路地図を…に従わせる（B-248）", "2026-09-20")]
        found_dates = {"B-248": "2026-09-20"}
        found = memcheck.check_ledger_lags_commits(states, commits, found_dates)
        assert found and "B-248" in found[0]

    def test_found_dates_are_read_from_the_ledger(self, memcheck):
        lines = [
            "### ★ B-296: 件名",
            "- ★ **状態**: 未着手",
            "- **発見日・出所**: 2026-09-25（ユーザーの RC1 動作確認）",
            "### ★ I-176: 件名",
            "- **提案日・出所**: 2026-09-25（ユーザーの修正案 3 件の 1 件目）",
        ]
        assert memcheck.issue_found_dates_by_id(lines) == {
            "B-296": "2026-09-25", "I-176": "2026-09-25"}

    def test_git_log_is_decoded_as_utf8(self, memcheck, monkeypatch):
        """B-297＝既定のロケール（cp932）で読むと件名の日本語で落ち、コミット 0 件＝黙って素通りした。"""
        seen: dict = {}

        def fake_run(args, **kwargs):
            seen.update(kwargs)
            return subprocess.CompletedProcess(args, 0, "abc1234\t2026-09-25\tfix: 直す（B-296）\n", "")

        monkeypatch.setattr(memcheck.subprocess, "run", fake_run)
        assert memcheck._commit_subjects() == [("abc1234", "fix: 直す（B-296）", "2026-09-25")]
        assert seen.get("encoding") == "utf-8"

    def test_real_commits_are_actually_read(self, memcheck):
        """実データの検査が空の履歴で素通りしていないこと（B-297 の再発止め）。"""
        assert len(memcheck._commit_subjects()) > 0

    def test_real_data_is_clean(self, memcheck):
        """実データで鳴らないこと（B-248・I-171・I-172・I-174 を対応済みへ書き換えたので 0 件）。"""
        assert memcheck.check_ledger_lags_commits_real() == []


class TestRoadmapFormat:
    """ロードマップの書式（§📐 書き方の規約）の外形を止める（check 19・I-146）。

    ユーザー指摘「追記の度に書き方が変わり、非効率です」＝統一の直前は、段の
    「完了」の書き方が 4 通り・文中の ✅ が 124 行・版の見出しの型が 3 通りだった。
    """

    def _fmt(self, memcheck, *lines):
        return memcheck.check_roadmap_format(list(lines))

    # ── ✅ の位置 ──
    def test_a_mid_sentence_check_mark_is_flagged(self, memcheck):
        found = self._fmt(memcheck, "- **ステージ3（評価）**＝規約を読んだ。✅ **ユーザーの目視 OK**。")
        assert any("先頭にだけ" in f for f in found)

    def test_a_check_mark_inside_the_bold_is_flagged(self, memcheck):
        """`**✅ …**`＝記号が太字の中に入った形（旧アーカイブに多かった）。"""
        assert self._fmt(memcheck, "- **✅ 実機β検証**（2026-07-21）＝全項目 OK。")

    def test_a_leading_check_mark_passes(self, memcheck):
        assert self._fmt(memcheck,
                         "- ✅ **署名**（2026-09-11）＝比較表を作り直した。",
                         "  - ✅ **子の出来事**（2026-09-12）＝済んだ。",
                         "1. ✅ **番号付き**（2026-09-10）＝本文。",
                         "> - ✅ **引用の中の箇条**＝本文。") == []

    # ── ✅ 以外の状態記号・継ぎ足しで育った行（2026-09-26 に踏んだ穴）──
    @pytest.mark.parametrize("mark", ["🚧", "🔜", "⬜", "🔁"])
    def test_every_state_mark_mid_sentence_is_flagged(self, memcheck, mark):
        """実例＝工程4c の行へ「。🚧 **round134**＝…」と書き足されて通っていた。"""
        found = self._fmt(memcheck, f"  - ✅ **工程4c**＝直した。{mark} **round134**＝3 件。")
        assert any(mark in f and "先頭にだけ" in f for f in found)

    @pytest.mark.parametrize("mark", ["🚧", "🔜", "⬜", "🔁"])
    def test_every_state_mark_mid_heading_is_flagged(self, memcheck, mark):
        assert any(mark in f for f in self._fmt(memcheck, f"### 📋 記録（{mark} 途中）"))

    def test_every_leading_state_mark_passes(self, memcheck):
        assert self._fmt(memcheck, *[f"  - {m} **項目**＝本文。"
                                     for m in ("✅", "🚧", "🔜", "⬜", "🔁")]) == []

    def test_the_stray_mark_finding_tells_how_to_split(self, memcheck):
        """止めた文言が「語で書く」だけだと、記号を「（済）」へ置き換えて通す（実際にやった）。"""
        found = self._fmt(memcheck, "- ✅ **a**＝本文。🚧 **b**＝本文。")
        assert any("子の箇条" in f for f in found)

    def test_an_item_grown_past_the_limit_is_flagged(self, memcheck):
        """記号を語へ置き換えた書き足しは①をすり抜ける＝行の長さで止める。"""
        grown = "  - ✅ **工程4c**＝" + "直した。**工程5・6（済）**＝公開した。" * 60
        assert len(grown) > memcheck._FMT_MAX_ITEM_LEN
        found = self._fmt(memcheck, grown)
        assert any("上限" in f and "子の箇条" in f for f in found)

    def test_an_item_at_the_limit_passes(self, memcheck):
        item = "- ✅ **項目**＝"
        item += "あ" * (memcheck._FMT_MAX_ITEM_LEN - len(item))
        assert self._fmt(memcheck, item) == []

    def test_a_long_non_item_paragraph_is_not_measured(self, memcheck):
        """⑥が見るのは箇条だけ（段落・引用の地の文は型の外）。"""
        assert self._fmt(memcheck, "地の文。" * 400) == []

    def test_tables_inline_code_and_fences_are_not_prose(self, memcheck):
        assert self._fmt(memcheck,
                         "| 3.2 | ✅ リリース済 | — |",
                         "例＝× `→ ✅ **3.3 に入れる**`",
                         "```", "文中 ✅ でもコード塊の中は見ない", "```") == []

    # ── 🆕 ──
    def test_new_badge_is_flagged(self, memcheck):
        assert any("🆕" in f for f in self._fmt(memcheck, "- 🆕 **何かを足す**（2026-09-12）"))

    # ── 見出し ──
    def test_bold_in_a_heading_is_flagged(self, memcheck):
        assert any("太字" in f for f in self._fmt(memcheck, "### ⬜ 3.4 — 感度（**モデル無変更**）"))

    def test_an_unknown_heading_icon_is_flagged(self, memcheck):
        assert any("🔨" in f for f in self._fmt(memcheck, "### 🔨 着手前の判断点"))

    def test_known_icons_and_plain_headings_pass(self, memcheck):
        assert self._fmt(memcheck,
                         "### 🧭 3.3 の作業順（2026-09-10 確定）",
                         "### 🗳 判断点", "### 📋 記録", "### 🚫 やらないこと",
                         "### 決着ログ", "## 現在地（最終更新: 2026-09-12）",
                         "## 🛰 関連プロダクト", "## 🚧 3.x — 哲学「製品成熟」") == []

    # ── 版の H2 見出し ──
    def test_the_old_version_heading_is_flagged(self, memcheck):
        """統一前の実例（テーマが括弧の後ろ・経過が見出しの中）。"""
        found = self._fmt(memcheck, "## ✅ 3.2（リリース済み 2026-09-10＝tag `3.2` ／ "
                                    "着手 2026-09-05）— テーマ「サポート性と自己申告」")
        assert any("版の見出し" in f for f in found)

    def test_a_released_heading_needs_the_release_date(self, memcheck):
        found = self._fmt(memcheck, "## ✅ 3.2 — サポート性と自己申告")
        assert any("リリース" in f for f in found)

    def test_the_new_version_headings_pass(self, memcheck):
        assert self._fmt(memcheck,
                         "## ✅ 3.2 — サポート性と自己申告（2026-09-10 リリース）",
                         "## 🚧 3.3 — 経路と依存の耐性",
                         "## 🔜 3.4 — 実測突合せ＋感度") == []

    # ── ステージの行 ──
    def test_the_old_stage_forms_are_flagged(self, memcheck):
        """統一前に並んでいた 4 通りの書き方（どれも実データにあった）。"""
        for old in ("- **ステージ0（版の頭）＝✅ 完了（2026-09-10）**＝宣言。",
                    "- ✅ **ステージ6（a→b の版区切り整合）完了（2026-09-11）**＝1 巡。",
                    "- **ステージ1（本丸）＝実装・検証済み（2026-09-03）・コミット済み（`d34d755`）**＝移設。",
                    "- **ステージ4（防火扉②＝DEM ソース）**＝分割→宣言ファイル。"):
            assert any("ステージの行" in f for f in self._fmt(memcheck, old)), old

    def test_the_broken_stage_forms_are_flagged(self, memcheck):
        """O-005＝check 21・26 が見ない崩れた 3 形（太字なし・数字の前の空白・`*` の箇条）は 19 が赤にする。"""
        for broken in ("- ✅ ステージ1（x）＝[[I-235]]",
                       "- ✅ **ステージ 3（x）**（2026-10-24）＝本文。",
                       "* ✅ **ステージ1（x）**（2026-10-24）＝本文。"):
            assert any("ステージの行" in f for f in self._fmt(memcheck, broken)), broken

    def test_a_decision_mentioning_a_stage_is_not_a_stage_line(self, memcheck):
        """判断点の文中の「ステージ0」は当たらない（O-005 で広げた判定の誤検知の見張り）。"""
        assert not any("ステージの行" in f for f in self._fmt(
            memcheck, "- ✅ ⑫ オープンコアの分割をステージ0 からステージ8 へ＝本文。"))

    def test_the_new_stage_form_passes(self, memcheck):
        assert self._fmt(memcheck,
                         "- ✅ **ステージ1（帳票・a1 の枠）**（2026-09-10・`3f8acdf`）＝[[I-143]]。",
                         "- 🚧 **ステージ11（RC1）**（2026-09-12〜）＝配布まで済み。",
                         "- ⬜ **ステージ12（正式）**＝未着手。") == []

    # ── 子孫込みの大きさ・入れ子・全体（⑦〜⑨・2026-10-23 に踏んだ穴）──
    def test_an_item_grown_through_its_children_is_flagged(self, memcheck):
        """実例＝Field の作業順 2 は子の箇条 1 本ずつは 1000 字未満のまま、子孫込みで 3 万字に育った。"""
        kids = [f"   - ✅ **出来事 {i}**（2026-10-18）＝" + "あ" * 40 for i in range(80)]
        assert all(len(k) < memcheck._FMT_MAX_ITEM_LEN for k in kids)
        found = self._fmt(memcheck, "2. ✅ **920 MHz への作り直し**＝本文。", *kids)
        assert any("子孫込み" in f and "ledger.py fold" in f for f in found)

    def test_an_item_tree_at_the_limit_passes(self, memcheck):
        head = "- ✅ **項目**＝本文。"
        kids = ["  - 子＝" + "あ" * 900] * 3
        last = "  - 子＝" + "あ" * (memcheck._FMT_MAX_TREE_LEN - len(head)
                                    - sum(map(len, kids)) - len("  - 子＝"))
        assert len(head) + sum(map(len, kids)) + len(last) == memcheck._FMT_MAX_TREE_LEN
        assert self._fmt(memcheck, head, *kids, last) == []
        assert self._fmt(memcheck, head, *kids, last + "あ")

    def test_a_blank_line_or_continuation_does_not_hide_children(self, memcheck):
        found = self._fmt(memcheck, "- ✅ **項目**＝本文。", "",
                          "  - 子＝" + "あ" * 900, "    続きの行" + "い" * 900, "",
                          "  - 子＝" + "う" * 900, "  - 子＝" + "え" * 900)
        assert any("子孫込み" in f for f in found)

    def test_a_paragraph_ends_the_tree(self, memcheck):
        """字下げの無い地の文は項目の外＝項目の字数に数えない（⑥も段落は見ない）。"""
        assert self._fmt(memcheck, "- ✅ **項目**＝本文。", "地の文。" * 900,
                         "- ⬜ **次の項目**＝本文。") == []

    def test_great_grandchildren_are_flagged(self, memcheck):
        found = self._fmt(memcheck, "- a", "  - b", "    - c", "      - d")
        assert any("入れ子が 3 段" in f for f in found)

    def test_depth_counts_levels_not_indent_width(self, memcheck):
        """`10. ` の子は 4 字下げ＝字下げの幅を割ると 1 段多く数えてしまう。"""
        assert self._fmt(memcheck, "10. 🚧 **基板とケース**＝本文。",
                         "    - 🚧 設計項目④＝本文。", "      - ⬜ 未決＝本文。",
                         "    - 子に戻る", "- 次の項目") == []

    def test_the_whole_file_is_capped(self, memcheck):
        """項目を分けて⑦を逃れても、全体で止まる。"""
        items = [f"- ⬜ **項目 {i}**＝" + "あ" * 900 for i in range(70)]
        found = self._fmt(memcheck, *items)
        assert not any("子孫込み" in f for f in found)
        assert any("全体が" in f for f in found)

    def test_fold_copies_the_tree_verbatim_into_the_archive(self, memcheck):
        main = ["### 🧭 Field の作業順（2026-09-27 確定）", "", "1. ✅ **組み立て**＝本文。",
                "   - 子＝出来事。", "", "     - 孫＝出来事。", "2. ⬜ **次**＝本文。"]
        archive = ["# 履歴", "", "## 🗄 済んだ版", "", "本文。", ""]
        out = memcheck.fold_roadmap_item(main, archive, 3, "2026-10-23")
        assert out[:5] == archive[:5]
        h2 = out.index(memcheck.FOLD_H2)
        h3 = out.index("### 📋 🧭 Field の作業順（2026-09-27 確定） ／ 組み立て（2026-10-23 に畳んだ）")
        assert h2 < h3 and out[h3 + 2:h3 + 6] == main[2:6]
        assert "次" not in "".join(out[h3:])
        # 2 回目は同じ H2 の末尾（次の H2 の前）へ足す
        out2 = memcheck.fold_roadmap_item(main, out + ["## 📋 その後の節", "本文。"], 7, "2026-10-24")
        assert out2.count(memcheck.FOLD_H2) == 1
        assert out2.index("### 📋 🧭 Field の作業順（2026-09-27 確定） ／ 次（2026-10-24 に畳んだ）") \
            < out2.index("## 📋 その後の節")

    def test_fold_rejects_a_line_that_is_not_an_item_head(self, memcheck):
        with pytest.raises(ValueError):
            memcheck.fold_roadmap_item(["### 見出し", "- a", "  - b"], [], 3, "2026-10-23")

    def test_findings_are_capped(self, memcheck):
        found = self._fmt(memcheck, *["- 🆕 **x**"] * 40)
        assert len(found) == memcheck._FMT_MAX_FINDINGS + 2     # 見出し行＋「ほか N 件」
        assert "ほか" in found[-1]

    def test_real_roadmap_is_clean(self, memcheck):
        assert memcheck.check_roadmap_format_real() == []


class TestDashboardRules:
    """現在地表の様式 ⑤ の機械で見られる条（check 22・I-157）。

    2026-09-16、3.4 を正式にした回で 3.3 の行を消し忘れ、リリース済みが 2 行
    並んだ（ユーザー指摘）。様式は「最新版だけ」と書いてあったが検査が無かった。
    """

    @staticmethod
    def _section(*lines):
        return list(enumerate(lines, start=18))

    def test_two_released_rows_are_flagged(self, memcheck):
        """実際に起きた形。"""
        found = memcheck.check_dashboard_rules(self._section(
            "| 版 | 状態 | 次の一手 |", "|----|------|----|",
            "| 3.3 | ✅ リリース済 | — |", "| 3.4 | ✅ リリース済 | — |",
            "| 3.5 | 🔜 次の版 | ステージ0 |"))
        assert any("2 行" in f and "3.3" in f for f in found)

    def test_the_current_shape_passes(self, memcheck):
        assert memcheck.check_dashboard_rules(self._section(
            "> 表の書き方は ⑤。版区切りの記録は版のセクションへ。",
            "| 版 | 状態 | 次の一手 |", "|----|------|----|",
            "| 3.4 | ✅ リリース済 | — |", "| 3.5 | 🔜 次の版 | ステージ0 |",
            "| 較正 | ⬜ **判断点**（番号未定） | 実測が 1 回回ったら |")) == []

    def test_a_released_row_keeps_no_next_step(self, memcheck):
        found = memcheck.check_dashboard_rules(self._section(
            "| 3.4 | ✅ リリース済 | RC3 から昇格 |"))
        assert any("`—` だけ" in f for f in found)

    def test_state_cell_carries_only_mark_and_word(self, memcheck):
        """2.8 の欄が「ベータ（`2.8b1`・2026-08-13）＝予定作業 23 件…」に育った形。"""
        found = memcheck.check_dashboard_rules(self._section(
            "| 2.8 | 🚧 ベータ（`2.8b1`・2026-08-13）＝23 件 | RC1 |"))
        assert any("日付" in f and "タグ" in f and "件数" in f for f in found)

    def test_latest_is_never_written(self, memcheck):
        found = memcheck.check_dashboard_rules(self._section(
            "| 2.4 | ✅ リリース済 | `--latest` |"))
        assert any("--latest" in f for f in found)

    def test_boundary_records_stay_out_of_the_section(self, memcheck):
        found = memcheck.check_dashboard_rules(self._section(
            "### ✅ a→b の版区切り整合（2026-08-13）",
            "- 2.7b1 の版区切り整合を 1 巡した"))
        assert len(found) == 2

    def test_real_roadmap_is_clean(self, memcheck):
        assert memcheck.check_dashboard_rules_real() == []


class TestInventoryMatchesLedger:
    """受け皿の在庫 ⇔ ISSUES.md の状態欄（check 23・I-157）。

    2026-09-16、受け皿を 3.5 として切ったのに一覧が「受け皿の規約」に残り、
    「受け皿に 6 件」と読めた（ユーザー指摘「版割り済みがなぜ残っているのですか？」）。
    逆向き（決めたのに積み忘れ）は 2026-08-12 の I-078 で起きている。
    """

    ROADMAP = [
        "## 🔜 3.5 — ソースの拡張",
        "### 📋 3.5 の中身（受け皿から切った項目）",
        "- [[I-151]]＝文言",
        "### 📋 受け皿の規約（2026-08-01 新設）",
        "- [[I-200]]＝積んだ項目",
        "## 🛰 関連プロダクト",
        "- [[I-151]]＝セクションの外は在庫ではない",
    ]

    def test_ids_are_read_only_inside_the_inventory(self, memcheck):
        assert [i for _, i in memcheck.inventory_ids(self.ROADMAP)] == ["I-200"]

    def test_a_restored_h2_inventory_is_read(self, memcheck):
        lines = ["## 🧺 次のマイナー（番号未定）", "- [[B-300]]＝x", "## ❓ 未決"]
        assert [i for _, i in memcheck.inventory_ids(lines)] == ["B-300"]

    def test_a_cut_item_left_in_the_inventory_is_flagged(self, memcheck):
        """実際に起きた形＝台帳は行き先＝`3.5` なのに受け皿に居る。"""
        found = memcheck.check_inventory_vs_ledger(
            self.ROADMAP, {"I-200": "未着手（行き先＝`3.5`〔受け皿を切った〕）"})
        assert any("版割り済み" in f and "I-200" in f for f in found)

    def test_a_done_item_left_in_the_inventory_is_flagged(self, memcheck):
        found = memcheck.check_inventory_vs_ledger(
            self.ROADMAP, {"I-200": "**済**（`3.5a1`）"})
        assert any("済" in f and "I-200" in f for f in found)

    def test_plus_point_one_is_not_a_version(self, memcheck):
        """「行き先＝`+0.1`」は版割りではない（0.1 を版番号と読まない）。"""
        assert memcheck.check_inventory_vs_ledger(
            self.ROADMAP, {"I-200": "未着手（行き先＝`+0.1`＝受け皿）"}) == []

    def test_an_item_bound_for_the_inventory_but_missing_is_flagged(self, memcheck):
        """I-078 の形＝割り振りは決めたが積む手が落ちた。"""
        found = memcheck.check_inventory_vs_ledger(self.ROADMAP, {
            "I-200": "未着手（受け皿）",
            "I-201": "未着手（+0.1＝受け皿へ）",
            "I-202": "未着手（行き先＝`3.5`〔受け皿を切った〕）",
            "I-203": "**済**（受け皿から 2.8 で消化）",
            "I-204": "対応中（2026-09-16 に受け皿を切った版で扱う）",
        })
        assert len(found) == 1 and "I-201" in found[0]

    def test_real_data_is_clean(self, memcheck):
        assert memcheck.check_inventory_real() == []


class TestInventoryH2IsPermanent:
    """受け皿の H2 は常設（check 28）。

    2026-09-26、受け皿を 3.7 として切るときに H2 ごと改名し、
    `## 🧺 次のマイナー` が消えた（ユーザー指摘）。同じ手順を 5 回踏んでいた。
    """

    def test_the_renamed_shape_is_flagged(self, memcheck):
        """実際に起きた形＝受け皿の規約が版セクションの H3 に居て、H2 が無い。"""
        found = memcheck.check_inventory_h2([
            "## 🚧 3.7 — 版をまたぐ案内",
            "### 📋 受け皿の規約",
            "## 🗄 アーカイブ",
        ])
        assert len(found) == 1 and "無い" in found[0]

    def test_one_h2_above_the_archive_is_clean(self, memcheck):
        assert memcheck.check_inventory_h2([
            "## 🚧 3.7 — 版をまたぐ案内",
            "## 🧺 次のマイナー（番号未定）",
            "## 🗄 アーカイブ",
        ]) == []

    def test_an_h2_only_below_the_archive_does_not_count(self, memcheck):
        found = memcheck.check_inventory_h2([
            "## 🗄 アーカイブ",
            "## 🧺 次のマイナー（番号未定）",
        ])
        assert len(found) == 1 and "無い" in found[0]

    def test_two_h2s_are_flagged(self, memcheck):
        found = memcheck.check_inventory_h2([
            "## 🧺 次のマイナー（番号未定）",
            "## 🧺 次のマイナー（番号未定）",
        ])
        assert len(found) == 1 and "2 つ" in found[0]

    def test_real_roadmap_is_clean(self, memcheck):
        assert memcheck.check_inventory_h2_real() == []


class TestDecidedCapabilities:
    """正典が「決定済み」とした機能がコードから消えたら止める（check 29・I-244）。

    2026-10-18、`18d3515` で Field の 2.4 GHz の経路を丸ごと消した。正典 §4 は
    「2.4 GHz も積む・後から対照として足す」と決めていたが、ファームにはテストが
    無く、消えても何も落ちなかった（ユーザーの質問で気づいた）。
    """

    HEADER = ["| 決定済みの機能 | 状態 | 錨 |", "|---|---|---|"]
    OPEN = {"I-243": "未着手（版割り未決）"}
    SOURCES = {"I-243": "「2.4 GHz を足すのは決定事項です、時期は未定でOKです。」"}

    @pytest.fixture
    def root(self, tmp_path):
        (tmp_path / "fw").mkdir()
        (tmp_path / "fw" / "radio.c").write_text("e220_send(frame, n);\n", encoding="utf-8")
        return tmp_path

    def _run(self, memcheck, root, *rows, states=None, sources=None):
        return memcheck.check_decided_capabilities(
            self.HEADER + list(rows),
            self.OPEN if states is None else states,
            self.SOURCES if sources is None else sources,
            root)

    def test_an_implemented_capability_deleted_from_the_code_is_flagged(self, memcheck, root):
        """① 実際に起きた形＝`実装済み` の錨がコードから消えた。"""
        block, _ = self._run(memcheck, root,
                             "| 2.4 GHz | 実装済み | `fw/*.c` に `esp_wifi_80211_tx(` |")
        assert len(block) == 1 and "esp_wifi_80211_tx(" in block[0]

    def test_a_glob_matching_no_file_is_flagged(self, memcheck, root):
        block, _ = self._run(memcheck, root, "| 920 MHz | 実装済み | `gone/*.c` に `e220_send(` |")
        assert len(block) == 1

    def test_an_implemented_capability_in_the_code_passes(self, memcheck, root):
        assert self._run(memcheck, root,
                         "| 920 MHz | 実装済み | `fw/*.c` に `e220_send(` |") == ([], [])

    @pytest.mark.parametrize("states, sources, word", [
        ({}, {}, "台帳に無い"),
        ({"I-243": "**済**（`abc1234`）"}, SOURCES, "閉じている"),
        (OPEN, {"I-243": "**原文なし**（Claude が設計で発見）"}, "原文なし"),
    ])
    def test_an_undecided_or_closed_id_is_flagged(self, memcheck, root, states, sources, word):
        """② 未実装の行は、開いていてユーザーの言葉を持つ台帳の項目に結ぶ。"""
        block, _ = self._run(memcheck, root, "| 2.4 GHz | 未実装 [[I-243]] | — |",
                             states=states, sources=sources)
        assert len(block) == 1 and word in block[0]

    def test_an_unimplemented_capability_found_in_the_code_is_advice_only(self, memcheck, root):
        """作っている途中で止めると、出来上がる前に `実装済み` へ書き換えさせる（壊れ方③）。"""
        block, advice = self._run(memcheck, root,
                                  "| 920 MHz | 未実装 [[I-243]] | `fw/*.c` に `e220_send(` |")
        assert block == [] and len(advice) == 1

    def test_a_missing_or_empty_table_is_flagged(self, memcheck, root):
        """③ 表ごと消すと緑になる形を塞ぐ（実証31）。"""
        assert len(memcheck.check_decided_capabilities(["# 正典"], {}, {}, root)[0]) == 1
        assert len(memcheck.check_decided_capabilities(self.HEADER, {}, {}, root)[0]) == 1

    @pytest.mark.parametrize("row", [
        "| 2.4 GHz | 予定 | — |",
        "| 2.4 GHz | 未実装 | — |",
        "| 920 MHz | 実装済み | — |",
        "| 920 MHz | 実装済み | fw/radio.c の e220_send |",
        "| 920 MHz | 実装済み |",
    ])
    def test_an_unreadable_row_is_flagged(self, memcheck, root, row):
        assert len(self._run(memcheck, root, row)[0]) == 1

    def test_the_source_column_is_read_per_item(self, memcheck):
        sources = memcheck.issue_sources_by_id([
            "### ★ I-243: 2.4 GHz を戻す",
            "- ★ **原文（出所の言葉のまま・言い換えない）**: 「決定事項です」",
            "### B-352: 机上試験",
            "- ★ **原文（出所の言葉のまま・言い換えない）**: **原文なし**（Claude）",
        ])
        assert sources == {"I-243": "「決定事項です」", "B-352": "**原文なし**（Claude）"}

    def test_real_decided_capabilities_table_is_read(self, memcheck):
        """実データの表を読めている（読めずに緑、を塞ぐ）。"""
        path = memcheck.MEM_DIR / memcheck._CAPABILITY_CANON
        rows = memcheck.capability_rows(path.read_text(encoding="utf-8").splitlines())
        assert rows and any(cells[1] == "実装済み" for _, cells in rows)

    def test_real_decided_capabilities_are_clean(self, memcheck):
        """実データで誤検知 0（止めるものも助言も）。"""
        assert memcheck.check_decided_capabilities_real() == []
        assert memcheck.check_decided_capabilities_advice_real() == []


class TestRenumberLeftovers:
    """改番の表が宣言した旧い意味が現役のセクションに残る（check 24・I-157）。

    2026-09-16、3.5 を「較正」から「ソースの拡張」へ改番した後も、§4.x などが
    「§3.5 の判断点」を旧い意味で参照していた。
    """

    TABLE = [
        "| 新 | 中身 | 旧 | 旧番号のまま残ると誤読する語 |",
        "|---|---|---|---|",
        "| **3.5** | ソースの拡張 | §次のマイナー | — |",
        "| **較正（番号未定）** | ローカル較正 | 3.5 | `較正`・`の判断点`・`側` |",
        "",
    ]

    def _run(self, memcheck, *body, states=None):
        return memcheck.check_renumber_leftovers(
            self.TABLE + list(body), states or {})

    def test_declarations_are_read_from_the_fourth_column(self, memcheck):
        decls, rows = memcheck.renumber_declarations(self.TABLE)
        assert decls == [("3.5", ["較正", "の判断点", "側"])]
        assert rows == {1, 2, 3, 4}

    def test_the_old_meaning_is_flagged(self, memcheck):
        """実際に残っていた形。"""
        found = self._run(memcheck,
                          "1. 処方＝§3.5 の判断点が「4.0 側」と判定したもの",
                          "- 経験係数の較正なら 3.5 側")
        assert len(found) == 2

    def test_the_new_meaning_and_marked_history_pass(self, memcheck):
        assert self._run(memcheck,
                         "- ⬜ **ステージ0（版の頭）**＝`3.5a1` 宣言",
                         "3.5 は判断点の手前ではなく横にある",
                         "＝§較正（当時の 3.5）の判断点が既に",
                         "旧 3.5 側の記述",
                         "⚠️ 他のセクションの「§3.5 の判断点」は、このセクションを指す",
                         "🔁 2026-09-16 に改番＝3.5 の判断点を外した",
                         "13.5 の判断点・3.50 側は別の番号") == []

    def test_archive_and_fences_are_records(self, memcheck):
        assert self._run(memcheck,
                         "```", "3.5 側", "```",
                         "## 🗄 アーカイブ（済んだ版）",
                         "- 採否は 3.5 側で決める") == []

    def test_open_ledger_states_are_checked(self, memcheck):
        found = self._run(memcheck, states={
            "I-151": "未着手（3.5 の判断点で決める）",
            "I-100": "**済**（3.5 の判断点で決めた）",
        })
        assert len(found) == 1 and "I-151" in found[0]

    def test_no_declaration_means_no_check(self, memcheck):
        assert memcheck.check_renumber_leftovers(["§3.5 の判断点"], {}) == []

    def test_real_data_is_clean(self, memcheck):
        assert memcheck.check_renumber_real() == []


class TestStaleTriggers:
    """出し終えた版に結び付いた「〜で決める」（check 25・advisory・I-157）。

    2026-09-16、3.4 を出した後も §4.x が「確定は 3.4 の a→b 前方見直し」のままだった。
    """

    def test_a_trigger_on_a_released_version_is_flagged(self, memcheck):
        found = memcheck.check_stale_triggers(
            ["### ⬜ 4.1 以降（版割り未確定＝確定は 3.4 の a→b 前方見直し）",
             "- 採否は 3.3 の在庫精査で決める"], "3.4")
        assert len(found) == 2

    def test_the_current_and_future_versions_pass(self, memcheck):
        lines = ["- 確定は 3.5 の a→b", "- 4.0 の着手前の在庫精査で決める"]
        assert memcheck.check_stale_triggers(lines, "3.5a1") == []
        assert memcheck.check_stale_triggers(["- 確定は 3.4 の a→b"], "3.4RC2") == []

    def test_a_released_current_version_is_past(self, memcheck):
        assert memcheck.check_stale_triggers(["- 確定は 3.4 の a→b"], "3.4") != []

    def test_archive_and_inline_code_are_ignored(self, memcheck):
        assert memcheck.check_stale_triggers(
            ["例＝`確定は 3.3 の a→b`", "## 🗄 アーカイブ", "- 確定は 3.3 の a→b"],
            "3.4") == []

    def test_real_data_is_clean(self, memcheck):
        assert memcheck.check_stale_triggers_real(memcheck._current_version()) == []


# ============================================================
# check_memory.py check 14/15 ＝ 索引の揮発物（I-086）と正典移動（I-087）
# ============================================================


class TestIndexVolatileValues:
    """索引に「いまの件数」を書かせない（I-086）。

    索引は毎セッション読み込まれるので、古い数字を信じたまま作業を始める入口に
    なる。実際に 2 度 stale 化した（ロードマップ行の在庫数／CodeGraph 行の必須条件）。
    """

    def test_a_live_inventory_count_is_flagged(self, memcheck):
        """実際に stale 化した形（在庫数）が鳴ること。"""
        found = memcheck.check_index_volatile_values(
            ["- [project_roadmap.md](project_roadmap.md) — 在庫 15 件で進行中"])
        assert found and "在庫 15 件" in found[0]

    @pytest.mark.parametrize("line", [
        "- [a.md](a.md) — 版段階は完了で b1・大改修ごとに +1",          # 規則の説明
        "- [b.md](b.md) — 2026-08-01 に 1 セッションで 3 件の実例",      # 凍った history
        "- [c.md](c.md) — 依存 3 件の実測が要る",                        # 要件の数
        "- [d.md](d.md) — 2026-08-12 に決着（2.8 で実施）",             # 日付・版番号
    ])
    def test_frozen_facts_are_not_flagged(self, memcheck, line):
        """⛔ **動かない数は鳴らさないこと。**

        ここを素朴に「件数を禁止」にすると索引 29 行中 8 行が当たり、その中身は
        規則の説明・凍った history・要件の数＝**毎回鳴る網**になる（壊れ方②）。
        """
        assert memcheck.check_index_volatile_values([line]) == []

    def test_non_index_lines_are_ignored(self, memcheck):
        """見出しや注記は対象外（索引の 1 行だけを見る）。"""
        assert memcheck.check_index_volatile_values(["## 未対応 20 件の話"]) == []

    def test_real_index_is_clean(self, memcheck):
        """実データで鳴らないこと（②毎回鳴るの回帰ガード）。"""
        assert memcheck.check_memory_index_volatile() == []


class TestCanonMovedButKept:
    """「正典は Q」と宣言しながら自分が実体を持つのを拾う（I-087）。

    2026-08-12 の実例＝`project_radiosim` が「ここで版スコープを再記述しない」と
    宣言する同じ 1 文で「2.2 リリース済み」「2.3 リリース済み」と再記述していた。
    🔑 危なかったのは古くなることではなく、**列挙が 2.3 で止まっていたこと**。
    """

    _DECL = "⚠️ 版ごとの進捗・現在地は [[project-roadmap]] の表を見る"

    def test_enumeration_alongside_the_pointer_is_flagged(self, memcheck):
        found = memcheck.check_pointer_without_removal(
            "project_radiosim.md", [self._DECL, "- 2.2 リリース済み・2.3 リリース済み"])
        assert found and "project_radiosim.md:2" in found[0]

    def test_a_file_without_the_pointer_is_out_of_scope(self, memcheck):
        """宣言していないファイルは対象外（版を語ってよい場所がある）。"""
        assert memcheck.check_pointer_without_removal(
            "other.md", ["- 2.2 リリース済み"]) == []

    def test_the_incident_record_itself_is_not_flagged(self, memcheck):
        """⛔ **記録・引用ブロック（`>`）を消させないこと。**

        この事故の*記録*そのものが「2.2 リリース済み」を引用している。ここで鳴ると
        ゲートが**記録を壊す**＝壊れ方③（間違ったものを要求する）。実データで 2 件該当。
        """
        assert memcheck.check_pointer_without_removal(
            "project_radiosim.md",
            [self._DECL, "> 昔は「2.2 リリース済み」と書いていた＝それが欠陥だった"],
        ) == []

    def test_real_memory_is_clean(self, memcheck):
        """実データで鳴らないこと（棚卸しの結果＝残存 0 件の回帰ガード）。"""
        assert memcheck.check_canon_moved_but_kept() == []


# ============================================================
# 並列度の畳み方（B-077・2026-08-13 ／ 計測の所在は I-091・2026-08-14 で 1 本化）
# ============================================================
# 🔴 **計測器が構造的に必ず 1.00 を返していた。**
# jsonl は 1 応答を複数行へ分割し、**1 エントリに入る tool_use は最大 1 個**。
# 旧実装は message.id の**最初の行だけ**を採っていたので、
#   - 先頭行はたいてい text だけ ⇒ その応答は丸ごと数から落ち、
#   - 拾えた応答も必ず 1 個ぶんしか見えない
# ⇒ 閾値 1.15 に永遠に届かず、何をしても鳴り続ける網だった（壊れ方②）。
# ⚠️ **この罠は analyze_usage.py も、上の TestRoundtripCounting の docstring も
# 既に知っていた**＝知識は在ったのに再実装で失われた。
#
# 🔁 **2026-08-14（I-091）＝計測の所在が 1 つになったので、ここも付け替えた。**
# `session_budget.py` にあった並列度の網は撤去した（指標が「独立性」を測っておらず、
# 逐次でしかあり得ない局面でも鳴る＝壊れ方③。理由は当該ファイルの註が正典）。
# ⇒ **畳み方を持つ実装は `tools/token-usage/analyze_usage.py` だけになった**ので、
# B-077 の教訓はそちらに掛ける。**「同じ計測が 2 か所」という B-077 の遠因も、
# これで構造的に消えた**（片方だけ正しい、が起こり得ない）。


def _load_analyzer():
    path = os.path.abspath(os.path.join(
        _HOOK_DIR, "..", "tools", "token-usage", "analyze_usage.py"))
    spec = importlib.util.spec_from_file_location("_analyze_usage", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_analyze_usage"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def analyzer():
    return _load_analyzer()


class TestParallelismFolding:
    """並列度が「合算」で数えられていること（B-077）。

    ⚠️ **規範ではなく計測の検査**＝ここが見るのは「数え方が正しいか」だけで、
    「いくつであるべきか」は問わない（閾値は I-091 で撤去した）。
    """

    def _entry(self, mid, tools=(), text=False):
        content = [{"type": "text", "text": "x"}] if text else []
        content += [{"type": "tool_use", "name": n} for n in tools]
        # ⚠️ `usage` が要る＝分析器は usage を持つ応答だけを母数に入れる
        # （＝1 往復として数えられたものだけを並列度の分母にする）。
        return {"type": "assistant",
                "message": {"id": mid, "content": content,
                            "usage": {"cache_read_input_tokens": 1}}}

    def _write(self, tmp_path, entries):
        p = tmp_path / "t.jsonl"
        p.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entries),
                     encoding="utf-8")
        return p

    def _transcript(self, tmp_path, tools_per_response):
        """応答ごとのツール列から、実データと同じ「分割された」jsonl を作る。"""
        entries = []
        for i, tools in enumerate(tools_per_response):
            entries.append(self._entry(f"m{i}", text=True))        # 先頭行＝text だけ
            for t in tools:
                entries.append(self._entry(f"m{i}", tools=(t,)))   # 1 行 1 tool_use
        return self._write(tmp_path, entries)

    def _parallelism(self, analyzer, path):
        """`analyze()` の結果から平均並列度を出す（`report()` と同じ数え方）。"""
        par = analyzer.analyze(pathlib.Path(path))["parallelism"]
        with_tool = sum(v for k, v in par.items() if k)
        n_tools = sum(k * v for k, v in par.items())
        return (n_tools / with_tool if with_tool else 0.0), with_tool

    def test_a_split_response_with_two_tools_counts_as_two(self, analyzer, tmp_path):
        """🔴 **これが旧実装で 1.00 に潰れていた形。**"""
        path = self._transcript(tmp_path, [["Bash", "Read"]] * 15)
        par, n = self._parallelism(analyzer, path)
        assert n == 15 and par == 2.0

    def test_a_response_whose_first_entry_is_text_is_not_dropped(self, analyzer, tmp_path):
        """先頭行が text だけの応答を分母から落とさないこと。

        実データではこれが多数派で、旧実装は 1 セッションあたり 43〜234 応答を
        丸ごと見落としていた。
        """
        path = self._transcript(tmp_path, [["Bash"]] * 15)
        par, n = self._parallelism(analyzer, path)
        assert n == 15 and par == 1.0

    def test_text_only_responses_stay_out_of_the_denominator(self, analyzer, tmp_path):
        """会話だけの応答は数えない（「喋った量」の指標にしない）。"""
        path = self._transcript(tmp_path, [["Bash", "Read"]] * 15 + [[]] * 10)
        par, n = self._parallelism(analyzer, path)
        assert n == 15 and par == 2.0

    def test_the_value_is_not_structurally_pinned_to_one(self, analyzer, tmp_path):
        """⚠️ **まとめ方が変われば数字が動くこと**（旧実装は動かなかった）。

        これが無いと「構造的に必ず 1.00」へ戻ったことに気づけない＝B-077 の本体。
        """
        for sub in ("a", "b"):
            (tmp_path / sub).mkdir(parents=True, exist_ok=True)
        low, _ = self._parallelism(
            analyzer, self._transcript(tmp_path / "a", [["Bash"]] * 15))
        high, _ = self._parallelism(
            analyzer, self._transcript(tmp_path / "b", [["Bash", "Read", "Grep"]] * 15))
        assert low == 1.0 and high == 3.0


# ============================================================
# セッションを区切る助言（トークン効率化の再立案・施策1／2026-08-14）
# ============================================================
# 🔑 **区切りは、効果に実測の裏づけがある唯一の施策**（5 セッション実測）＝
# 立ち上げの下駄 33k・伸び 約 1,260 tok/応答・**後半を新セッションでやり直すと
# 総入力が 56〜62% 減る**。⇒ 100 往復の時点で既に「切ったほうが 5 倍安い」。
#
# 🔴 **ここには 2026-08-14 までテストが 1 本も無かった。** その間、低い側の閾値
# （200/320）は `systemMessage`＝**人間の画面にしか出ない形**で残っており、
# **Claude に最初に届くのは 440**だった——**同じファイルの註が「systemMessage は
# 届かない」と実証しているのに**である。⇒ *知っていることが配線に反映されていない*
# 取りこぼしは、テストが無い面で起きる。


class TestSessionSplitAdvice:
    def _transcript(self, tmp_path, n, ctx=200_000):
        """`n` 往復ぶんの記録（各応答が `ctx` の文脈を持つ）。"""
        p = tmp_path / "t.jsonl"
        p.write_text("\n".join(
            json.dumps({"type": "assistant", "message": {
                "id": f"m{i}", "content": [{"type": "text", "text": "x"}],
                "usage": {"cache_read_input_tokens": ctx}}}, ensure_ascii=False)
            for i in range(n)), encoding="utf-8")
        return p

    def _run(self, budget, monkeypatch, capsys, tmp_path, n, ctx=200_000):
        path = self._transcript(tmp_path, n, ctx)
        monkeypatch.setattr(budget, "_STATE", tmp_path / "state.json")
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
            {"transcript_path": str(path), "session_id": "s1"})))
        try:
            budget.main()          # 早期 return は sys.exit、最後まで来ると普通に返る
        except SystemExit:
            pass
        out = capsys.readouterr().out.strip()
        return json.loads(out) if out else {}

    def test_the_first_threshold_reaches_the_model(
            self, budget, monkeypatch, capsys, tmp_path):
        """**最初の閾値で Claude に届くこと**（`systemMessage` へ戻さない）。

        ⚠️ これが緩むと「発火しているのに誰の行動も変えない」に逆戻りする＝
        2026-08-01 に実証済みの壊れ方。
        """
        first = min(budget._THRESHOLDS)
        assert first <= 250, f"最初の閾値が遅すぎる（{first}）"
        got = self._run(budget, monkeypatch, capsys, tmp_path, first)
        assert got.get("decision") == "block", (
            f"{first} 往復で Claude に届いていない（{got}）"
            "＝人間の画面にだけ出る形に戻っている。"
        )

    def test_every_threshold_reaches_the_model(self, budget):
        """助言の形は 1 つだけ＝**人間向けと Claude 向けに割らない**。"""
        assert budget._THRESHOLDS == budget._BLOCKING_THRESHOLDS
        src = open(_BUDGET_PATH, encoding="utf-8").read()
        # ⚠️ 素の語で見ない＝**撤去の理由を書いた註にも同じ語が出る**（実装中に踏んだ）。
        # 見るのは JSON のキーとして書かれた形だけ。
        assert '"systemMessage"' not in src.split("def main")[1], (
            "main に systemMessage の枝が戻っている（Claude に届かない）"
        )

    def test_the_advice_states_the_marginal_cost(
            self, budget, monkeypatch, capsys, tmp_path):
        """**限界費用を実数で言うこと**＝往復数だけでは高いかどうか分からない。

        ⚠️ ここで出すのは**事実**（いまの 1 往復が何トークンか）であって、
        「まとめよ」のような*行動の要求*ではない（I-091 で撤去した網との違い）。
        """
        got = self._run(budget, monkeypatch, capsys, tmp_path,
                        min(budget._THRESHOLDS), ctx=200_000)
        reason = got.get("reason", "")
        assert "200,000" in reason, f"いまの 1 往復の費用が出ていない: {reason}"
        assert f"{budget._FRESH_CONTEXT:,}" in reason, "比較対象（立ち上げ）が無い"
        ratio = 200_000 / budget._FRESH_CONTEXT
        assert f"{ratio:.1f} 倍" in reason, f"何倍高いかが出ていない: {reason}"

    def test_the_same_threshold_is_not_repeated(
            self, budget, monkeypatch, capsys, tmp_path):
        """同じ閾値で二度言わないこと（毎回鳴る網にしない＝壊れ方②）。"""
        first = min(budget._THRESHOLDS)
        assert self._run(budget, monkeypatch, capsys, tmp_path, first)
        path = self._transcript(tmp_path, first)
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
            {"transcript_path": str(path), "session_id": "s1"})))
        with pytest.raises(SystemExit):
            budget.main()
        assert capsys.readouterr().out.strip() == "", "同じ閾値で二度言っている"

    def test_latest_context_is_the_last_response(self, budget, tmp_path):
        """限界費用は**最後の応答**の文脈（平均でも合計でもない）。"""
        p = tmp_path / "t.jsonl"
        p.write_text("\n".join(
            json.dumps({"type": "assistant", "message": {
                "id": f"m{i}", "content": [],
                "usage": {"cache_read_input_tokens": c}}})
            for i, c in enumerate((10_000, 50_000, 123_456))), encoding="utf-8")
        assert budget.latest_context(p) == 123_456


# ============================================================
# 区切りの助言を「費用」でも鳴らす（I-105・2026-08-18）
# ============================================================
# 🔴 **このフックは自分で書いた判断材料で発火していなかった。**
# `latest_context()` の註は「**区切るべきかの唯一の判断材料は 1 往復がいくらか**」と
# 言うのに、**発火条件は往復数だけ**だった＝文脈が速く伸びる回では、高くなっている
# のに一度も鳴らない。実例（発見した回そのもの）＝**83 往復で 1 往復 170k＝5.1 倍**、
# 伸び 1,635 tok/応答（目安 1,260 より 30% 速い）。最初の閾値 200 往復に届くころには
# 約 360k＝**11 倍**で、**一番高い時間帯を丸ごと素通り**していた。
#
# 🔑 **I-103 と同じクラス**＝*決め手でない量を条件にしていた*。⇒ 費用の梯子を対で置く。


class TestMarginalCostTrigger:
    """費用の梯子（`_COST_MULTIPLES`）＝往復数が少なくても高ければ鳴る。"""

    def _run(self, budget, monkeypatch, capsys, tmp_path, n, ctx):
        return TestSessionSplitAdvice()._run(
            budget, monkeypatch, capsys, tmp_path, n, ctx)

    def test_an_expensive_short_session_fires(
            self, budget, monkeypatch, capsys, tmp_path):
        """🔴 **これが鳴らなかった形**＝往復数は最初の閾値の半分以下、1 往復 170k
        （2026-08-18 の実例＝83 往復で 170k）。"""
        n = min(budget._THRESHOLDS) // 2
        got = self._run(budget, monkeypatch, capsys, tmp_path, n, 170_000)
        assert got.get("decision") == "block", (
            f"{n} 往復・1 往復 170k で鳴っていない＝費用の梯子が外れている"
        )

    def test_a_cheap_long_session_does_not_fire_on_cost(
            self, budget, monkeypatch, capsys, tmp_path):
        """⚠️ **安ければ鳴らない**こと（毎回鳴る網にしない＝壊れ方②）。

        往復数の梯子にも届いていない回では、費用の梯子も黙っていること。
        """
        n = min(budget._THRESHOLDS) - 1
        got = self._run(budget, monkeypatch, capsys, tmp_path, n, 50_000)
        assert got == {}, f"安いセッションで鳴っている: {got}"

    def test_the_reason_names_which_ladder_fired(
            self, budget, monkeypatch, capsys, tmp_path):
        """**何で鳴ったかを言う**＝「まだ 83 往復なのに」と読み違えさせない。"""
        got = self._run(budget, monkeypatch, capsys, tmp_path,
                        min(budget._THRESHOLDS) // 2, 170_000)
        assert "発火の理由" in got.get("reason", "")
        assert "倍" in got["reason"].split("発火の理由")[1].splitlines()[0]

    def test_the_same_cost_level_is_not_repeated(
            self, budget, monkeypatch, capsys, tmp_path):
        """同じ倍率で二度言わないこと。"""
        n = min(budget._THRESHOLDS) // 2
        assert self._run(budget, monkeypatch, capsys, tmp_path, n, 170_000)
        assert self._run(budget, monkeypatch, capsys, tmp_path, n, 170_000) == {}

    def test_crossing_both_ladders_at_once_speaks_once(
            self, budget, monkeypatch, capsys, tmp_path):
        """⚠️ **片方だけ状態を上げない**＝同じ内容を次の Stop で二度言う形になる。"""
        n = min(budget._THRESHOLDS)
        assert self._run(budget, monkeypatch, capsys, tmp_path, n, 200_000)
        assert self._run(budget, monkeypatch, capsys, tmp_path, n, 200_000) == {}

    def test_a_higher_cost_level_speaks_again(
            self, budget, monkeypatch, capsys, tmp_path):
        """**上の倍率へ上がったら言い直す**（黙って登り続けない）。"""
        n = min(budget._THRESHOLDS) // 2
        assert self._run(budget, monkeypatch, capsys, tmp_path, n, 140_000)
        got = self._run(budget, monkeypatch, capsys, tmp_path, n, 280_000)
        assert got.get("decision") == "block", "倍率が上がったのに黙っている"

    def test_the_first_cost_level_is_near_a_hundred_roundtrips(self, budget):
        """最初の倍率が**実測の判断地点**に合っていること。

        ⚠️ 規範ではなく**実測との対応**の検査＝伸び 1,260〜1,635 tok/応答で
        4 倍（132k）に達するのは 80〜100 往復＝[[feedback-token-budget]] の
        「100 往復の時点で既に切ったほうが 5 倍安い」。ここが 10 倍などへ上がると
        **一番高い時間帯を素通りする**元の欠陥に戻る。
        """
        first = min(budget._COST_MULTIPLES) * budget._FRESH_CONTEXT
        assert 80 <= first / 1_635 <= 120, f"最初の倍率が実測と合っていない: {first:,}"

    def test_the_top_cost_level_fits_in_the_context_window(self, budget):
        """**一番上の段も鳴りうること**（O-048・2026-12-04）。

        ⚠️ 立ち上げの想定を 33k→55k に直したとき、倍率を据え置くと 10 倍＝550k が
        文脈の上限 400k を超え、**一度も鳴らない段**になる（壊れ方①）。
        """
        top = max(budget._COST_MULTIPLES) * budget._FRESH_CONTEXT
        assert top <= 400_000, f"一番上の段が文脈の上限を超えている: {top:,}"

    def test_the_old_integer_state_is_still_read(self, budget, tmp_path):
        """移行の瞬間に**全部言い直さない**こと（旧状態は整数だった）。"""
        assert budget._reached_levels({"s": 440}, "s") == {"trips": 440, "cost": 0}
        assert budget._reached_levels({}, "s") == {"trips": 0, "cost": 0}
        assert budget._reached_levels({"s": {"trips": 200, "cost": 6}}, "s") == {
            "trips": 200, "cost": 6}

def test_the_stop_hook_no_longer_judges_parallelism(budget):
    """**撤去したものが戻っていないこと**（I-091・2026-08-14）。

    ⚠️ これは「機能が無いこと」の検査＝規範としての並列度を復活させるなら、
    まず I-091 の結論（指標が独立性を測っていない／block は配送しか強制しない）を
    覆すこと。**黙って戻すと、間違ったものを要求する網が復活する。**
    """
    assert not hasattr(budget, "recent_parallelism"), (
        "並列度の判定が session_budget.py に戻っている（計測は analyze_usage.py が持つ）"
    )
    src = open(os.path.join(_HOOK_DIR, "session_budget.py"), encoding="utf-8").read()
    assert "_PARALLEL_FLOOR" not in src, "並列度の規範的な閾値が戻っている"


# ============================================================
# 自律ターンの途中でも鳴らす（I-173・2026-09-24）
# ============================================================
# 🔴 **旧来の Stop 判定は、文脈が最も速く伸びる時間帯（人が口を挟まない長い
# 自律ターン）を丸ごと素通りしていた**（実測＝4倍到達から最初の Stop まで
# 20往復以上空いたセッションが107本・総入力の54%）。⇒ `PostToolUse` でも
# 同じ梯子を判定し、`additionalContext` で Claude へ届ける（ツールは既に
# 実行済みなので `decision: block` は無関係＝差し戻せない）。


class TestPostToolUseMidTurnAdvice:
    def _run(self, budget, monkeypatch, capsys, tmp_path, n, ctx=200_000,
              hook_event="PostToolUse", session="s1", state_path=None):
        path = TestSessionSplitAdvice()._transcript(tmp_path, n, ctx)
        monkeypatch.setattr(budget, "_STATE", state_path or tmp_path / "state.json")
        payload = {"transcript_path": str(path), "session_id": session}
        if hook_event is not None:
            payload["hook_event_name"] = hook_event
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        try:
            budget.main()
        except SystemExit:
            pass
        out = capsys.readouterr().out.strip()
        return json.loads(out) if out else {}

    def test_reaches_the_model_via_additional_context(
            self, budget, monkeypatch, capsys, tmp_path):
        """**`decision: block` ではなく `additionalContext` で届くこと**＝
        ツールは既に実行済みなので、差し戻す形は無関係（届け先を間違えると
        Claude Code 側がエラーにするか、意図しない差し戻しを試みかねない）。
        """
        got = self._run(budget, monkeypatch, capsys, tmp_path,
                        min(budget._THRESHOLDS))
        assert got.get("decision") != "block", (
            "PostToolUse なのに decision:block を返している"
            "（ツール実行後は差し戻せない）"
        )
        ctx_out = got.get("hookSpecificOutput", {})
        assert ctx_out.get("hookEventName") == "PostToolUse"
        assert "トークン予算" in ctx_out.get("additionalContext", ""), got

    def test_does_not_fire_silently(self, budget, monkeypatch, capsys, tmp_path):
        """閾値未満では PostToolUse でも黙っていること（毎ツール呼び出しで
        鳴る網にしない＝壊れ方②の同族）。"""
        got = self._run(budget, monkeypatch, capsys, tmp_path,
                        min(budget._THRESHOLDS) - 1, ctx=50_000)
        assert got == {}, f"閾値未満で鳴っている: {got}"

    def test_mentions_it_is_mid_turn(self, budget, monkeypatch, capsys, tmp_path):
        """**途中で鳴っていることが文言から分かること**＝Stop の助言そのままだと
        「ユーザーに聞け」が今は聞けない（返す番がまだ来ていない）。"""
        got = self._run(budget, monkeypatch, capsys, tmp_path,
                        min(budget._THRESHOLDS))
        text = got["hookSpecificOutput"]["additionalContext"]
        assert "途中" in text and "PostToolUse" in text

    def test_stop_still_uses_block_when_event_name_is_absent(
            self, budget, monkeypatch, capsys, tmp_path):
        """**既定（`hook_event_name` 無し）は Stop 扱い**＝I-173 より前からの
        呼び出し・既存テストが送っていない前提を壊さない。"""
        got = self._run(budget, monkeypatch, capsys, tmp_path,
                        min(budget._THRESHOLDS), hook_event=None)
        assert got.get("decision") == "block"

    def test_stop_after_post_tool_use_does_not_repeat(
            self, budget, monkeypatch, capsys, tmp_path):
        """**同じ状態ファイルを共有して二重に言わない**（設計候補(b)）＝
        PostToolUse で先に言った水準は、同じターンの Stop でもう一度言わない。
        """
        state_path = tmp_path / "shared_state.json"
        first = min(budget._THRESHOLDS)
        got_mid = self._run(budget, monkeypatch, capsys, tmp_path, first,
                            hook_event="PostToolUse", state_path=state_path)
        assert got_mid.get("hookSpecificOutput"), "PostToolUse 側が鳴っていない"

        got_stop = self._run(budget, monkeypatch, capsys, tmp_path, first,
                             hook_event="Stop", state_path=state_path)
        assert got_stop == {}, (
            f"PostToolUse で言った水準を Stop がもう一度言っている: {got_stop}"
        )

    def test_scan_matches_the_old_two_pass_reads(self, budget, tmp_path):
        """**単一パス化（`_scan`）が旧・二重読みと同じ値を出すこと**＝
        I-173 で「読みを1回にまとめる」性能対策を入れたが、値までは変えない。
        """
        path = TestSessionSplitAdvice()._transcript(tmp_path, 7, ctx=88_000)
        trips_a, total_a = budget.count_roundtrips(path)
        ctx_a = budget.latest_context(path)
        trips_b, total_b, ctx_b = budget._scan(path)
        assert (trips_a, total_a, ctx_a) == (trips_b, total_b, ctx_b)


class TestRelayAdvice:
    """I-186＝リレー（`tools/autorun/relay.ps1` が裏で起こした対話型）では、
    区切るのはリレー＝「経営者に区切りを提案せよ」の代わりに「引き継ぎ書を書いて
    応答を終えよ」を返す。判断はダイアログで人に聞く（人はいる）。
    """

    def _run(self, budget, monkeypatch, capsys, tmp_path, hook_event,
             n=None, ctx=200_000, trips_env=None):
        monkeypatch.setenv("RADIOSIM_RELAY", "1")
        monkeypatch.setenv("RADIOSIM_RELAY_HANDOFF", str(tmp_path / "handoff.md"))
        if trips_env is not None:
            monkeypatch.setenv("RADIOSIM_RELAY_TRIPS", trips_env)
        return TestPostToolUseMidTurnAdvice()._run(
            budget, monkeypatch, capsys, tmp_path,
            min(budget._THRESHOLDS) if n is None else n, ctx=ctx,
            hook_event=hook_event)

    @staticmethod
    def _text(got):
        return (got.get("reason")
                or got.get("hookSpecificOutput", {}).get("additionalContext", ""))

    def test_interactive_wording_is_unchanged(
            self, budget, monkeypatch, capsys, tmp_path):
        """環境変数が無ければいつもの助言のまま（リレーの文言が漏れない）。"""
        got = TestSessionSplitAdvice()._run(
            budget, monkeypatch, capsys, tmp_path, min(budget._THRESHOLDS))
        assert "経営者に区切りを提案" in got["reason"]
        assert "リレー（RADIOSIM_RELAY=1）" not in got["reason"]

    @pytest.mark.parametrize("hook_event", ["PostToolUse", "Stop"])
    def test_tells_it_to_write_the_handoff_and_end(
            self, budget, monkeypatch, capsys, tmp_path, hook_event):
        text = self._text(self._run(budget, monkeypatch, capsys, tmp_path, hook_event))
        assert "リレー" in text and str(tmp_path / "handoff.md") in text, (
            "引き継ぎ書の場所が出ていない＝次のセッションへ渡せない")
        assert "status: continue" in text and "AskUserQuestion" in text
        assert "経営者に区切りを提案" not in text, (
            "区切るのはリレーなのに人へ提案させている")

    def test_hands_off_with_a_commit_but_no_push(
            self, budget, monkeypatch, capsys, tmp_path):
        """引き継ぐときはコミットだけ＝push は目標まで済んだセッションがまとめて
        （2026-09-27 ユーザー指示）。"""
        text = self._text(self._run(budget, monkeypatch, capsys, tmp_path, "PostToolUse"))
        assert "コミット" in text and "push はしない" in text, text

    def test_stop_is_silent_once_handoff_is_written(
            self, budget, monkeypatch, capsys, tmp_path):
        """引き継ぎ書を書き終えた後の Stop は止めない＝リレーが止めるのを待つだけ。"""
        (tmp_path / "handoff.md").write_text("---\nstatus: continue\n---\n",
                                             encoding="utf-8")
        got = self._run(budget, monkeypatch, capsys, tmp_path, "Stop")
        assert got == {}, f"引き継ぎ書を書いた後なのに Stop で鳴っている: {got}"

    def test_trips_env_brings_the_warning_forward(
            self, budget, monkeypatch, capsys, tmp_path):
        """試しの間だけ警告を早める口＝30 往復・文脈が小さくても鳴る。"""
        got = self._run(budget, monkeypatch, capsys, tmp_path, "Stop",
                        n=30, ctx=10_000, trips_env="30")
        assert "API往復が 30 回に達した" in self._text(got), got

    def test_trips_env_is_ignored_outside_the_relay(
            self, budget, monkeypatch, capsys, tmp_path):
        """早める口はリレーのときだけ＝ふだんのセッションに漏れない。"""
        monkeypatch.setenv("RADIOSIM_RELAY_TRIPS", "30")
        got = TestPostToolUseMidTurnAdvice()._run(
            budget, monkeypatch, capsys, tmp_path, 30, ctx=10_000,
            hook_event="Stop")
        assert got == {}, got


def test_budget_hook_swallows_its_own_crash(budget, tmp_path):
    """読みが落ちても exit 0（B-342）＝ほかのフックと同じ規約。握らないと exit 1 の
    非致命のエラーになり、予算の助言が黙って消える。落とし方＝配列の行（`entry.get`
    が無い）＝途中で書き換わったトランスクリプトで起こりうる形。"""
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("[1]\n", encoding="utf-8")
    payload = json.dumps({"transcript_path": str(transcript), "session_id": "s"})
    with pytest.raises(AttributeError):     # 前提＝本当に落ちる形であること
        budget._scan(transcript)
    env = {k: v for k, v in os.environ.items() if not k.startswith("RADIOSIM_RELAY")}
    r = subprocess.run([sys.executable, _BUDGET_PATH], input=payload, env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, f"例外が握られていない（exit {r.returncode}）: {r.stderr[-400:]}"
    assert r.stdout == "", r.stdout


# ============================================================
# シェルの遠回りを止めるフック（I-084 の②③ → I-092 で③を強制へ）
# ============================================================
_DETOUR_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "no_shell_detours.py"))


@pytest.fixture(scope="module")
def detours():
    """`.claude/no_shell_detours.py` を単体モジュールとして読み込む。"""
    if not os.path.exists(_DETOUR_PATH):
        pytest.skip(structural_skip(".claude/ は git-ignore（CI には存在しない）。"))
    spec = importlib.util.spec_from_file_location("_no_shell_detours", _DETOUR_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_no_shell_detours"] = mod
    spec.loader.exec_module(mod)
    return mod


def _verdict(detours, command: str) -> str:
    """判定だけを返す（`None` は "pass"）。"""
    result = detours.check(command)
    return "pass" if result is None else result[0]


class TestShellDetourVerdicts:
    """**強制する範囲が実測どおりであること**（I-092）。

    ⚠️ ②（`cd`）は先頭語だけで決まったが、③は**同じ語でも形で変わる**＝
    実測で 5 回に 1 回は専用ツールで置換できない使い方だった。⇒ ここが緩むと
    「間違ったものを要求するゲート」（feedback-promote-recurring-checks の
    壊れ方③）になり、フックごと信用を失う。
    """

    # ---- A：素の探索＝止める --------------------------------------
    @pytest.mark.parametrize("command", [
        'grep -n "foo" core/models.py',
        'grep -rn "foo" --include=*.py .',
        'cat core/version.py',
        'head -60 ISSUES.md',
        'sed -n "10,20p" core/dem.py',
        'find core -name "*.py"',
        'grep -n "foo" ISSUES.md | head -50',        # 件数を絞るだけ＝head_limit で足りる
        r'grep -n "A\|B" core/i18n.py | head -40',  # ⚠️ `\|` はパイプではない
        'RADIOSIM_HEADLESS=1 grep -n "foo" f.py',    # 環境変数の前置きは読み飛ばす
        'ls docs/ && grep -n "foo" docs/manual_ja.md',
    ])
    def test_bare_searches_are_denied(self, detours, command):
        assert _verdict(detours, command) == "deny", command

    # ---- B/C/D/E：正当な形＝通す（助言のみ） -----------------------
    @pytest.mark.parametrize("command", [
        # B 集計＝専用ツールでは作れない値
        'grep -oE "B-[0-9]+" ISSUES.md | sort -n | uniq -c',
        'grep -n "対象版" ISSUES.md | cut -c1-120',
        # ⚠️ 絞ってから整形する形＝**後段は全段を見ないと取りこぼす**
        'grep -nE "④|⑤" memory/feedback_token_budget.md | head -25 | cut -c1-160',
        'find core report views -name "*.py" | wc -l',
        # C 自前の出力＝分けると往復が 1 増える
        '"$PY" -m pytest -q > "$T/full.txt" 2>&1; tail -20 "$T/full.txt"',
        'node tools/x.mjs > "$T/o.txt"; grep -E "^FAILED" "$T/o.txt"',
        # D 二段フィルタ＝文脈を取ってから絞る
        'grep -n "foo" -A 30 tests/test_x.py | grep -n "def "',
        'grep -rn "validate_rows" --include=*.py . | grep -v "^./tests"',
        # E 書き込み＝そもそも探索ではない
        'cat >> tests/test_x.py << EOF\nbody\nEOF',
        'cat core/a.py core/b.py > "$T/joined.py"',
    ])
    def test_legitimate_shapes_are_only_advised(self, detours, command):
        assert _verdict(detours, command) == "warn", command

    # ---- 触らない面 ------------------------------------------------
    @pytest.mark.parametrize("command", [
        'gh run view 123 | grep -n "failed"',        # パイプ後段＝正当な後処理
        '"$RADIOSIM_PYTHON" -m pytest -q',
        'git status --short',
    ])
    def test_untouched_shapes_pass(self, detours, command):
        assert _verdict(detours, command) == "pass", command

    def test_cd_is_still_denied_first(self, detours):
        """②は据え置き＝③の絞り込みで `cd` の判定を薄めていないこと。"""
        assert _verdict(detours, 'cd /tmp && ls') == "deny"
        assert _verdict(detours, '(cd /tmp && ls)') == "pass"
        # ③の絞り込み（集計は通す）を `cd` に適用していないこと
        assert _verdict(detours, 'cd /tmp && ls | wc -l') == "deny"

    def test_the_deny_message_names_what_still_passes(self, detours):
        """**止めない形を、止めるときに言うこと**。

        ⛔ 「探索は専用ツールで」とだけ言うと、集計やテスト出力の読み取りまで
        禁じられたと読める＝**正当な使い方を萎縮させる**。ゲートは「何が通るか」
        を同じ画面で言えないと、回避の口実か盲従のどちらかを育てる。
        """
        _, reason = detours.check('grep -n "foo" ISSUES.md')
        for expected in ("sort", "wc -l", "tail", "後段"):
            assert expected in reason, expected


class TestPowerShellHereStringInBash:
    """**Bash に PowerShell のヒアストリングを渡さない**（2026-09-23）。

    🔑 **止める理由は「間違いだから」ではなく「黙って通るから」**＝Bash に
    `@'…'@` という構文は無く、`@` はただの文字として本文の先頭に残る。
    エラーも警告も出ないので、**コミットの件名が `@` で始まったまま焼き付く**
    （実際に起きた）。⚠️ **正当な例は 0 件**＝`cd` と同じく全面 deny にできる。
    """

    @pytest.mark.parametrize("command", [
        "git commit -m @'\nsubject\n\nbody\n'@",
        'git commit -m @"\nsubject\n"@',
        "git commit --amend -m @'\nsubject\n'@",
        # 前に別のコマンドが居ても、ヒアストリングが在れば止める
        "git add -A && git commit -m @'\nsubject\n'@",
        # 閉じの `'@` が無くても、開いた時点で壊れている
        "echo @'\nbody",
    ])
    def test_powershell_here_strings_are_denied_in_bash(self, detours, command):
        assert _verdict(detours, command) == "deny", command

    @pytest.mark.parametrize("command", [
        "git commit -m @'\nsubject\n'@",
        'Write-Output @"\nbody\n"@',
    ])
    def test_the_same_command_passes_for_the_powershell_tool(self, detours, command):
        """⚠️ **方言の判定なので PowerShell 側では通す**＝あちらでは正しい構文。"""
        assert detours.check(command, "PowerShell") is None, command

    @pytest.mark.parametrize("command", [
        # 2026-09-24 に実際に踏んだ形＝ヒアストリングが引数になり標準入力へ届かない
        "git add a.py; git commit -q -F - @'\nsubject\n\nbody\n'@ 2>&1",
        "git commit --file=- @'\nsubject\n'@",
        "git commit --file - \"subject\"",
        "git commit -F -",
        # B-302＝全体オプションを挟んだ形（`cd` を止めるので多数派になる）
        "git -C D:\\dev\\radiosim-repo commit -F - @'\nsubject\n'@",
        "git -C \"D:\\a b\" -c core.quotepath=false commit --file=- \"s\"",
    ])
    def test_commit_from_stdin_without_a_pipe_is_denied_in_powershell(
            self, detours, command):
        verdict = detours.check(command, "PowerShell")
        assert verdict is not None and verdict[0] == "deny", command
        assert "-F <" in verdict[1]           # 書き直し先を言う

    @pytest.mark.parametrize("command", [
        "$msg | git commit -F -",
        "@'\nsubject\n'@ | git -C D:\\dev\\radiosim-repo commit -F -",
        "@'\nsubject\n'@ | git commit --file=-",
        "git commit -F C:\\tmp\\msg.txt",
        "git commit -m \"subject -F - in text\"",
    ])
    def test_commit_from_a_pipe_or_a_file_passes_in_powershell(self, detours, command):
        assert detours.check(command, "PowerShell") is None, command

    def test_commit_from_stdin_is_left_to_bash_heredoc_rules(self, detours):
        """Bash では `--file=- <<'EOF'` が正しい書き方＝この判定は PowerShell だけ。"""
        assert detours.check("git commit --file=- <<'EOF'\ns\nEOF", "Bash") is None

    @pytest.mark.parametrize("command", [
        # ヒアドキュメント＝Bash の正しい書き方（これを止めたら逃げ道が消える）
        "git commit --file=- <<'EOF'\nsubject\n\nbody\nEOF",
        "python - <<'PY'\nprint(1)\nPY",
        # `@` と引用符が隣り合うだけ（改行が続かない）＝ヒアストリングではない
        'git log --format=%an" "%ae',
        "gh api -f query='user@example.com'",
        'echo "a@b" && echo c',
    ])
    def test_bash_here_documents_and_bare_at_signs_still_pass(self, detours, command):
        assert _verdict(detours, command) == "pass", command

    def test_a_here_string_inside_a_here_document_body_is_data(self, detours):
        """🔴 **配線した当日に自分で踏んだ誤検知**（2026-09-23）。

        この判定を検証するスクリプトが、ヒアドキュメントの本文に `@'…'@` を
        *データとして*書いていた。本文はシェルにとって文字列であって構文では
        ないので、ここで止めると**間違ったものを要求するゲート**になる。
        """
        probe = ("\"$PY\" - <<'PY'\n"
                 "bad = \"git commit -m @'\\nsubject\\n'@\"\n"
                 "print(bad)\n"
                 "PY")
        assert _verdict(detours, probe) == "pass"

    def test_the_command_side_of_a_here_document_is_still_read(self, detours):
        """⚠️ **落とすのは本文だけ**＝本文を落としすぎて判定が死なないこと。"""
        assert _verdict(detours, "git commit -m @'\nx\n'@ <<'EOF'\nbody\nEOF") == "deny"
        # 閉じの後に書いたヒアストリングも生きている
        assert _verdict(detours, "cat <<'EOF'\nbody\nEOF\ngit commit -m @'\nx\n'@") == "deny"

    def test_the_deny_message_names_the_way_out(self, detours):
        """⚠️ 逃げ道を書いていない deny は**壊れ方③**（間違ったものを要求する）。"""
        _, reason = detours.check("git commit -m @'\nsubject\n'@")
        assert "EOF" in reason            # ヒアドキュメント
        assert "--file=-" in reason       # コミットメッセージの渡し方
        assert "PowerShell" in reason     # 方言が要るなら道具を変える


class TestNoLogsInTheRepoRoot:
    """**リポジトリ直下へシェルでログを書かない**（2026-09-23）。

    🔴 実例＝メモリのビルド手順が `*>&1 | Out-File build_rc2.log` を指示しており、
    直下に `build_*.log` が 3 本溜まっていた。`*.log` は git-ignore なので
    `git status` にも出ず、**人が直下を眺めたときにしか見つからない**。
    """

    @pytest.mark.parametrize("command", [
        '& ".\\build.bat" *>&1 | Out-File build_rc2.log -Encoding utf8',
        "build.bat > build_3.4b1.log 2>&1",
        "./build.bat >> build.log",
        "x | Tee-Object -FilePath 'build_zipmode.log'",
        'Set-Content -Path "run.log" -Value $x',
    ])
    def test_bare_log_names_are_denied(self, detours, command):
        assert _verdict(detours, command) == "deny", command

    @pytest.mark.parametrize("command", [
        '& ".\\build.bat" *>&1 | Out-File build\\build.log -Encoding utf8',
        '"$PY" -m pytest -q > "$T/full.log" 2>&1; tail -20 "$T/full.log"',
        "pip freeze > requirements.txt",          # .txt は正当な形がある
        "git status 2>/dev/null",
        "python main.py 2>&1",
    ])
    def test_logs_with_a_directory_pass(self, detours, command):
        assert _verdict(detours, command) != "deny", command

    def test_the_same_rule_holds_for_the_powershell_tool(self, detours):
        """方言の判定ではない＝どちらのシェルでも直下に落ちる。"""
        assert detours.check("x *>&1 | Out-File b.log", "PowerShell")[0] == "deny"

    def test_the_deny_message_names_where_to_write(self, detours):
        """⚠️ 置き場を言わない deny は**壊れ方③**（間違ったものを要求する）。"""
        _, reason = detours.check("build.bat > b.log")
        assert "build\\build.log" in reason
        assert "scratchpad" in reason


class TestPipeTailParsing:
    """`|` の読み取り（実データ 331 件のうち 121 件を誤分類した箇所）。"""

    @pytest.mark.parametrize("segment,tail", [
        (r'grep -n "A\|B" f.py', ""),                   # 正規表現の選択
        ('grep -n "a|b" f.py', ""),                      # 引用符の中
        ('grep -n "x" f.py | head -5', " head -5"),
        ("grep -n 'x' f.py | sort", " sort"),
    ])
    def test_only_real_pipes_are_pipes(self, detours, segment, tail):
        assert detours._pipe_tail(segment) == tail

    def test_discarding_stderr_is_not_writing_a_file(self, detours):
        """`2>/dev/null` を「出力を作った」と読まないこと。

        ⚠️ これを取り違えると `ls x 2>/dev/null && head -60 ISSUES.md` が
        「自前の出力を読んでいる」ことになり、**素の探索を見逃す**（最初の
        分類器はこれで C を 46 → 61 件に水増しした）。
        """
        assert _verdict(detours, 'ls ISSUES.md 2>/dev/null && head -60 ISSUES.md') == "deny"


# ============================================================
# 区間集計＝主指標「課題 1 件の完了コスト」（I-103・2026-08-18）
# ============================================================
# 🔑 **測る対象が間違っていると、効かない施策を追い続ける**（I-091 で実際にそうなった
# ＝「平均並列度」は行動の代理指標でしかなく、**安くなったかを直接は答えない**）。
# ⇒ 主指標を ①課題 1 件あたりの往復数 ②同・総入力 ③作業構成別の中央値
# ④定型検証の往復数 に置き換え、並列度は補助診断へ降格した。
#
# ⚠️ **ここが守るのは「数え方」であって「いくつであるべきか」ではない**
# （TestParallelismFolding と同じ姿勢＝規範的な閾値は置かない）。
# 特に危ないのは**区間の境界**で、境界を取り違えるとコストの帰属が丸ごとずれる。
# 実データで実際に踏んだ 3 つを、ここで固定する:
#   1. `git -C <path> commit` が多数派（素朴な文字列一致では取れない）
#   2. ヒアドキュメントの**本文の中の文字列**をコミットと誤認する（実データに在る）
#   3. 課題 ID を本文全体から拾うと、*参照しただけ*の ID まで閉じたことになる
#      （実データで 1 コミットが 8 件を閉じた）


class TestCommitBoundaryDetection:
    """区間の境界＝コミットの検出（コストの帰属はここで決まる）。"""

    @pytest.mark.parametrize("cmd", [
        "git commit -m 'x'",
        "git add -A && git commit -F -",
        "git -C d:/dev/radiosim-repo commit -q -F -",          # 実データの多数派
        "git -C D:\\dev\\repo add -A; git -C D:\\dev\\repo commit -q -m",
        "& $env:X -m pytest -q; git -C d:/r add -A; git -C d:/r commit -q -m",
    ])
    def test_real_commits_are_boundaries(self, analyzer, cmd):
        assert analyzer.is_commit_command(cmd), cmd

    @pytest.mark.parametrize("cmd", [
        "git log --oneline -5",
        "git status --short",
        "git diff --check HEAD",
        # 🔴 本文の中の文字列＝コマンドではない（実データに在る形）
        "python - <<'HEOF'\nfor line in f:\n    if 'git commit' in line:\n        pass\nHEOF",
    ])
    def test_mentions_are_not_boundaries(self, analyzer, cmd):
        assert not analyzer.is_commit_command(cmd), cmd

    def test_the_summary_line_is_the_body_not_the_heredoc_marker(self, analyzer):
        """要約は**本文の 1 行目**＝ヒアドキュメントの閉じ引用符を食い残さないこと。

        ⚠️ 食い残すと要約が全部 `'` になり、**課題 ID を要約から拾えなくなる**
        （実装中に実データで踏んだ）。
        """
        cmd = "git add -A && git commit -F - <<'MSG'\nfix: 直す（B-001）\n\n本文\nMSG"
        assert analyzer._commit_subject(cmd) == "fix: 直す（B-001）"

    def test_the_powershell_here_string_summary_is_read_too(self, analyzer):
        cmd = "git add -A && git commit -m @'\nfix: 直す（B-001）\n\n本文\n'@"
        assert analyzer._commit_subject(cmd) == "fix: 直す（B-001）"

    @pytest.mark.parametrize("tail", [
        " && git log --oneline -1",
        "&& git -C d:/r log -1",
        "  ;  git status --short",
    ])
    def test_a_command_after_the_heredoc_marker_is_not_the_summary(self, analyzer, tail):
        """🔴 B-109: 開き記号のうしろに続くコマンドを要約と取り違えないこと。

        本文は**開き行の改行の後**から始まる（shell の規則）。取り違えると
        要約に課題 ID が無くなり、その区間が `--issues` の**母数から黙って外れる**
        （2026-08-19 に I-098 の区間 234 往復がまるごと落ちた実例）。
        """
        cmd = f"git commit -q -F - <<'MSG'{tail}\nfix: 直す（B-001）\n\n本文\nMSG"
        assert analyzer._commit_subject(cmd) == "fix: 直す（B-001）"


class TestIssueIntervals:
    """区間 → 課題への束ね方。"""

    def _resp(self, mid, ts, *, tools=(), ctx=1000):
        """1 応答（分割されていない形）。`tools` は (名前, 入力) の列。"""
        content = [{"type": "text", "text": "x"}]
        content += [{"type": "tool_use", "name": n, "input": i, "id": f"{mid}-{k}"}
                    for k, (n, i) in enumerate(tools)]
        return {"type": "assistant", "timestamp": ts,
                "message": {"id": mid, "content": content,
                            "usage": {"cache_read_input_tokens": ctx}}}

    def _commit(self, mid, ts, subject):
        cmd = "git add -A && git commit -F - <<'MSG'\n" + subject + "\nMSG"
        return self._resp(mid, ts, tools=[("Bash", {"command": cmd})])

    def _write(self, tmp_path, entries, name="t.jsonl"):
        p = tmp_path / name
        p.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entries),
                     encoding="utf-8")
        return [p]

    def test_an_interval_runs_from_the_previous_commit_to_this_one(
            self, analyzer, tmp_path):
        paths = self._write(tmp_path, [
            self._resp("a", "2026-08-18T01:00"),
            self._resp("b", "2026-08-18T01:01"),
            self._commit("c", "2026-08-18T01:02", "fix: 直す（B-001）"),
            self._resp("d", "2026-08-18T01:03"),
            self._commit("e", "2026-08-18T01:04", "fix: 直す（B-002）"),
        ])
        done, tail = analyzer.intervals(paths)
        assert [iv.issues for iv in done] == [("B-001",), ("B-002",)]
        assert [iv.roundtrips for iv in done] == [3, 2]   # コミットの応答を含む
        assert tail == []

    def test_work_after_the_last_commit_is_not_a_finished_interval(
            self, analyzer, tmp_path):
        """⚠️ 末尾の未コミット分を区間に数えない（*閉じていない*ものは母数の外）。"""
        paths = self._write(tmp_path, [
            self._commit("a", "2026-08-18T01:00", "fix: 直す（B-001）"),
            self._resp("b", "2026-08-18T01:01"),
        ])
        done, tail = analyzer.intervals(paths)
        assert len(done) == 1 and len(tail) == 1

    def test_a_failed_commit_does_not_close_an_interval(self, analyzer, tmp_path):
        """失敗したコミットで区切らない＝**やり直した分のコストが消える**のを防ぐ。"""
        entries = [
            self._commit("a", "2026-08-18T01:00", "fix: 直す（B-001）"),
            self._resp("b", "2026-08-18T01:01"),
            self._commit("c", "2026-08-18T01:02", "fix: 直す（B-001）"),
        ]
        # a の呼び出しだけ失敗した、という結果を足す
        entries.insert(1, {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "a-0", "is_error": True,
             "content": "pre-commit hook failed"}]}})
        done, _tail = analyzer.intervals(self._write(tmp_path, entries))
        assert len(done) == 1, "失敗したコミットで区切っている"
        assert done[0].roundtrips == 3

    def test_issue_ids_come_from_the_summary_line_only(self, analyzer, tmp_path):
        """🔴 本文の**参照 ID** を閉じた課題として数えないこと。"""
        body = ("fix: 直す（B-001）\n\n"
                "B-017 と形が似ているが別物。I-042 も参照した。")
        paths = self._write(tmp_path, [
            self._commit("a", "2026-08-18T01:00", body)])
        done, _ = analyzer.intervals(paths)
        assert done[0].issues == ("B-001",)

    def test_a_commit_closing_two_issues_splits_the_cost(self, analyzer, tmp_path):
        """⚠️ **総和が実測を超えないこと**＝両方に全額を付けない。"""
        paths = self._write(tmp_path, [
            self._resp("a", "2026-08-18T01:00"),
            self._commit("b", "2026-08-18T01:01", "fix: 束ねて直す（B-001・B-002）"),
        ])
        done, _ = analyzer.intervals(paths)
        agg = analyzer.per_issue(done)
        assert set(agg) == {"B-001", "B-002"}
        assert agg["B-001"]["往復"] == agg["B-002"]["往復"] == 1.0
        assert sum(a["往復"] for a in agg.values()) == done[0].roundtrips

    def test_the_same_issue_across_commits_is_one_item(self, analyzer, tmp_path):
        """課題 1 件＝**コミット 1 本ではない**（B-106 は 6 コミットで 1 件だった）。"""
        paths = self._write(tmp_path, [
            self._commit("a", "2026-08-18T01:00", "fix: 直す（B-001）"),
            self._resp("b", "2026-08-18T01:01"),
            self._commit("c", "2026-08-18T01:02", "fix: 直す（B-001 の 2 巡目）"),
        ])
        agg = analyzer.per_issue(analyzer.intervals(paths)[0])
        assert list(agg) == ["B-001"]
        assert agg["B-001"]["区間"] == 2 and agg["B-001"]["往復"] == 3.0

    def test_records_are_ordered_by_time_across_sessions(self, analyzer, tmp_path):
        """課題は**セッションをまたぐ**＝記録の並びでなく時刻で束ねること。"""
        for sub in ("a", "b"):
            (tmp_path / sub).mkdir(exist_ok=True)
        newer = self._write(tmp_path / "b", [
            self._resp("c", "2026-08-18T02:00"),
            self._commit("d", "2026-08-18T02:01", "fix: 直す（B-002）")], "s2.jsonl")
        older = self._write(tmp_path / "a", [
            self._resp("a", "2026-08-18T01:00"),
            self._commit("b", "2026-08-18T01:01", "fix: 直す（B-001）")], "s1.jsonl")
        done, _ = analyzer.intervals(newer + older)   # わざと新しい記録を先に渡す
        assert [iv.issues for iv in done] == [("B-001",), ("B-002",)]


class TestWorkKindAndVerification:
    """主指標③（作業構成）と④（定型検証）の数え方。"""

    def _r(self, analyzer, *tools):
        return analyzer.Response(
            mid="m", tools=[(n, i, f"t{k}") for k, (n, i) in enumerate(tools)])

    def test_editing_counts_as_implementation(self, analyzer):
        assert analyzer.classify(self._r(analyzer, ("Edit", {}))) == "実装"

    def test_running_the_suite_counts_as_review(self, analyzer):
        for cmd in ("& $env:RADIOSIM_PYTHON -m pytest -q",
                    "python buildtools/dev_check.py",
                    "git diff --check HEAD"):
            assert analyzer.classify(
                self._r(analyzer, ("Bash", {"command": cmd}))) == "レビュー", cmd

    def test_reading_and_searching_count_as_exploration(self, analyzer):
        assert analyzer.classify(self._r(analyzer, ("Read", {}), ("Grep", {}))) == "探索"

    def test_a_response_with_no_tools_is_neither(self, analyzer):
        """会話だけの往復を実装や探索に混ぜない（混ぜると③が読めなくなる）。"""
        assert analyzer.classify(self._r(analyzer)) == "その他"

    def test_implementation_wins_over_review_in_the_same_response(self, analyzer):
        """実装とテストを 1 往復でやったら「実装」＝④は別勘定なので奪われない。"""
        r = self._r(analyzer, ("Edit", {}), ("Bash", {"command": "pytest -q"}))
        assert analyzer.classify(r) == "実装"
        assert any(analyzer.is_verification(c) for c in r.commands())

    @pytest.mark.parametrize("cmd,verify", [
        ("& $env:RADIOSIM_PYTHON -m pytest tests/test_batch.py", True),
        ("python buildtools/dev_check.py --tests tests/test_x.py", True),
        ("ruff check .", True),
        ("git diff --check HEAD", True),
        ("git log --oneline", False),
        ("python main.py", False),
    ])
    def test_routine_verification_is_recognised(self, analyzer, cmd, verify):
        assert analyzer.is_verification(cmd) is verify, cmd


class TestPrimaryMetricIsCompletionCost:
    """⚠️ **主指標が並列度へ戻っていないこと**（I-103 のコア）。

    🔑 [[feedback-promote-recurring-checks]] の「開示を書く仕事は『無いことの検査』を
    対で置く」＝*主指標を入れ替えた* と書いた以上、**書いた保証をテストで持つ**。
    """

    def _report(self, analyzer, capsys, tmp_path):
        iv = TestIssueIntervals()
        paths = iv._write(tmp_path, [
            iv._resp("a", "2026-08-18T01:00", tools=[("Read", {"file_path": "x"})]),
            iv._commit("b", "2026-08-18T01:01", "fix: 直す（B-001）"),
            iv._resp("c", "2026-08-18T01:02",
                     tools=[("Bash", {"command": "pytest -q"})]),
            iv._commit("d", "2026-08-18T01:03", "fix: 直す（I-002）"),
        ])
        analyzer.report_issues(paths)
        return capsys.readouterr().out

    def test_all_four_primary_metrics_are_reported(self, analyzer, capsys, tmp_path):
        out = self._report(analyzer, capsys, tmp_path)
        for label in ("API往復数", "総入力トークン", "定型検証の往復数",
                      "実装", "探索", "レビュー"):
            assert label in out, label

    def test_parallelism_is_labelled_as_a_secondary_diagnostic(
            self, analyzer, capsys, tmp_path):
        """並列度は出してよいが、**主指標ではないと明示**されていること。"""
        out = self._report(analyzer, capsys, tmp_path)
        lines = out.splitlines()
        i = next(n for n, ln in enumerate(lines) if "平均並列度" in ln)
        assert any("補助診断" in ln for ln in lines[max(i - 1, 0):i + 1]), (
            "並列度が主指標として出ている（I-091 の降格が戻っている）")

    def test_the_numbers_move_with_the_transcript(self, analyzer, tmp_path):
        """⚠️ **構造的に固定されていないこと**（B-077 の型＝動かない指標を作らない）。"""
        iv = TestIssueIntervals()
        for sub in ("a", "b"):
            (tmp_path / sub).mkdir(exist_ok=True)
        cheap = iv._write(tmp_path / "a", [
            iv._commit("b", "2026-08-18T01:01", "fix: 直す（B-001）")])
        pricey = iv._write(tmp_path / "b", [
            iv._resp("x", "2026-08-18T01:00"),
            iv._resp("y", "2026-08-18T01:00"),
            iv._commit("b", "2026-08-18T01:01", "fix: 直す（B-001）")])
        got = [analyzer.per_issue(analyzer.intervals(p)[0])["B-001"]["往復"]
               for p in (cheap, pricey)]
        assert got == [1.0, 3.0]


# ============================================================
# ledger.py ＝ 台帳／ロードマップの「セクションだけを 1 回で取り出す」CLI
# ============================================================
# **なぜ在るか**（2026-08-31・ユーザー決定）＝実測で台帳へのアクセスは
# `Read` 236 + `Grep` 162 ＝ 約 400 呼び出しあり、形はほぼ「Grep で行番号を
# 探す → Read でセクションを取る」の 2 段だった（`experiments/codegraph_scope/`）。
# ⚠️ **見込みは 1〜2%** と分かった上で採っている（桁は変わらない）。
#
# ここで守るのは**切り出しの境界**＝セクションが隣の項目へ溢れる／途中で切れると、
# 「読んだつもりで別の課題を読む」形になり、**素の Read より危ない**。


class TestIssueSection:
    """`issue_section` は 1 つの項目のセクションをちょうど切り出す（純関数）。"""

    LEDGER = _doc(
        "## 未対応",
        "",
        "### ★ B-001: 最初の項目",
        "- ★ **状態**: **未着手**",
        "本文 A",
        "",
        "#### 内訳（小見出しはセクションの一部）",
        "本文 B",
        "",
        "### ★ B-002: 次の項目",
        "- ★ **状態**: **対応中**",
        "本文 C",
        "",
        "## ✅ 済んだもの（アーカイブ）",
        "",
        "### ★ B-003: 済んだ項目",
        "本文 D",
    )

    def test_it_returns_just_that_item(self, hook):
        got = hook.issue_section(self.LEDGER, "B-001")
        assert got[0].startswith("### ★ B-001:")
        assert "本文 A" in got and "本文 B" in got
        assert "本文 C" not in got, "次の項目へ溢れている"

    def test_a_deeper_heading_stays_inside(self, hook):
        got = hook.issue_section(self.LEDGER, "B-001")
        assert any(ln.startswith("#### ") for ln in got), (
            "小見出しでセクションが切れている＝本文の途中で打ち切られる")

    def test_a_shallower_heading_closes_the_section(self, hook):
        """アーカイブ見出し（H2）で閉じる＝セクションが台帳の末尾まで伸びない。"""
        got = hook.issue_section(self.LEDGER, "B-002")
        assert "本文 C" in got
        assert not any("アーカイブ" in ln for ln in got)
        assert "本文 D" not in got

    def test_it_finds_items_in_the_archive_too(self, hook):
        assert "本文 D" in hook.issue_section(self.LEDGER, "B-003")

    def test_an_unknown_id_is_empty_not_wrong(self, hook):
        """⚠️ **無い ID に「それらしいセクション」を返さない**＝取り違えが一番害が大きい。"""
        assert hook.issue_section(self.LEDGER, "B-999") == []

    def test_a_duplicated_id_returns_both(self, hook):
        """同じ ID が 2 か所にある事故（`duplicate_ids` の由来）を握り潰さない。"""
        dup = _doc(
            "### ★ B-072: 未対応セクションのほう",
            "本文 X",
            "",
            "## ✅ アーカイブ",
            "### ★ B-072: アーカイブのほう",
            "本文 Y",
        )
        got = hook.issue_section(dup, "B-072")
        assert "本文 X" in got and "本文 Y" in got, (
            "片方だけ返すと、衝突しているのに 1 件に見える")

    def test_the_real_ledger_yields_a_known_item(self, hook):
        """実データでも動く（合成だけで通す検査にしない）。"""
        lines = hook._issue_lines()
        if not lines:
            pytest.skip("ISSUES.md が無い")
        ids = hook.issue_id_headings(lines)
        assert ids, "台帳に項目が 1 件も無い"
        body = hook.issue_section(lines, ids[0])
        assert body and ids[0] in body[0]


class TestRoadmapSection:
    """`roadmap_section` は版の H2 セクションをちょうど切り出す（純関数）。"""

    ROADMAP = _doc(
        "# ロードマップ",
        "",
        "## 現在地",
        "表の行",
        "",
        "## 🔜 3.1 — 配布の信頼性（**次の版**）",
        "3.1 の本文",
        "",
        "### 3.1 の中の小見出し",
        "小見出しの本文",
        "",
        "## 3.2 — サポート性",
        "3.2 の本文",
    )

    def test_it_returns_just_that_version(self, memcheck):
        got = memcheck.roadmap_section(self.ROADMAP, "3.1")
        assert got[0].startswith("## 🔜 3.1")
        assert "3.1 の本文" in got and "小見出しの本文" in got
        assert "3.2 の本文" not in got, "次の版へ溢れている"

    def test_an_absent_version_is_empty(self, memcheck):
        assert memcheck.roadmap_section(self.ROADMAP, "9.9") == []

    def test_it_does_not_match_a_version_merely_mentioned(self, memcheck):
        """⛔ **見出しに版の字が含まれるかで見てはいけない**（check 17 で踏んだ穴）。

        「§次のマイナー」の見出しが本文で 2.9 を名指ししていても、2.9 のセクションではない。
        """
        rm = _doc(
            "## 🆕 次のマイナー（番号未定）＝**2026-08-14 に §2.9 を切って器を再設置**",
            "器の本文",
            "",
            "## 2.9 — 本物の 2.9",
            "2.9 の本文",
        )
        got = memcheck.roadmap_section(rm, "2.9")
        assert "2.9 の本文" in got
        assert "器の本文" not in got, "版を名指ししただけの見出しに化けている"

    def test_the_real_roadmap_yields_the_current_version(self, memcheck):
        path = memcheck.MEM_DIR / "project_roadmap.md"
        if not path.exists():
            pytest.skip("ロードマップが無い")
        lines = path.read_text(encoding="utf-8").splitlines()
        versions = {v for v in (memcheck._heading_version(ln)
                                for ln in lines if ln.startswith("## ")) if v}
        assert versions, "版を宣言する H2 見出しが 1 つも無い"
        one = sorted(versions)[0]
        assert memcheck.roadmap_section(lines, one), f"§{one} のセクションが取れない"


class TestIntakeReviewNudge:
    """新しい版の最初の作業＝着手前の在庫精査の合図（2026-09-10 ルール化）。

    鳴るのは「正式のまま」と「alpha」だけ・確定した作業順の見出しが在れば黙る。
    """

    BEFORE = _doc(
        "## 🔜 3.3 — 経路と依存の耐性（**次の版**）",
        "本文",
        "## ✅ 3.2（リリース済み）",
    )
    DRAFT = BEFORE + ["### 🧭 3.3 の作業順（2026-09-10 案・ユーザー承認待ち）"]
    CONFIRMED = BEFORE + ["### 🧭 3.3 の作業順（2026-09-10 確定・着手前の在庫精査で組んだ）"]

    @pytest.mark.parametrize("ver", ["3.2", "3.3a1", "3.3a2"])
    def test_it_rings_until_the_order_is_confirmed(self, hook, ver):
        for rm in (self.BEFORE, self.DRAFT):
            got = hook.intake_review_nudge(ver, rm)
            assert "在庫精査" in got and "3.3" in got, (ver, got)

    @pytest.mark.parametrize("ver", ["3.2", "3.3a1"])
    def test_a_confirmed_order_silences_it(self, hook, ver):
        assert hook.intake_review_nudge(ver, self.CONFIRMED) == ""

    @pytest.mark.parametrize("ver", ["3.3b1", "3.3RC2"])
    def test_beta_and_rc_are_silent(self, hook, ver):
        """b/RC で鳴っても手遅れ＝鳴り続けるだけの壊れ方②になる。"""
        assert hook.intake_review_nudge(ver, self.BEFORE) == ""

    def test_another_versions_confirmed_order_does_not_count(self, hook):
        rm = self.BEFORE + ["### 🧭 3.2 の作業順（2026-09-05 確定・着手前の在庫精査で組んだ）"]
        assert "在庫精査" in hook.intake_review_nudge("3.2", rm)

    def test_the_released_version_still_marked_next_is_left_to_check_17(self, hook):
        """出した版が 🔜 のまま＝セクションの並べ替えの漏れ。そちらのゲートの管轄なので二重に鳴らさない。"""
        rm = _doc("## 🔜 3.2 — サポート性（**次の版**）", "本文")
        assert hook.intake_review_nudge("3.2", rm) == ""

    def test_an_unnumbered_next_version_still_rings(self, hook):
        """次の版が番号未定（🔜 のセクションが無い）でも、精査そのものは要る。"""
        got = hook.intake_review_nudge("3.2", _doc("## ✅ 3.2（リリース済み）"))
        assert "在庫精査" in got


# ===========================================================================
# I-128: 退避（`.claude/mirror_memory.py`）— 「意図しない移行」に耐えるためのゲート
# ===========================================================================

_MIRROR_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "mirror_memory.py"))


def _load_mirror():
    """`.claude/mirror_memory.py` を単体モジュールとして読み込む。"""
    spec = importlib.util.spec_from_file_location("_mirror_memory", _MIRROR_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_mirror_memory"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def mirror():
    if not os.path.exists(_MIRROR_PATH):
        pytest.skip(structural_skip(".claude/mirror_memory.py は git-ignore（CI には無い）"))
    return _load_mirror()


class TestBackupTargets:
    """**何を退避するか**は散文でなくここで固定する。

    🔴 **穴の実例（2026-09-05・I-128）**＝[[project-dev-env-roadmap]] のステージ 1 の
    棚卸し表は `.git/hooks` を「**clone に来ない**」と 🔴 で印していたのに、
    `BACKUP_TARGETS` には入っていなかった。**棚卸し（散文）と実装が食い違っても
    誰も気づかない**＝退避は「動かなかったこと」が見えないので、ここへ落とす。
    """

    def test_it_carries_the_git_hooks(self, mirror):
        """🔴 `pre-commit` / `pre-push` は clone に来ない＝失うと再構成が要る。"""
        rels = [rel for rel, _name in mirror.BACKUP_TARGETS]
        assert os.path.join(".git", "hooks") in rels

    def test_the_hooks_are_not_stored_under_a_dot_git_name(self, mirror):
        """⛔ 箱の中に `.git/` を作ると git が箱を壊れた作業ツリーと誤認する。"""
        for rel, name in mirror.BACKUP_TARGETS:
            if rel == os.path.join(".git", "hooks"):
                assert not name.startswith(".git")

    def test_it_carries_the_git_identity(self, mirror):
        """🔴 `.git/config` は **git の身元がここにしか無い**（global は未設定）。

        無いと新しい clone で `Author identity unknown` になり commit が止まる。
        2026-09-05 に凍結リポを建てたときに実際に踏んだ。
        """
        rels = [rel for rel, _name in mirror.BACKUP_TARGETS]
        assert os.path.join(".git", "config") in rels

    def test_it_carries_the_qa_stamps(self, mirror):
        rels = [rel for rel, _name in mirror.BACKUP_TARGETS]
        assert ".qa" in rels

    def test_it_still_carries_the_four_originals(self, mirror):
        """既存 4 点を落としていないこと（拡張のついでに減らさない）。"""
        rels = [rel for rel, _name in mirror.BACKUP_TARGETS]
        for rel in ("ISSUES.md", "issue_evidence", ".claude", "tools"):
            assert rel in rels

    def test_it_does_not_carry_what_can_be_regenerated(self, mirror):
        """⛔ 再取得・再生成できるものは運ばない（同期を重くしていた正体）。"""
        rels = [rel for rel, _name in mirror.BACKUP_TARGETS]
        for rel in ("terrain_cache", "results", "venv", "dist", "build"):
            assert rel not in rels

    def test_build_leftovers_are_skipped(self, mirror):
        assert ".pyc" in mirror.SKIP_SUFFIX
        assert ".sample" in mirror.SKIP_SUFFIX, "git が作る雛形まで運んでいる"

    def test_nested_worktrees_are_not_carried(self, tmp_path, mirror, monkeypatch):
        """⛔ `.git` を持つフォルダ（リンクされたワークツリー）は運ばない（B-340）。

        🔴 **実例（2026-09-27〜10-12）**＝`.claude/worktrees/relay-3.8-stage5` を運んだ
        まま元のワークツリーが消え、凍結リポに残った `.git`（`gitdir:` が消えた先を
        指す）のせいで `git add -A` が 15 日失敗し続けた。
        """
        src = tmp_path / "repo"
        wt = src / ".claude" / "worktrees" / "relay"
        wt.mkdir(parents=True)
        (wt / ".git").write_text("gitdir: D:/nowhere/.git/worktrees/relay\n", encoding="utf-8")
        (wt / "main.py").write_text("x\n", encoding="utf-8")
        (src / ".claude" / "keep.py").write_text("y\n", encoding="utf-8")
        monkeypatch.setattr(mirror, "REPO_DIR", str(src))
        monkeypatch.setattr(mirror, "BACKUP_TARGETS", ((".claude", ".claude"),))

        dest = tmp_path / "box"
        mirror._copy_into(str(dest))

        assert (dest / ".claude" / "keep.py").is_file(), "ふつうのファイルまで落とした"
        assert not (dest / ".claude" / "worktrees" / "relay").exists(), "ワークツリーを運んだ"

    def test_it_carries_the_field_data_outside_the_tree(self, mirror):
        """🔴 実測の記録は作業ツリーの外にあり、取り直せない（2026-10-22 に退避の網から外れていた）。"""
        names = [name for _src, name in mirror.OUTSIDE_TARGETS]
        assert "field-data" in names
        assert "radiosim-refs" in names
        for src, _name in mirror.OUTSIDE_TARGETS:
            assert os.path.dirname(src) == os.path.dirname(mirror.REPO_DIR), "作業ツリーの隣から導いていない"

    def test_outside_targets_go_to_the_box_but_not_the_freeze(self, tmp_path, mirror, monkeypatch):
        """⛔ 外のフォルダは OneDrive の箱にだけ運ぶ＝凍結リポ（git の履歴）には入れない。"""
        outside = tmp_path / "field-data"
        outside.mkdir()
        (outside / "obs.ubx").write_bytes(b"\xb5b")
        box, freeze = tmp_path / "OneDrive" / "box", tmp_path / "freeze"
        monkeypatch.setattr(mirror, "REPO_DIR", str(tmp_path / "repo"))
        monkeypatch.setattr(mirror, "BACKUP_TARGETS", ())
        monkeypatch.setattr(mirror, "OUTSIDE_TARGETS", ((str(outside), "field-data"),))
        monkeypatch.setattr(mirror, "BACKUP_DIR", str(box))
        (tmp_path / "OneDrive").mkdir()

        mirror._backup()
        mirror._copy_into(str(freeze), mirror.FREEZE_SKIP_SUFFIX)

        assert (box / "field-data" / "obs.ubx").is_file(), "箱へ運んでいない"
        assert not (freeze / "field-data").exists(), "凍結へ運んだ"


class TestFreezeGuard:
    """🔴 **凍結リポへの push は取り違えると公開事故になる。**

    製品リポ `kumahide/radiosim` は **public**。退避一式（課題台帳・メモリ）は
    git 管理外にする判断のもとで書かれているので、間違って製品リポへ push すると
    **その判断ごと壊れる**。⇒ ゲートをコメントでなくここで固定する
    （[[feedback-radiosim-rules]]「実行時制約はコメントでなくテストで表現する」）。
    """

    def test_the_target_is_not_the_public_product_repo(self, mirror):
        assert mirror.FREEZE_SLUG != "kumahide/radiosim"
        assert mirror.FREEZE_SLUG.endswith("-backup")

    def _tiny_repo(self, tmp_path, mirror, monkeypatch, remote_url):
        """小さな git リポを建て、そこを凍結先に差し替える。

        ⚠️ **答えだけ固定して副作用は残す**＝退避対象は `ISSUES.md` 1 点に絞るが、
        コピーそのものは本物を走らせる（[[feedback-radiosim-rules]]）。
        """
        subprocess.run(["git", "init", "-b", "main", "-q", str(tmp_path)], check=True)
        subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "t"], check=True)
        subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "t@e"], check=True)
        subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", remote_url],
                       check=True)
        monkeypatch.setattr(mirror, "FREEZE_DIR", str(tmp_path))
        monkeypatch.setattr(mirror, "BACKUP_TARGETS", (("ISSUES.md", "ISSUES.md"),))
        return tmp_path

    def test_it_refuses_to_push_to_the_product_repo(self, tmp_path, mirror, monkeypatch):
        """⛔ remote が凍結リポでなければ **commit までで止まる**（push しない）。"""
        # ⛔ **到達しないホストを使う。** 本物の `github.com/kumahide/radiosim` を
        # 書くと、**ゲートが壊れた瞬間にこのテストが public リポへ退避一式を push する**
        # ＝守るはずの事故をテストが起こす。名前だけ製品リポに似せて、宛先は死なせる。
        box = self._tiny_repo(tmp_path, mirror, monkeypatch,
                              "https://example.invalid/kumahide/radiosim.git")
        note = mirror._freeze()
        assert "push 中止" in note, f"取り違え先へ push しかけている: {note!r}"
        # commit は残る＝直せば次回送られる（止めても失わない）。
        log = subprocess.run(["git", "-C", str(box), "log", "--oneline"],
                             capture_output=True, text=True,
                             encoding="utf-8", errors="replace")
        assert log.stdout.strip(), "止めたついでにコミットまで捨てている"

    def test_it_is_silent_when_the_freeze_repo_is_absent(self, tmp_path, mirror, monkeypatch):
        """未配線の機械（CI・他マシン）では黙る＝セッションを妨げない。"""
        monkeypatch.setattr(mirror, "FREEZE_DIR", str(tmp_path / "nope"))
        assert mirror._freeze() == ""

    def test_regenerable_diffs_stay_out_of_the_freeze(self, mirror):
        """`.qa/**/*.diff` は git から再生成できる＝巡ごとに膨らませない。"""
        assert ".diff" in mirror.FREEZE_SKIP_SUFFIX


class TestAppVersionFollowsMain:
    """「いまの版」は main の先端（B-319）＝関連アプリのブランチの古い `version.py` を読まない。

    🔴 実例＝`feature/field-phase1`（3.5b1）にいるだけで、メモリのゲートが「現在地表に
    現行版 3.5 の行が無い」と止め、従えば正典が壊れる偽の行を足させていた。
    """

    @staticmethod
    def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
        repo = tmp_path / "repo"
        (repo / "core").mkdir(parents=True)
        run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
        run("init", "-q", "-b", "main")
        run("config", "user.email", "t@example.com")
        run("config", "user.name", "t")
        (repo / "core" / "version.py").write_text('APP_VERSION = "3.9a1"\n', encoding="utf-8")
        run("add", "-A")
        run("commit", "-q", "-m", "main")
        run("checkout", "-q", "-b", "feature/field-phase1")
        (repo / "core" / "version.py").write_text('APP_VERSION = "3.5b1"\n', encoding="utf-8")
        run("commit", "-q", "-am", "old")
        return repo

    def test_a_side_branch_reads_the_version_from_main(self, hook, tmp_path, monkeypatch):
        repo = self._repo(tmp_path)
        monkeypatch.setattr(hook, "ROOT", repo)
        assert hook._app_version() == "3.9a1"

    def test_main_reads_the_working_tree_even_before_the_commit(self, hook, tmp_path, monkeypatch):
        """版を上げた直後（未コミット）でも表を同じ回に直させる＝main では作業ツリー。"""
        repo = self._repo(tmp_path)
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        (repo / "core" / "version.py").write_text('APP_VERSION = "3.9b1"\n', encoding="utf-8")
        monkeypatch.setattr(hook, "ROOT", repo)
        assert hook._app_version() == "3.9b1"

    def test_the_memory_gate_uses_the_same_answer(self, memcheck, monkeypatch):
        sc = memcheck._session_context()
        monkeypatch.setattr(sc, "_app_version", lambda: "3.9a1")
        assert memcheck._current_version() == "3.9a1"
        monkeypatch.setattr(sc, "_app_version", lambda: "?")
        assert memcheck._current_version() is None


class TestBackupHealthDisclosure:
    """**退避が止まっていることを鳴らす**（I-128 の「無いことの検査」）。

    🔴 実例＝2026-09-05 に箱の `ISSUES.md` が **5 日 stale**（新機で書いた 67KB が
    未退避）だったのを、人が偶然尋ねるまで誰も知らなかった。退避系は黙って止まる
    ので、**開示を対で置く**（[[feedback-promote-recurring-checks]]）。

    ⚠️ 新しいゲートは**壊れ方 3 種を全部通す**＝①鳴らない ②毎回鳴る ③違うものを要求する。
    """

    def test_it_says_nothing_when_the_backups_are_fresh(self, hook, tmp_path, monkeypatch):
        """②毎回鳴るゲートにしない＝正常時は無音。"""
        box = tmp_path / "box"
        box.mkdir()
        (box / "ISSUES.md").write_text("x", encoding="utf-8")
        (box / "ISSUES_archive.md").write_text("x", encoding="utf-8")   # I-174 で 2 本
        monkeypatch.setattr(hook, "_ONEDRIVE_BOX", box)
        monkeypatch.setattr(hook, "_FREEZE_BOX", tmp_path / "freeze")
        # 凍結が未配線なら 1 行出るので、そこは配線済みに見せる。
        (tmp_path / "freeze" / ".git").mkdir(parents=True)
        assert hook._backup_health() == []

    def test_it_fires_when_the_archive_is_missing_from_the_box(self, hook, tmp_path, monkeypatch):
        """①アーカイブ（I-174 で分けた 2 本目）が箱に無ければ名指しで鳴る。"""
        box = tmp_path / "box"
        box.mkdir()
        (box / "ISSUES.md").write_text("x", encoding="utf-8")
        monkeypatch.setattr(hook, "_ONEDRIVE_BOX", box)
        monkeypatch.setattr(hook, "_FREEZE_BOX", tmp_path / "freeze")
        (tmp_path / "freeze" / ".git").mkdir(parents=True)
        if not (pathlib.Path(hook.ROOT) / "ISSUES_archive.md").exists():
            pytest.skip("ISSUES_archive.md も git-ignore（CI には存在しない）")
        assert any("ISSUES_archive.md が無い" in m for m in hook._backup_health())

    def test_it_fires_when_the_box_is_stale(self, hook, tmp_path, monkeypatch):
        """①一度も落ちないゲートにしない＝わざと古くして鳴らす。

        🔴 元の側も一時フォルダに置く（B-322）＝実物の `ISSUES.md` と比べると、
        実物を 5 日より前に最後に書いた日には差が負になり、黙って赤になっていた。
        """
        src = tmp_path / "root"
        src.mkdir()
        (src / "ISSUES.md").write_text("x", encoding="utf-8")       # 今の時刻＝新しい側
        box = tmp_path / "box"
        box.mkdir()
        stale = box / "ISSUES.md"
        stale.write_text("x", encoding="utf-8")
        old = time.time() - 5 * 24 * 60 * 60
        os.utime(stale, (old, old))
        monkeypatch.setattr(hook, "ROOT", src)
        monkeypatch.setattr(hook, "_ONEDRIVE_BOX", box)
        monkeypatch.setattr(hook, "_FREEZE_BOX", tmp_path / "freeze")
        (tmp_path / "freeze" / ".git").mkdir(parents=True)
        out = hook._backup_health()
        assert any("OneDrive" in line and "古い" in line for line in out), out

    def test_it_fires_when_onedrive_itself_is_missing(self, hook, tmp_path, monkeypatch):
        """🔴 `_backup()` が黙って `return ""` する条件そのものを鳴らす。"""
        monkeypatch.setattr(hook, "_ONEDRIVE_BOX", tmp_path / "nowhere" / "box")
        monkeypatch.setattr(hook, "_FREEZE_BOX", tmp_path / "freeze")
        (tmp_path / "freeze" / ".git").mkdir(parents=True)
        out = hook._backup_health()
        assert any("黙って止まっている" in line for line in out), out

    def test_it_fires_when_the_freeze_repo_is_not_wired(self, hook, tmp_path, monkeypatch):
        box = tmp_path / "box"
        box.mkdir()
        (box / "ISSUES.md").write_text("x", encoding="utf-8")
        monkeypatch.setattr(hook, "_ONEDRIVE_BOX", box)
        monkeypatch.setattr(hook, "_FREEZE_BOX", tmp_path / "absent")
        out = hook._backup_health()
        assert any("未配線" in line for line in out), out

    def test_freeze_lines_name_which_repo_they_are_about(self, hook, tmp_path, monkeypatch):
        """I-133①: 「凍結:」の1行だけでは製品リポの話と区別がつかない＝パスを書く。"""
        box = tmp_path / "box"
        box.mkdir()
        (box / "ISSUES.md").write_text("x", encoding="utf-8")
        monkeypatch.setattr(hook, "_ONEDRIVE_BOX", box)
        freeze = tmp_path / "freeze"
        subprocess.run(["git", "init", str(freeze)], capture_output=True, check=True)
        old_ts = "946684800 +0000"  # 2000-01-01 ＝確実に BACKUP_STALE_SEC より古い
        subprocess.run(
            ["git", "-C", str(freeze), "commit", "--allow-empty", "-m", "x"],
            capture_output=True, check=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                 "GIT_AUTHOR_DATE": old_ts, "GIT_COMMITTER_DATE": old_ts},
        )
        monkeypatch.setattr(hook, "_FREEZE_BOX", freeze)
        out = hook._backup_health()
        stale_lines = [line for line in out if "最後のコミット" in line]
        assert stale_lines and str(freeze) in stale_lines[0], out

    def test_it_fires_when_the_freeze_repo_has_no_origin_main_to_count_against(
        self, hook, tmp_path, monkeypatch,
    ):
        """I-133②: `origin/main` を数えられないとき黙って素通りしない。"""
        box = tmp_path / "box"
        box.mkdir()
        (box / "ISSUES.md").write_text("x", encoding="utf-8")
        monkeypatch.setattr(hook, "_ONEDRIVE_BOX", box)
        freeze = tmp_path / "freeze"
        subprocess.run(["git", "init", str(freeze)], capture_output=True, check=True)
        subprocess.run(
            ["git", "-C", str(freeze), "commit", "--allow-empty", "-m", "x"],
            capture_output=True, check=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
        )
        monkeypatch.setattr(hook, "_FREEZE_BOX", freeze)
        out = hook._backup_health()
        assert any("参照が無い" in line and str(freeze) in line for line in out), out


class TestBackupWiring:
    """**この機械で実際に配線されているか**（設定と実物の突き合わせ）。

    🔴 穴の実例＝退避が `SessionEnd` 1 本にしか乗っておらず、**セッションが正常に
    終わらないと運ばれない**。機械が突然死ぬとき最後のセッションもたいてい正常
    終了していない＝**鮮度が一番落ちた瞬間に退避が要る**。
    """

    def _settings(self):
        path = pathlib.Path(_HOOK_DIR) / "settings.local.json"
        if not path.exists():
            pytest.skip(structural_skip("settings.local.json は git-ignore"))
        return json.loads(path.read_text(encoding="utf-8"))

    def _commands(self, event):
        hooks = self._settings().get("hooks", {})
        return [h["command"] for block in hooks.get(event, []) for h in block["hooks"]]

    def test_the_backup_runs_at_session_start_too(self):
        """⛔ `SessionEnd` だけに乗せない＝異常終了ぶんが次の起動で埋まるように。"""
        cmds = self._commands("SessionStart")
        assert any("mirror_memory.py" in c for c in cmds), cmds

    def test_the_backup_still_runs_at_session_end(self):
        cmds = self._commands("SessionEnd")
        assert any("mirror_memory.py" in c for c in cmds), cmds

    def test_the_freeze_remote_points_at_the_backup_repo(self, mirror):
        """実物の remote が凍結リポを向いているか（向いていなければ push は起きない）。"""
        if not os.path.isdir(os.path.join(mirror.FREEZE_DIR, ".git")):
            pytest.skip(structural_skip("凍結リポはこの機械に無い"))
        url = subprocess.run(
            ["git", "-C", mirror.FREEZE_DIR, "remote", "get-url", "origin"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        ).stdout.strip()
        assert mirror.FREEZE_SLUG in url, url


def test_real_ledger_has_exactly_the_expected_sections():
    """台帳の H2 が決まった節**だけ**・この順であること（本体とアーカイブの 2 本・I-174）。

    🔴 **2026-09-06 に実際に壊れていた**＝過去のセッションが本文を heredoc 経由で
    書いたため `\n` が改行に化け、`"\n## 用語\n"` という**文字列リテラルの中身**が
    行頭の `## 用語` として落ちた。Markdown は見出しと読むので、**そこから下の
    224 項目が「改善案」セクションの外**へ出た（[[feedback-shell-and-scripts]]）。
    誰も見ていなかったので、ユーザーが目で気づくまで残った。

    ⚠️ **本体の H2 に「アーカイブ」の字を入れない**＝`misplaced_open_items()` はその見出し
    以降を全部アーカイブ扱いにするので、**本体の未対応まで「誤置」と鳴る**（2026-09-06 に
    同じ形で 3 件が偽で鳴っていた）。アーカイブの置き場は `ledger_lines()` が本体の後ろへ
    連結するアーカイブ側の先頭の H2 だけ。
    """
    root = pathlib.Path(_HOOK_DIR).resolve().parent
    main, arch = root / "ISSUES.md", root / "ISSUES_archive.md"
    if not main.exists():
        pytest.skip("ISSUES.md も git-ignore（CI には存在しない）")
    assert arch.exists(), "本体はあるのにアーカイブが無い"
    heads = [ln for ln in main.read_text(encoding="utf-8").splitlines() if ln.startswith("## ")]
    assert len(heads) == 4, f"本体の H2 が 4 つでない（本文の字が見出しに化けていないか）: {heads}"
    assert "一覧" in heads[0] and "バグ" in heads[1], heads
    assert "改善案" in heads[2] and "ひな形" in heads[3], heads
    assert not any("アーカイブ" in h for h in heads), heads
    aheads = [ln for ln in arch.read_text(encoding="utf-8").splitlines() if ln.startswith("## ")]
    assert len(aheads) == 3, f"アーカイブの H2 が 3 つでない: {aheads}"
    assert "アーカイブ" in aheads[0] and "バグ" in aheads[0], aheads
    assert "アーカイブ" in aheads[1] and "改善案" in aheads[1], aheads


# ============================================================
# 本文と description の言語（I-172）
# ============================================================
_LANG_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "language_gate.py"))


@pytest.fixture(scope="module")
def langgate():
    """`.claude/language_gate.py` を単体モジュールとして読み込む。"""
    if not os.path.exists(_LANG_PATH):
        pytest.skip(structural_skip(".claude/ は git-ignore（CI には存在しない）。"))
    spec = importlib.util.spec_from_file_location("_language_gate", _LANG_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_language_gate"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestLanguageGate:
    """**英文だけを拾い、日本語の技術文は拾わない**こと（線は 2026-09-23 の実測 5,067 件で引いた）。

    ⚠️ ここが緩むと、英単語の多い日本語の報告まで書き直させるゲートになり、確実に
    無視される（[[feedback-promote-recurring-checks]] の「毎回鳴る」壊れ方）。
    """

    # ---- 英文＝拾う（会話の記録にあった実例）--------------------------------
    @pytest.mark.parametrize("text", [
        "Clean. Let's also confirm the ledger tests pass against the updated ISSUES.md/roadmap:",
        "I'll continue with docs/roadmap updates while the background test run finishes.",
        "Hook tests pass (421) and the memory checks come back clean. Recording the result in I-171.",
        "Now let's commit.",                          # 短い一言（②で拾う）
        "Now update `_refresh_common_from_launcher`:",
        "The Help menu now shows the new item. Let's click it to confirm the dialog opens.",
        "Both fixes are committed. Full test suite passed.\n\n**残っている作業**＝段9",
    ])
    def test_english_is_caught(self, langgate, text):
        assert langgate.english_evidence(text), text

    # ---- 日本語＝拾わない ---------------------------------------------------
    @pytest.mark.parametrize("text", [
        "BEFORE、症状が**きれいに出ています** — 見出しが「RadioSim Pro □□□」。AFTER も確認します。",
        "表示機フルスイートは HEAD (`38b40ec`) で緑（2525 collected / 1 skip）。Codex docs レビューの完了を待ちます。",
        "Galileo High Accuracy Service と AWS Open Data Terrain Tiles を比べます。",  # 固有名詞
        "画面の文言は \"Open the results folder for this run\" のままです。",            # 引用
        "エラーは「An Application Control policy has blocked this file」でした。",
        "次のコードです。\n```python\n# Now let's do the thing for all of them\nx = 1\n```\n以上です。",
        "[feedback_writing.md](C:/Users/kuma/.claude/memory/feedback_writing.md) を直しました。",
        "OK",
    ])
    def test_japanese_is_not_caught(self, langgate, text):
        assert not langgate.english_evidence(text), langgate.english_evidence(text)

    # ---- ターンの切り出しと判定 ----------------------------------------------
    @staticmethod
    def _log(*entries):
        return [json.dumps(e, ensure_ascii=False) for e in entries]

    @staticmethod
    def _user(text):
        return {"type": "user", "message": {"content": text}}

    @staticmethod
    def _said(text):
        return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}

    def test_only_the_current_turn_is_judged(self, langgate):
        lines = self._log(
            self._said("Earlier turn was all in English, sorry about that."),
            self._user("次をお願いします"),
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}},
            self._said("確認しました。"),
        )
        assert langgate.turn_texts(lines) == ["確認しました。"]

    def test_english_final_asks_for_a_rewrite(self, langgate):
        reason = langgate.verdict(["確認します。", "All done. The tests pass and the file is updated."])
        assert reason and "締めの報告が英語" in reason

    def test_english_midway_is_reported_even_if_final_is_japanese(self, langgate):
        reason = langgate.verdict(["Now let's run the tests.", "テストは通りました。"])
        assert reason and "途中経過に英語の文が 1 件" in reason

    def test_japanese_turn_passes(self, langgate):
        assert langgate.verdict(["まず読みます。", "`pytest` は 421 件通りました。"]) is None

    def test_final_from_payload_is_not_counted_twice(self, langgate):
        assert langgate.verdict(["完了しました。"], final="完了しました。") is None

    def _run(self, payload):
        proc = subprocess.run([sys.executable, _LANG_PATH], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
        return proc.stdout

    def test_blocks_through_the_hook(self, langgate, tmp_path):
        log = tmp_path / "t.jsonl"
        log.write_text("\n".join(self._log(self._user("お願いします"),
                                           self._said("Everything is done and the tests pass."))),
                       encoding="utf-8")
        out = json.loads(self._run({"transcript_path": str(log)}))
        assert out["decision"] == "block"

    def test_second_stop_never_blocks(self, langgate, tmp_path):
        """書き直しがまた英語でも、無限に回さない。"""
        log = tmp_path / "t.jsonl"
        log.write_text("\n".join(self._log(self._user("お願いします"),
                                           self._said("Everything is done and the tests pass."))),
                       encoding="utf-8")
        assert self._run({"transcript_path": str(log), "stop_hook_active": True}) == ""

    def test_broken_input_never_blocks(self, langgate):
        assert self._run({"transcript_path": "Z:/no/such/file.jsonl"}) == ""


class TestDescriptionIsJapanese:
    """description はユーザーの画面に出る＝日本語のみ通す（正当な英語の例は 0 件）。"""

    @pytest.mark.parametrize("desc", ["Run memory checks", "git status", ""])
    def test_english_or_empty_is_denied(self, detours, desc):
        assert detours.check_description(desc)[0] == "deny"

    @pytest.mark.parametrize("desc", ["作業ツリーの状態を見る", "git の状態を見る", "Grep で探す"])
    def test_japanese_passes(self, detours, desc):
        assert detours.check_description(desc) is None


def test_language_gate_is_wired_into_stop():
    """配線されていないゲートは無いのと同じ（`settings.local.json` の Stop に載っていること）。"""
    path = os.path.abspath(os.path.join(_HOOK_DIR, "settings.local.json"))
    if not os.path.exists(path):
        pytest.skip(structural_skip(".claude/ は git-ignore（CI には存在しない）。"))
    with open(path, encoding="utf-8") as f:
        hooks = json.load(f).get("hooks", {})
    commands = [h.get("command", "") for g in hooks.get("Stop", []) for h in g.get("hooks", [])]
    assert any("language_gate.py" in c for c in commands), commands
    shown = [h.get("statusMessage", "") for ev in hooks.values() for g in ev for h in g.get("hooks", [])]
    english = [s for s in shown if s and not re.search(r"[\u3040-\u30ff\u3400-\u9fff]", s)]
    assert not english, f"画面に出る statusMessage が英語: {english}"


# ============================================================
# 経営者に会話を閉じる作業を頼む文（O-031）
# ============================================================
_CLOSE_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "close_request_gate.py"))


@pytest.fixture(scope="module")
def closegate():
    """`.claude/close_request_gate.py` を単体モジュールとして読み込む。"""
    if not os.path.exists(_CLOSE_PATH):
        pytest.skip(structural_skip(".claude/ は git-ignore（CI には存在しない）。"))
    spec = importlib.util.spec_from_file_location("_close_request_gate", _CLOSE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_close_request_gate"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestCloseRequestGate:
    """**経営者に会話を閉じる作業を頼む文だけを拾い、窓口が自分で閉じる文・課題を閉じる文は拾わない**
    こと（線は 2026-11-07 の実測＝会話の記録 449 本で 42 件・本物 41 件）。"""

    # ---- 拾う（会話の記録にあった実例・型ごと）--------------------------------
    @pytest.mark.parametrize("kind, text", [
        ("依頼", "お手数ですが、サイドバーから「窓口 34 本目」を閉じてください。"),
        ("依頼", "56 本目を左の一覧から閉じていただけますか？"),
        ("依頼", "28 本目をサイドバーから閉じてもらえますか？"),
        ("依頼の予告", "もし閉じる操作が止められたら、26 本目が経営者に閉じるよう頼みます。"),
        ("依頼の予告", "評価者の会話を閉じるお願いは前の番でしてあります。"),
        ("問い", "このセッションはここで閉じていただいて大丈夫です。"),
        ("問い", "57 本目を閉じますか？"),
        ("手順", "残りの会話は、サイドバーで右クリックして閉じる形です。"),
    ])
    def test_request_is_caught(self, closegate, kind, text):
        found = closegate.evidence(text)
        assert found and found[0][0] == kind, (kind, found)

    # ---- 拾わない --------------------------------------------------------
    @pytest.mark.parametrize("text", [
        "最初に、自分を切り離してから 57 本目を閉じます。",                   # 窓口が自分で閉じる
        "古い窓口を閉じるのは新しい窓口の仕事で、経営者に閉じさせない。",     # 規則の説明
        "`B-356` を閉じてよいかを問います。",                                  # 課題（会話を指す語が無い）
        "I-252 はこれを確かめてから閉じます。",
        "57 本目の「サイドバーから 56 本目を閉じてください」という文を是正した。",  # 引用
        "57 本目は閉じられていません（画面に開いている）。次の番の頭でやり直します。",
        "",
    ])
    def test_own_closing_is_not_caught(self, closegate, text):
        assert not closegate.evidence(text), closegate.evidence(text)

    def test_session_word_in_previous_sentence_counts(self, closegate):
        assert closegate.evidence("窓口 56 本目がまだ残っています。お手すきのときに閉じてください。")

    # ---- ターンの切り出し（wrap_up の問いを含む）------------------------------
    @staticmethod
    def _log(*entries):
        return [json.dumps(e, ensure_ascii=False) for e in entries]

    @staticmethod
    def _wrap(ask, recap="済みました。"):
        return {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up", "input": {"ask": ask, "recap": recap}}]}}

    def test_wrap_up_ask_is_judged(self, closegate):
        lines = self._log({"type": "user", "message": {"content": "承認する"}},
                          self._wrap("56 本目を左の一覧から閉じていただけますか？"))
        assert closegate.verdict(closegate.turn_texts(lines))

    def test_only_the_current_turn_is_judged(self, closegate):
        lines = self._log(self._wrap("32 本目を閉じてもらえますか？"),
                          {"type": "user", "message": {"content": "はい"}},
                          {"type": "assistant", "message": {"content": [
                              {"type": "text", "text": "32 本目は自分で閉じました。"}]}})
        assert closegate.verdict(closegate.turn_texts(lines)) is None

    def _run(self, payload):
        proc = subprocess.run([sys.executable, _CLOSE_PATH], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
        return proc.stdout

    def test_blocks_through_the_hook(self, closegate, tmp_path):
        log = tmp_path / "t.jsonl"
        log.write_text("\n".join(self._log({"type": "user", "message": {"content": "お願いします"}})),
                       encoding="utf-8")
        out = json.loads(self._run({"transcript_path": str(log),
                                    "last_assistant_message": "サイドバーから 57 本目を閉じてください。"}))
        assert out["decision"] == "block" and "set_pinned" in out["reason"]

    def test_reads_utf8_stdin_without_io_encoding(self, closegate):
        """フックは `PYTHONIOENCODING` 無しで起動される＝既定の文字コードで読むと日本語が化けて素通りする。"""
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        env["PYTHONUTF8"] = "0"   # 3.15 は UTF-8 が既定＝配線の `python`（3.14）と同じ読み方にそろえる
        payload = json.dumps({"last_assistant_message": "サイドバーから 57 本目を閉じてください。"},
                             ensure_ascii=False).encode("utf-8")
        proc = subprocess.run([sys.executable, _CLOSE_PATH], input=payload, capture_output=True,
                              env=env, timeout=30)
        assert b'"decision": "block"' in proc.stdout, proc.stdout[:200]

    def test_second_stop_never_blocks(self, closegate):
        assert self._run({"last_assistant_message": "サイドバーから 57 本目を閉じてください。",
                          "stop_hook_active": True}) == ""

    def test_broken_input_never_blocks(self, closegate):
        assert self._run({"transcript_path": "Z:/no/such/file.jsonl"}) == ""


def test_close_request_gate_is_wired_into_stop():
    """配線されていないゲートは無いのと同じ（`settings.local.json` の Stop に載っていること）。"""
    path = os.path.abspath(os.path.join(_HOOK_DIR, "settings.local.json"))
    if not os.path.exists(path):
        pytest.skip(structural_skip(".claude/ は git-ignore（CI には存在しない）。"))
    with open(path, encoding="utf-8") as f:
        hooks = json.load(f).get("hooks", {})
    commands = [h.get("command", "") for g in hooks.get("Stop", []) for h in g.get("hooks", [])]
    assert any("close_request_gate.py" in c for c in commands), commands


# ============================================================
# リレーを起こしたら終わりを見張る（I-230 の③）
# ============================================================
_RELAY_GATE_PATH = os.path.abspath(os.path.join(_HOOK_DIR, "relay_watch_gate.py"))


@pytest.fixture(scope="module")
def relaygate():
    """`.claude/relay_watch_gate.py` を単体モジュールとして読み込む。"""
    if not os.path.exists(_RELAY_GATE_PATH):
        pytest.skip(structural_skip(".claude/ は git-ignore（CI には存在しない）。"))
    spec = importlib.util.spec_from_file_location("_relay_watch_gate", _RELAY_GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_relay_watch_gate"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestRelayWatchGate:
    """**`-Start` の後に見張りが無ければ止め、見張っていれば・起こしていなければ黙る**こと。

    ⚠️ 起こしていないのに鳴るゲートは確実に無視される（[[feedback-promote-recurring-checks]]
    の「毎回鳴る」壊れ方）＝コミットの本文・`-DryRun`・ヒアドキュメントの中は数えない。
    """

    _START = r"& tools\autorun\relay.ps1 -Start -Trips 30"
    _WATCH = r'pwsh -NoProfile -File "D:\dev\radiosim-repo\tools\autorun\relay.ps1" -Watch'

    # ---- 起こした・起こしていないの見分け --------------------------------------
    @pytest.mark.parametrize("command", [
        r"& tools\autorun\relay.ps1 -Start",
        r"& tools\autorun\relay.ps1 -Trips 30 -Start",
        r'pwsh -NoProfile -File "D:\my dev\tools\autorun\relay.ps1" -Start',   # 空白を含むパス（B-314）
        r"git status --short; & tools\autorun\relay.ps1 -Start",              # git の後の別の文
        "cd /d/dev/radiosim-repo && pwsh -File tools/autorun/relay.ps1 -Start",
    ])
    def test_starts_are_recognised(self, relaygate, command):
        assert relaygate.is_start(command), command

    @pytest.mark.parametrize("command", [
        r"& tools\autorun\relay.ps1 -Start -DryRun",
        r"& tools\autorun\relay.ps1 -DryRun",
        r"& tools\autorun\relay.ps1 -Watch",
        r"& tools\autorun\relay.ps1 -Probe",
        'git commit -m "fix: relay.ps1 -Start の出力を直す"',                # コミットの本文
        'git commit -m "a; relay.ps1 -Start も直す"',                        # 引用の中の区切り
        "git commit -F - <<'EOF'\nrelay.ps1 -Start を直す\nEOF",
        "git commit -m @'\nrelay.ps1 -Start を直す\n'@",
        "cd /d/dev && git commit -m \"$(cat <<'EOF'\nrelay.ps1 -Start\nEOF\n)\"",
        r"Get-Content tools\autorun\relay.ps1 | Select-String Start",
    ])
    def test_non_starts_are_ignored(self, relaygate, command):
        assert not relaygate.is_start(command), command

    # ---- 記録からの判定 ------------------------------------------------------
    @staticmethod
    def _call(cid, command, name="PowerShell", background=False):
        inp = {"command": command, "description": "試し"}
        if background:
            inp["run_in_background"] = True
        return {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": cid, "name": name, "input": inp}]}}

    @staticmethod
    def _result(cid, error=False):
        return {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": cid, "content": "x", "is_error": error}]}}

    @staticmethod
    def _lines(*entries):
        return [json.dumps(e, ensure_ascii=False) for e in entries]

    def test_start_without_watch_blocks(self, relaygate):
        reason = relaygate.verdict(self._lines(self._call("a", self._START), self._result("a")))
        assert reason and "見張っていません" in reason
        assert "run_in_background" in reason and "-Watch" in reason, (
            "打つべき呼び出しを出していない＝止めても次の手が分からない")

    def test_background_watch_after_start_passes(self, relaygate):
        lines = self._lines(self._call("a", self._START), self._result("a"),
                            self._call("b", self._WATCH, background=True), self._result("b"))
        assert relaygate.verdict(lines) is None

    def test_watch_through_bash_also_counts(self, relaygate):
        lines = self._lines(self._call("a", self._START),
                            self._call("b", "pwsh -NoProfile -File tools/autorun/relay.ps1 -Watch",
                                       name="Bash", background=True))
        assert relaygate.verdict(lines) is None

    def test_watch_before_the_last_start_does_not_count(self, relaygate):
        """2 回目の `-Start` の後は見張っていない＝3.9 ステージ4 の形。"""
        lines = self._lines(self._call("a", self._START),
                            self._call("b", self._WATCH, background=True),
                            self._call("c", self._START))
        assert relaygate.verdict(lines)

    def test_foreground_watch_counts_only_when_it_returned(self, relaygate):
        """前面の `-Watch` は 2 分で切れる＝切れた呼び出しは見張りにならない。"""
        timed_out = self._lines(self._call("a", self._START),
                                self._call("b", self._WATCH), self._result("b", error=True))
        returned = self._lines(self._call("a", self._START),
                               self._call("b", self._WATCH), self._result("b"))
        assert relaygate.verdict(timed_out)
        assert relaygate.verdict(returned) is None

    def test_monitor_on_the_relay_log_counts(self, relaygate):
        lines = self._lines(self._call("a", self._START),
                            {"type": "assistant", "message": {"content": [
                                {"type": "tool_use", "id": "m", "name": "Monitor",
                                 "input": {"command": r"Get-Content .claude\relay\relay.log -Wait"}}]}})
        assert relaygate.verdict(lines) is None

    def test_no_start_is_silent(self, relaygate):
        lines = self._lines(self._call("a", 'git commit -m "relay.ps1 -Start を直す"'),
                            self._call("b", r"& tools\autorun\relay.ps1 -DryRun"))
        assert relaygate.verdict(lines) is None

    def test_relay_dir_is_carried_into_the_watch_command(self, relaygate):
        lines = self._lines(self._call(
            "a", r'& tools\autorun\relay.ps1 -Start -RelayDir "C:\tmp\my relay"'))
        assert r'-RelayDir "C:\tmp\my relay"' in relaygate.verdict(lines)

    def test_sidechain_starts_are_not_counted(self, relaygate):
        entry = self._call("a", self._START)
        entry["isSidechain"] = True
        assert relaygate.verdict(self._lines(entry)) is None

    # ---- フックとしての出入り -------------------------------------------------
    def _run(self, payload):
        proc = subprocess.run([sys.executable, _RELAY_GATE_PATH], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
        return proc.stdout

    def test_blocks_through_the_hook(self, relaygate, tmp_path):
        log = tmp_path / "t.jsonl"
        log.write_text("\n".join(self._lines(self._call("a", self._START))), encoding="utf-8")
        assert json.loads(self._run({"transcript_path": str(log)}))["decision"] == "block"

    def test_second_stop_never_blocks(self, relaygate, tmp_path):
        log = tmp_path / "t.jsonl"
        log.write_text("\n".join(self._lines(self._call("a", self._START))), encoding="utf-8")
        assert self._run({"transcript_path": str(log), "stop_hook_active": True}) == ""

    def test_broken_input_never_blocks(self, relaygate):
        assert self._run({"transcript_path": "Z:/no/such/file.jsonl"}) == ""

    def test_the_watch_command_matches_relay_ps1(self, relaygate):
        """止めたときに出す呼び出しと、`-Start` が出す呼び出し（`Get-WatchCommand`）が同じ形。"""
        src = pathlib.Path(_HOOK_DIR).parent / "tools" / "autorun" / "relay.ps1"
        body = src.read_text(encoding="utf-8")
        assert '"pwsh -NoProfile -File `"$PSCommandPath`" -Watch"' in body, (
            "relay.ps1 の Get-WatchCommand の形が変わった＝フックの watch_command もそろえる")
        assert relaygate.watch_command().startswith('pwsh -NoProfile -File "')
        assert relaygate.watch_command().endswith('relay.ps1" -Watch')


def test_relay_watch_gate_is_wired_into_stop():
    """配線されていないゲートは無いのと同じ（`settings.local.json` の Stop に載っていること）。"""
    path = os.path.abspath(os.path.join(_HOOK_DIR, "settings.local.json"))
    if not os.path.exists(path):
        pytest.skip(structural_skip(".claude/ は git-ignore（CI には存在しない）。"))
    with open(path, encoding="utf-8") as f:
        hooks = json.load(f).get("hooks", {})
    commands = [h.get("command", "") for g in hooks.get("Stop", []) for h in g.get("hooks", [])]
    assert any("relay_watch_gate.py" in c for c in commands), commands


# ============================================================
# 台帳の 2 本構成・降順・冒頭の一覧（2026-09-23・I-174）
# ============================================================
class TestLedgerSplit:
    def test_本体とアーカイブを連結して読む(self, hook, tmp_path):
        (tmp_path / "ISSUES.md").write_text(_item("B-002", "未着手"), encoding="utf-8")
        (tmp_path / "ISSUES_archive.md").write_text(
            _ARCHIVE_HEAD + "\n\n" + _item("B-001", "済", resp="`abc1234`"), encoding="utf-8")
        lines = hook.ledger_lines(tmp_path)
        assert hook.issue_id_headings(lines) == ["B-002", "B-001"]
        assert hook.next_free_ids(lines) == {"B": "B-003"}
        items, stale, _ = hook.parse_issues(lines)
        assert [i.split("(")[0] for i in items] == ["B-002"] and stale == []
        assert not hook.ledger_archive_missing(tmp_path)

    def test_アーカイブが無いことを鳴らせる(self, hook, tmp_path):
        """本体だけで空き ID を出すと、済んだ番号と衝突する＝欠けたこと自体を検出できること。"""
        (tmp_path / "ISSUES.md").write_text(_item("B-002", "未着手"), encoding="utf-8")
        assert hook.ledger_lines(tmp_path)
        assert hook.ledger_archive_missing(tmp_path)

    def test_本体が無ければ空(self, hook, tmp_path):
        assert hook.ledger_lines(tmp_path) == []
        assert not hook.ledger_archive_missing(tmp_path)

    def test_却下も本体に居残れば未移動として鳴る(self, hook):
        """B-222・I-140 が却下のまま未対応の節に居残っていた（検査が済だけを見ていた）。"""
        _, stale, weak = hook.parse_issues(_doc(_item("B-001", "却下")))
        assert stale == ["B-001"] and weak == []
        _, stale, _ = hook.parse_issues(_doc(_ARCHIVE_HEAD, _item("B-001", "却下")))
        assert stale == []


class TestOrderViolations:
    def test_降順なら黙る(self, hook):
        doc = _doc("## 🐞 バグ", _item("B-003", "未着手"), _item("B-001", "未着手"))
        assert hook.order_violations(doc) == []

    def test_昇順に並んだ側を名指しする(self, hook):
        doc = _doc("## 🐞 バグ", _item("B-001", "未着手"), _item("B-003", "未着手"),
                   _item("B-002", "未着手"))
        assert hook.order_violations(doc) == ["B-003"]

    def test_節と分類ごとに数え直す(self, hook):
        """節が替われば番号は振り出し・B と I は別の列（アーカイブは B→I の順）。"""
        doc = _doc("## 🐞 バグ", _item("B-001", "未着手"),
                   "## 💡 改善案", _item("I-009", "未着手"),
                   _ARCHIVE_HEAD, _item("B-005", "済"), _item("I-008", "済"),
                   _item("B-004", "済"), _item("I-007", "済"))
        assert hook.order_violations(doc) == []

    def test_同じ番号の並びも崩れとして数える(self, hook):
        doc = _doc("## 🐞 バグ", _item("B-002", "未着手"), _item("B-002", "未着手"))
        assert hook.order_violations(doc) == ["B-002"]


class TestLedgerIndex:
    _KNOWN = frozenset({"3.4", "3.6", "4.0"})

    def _rows(self, block):
        return [ln for ln in block if ln.startswith("| ") and not ln.startswith("| ID ")]

    # 列＝ID・重要度・製品・行先・状態・件名（2026-11-05 経営者の指定の順）
    _ID, _SEV, _DEST = 0, 1, 3

    def _cells(self, row):
        return [c.strip() for c in row.strip().strip("|").split(" | ")]

    def test_行き先_状態_ID_の順に並ぶ(self, hook):
        doc = _doc(
            "## 🐞 バグ",
            _item("B-010", "保留（再現待ち）"),
            _item("B-009", "未着手（✅ 3.6 確定）"),
            _item("B-008", "対応中（✅ 3.6 確定）"),
            _item("B-007", "未着手（✅ 4.0 確定）"),
            "## 💡 改善案",
            _item("I-005", "未着手（✅ 3.6 確定）"),
            _ARCHIVE_HEAD, _item("B-001", "済", resp="`abc1234`"), _item("I-001", "却下"),
        )
        block = hook.ledger_index(doc, known=self._KNOWN)
        ids = [self._cells(r)[self._ID] for r in self._rows(block)]
        assert ids == ["B-008", "B-009", "I-005", "B-007", "B-010"]
        assert "閉じた項目（済・却下）2 件" in "\n".join(block)
        assert "（未対応 5 件）" in block[1]

    def test_判定は監査と同じ答えを出す(self, hook):
        """一覧と `assignment_audit` が別の行き先を言い出さないこと（判定は `destination_of` 1 か所）。"""
        doc = _doc(_item("B-003", "未着手（✅ 3.6 確定）"), _item("B-002", "未着手（版割り未決）"),
                   _item("B-001", "未着手"))
        audit = hook.assignment_audit(doc, known=self._KNOWN)
        assert audit["assigned"] == {"3.6": ["B-003"]}
        assert audit["pending"] == ["B-002"] and audit["undeclared"] == ["B-001"]
        cells = [self._cells(r) for r in self._rows(hook.ledger_index(doc, known=self._KNOWN))]
        dest = {c[self._ID]: c[self._DEST] for c in cells}
        assert dest == {"B-003": "3.6", "B-002": "判断待ち", "B-001": "⚠️ 未記入"}

    def test_済んだ版への宣言に印を付ける(self, hook):
        """初回の生成で B-175 が `3.4`（出荷済み）のまま見つかった形。"""
        doc = _doc(_item("B-002", "対応中（行き先＝`3.4`）"), _item("B-001", "未着手（✅ 3.6 確定）"))
        rows = self._rows(hook.ledger_index(doc, known=self._KNOWN, current="3.6a1"))
        got = [(c[self._ID], c[self._DEST]) for c in map(self._cells, rows)]
        assert got == [("B-002", "⚠️ 3.4（済んだ版）"), ("B-001", "3.6")]

    def test_件名の縦棒で表を壊さない(self, hook):
        doc = _doc(_item("B-001", "未着手（✅ 3.6 確定）", title="a | b"))
        row = self._rows(hook.ledger_index(doc, known=self._KNOWN))[0]
        assert row.count(" | ") == 5 and "a ｜ b" in row

    def test_重要度を拾う(self, hook):
        doc = _doc("### ★ B-001: t", "", "- ★ **重要度**: **高**（主要機能）",
                   "- ★ **状態**: 未着手（✅ 3.6 確定）")
        row = self._rows(hook.ledger_index(doc, known=self._KNOWN))[0]
        assert self._cells(row)[self._SEV] == "高"

    def test_差し替えは印の間だけで無ければ最初の節の前へ(self, hook):
        main = ["# 台帳", "", "前書き", "", "## 🐞 バグ", "", "### ★ B-001: t"]
        block = [hook.INDEX_BEGIN, "## 📋 一覧（未対応 1 件）", hook.INDEX_END]
        once = hook.replace_index_block(main, block)
        assert once[:4] == main[:4] and once[4:7] == block and "## 🐞 バグ" in once
        assert hook.current_index_block(once) == block
        newer = [hook.INDEX_BEGIN, "## 📋 一覧（未対応 2 件）", "x", hook.INDEX_END]
        twice = hook.replace_index_block(once, newer)
        assert hook.current_index_block(twice) == newer
        assert len(twice) == len(once) + 1, "印の外を書き換えている"

    def test_一覧の印は項目の読み手に飲まれない(self, hook):
        """1 行で開いて閉じるコメントなので、閉じ忘れの検査も原文の検査も素通りする。"""
        doc = [hook.INDEX_BEGIN, "| 3.6 | B-009 | x | 中 | t |", hook.INDEX_END,
               *_doc(_item("B-001", "未着手"))]
        assert hook.issue_id_headings(doc) == ["B-001"]
        assert hook.unquoted_user_items(doc) == []


def test_real_ledger_index_is_fresh_and_ordered(hook):
    """実データ＝冒頭の一覧が項目と一致し、ID の降順が崩れていないこと（I-174）。

    ⚠️ 落ちたら `python .claude/ledger.py index --write`（一覧）／項目を番号どおりの位置へ（降順）。
    """
    lines = hook.ledger_lines()
    if not lines:
        pytest.skip("ISSUES.md も git-ignore（CI には存在しない）")
    assert hook.order_violations(lines) == []
    fresh = hook.ledger_index(lines, current=hook._app_version())
    assert hook.current_index_block(lines) == fresh, "冒頭の一覧が古い"


# ── I-240＝続いている 🔴 を Stop で 1 回止める ─────────────────────────────
# 凍結の `🔴凍結 add 失敗` が 11 日・72 回出ても誰も動かなかった（B-340）。
# 記録（`red_streak.py`）と門（`red_streak_gate.py`）が約束を守ることを固める。


def _load_red(name):
    path = os.path.abspath(os.path.join(_HOOK_DIR, f"{name}.py"))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def red():
    return _load_red("red_streak")


@pytest.fixture(scope="module")
def red_gate(red):
    return _load_red("red_streak_gate")


_DAY = 86400.0


def _run_days(red, state, ledger, line, days, per_day, source="s"):
    """`days` 日にわたり、1 日 `per_day` 回ずつ同じ 🔴 を記録する。"""
    for d in range(days + 1):
        for _ in range(per_day):
            red.record(source, [line], now=d * _DAY, state_dir=state)
    return red.persisting(now=days * _DAY, state_dir=state, ledger=ledger)


class TestRedStreak:
    """種類の正規化・閾値・起票で黙る・直れば数え直し（I-240）。"""

    def test_key_ignores_counts_dates_and_urls(self, red):
        a = red.key_of(r"🔴 凍結（D:\x）: 最後のコミットから **3 日**")
        b = red.key_of(r"🔴 凍結（D:\x）: 最後のコミットから **12 日**")
        assert a == b and a
        c = red.key_of("CI(main): 🔴 赤（failure） / 2026-10-10 / https://github.com/a/runs/1")
        d = red.key_of("CI(main): 🔴 赤（failure） / 2026-10-12 / https://github.com/a/runs/9")
        assert c == d and "http" not in c

    def test_rises_only_when_both_days_and_count_reach(self, red, tmp_path):
        ledger = tmp_path / "ISSUES.md"
        ledger.write_text("", encoding="utf-8")
        line = "🔴凍結 add 失敗"
        for sub in "bcd":
            (tmp_path / sub).mkdir()
        # 回数だけ（2 日・1 日 3 回＝9 回）では上がらない
        assert _run_days(red, tmp_path / "b", ledger, line, 2, 3) == []
        # 両方そろう（4 日・1 日 1 回＝0〜4 日目で 5 回）
        got = _run_days(red, tmp_path / "c", ledger, line, 4, 1)
        assert [(k, d, c) for k, d, c in got] == [(red.key_of(line), 4, 5)]
        # 日数だけ（3 日・1 日 1 回＝4 回）では上がらない
        assert _run_days(red, tmp_path / "d", ledger, line, 3, 1) == []

    def test_vanished_red_starts_over(self, red, tmp_path):
        ledger = tmp_path / "ISSUES.md"
        ledger.write_text("", encoding="utf-8")
        line = "🔴凍結 add 失敗"
        for d in range(4):
            red.record("s", [line], now=d * _DAY, state_dir=tmp_path)
        red.record("s", [], now=4 * _DAY, state_dir=tmp_path)       # 直った
        for d in range(5, 8):
            red.record("s", [line], now=d * _DAY, state_dir=tmp_path)
        assert red.persisting(now=7 * _DAY, state_dir=tmp_path, ledger=ledger) == []

    def test_ledger_tag_silences(self, red, tmp_path):
        ledger = tmp_path / "ISSUES.md"
        ledger.write_text("", encoding="utf-8")
        line = "🔴凍結 add 失敗"
        assert _run_days(red, tmp_path, ledger, line, 4, 2)
        ledger.write_text(f"- 内容: {red.TAG}{red.key_of(line)}\n", encoding="utf-8")
        assert red.persisting(now=4 * _DAY, state_dir=tmp_path, ledger=ledger) == []


class TestRedStreakGate:
    """門は 1 セッションに 1 回だけ止め、再入の Stop は通す（I-240）。"""

    def _setup(self, red, tmp_path):
        ledger = tmp_path / "ISSUES.md"
        ledger.write_text("", encoding="utf-8")
        assert _run_days(red, tmp_path, ledger, "🔴凍結 add 失敗", 4, 2)
        return {"now": 4 * _DAY, "state_dir": tmp_path, "ledger": ledger}

    def test_blocks_once_per_session(self, red, red_gate, tmp_path):
        kw = self._setup(red, tmp_path)
        seen = tmp_path / "seen.json"
        first = red_gate.verdict({"session_id": "A"}, seen_path=seen, **kw)
        assert first and "凍結 add 失敗" in first
        assert red_gate.verdict({"session_id": "A"}, seen_path=seen, **kw) is None
        assert red_gate.verdict({"session_id": "B"}, seen_path=seen, **kw)

    def test_reentrant_stop_passes(self, red, red_gate, tmp_path):
        kw = self._setup(red, tmp_path)
        payload = {"session_id": "A", "stop_hook_active": True}
        assert red_gate.verdict(payload, seen_path=tmp_path / "seen.json", **kw) is None

    def test_nothing_persisting_passes(self, red, red_gate, tmp_path):
        ledger = tmp_path / "ISSUES.md"
        ledger.write_text("", encoding="utf-8")
        assert red_gate.verdict({"session_id": "A"}, seen_path=tmp_path / "seen.json",
                                now=0.0, state_dir=tmp_path, ledger=ledger) is None


# ── O-009＝経営者が承認した作業の順番（先行の行）を見せ、逆らうコミットを止める ──────
# O-008 の締めより先に I-239 を実装・コミットした（`2198c43`）。順番が実績記録の
# 1 行にしかなく、セッション開始の注入にもコミットの口にも出ていなかった。
# 読み手 `org_order.py`・門 `org_order_gate.py`（`.git/hooks/commit-msg`）・
# 注入（`session_context.py`）・書式の検査（check 30）が約束を守ることを固める。

_SUBJECT_2198C43 = ("feat(assumptions): 式の前提を式の隣に宣言し、core の全モジュールに宣言か"
                    "「式を持たない」かを求めるゲートを置く（I-239 の 2・3・4.0 ステージ1）")
_ACCEPT = "- 経営者受け入れ：2026-10-25「尚、O-008 を受け入れます。」"


def _org_log(state="実装済み（5 回目）", precede: "str | None" = "O-008 → I-239", extra=(), more=()):
    """O-008 の節 1 つ＋規則の前の節＋雛形の実績記録。"""
    return [
        "# 実績記録", "", *more,
        "## O-008 製品側の最初の試行", f"- 状態：{state}", *extra,
        *([f"- 先行：{precede}"] if precede is not None else []), "",
        "## O-005 規則の前の節（先行の行は要らない）", "- 状態：済（承認の範囲）", "",
        "## 雛形", "## 〈ID〉 〈題〉", "- 状態：", "- 先行：",
    ]


@pytest.fixture(scope="module")
def org():
    return _load_red("org_order")


@pytest.fixture(scope="module")
def org_gate(org):
    return _load_red("org_order_gate")


class TestOrgOrderReader:
    """先行の行と状態の語の解釈・壊れた記録は通さない（O-009 の案 1〜3）。"""

    def test_in_force_until_closed(self, org):
        items, errors = org.parse(_org_log())
        assert errors == [] and list(org.deferred_by(items)) == ["I-239"]
        for state, line in (("済（受け入れ）", _ACCEPT),
                            ("中止", "- 経営者中止：2026-10-25「やめます」")):
            items, errors = org.parse(_org_log(state=state, extra=[line]))
            assert errors == [] and org.deferred_by(items) == {}, state
        items, errors = org.parse(_org_log(state="進行中"))
        assert errors == [] and "I-239" in org.deferred_by(items)

    def test_none_and_rule_predating_sections(self, org):
        items, errors = org.parse(_org_log(precede="なし"))
        assert errors == [] and [i.oid for i in items] == ["O-008"]
        assert org.deferred_by(items) == {}

    def test_ids_in_the_note_are_not_deferred(self, org):
        items, errors = org.parse(_org_log(
            precede="O-008 → I-239, O-009（I-239＝経営者「順番OK」・B-338 は別件）"))
        assert errors == [] and items[0].deferred == ("I-239", "O-009")

    @pytest.mark.parametrize("kw, fragment", [
        ({"precede": None}, "`- 先行：` の行が 0 行"),
        ({"extra": ["- 先行：なし"]}, "`- 先行：` の行が 2 行"),
        ({"precede": "O-007 → I-239"}, "左が自分でない"),
        ({"precede": "O-008 → 、"}, "読めない"),
        ({"precede": "I-239"}, "読めない"),
        ({"precede": "O-008 → O-008"}, "右に自分がいる"),
        ({"state": "評価済み"}, "`- 状態：` は 1 行"),
        ({"extra": ["- 状態：済"]}, "`- 状態：` は 1 行"),
        ({"state": "済"}, "経営者受け入れ"),
        ({"state": "中止"}, "経営者中止"),
        ({"state": "済", "extra": ["- 経営者受け入れ：未"]}, "経営者受け入れ"),
        # v0.3 の語の行は受け付けない（O-012）＝旧い語を黙って通す変異をここで落とす
        ({"state": "済", "extra": ["- 本人受け入れ：2026-10-25「尚、O-008 を受け入れます。」"]},
         "規則 v0.4（O-012）で"),
        ({"state": "中止", "extra": ["- 本人中止：2026-10-25「やめます」"]}, "規則 v0.4（O-012）で"),
        ({"more": ["## O-008 前の写し", "- 状態：進行中", "- 先行：なし", ""]}, "節が 2 つ"),
    ])
    def test_broken_records_fail_closed(self, org, kw, fragment):
        items, errors = org.parse(_org_log(**kw))
        assert any(fragment in e for e in errors), errors

    def test_missing_state_line(self, org):
        lines = [x for x in _org_log() if not x.startswith("- 状態：実装済み")]
        assert any("`- 状態：` の行が無い" in e for e in org.parse(lines)[1])

    def test_missing_file_is_broken(self, org, tmp_path):
        assert org.read(tmp_path / "none.md")[1]

    def test_real_work_log_is_readable(self, org):
        items, errors = org.read()
        assert errors == [], errors
        assert {"O-008", "O-009"} <= {i.oid for i in items}


class TestOrgOrderGate:
    """件名の末尾の主 ID で止め、本文の言及は警告・記録が壊れていれば止める（案 5・検証 ①〜④）。"""

    def _items(self, org, **kw):
        items, errors = org.parse(_org_log(**kw))
        assert errors == []
        return items

    def test_replays_the_2198c43_deviation(self, org, org_gate):
        """① 先行の行が効いていれば止まり、O-008 を受け入れて `済` にすれば通る。"""
        msg = _SUBJECT_2198C43 + "\n\n本文。\n"
        stops, _ = org_gate.judge(msg, self._items(org))
        assert [(i, item.oid) for i, item in stops] == [("I-239", "O-008")]
        assert org_gate.judge(msg, self._items(org, state="済", extra=[_ACCEPT])) == ([], [])

    def test_other_ids_and_none_pass(self, org, org_gate):
        """② 別の ID・先行なし・中止は通る。"""
        assert org_gate.judge("fix: x（B-338）", self._items(org)) == ([], [])
        assert org_gate.judge(_SUBJECT_2198C43, self._items(org, precede="なし")) == ([], [])
        closed = self._items(org, state="中止", extra=["- 経営者中止：2026-10-25「やめる」"])
        assert org_gate.judge(_SUBJECT_2198C43, closed) == ([], [])

    def test_body_or_mid_subject_mention_only_warns(self, org, org_gate):
        """③ 本文・件名の中ほどの言及は警告して通す。"""
        for msg in ("fix: x（B-338）\n\nI-239 の述語に触れる。", "fix: I-239 に触れる x（B-338）"):
            stops, warns = org_gate.judge(msg, self._items(org))
            assert stops == [] and [i for i, _ in warns] == ["I-239"], msg

    def test_any_tail_id_stops_and_comments_are_ignored(self, org, org_gate):
        """④ 末尾の（）の ID が複数なら 1 つでも当たれば止める・git の注釈の行は見ない。"""
        items = self._items(org, precede="O-008 → I-239, B-301")
        stops, _ = org_gate.judge("fix: x（B-338・B-301）", items)
        assert [i for i, _ in stops] == ["B-301"]
        assert org_gate.judge("fix: x（B-338）\n# 件名（I-239）", items) == ([], [])

    def test_run_exit_codes_and_stop_log(self, org_gate, tmp_path, monkeypatch, capfd):
        monkeypatch.setattr(org_gate, "STOP_LOG", tmp_path / "stops.log")
        log = tmp_path / "work_log.md"
        msg = tmp_path / "MSG"
        log.write_text("\n".join(_org_log()), encoding="utf-8")
        msg.write_text(_SUBJECT_2198C43, encoding="utf-8")
        assert org_gate.run(str(msg), log) == 1
        assert "I-239" in (tmp_path / "stops.log").read_text(encoding="utf-8")
        msg.write_text("fix: x（B-338）", encoding="utf-8")
        assert org_gate.run(str(msg), log) == 0
        # fail-closed＝記録が壊れている・無い・本文が読めない
        log.write_text("\n".join(_org_log(precede=None)), encoding="utf-8")
        assert org_gate.run(str(msg), log) == 1
        assert org_gate.run(str(msg), tmp_path / "none.md") == 1
        assert org_gate.run(str(tmp_path / "none"), tmp_path / "work_log.md") == 1
        assert "commit-msg（O-009）" in capfd.readouterr().err


def _git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=check, timeout=60)


class TestCommitMsgHookInRepo:
    """本物の `commit-msg` の殻を使い捨てのリポジトリで回す（④ `--amend --no-edit`・マージ）。

    `.claude/` の門と読み手を写し、実績記録だけ差し替える（本体の記録・ログには触れない）。
    """

    @pytest.fixture
    def repo(self, tmp_path, monkeypatch):
        hook = pathlib.Path(_HOOK_DIR).resolve().parent / ".git" / "hooks" / "commit-msg"
        if not hook.is_file():
            pytest.fail(".git/hooks/commit-msg が無い（O-009 の門が外れている）")
        repo = tmp_path / "r"
        (repo / ".claude" / "org").mkdir(parents=True)
        for name in ("org_order.py", "org_order_gate.py"):
            (repo / ".claude" / name).write_bytes(pathlib.Path(_HOOK_DIR, name).read_bytes())
        _git(tmp_path, "init", "-q", "-b", "main", str(repo))
        for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"),
                     ("core.autocrlf", "false")):
            _git(repo, "config", k, v)
        (repo / ".git" / "hooks" / "commit-msg").write_bytes(hook.read_bytes())
        (repo / ".gitignore").write_text(".claude/\n", encoding="utf-8")
        monkeypatch.setenv("RADIOSIM_PYTHON", sys.executable.replace("\\", "/"))
        return repo

    def _log(self, repo, **kw):
        (repo / ".claude" / "org" / "work_log.md").write_text("\n".join(_org_log(**kw)),
                                                              encoding="utf-8")

    def _commit(self, repo, *args):
        return _git(repo, "commit", *args, check=False)

    def test_commit_amend_and_merge(self, repo):
        self._log(repo, state="済", extra=[_ACCEPT])
        _git(repo, "add", ".gitignore")
        assert self._commit(repo, "-m", _SUBJECT_2198C43).returncode == 0   # 効力なし＝通る
        self._log(repo)                                                      # 効力あり
        r = self._commit(repo, "--amend", "--no-edit")
        assert r.returncode != 0 and "I-239" in r.stderr
        assert self._commit(repo, "--allow-empty", "-m", "fix: x（B-338）").returncode == 0
        _git(repo, "checkout", "-q", "-b", "topic")
        assert self._commit(repo, "--allow-empty", "-m", "fix: y（B-338）").returncode == 0
        _git(repo, "checkout", "-q", "main")
        _git(repo, "commit", "--allow-empty", "-q", "-m", "fix: z（B-339）")
        r = _git(repo, "merge", "--no-ff", "-m", "merge（I-239）", "topic", check=False)
        assert r.returncode != 0 and "I-239" in r.stderr
        _git(repo, "merge", "--abort", check=False)
        r = _git(repo, "merge", "--no-ff", "-m", "merge（B-338）", "topic", check=False)
        assert r.returncode == 0, r.stderr

    def test_broken_record_and_missing_gate_stop(self, repo):
        self._log(repo, precede=None)
        r = self._commit(repo, "--allow-empty", "-m", "fix: x（B-338）")
        assert r.returncode != 0 and "読めない" in r.stderr
        self._log(repo, precede="なし")
        (repo / ".claude" / "org_order_gate.py").unlink()
        r = self._commit(repo, "--allow-empty", "-m", "fix: x（B-338）")
        assert r.returncode != 0 and "ありません" in r.stderr


class TestOrgOrderInjection:
    """セッション開始の注入が先行と未完了の O を出し、台帳の一覧に ⛔（案 4・検証 ⑤）。"""

    def test_lines(self, hook, org):
        items, _ = org.parse(_org_log(state="進行中"))
        deferred = org.deferred_by(items)
        head, body = hook.org_order_lines(items, [], deferred)
        assert len(head) == 1 and head[0].startswith("⛔ I-239：O-008 の締め待ち")
        assert body == [f"組織の未完了の仕事 1件: O-008(進行中) {items[0].title}［先行：O-008 → I-239］"]
        head, body = hook.org_order_lines([], ["O-008: 壊れた"], {})
        assert head[0].startswith("🔴") and "O-008: 壊れた" in head[0] and body == []
        closed, _ = org.parse(_org_log(state="済", extra=[_ACCEPT]))
        assert hook.org_order_lines(closed, [], {}) == ([], [])

    def test_mark_deferred(self, hook):
        issues = ["I-239(未着手) 題", "I-2390(未着手) 題", "B-338(未着手) I-239 に触れる"]
        got = hook.mark_deferred(issues, {"I-239": object()})
        assert got == ["⛔I-239(未着手) 題", *issues[1:]]

    def test_real_record_reaches_the_injection(self, hook, org):
        # 本番はスクリプトとして走る＝`.claude/` が import の道にある。ここでは `org` が読み込み済み。
        # ⛔ どの O が未完了かは記録とともに動く＝特定の O-ID を当てにしない（O-009 を締めて赤になった）。
        items, errors, _ = hook._org_order_read()
        assert errors == [] and {"O-008", "O-009"} <= {i.oid for i in items}
        _, body = hook.org_order_lines(items, errors, {})
        open_ids = [i.oid for i in items if not i.closed]
        if not open_ids:
            assert body == []
        else:
            assert body[0].startswith(f"組織の未完了の仕事 {len(open_ids)}件: ")
            assert all(f"{oid}(" in body[0] for oid in open_ids)


class TestOrgRecordsCheck:
    """check 30＝記録を書いた回のうちに停止の束で止める（案 7）。"""

    def test_formats_and_is_blocking(self, memcheck):
        assert memcheck.check_org_records(["O-010: x"]) == [
            ".claude/org/work_log.md: O-010: x（組織運用 §4・O-009・check 30）"]
        assert memcheck.check_org_records_real() == []
        # 止める検査の表（I-254 で番の範囲の入力と一緒に持つ）に入っている＝Stop を止める
        assert "check_org_records_real" in memcheck._DASHBOARD_INPUTS
        assert ".claude/org/work_log.md" in memcheck._DASHBOARD_INPUTS["check_org_records_real"]


def _staged_log(stage_lines=("- 段階：試行中",), state="実装済み（試す）", num="048", extra=()):
    """O-037 以降の節 1 つ＋規則の前の節（段階の行なし）＋済の節（段階の行なし）。"""
    return [
        "# 実績記録", "",
        f"## O-{num} 段階を持つはずの節", f"- 状態：{state}", *stage_lines, *extra, "- 先行：なし", "",
        "## O-036 段階の規則の前の節", "- 状態：進行中", "- 先行：なし", "",
        "## O-040 済んだ節", "- 状態：済", "- 経営者受け入れ：2026-11-01「受け入れる」", "- 先行：なし",
    ]


class TestOrgStagesCheck:
    """check 31＝済・中止でない節の段階の行（O-037）。2026-11-10 に O-048〜O-050 が
    行なし・語の外のままダッシュボードで「未記録」になっていた。"""

    @pytest.mark.parametrize("kw", [
        {},
        {"stage_lines": ("- 段階：試行中（設定済み・確かめ待ち）",)},   # 補足は括弧の中なら通す
        {"stage_lines": (), "state": "済", "extra": ("- 経営者受け入れ：2026-11-10「受け入れる」",)},
        {"stage_lines": (), "state": "中止", "extra": ("- 経営者中止：2026-11-10「やめます」",)},
        {"stage_lines": (), "num": "036"},                               # 規則の前の節は求めない
        {"stage_lines": (), "state": "評価済み"},                        # 状態が読めない節は parse が止める
    ])
    def test_passes(self, org, kw):
        assert org.stage_errors(_staged_log(**kw)) == []

    @pytest.mark.parametrize("kw, fragment", [
        ({"stage_lines": ()}, "1 行（今は 0 行）"),                       # O-049・O-050 の形
        ({"stage_lines": ("- 段階：試行中", "- 段階：適用")}, "1 行（今は 2 行）"),
        ({"stage_lines": ("- 段階：設定済み・確かめ待ち",)}, "語の外"),   # O-048 の形
        ({"stage_lines": ("- 段階：",)}, "語の外"),
        ({"state": "進行中", "stage_lines": ("- 段階：実装済み",)}, "語の外"),
    ])
    def test_fails(self, org, kw, fragment):
        errors = org.stage_errors(_staged_log(**kw))
        assert len(errors) == 1 and errors[0].startswith("O-048: ") and fragment in errors[0]

    def test_words_match_the_dashboard(self, org):
        # ダッシュボードは語の外を黙って「未記録」にする＝語の一覧がずれると検査が嘘になる
        path = os.path.join(_HOOK_DIR, "org", "tools", "dashboard_live.py")
        spec = importlib.util.spec_from_file_location("dashboard_live_for_stages", path)
        assert spec is not None and spec.loader is not None
        dash = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dash)
        assert dash.STAGES == org.STAGES

    def test_real_record_and_blocking(self, memcheck):
        assert memcheck.check_org_stages(["O-048: x"]) == [
            ".claude/org/work_log.md: O-048: x（O-037・check 31）"]
        assert memcheck.check_org_stages_real() == []
        # 止める検査の表（I-254 で番の範囲の入力と一緒に持つ）に入っている＝Stop を止める
        assert "check_org_stages_real" in memcheck._DASHBOARD_INPUTS
        assert ".claude/org/work_log.md" in memcheck._DASHBOARD_INPUTS["check_org_stages_real"]


class TestGitHooksWired:
    """⑧ 配線の見張り＝`.git/hooks` は clone に来ない（CI では対象ごと飛ぶ）。外れたら赤。"""

    @pytest.mark.parametrize("name, callee", [
        ("commit-msg", ".claude/org_order_gate.py"),
        ("pre-commit", "tests/test_repo_hygiene.py"),
    ])
    def test_hook_calls_its_gate(self, name, callee):
        git_dir = pathlib.Path(_HOOK_DIR).resolve().parent / ".git"
        if not git_dir.is_dir():
            pytest.skip(structural_skip("リンクした作業ツリー＝フックは本体の .git にある"))
        hook = git_dir / "hooks" / name
        assert hook.is_file(), f".git/hooks/{name} が無い"
        text = hook.read_text(encoding="utf-8")
        assert callee.rsplit("/", 1)[-1] in text and "exit 1" in text


class TestHookFailuresAreSurfaced:
    """B-454: 作業フォルダが消えるとフックが全部 `ENOENT` で起動できず、非阻止として素通りする。

    同じ会話では知らせる口（フック）自体が動かない＝次の会話の立ち上げで会話記録から拾う。
    """

    @staticmethod
    def _line(sid, ts, event, stderr, typ="hook_non_blocking_error"):
        return json.dumps({"type": "attachment", "sessionId": sid, "timestamp": ts,
                           "attachment": {"type": typ, "hookEvent": event, "stderr": stderr}})

    _ENOENT = ("Failed with non-blocking status code: Error occurred while executing hook "
               "command: its program could not be started (ENOENT)")

    def test_gate_failures_say_commits_skipped_the_gate(self, hook):
        recs = [{"session": "ee53b8a5-x", "ts": "2026-12-09T10:49:07Z", "event": "PreToolUse",
                 "stderr": self._ENOENT},
                {"session": "ee53b8a5-x", "ts": "2026-12-09T20:15:02Z", "event": "Stop",
                 "stderr": self._ENOENT}]
        (line,) = hook.hook_failure_lines(recs)
        assert line.startswith("🔴") and "`ee53b8a5`" in line and "2 回" in line
        assert "起動できず 2" in line and "作業フォルダが消えた" in line
        assert "検査を通っていない" in line

    def test_notice_only_failures_do_not_claim_gate_skipped(self, hook):
        recs = [{"session": "69abe8f2", "ts": "2026-12-08T20:11:27Z", "event": "PostToolUse",
                 "stderr": "Failed with non-blocking status code: Python was not found; run"}]
        (line,) = hook.hook_failure_lines(recs)
        assert "Python が無い 1" in line and "検査を通っていない" not in line

    def test_quiet_when_nothing_failed(self, hook):
        assert hook.hook_failure_lines([]) == []

    def test_scan_reads_only_new_records(self, hook, tmp_path):
        old = tmp_path / "old.jsonl"
        old.write_text(self._line("old", "2026-12-01T00:00:00Z", "Stop", self._ENOENT) + "\n",
                       encoding="utf-8")
        os.utime(old, (1_000, 1_000))                    # 前回の点検より前＝読まない
        new = tmp_path / "sub" / "new.jsonl"
        new.parent.mkdir()
        new.write_text("\n".join([
            self._line("s1", "2026-12-09T10:49:07Z", "PreToolUse", self._ENOENT),
            self._line("s1", "2000-01-01T00:00:00Z", "Stop", self._ENOENT),   # 前回より古い記録
            self._line("s1", "2026-12-09T10:50:00Z", "Stop", "x", typ="hook_success"),
            "壊れた行 hook_non_blocking_error",
        ]) + "\n", encoding="utf-8")
        since = 946_684_800 + 3600                        # 2000-01-01T01:00Z
        recs = hook._scan_hook_failures(tmp_path, since)
        assert [(r["session"], r["event"]) for r in recs] == [("s1", "PreToolUse")]

    def test_shown_once_then_watermark_moves(self, hook, tmp_path, monkeypatch):
        seen = tmp_path / "seen.json"
        rec = tmp_path / "t.jsonl"
        rec.write_text(self._line("s2", "2099-01-01T00:00:00Z", "Stop", self._ENOENT) + "\n",
                       encoding="utf-8")
        monkeypatch.setattr(hook, "HOOK_FAIL_SEEN", seen)
        monkeypatch.setattr(hook, "TRANSCRIPT_DIR", tmp_path)
        assert len(hook._hook_failures()) == 1 and seen.exists()
        os.utime(rec, (1_000, 1_000))                     # 書き足しの無い記録＝もう出さない
        assert hook._hook_failures() == []

    def test_wired_into_session_start(self, hook):
        src = pathlib.Path(_HOOK_PATH).read_text(encoding="utf-8")
        main_src = src[src.index("def main() -> None:"):]
        assert "_hook_failures()" in main_src
