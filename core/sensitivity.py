"""
sensitivity.py
==============
既存パイプライン（`models.calculate_terrain_profile` / `calculate_propagation` /
`calculate_link_budget`）を摂動条件で数回まわし、余裕度[dB]の**幅**を出す層。

🔑 **モデルは1行も変えない**（ロードマップ 3.4 決定＝「モデル無変更で測るだけ」）。
新しい式は増やさず、既存の純粋関数を素通しで呼ぶだけ＝採否の判断（3.5）はここでは
行わない。`core/diffraction.py`（B-130 分割）と同じ位置づけの独立モジュール
（`models.py` は残り行数が少なく、かつこの層は「計算の組み合わせ」であって
「新しい物理」ではないので models.py には足さない）。

軸（ロードマップ 3.4 ステージ4 で確定）:
  植生高±／環境区分1段／回折 single⇄bullington／
  回折+植生の合成（B-132・和⇄大きいほう）／解像度（B-128・要 DEM 再取得）／
  地面反射の包絡線（`core/ground_reflection.py`）。
  DEM 標高±＝**計算プロファイル v3 だけが出す**（B-232・Link 1.1）＝両端を据え置き、途中の
  地形だけを ±3 m 動かす（`perturb_mid_terrain`）。⛔ v1・v2 は出さない＝3.4RC1 から伏せた
  一律シフトは幅が原理的にゼロで、帳票が「変化なし」と誤った開示を出していた。多ホップの
  argmin の注記は Pro の `radiosim_pro/report_multihop.py` が止めたまま（表示はステージ4）。

ステージ4 は**計算のみ**。帳票への表示配線はステージ6。
"""
import dataclasses
from dataclasses import dataclass
from typing import Callable

import numpy as np

from core import calc_profile
from core import ground_reflection
from core import models
from core import terrain_grid
from core.assumptions import OPEN, Assumption

#: 式（幅の出し方）の前提（I-239・器と 3 値の意味は `core/assumptions.py`）。
#: ⚠️ ここの幅は軸を 1 つずつ動かした表＝複数の前提が同時に不利な場合は見ない。判定（OK／NG／
#: REVIEW）はこの幅を使わず、`verdict.judge` が全組み合わせで見る（I-235・宣言は `verdict.ASSUMPTIONS`）。
ASSUMPTIONS: tuple[Assumption, ...] = (
    Assumption("resolution_axis_reaches_no_report", "解像度の軸は計算できても、どの帳票にも出ない",
               OPEN, issue="B-231"),
    # ⚠️ 既定の方式（いまは v2）の話＝既定を v3 へ切り替えるコミットでこの行を外す
    # （`tests/test_sensitivity.py::test_the_dem_axis_declaration_follows_the_default_profile` が赤で知らせる）。
    Assumption("no_dem_elevation_axis",
               "既定の方式（v2）は DEM 標高 ±3 m の軸を出さない（一律シフトでは幅が常に 0）＝v3 だけが途中の地形を動かして出す",
               OPEN, test="tests/test_sensitivity.py::test_dem_elev_axis_is_not_emitted_before_v3", issue="B-232"),
)

#: DEM 標高の摂動量 [m]。根拠: `experiments/phase0_survey_accuracy.py` の
#: 「10m メッシュ DEM 読み取り誤差 ±3.00m」（ユーザー確認済み・2026-09-13）。
DEM_PERTURB_M: float = 3.0

#: DEM 標高の摂動を両端から 0 → `DEM_PERTURB_M` へ線形に立ち上げる幅 [m]（v3・B-232）。
#: 🔑 アンテナの足元（両端）は据え置く＝設置点の標高は測量や現地で分かる値で、誤るのは途中の
#: DEM の読み、という想定。立ち上げずに途中だけ動かすと、アンテナの真横に 3 m の段が立って
#: B-435 と同じ型の壁を作る。幅は B-435 の `models.VEG_END_CLEAR_M` と同じ 30 m
#: （2026-12-18 経営者の選択）＝同じ値だが意味は別なので定数も別に持つ。
DEM_PERTURB_RAMP_M: float = 30.0

#: 植生高の摂動率。絶対量でなく相対値にする理由＝低木〜高木まで一律の絶対量では
#: 非現実的な幅になる（ユーザー確認済み・2026-09-13）。
VEG_PERTURB_FRAC: float = 0.30


@dataclass
class AxisRange:
    """1軸ぶんの余裕度[dB]の幅。"""
    label:    str
    baseline: float
    low:      float   # margin[dB]（小さい側）
    high:     float   # margin[dB]（大きい側）


@dataclass
class SensitivityResult:
    """1本の回線ぶんの感度計算結果。"""
    baseline_margin:   float
    axes:              "dict[str, AxisRange]"
    ground_reflection: "ground_reflection.TwoRayEnvelope | None"
    resolution:        "AxisRange | None"


@dataclass
class HopInputs:
    """多ホップの1ホップぶんの入力（`compute_multihop_argmin` 用）。"""
    terrain:     models.TerrainProfile
    h_tx:        float
    h_rx:        float
    freq_mhz:    float
    veg_h:       float
    initial_k:   float
    diff_method: str
    env_type:    str
    rain_rate:   float
    p_tx:        float
    gain_tx:     float
    gain_rx:     float
    sens:        float
    profile:     str = calc_profile.DEFAULT_PROFILE


def _margin_for(
    terrain: models.TerrainProfile,
    h_tx: float, h_rx: float, freq_mhz: float, veg_h: float, initial_k: float,
    diff_method: str, env_type: str, rain_rate: float,
    p_tx: float, gain_tx: float, gain_rx: float, sens: float,
    profile: str = calc_profile.DEFAULT_PROFILE,
) -> float:
    """既存パイプラインを1回まわして余裕度[dB]だけを返す（新しい式は無い）。"""
    prop = models.calculate_propagation(
        terrain, h_tx, h_rx, freq_mhz, veg_h, initial_k, diff_method, env_type, rain_rate,
        profile=profile,
    )
    result = models.calculate_link_budget(prop, freq_mhz, p_tx, gain_tx, gain_rx, sens)
    return result.actual_margin


def _margin_for_hop(hop: HopInputs) -> float:
    return _margin_for(
        hop.terrain, hop.h_tx, hop.h_rx, hop.freq_mhz, hop.veg_h, hop.initial_k,
        hop.diff_method, hop.env_type, hop.rain_rate,
        hop.p_tx, hop.gain_tx, hop.gain_rx, hop.sens, hop.profile,
    )


def rebuild_terrain(
    terrain: models.TerrainProfile,
    lat_tx: float, lon_tx: float, lat_rx: float, lon_rx: float,
    raw_elevs: np.ndarray,
) -> models.TerrainProfile:
    """`terrain` と同じ緯度経度・曲率・標本位置のまま、標高だけ差し替えて作り直す。

    🔑 **公開関数にした理由（ステージ6）**＝多ホップの argmin（Pro の `radiosim_pro/report_multihop.py`）が
    「全ホップへ同じ DEM オフセットを一括適用する」ために同じ再構築を要る。
    private のままだと帳票層が同じロジックを書き写すことになる（二重管理）。
    """
    return models.calculate_terrain_profile(
        raw_elevs = raw_elevs,
        lat_tx = lat_tx, lon_tx = lon_tx, lat_rx = lat_rx, lon_rx = lon_rx,
        earth_k = terrain.earth_k,
        frac_axis = terrain.frac_axis,
    )


def shift_dem(terrain: models.TerrainProfile, delta_m: float) -> models.TerrainProfile:
    """`terrain` の標高を一律 `delta_m` だけ底上げ/沈める（緯度経度を使わない軽量版）。

    ⚠️ **余裕度を動かさない**（B-232＝`tests/test_sensitivity.py::test_uniform_dem_shift_is_inert` が
    固定する根拠）＝製品の軸は v3 の `perturb_mid_terrain`。ここは「一律では幅が出ない」ことの証人。

    🔑 3.4 では多ホップの argmin（ステージ6・Pro の `radiosim_pro/report_multihop.py`）専用だった＝`rebuild_terrain` は
    緯度経度から水平距離・曲率補正を作り直すが、DEM の系統誤差は**曲率と無関係に
    標高だけ動く**ので、既存の曲率補正量（`elevs_with_curve − raw_elevs`、`nan` は
    0 扱い）を保ったまま両方へ同じ量を足すだけでよい。`report.batch.PathResult`
    は緯度経度を `row` 側に持ち `HopInputs` には無いので、これなら座標を
    引き回さずに全ホップへ同じ摂動を一括適用できる。

    `nan`（DEM 取得失敗の標本）はそのまま `nan` を保つ（`fail_pct` の算出源）。
    """
    raw = np.asarray(terrain.raw_elevs, dtype=float)
    curve = np.asarray(terrain.elevs_with_curve, dtype=float)
    curvature_correction = curve - np.where(np.isnan(raw), 0.0, raw)
    new_raw = raw + delta_m
    new_calc_base = np.where(np.isnan(new_raw), 0.0, new_raw)
    return dataclasses.replace(
        terrain,
        raw_elevs        = new_raw,
        elevs_with_curve = new_calc_base + curvature_correction,
    )


def perturb_mid_terrain(
    terrain: models.TerrainProfile, delta_m: float, ramp_m: float = DEM_PERTURB_RAMP_M,
) -> models.TerrainProfile:
    """両端を据え置き、途中の地形だけを `delta_m` 動かす（v3 の DEM 標高の軸・B-232）。

    重み＝端からの距離 `min(d, D − d)` を `ramp_m` で割って [0, 1] に収めた値。両端の標本は
    重み 0（見通し線の基準＝アンテナの足元が動かない）、端から `ramp_m` より内側は
    `delta_m` そのもの。経路が `2 × ramp_m` より短いと、真ん中でも `delta_m` に届かない。

    🔑 一律のずらし（`shift_dem`）と違い、見通し線と途中の地形の離れが変わる＝回折・遮蔽率・
    植生の吸収が動く。曲率補正量は `shift_dem` と同じく保つ。`nan`（DEM 取得失敗の標本）は
    `nan` のまま。標本の位置は `d_km_axis` で引く（等間隔とは限らない・B-150）。
    """
    raw = np.asarray(terrain.raw_elevs, dtype=float)
    curve = np.asarray(terrain.elevs_with_curve, dtype=float)
    curvature_correction = curve - np.where(np.isnan(raw), 0.0, raw)
    d_m = np.asarray(terrain.d_km_axis, dtype=float) * 1000.0
    total_m = terrain.horiz_dist_km * 1000.0
    weight = np.clip(np.minimum(d_m, total_m - d_m) / ramp_m, 0.0, 1.0)
    new_raw = raw + delta_m * weight
    new_calc_base = np.where(np.isnan(new_raw), 0.0, new_raw)
    return dataclasses.replace(
        terrain,
        raw_elevs        = new_raw,
        elevs_with_curve = new_calc_base + curvature_correction,
    )


def mid_terrain_perturbation(delta_m: float) -> "Callable[[HopInputs], HopInputs]":
    """`compute_multihop_argmin` に渡す摂動＝全ホップの途中の地形を同じ向きに `delta_m` 動かす（B-232）。

    🔑 各ホップの両端（中継点のアンテナの足元）は据え置く＝単一回線の軸と同じ想定。
    """
    def _perturb(hop: HopInputs) -> HopInputs:
        return dataclasses.replace(hop, terrain=perturb_mid_terrain(hop.terrain, delta_m))
    return _perturb


def compute_link_sensitivity(
    terrain: models.TerrainProfile,
    lat_tx: float, lon_tx: float, lat_rx: float, lon_rx: float,
    h_tx: float, h_rx: float, freq_mhz: float, veg_h: float, initial_k: float,
    diff_method: str, env_type: str, rain_rate: float,
    p_tx: float, gain_tx: float, gain_rx: float, sens: float,
    *,
    fetch_alt_resolution: "Callable[[str], np.ndarray] | None" = None,
    profile: str = calc_profile.DEFAULT_PROFILE,
) -> SensitivityResult:
    """1本の回線について、摂動軸ごとの余裕度[dB]の幅を計算する。

    Args:
        lat_tx/lon_tx/lat_rx/lon_rx: `terrain` を再構築する（DEM 標高±・解像度の軸で
            `calculate_terrain_profile` を作り直すため）緯度経度。
        fetch_alt_resolution: 解像度軸を計算する場合のみ渡す。`level` を受け取り
            その解像度の標高配列を返す callable（DEM 再取得＝I/O はこの層に持ち込まず
            呼び出し側が担当する）。`None` なら解像度軸は省く。
        profile: 計算のプロファイル。**製品の経路は必ず渡す**（帳票の余裕度と同じ方式で振る）。
    """
    baseline_margin = _margin_for(
        terrain, h_tx, h_rx, freq_mhz, veg_h, initial_k, diff_method, env_type, rain_rate,
        p_tx, gain_tx, gain_rx, sens, profile,
    )

    def margin_with(*, terrain_v=None, veg_h_v=None, env_type_v=None, diff_method_v=None) -> float:
        t = terrain if terrain_v is None else terrain_v
        return _margin_for(
            t, h_tx, h_rx, freq_mhz,
            veg_h if veg_h_v is None else veg_h_v,
            initial_k,
            diff_method if diff_method_v is None else diff_method_v,
            env_type if env_type_v is None else env_type_v,
            rain_rate, p_tx, gain_tx, gain_rx, sens, profile,
        )

    axes: "dict[str, AxisRange]" = {}

    # ── DEM 標高±（B-232・v3 だけ）─────────────────────────────
    # 🔴 **一律シフトでは幅が原理的にゼロになる**＝h_tx/h_rx は地表からの相対高
    # （AGL）なので、地形も両端も同じ量だけ動かすと LOS の基準線とクリアランスの
    # 相対関係が一切変わらない（`tests/test_sensitivity.py::test_uniform_dem_shift_is_inert`）。
    # 3.4RC1〜v2 は帳票の「変化なし：DEM 標高 ±3 m」という**事実に反する開示**を止めるため
    # 軸ごと伏せた（言えないなら名乗らない）。
    # 🔑 v3 は両端を据え置き途中の地形だけを動かす（`perturb_mid_terrain`・2026-12-18 経営者の選択）。
    # v1・v2 の帳票は当時のまま軸を出さない＝数字が動く直しは新しいプロファイルの側にだけ入れる。
    if calc_profile.perturbs_mid_terrain(profile):
        m_lo = margin_with(terrain_v=perturb_mid_terrain(terrain, -DEM_PERTURB_M))
        m_hi = margin_with(terrain_v=perturb_mid_terrain(terrain, +DEM_PERTURB_M))
        margins = [m_lo, m_hi, baseline_margin]
        axes["dem_elev"] = AxisRange("dem_elev", baseline_margin, min(margins), max(margins))

    # ── 植生高± ────────────────────────────────────────────
    # 🔑 入力していない量は振らない（`scope_notes` の `veg_uniform` と同じ原則）。
    if veg_h > 0.0:
        m_lo = margin_with(veg_h_v=veg_h * (1.0 - VEG_PERTURB_FRAC))
        m_hi = margin_with(veg_h_v=veg_h * (1.0 + VEG_PERTURB_FRAC))
        axes["veg_h"] = AxisRange("veg_h", baseline_margin, min(m_lo, m_hi), max(m_lo, m_hi))

    # ── 環境区分1段 ─────────────────────────────────────────
    # models.ENV_KEYS の並びは既に urban(損失大) → … → los(損失小)。
    resolved_env = env_type if env_type in models.ENV_COEFFS else models.ENV_DEFAULT
    idx = models.ENV_KEYS.index(resolved_env)
    neighbors = [models.ENV_KEYS[i] for i in (idx - 1, idx + 1) if 0 <= i < len(models.ENV_KEYS)]
    if neighbors:
        margins = [margin_with(env_type_v=e) for e in neighbors] + [baseline_margin]
        axes["env_type"] = AxisRange("env_type", baseline_margin, min(margins), max(margins))

    # ── 回折 single⇄bullington ─────────────────────────────
    other_method = (
        models.DIFF_METHOD_SINGLE
        if models.normalize_diff_method(diff_method) == models.DIFF_METHOD_MULTI
        else models.DIFF_METHOD_MULTI
    )
    m_other = margin_with(diff_method_v=other_method)
    axes["diff_method"] = AxisRange(
        "diff_method", baseline_margin, min(m_other, baseline_margin), max(m_other, baseline_margin),
    )

    # ── 回折+植生の合成（B-132：和 ⇄ 大きいほう）──────────────
    # 🔑 再計算不要＝baseline の PropagationResult から後処理するだけ。
    prop = models.calculate_propagation(
        terrain, h_tx, h_rx, freq_mhz, veg_h, initial_k, diff_method, env_type, rain_rate,
        profile=profile,
    )
    baseline_result = models.calculate_link_budget(prop, freq_mhz, p_tx, gain_tx, gain_rx, sens)
    total_loss_max_compose = (
        baseline_result.fspl
        + max(prop.diff_loss, prop.veg_loss)
        + prop.env_loss + prop.rain_loss + prop.gas_loss
    )
    p_rx_max_compose = baseline_result.eirp + gain_rx - total_loss_max_compose
    margin_max_compose = p_rx_max_compose - sens
    axes["diff_veg_compose"] = AxisRange(
        "diff_veg_compose", baseline_margin,
        min(baseline_margin, margin_max_compose), max(baseline_margin, margin_max_compose),
    )

    # ── 解像度（B-128）──────────────────────────────────────
    resolution_axis = None
    if fetch_alt_resolution is not None:
        margins = [baseline_margin]
        for level in terrain_grid.RESOLUTION_KEYS:
            alt_raw = fetch_alt_resolution(level)
            alt_terrain = rebuild_terrain(terrain, lat_tx, lon_tx, lat_rx, lon_rx, alt_raw)
            margins.append(_margin_for(
                alt_terrain, h_tx, h_rx, freq_mhz, veg_h, initial_k,
                diff_method, env_type, rain_rate, p_tx, gain_tx, gain_rx, sens, profile,
            ))
        resolution_axis = AxisRange("resolution", baseline_margin, min(margins), max(margins))

    # ── 地面反射の包絡線 ────────────────────────────────────
    # 🔑 v2 は遮られた経路（基準の回折損 > 0）で出さない（B-338）＝開示の言葉が残る。
    envelope = ground_reflection.envelope_for_link(
        terrain, h_tx, h_rx, freq_mhz, diff_loss_db=prop.diff_loss, profile=profile)

    return SensitivityResult(
        baseline_margin   = baseline_margin,
        axes              = axes,
        ground_reflection = envelope,
        resolution        = resolution_axis,
    )


def compute_multihop_argmin(
    hops: "list[HopInputs]",
    perturb: "Callable[[HopInputs], HopInputs]",
) -> "tuple[int, float]":
    """全ホップへ同じ摂動を適用し直し、(律速ホップの index, その余裕度[dB]) を返す。

    🔑 **全ホップへ同じ向きの摂動を一括適用する**＝DEM の系統誤差・植生高の一律読み
    取り誤差は、経路ごとに独立ではなく全ホップに同じ向きで乗るのが物理的に妥当
    （多ホップの「min の感度」は「感度の min」ではない＝ロードマップ 3.4）。
    """
    perturbed = [perturb(h) for h in hops]
    margins = [_margin_for_hop(h) for h in perturbed]
    idx = int(np.argmin(margins))
    return idx, margins[idx]
