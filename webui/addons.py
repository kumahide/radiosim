"""
webui/addons.py
===============
作業面の成果物を**外から足す口**（Link 1.0 ステージ13a）。

上に載る層（このリポジトリの外の包み）が、画面を起こす前に `register_sheet_export` で
成果物の書き手を登録すると、その面の道具の列（CSV・KML の右）にボタンが 1 つ増え、
押せば今の版の全件の結果から本文を作って保存する（`POST /api/sheet/export`）。

🔑 何も登録しなければ画面は今と同じ（ボタンは出ず、口は知らない鍵として 400）。
🔑 この口は登録する側の名前を知らない（`tests/test_layers.py` の ⑤＝公開側は上に載る層を読まない）。
⚠️ 書き手は HTTP の受け手のスレッドで走る＝時間がかかってもよいが、同じ書き手が 2 本同時に
呼ばれることがある（ボタンの二度押し）。共有の状態を触る書き手は自分で鍵を掛ける。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping


@dataclass(frozen=True)
class ExportContext:
    """書き手へ渡す画面の状態（結果の中身のほか）。"""
    #: 開いた `.rsproj` の案件名とメモ（画面に欄は無い＝無ければ空）
    project_name: str = ""
    memo: str = ""
    #: 背景地図のソース（「設定」の枠の今の値）
    basemap: str = "pale"
    #: 座標の表記（`dd`／`dms`・「設定」の枠の今の値）
    coord_format: str = "dd"


@dataclass(frozen=True)
class SheetExport:
    """作業面の成果物 1 種。

    `write(面, 中身, 状態)` は本文を返す＝中身の形は `Worker.sheet_run` の docstring。
    失敗は例外で知らせる（画面に 1 文で出す）。
    🔑 ファイル名は `filenames`（面ごと）で**先に**決めておく＝画面は押した直後に保存先を選ばせて
    から本文を作らせる（`showSaveFilePicker` は押してから数秒しか窓を出せない＝作るのを待って
    から出すと断られる）。
    """
    #: 口の鍵（画面が送る名前・英小文字と `_` だけ）
    key: str
    #: ボタンの字の鍵（`core.i18n`＝登録する側が `register_strings` で足してよい）
    label_key: str
    #: ボタンを出す面（`batch`・`multihop`・`scenario` のどれか）
    workspaces: "tuple[str, ...]"
    write: "Callable[[str, Any, ExportContext], str]"
    #: 面ごとの既定のファイル名（`workspaces` の面をすべて持つ・名前は `suffix` で終わる）
    filenames: "Mapping[str, str]"
    #: 保存の画面の種類（`showSaveFilePicker` の `types` と、無いときの Blob の型）
    mime: str = "text/html"
    suffix: str = ".html"
    description: str = "HTML"


_WORKSPACES = frozenset({"batch", "multihop", "scenario"})
_EXPORTS: "list[SheetExport]" = []


def register_sheet_export(export: SheetExport) -> None:
    """成果物を 1 種足す（画面を起こす前に呼ぶ）。同じ鍵の 2 度目・知らない面は `ValueError`。"""
    if not export.key or not all(c.islower() or c == "_" for c in export.key):
        raise ValueError(f"register_sheet_export: bad key {export.key!r}")
    if any(e.key == export.key for e in _EXPORTS):
        raise ValueError(f"register_sheet_export: {export.key!r} is already registered")
    if not export.workspaces or not set(export.workspaces) <= _WORKSPACES:
        raise ValueError(f"register_sheet_export: bad workspaces {export.workspaces!r}")
    if any(not str(export.filenames.get(w, "")).endswith(export.suffix) or
           len(export.filenames[w]) <= len(export.suffix) for w in export.workspaces):
        raise ValueError(f"register_sheet_export: bad filenames {dict(export.filenames)!r}")
    _EXPORTS.append(export)


def sheet_exports() -> "tuple[SheetExport, ...]":
    """登録された成果物（登録の順）。"""
    return tuple(_EXPORTS)


def find(key: Any) -> "SheetExport | None":
    return next((e for e in _EXPORTS if e.key == key), None) if isinstance(key, str) else None


def payload(label: "Callable[[str], str]") -> "list[dict[str, Any]]":
    """画面へ渡す一覧（字は今の言語で引いて渡す）。何も無ければ空＝画面は何も足さない。"""
    return [{"key": e.key, "label": label(e.label_key), "workspaces": list(e.workspaces),
             "mime": e.mime, "suffix": e.suffix, "description": e.description,
             "filenames": {w: e.filenames[w] for w in e.workspaces}}
            for e in _EXPORTS]
