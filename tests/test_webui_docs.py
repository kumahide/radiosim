"""
tests/test_webui_docs.py
========================
新しい画面の「説明書を開く」（`webui/docs.py`・I-257 の D）。

画像・リンク・一式の書き出しの 4 つは旧 `tests/test_docs_consistency.py` の試験を写した
（旧画面の撤去で消えていた・中身は同じ）。
"""

import re
from pathlib import Path

import pytest

from webui import docs
from webui.files import FileError

ROOT = Path(__file__).resolve().parent.parent


def test_the_manual_viewer_inlines_any_bundled_image_not_just_the_logo(tmp_path):
    """描画時の data URI 化が**画像 1 枚の決め打ちでない**こと。

    ⚠️ **同梱物の外を読まないこと**は、**実在するファイル**で確かめる（無いパスだと
    「無いから素通し」で緑になり、防御を外しても落ちない）。
    """
    png = (ROOT / "logo.png").read_bytes()
    base = tmp_path / "bundle"
    (base / "docs" / "images").mkdir(parents=True)
    (base / "logo.png").write_bytes(png)
    (base / "docs" / "images" / "shot.png").write_bytes(png)
    (tmp_path / "outside.png").write_bytes(png)          # **実在する**同梱物の外
    (base / "docs" / "images" / "arch.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")

    body = ('<img src="logo.png">'
            '<img src="docs/images/shot.png">'
            '<img src="docs/images/arch.svg">'
            '<img src="https://example.com/x.png">'
            '<img src="../outside.png">')
    out = docs.inline_local_images(body, str(base))

    assert out.count("data:image/png;base64,") == 2, "同梱画像が 2 枚とも畳まれていない"
    assert "data:image/svg+xml;base64," in out, "同梱の SVG 図が畳まれていない"
    assert 'src="https://example.com/x.png"' in out, "外部 URL を触っている"
    assert 'src="../outside.png"' in out, "同梱物の外のファイルを読んでいる"


def test_the_manual_viewer_resolves_images_from_the_document_not_the_root(tmp_path):
    """解決の基準は**その文書のあるディレクトリ**・境界は根のまま（1 つの試験で両方を見る）。"""
    png = (ROOT / "logo.png").read_bytes()
    base = tmp_path / "bundle"
    (base / "docs" / "images").mkdir(parents=True)
    (base / "logo.png").write_bytes(png)
    (base / "docs" / "images" / "shot.png").write_bytes(png)
    (tmp_path / "outside.png").write_bytes(png)

    body = ('<img src="images/shot.png">'
            '<img src="../logo.png">'
            '<img src="../../outside.png">')
    out = docs.inline_local_images(body, str(base), str(base / "docs"))

    assert out.count("data:image/png;base64,") == 2, "文書のあるディレクトリを基準に解決していない"
    assert 'src="../../outside.png"' in out, "同梱物の外のファイルを読んでいる"


def test_the_manual_viewer_rewrites_links_to_places_that_can_be_opened(tmp_path):
    """`<a href>` の 3 分岐（一緒に書き出した文書 / 同梱ファイル / 開けない＝字だけ残す）。"""
    base = tmp_path / "bundle"
    (base / "docs").mkdir(parents=True)
    (base / "docs" / "manual.md").write_text("x", encoding="utf-8")
    (base / "LICENSE").write_text("MIT", encoding="utf-8")
    (tmp_path / "outside.md").write_text("x", encoding="utf-8")   # **実在する**外
    names = {str(base / "docs" / "manual.md"): "docs_manual.html"}

    body = ('<a href="manual.md#使い方">M</a>'
            '<a href="../LICENSE">L</a>'
            '<a href="../../outside.md">O</a>'
            '<a href="missing.md">X</a>'
            '<a href="https://example.com">W</a>'
            '<a href="#概要">A</a>')
    out = docs.rewrite_local_links(body, str(base), str(base / "docs"), names)

    assert 'href="docs_manual.html#使い方"' in out
    assert 'href="file:///' in out and "LICENSE" in out
    # 画面の口で配るとき（I-269）＝同梱ファイルは `file_url` の行き先（http の窓は file:// を開けない）
    served = docs.rewrite_local_links(body, str(base), str(base / "docs"), names,
                                      lambda path: "files/" + Path(path).name)
    assert 'href="files/LICENSE"' in served and "file:///" not in served
    assert "outside.md" not in out and "missing.md" not in out, "開けないリンクが残っている"
    assert "O" in out and "X" in out, "リンクを外すときに字まで消している"
    assert 'href="https://example.com" target="_blank" rel="noopener"' in out and 'href="#概要"' in out
    assert 'href="#概要" target' not in out


def _to_html(text):                         # markdown ライブラリを使わない最小の変換
    return re.sub(r"\[([^\]]*)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)


def test_the_manual_viewer_builds_every_document_it_can_reach(tmp_path):
    """辿れる文書が**一式**描かれ、相互リンク（A ⇄ B）で止まり、両方向で開けること。
    文書が指す同梱ファイルは `files/…` で配り、それ以外の名前は配らない（I-269）。"""
    base = tmp_path / "bundle"
    (base / "docs").mkdir(parents=True)
    (base / "docs" / "a.md").write_text("[to b](b.md) [lic](../LICENSE)", encoding="utf-8")
    (base / "docs" / "b.md").write_text("[to a](a.md)", encoding="utf-8")
    (base / "LICENSE").write_text("MIT", encoding="utf-8")
    (base / "secret.txt").write_text("x", encoding="utf-8")      # 文書が指さない同梱物
    site = docs.build_doc_site(str(base / "docs" / "a.md"), str(base), _to_html, "ja")
    assert sorted(site.pages) == ["docs_a.html", "docs_b.html"] and site.entry == "docs_a.html"
    for html in site.pages.values():
        for href in re.findall(r'href="([^"]+)"', html):
            assert site.get(href) is not None, f"開けないリンク: {href}"
    assert site.get("files/LICENSE") == (b"MIT", "text/plain; charset=utf-8")
    assert site.get("files/secret.txt") is None and site.get("../LICENSE") is None


def test_the_document_page_declares_a_light_color_scheme_and_a_title(tmp_path):
    """白地の文書は `color-scheme: light` を宣言する（B-396）＝ロゴの SVG が OS の暗色で「Link」を白にしない。
    窓の題は最初の見出し（別窓の題がアドレスにならない・I-269）。"""
    base = tmp_path / "bundle"
    (base / "docs").mkdir(parents=True)
    (base / "docs" / "a.md").write_text("<h1>説明 &amp; <em>書</em></h1>", encoding="utf-8")
    site = docs.build_doc_site(str(base / "docs" / "a.md"), str(base), _to_html, "ja")
    page = site.pages[site.entry]
    assert ":root{color-scheme:light}" in page and "<title>説明 &amp; 書</title>" in page


@pytest.mark.parametrize("packaged,key", [(True, "readme_binary_filename"),
                                         (False, "readme_filename")])
def test_the_document_follows_the_distribution(tmp_path, packaged, key):
    from core import i18n
    target = tmp_path / i18n.t(key)
    target.parent.mkdir(parents=True)
    target.write_text("[x](https://example.com)", encoding="utf-8")
    site = docs.load_docs(base_dir=str(tmp_path), packaged=packaged, to_html=_to_html)
    assert 'href="https://example.com"' in site.pages[site.entry]


def test_without_markdown_the_plain_file_opens(tmp_path, monkeypatch):
    from core import i18n
    target = tmp_path / i18n.t("readme_filename")
    target.parent.mkdir(parents=True)
    target.write_text("x", encoding="utf-8")

    def missing():
        raise ImportError("markdown")
    monkeypatch.setattr(docs, "_markdown_to_html", missing)
    assert docs.load_docs(base_dir=str(tmp_path), packaged=False) == str(target)


def test_a_missing_document_says_so(tmp_path):
    from core import i18n
    with pytest.raises(FileError, match=re.escape(i18n.t("dlg_readme_missing"))):
        docs.load_docs(base_dir=str(tmp_path), packaged=True)


def test_the_real_markdown_renders_the_repository_document():
    """本物の `markdown` で開発者向け文書が描ける（拡張の指定が今の版で通る）。
    文書の中の同梱ファイルへのリンク（`LICENSE` など）は全部配れる（I-269）。"""
    pytest.importorskip("markdown")
    site = docs.load_docs(base_dir=str(ROOT), packaged=False)
    assert isinstance(site, docs.DocSite)              # 描けた（素の .md のパスへ落ちていない）
    page = site.pages[site.entry]
    # 頭は版の表示とロゴ（見出しの h1 は無い＝窓の題は製品名）・節は h2
    assert "<h2" in page and 'src="data:image/svg+xml;base64,' in page
    assert f"<title>{docs.version.APP_NAME}</title>" in page
    assert site.files and all(site.get(name) for name in site.files)
    assert not any("file:///" in page for page in site.pages.values())
