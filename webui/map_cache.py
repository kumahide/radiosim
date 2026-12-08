"""
webui/map_cache.py
==================
新しい画面の **「地図のキャッシュ」の枠**（I-267・Link 1.0 ステージ12b）＝旧画面の地図の窓の
キャッシュ管理（Link 1.0 ステージ11a で窓ごと外れた）を、☰ ▸ ファイル ▸「地図のキャッシュ…」へ戻す。

2026-12-06 経営者の選択「いま見えている範囲で（推奨）」＝範囲は**地図にいま見えている範囲**
（範囲を描く道具は作らない）。中身＝DEM ソースを選ぶ・取得済みの範囲を地図に重ねる・見えている
範囲を先に取得（枚数を先に見せ、上限を超えたら断る）・取り直す・見えている範囲を削除・進み具合と
取り消し。

- 取得は背景のスレッド 1 本（`CacheJob`）。走っている間の 2 本目と削除は 409＝同じタイルを
  取りながら消さない。画面は `progress` を短い間隔で聞く（終わった 1 文は 1 度だけ渡す）。
- 🔴 **上限 `MAX_AREAS`**＝旧画面には無かった（広い範囲を選べば何千エリアでも取りに行った）。
  旧画面の方針「主役は計算のときの自動の先取り。範囲の取得は慣れた人向けで、広い範囲を取らせる
  作りにしない」（設計方針④＝外部の API への配慮）を数で守る。数えるのは**新しく取る分**
  （取り直しは全部）。
- 字は旧画面の `tm_*` を流用し、新しい画面だけの語は `webui_cache_*`。

⚠️ 起動の経路で網の部品を引かない（`files.py` と同じ）＝`dem_cache`・`dem_prefetch` は関数の中で取り込む。
"""

from __future__ import annotations

import logging
import math
import threading
from typing import Any, Callable

from core import dem_sources
from core import i18n

logger = logging.getLogger("radiosim")

#: 1 回に取りに行けるエリア（基準セル＝国土地理院は zoom-14 の 1 枚≒5 km²）の上限＝約 50 km 四方。
#: FHD の地図ならズーム 12 ほどまで寄れば収まる（開発部の案・2026-12-06）。
MAX_AREAS = 500

#: 容量の目安（旧 `MapWindow._TILES_PER_AREA`・`_DEFAULT_TILE_BYTES`）＝1 エリア 4 枚・
#: キャッシュが空なら 1 枚 25 KiB。
_TILES_PER_AREA = 4
_DEFAULT_TILE_BYTES = 25 * 1024

#: 取得済みの範囲の色（旧 `views/map_style.py` の `_LEVEL_COLORS`・`_OUTLINE_COLOR`）。
#: 国土地理院の 3 層だけ色を分け、ほかのソースは灰。
LEVEL_COLORS = {"5a": "#90EE90", "5b": "#FFD700", "dem": "#87CEEB"}
OTHER_COLOR = "#CCCCCC"
OUTLINE_COLOR = "#0066CC"

ACTIONS = ("fetch", "refetch", "delete")


class CacheRequestError(ValueError):
    """`(状態, 本文)` を持つ断り（形の誤りは 400・上限は 422・走っている間は 409）。"""

    def __init__(self, code: int, body: "dict[str, Any]"):
        super().__init__(body.get("message") or body.get("error") or str(code))
        self.code = code
        self.body = body


def _bad() -> CacheRequestError:
    return CacheRequestError(400, {"error": "bad body"})


def bounds_of(body: "dict[str, Any]") -> "tuple[float, float, float, float]":
    """`{"bounds": {"south", "west", "north", "east"}}` → `(lat_n, lon_w, lat_s, lon_e)`。

    地図は経度が ±180 を越えて回り込める（Leaflet の `getBounds`）＝はみ出しは端へ丸める。
    緯度はメルカトルの縁（±85.05°）へ。数でない・南北や東西が逆は 400。
    """
    b = body.get("bounds")
    if not isinstance(b, dict):
        raise _bad()
    try:
        s, w, n, e = (float(b[k]) for k in ("south", "west", "north", "east"))
    except (KeyError, TypeError, ValueError):
        raise _bad() from None
    if not all(math.isfinite(v) for v in (s, w, n, e)) or s > n or w > e:
        raise _bad()
    clamp = lambda v, lo, hi: min(hi, max(lo, v))   # noqa: E731
    return (clamp(n, -85.05, 85.05), clamp(w, -180.0, 179.9999),
            clamp(s, -85.05, 85.05), clamp(e, -180.0, 179.9999))


def source_of(body: "dict[str, Any]") -> "dem_sources.DemSourceSpec":
    """`{"source": ID}` → DEM ソース（省略は国土地理院・知らない ID は 400）。"""
    sid = body.get("source")
    if sid is None:
        return dem_sources.GSI_DEM
    for s in dem_sources.all_sources():
        if s.source_id == sid:
            return s
    raise _bad()


def form() -> "dict[str, Any]":
    """枠の字・ソースの選択肢（2 つ以上のときだけ選ばせる＝I-155）・色の凡例。"""
    sources = list(dem_sources.all_sources())
    return {
        "title": i18n.t("webui_cache_title"),
        "hint": i18n.t("webui_cache_hint"),
        "source_label": i18n.t("tm_cache_source_label"),
        "sources": ([{"id": s.source_id, "label": s.display_name} for s in sources]
                    if len(sources) > 1 else []),
        "overlay": i18n.t("webui_cache_overlay"),
        "legend": [{"level": lv, "color": LEVEL_COLORS[lv], "label": i18n.t(k)}
                   for lv, k in (("5a", "webui_cache_lv_5a"), ("5b", "webui_cache_lv_5b"),
                                 ("dem", "webui_cache_lv_dem"))],
        "legend_source": dem_sources.GSI_DEM.source_id,   # 凡例を出すのはこのソースのときだけ
        "other_color": OTHER_COLOR,
        "outline_color": OUTLINE_COLOR,
        "fetch": i18n.t("webui_cache_fetch"),
        "refetch": i18n.t("webui_cache_refetch"),
        "delete": i18n.t("webui_cache_delete"),
        "cancel_job": i18n.t("webui_cache_cancel"),
        "ok": i18n.t("dlg_ok"),
        "cancel": i18n.t("btn_cancel"),
        "close": i18n.t("dlg_close"),
        "visible": i18n.t("webui_cache_visible"),
        "max_areas": MAX_AREAS,
    }


def cell_bounds(x: int, y: int, zoom: int) -> "list[list[float]]":
    """タイル `(x, y, zoom)` の四隅 → Leaflet の `[[南, 西], [北, 東]]`（ウェブメルカトル）。"""
    n = 2.0 ** zoom

    def lat(yy: float) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n))))
    return [[lat(y + 1), x / n * 360.0 - 180.0], [lat(y), (x + 1) / n * 360.0 - 180.0]]


def overlay(body: "dict[str, Any]") -> "dict[str, Any]":
    """見えている範囲の取得済みのセル・外周・エリアの数（地図を動かすたびに画面が聞く）。

    `zoom` は地図の今のズーム（セルの粗さ＝旧画面と同じく 2〜14 に丸める・`scan_cache_overlay`）。
    """
    from core import dem_cache
    from core import dem_prefetch
    bbox = bounds_of(body)
    src = source_of(body)
    zoom = body.get("zoom")
    if not isinstance(zoom, (int, float)) or isinstance(zoom, bool) or not math.isfinite(zoom):
        raise _bad()
    cells = dem_cache.scan_cache_overlay(*bbox, int(round(zoom)), source=src)
    outline = dem_cache.coverage_outline(*bbox, source=src)
    total = dem_prefetch.count_bbox_tiles(*bbox, source=src)
    cached = dem_cache.count_cached_areas(*bbox, source=src)
    gsi = src.source_id == dem_sources.GSI_DEM.source_id    # 3 層の色は国土地理院だけ（ほかは灰）
    return {"cells": [{"bounds": cell_bounds(c["x"], c["y"], c["zoom"]),
                       "color": (LEVEL_COLORS.get(c["level"], OTHER_COLOR) if gsi
                                 else OTHER_COLOR)} for c in cells],
            "outline": [[list(p) for p in loop] for loop in outline],
            "total": total, "cached": cached,
            "text": i18n.t("webui_cache_visible").format(n=total, cached=cached)}


def _estimate_mb(n_areas: int, src: "dem_sources.DemSourceSpec") -> str:
    """容量の目安 [MB]＝旧 `_estimate_mb`（1 枚の平均は今のキャッシュから・空なら 25 KiB）。"""
    from core import dem_cache
    stats = dem_cache.get_cache_stats(src)
    avg = stats["size_bytes"] / stats["count"] if stats["count"] else _DEFAULT_TILE_BYTES
    return f"{n_areas * _TILES_PER_AREA * avg / (1024 * 1024):.1f}"


def _areas(action: str, bbox: tuple, src: "dem_sources.DemSourceSpec") -> int:
    """その操作が触るエリアの数＝取得は新しく取る分・取り直しは全部・削除は取得済みの分。"""
    from core import dem_cache
    from core import dem_prefetch
    if action == "delete":
        return dem_cache.count_cached_areas(*bbox, source=src)
    total = dem_prefetch.count_bbox_tiles(*bbox, source=src)
    if action == "refetch":
        return total
    return max(0, total - dem_cache.count_cached_areas(*bbox, source=src))


def _over_limit(n: int) -> CacheRequestError:
    return CacheRequestError(422, {"message": i18n.t("webui_cache_too_wide").format(
        n=n, max=MAX_AREAS)})


def ask(body: "dict[str, Any]") -> "dict[str, Any]":
    """押した操作の確かめ＝`{"confirm": 1 文}`（進めてよいか聞く）か `{"message": 1 文}`（やることが無い）。

    取得・取り直しで上限を超えたら 422（画面の 1 文）。
    """
    action = body.get("action")
    if action not in ACTIONS:
        raise _bad()
    bbox = bounds_of(body)
    src = source_of(body)
    n = _areas(action, bbox, src)
    if action == "delete":
        if n == 0:
            return {"message": i18n.t("webui_cache_nothing_to_delete")}
        return {"confirm": i18n.t("tm_delete_confirm").format(n=n)}
    if n > MAX_AREAS:
        raise _over_limit(n)
    if n == 0:
        return {"message": i18n.t("webui_cache_all_cached")}
    word = "tm_dl_force_confirm" if action == "refetch" else "tm_dl_confirm"
    return {"confirm": i18n.t(word).format(n=n) + "\n"
            + i18n.t("tm_dl_size_hint").format(mb=_estimate_mb(n, src))}


def _done_text(result: "dict[str, int]") -> str:
    if "downloaded_5a" in result:
        return i18n.t("tm_dl_done").format(
            dl5a=result["downloaded_5a"], dl5b=result["downloaded_5b"],
            dl_dem=result["downloaded_dem"], skipped=result["skipped"], failed=result["failed"])
    return i18n.t("tm_dl_done_generic").format(
        downloaded=result["downloaded"], skipped=result["skipped"], failed=result["failed"])


class CacheJob:
    """背景の取得 1 本と、その進み具合（`progress` で画面へ）。

    `on_change`＝キャッシュの中身を変えた後に呼ぶ（取得・取り直しの終わりと削除の後）＝計算が
    持ち越した地形を捨てさせる（B-409・`Worker.forget_terrain`）。
    """

    def __init__(self, on_change: "Callable[[], None]" = lambda: None) -> None:
        self._on_change = on_change
        self._lock = threading.Lock()
        self._thread: "threading.Thread | None" = None
        self._cancel = threading.Event()
        self._done = 0
        self._total = 0
        self._message: "str | None" = None       # 終わった 1 文（渡したら消す）
        self._failed = False
        self._deleting = False                     # 削除の最中＝取得を始めさせない

    def running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def _busy(self) -> CacheRequestError:
        return CacheRequestError(409, {"message": i18n.t("webui_cache_busy")})

    def start(self, body: "dict[str, Any]") -> "dict[str, Any]":
        """取得・取り直しを始める（上限は始める前にもう一度見る＝確かめの後に地図が動いても守る）。"""
        from core import dem_prefetch
        action = body.get("action")
        if action not in ("fetch", "refetch"):
            raise _bad()
        bbox = bounds_of(body)
        src = source_of(body)
        n = _areas(action, bbox, src)
        if n > MAX_AREAS:
            raise _over_limit(n)
        force = action == "refetch"
        with self._lock:
            if self._deleting or (self._thread is not None and self._thread.is_alive()):
                raise self._busy()
            self._cancel = threading.Event()
            self._done, self._total = 0, dem_prefetch.count_bbox_tiles(*bbox, source=src)
            self._message, self._failed = None, False
            cancel = self._cancel
            self._thread = threading.Thread(target=self._run, args=(bbox, src, force, cancel),
                                            name="map-cache-fetch", daemon=True)
            self._thread.start()
        return {"started": True}

    def _run(self, bbox: tuple, src: "dem_sources.DemSourceSpec", force: bool,
             cancel: threading.Event) -> None:
        from core import dem_prefetch

        def progress(done: int, total: int) -> None:
            with self._lock:
                self._done, self._total = done, total
        try:
            result = dem_prefetch.prefetch_tiles(*bbox, progress_cb=progress, force=force,
                                                 source=src, cancel=cancel)
        except Exception as e:                        # 取得の中の失敗は数に入る＝ここは想定の外
            logger.exception("map cache: the fetch stopped")
            with self._lock:
                self._message = i18n.t("webui_cache_failed").format(error=e)
                self._failed = True
            return
        finally:
            self._on_change()                         # 途中で止まっても書いた分はある（B-409）
        with self._lock:
            if cancel.is_set():
                self._message = i18n.t("webui_cache_cancelled").format(
                    done=self._done, total=self._total)
            else:
                self._message = _done_text(result)
        logger.info("map cache: fetch finished (force=%s cancelled=%s): %s",
                    force, cancel.is_set(), result)

    def cancel(self) -> "dict[str, Any]":
        self._cancel.set()
        return {}

    def progress(self) -> "dict[str, Any]":
        """`{"running", "done", "total", "text"}`＋終わっていれば 1 度だけ `message`（失敗は `error`）。"""
        with self._lock:
            alive = self._thread is not None and self._thread.is_alive()
            pct = int(self._done / self._total * 100) if self._total else 0
            out: dict[str, Any] = {
                "running": alive, "done": self._done, "total": self._total,
                "text": (i18n.t("webui_cache_cancelling") if alive and self._cancel.is_set()
                         else i18n.t("tm_dl_progress").format(
                             done=self._done, total=self._total, pct=pct))}
            if not alive and self._message is not None:
                out["error" if self._failed else "message"] = self._message
                self._message = None
            return out

    def delete(self, body: "dict[str, Any]") -> "dict[str, Any]":
        """見えている範囲の取得済みを消す（取得の最中は 409）。"""
        from core import dem_cache
        bbox = bounds_of(body)
        src = source_of(body)
        with self._lock:
            if self._deleting or (self._thread is not None and self._thread.is_alive()):
                raise self._busy()
            self._deleting = True
        try:
            result = dem_cache.delete_tile_cache(*bbox, source=src)
        finally:
            with self._lock:
                self._deleting = False
            self._on_change()                         # 消した分を計算が持ち越さない（B-409）
        return {"message": i18n.t("tm_delete_done").format(deleted=result["deleted"])}
