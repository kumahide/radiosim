"""
webui/worker.py
===============
新しい画面の**計算のスレッド 1 本**。

1 回の手順（`step`）:
    版の写しを取る → `config.validate_config` → `SimParams` →
    `engine.terrain_key` が手元の地形と違えば `engine.fetch_terrain(cancel=)` →
    `engine.calculate` → その版の見出しとして載せる。

🔑 **古い入力の取得を止める**（哲学④）＝`submit` の側で、取得中の地形の鍵と新しい入力の鍵が
違えば `cancel` を立てる。地形に効かない欄だけが変わったときは取得を続け、取り終えてから
最新の入力で計算する（取り終えた時点で版が進んでいれば、その版で計算し直す）。

- `Cancelled` は失敗ではない＝次の版へ戻るだけ。
- `DemUnreachableError` は `terrain` の見出し（地形なし＋1 文）。
- 計算の関数は差し替えられる（試験はネットワークを使わない）。

作業面（ステージ10b）＝どの手順も `_step_sheet`（1 回線の面は Link 1.0 ステージ11j でなくした＝
1 回線は複数経路の 1 行・I-263）:

- 複数経路・中継＝`engine.run_paths` で 1 件ずつ取得して計算し、1 件ごとに `sheet` の見出しを
  載せ直す（最初の 1 件までは `computing` の取得の進み具合）。中継は区間を 1 件と数える
- 条件探索＝1 回線の地形（鍵が同じなら使い回す）の上で `scenario.evaluate`＝純計算で速い
  ＝全件そろえて 1 回で載せる
- 全件そろったときだけ全体の語（`verdict.aggregate`＝NG＞REVIEW＞OK・ERROR か空なら ERROR）と
  語ごとの件数（`verdict.counts`）を載せる
- 入力の誤り（面の字・値域・空の表）は `input` の見出し＋1 文＝地形を取る前に弾く。
  ⚠️ 複数経路の行の誤りだけは例外＝その行を ERROR＋1 文にし、ほかの行は計算する
  （`sheets.batch_plan`・2026-11-08 経営者の決定）
- 🔑 **作業面の実行中に版が進めば無条件に取り消す**（条件探索の地形の取得の「地形の鍵が違う
  ときだけ」とは別）＝表の 1 字を直しても、走っている全件は古い入力の結果
- 各件は判定の帯と左の列に出す分（判定の事情・損失の内訳・距離・前提）を持つ＝画面は選んだ行の
  値を出す（`_item_fields`）

行ごとの断面図（ステージ10c）＝見出しに全件の断面は載せない（1 件 1200 点×数十件で重い）。
直近の作業面の各件の (地形, 入力) を版つきで手元に持ち、画面が行を選んだときに
`profile_for(版, 件)` が 1 件だけ作る。版が今と違えば None（古い入力の断面を見せない）。
REVIEW の件の「前提の内訳」（I-283）も同じ形＝`cases_for(版, 件)`（判定の組み合わせは全件で重い）。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from core import config
from core import disclosure
from core import engine
from core import i18n
from core import models
from core import simulation as sim
from core import scenario as scn
from core import units
from core import verdict as vd
from core.sensitivity import VEG_PERTURB_FRAC
from core.verdict import REVIEW
from webui import sheets as sheets_mod
from webui.profile import profile_fields
from webui.state import AppState

logger = logging.getLogger("radiosim")


#: 各件に載せる数＝(名前, 結果の属性)。損失の内訳（`server.breakdown`）の値もここ
#: （距離の項目は `_distance_fields` が別に足す）。
_RESULT_NUMBERS = (
    ("margin", "actual_margin"), ("p_rx", "p_rx"), ("eirp", "eirp"), ("fspl", "fspl"),
    ("diff_loss", "diff_loss"), ("veg_loss", "veg_loss"), ("env_loss", "env_loss"),
    ("rain_loss", "rain_loss"), ("gas_loss", "gas_loss"), ("total_loss", "total_loss"),
)
#: 内訳の行のうち入力から取る数＝(見出しの名前, `SimParams` の属性)。
_PARAM_NUMBERS = (("gain_rx", "gain_rx"), ("sens", "sens"))

#: 複数経路と中継の共通設定のうち検査する欄（旧画面 `views/batch_run._read_base_params` と同じ）。
#: ⚠️ 端点と空中線高は検査しない＝各行が持つ（入力の集合の同じ鍵は条件探索のベース行の値）。
#: `validate_config` を通すと「送受信が同一地点」で正当な実行が偽陽性で止まる（B-018）。
_SHEET_BASE_KEYS = ("freq", "p_tx", "gain_tx", "gain_rx", "sens", "veg_h", "k_factor",
                    "resolution", "rain_rate", "env_type", "diff_method")
#: 共通設定から外す欄＝行が上書きする。形を通すため既定値で埋める（`_make_params` が差し替える）。
_ROW_OWNED_KEYS = ("start", "end", "h_tx", "h_rx")


def _item_fields(label: str, result: Any = None, params: Any = None,
                 error: "Exception | None" = None,
                 overrides: "dict | None" = None,
                 terrain: Any = None) -> "dict[str, Any]":
    """作業面の表の 1 行（名前・語・余裕度・受信電力・両端）と、選んだ行に出す分。失敗は ERROR＋1 文。

    選んだ行に出す分＝判定の事情（幅・裏返る前提・0 m の点数＝B-384・B-385）・損失の内訳
    （EIRP〜マージン＝I-263）・距離・前提の刻印（B-393）＝帯と左の列が選んだ行に追従する（哲学⑧）。
    `overrides`＝条件探索の 1 条件の上書き（`params` はベース）＝前提の刻印と、内訳のうち入力から
    取る行（受信利得・受信感度）とアンテナの向き（空中線高が仰角に効く）に効く。
    `terrain`＝その行の地形（アンテナの向きの仰角が両端の標高を読む・B-436）。地形の断面
    （`models.TerrainProfile`）でなければ向きを出さない＝空欄（試験の偽物の地形もここ）。
    """
    item: dict[str, Any] = {"label": label}
    if params is not None:
        item["tx"] = [float(params.lat_tx), float(params.lon_tx)]
        item["rx"] = [float(params.lat_rx), float(params.lon_rx)]
    if error is not None or result is None:
        item["word"] = vd.ERROR
        item["message"] = str(error) if error is not None else ""
        return item
    item.update(_verdict_fields(result))
    if params is not None:
        applied = scn._apply(params, overrides) if overrides else params
        item.update(_param_numbers(applied))
        item.update(_distance_fields(result, params))
        item.update(_clearance_fields(result))
        if isinstance(terrain, models.TerrainProfile):
            item.update(_aim_fields(terrain, applied))
        item["scope"] = _scope_lines(result, params, overrides)
    return item


def _param_numbers(params: Any) -> "dict[str, float]":
    """損失の内訳のうち入力から取る行（受信利得・受信感度）。桁は `units.DB_DECIMALS`。"""
    return {n: round(float(getattr(params, a)), units.DB_DECIMALS) for n, a in _PARAM_NUMBERS}


def _distance_fields(result: Any, params: Any) -> "dict[str, str]":
    """「距離」の項目（`server.distances`）の値＝人が読む字（桁区切りあり）。

    水平距離は地形の断面と同じ式（`models.calculate_terrain_profile` が使う
    `horizontal_distance_km`）で端点から出す。
    """
    horiz_km = models.horizontal_distance_km(params.lat_tx, params.lon_tx,
                                             params.lat_rx, params.lon_rx)
    return {"slant": units.format_distance(result.slant_dist_km, unit=False),
            "horiz": units.format_distance(horiz_km, unit=False)}


def _clearance_fields(result: Any) -> "dict[str, str]":
    """「第1フレネルゾーン」の項目（`server.clearances`）の値＝F1 遮蔽率と F1 侵入深さの字（B-437）。

    CSV の `f1_pct`・`f1_depth_x` と同じ `units` の関数と桁（率は 100% で頭打ち・深さは打ち切らない）。
    どちらも結果の `blocked_ratio`（上限なしの生値）から出す＝率が 100% のとき、突き抜けた深さは
    侵入深さでしか読めない（3.x の I-077）。
    """
    pct = float(result.blocked_ratio)
    return {"f1_obs": units.format_blocked_ratio(pct, unit=False),
            "f1_depth": units.format_f1_depth(pct, unit=False)}


def _aim_fields(terrain: Any, params: Any) -> "dict[str, str]":
    """「アンテナの向き」の項目（`server.aims`）の値＝両端から相手を見た「真方位 / 仰角」の字（B-436）。

    3.9 の帳票の「TX指向 (AZ/EL)」と同じ関数・同じ桁（方位 0.1°・仰角は符号つき 0.1°）。
    両端の標高は計算と同じ `elevs_with_curve` の端（曲率の補正は端で 0・欠けた標高は計算と
    同じく 0 m）＝斜距離と同じ両端の高さから出す。仰角の曲率は地形の断面と同じ等価地球係数。
    """
    az_tx = models.bearing_deg(params.lat_tx, params.lon_tx, params.lat_rx, params.lon_rx)
    az_rx = models.bearing_deg(params.lat_rx, params.lon_rx, params.lat_tx, params.lon_tx)
    # 仰角は判定の刻印（I-277）と同じ 1 本＝`models.end_elevation_angles`。
    el_tx, el_rx = models.end_elevation_angles(terrain, params.h_tx, params.h_rx)
    return {"aim_tx": f"{az_tx:.1f} / {el_tx:+.1f}",
            "aim_rx": f"{az_rx:.1f} / {el_rx:+.1f}"}


def _error_row(batch: Any, label: str, note: str) -> Any:
    """複数経路の誤りの行（`PathRow` が作れなかった行）の控え＝名前と備考だけ。

    座標と高さは NaN＝書き手が空にする（`summary.csv` の高さ・KML の Error の枝）。旧画面は
    解析の誤りで全体を止めるので、この形の行は新しい画面だけが作る（判断点 ②＝件数が画面と同じ）。
    """
    nan = float("nan")
    return batch.PathRow(path_id=label, lat_tx=nan, lon_tx=nan, lat_rx=nan, lon_rx=nan,
                         h_tx=nan, h_rx=nan, note=note)


class _InputProblem(Exception):
    """作業面の入力の誤り＝`input` の見出しの 1 文。"""


def _verdict_fields(result: Any) -> "dict[str, Any]":
    """1 件の結果から、判定の帯と損失の内訳に出す分（入力から取る行と距離は呼ぶ側が足す）。"""
    verdict = getattr(result, "verdict", None)
    word = verdict.word if verdict is not None else result.status
    fields: dict[str, Any] = {"word": word}
    for name, attr in _RESULT_NUMBERS:
        fields[name] = round(float(getattr(result, attr)), units.DB_DECIMALS)   # dB の桁は units
    # 前提を振った余裕度の幅（ERROR・v1 は無い）と、REVIEW を裏返す前提（帳票と同じ字）
    if verdict is not None and verdict.worst_margin is not None and verdict.best_margin is not None:
        fields["worst"] = round(float(verdict.worst_margin), units.DB_DECIMALS)
        fields["best"] = round(float(verdict.best_margin), units.DB_DECIMALS)
    if verdict is not None and verdict.word == REVIEW and verdict.flipped_by:
        fields["flipped"] = i18n.t("html_verdict_flipped").format(
            list=disclosure.flipped_list_text(verdict.flipped_by))
    # 標高データの無い標本を 0 m として使った点数（帳票の開示と同じ字＝`no_tile_is_sea_level`
    # は DISCLOSED・B-385）。無効画素も同じ形で名乗る（帳票と同じ並び）
    if verdict is not None:
        notes = [i18n.t(key).format(n=n) for key, n in (
            ("html_verdict_no_tile", verdict.dem_no_tile),
            ("html_verdict_invalid_pixel", verdict.dem_invalid_pixel)) if n]
        if notes:
            fields["dem_notes"] = notes
    return fields


#: 裏返る前提のうち、条件探索の入力で動かせるもの（I-283）＝植生高は掃引・環境区分と回折の方式は比較。
#: 残り（合成・地面反射・無効画素の埋め直し）は利用者の入力ではない＝「入力では動かせない前提」と名乗る。
_SENDABLE_AXES = ("veg_h", "env_type", "diff_method")
#: 植生高を掃引で送るときの点数＝判定の振り幅（×(1±`VEG_PERTURB_FRAC`)）を 5% 刻みで（両端を含む）。
_VEG_SWEEP_POINTS = 13


def _case_text(axis: str, value: str) -> str:
    """組み合わせで変えた前提 1 つの字（例「植生高 13 m」「環境区分 農村」）。"""
    name = i18n.t(f"html_verdict_axis_{axis}")
    if axis == "veg_h":
        return f"{name} {value} m"
    if axis == "env_type":
        return f"{name} {i18n.t(f'env_{value}')}"
    if axis == "diff_method":
        return f"{name} {i18n.t(f'diff_opt_{value}')}"
    if axis == "ground_reflection":
        return f"{name} {value} dB"
    if axis == "diff_veg_compose":
        return i18n.t("webui_case_compose_max")
    return i18n.t("webui_case_refilled")


def _cases_fields(verdict: Any, params: Any) -> "dict | None":
    """REVIEW の行の「前提の内訳」（I-283）＝判定が回した組み合わせごとの変えた前提・余裕度・判定と、
    条件探索で確かめる口に渡す中身。REVIEW でない行・組を回していない行（v1・ERROR）は None。

    並び＝基準を先頭に、裏返った組を上へ（変えた前提の少ない順・基準 OK なら悪い順・NG なら良い順）。
    数値は判定と同じ（`Verdict.cases`）＝新しい計算はしない。
    """
    if verdict is None or verdict.word != REVIEW or not verdict.cases:
        return None
    base_word = vd.word_for_margin(verdict.base_margin)
    sign = 1 if base_word == vd.OK else -1
    rows = []
    for moved, margin in verdict.cases:
        word = vd.word_for_margin(margin)
        rows.append({"moved": [_case_text(a, v) for a, v in moved], "n": len(moved),
                     "margin": round(float(margin), units.DB_DECIMALS), "word": word,
                     "flips": word != base_word})
    rows.sort(key=lambda r: (r["n"] != 0, not r["flips"], r["n"], sign * r["margin"]))
    fixed = [a for a in verdict.flipped_by if a not in _SENDABLE_AXES]
    fields: dict[str, Any] = {"rows": rows}
    if fixed:
        fields["fixed"] = i18n.t("webui_cases_fixed").format(list=disclosure.flipped_list_text(fixed))
    send: dict[str, Any] = {}
    veg = float(params.veg_h)
    if "veg_h" in verdict.flipped_by and veg > 0:
        lo_v, hi_v = config.VALIDATION_RULES["veg_h"][:2]
        lo = max(lo_v, veg * (1 - VEG_PERTURB_FRAC))
        hi = min(hi_v, veg * (1 + VEG_PERTURB_FRAC))
        send["sweep"] = {"axis": "veg_h", "from": f"{round(lo, 2):g}", "to": f"{round(hi, 2):g}",
                         "points": str(_VEG_SWEEP_POINTS), "by": "to"}   # 刻みで打っていても終了で送る
    compare: list[dict[str, str]] = []
    if "env_type" in verdict.flipped_by:
        env = params.env_type if params.env_type in models.ENV_COEFFS else models.ENV_DEFAULT
        i = models.ENV_KEYS.index(env)
        compare += [{"env_type": models.ENV_KEYS[j]} for j in (i - 1, i + 1)
                    if 0 <= j < len(models.ENV_KEYS)]
    if "diff_method" in verdict.flipped_by:
        base_diff = models.normalize_diff_method(params.diff_method)
        compare += [{"diff_method": d} for d in (models.DIFF_METHOD_SINGLE, models.DIFF_METHOD_MULTI)
                    if d != base_diff]
    if compare:
        send["compare"] = compare
    if send:
        fields["send"] = send
    return fields


def _scope_lines(result: Any, params: Any, overrides: "dict | None" = None) -> "list[str]":
    """この結果に付く前提の刻印（B-393）＝帳票と同じ字・CSV の `scope_notes` 列と同じキー。"""
    return disclosure.handling_lines(disclosure.scope_keys(params, overrides, result))


class Worker:
    def __init__(
        self,
        state: AppState,
        *,
        fetch: "Callable[..., Any]" = engine.fetch_terrain,
        calc: "Callable[..., Any]" = engine.calculate,
        key: "Callable[[Any], Any]" = engine.terrain_key,
        validate: "Callable[[dict], list[str]]" = config.validate_config,
        profile: "Callable[[Any, Any], dict | None]" = profile_fields,
    ) -> None:
        self.state = state
        self._fetch, self._calc, self._key, self._validate = fetch, calc, key, validate
        self._profile = profile
        self._lock = threading.Lock()
        self._cancel: "threading.Event | None" = None    # 取得中の地形の取り消し
        self._fetch_key: Any = None                      # 取得中の地形の鍵
        self._terrain: Any = None
        self._terrain_key: Any = None
        #: 地図のキャッシュの世代（B-409）＝取り直し・削除で進む。持ち越した地形は、取り始めた
        #: 時の世代（`_terrain_gen`）が今の世代と同じときだけ使う
        self._cache_gen = 0
        self._terrain_gen = -1
        self._sheet_cancel: "threading.Event | None" = None   # 作業面の実行の取り消し
        self._shapes: "tuple[int, list]" = (0, [])        # (版, 各件の (地形, 入力) か None)
        self._runs: "tuple[int, str, Any]" = (0, "", None)   # (版, 面, 全件の結果)＝保存の元
        self._wake = threading.Event()
        self._wake.set()                                 # 起動したら 1 回は計算する

    # ---- HTTP のスレッドから ---------------------------------------------
    def submit(self, changes: dict, *, workspace: "str | None" = None,
               sheets: "dict | None" = None, profile: "str | None" = None,
               batch_rows: "dict | None" = None) -> int:
        """入力を変え、地形に効く欄が変わったら取得中の地形を取り消す。今の版を返す。

        作業面と面の入力（ステージ10a）・計算方式（`.rsproj` を開いたとき）は `state.update` へ
        そのまま渡す（形の検査も向こう）。方式は地形の鍵（双線形か）にも効く。
        """
        version = self.state.update(changes, workspace=workspace, sheets=sheets, profile=profile,
                                    batch_rows=batch_rows)
        _, inputs = self.state.snapshot()
        new_key = self._key_or_none(inputs)
        with self._lock:
            if self._cancel is not None and self._fetch_key != new_key:
                self._cancel.set()
            if self._sheet_cancel is not None:           # 作業面は版が進めば無条件
                self._sheet_cancel.set()
        self._wake.set()
        return version

    def forget_terrain(self) -> None:
        """地図のキャッシュを取得・取り直し・削除した（B-409）＝持ち越した地形を次の回で取り直させる。

        版は進めない（入力は変わっていない）＝次に計算する回から効く。
        """
        with self._lock:
            self._cache_gen += 1

    def profile_for(self, version: int, item: int) -> "dict | None":
        """作業面の `item` 件目の断面図（`version` が今の版で、その件に地形があるときだけ）。"""
        with self._lock:
            shapes_version, shapes = self._shapes
        if version != shapes_version or version != self.state.version:
            return None
        if not 0 <= item < len(shapes) or shapes[item] is None:
            return None
        terrain, params, _verdict = shapes[item]
        try:
            return self._profile(terrain, params)
        except Exception:
            logger.exception("webui: 行の断面図に失敗")
            return None

    def cases_for(self, version: int, item: int) -> "dict | None":
        """作業面の `item` 件目の「前提の内訳」（I-283）＝REVIEW の件だけ。版が古ければ None。"""
        with self._lock:
            shapes_version, shapes = self._shapes
        if version != shapes_version or version != self.state.version:
            return None
        if not 0 <= item < len(shapes) or shapes[item] is None:
            return None
        _terrain, params, verdict = shapes[item]
        return _cases_fields(verdict, params)

    def sheet_run(self) -> "tuple[str, Any] | None":
        """今の版の作業面の全件の結果＝`(面, 中身)`。そろっていなければ None（保存の元・10d）。

        中身＝複数経路は `batch.PathResult` の並び（表の順・誤りの行も ERROR の 1 件）・
        中継は `multihop.MultiHopRun`・条件探索は `scenario.ScenarioRun`＝旧画面の書き手がそのまま読む形。
        """
        with self._lock:
            version, workspace, run = self._runs
        if run is None or version != self.state.version:
            return None
        return workspace, run

    def _keep_shapes(self, version: int, shapes: list) -> None:
        with self._lock:
            self._shapes = (version, shapes)

    def _keep_run(self, version: int, workspace: str, run: Any) -> None:
        with self._lock:
            self._runs = (version, workspace, run)

    def _key_or_none(self, inputs: dict) -> Any:
        if self._validate(inputs):
            return None
        try:
            return self._key(sim.SimParams(inputs))
        except (ValueError, KeyError, IndexError):
            return None

    # ---- 計算のスレッド --------------------------------------------------
    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            if not self._wake.wait(0.5):
                continue
            self._wake.clear()
            try:
                self.step()
            except Exception:                            # 1 回の失敗でスレッドを殺さない
                logger.exception("webui: 計算の手順で予期しない例外")

    def step(self) -> None:
        version, inputs = self.state.snapshot()
        ws_version, workspace, sheets = self.state.workspace_snapshot()
        if ws_version != version:                        # 2 つの写しの間に入力が進んだ
            self._wake.set()
            return
        self._step_sheet(version, inputs, workspace, sheets)

    # ---- 作業面 ------------------------------------------------------------
    def _step_sheet(self, version: int, inputs: dict, workspace: str, sheets: dict) -> None:
        try:
            if workspace == "scenario":
                self._run_scenario(version, inputs, sheets["scenario"])
            else:
                self._run_paths(version, inputs, workspace, sheets[workspace])
        except sim.Cancelled:
            self._wake.set()                             # 新しい版でやり直す
        except sim.DemUnreachableError as e:
            self.state.publish(version, "terrain",
                               message=str(e) or sim.dem_unreachable_message())
        except _InputProblem as e:
            self.state.publish(version, "input", message=str(e))
        except Exception as e:
            logger.exception("webui: 作業面の実行に失敗")
            self.state.publish(version, "error", message=str(e))

    def _publish_sheet(self, version: int, workspace: str, items: list, total: int,
                       **extra: Any) -> None:
        fields: dict[str, Any] = {"workspace": workspace, "items": items,
                                  "done": len(items), "total": total, **extra}
        if len(items) == total:                          # 全件そろったときだけ全体を言う
            words = [it["word"] for it in items]
            fields["overall"] = vd.aggregate(words)
            fields["counts"] = vd.counts(words)
        self.state.publish(version, "sheet", **fields)

    def _sheet_base(self, inputs: dict) -> Any:
        """複数経路と中継の共通設定（端点と空中線高は行が持つ＝入力の集合の同じ鍵は使わない）。"""
        for key in _SHEET_BASE_KEYS:
            reason = config.validate_value(key, inputs[key])
            if reason is not None:
                raise _InputProblem(f"[{key}] {reason}")
        base = dict(inputs)
        base.update({k: config.DEFAULT_CONFIG[k] for k in _ROW_OWNED_KEYS})
        return sim.SimParams(base)

    def _run_paths(self, version: int, inputs: dict, workspace: str, sheet: Any) -> None:
        from report import batch                         # matplotlib を引く＝ここで読む（I-232）
        from report import multihop as mh
        # plan＝表の順の (行か None, 名前, 誤りの 1 文か None)。複数経路は誤りの行だけ ERROR
        # （`sheets.batch_plan`）・中継は鎖なので形の誤りで全体を入力待ちにする
        path: Any = None                                 # 中継の `MultiHopPath`（複数経路は無い）
        if workspace == "batch":
            if not sheet:
                raise _InputProblem(i18n.t("verr_empty"))
            plan = sheets_mod.batch_plan(sheet)
        else:
            try:
                path = sheets_mod.multihop_path(sheet)
            except ValueError as e:
                raise _InputProblem(str(e)) from None
            problems = mh.validate_path(path)
            if problems:
                raise _InputProblem(problems[0])
            plan = [(r, r.note, None) for r in mh.hop_rows(path)]   # 「P1 → 中継」
        base = self._sheet_base(inputs)
        cancel = self._start_sheet(version)
        try:
            items: list = []
            shapes: list = []
            results: list = []                           # 保存の元（`batch.PathResult`）
            outcomes = iter(engine.run_paths(
                [row for row, _label, err in plan if err is None],
                lambda row: batch._make_params(row, base), cancel=cancel,
                on_progress=lambda done, num: self.state.set_progress(version, int(done), int(num)),
                label=lambda row: row.path_id, fetch=self._fetch, calc=self._calc))
            for i, (row, label, err) in enumerate(plan):
                if err is not None:
                    items.append(_item_fields(label, error=ValueError(err)))
                    shapes.append(None)
                    note = sheet[i].get("note", "") if workspace == "batch" else ""
                    results.append(batch.PathResult(row=_error_row(batch, label, note),
                                                    result=None, error=ValueError(err)))
                else:
                    _, out = next(outcomes)
                    items.append(_item_fields(label, out.result, out.params, out.error,
                                              terrain=out.terrain))
                    has_shape = out.terrain is not None and out.params is not None
                    shapes.append((out.terrain, out.params, getattr(out.result, "verdict", None))
                                  if has_shape else None)
                    results.append(batch.PathResult(row=row, result=out.result, terrain=out.terrain,
                                                    params=out.params, error=out.error))
                self._keep_shapes(version, list(shapes))     # 載せる前に＝行を選べば出る
                if len(results) == len(plan):            # 全件＝見出しより先に置く（保存が間に合う）
                    if workspace == "batch":
                        self._keep_run(version, workspace, results)
                    else:
                        self._keep_run(version, workspace, mh.MultiHopRun(path=path, hops=results))
                self._publish_sheet(version, workspace, list(items), len(plan))
        finally:
            self._end_sheet()

    def _run_scenario(self, version: int, inputs: dict, spec: Any) -> None:
        problems = self._validate(inputs)
        if problems:
            raise _InputProblem(problems[0])
        params = sim.SimParams(inputs)
        try:
            conds, axis, values = sheets_mod.conditions(spec)
        except ValueError as e:
            raise _InputProblem(str(e)) from None
        problems = scn.validate_base(params)
        if problems:
            raise _InputProblem(problems[0])
        key = self._key(params)
        with self._lock:
            stale = self._terrain_gen != self._cache_gen
        if key != self._terrain_key or stale:
            if not self._fetch_terrain(version, params, key):
                return
            if self.state.version != version:            # 取得の間に入力が進んだ
                self._wake.set()
                return
        cancel = self._start_sheet(version)
        try:
            points = scn.evaluate(self._terrain, params, conds, cancel=cancel, calc=self._calc)
        finally:
            self._end_sheet()
        # 両端は全件が同じ経路（地図は 1 本＝選んだ件か全体の語の色で描く）
        items = [{**_item_fields(p.label, p.result, params, overrides=p.overrides,
                                 terrain=self._terrain),
                  "overrides": dict(p.overrides)}
                 for p in points]
        # 断面は全件が同じ地形＝空中線高の上書きだけが線を変える（`scenario._apply` と同じ入力）
        self._keep_shapes(version, [(self._terrain, scn._apply(params, c.overrides),
                                     getattr(p.result, "verdict", None))
                                    for c, p in zip(conds, points)])
        self._keep_run(version, "scenario", scn.ScenarioRun(
            kind=spec["mode"], base_params=params, terrain=self._terrain, points=points,
            axis=axis, axis_values=list(values)))
        self._publish_sheet(version, "scenario", items, len(conds),
                            mode=spec["mode"], axis=axis, values=list(values))

    def _start_sheet(self, version: int) -> threading.Event:
        """作業面の取り消しを置く。置く前に版が進んでいたら、置いた時点で立てる。"""
        cancel = threading.Event()
        with self._lock:
            self._sheet_cancel = cancel
        if self.state.version != version:
            cancel.set()
        return cancel

    def _end_sheet(self) -> None:
        with self._lock:
            self._sheet_cancel = None

    def _fetch_terrain(self, version: int, params: Any, key: Any) -> bool:
        cancel = threading.Event()
        with self._lock:
            self._cancel, self._fetch_key = cancel, key
            gen = self._cache_gen                        # 取り始めた時の世代（取る間に進めば次で取り直す）
        total = int(getattr(params, "num", 0))
        try:
            terrain = self._fetch(
                params,
                lambda done: self.state.set_progress(version, int(done), total),
                cancel=cancel)
        except sim.Cancelled:
            self._wake.set()                             # 新しい版で取り直す
            return False
        except sim.DemUnreachableError as e:
            self.state.publish(version, "terrain",
                               message=str(e) or sim.dem_unreachable_message())
            return False
        except Exception as e:
            logger.exception("webui: 地形の取得に失敗")
            self.state.publish(version, "error", message=str(e))
            return False
        finally:
            with self._lock:
                self._cancel, self._fetch_key = None, None
        self._terrain, self._terrain_key = terrain, key
        with self._lock:
            self._terrain_gen = gen
        return True
