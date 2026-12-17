"""
tests/test_models.py
====================
models.py のユニットテスト。

カバー範囲:
  - _diffraction_loss_fk      : Fresnel-Kirchhoff 回折損
  - _nu                       : Fresnel パラメータ計算
  - _bullington_loss          : Bullington 等価ナイフエッジ（複数障害物）
  - calculate_terrain_profile : 地形プロファイル生成
  - calculate_propagation     : 伝搬計算（single / bullington 両モデル）
  - calculate_link_budget     : リンクバジェット
  - PropagationResult         : diff_method フィールド
  - LinkBudgetResult          : diff_method フィールド
"""

import inspect
import math

import numpy as np
import pytest

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import calc_profile
from core import diffraction
from core import models
from core import terrain_grid


# ================================================================
# フィクスチャ
# ================================================================
@pytest.fixture
def flat_terrain():
    """平坦地形（標高 0m 均一、水平距離 5km、100 サンプル）。"""
    raw = np.zeros(100)
    return models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)


@pytest.fixture
def single_ridge_terrain():
    """中央に 1 本の尾根（高さ 50m）を持つ地形。"""
    raw = np.zeros(201)
    raw[100] = 50.0
    return models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)


@pytest.fixture
def double_ridge_terrain():
    """2 本の尾根（高さ 40m）を持つ地形。"""
    raw = np.zeros(301)
    raw[100] = 40.0
    raw[200] = 40.0
    return models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)


# ================================================================
# _diffraction_loss_fk
# ================================================================
class TestDiffractionLossFk:
    def test_los_returns_zero(self):
        """ν <= -0.8 は見通し → 0 dB。"""
        assert models._diffraction_loss_fk(-0.8) == 0.0
        assert models._diffraction_loss_fk(-1.5) == 0.0
        assert models._diffraction_loss_fk(-10.0) == 0.0

    def test_grazing_near_zero(self):
        """ν = 0 付近で約 6 dB（Fresnel-Kirchhoff の既知値）。"""
        loss = models._diffraction_loss_fk(0.0)
        assert 5.5 < loss < 7.0

    def test_increases_with_nu(self):
        """ν が大きいほど損失が大きい。"""
        losses = [models._diffraction_loss_fk(v) for v in [0.0, 1.0, 2.0, 5.0]]
        assert losses == sorted(losses)

    def test_positive_nu_positive_loss(self):
        """遮蔽（ν > 0）では常に正の損失。"""
        for v in [0.1, 1.0, 3.0, 10.0]:
            assert models._diffraction_loss_fk(v) > 0.0

    def test_returns_float(self):
        assert isinstance(models._diffraction_loss_fk(1.0), float)


# ================================================================
# ================================================================
# _bullington_loss
# ================================================================
class TestHorizontalDistanceKm:
    def test_zero_for_same_point(self):
        assert models.horizontal_distance_km(35.0, 139.0, 35.0, 139.0) == pytest.approx(0.0)

    def test_one_degree_latitude(self):
        # 緯度1度 ≈ 111.19 km（球面 R=6371）。
        d = models.horizontal_distance_km(35.0, 139.0, 36.0, 139.0)
        assert d == pytest.approx(111.19, abs=0.1)

    def test_symmetric(self):
        a = models.horizontal_distance_km(35.6, 139.7, 34.7, 135.5)
        b = models.horizontal_distance_km(34.7, 135.5, 35.6, 139.7)
        assert a == pytest.approx(b)

    def test_matches_profile_horiz_dist(self, flat_terrain):
        # calculate_terrain_profile が同じ haversine を使う（リファクタの同値性）。
        # flat_terrain は (34.54, 132.41)→(34.54, 132.46)。
        assert flat_terrain.horiz_dist_km == pytest.approx(
            models.horizontal_distance_km(34.54, 132.41, 34.54, 132.46), rel=1e-9
        )


class TestBearingDeg:
    def test_due_north(self):
        # 同経度で北へ → 0°。
        assert models.bearing_deg(35.0, 139.0, 36.0, 139.0) == pytest.approx(0.0, abs=1e-6)

    def test_due_south(self):
        assert models.bearing_deg(36.0, 139.0, 35.0, 139.0) == pytest.approx(180.0, abs=1e-6)

    def test_due_east(self):
        # 同緯度で東へ → ほぼ 90°。大圏初期方位は緯線に沿っても厳密には 90°に
        # ならず極側へ僅かに振れる（この距離で約 0.003°）ため許容 0.01°。
        assert models.bearing_deg(35.0, 139.0, 35.0, 139.01) == pytest.approx(90.0, abs=1e-2)

    def test_due_west(self):
        assert models.bearing_deg(35.0, 139.01, 35.0, 139.0) == pytest.approx(270.0, abs=1e-2)

    def test_range_is_0_to_360(self):
        # 南西向きは第3象限（180〜270）に収まる。
        b = models.bearing_deg(35.0, 139.0, 34.0, 138.0)
        assert 180.0 < b < 270.0

    def test_reverse_is_not_plain_180_flip(self):
        # 大圏では逆方位は単純な ±180° にならない（緯度差のある斜め経路で確認）。
        fwd = models.bearing_deg(35.6, 139.7, 34.7, 135.5)
        rev = models.bearing_deg(34.7, 135.5, 35.6, 139.7)
        assert abs(((fwd + 180.0) % 360.0) - rev) > 0.5


class TestElevationAngleDeg:
    def test_zero_distance_returns_zero(self):
        assert models.elevation_angle_deg(10.0, 50.0, 0.0) == 0.0

    def test_uphill_positive(self):
        # 遠端が高い・近距離（曲率無視できる）→ 正の仰角。
        el = models.elevation_angle_deg(10.0, 110.0, 1000.0)
        assert el == pytest.approx(math.degrees(math.atan2(100.0, 1000.0)), abs=0.1)

    def test_downhill_negative(self):
        el = models.elevation_angle_deg(110.0, 10.0, 1000.0)
        assert el < 0.0

    def test_curvature_lowers_far_end(self):
        # 同一絶対高でも遠端は地球のふくらみ分だけ沈む → 仰角は負。
        el = models.elevation_angle_deg(50.0, 50.0, 20000.0)
        assert el < 0.0

    def test_not_symmetric_between_ends_due_to_curvature(self):
        # 両端とも相手が曲率で沈むので、EL_near + EL_far は高低差が相殺されても
        # 0 にならず負側に寄る（曲率項が両端に効く）。
        near = models.elevation_angle_deg(30.0, 80.0, 15000.0)
        far  = models.elevation_angle_deg(80.0, 30.0, 15000.0)
        assert near + far < 0.0

    def test_larger_earth_k_raises_angle(self):
        # earth_k が大きいほど等価地球半径が大きく＝ふくらみが減り仰角が上がる。
        low  = models.elevation_angle_deg(50.0, 50.0, 20000.0, earth_k=4 / 3)
        high = models.elevation_angle_deg(50.0, 50.0, 20000.0, earth_k=10.0)
        assert high > low


class TestVerticalExaggeration:
    def test_unity_when_balanced(self):
        # データ範囲・ピクセルとも縦横同比なら誇張なし（×1）。
        assert models.vertical_exaggeration(1000.0, 1000.0, 100.0, 100.0) == pytest.approx(1.0)

    def test_long_path_is_exaggerated(self):
        # 横 50km・縦 500m を 800x300px に詰めると大きく誇張される。
        v = models.vertical_exaggeration(50_000.0, 500.0, 800.0, 300.0)
        assert v == pytest.approx((50_000.0 / 500.0) * (300.0 / 800.0))
        assert v > 1.0

    def test_zero_on_degenerate_inputs(self):
        assert models.vertical_exaggeration(1000.0, 0.0, 100.0, 100.0) == 0.0
        assert models.vertical_exaggeration(1000.0, 100.0, 0.0, 100.0) == 0.0
        assert models.vertical_exaggeration(1000.0, 100.0, 100.0, 0.0) == 0.0


class TestCalculateTerrainProfile:
    def test_shape_matches_input(self, flat_terrain):
        assert len(flat_terrain.raw_elevs) == 100
        assert len(flat_terrain.elevs_with_curve) == 100
        assert len(flat_terrain.d_km_axis) == 100

    def test_d_km_axis_starts_zero(self, flat_terrain):
        assert flat_terrain.d_km_axis[0] == pytest.approx(0.0)

    def test_d_km_axis_ends_at_total(self, flat_terrain):
        assert flat_terrain.d_km_axis[-1] == pytest.approx(
            flat_terrain.horiz_dist_km, rel=1e-6
        )

    def test_curvature_correction_nonnegative(self, flat_terrain):
        """地球曲率補正は区間内で非負（端点=0、中央が最大）。"""
        correction = flat_terrain.elevs_with_curve - flat_terrain.raw_elevs
        assert np.all(correction >= -1e-9)

    def test_curvature_max_at_midpoint(self, flat_terrain):
        correction = flat_terrain.elevs_with_curve - flat_terrain.raw_elevs
        mid = len(correction) // 2
        assert correction[mid] == pytest.approx(correction.max(), rel=0.05)

    def test_horiz_dist_positive(self, flat_terrain):
        assert flat_terrain.horiz_dist_km > 0.0

    def test_num_samples(self, flat_terrain):
        assert flat_terrain.num_samples == 100

    def test_fail_pct_zero_when_no_nan(self, flat_terrain):
        """nan が無ければ失敗率は 0%（ISSUES.md B-025 ③）。"""
        assert flat_terrain.fail_pct == pytest.approx(0.0)

    def test_fail_pct_all_nan(self):
        """全点 nan なら失敗率は 100%。"""
        raw = np.full(10, np.nan)
        t = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        assert t.fail_pct == pytest.approx(100.0)

    def test_fail_pct_partial_nan(self):
        """一部だけ nan なら、その割合が正しく出ること。"""
        raw = np.zeros(4)
        raw[1] = np.nan
        t = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        assert t.fail_pct == pytest.approx(25.0)

    def test_fail_pct_ignores_legitimate_zero(self):
        """海抜0mの正当な値（nan ではない 0.0）は失敗として数えないこと。"""
        raw = np.zeros(10)
        t = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        assert t.fail_pct == pytest.approx(0.0)

    def test_elevs_with_curve_has_no_nan_when_raw_has_partial_nan(self):
        """B-181＝raw_elevs の nan（DEM 取得失敗）が elevs_with_curve に伝播しないこと。

        伝わると np.argmax() を含む下流の伝搬計算（最大障害物探索・回折損・
        受信電力）が丸ごと nan に汚染される。raw_elevs 自体は nan を保持し続け、
        fail_pct はこれまでどおり正しく答える。
        """
        raw = np.zeros(10)
        raw[3] = np.nan
        t = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        assert not np.any(np.isnan(t.elevs_with_curve))
        assert np.isnan(t.raw_elevs[3])
        assert t.fail_pct == pytest.approx(10.0)

    def test_elevs_with_curve_treats_nan_as_zero_elevation(self):
        """B-181＝nan は計算上、DEM のカバレッジ外と同じ中立値 0.0 として扱う。"""
        raw_with_nan = np.array([np.nan, 0.0, 0.0])
        raw_with_zero = np.array([0.0, 0.0, 0.0])
        t_nan = models.calculate_terrain_profile(raw_with_nan, 34.54, 132.41, 34.54, 132.46)
        t_zero = models.calculate_terrain_profile(raw_with_zero, 34.54, 132.41, 34.54, 132.46)
        assert t_nan.elevs_with_curve == pytest.approx(t_zero.elevs_with_curve)

    def test_earth_k_stored_in_profile(self):
        """calculate_terrain_profile に渡した earth_k が TerrainProfile に保持されること。"""
        raw = np.zeros(100)
        for k in [1.0, 4/3, 10.0]:
            t = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46,
                                                  earth_k=k)
            assert t.earth_k == pytest.approx(k)

    def test_larger_k_reduces_curvature_correction(self):
        """
        K ファクターが大きいほど等価地球半径が大きくなり、
        地形断面の曲率補正量（中央の盛り上がり）が小さくなること。
        """
        raw = np.zeros(100)
        corrections = []
        for k in [1.0, 4/3, 5.0, 10.0]:
            t = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46,
                                                  earth_k=k)
            # 曲率補正量 = elevs_with_curve - raw_elevs の最大値（中央付近）
            correction_max = float((t.elevs_with_curve - t.raw_elevs).max())
            corrections.append(correction_max)

        for i in range(len(corrections) - 1):
            assert corrections[i] > corrections[i + 1], (
                f"K 増加で曲率補正が減少しない: {corrections}"
            )

    def test_default_earth_k_is_standard_atmosphere(self):
        """earth_k のデフォルトは標準大気（4/3）。"""
        raw = np.zeros(100)
        t = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        assert t.earth_k == pytest.approx(4/3, rel=1e-6)


# ================================================================
# calculate_propagation
# ================================================================
class TestCalculatePropagation:
    """single / bullington 両モデルの共通挙動 + モデル固有の挙動。"""

    PARAMS = dict(h_tx=10.0, h_rx=10.0, freq_mhz=2400.0, veg_h=5.0, initial_k=10.0)

    # ── 共通: フィールドの存在と型 ──────────────────────────────
    @pytest.mark.parametrize("method", ["single", "bullington"])
    def test_returns_propagation_result(self, flat_terrain, method):
        r = models.calculate_propagation(flat_terrain, **self.PARAMS,
                                         diff_method=method)
        assert isinstance(r, models.PropagationResult)

    @pytest.mark.parametrize("method", ["single", "bullington"])
    def test_diff_method_field(self, flat_terrain, method):
        """diff_method フィールドが引数と一致する。"""
        r = models.calculate_propagation(flat_terrain, **self.PARAMS,
                                         diff_method=method)
        assert r.diff_method == method

    @pytest.mark.parametrize("method", ["single", "bullington"])
    def test_all_fields_finite(self, flat_terrain, method):
        r = models.calculate_propagation(flat_terrain, **self.PARAMS,
                                         diff_method=method)
        for field in (r.diff_loss, r.veg_loss, r.env_loss,
                      r.blocked_ratio, r.slant_dist_km):
            assert math.isfinite(field)

    @pytest.mark.parametrize("method", ["single", "bullington"])
    def test_flat_los_diff_loss_near_zero(self, flat_terrain, method):
        """平坦見通し地形では回折損が小さい。

        ⚠️ **許容値 5 dB の内訳**（2026-08-26・B-130 で 2 dB から広げた）＝
        この条件は植生 5m が F1 に 60.8% 食い込んでおり、**素の J(ν) が 1.56 dB**。
        `bullington` はそこに**標準の補正項**
        `(1 - exp(-Luc/6))(10 + 0.02·d_km)` が乗って **3.86 dB** になる。
        ⇒ **見ているのは「桁で外れていないか」**であって、モデル間の一致ではない。
        """
        r = models.calculate_propagation(flat_terrain, **self.PARAMS,
                                         diff_method=method)
        assert r.diff_loss == pytest.approx(0.0, abs=5.0)

    @pytest.mark.parametrize("method", ["single", "bullington"])
    def test_nonnegative_losses(self, single_ridge_terrain, method):
        r = models.calculate_propagation(single_ridge_terrain, **self.PARAMS,
                                         diff_method=method)
        assert r.diff_loss >= 0.0
        assert r.veg_loss  >= 0.0
        assert r.env_loss  >= 0.0

    def test_veg_loss_positive_when_los_penetrates_vegetation(self, flat_terrain):
        """
        LoS 線が植生層を貫通する場合、Veg Loss > 0 になること。

        バグ再現: 旧実装は elevs（地表高）vs Fresnel 下端を比較していたため、
        LoS が植生（elevs + veg_h）に触れていても Veg Loss = 0.0 を返していた。
        """
        # flat_terrain: 標高 0m、アンテナ高 0m → LoS は高度 0m の水平線
        # veg_h=10m を設定すると植生頂点は 10m → LoS（0m）を 10m 上回る
        r = models.calculate_propagation(
            flat_terrain,
            h_tx=0.0, h_rx=0.0,
            freq_mhz=2400.0,
            veg_h=10.0,
            initial_k=10.0,
        )
        assert r.veg_loss > 0.0, (
            "植生がLoSを遮っているにもかかわらず Veg Loss = 0.0 になっている"
        )

    def test_veg_loss_zero_when_los_clears_vegetation(self, flat_terrain):
        """
        LoS 線が植生層を完全にクリアしている場合、Veg Loss = 0 になること。

        アンテナを十分高くして LoS を植生頂点より上に保つ。
        """
        # flat_terrain: 標高 0m、veg_h=5m（植生頂点=5m）
        # アンテナ高 100m → LoS は約 100m → 植生（5m）を十分クリア
        r = models.calculate_propagation(
            flat_terrain,
            h_tx=100.0, h_rx=100.0,
            freq_mhz=2400.0,
            veg_h=5.0,
            initial_k=10.0,
        )
        assert r.veg_loss == pytest.approx(0.0, abs=1e-6)

    def test_veg_loss_zero_when_no_vegetation_even_if_terrain_blocks(
        self, single_ridge_terrain
    ):
        """
        B-131: 植生高 0m なら、地形が LoS を切っていても Veg Loss = 0 になること。

        バグ再現: 旧実装は侵入深さを `veg_top - los` のまま使っていたため、
        `veg_h=0`（＝植生頂点は地表そのもの）でも**地形が LoS を超えた量**を
        植生の吸収として請求していた（裸の岩山を「植生」として減衰させていた）。
        地形の遮蔽は回折損が表しているので、ここでは 0 でなければならない。
        """
        r = models.calculate_propagation(
            single_ridge_terrain,
            h_tx=0.0, h_rx=0.0,
            freq_mhz=2400.0,
            veg_h=0.0,
            initial_k=10.0,
        )
        assert r.diff_loss > 0.0, "前提が崩れている（地形が LoS を切っていない）"
        assert r.veg_loss == pytest.approx(0.0, abs=1e-9), (
            "植生が 1 本も無いのに Veg Loss が立っている（B-131）"
        )

    def test_veg_loss_capped_by_veg_height_on_blocking_terrain(
        self, single_ridge_terrain
    ):
        """
        B-131: 遮蔽地形でも、Veg Loss は「植生ぶん」だけで決まること。

        尾根の高さを 2 倍にしても（地形ぶんの超過は増えるが植生高は同じ）、
        Veg Loss は変わってはならない。⇒ 侵入深さが `veg_h` で頭打ちであること。
        """
        raw_tall = np.zeros(201)
        raw_tall[100] = 100.0        # single_ridge_terrain は 50m
        tall_ridge = models.calculate_terrain_profile(
            raw_tall, 34.54, 132.41, 34.54, 132.46
        )
        # 上限 45 dB に張り付くと差が見えないので、植生高は小さく取る
        kw = dict(h_tx=0.0, h_rx=0.0, freq_mhz=2400.0, veg_h=0.05, initial_k=10.0)

        r_low  = models.calculate_propagation(single_ridge_terrain, **kw)
        r_tall = models.calculate_propagation(tall_ridge, **kw)

        assert r_low.veg_loss < 45.0, "上限に張り付いていて差が見えない"
        assert r_tall.blocked_ratio > r_low.blocked_ratio, (
            "前提が崩れている（地形ぶんの超過が増えていない）"
        )
        assert r_tall.veg_loss == pytest.approx(r_low.veg_loss, rel=1e-9), (
            "地形を高くしただけで植生減衰が動いている（地形ぶんを数えている＝B-131）"
        )

    def test_veg_loss_increases_with_veg_height(self):
        """
        植生頂点の LoS への侵入量が大きいほど Veg Loss が単調増加すること。

        _vegetation_loss を直接呼び出して地形距離に依存しないテストとする。
        """
        N          = 100
        horiz_km   = 0.765
        freq_mhz   = 2400.0
        lam        = 299792458 / (freq_mhz * 1e6)
        d_m        = np.linspace(0, horiz_km * 1000, N)
        d1         = np.maximum(d_m, 1.0)
        d2         = np.maximum(horiz_km * 1000 - d_m, 1.0)
        f1         = np.sqrt(lam * d1 * d2 / (d1 + d2))
        los_vals   = np.full(N, 10.0)

        results = []
        for excess in [0.05, 0.10, 0.20, 0.30]:
            # 地表は LoS と同じ高さ（10.0）＝超過分はすべて植生ぶん
            veg_top = np.full(N, 10.0 + excess)
            loss = models._vegetation_loss(
                veg_top, excess, los_vals, f1, freq_mhz, d_m
            )
            assert loss < 45.0, f"excess={excess}m で上限45dBに達した"
            results.append(loss)

        for i in range(len(results) - 1):
            assert results[i] < results[i + 1], (
                f"侵入量増加で Veg Loss が減少している: {results}"
            )

    # ── デフォルト引数は "single" ────────────────────────────────
    def test_default_method_is_bullington(self, flat_terrain):
        r = models.calculate_propagation(flat_terrain, **self.PARAMS)
        assert r.diff_method == "bullington"

    # ── モデル固有: 2 本尾根で Deygout >= Single ─────────────────
    def test_bullington_gte_single_on_double_ridge(self, double_ridge_terrain):
        r_s = models.calculate_propagation(double_ridge_terrain, **self.PARAMS,
                                           diff_method="single")
        r_d = models.calculate_propagation(double_ridge_terrain, **self.PARAMS,
                                           diff_method="bullington")
        assert r_d.diff_loss >= r_s.diff_loss - 0.5

    # ── env_loss の範囲 ──────────────────────────────────────────
    @pytest.mark.parametrize("method", ["single", "bullington"])
    def test_env_loss_in_range(self, flat_terrain, method):
        r = models.calculate_propagation(flat_terrain, **self.PARAMS,
                                         diff_method=method)
        assert 3.0 <= r.env_loss <= 30.0

    # ── slant_dist >= horiz_dist ─────────────────────────────────
    @pytest.mark.parametrize("method", ["single", "bullington"])
    def test_slant_dist_gte_horiz(self, flat_terrain, method):
        r = models.calculate_propagation(flat_terrain, **self.PARAMS,
                                         diff_method=method)
        assert r.slant_dist_km >= flat_terrain.horiz_dist_km - 1e-6


# ================================================================
# calculate_link_budget
# ================================================================
class TestVegetationNearEnds:
    """B-435（v3）＝両端から `VEG_END_CLEAR_M` 以内の植生は回折の面へ足さない（吸収は一律のまま）。

    壊れていた不変条件＝「一律の植生高は、アンテナを立てた端点の真横を障害物にしない」。
    平らな地形・両端 10 m・端の標本の間隔 約 0.46 m で植生高を 0.05 m 刻みに上げる。
    """

    @staticmethod
    def _sweep(profile):
        t = models.calculate_terrain_profile(np.zeros(4001), 34.54, 132.41, 34.54, 132.43)
        return [models.calculate_propagation(t, 10.0, 10.0, 2400.0, float(v), 0.0, profile=profile)
                for v in np.arange(9.0, 11.01, 0.05)]

    def test_the_diffraction_loss_no_longer_jumps_when_the_canopy_passes_the_antenna(self):
        """v2 は植生高が 10.00 → 10.05 m で回折損が約 29 dB 跳ぶ（アンテナの 0.46 m 先が壁になる）。"""
        def worst_step(rs):
            return max(b.diff_loss - a.diff_loss for a, b in zip(rs, rs[1:]))
        assert worst_step(self._sweep(calc_profile.V2)) > 20.0
        assert worst_step(self._sweep(calc_profile.V3)) < 5.0

    def test_the_absorption_is_unchanged(self):
        """吸収（植生減衰）は v2 と同じ＝樹冠の中を通る損失は端の近くでも数える（伐採の案は外した）。"""
        for a, b in zip(self._sweep(calc_profile.V2), self._sweep(calc_profile.V3)):
            assert b.veg_loss == pytest.approx(a.veg_loss)

    def test_no_vegetation_gives_the_same_answer_as_v2(self, single_ridge_terrain):
        for method in (models.DIFF_METHOD_MULTI, models.DIFF_METHOD_SINGLE):
            a = models.calculate_propagation(single_ridge_terrain, 10.0, 10.0, 2400.0, 0.0, 0.0, method,
                                             profile=calc_profile.V2)
            b = models.calculate_propagation(single_ridge_terrain, 10.0, 10.0, 2400.0, 0.0, 0.0, method,
                                             profile=calc_profile.V3)
            assert (b.diff_loss, b.blocked_ratio) == (a.diff_loss, a.blocked_ratio)

    def test_the_single_obstacle_method_reads_the_same_surface(self):
        """単一障害物の方式も同じ面を読む（口は `obstruction_surface` 1 つ）。

        遮蔽率は最も深く入る標本（この地形では中央）で決まるので、ここでは動かない。
        """
        t = models.calculate_terrain_profile(np.zeros(4001), 34.54, 132.41, 34.54, 132.43)
        v2 = models.calculate_propagation(t, 10.0, 10.0, 2400.0, 11.0, 0.0, models.DIFF_METHOD_SINGLE,
                                          profile=calc_profile.V2)
        v3 = models.calculate_propagation(t, 10.0, 10.0, 2400.0, 11.0, 0.0, models.DIFF_METHOD_SINGLE,
                                          profile=calc_profile.V3)
        assert v3.diff_loss < v2.diff_loss
        assert v3.blocked_ratio == v2.blocked_ratio


class TestCalculateLinkBudget:
    def _prop(self, diff_method="single", env_type="los"):
        return models.PropagationResult(
            diff_loss=10.0, veg_loss=5.0, env_loss=8.0,
            rain_loss=0.0,  gas_loss=0.0,
            blocked_ratio=50.0, slant_dist_km=3.0,
            diff_method=diff_method, env_type=env_type,
        )

    RADIO = dict(freq_mhz=2400.0, p_tx=20.0, gain_tx=3.0,
                 gain_rx=3.0, sens=-85.0)

    def test_returns_link_budget_result(self):
        r = models.calculate_link_budget(self._prop(), **self.RADIO)
        assert isinstance(r, models.LinkBudgetResult)

    def test_diff_method_propagated(self):
        """diff_method が PropagationResult から LinkBudgetResult に引き継がれる。"""
        for method in ["single", "bullington"]:
            r = models.calculate_link_budget(self._prop(method), **self.RADIO)
            assert r.diff_method == method

    def test_env_type_propagated(self):
        """env_type が PropagationResult から LinkBudgetResult に引き継がれる。"""
        for env in ["urban", "suburban", "rural", "los"]:
            r = models.calculate_link_budget(self._prop(env_type=env), **self.RADIO)
            assert r.env_type == env

    def test_eirp(self):
        r = models.calculate_link_budget(self._prop(), **self.RADIO)
        assert r.eirp == pytest.approx(23.0)  # 20 + 3

    def test_total_loss_components(self):
        r = models.calculate_link_budget(self._prop(), **self.RADIO)
        assert r.total_loss == pytest.approx(
            r.fspl + r.diff_loss + r.veg_loss + r.env_loss, abs=1e-6
        )

    def test_p_rx_formula(self):
        r = models.calculate_link_budget(self._prop(), **self.RADIO)
        assert r.p_rx == pytest.approx(r.eirp + 3.0 - r.total_loss, abs=1e-6)

    def test_actual_margin_formula(self):
        r = models.calculate_link_budget(self._prop(), **self.RADIO)
        assert r.actual_margin == pytest.approx(r.p_rx - (-85.0), abs=1e-6)

    def test_status_ok_when_margin_positive(self):
        prop = models.PropagationResult(
            diff_loss=0.0, veg_loss=0.0, env_loss=3.0,
            rain_loss=0.0, gas_loss=0.0,
            blocked_ratio=0.0, slant_dist_km=0.1,
            diff_method="single", env_type="los",
        )
        r = models.calculate_link_budget(prop, **self.RADIO)
        assert r.status == "OK"

    def test_status_ng_when_margin_negative(self):
        prop = models.PropagationResult(
            diff_loss=80.0, veg_loss=40.0, env_loss=30.0,
            rain_loss=5.0,  gas_loss=1.0,
            blocked_ratio=200.0, slant_dist_km=50.0,
            diff_method="bullington", env_type="urban",
        )
        r = models.calculate_link_budget(prop, **self.RADIO)
        assert r.status == "NG"

    def test_fspl_increases_with_distance(self):
        """距離が遠いほど FSPL が大きい。"""
        def fspl_at(km):
            prop = models.PropagationResult(
                diff_loss=0.0, veg_loss=0.0, env_loss=3.0,
                rain_loss=0.0, gas_loss=0.0,
                blocked_ratio=0.0, slant_dist_km=km,
                diff_method="single", env_type="los",
            )
            return models.calculate_link_budget(prop, **self.RADIO).fspl

        assert fspl_at(1.0) < fspl_at(5.0) < fspl_at(20.0)

    def test_all_fields_finite(self):
        r = models.calculate_link_budget(self._prop(), **self.RADIO)
        for val in (r.eirp, r.fspl, r.diff_loss, r.veg_loss, r.env_loss,
                    r.total_loss, r.p_rx, r.actual_margin,
                    r.blocked_ratio, r.slant_dist_km):
            assert math.isfinite(val)


# ================================================================
# 環境区分
# ================================================================
class TestEnvCoeffs:

    PARAMS = dict(h_tx=10.0, h_rx=10.0, freq_mhz=2400.0, veg_h=5.0, initial_k=10.0)

    def test_all_env_types_defined(self):
        """4つの環境区分がすべて ENV_COEFFS に定義されている。"""
        for key in ["urban", "suburban", "rural", "los"]:
            assert key in models.ENV_COEFFS

    def test_env_keys_match_coeffs(self):
        """ENV_KEYS がすべて ENV_COEFFS のキーと一致する。"""
        for key in models.ENV_KEYS:
            assert key in models.ENV_COEFFS, f"'{key}' not in ENV_COEFFS"

    def test_env_default_in_coeffs(self):
        """ENV_DEFAULT が ENV_COEFFS に存在する。"""
        assert models.ENV_DEFAULT in models.ENV_COEFFS

    def test_urban_env_loss_gt_suburban(self, flat_terrain):
        """Urban の Env Loss は Suburban より大きい。"""
        r_u = models.calculate_propagation(flat_terrain, **self.PARAMS, env_type="urban")
        r_s = models.calculate_propagation(flat_terrain, **self.PARAMS, env_type="suburban")
        assert r_u.env_loss > r_s.env_loss

    def test_suburban_env_loss_gt_rural(self, flat_terrain):
        """Suburban の Env Loss は Rural より大きい。"""
        r_s = models.calculate_propagation(flat_terrain, **self.PARAMS, env_type="suburban")
        r_r = models.calculate_propagation(flat_terrain, **self.PARAMS, env_type="rural")
        assert r_s.env_loss > r_r.env_loss

    def test_rural_env_loss_gt_los(self, flat_terrain):
        """Rural の Env Loss は LoS より大きい。"""
        r_r = models.calculate_propagation(flat_terrain, **self.PARAMS, env_type="rural")
        r_l = models.calculate_propagation(flat_terrain, **self.PARAMS, env_type="los")
        assert r_r.env_loss > r_l.env_loss

    def test_env_type_field_propagated(self, flat_terrain):
        """env_type が PropagationResult.env_type に反映される。"""
        for env in models.ENV_COEFFS:
            r = models.calculate_propagation(flat_terrain, **self.PARAMS, env_type=env)
            assert r.env_type == env

    def test_unknown_env_type_falls_back_to_los(self, flat_terrain):
        """未知の env_type は los にフォールバックする。"""
        r_unknown = models.calculate_propagation(flat_terrain, **self.PARAMS,
                                                 env_type="unknown_xyz")
        r_los     = models.calculate_propagation(flat_terrain, **self.PARAMS,
                                                 env_type="los")
        assert r_unknown.env_loss == pytest.approx(r_los.env_loss, rel=1e-6)
        # 🔴 B-138＝計算は los へ落ちているのに、名だけ未知の値が残っていた。
        assert r_unknown.env_type == "los"

    def test_env_loss_within_bounds(self, flat_terrain):
        """各環境区分で Env Loss が定義された min/max 範囲内に収まる。"""
        for env, coeffs in models.ENV_COEFFS.items():
            min_db, max_db = coeffs[2], coeffs[3]  # (base, dist, min, max)
            r = models.calculate_propagation(flat_terrain, **self.PARAMS, env_type=env)
            assert min_db <= r.env_loss <= max_db, (
                f"{env}: env_loss={r.env_loss:.2f} out of [{min_db}, {max_db}]"
            )

    def test_default_env_type_is_los(self, flat_terrain):
        """デフォルト env_type は los。"""
        r = models.calculate_propagation(flat_terrain, **self.PARAMS)
        assert r.env_type == "los"

    def test_env_loss_independent_of_veg_loss(self):
        """
        Env Loss が Veg Loss の値に依存しないこと（二重計上の解消を確認）。

        _env_loss を直接呼び出し、veg_loss 引数が存在しないこと（シグネチャ変更）と、
        同じ blocked_ratio / slant_dist_km / diff_loss を与えたとき
        どの veg_loss 値を想定しても env_loss が一定であることを検証する。
        """
        import inspect
        sig = inspect.signature(models._env_loss)
        assert "veg_loss" not in sig.parameters, (
            "veg_loss が _env_loss の引数に残っている（二重計上の解消が不完全）"
        )

        # 同一の地形条件で _env_loss を直接呼ぶ → veg_loss に依存しないはず
        base_result = models._env_loss(slant_dist_km=1.0, env_type="suburban")
        # 旧実装では veg_loss=0 と veg_loss=40 で結果が違った
        # 新実装では引数そのものがないため常に同じ
        assert isinstance(base_result, float)
        assert 3.0 <= base_result <= 30.0  # suburban の min/max 範囲内

    def test_env_loss_independent_of_obstruction(self):
        """
        Env Loss が遮蔽に由来する量に依存しないこと（回折の二重計上の解消）。

        F1 の部分遮蔽も回折損も、回折損 J(ν) が既に表現しているもの。
        環境損失がそれを再び損失へ換算すると二重計上になり、しかも
        「回折としては 0 dB であるべき帯」にも 0〜数 dB が積まれていた。
        ⇒ **引数そのものを持たない**ことで制約を表現する（veg_loss と同じ形）。
        """
        import inspect
        sig = inspect.signature(models._env_loss)
        for name in ("blocked_ratio", "diff_loss"):
            assert name not in sig.parameters, (
                f"{name} が _env_loss の引数に残っている（回折の二重計上が復活している）"
            )
        # 係数テーブルの側にも遮蔽由来の列を戻さない
        for env, coeffs in models.ENV_COEFFS.items():
            assert len(coeffs) == 4, (
                f"{env}: ENV_COEFFS は (base, dist, min, max) の 4 列"
                f"（遮蔽率係数・回折係数は 3.0 で外した）"
            )


# ================================================================
# 降雨減衰  ITU-R P.838-3
# ================================================================
class TestCalculateRainLoss:

    def test_zero_rain_rate_returns_zero(self):
        assert models.calculate_rain_loss(5800.0, 3.0, 0.0) == 0.0

    def test_below_1ghz_returns_zero(self):
        """1 GHz 未満は降雨減衰を無視する。"""
        assert models.calculate_rain_loss(900.0, 3.0, 50.0) == 0.0

    def test_positive_loss_with_rain(self):
        loss = models.calculate_rain_loss(11000.0, 5.0, 50.0)
        assert loss > 0.0

    def test_higher_rain_rate_higher_loss(self):
        loss_low  = models.calculate_rain_loss(11000.0, 5.0, 10.0)
        loss_high = models.calculate_rain_loss(11000.0, 5.0, 100.0)
        assert loss_high > loss_low

    def test_longer_distance_higher_loss(self):
        loss_short = models.calculate_rain_loss(11000.0, 1.0, 50.0)
        loss_long  = models.calculate_rain_loss(11000.0, 10.0, 50.0)
        assert loss_long > loss_short

    def test_higher_freq_higher_loss(self):
        """高周波ほど降雨減衰が大きい（P.838 の一般的傾向）。"""
        loss_5g  = models.calculate_rain_loss( 5800.0, 5.0, 50.0)
        loss_11g = models.calculate_rain_loss(11000.0, 5.0, 50.0)
        assert loss_11g > loss_5g

    def test_returns_float(self):
        assert isinstance(models.calculate_rain_loss(5800.0, 3.0, 20.0), float)

    def test_2_4ghz_small_loss(self):
        """2.4 GHz・50 mm/h でも損失は小さい（< 1 dB/km 程度）。"""
        loss = models.calculate_rain_loss(2400.0, 5.0, 50.0)
        assert 0.0 < loss < 5.0


# ================================================================
# 大気減衰  ITU-R P.676-13 Annex 2
# ================================================================
class TestCalculateGasLoss:

    def test_below_1ghz_returns_zero(self):
        assert models.calculate_gas_loss(900.0, 5.0) == 0.0

    def test_positive_loss_above_1ghz(self):
        assert models.calculate_gas_loss(5800.0, 5.0) > 0.0

    def test_longer_distance_higher_loss(self):
        loss_short = models.calculate_gas_loss(5800.0, 1.0)
        loss_long  = models.calculate_gas_loss(5800.0, 10.0)
        assert loss_long > loss_short

    def test_2_4ghz_very_small(self):
        """2.4 GHz での大気減衰は非常に小さい（< 0.1 dB/km）。"""
        loss = models.calculate_gas_loss(2400.0, 1.0)
        assert 0.0 < loss < 0.1

    def test_returns_float(self):
        assert isinstance(models.calculate_gas_loss(5800.0, 5.0), float)


# ================================================================
# calculate_propagation：rain_loss・gas_loss フィールド
# ================================================================
class TestPropagationRainGas:

    PARAMS = dict(h_tx=10.0, h_rx=10.0, freq_mhz=11000.0,
                  veg_h=5.0, initial_k=10.0)

    def test_rain_loss_zero_when_no_rain(self, flat_terrain):
        r = models.calculate_propagation(flat_terrain, **self.PARAMS, rain_rate=0.0)
        assert r.rain_loss == 0.0

    def test_rain_loss_positive_with_rain(self, flat_terrain):
        r = models.calculate_propagation(flat_terrain, **self.PARAMS, rain_rate=50.0)
        assert r.rain_loss > 0.0

    def test_gas_loss_always_present_above_1ghz(self, flat_terrain):
        r = models.calculate_propagation(flat_terrain, **self.PARAMS, rain_rate=0.0)
        assert r.gas_loss > 0.0

    def test_higher_rain_rate_higher_total_loss(self, flat_terrain):
        r0  = models.calculate_propagation(flat_terrain, **self.PARAMS, rain_rate=0.0)
        r50 = models.calculate_propagation(flat_terrain, **self.PARAMS, rain_rate=50.0)
        lb0  = models.calculate_link_budget(r0,  **dict(freq_mhz=11000.0, p_tx=20.0,
                                                         gain_tx=3.0, gain_rx=3.0, sens=-85.0))
        lb50 = models.calculate_link_budget(r50, **dict(freq_mhz=11000.0, p_tx=20.0,
                                                         gain_tx=3.0, gain_rx=3.0, sens=-85.0))
        assert lb50.total_loss > lb0.total_loss


# ============================================================
# 適用範囲の刻印（3.0a1 / ロードマップ §3.0 の 9）
# ============================================================
class TestScopeNotes:
    """**刻印は、式が実際にやったことと一致していなければならない。**

    🔑 開示の怖さはここ＝「0 dB として扱った」と書いていないのに 0 にしている、
    あるいはその逆。⇒ **式を掃いて、0 になった条件に刻印があるかを機械で見る**
    （散文の一致確認では、片方を動かした日に静かにずれる）。
    """

    def test_the_always_notes_are_always_there(self):
        for freq in (30.0, 430.0, 2400.0, 5800.0, 60000.0):
            keys = models.scope_notes(freq)
            for always in models.SCOPE_ALWAYS:
                assert always in keys, (always, freq)

    # ========================================================
    # 旧名の受け口と、球面回折の席（B-130）
    # ========================================================
    def test_the_old_model_name_is_still_accepted(self):
        """🔴 **利用者の保存物が壊れない**こと＝`deygout` は入力として受ける。

        2.x〜3.0a1 の `.rsproj`・設定・入力 CSV には旧名が入っている。
        **受けるのは入力だけ**で、返るのは常に新名（出力は新名で書く）。
        """
        assert models.normalize_diff_method("deygout") == models.DIFF_METHOD_MULTI
        assert models.normalize_diff_method(" deygout ") == models.DIFF_METHOD_MULTI
        assert models.normalize_diff_method("single") == models.DIFF_METHOD_SINGLE
        # 旧名で計算しても新名と同じ結果になる（別の枝へ落ちない）
        raw = np.zeros(201)
        raw[100] = 60.0
        terrain = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        old = models.calculate_propagation(terrain, 30.0, 30.0, 2400.0, 0.0, 10.0,
                                           diff_method="deygout").diff_loss
        new = models.calculate_propagation(terrain, 30.0, 30.0, 2400.0, 0.0, 10.0,
                                           diff_method=models.DIFF_METHOD_MULTI).diff_loss
        assert old == pytest.approx(new)

    def test_diff_method_field_is_the_normalized_name(self):
        """🔴 **B-138**＝`.diff_method` に旧名がそのまま残らない（分岐にしか
        使っていなかった正規化を、結果にも通す）。単一障害物モデルへ落ちた
        未知の値も、実際に計算したモデル名（`single`）へ揃える。
        """
        raw = np.zeros(201)
        raw[100] = 60.0
        terrain = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        r = models.calculate_propagation(terrain, 30.0, 30.0, 2400.0, 0.0, 10.0,
                                         diff_method="deygout")
        assert r.diff_method == models.DIFF_METHOD_MULTI
        r2 = models.calculate_propagation(terrain, 30.0, 30.0, 2400.0, 0.0, 10.0,
                                          diff_method="not-a-real-method")
        assert r2.diff_method == models.DIFF_METHOD_SINGLE

    def test_the_spherical_earth_seat_is_empty_but_wired(self, monkeypatch):
        """🔑 **席が埋まった日に配線が動く**ことを、いま固定しておく（B-130）。

        `_spherical_earth_loss` は常に 0 dB（未実装＝地表の電気定数と偏波が要る）。
        ⚠️ **「いま 0 を返す」だけを検査すると、席の配線が死んでいても緑**になる。
        ⇒ 席を埋めて、P.452 §4.2.1 の形
        `Ld = Lbulla + max(Ldsph - Lbulls, 0)` で効くことまで見る。
        """
        raw = np.zeros(201)
        raw[100] = 60.0
        terrain = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        base = models.calculate_propagation(terrain, 30.0, 30.0, 2400.0, 0.0, 10.0,
                                            diff_method=models.DIFF_METHOD_MULTI).diff_loss
        assert models._spherical_earth_loss(
            terrain.d_km_axis * 1000, 30.0, 30.0, 0.125,
            models._smooth_earth_surface(terrain.elevs_with_curve,
                                         terrain.d_km_axis * 1000),
        ) == 0.0

        monkeypatch.setattr(diffraction, "_spherical_earth_loss",
                            lambda *a, **k: 40.0)
        filled = models.calculate_propagation(terrain, 30.0, 30.0, 2400.0, 0.0, 10.0,
                                              diff_method=models.DIFF_METHOD_MULTI).diff_loss
        assert filled > base, "席を埋めても第 2 項が効いていない＝配線が死んでいる"

    # ========================================================
    # 回折損は入力に対して連続であること（B-130）
    # ========================================================
    #: 掃く量＝**利用者が実際に動かす入力**（植生高・両端アンテナ高）。
    _CONTINUITY_SWEEPS = ("veg_h", "antenna_h")

    def _diff_loss_at(self, raw, veg_h, dh, method):
        terrain = models.calculate_terrain_profile(
            raw, 34.54, 132.41, 34.54, 132.46,
        )
        return models.calculate_propagation(
            terrain, 30.0 + dh, 30.0 + dh, 2400.0, veg_h, 10.0,
            diff_method=method,
        ).diff_loss

    @pytest.mark.parametrize("sweep", _CONTINUITY_SWEEPS)
    @pytest.mark.parametrize("method", ["single", "bullington"])
    def test_diffraction_loss_is_continuous_in_the_inputs(self, sweep, method):
        """🔴 **入力を細かく動かせば、出力も細かくしか動かない**こと（B-130）。

        🔑 **判定は「刻みを 1/10 にしたら最大段差も 1/10 になるか」**＝
        *跳び*と*急な坂*はこれでしか区別できない。⚠️ 1m 刻みの差分を跳びと
        呼ぶと読み違える（2026-08-26 に実際に踏んだ＝坂を崖と報告しかけた）。

        **これが在れば防げたもの**＝旧実装（独自 Deygout）は、`ν > -0.8` の
        連続区間が繋がった瞬間に障害物の枚数が 2→1 に変わり、**植生高やアンテナ高を
        1m 動かすだけで 84.6 dB 跳んだ**（アンテナを上げたら 84 dB 悪くなる）。
        比は 1.00＝刻みを細かくしても段差が残る＝崖。Bullington は 0.19。
        """
        # 2 つの峰＝枚数の切り替わりが起きうる形（旧実装が跳んだのはこの形）
        raw = np.zeros(241)
        raw[80] = 38.0
        raw[160] = 40.0

        # 🔴 **範囲は固定して刻みだけ細かくする**＝範囲まで 1/10 にすると、
        #    粗い側と細かい側が**別の区間**を見ることになり、崖を跨がない
        #    （2026-08-26 にこの形の穴を作って変異が素通りした）。
        span = 30.0

        def max_step(step):
            xs = np.arange(0.0, span + step / 2, step)
            vals = [
                self._diff_loss_at(raw, float(x), 0.0, method) if sweep == "veg_h"
                else self._diff_loss_at(raw, 5.0, float(x), method)
                for x in xs
            ]
            return max(abs(vals[j + 1] - vals[j]) for j in range(len(vals) - 1))

        coarse = max_step(1.0)
        fine   = max_step(0.1)
        if coarse < 0.5:
            return  # そもそも動かない条件（この形では起きない）＝判定不能
        assert fine / coarse < 0.5, (
            f"{method}/{sweep}: 刻みを 1/10 にしても段差が {fine:.2f} dB 残る"
            f"（粗い刻みでは {coarse:.2f} dB）＝不連続（崖）がある"
        )

    def test_the_recursion_terminates_without_a_length_floor(self):
        """🔴 **区間幅の下限を外しても再帰は必ず尽きる**こと（B-126）。

        `_MIN_SEGMENT_M`（50m）を撤去した＝停止を保証しているのは
        **`N < 3`（区間に内点が無い）と `_MAX_DEPTH` の 2 つだけ**。⇒ 区間が
        最も細かく割れる形（1 点おきの鋸歯・高密度）で**止まること・有限値を
        返すこと**を固定する。⚠️ これを置かないと、撤去が
        「動いたから大丈夫」の域を出ない。
        """
        raw = np.zeros(5001)
        raw[1::2] = 40.0          # 1 点おきに 40m ＝ 区間が最小まで割れる形
        terrain = models.calculate_terrain_profile(
            raw, 34.54, 132.41, 34.54, 132.46,
        )
        loss = models.calculate_propagation(
            terrain, 30.0, 30.0, 2400.0, 0.0, 10.0, diff_method="bullington",
        ).diff_loss
        assert math.isfinite(loss)
        assert loss >= 0.0

    def test_the_two_diffraction_models_agree_on_where_loss_starts(self):
        """🔴 **`single` と `bullington` が「見通し」と呼ぶ範囲は同じ**であること（B-125）。

        ⚠️ **値の一致は求めない**＝複数障害物ぶん `bullington` が上に出るのは
        仕様。見るのは **0 dB かどうかの境目だけ**。`single` に独自の
        `v_max < 0` があった頃は、`-0.8 < ν < 0` のバーで **single が 0.00 dB・
        bullington が最大 6.03 dB** を返していた（実データ 26 本中 2 本がこのバー）。

        ⚠️ 障害物の高さを 0.5m 刻みで掃くのは、**境目をまたぐ点を必ず含める**ため
        （片側だけ見ると、閾値を動かした変異が緑のまま通る）。
        """
        for h in np.arange(0.0, 40.0, 0.5):
            raw = np.zeros(201)
            raw[100] = float(h)
            terrain = models.calculate_terrain_profile(
                raw, 34.54, 132.41, 34.54, 132.46,
            )
            losses = {
                method: models.calculate_propagation(
                    terrain, 30.0, 30.0, 2400.0, 0.0, 10.0, diff_method=method,
                ).diff_loss
                for method in ("single", "bullington")
            }
            assert (losses["single"] == 0.0) == (losses["bullington"] == 0.0), (
                h, losses,
            )
            # 🔴 **どちらのモデルも負の損失を返さない**＝J(ν) は閾値のすぐ上で
            # -0.06 dB まで負に振れる（0.1 dB 刻みの帳票に `-0.1 dB` と出る）。
            assert losses["single"] >= 0.0 and losses["bullington"] >= 0.0, (h, losses)

    def test_the_single_model_has_no_step_at_the_line_of_sight(self):
        """🔴 **`single` は ν=0 の前後で跳ばない**こと（B-125 の段差の側）。

        独自の打ち切りがあった頃は **ν=0 の直前 0.00 dB → 直後 6.03 dB**。
        ⇒ クリアランスが 1cm 変わると 6 dB 動く回線があった。
        """
        raw = np.zeros(201)
        terrain = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
        # LoS ちょうど（ν=0）を挟む 2 点＝30m アンテナ同士の見通し線上に障害物を置く
        losses = []
        for h in (29.98, 30.02):
            raw[100] = h
            t = models.calculate_terrain_profile(raw, 34.54, 132.41, 34.54, 132.46)
            losses.append(models.calculate_propagation(
                t, 30.0, 30.0, 2400.0, 0.0, 10.0, diff_method="single",
            ).diff_loss)
        assert abs(losses[1] - losses[0]) < 1.0, losses
        assert terrain.num_samples == 201

    def test_ground_reflection_is_declared(self):
        """地面反射（2 波干渉）は考慮していない＝**席の予約**（3.4 で実装）。"""
        assert "ground_reflection" in models.SCOPE_ALWAYS

    def test_the_earth_k_note_is_declared(self):
        """等価地球半径の固定は**常に効く前提**＝周波数にも設定にも依らない。"""
        assert "earth_k_fixed" in models.SCOPE_ALWAYS

    def test_the_curvature_formulas_use_the_declared_constant(self):
        """🔴 **刻印の K と、式が実際に使う K は同じ 1 つ**であること。

        ⚠️ 見ているのは字ではなく**既定値**＝曲率を使う 3 か所のどれかを
        `4/3` と直書きに戻すと、刻印だけが定数を指したまま静かにずれる
        （開示は片方だけ動くと嘘になる面）。字の側は
        `tests/test_report.py` が同じ定数から見る。
        """
        t = models.calculate_terrain_profile(
            np.array([0.0, 0.0, 0.0]), 35.0, 139.0, 35.01, 139.01,
        )
        assert t.earth_k == pytest.approx(models.EARTH_K_STANDARD)
        assert (
            inspect.signature(models.elevation_angle_deg)
            .parameters["earth_k"].default
            == models.EARTH_K_STANDARD
        )
        assert (
            inspect.signature(models.calculate_terrain_profile)
            .parameters["earth_k"].default
            == models.EARTH_K_STANDARD
        )

    def test_the_order_is_the_same_on_every_face(self):
        keys = models.scope_notes(430.0, diff_method="bullington",
                                  rain_rate=5.0, veg_h=3.0)
        assert list(keys) == [k for k in models.SCOPE_NOTE_ORDER if k in keys]

    #: 掃く周波数 [GHz]＝**範囲の境目をまたぐ**ように選ぶ（片側だけ見ると、
    #: 式の側だけを動かした変異が緑のまま通る＝実際に踏んだ）。
    _SWEEP_GHZ = (0.03, 0.15, 0.43, 0.9, 0.999, 1.0, 1.5, 2.4, 5.8,
                  12.0, 40.0, 45.0, 100.0, 400.0)

    @pytest.mark.parametrize("freq_ghz", _SWEEP_GHZ)
    def test_the_rain_note_tracks_the_formula_exactly(self, freq_ghz):
        """🔴 **式が 0 dB を返した条件と、刻印が出る条件は同一集合**であること。

        「0 dB として扱った」と書いていないのに 0 にしている（またはその逆）を
        掃いて捕まえる。⚠️ 下限の側だけを試すと、**式の下限だけを動かした変異が
        緑のまま通る**（2026-08-26 に実際に踏んだ）＝境目の両側を掃く。
        """
        freq_mhz = freq_ghz * 1000.0
        zeroed = models.calculate_rain_loss(freq_mhz, 1.0, 50.0) == 0.0
        declared = "rain_zeroed" in models.scope_notes(freq_mhz, rain_rate=50.0)
        assert declared is zeroed, (
            str(freq_ghz) + " GHz: 式は " + ("0 dB" if zeroed else "0 でない値")
            + " を返したのに、刻印は " + ("有り" if declared else "無し")
        )

    def test_rain_notes_are_absent_when_no_rain_was_assumed(self):
        """⚠️ **計算していない項目の刻印は付けない**（降雨率 0 の回線）。"""
        keys = models.scope_notes(430.0, rain_rate=0.0)
        assert not [k for k in keys if k.startswith("rain_")]

    def test_rain_above_the_table_is_declared_extrapolated(self):
        assert "rain_extrapolated" in models.scope_notes(
            (models.RAIN_TABLE_MAX_GHZ + 5.0) * 1000.0, rain_rate=10.0)

    def test_the_declared_table_top_is_the_real_table_top(self):
        """🔴 刻印の 40 GHz は**係数表の実際の端**であること（写し間違い防止）。"""
        assert models.RAIN_TABLE_MAX_GHZ == models._P838_TABLE[-1][0]

    @pytest.mark.parametrize("freq_ghz", _SWEEP_GHZ)
    def test_the_gas_note_tracks_the_formula_exactly(self, freq_ghz):
        """大気減衰も同じ＝0 dB にした条件と刻印の条件が同一集合であること。"""
        freq_mhz = freq_ghz * 1000.0
        zeroed = models.calculate_gas_loss(freq_mhz, 1.0) == 0.0
        declared = "gas_zeroed" in models.scope_notes(freq_mhz)
        assert declared is zeroed, str(freq_ghz) + " GHz で食い違っている"

    def test_gas_inside_the_range_has_no_note(self):
        assert "gas_zeroed" not in models.scope_notes(2400.0)
        assert models.calculate_gas_loss(2400.0, 1.0) > 0.0

    def test_gas_above_the_range_is_declared(self):
        hi = models.GAS_RANGE_GHZ[1]
        assert "gas_extrapolated" in models.scope_notes((hi + 10.0) * 1000.0)

    @pytest.mark.parametrize("freq_mhz,extrapolated,discontinuous", [
        (430.0, True, False),     # 1 GHz 未満＝v1 は定義域の外・v2 は畳んだので名乗らない
        (2400.0, False, False),   # 1〜6 GHz＝本来の定義域
        (5800.0, False, False),
        (6000.0, True, True),     # 6 GHz 以上＝v1 は外側・v2 は境目の不連続を名乗る
        (24000.0, True, True),
    ])
    def test_the_vegetation_coefficient_branch_is_declared(
        self, freq_mhz, extrapolated, discontinuous
    ):
        """方式ごとに名乗る刻印（B-262）＝既定の方式に頼らず、v1 と v2 を両方決めて引く。"""
        v1 = models.scope_notes(freq_mhz, veg_h=5.0, profile=calc_profile.V1)
        assert ("veg_extrapolated" in v1) is extrapolated
        assert "veg_discontinuous" not in v1
        v2 = models.scope_notes(freq_mhz, veg_h=5.0, profile=calc_profile.V2)
        assert ("veg_discontinuous" in v2) is discontinuous
        assert "veg_extrapolated" not in v2

    def test_no_vegetation_note_when_no_vegetation_was_given(self):
        assert "veg_extrapolated" not in models.scope_notes(430.0, veg_h=0.0)

    @pytest.mark.parametrize("veg_h,expected", [(0.0, False), (0.1, True), (25.0, True)])
    def test_the_uniform_height_assumption_is_declared_only_with_vegetation(
        self, veg_h, expected
    ):
        """I-116: 「植生高は入力した一律値」も**植生を入れた回線だけ**が名乗ること。

        🔴 **ここだけが無条件で残っていた**＝植生の刻印は他の 2 つ
        （`veg_extrapolated` / `diff_veg_serial`）が既に「植生を入れた回線だけ」に
        絞られているのに、`veg_uniform` は `SCOPE_ALWAYS` に置かれたままだった。
        ⇒ [[B-131]] で立てた原則（**入力が 0 の項は名乗らない**）の適用漏れ。
        ⚠️ **これは字数を削る話ではなく、当事者でない回線に前提を語らない話**。
        """
        keys = models.scope_notes(430.0, veg_h=veg_h)
        assert ("veg_uniform" in keys) is expected
        assert "veg_uniform" not in models.SCOPE_ALWAYS

    @pytest.mark.parametrize("veg_h,profile,expected", [
        (0.0, calc_profile.V3, False), (5.0, calc_profile.V3, True),
        (5.0, calc_profile.V2, False), (5.0, calc_profile.V1, False),
    ])
    def test_the_end_clearing_is_declared_only_for_v3_with_vegetation(self, veg_h, profile, expected):
        """B-435: 両端の近くの植生を回折に入れないのは v3 だけ＝**その式で計算した回線だけ**が名乗る。

        植生高 0 の回線は当事者でない（I-116 の原則）。v1・v2 は端の植生も回折の面へ足している。
        """
        keys = models.scope_notes(2400.0, veg_h=veg_h, profile=profile)
        assert ("veg_end_clear" in keys) is expected

    @pytest.mark.parametrize("elev,gain,expected", [
        ((3.0, -3.1), (8.0, 8.0), True),       # 両方の端が条件を満たす
        ((-3.0, 0.5), (8.0, 12.0), True),      # 下向きも同じ（絶対値）
        ((2.9, -2.9), (12.0, 12.0), False),    # 仰角が足りない
        ((6.8, -6.8), (2.0, 2.0), False),      # 低利得（B-434 の回線＝2 dBi）
        ((6.8, 0.5), (2.0, 12.0), False),      # 🔑 TX の仰角と RX の利得を組み合わせない
        (None, (12.0, 12.0), False),           # 仰角を知らない口は名乗らない
        ((float("nan"), 0.0), (12.0, 12.0), False),
    ])
    @pytest.mark.parametrize("profile", [calc_profile.V1, calc_profile.V2, calc_profile.V3])
    def test_the_boresight_gain_is_declared_only_for_a_steep_high_gain_end(
            self, elev, gain, expected, profile):
        """I-277: 利得を正面の値のまま使うと名乗るのは、**その端**の仰角の絶対値 3° 以上かつ
        利得 8 dBi 以上のときだけ（2026-12-18 経営者の選択）。全プロファイルで同じ（計算は変えない）。
        """
        keys = models.scope_notes(2400.0, profile=profile, elev_deg=elev, gain_dbi=gain)
        assert ("gain_off_boresight" in keys) is expected
        assert models.GAIN_TILT_ELEV_DEG == 3.0 and models.GAIN_TILT_MIN_DBI == 8.0

    def test_the_order_still_lists_every_note_exactly_once(self):
        """並びの表が**出る条件から独立**していること（I-116 で 2 つが分かれた）。

        ⚠️ `SCOPE_ALWAYS` の連結で並びを作れなくなったので、**書き写した並びが
        語彙を取りこぼしていないか**をここで縛る（手書きの一覧は必ずずれる）。
        """
        order = models.SCOPE_NOTE_ORDER
        assert len(order) == len(set(order)), "並びに重複がある"
        for key in models.SCOPE_ALWAYS + models.SCOPE_RESOLUTION:
            assert key in order, key
        # 条件つきの刻印も 1 つ残らず並びに載っていること（実際に出しうる全条件）。
        seen = set()
        for freq in (430.0, 2400.0, 60000.0, 400000.0):
            for veg in (0.0, 5.0):
                for rain in (0.0, 50.0):
                    for res in ("", "high", "medium", "low"):
                        seen |= set(models.scope_notes(
                            freq, diff_method="bullington", rain_rate=rain,
                            veg_h=veg, resolution=res))
        assert seen <= set(order), f"並びに無い刻印が出る: {seen - set(order)}"

    def test_the_bullington_assumption_is_declared_only_for_bullington(self):
        assert "diff_bullington" in models.scope_notes(430.0, diff_method="bullington")
        assert "diff_bullington" not in models.scope_notes(430.0, diff_method="single")

    # ── 刻印（B-128 / B-132・3.0a1 の着手順 11）＋ I-114 の欄の廃止（4.0）──
    def test_the_rice_k_estimate_is_gone(self):
        """I-114（4.0）: ライス K の現在値の欄は外した＝結果にも刻印にも帳票にも残さない。

        3.0〜3.9 は根拠の無い推定（`initial_k − diff_loss / 3`）として常に刻印で名乗っていた。
        欄を外した後に刻印だけ残ると「出していない量」を名乗る（B-131 の原則の逆）。
        """
        import dataclasses
        import inspect
        from core import i18n
        from core import simulation as sim
        for cls in (models.PropagationResult, models.LinkBudgetResult):
            assert "current_k" not in {f.name for f in dataclasses.fields(cls)}, cls
        assert "rice_k_empirical" not in models.SCOPE_NOTE_ORDER
        assert "rice_k_from_diffraction" not in {a.name for a in models.ASSUMPTIONS}
        assert "Rice K" not in inspect.getsource(sim._save_report)
        for lang in ("ja", "en"):
            i18n.set_lang(lang)
            assert i18n.t("pl_k_factor") == "pl_k_factor", "旧画面の欄の見出しが残っている"

    @pytest.mark.parametrize("veg_h,expected", [(0.0, False), (0.1, True), (25.0, True)])
    def test_the_serial_sum_is_declared_only_when_there_is_vegetation(
        self, veg_h, expected
    ):
        """B-132: **2 項が実際に並ぶ回線だけ**が名乗ること。

        🔑 [[B-131]] を先に直したので `veg_h=0` の植生減衰は必ず 0 dB＝
        重ねようがない。**直してから名乗る**の順序が、この述語の形に出ている。
        """
        keys = models.scope_notes(2400.0, veg_h=veg_h)
        assert ("diff_veg_serial" in keys) is expected

    @pytest.mark.parametrize("level", ["high", "medium", "low"])
    def test_the_resolution_step_is_declared(self, level):
        """B-128: **どの段階で出した値か**を刻印が名乗ること。"""
        keys = models.scope_notes(2400.0, resolution=level)
        assert f"resolution_{level}" in keys

    def test_only_one_resolution_note_can_fire(self):
        keys = models.scope_notes(2400.0, resolution="high")
        assert len([k for k in keys if k.startswith("resolution_")]) == 1

    @pytest.mark.parametrize("level", ["", "ultra", "HIGH", "medium "])
    def test_an_unknown_step_declares_nothing(self, level):
        """⚠️ **言えないなら名乗らない**＝知らない語で段階を騙らないこと。"""
        keys = models.scope_notes(2400.0, resolution=level)
        assert not [k for k in keys if k.startswith("resolution_")]

    def test_the_resolution_vocabulary_is_the_one_the_app_resolves_with(self):
        """🔴 刻印の段階と、点数を解く段階は**同じ語彙**であること。

        ⚠️ 片方に段階を足すと、**その段階では刻印だけが黙る**（帳票が
        「どの解像度で出したか」を言わないまま値だけ変わる）。
        """
        assert models.SCOPE_RESOLUTION == tuple(
            f"resolution_{k}" for k in terrain_grid.RESOLUTION_KEYS
        )
        assert all(k in models.SCOPE_NOTE_ORDER for k in models.SCOPE_RESOLUTION)

    def test_union_keeps_one_of_each_in_the_canonical_order(self):
        """台帳は N 本を 1 枚に載せる＝**どれか 1 本に当てはまる刻印**を出す。"""
        a = models.scope_notes(430.0, diff_method="single", veg_h=5.0)
        b = models.scope_notes(2400.0, diff_method="bullington", rain_rate=10.0)
        merged = models.scope_notes_union([a, b])
        assert set(merged) == set(a) | set(b)
        assert len(merged) == len(set(merged)), "重複している"
        assert list(merged) == [k for k in models.SCOPE_NOTE_ORDER if k in merged]

    def test_union_of_nothing_is_empty(self):
        """1 本も計算できなかった台帳では、当てにならない刻印を出さない。"""
        assert models.scope_notes_union([]) == ()
