"""
webui/exports.py
================
作業面の成果物の**本文**を作る（ステージ10d）＝ファイルを書くのは画面（Edge のファイルの API）。

🔑 中身は旧画面の書き手そのもの（`report/` の `*_csv_text`）＝出力契約（`core/output_contract.py`）の
列・書式・ファイル名が 2 つの画面で同じになる。結果フォルダは作らない（成果物は選んだ場所に 1 つずつ＝
2026-11-08 経営者）。

`report/` は matplotlib を引く＝関数の中で読む（起動を重くしない・I-232）。
"""

from __future__ import annotations

from typing import Any


def sheet_csv(workspace: str, run: Any) -> "tuple[str, str]":
    """作業面の全件の結果 → `(ファイル名, CSV の本文)`。中身の形は `Worker.sheet_run` の docstring。

    1 回線の結果＝複数経路の 1 行の `summary.csv`（1 回線の面はステージ11j でなくした・I-263）。
    """
    if workspace == "batch":
        from report import report_summary
        return "summary.csv", report_summary.summary_csv_text(run)
    if workspace == "multihop":
        from report import multihop
        return "hops.csv", multihop.hops_csv_text(run)
    if workspace == "scenario":
        from report import report_scenario
        return "scenario.csv", report_scenario.scenario_csv_text(run)
    raise ValueError(f"no CSV for workspace: {workspace}")


#: KML を出せる面＝複数経路だけ（全件の `summary.kml` と、選んだ行の `path.kml`）。
#: 中継と条件探索は旧画面にも KML が無い
KML_WORKSPACES: "tuple[str, ...]" = ("batch",)


def sheet_kml(workspace: str, run: Any, item: "int | None" = None) -> "tuple[str, str] | None":
    """作業面の全件の結果 → `(ファイル名, KML の本文)`。KML の無い面は None。

    `item` を省けば全件の `summary.kml`。渡せばその行の詳しい `path.kml`（地形・見通し・フレネル・
    遮蔽区間＝1 回線の面で保存できた形を、選んだ行で残す・2026-12-05 経営者の選択・I-263）。
    その行が計算できていない（ERROR・地形なし）か、番号が表の外なら None。
    """
    if workspace not in KML_WORKSPACES:
        return None
    if item is None:
        from report import report_summary
        return "summary.kml", report_summary.summary_kml_text(run)
    if not 0 <= item < len(run):
        return None
    got = run[item]
    if got.result is None or got.terrain is None or got.params is None:
        return None
    from report import report_path
    p = got.params
    return "path.kml", report_path.path_kml_text(got.terrain, got.result, p, p.h_tx, p.h_rx,
                                                 got.row.path_id)


# ============================================================
# 地図の画像（10d）＝帳票と同じ絵（`report_map.render_paths_map`・north-up・判定の色）を焼く。
# Leaflet の絵はタイルの canvas が無く PNG にできない＝サーバーで焼く（2026-11-08 経営者＝地図と断面図は別々）
# ============================================================
def map_lines(headline: "dict[str, Any]", selected: "int | None" = None) -> "list[Any] | None":
    """今の版の見出し → 地図に描く線 `(送信, 受信, 判定の語, 名前)` の並び。描けなければ None。

    両端は `(緯度, 経度)`。線は画面の地図と同じ（`app.js` の `drawSheetLines`）。

    全件そろっていれば各件を語で。座標の無い誤りの行は描かない（画面と同じ）。
    条件探索は全件が同じ経路＝1 本＝画面で選んだ件（`selected`）があればその件の語と名前、
    無ければ全体の語で名前なし（B-391＝画像が画面と別の結果を描いていた）。
    """
    if headline.get("kind") != "sheet" or headline.get("done") != headline.get("total"):
        return None
    every = headline.get("items") or []
    if headline.get("workspace") == "scenario":
        it = every[selected] if selected is not None and 0 <= selected < len(every) else None
        if it is not None and it.get("tx") and it.get("rx"):
            return [(tuple(it["tx"]), tuple(it["rx"]), it["word"], it["label"])]
        items, word = [it for it in every if it.get("tx") and it.get("rx")][:1], headline.get("overall", "")
        return [(tuple(it["tx"]), tuple(it["rx"]), word, "") for it in items] or None
    items = [it for it in every if it.get("tx") and it.get("rx")]
    return [(tuple(it["tx"]), tuple(it["rx"]), it["word"], it["label"]) for it in items] or None


def map_attribution(basemap: str) -> str:
    """画面の地図に出す出典の字（B-133）＝帳票へ焼く地図と同じ 1 本（`report_map.attribution_for`）。

    4.0 ステージ11a＝旧画面の地図は出典を出していたが、新しい画面の地図には無かった。
    """
    from report import report_map
    return report_map.attribution_for(basemap)


#: 地図の画像の上の帯の高さと字の大きさ（px）＝断面図の画像の上の 1 行（`app.js` の `saveProfilePng`）と同じ
_CAPTION_PX, _CAPTION_FONT_PX = 26, 14


def map_png(lines: "list[Any]", basemap: str, caption: str = "") -> "bytes | None":
    """線の並び → 地図の PNG（背景のタイルが取れなければ None＝帳票の「地図は取得できませんでした」）。

    `caption` があれば絵の上に白い帯を足して左に書く（B-394＝画像だけを渡されても計算方式が分かる）。
    """
    import io

    from report import report_map
    specs = [report_map.PathSpec(tx=tx, rx=rx, status=word, label=label)
             for tx, rx, word, label in lines]
    img = report_map.render_paths_map(specs, basemap_source_id=basemap)
    if img is None:
        return None
    if caption:
        img = _with_caption(img, caption)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _with_caption(img: Any, caption: str) -> Any:
    from PIL import Image, ImageDraw

    from report import map_graphics
    out = Image.new("RGB", (img.width, img.height + _CAPTION_PX), (255, 255, 255))
    out.paste(img.convert("RGB"), (0, _CAPTION_PX))
    d = ImageDraw.Draw(out)
    font = map_graphics.load_font(_CAPTION_FONT_PX, caption)
    l, t, r, b = d.textbbox((0, 0), caption, font=font)
    d.text((8 - l, (_CAPTION_PX - (b - t)) / 2 - t), caption, font=font, fill=(40, 40, 40))
    return out
