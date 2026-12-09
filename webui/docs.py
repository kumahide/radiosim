"""
webui/docs.py
=============
新しい画面の ☰ ▸ ヘルプの **ドキュメントを開く**＝旧画面のメニュー「ヘルプ → ドキュメントを開く」
（I-257 の D・I-268 で ☰ へ移した）。描画の関数は旧 `views/launcher_menu.py` から写した。

- 開く文書＝配布物はマニュアル（`readme_binary_filename`）・ソース実行は開発者向け文書
  （`readme_filename`）。根は `config.app_base_dir()`（配布物は `pythonw.exe` の隣）。
- 1 段目＝`markdown` で HTML にした一式（`DocSite`）を**画面の口**（`127.0.0.1` の `/docs/…`）から配り、
  アプリと同じ Edge のアプリモードの別窓で開く（I-269＝経営者「アプリと同じ見た目の別窓」）。
  一時フォルダへは書かない。2 段目＝`markdown` が無い・描けないときは `.md` のパスを返す
  （呼び出し側が OS の既定のアプリへ渡す）。旧画面の 3 段目（窓の中の素の字）は器が無いので持たない。
- 文書が無ければ `FileError`（`dlg_readme_missing`）。

配布物の木には、マニュアル日英から辿れる `.md` と絵を `buildtools/build_link.py` の `doc_files`
が入れる（ステージ11f）。`markdown` は vendor に入る（B-380）。
"""

from __future__ import annotations

import html
import os
import re
from pathlib import Path
from typing import Callable

from core import config
from core import i18n
from core import runtime_env
from core import version
from webui.files import FileError

#: ドキュメントビューアが埋め込める画像（同梱物に置いてよい形式だけ）。
#: ⚠️ **図は SVG で持つ**（層構成図＝docs/images/architecture_*.svg）ので `.svg` が要る。
#: 無いと一時ディレクトリからの相対参照のまま残り、**図だけ黙って出ない**（B-081 と同型）。
_INLINE_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg",
                       ".jpeg": "image/jpeg", ".gif": "image/gif",
                       ".svg": "image/svg+xml"}


def inline_local_images(html_body: str, base_dir: str, doc_dir: str | None = None) -> str:
    """`<img src="...">` のローカル画像を data URI へ畳み込む。

    **なぜ必要か**: Tier 1 の表示は markdown を HTML に変換して**一時ディレクトリ**へ
    書き出しブラウザで開く。相対パスはその一時ディレクトリから解決されるので、
    素のままでは画像が必ず壊れる（`<base href>` を足すと今度はアンカーリンクの
    解決先が変わる）。⇒ **描画時に埋め込む**のがこのウィンドウの作法。

    ⚠️ **`logo.png` 決め打ちだったのを一般化した**（2026-08-09・I-017 でスクショを
    足したときに、決め打ちのままだと新しい画像だけ黙って壊れると分かった）
    ＝**列挙で塞ぐ穴は、次の 1 枚で開く**。

    🔑 **解決の基準は「その文書があるディレクトリ」・境界は「同梱物の根」**（`doc_dir`
    を省くと従来どおり両方 `base_dir`）。文書が `docs/` に置かれるようになったので、
    **Markdown の相対パスの意味（＝書いた文書からの相対）と揃える**必要がある
    ＝そうしないと GitHub で読むときとアプリで読むときで同じ 1 行が別の場所を指す。
    ⚠️ **境界だけは根に据え置く**＝`docs/manual_ja.md` から `../logo.png` を指すのは
    同梱物の中なので通し、そこからさらに外へ出るものは落とす。

    ⚠️ **同梱物の外は読まない**＝`..` で根の外へ出る参照と、スキームつき（`http:` /
    `data:`）はそのまま残す。マニュアルは配布物なので、描画のたびに任意の
    ローカルファイルを読める口にはしない。
    """
    import base64 as _b64
    import re as _re

    root = os.path.abspath(base_dir)
    here = os.path.abspath(doc_dir) if doc_dir else root

    def _replace(m: "_re.Match[str]") -> str:
        src = m.group(1)
        if "://" in src or src.startswith("data:") or os.path.isabs(src):
            return m.group(0)
        path = os.path.abspath(os.path.join(here, src))
        if os.path.commonpath([root, path]) != root:
            return m.group(0)                      # 同梱物の外＝触らない
        mime = _INLINE_IMAGE_TYPES.get(os.path.splitext(path)[1].lower())
        if mime is None or not os.path.exists(path):
            return m.group(0)
        with open(path, "rb") as f:
            data = _b64.b64encode(f.read()).decode("ascii")
        return f'src="data:{mime};base64,{data}"'

    return _re.sub(r'src="([^"]+)"', _replace, html_body)


#: `<a href="…">…</a>` を丸ごと拾う（Markdown 変換後のアンカーは入れ子にならない）。
_ANCHOR_RE = re.compile(r'<a\b([^>]*?)href="([^"]+)"([^>]*)>(.*?)</a>', re.DOTALL)


def _split_fragment(href: str) -> tuple[str, str]:
    path, sep, frag = href.partition("#")
    return path, (sep + frag)


def local_link_target(href: str, doc_dir: str) -> str | None:
    """**ローカル相対参照**の絶対パスを返す（外部 URL・ページ内アンカー・絶対パスは `None`）。

    解決の基準は `inline_local_images` と同じ＝**その文書のあるディレクトリ**
    （Markdown の相対パスの意味＝GitHub で読むときと同じ行き先になる）。
    """
    path, _frag = _split_fragment(href)
    if not path or "://" in href or href.startswith(("data:", "mailto:")) \
            or os.path.isabs(path):
        return None
    return os.path.abspath(os.path.join(doc_dir, path))


def is_bundled(path: str, base_dir: str) -> bool:
    """`path` が**同梱物の根の中**にあるか（境界は `inline_local_images` と同じ）。"""
    root = os.path.abspath(base_dir)
    try:
        return os.path.commonpath([root, os.path.abspath(path)]) == root
    except ValueError:                         # ドライブ違い（Windows）
        return False


def linked_local_docs(html_body: str, base_dir: str, doc_dir: str) -> list[str]:
    """本文が指している**同梱物の中の `.md`** の絶対パス（重複なし・実在するものだけ）。

    ビューアは「開いた 1 本」ではなく**そこから辿れる文書の一式**を書き出す。
    ⇒ ここが推移閉包の 1 段ぶん（呼び出し側が空になるまで回す）。
    """
    found: list[str] = []
    for m in _ANCHOR_RE.finditer(html_body):
        target = local_link_target(m.group(2), doc_dir)
        if (target is not None and is_bundled(target, base_dir)
                and target.lower().endswith(".md")
                and os.path.isfile(target) and target not in found):
            found.append(target)
    return found


def rewrite_local_links(html_body: str, base_dir: str, doc_dir: str,
                        doc_urls: dict,
                        file_url: "Callable[[str], str] | None" = None) -> str:
    """`<a href>` のローカル参照を**開ける行き先**へ書き換える。

    **なぜ必要か**: 描いた頁は元の `.md` と別の場所（画面の口の `/docs/`）から配るので、
    相対リンクはそこから解決される＝**同梱文書へのリンクも `../LICENSE` も素のままでは開けない**
    （画像は `inline_local_images` で畳んでいたが、`<a href>` は素通しだった＝
    2026-08-13 のユーザー報告）。

    行き先の決め方は 3 つだけ:
      1. **一緒に描いた `.md`** → その頁（`doc_urls`＝絶対パス→URL）
      2. **同梱物の中に実在するそれ以外のファイル** → `file_url(絶対パス)`（画面の口で字のまま
         配る行き先＝I-269。http の窓からは `file://` を開けない）。省けば `file://` の絶対 URI
      3. **それ以外**（同梱物の外・実在しない） → **リンクを外して字だけ残す**

    ⚠️ **3 が「開けないリンクを見せない」ための本体**＝配布物には開発者向け文書や
    ソースが入らない構成もあり得るので、**押せるのに何も起きない**を作らない
    （`×` と `＋` の置き方と同じ規則）。外部 URL とページ内アンカーは触らない。
    ⚠️ **画像（`inline_local_images`）は同梱物の外を「素通し」にするが、リンクは
    外す**＝素通しでも絵は出ないだけだが、リンクは**押せてしまう**ので扱いが違う。
    """
    def _replace(m: "re.Match[str]") -> str:
        before, href, after, text = m.groups()
        target = local_link_target(href, doc_dir)
        if href.startswith(("http://", "https://")) and "target=" not in before + after:
            # 外のサイトは新しい窓で（文書の別窓には戻るボタンが無い＝文書が置き換わると戻れない・I-269）
            return f'<a{before}href="{href}" target="_blank" rel="noopener"{after}>{text}</a>'
        if target is None:
            return m.group(0)                  # ページ内アンカー / 絶対パス / mailto
        _path, frag = _split_fragment(href)
        url = doc_urls.get(target)
        if url is not None:
            return f'<a{before}href="{url}{frag}"{after}>{text}</a>'
        if is_bundled(target, base_dir) and os.path.isfile(target):
            url = file_url(target) if file_url is not None else Path(target).as_uri()
            return f'<a{before}href="{url}"{after}>{text}</a>'
        return text                            # 開けない＝リンクを外す

    return _ANCHOR_RE.sub(_replace, html_body)


#: ドキュメントビューアの体裁（1 か所＝どの文書も同じ見た目で開く）。
#: ⚠️ 地は白なので `color-scheme: light` を宣言する＝埋め込んだロゴ（`brand.svg` の
#: `prefers-color-scheme`）が OS の暗色に従って「Link」を白にしない（B-396・画面の `style.css` と同じ手）。
_DOC_STYLE = (
    ":root{color-scheme:light}"
    "body{font-family:Arial,sans-serif;margin:40px;max-width:900px;line-height:1.6}"
    "h1,h2,h3{color:#333}"
    "code{font-family:'BIZ UDGothic','MS Gothic',Consolas,'Courier New',monospace;"
    "background:#f4f4f4;padding:2px 6px;border-radius:3px}"
    "pre{font-family:'BIZ UDGothic','MS Gothic',Consolas,'Courier New',monospace;"
    "background:#f4f4f4;padding:12px;border-radius:4px;overflow-x:auto;line-height:1.5}"
    "img{width:100%;height:auto}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ddd;padding:8px;text-align:left}"
    "th{background:#455a64;color:white}"
)


_H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.DOTALL)


def _doc_page(body: str, lang: str) -> str:
    # 窓の題＝最初の見出し（別窓の題がアドレスにならない・I-269）
    m = _H1_RE.search(body)
    title = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip() if m else ""
    title = html.escape(title or version.APP_NAME)
    # 訳さない印（B-403）＝画面の言語で書いた版を配る。`lang` だけでは Edge が字の中身
    # （英字のコマンド・パス・単位）から推して吹き出しを出した（B-402 と同じ）
    return (f'<!DOCTYPE html><html lang="{lang}" translate="no">'
            f'<head><meta charset="UTF-8"><meta name="google" content="notranslate"><title>{title}</title><style>{_DOC_STYLE}</style></head>'
            f'<body>{body}</body></html>')


def _out_name(src: str, base_dir: str, suffix: str = ".html") -> str:
    """同梱物の中での位置から、配るときの名前を決める（衝突しない・英数と `_.-` だけ）。"""
    rel = os.path.relpath(src, os.path.abspath(base_dir))
    name = re.sub(r"[^0-9A-Za-z_.-]", "_", rel)
    return name[:-3] + suffix if suffix else name


#: 文書が指す同梱物のファイル（`LICENSE` など）を配るときの前置き（I-269）。
FILES_PREFIX = "files/"


class DocSite:
    """画面の口（`/docs/<名前>`）で配る文書の一式（I-269）。

    `pages`＝名前→描いた HTML・`files`＝名前→同梱物の絶対パス（文書のリンクが指すものだけ）。
    配るのはこの 2 つに載った名前だけ＝パスを外から組み立てさせない。
    """

    def __init__(self, entry: str, pages: "dict[str, str]", files: "dict[str, str]") -> None:
        self.entry = entry
        self.pages = pages
        self.files = files

    def get(self, name: str) -> "tuple[bytes, str] | None":
        """`(本文, Content-Type)`。知らない名前・消えたファイルは None。"""
        if name in self.pages:
            return self.pages[name].encode("utf-8"), "text/html; charset=utf-8"
        path = self.files.get(name)
        if path is None or not os.path.isfile(path):
            return None
        with open(path, "rb") as f:
            # 字のまま見せる（`.py`・`LICENSE`・`requirements.txt`＝どれも字）
            return f.read(), "text/plain; charset=utf-8"


def build_doc_site(entry_path: str, base_dir: str, to_html, lang: str = "ja") -> DocSite:
    """開く文書と**そこから辿れる同梱文書の一式**を描く。

    **1 本だけ描くと、文書間のリンクは必ず死ぬ**（配る口に相手がいない）。⇒ 辿れる `.md` を
    推移的に集めて同じ体裁で描き、リンクは互いの名前へ向け直す＝**アプリで開いても GitHub で
    読むのと同じように行き来できる**。文書が指すそれ以外の同梱ファイルは `files/…` で配る。

    `to_html` は Markdown → HTML の変換（呼び出し側が注入する＝この関数は
    `markdown` ライブラリに依存しない＝テストから素の文字列で回せる）。
    """
    base = os.path.abspath(base_dir)
    bodies: dict = {}
    pending = [os.path.abspath(entry_path)]
    while pending:
        src = pending.pop(0)
        if src in bodies:
            continue
        with open(src, encoding="utf-8") as f:
            body = to_html(f.read())
        # 画像は data URI へ畳む（<base href> を足さない＝アンカーを壊さない）。
        bodies[src] = inline_local_images(body, base, os.path.dirname(src))
        pending.extend(linked_local_docs(bodies[src], base, os.path.dirname(src)))

    files: dict[str, str] = {}

    def file_url(path: str) -> str:
        name = FILES_PREFIX + _out_name(path, base, "")
        files[name] = path
        return name

    # **名前を全部決めてから**書き換える（相互リンクが処理順に依存しないように）。
    names = {src: _out_name(src, base) for src in bodies}
    pages = {names[src]: _doc_page(rewrite_local_links(body, base, os.path.dirname(src),
                                                       names, file_url), lang)
             for src, body in bodies.items()}
    return DocSite(names[os.path.abspath(entry_path)], pages, files)


def _slugify(value: str, sep: str) -> str:
    """GitHub 互換のアンカー ID 生成。文字・数字は保持し句読点は除去（旧と同じ）。"""
    import unicodedata as _ud
    result = []
    for ch in value.lower():
        cat = _ud.category(ch)
        if cat.startswith("L") or cat.startswith("N") or cat == "Pc":
            result.append(ch)
        elif ch in (" ", "\t"):
            result.append(sep)
    return "".join(result)


def doc_path(base_dir: "str | None" = None, packaged: "bool | None" = None) -> str:
    """開く文書の絶対パス（あるかどうかは見ない）。"""
    base = base_dir or config.app_base_dir()
    if packaged is None:
        packaged = runtime_env.is_packaged()
    key = "readme_binary_filename" if packaged else "readme_filename"
    return os.path.normpath(os.path.join(base, i18n.t(key)))


def _markdown_to_html() -> "Callable[[str], str]":
    """`markdown` の変換（無ければ ImportError＝2 段目へ）。"""
    import markdown as _md
    from markdown.extensions.toc import TocExtension

    def to_html(text: str) -> str:
        return _md.markdown(text, extensions=["tables", "fenced_code",
                                              TocExtension(slugify=_slugify)])
    return to_html


def load_docs(*, base_dir: "str | None" = None, packaged: "bool | None" = None,
              to_html: "Callable[[str], str] | None" = None) -> "DocSite | str":
    """説明書の一式（`DocSite`）。`markdown` が無い・描けないときは `.md` のパスを返す
    （呼び出し側が OS の既定のアプリで開く＝2 段目）。"""
    base = base_dir or config.app_base_dir()
    path = doc_path(base, packaged)
    if not os.path.isfile(path):
        raise FileError(i18n.t("dlg_readme_missing"))
    try:
        convert = to_html or _markdown_to_html()
        return build_doc_site(path, base, convert, i18n.t("html_lang"))
    except ImportError:
        return path
    except Exception as ex:                                  # 描けない＝素の .md へ落とす
        config.logger.warning("README markdown render failed: %s", ex)
        return path
