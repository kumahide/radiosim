"""
tests/test_ground_reflection.py
================================
`core/ground_reflection.py`（3.4 ステージ4・地面反射の振幅包絡線）の回帰テスト。

ネットワーク不要＝`tests/data/golden_links.json`（実 DEM 由来の凍結標高）から
再計算するだけ。**このモジュールは既存の計算経路を一切変えない**（受信電力へ
混ぜない）ことも、ここで裏取りする。
"""
import json
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import ground_reflection as gr
from core import models
from core import simulation as sim

_DATA = os.path.join(os.path.dirname(__file__), "data", "golden_links.json")
with open(_DATA, encoding="utf-8") as _f:
    CORPUS = json.load(_f)
LINKS = {link["id"]: link for link in CORPUS["links"]}


def _params(inp: dict) -> sim.SimParams:
    return sim.SimParams({
        "start": f"{inp['lat_tx']}, {inp['lon_tx']}",
        "end":   f"{inp['lat_rx']}, {inp['lon_rx']}",
        "h_tx": str(inp["h_tx"]), "h_rx": str(inp["h_rx"]),
        "freq": str(inp["freq_mhz"]), "p_tx": str(inp["p_tx"]),
        "gain_tx": str(inp["gain_tx"]), "gain_rx": str(inp["gain_rx"]),
        "sens": str(inp["sens"]), "veg_h": str(inp["veg_h"]),
        "k_factor": str(inp["k_factor"]),
        **({"resolution": inp["resolution"]} if inp.get("resolution")
           else {"samples": str(inp["samples"])}),
        "env_type": inp["env_type"], "diff_method": inp["diff_method"],
        "rain_rate": str(inp["rain_rate"]),
    })


def _terrain(link: dict, params: sim.SimParams) -> models.TerrainProfile:
    return models.calculate_terrain_profile(
        raw_elevs=np.array(link["raw_elevs"], dtype=float),
        lat_tx=params.lat_tx, lon_tx=params.lon_tx,
        lat_rx=params.lat_rx, lon_rx=params.lon_rx,
        frac_axis=params.sample_fracs,
    )


def test_far_from_both_ends_returns_envelope():
    """両端から十分離れた反射点を持つ回線では包絡線が返る（tokyo_urban_2400）。"""
    link = LINKS["tokyo_urban_2400"]
    params = _params(link["input"])
    terrain = _terrain(link, params)
    env = gr.compute_two_ray_envelope(terrain, params.h_tx, params.h_rx, params.freq_mhz)
    assert env is not None
    assert 0.0 <= env.frac <= 1.0
    assert 0.0 <= env.null_depth_db <= gr.NULL_DEPTH_CAP_DB
    assert env.constructive_gain_db == gr.CONSTRUCTIVE_GAIN_DB
    assert env.roughness in ("smooth", "rough")


def test_reflection_near_end_returns_none():
    """反射点が端に寄る短距離・非対称高の回線では `None`（10mDEMで分解不能・ロードマップ判断）。"""
    link = LINKS["hiroshima_short_grazing"]
    params = _params(link["input"])
    terrain = _terrain(link, params)
    env = gr.compute_two_ray_envelope(terrain, params.h_tx, params.h_rx, params.freq_mhz)
    assert env is None


class TestEnvelopeForLink:
    """製品の口 `envelope_for_link`＝方式で遮蔽の扱いを分ける（B-338）。"""

    def _bare(self, link_id: str):
        link = LINKS[link_id]
        params = _params(link["input"])
        terrain = _terrain(link, params)
        return terrain, params, gr.compute_two_ray_envelope(
            terrain, params.h_tx, params.h_rx, params.freq_mhz)

    def test_v1_passes_through_even_on_a_blocked_path(self):
        """v1＝3.9.x の方式＝回折損が乗っても素の式のまま出す（旧方式の再現）。"""
        terrain, params, bare = self._bare("nagoya_grazing_900")
        assert bare is not None
        got = gr.envelope_for_link(terrain, params.h_tx, params.h_rx, params.freq_mhz,
                                   diff_loss_db=10.0, profile="v1")
        assert got == bare

    def test_v2_drops_the_envelope_on_a_blocked_path(self):
        """v2＝回折損 > 0 なら `None`（開示の言葉が残る）。"""
        terrain, params, bare = self._bare("nagoya_grazing_900")
        assert bare is not None
        assert gr.envelope_for_link(terrain, params.h_tx, params.h_rx, params.freq_mhz,
                                    diff_loss_db=0.01, profile="v2") is None

    def test_v2_keeps_the_bare_envelope_on_a_clear_path(self):
        """v2 でも見通し（回折損 0）なら素の式と同じ値。"""
        terrain, params, bare = self._bare("tokyo_urban_2400")
        assert bare is not None
        got = gr.envelope_for_link(terrain, params.h_tx, params.h_rx, params.freq_mhz,
                                   diff_loss_db=0.0, profile="v2")
        assert got == bare

    def test_unknown_profile_is_rejected(self):
        """知らない方式を既定へ倒さない。"""
        terrain, params, _ = self._bare("tokyo_urban_2400")
        with pytest.raises(ValueError):
            gr.envelope_for_link(terrain, params.h_tx, params.h_rx, params.freq_mhz,
                                 diff_loss_db=0.0, profile="v9")


#: B-434 の回線の形（`issue_evidence/B-434_*`）＝水平 1.6 km・両端 10 m・2.4 GHz の見通し。
_B434_INPUT = {
    "lat_tx": 35.44009, "lon_tx": 139.01084, "lat_rx": 35.43088, "lon_rx": 139.02477,
    "h_tx": 10.0, "h_rx": 10.0, "freq_mhz": 2400.0, "p_tx": 16.0, "gain_tx": 2.0, "gain_rx": 2.0,
    "sens": -95.0, "veg_h": 0.0, "k_factor": 1.33, "samples": 161, "env_type": "los",
    "diff_method": "bullington", "rain_rate": 0.0,
}


def _shaped_link(dip_m: float, profile: str):
    """両端 820 m／1015 m を結ぶ直線から、中央で `dip_m` だけ放物線で沈む地形の回線。

    滑らかな放物線＝反射点の周りの粗さ（`detrended_rms`）はほぼ 0 で、素の式は深いヌルを出す。
    `dip_m=360` は B-434 の谷（中央で見通し線が地面の約 370 m 上）に近い形。
    """
    params = _params(_B434_INPUT)
    params.calc_profile = profile
    f = np.asarray(params.sample_fracs, dtype=float)
    raw = 820.0 + (1015.0 - 820.0) * f - 4.0 * dip_m * f * (1.0 - f)
    terrain = models.calculate_terrain_profile(
        raw_elevs=raw, lat_tx=params.lat_tx, lon_tx=params.lon_tx,
        lat_rx=params.lat_rx, lon_rx=params.lon_rx, frac_axis=params.sample_fracs)
    return params, terrain


class TestFlatGround:
    """平らな地面の前提＝v3 は反射点の地面が両端を結ぶ直線から外れる回線で幅を出さない（B-434）。"""

    def _assess(self, params, terrain):
        return gr.assess_link(terrain, params.h_tx, params.h_rx, params.freq_mhz,
                              diff_loss_db=0.0, profile=params.calc_profile)

    def test_a_valley_crossing_gets_no_envelope_in_v3(self):
        """🔴 谷を越える回線＝v2 は素の式のまま深いヌルを出し、v3 は出さずに `off_plane` を立てる。"""
        params, terrain = _shaped_link(360.0, "v2")
        v2 = self._assess(params, terrain)
        assert v2.envelope is not None and v2.envelope.null_depth_db > 10.0
        assert v2.off_plane is False
        params.calc_profile = "v3"
        v3 = self._assess(params, terrain)
        assert v3.envelope is None
        assert v3.off_plane is True
        assert gr.envelope_for_link(terrain, params.h_tx, params.h_rx, params.freq_mhz,
                                    diff_loss_db=0.0, profile="v3") is None

    def test_flat_ground_keeps_the_bare_envelope_in_v3(self):
        """🔴 平らな斜面（両端を結ぶ直線そのもの）なら v3 も素の式と同じ値＝幅まで消さない。"""
        params, terrain = _shaped_link(0.0, "v3")
        bare = gr.compute_two_ray_envelope(terrain, params.h_tx, params.h_rx, params.freq_mhz)
        got = self._assess(params, terrain)
        assert bare is not None
        assert got.envelope == bare and got.off_plane is False

    @pytest.mark.parametrize(("dip_m", "holds"), [(9.0, True), (11.0, False), (-11.0, False)])
    def test_the_threshold_is_the_lower_antenna_height(self, dip_m, holds):
        """しきい値＝低いほうのアンテナ高（10 m）＝上へ盛り上がる外れも同じに数える。

        曲率のふくらみ（1.6 km で約 4 cm）は外れに入るが、しきい値の前後を跨がない幅で置く。
        """
        params, terrain = _shaped_link(dip_m, "v3")
        assert gr.ground_departure_m(terrain, 0.5) == pytest.approx(-dip_m, abs=0.1)
        assert gr.flat_ground_holds(terrain, params.h_tx, params.h_rx, 0.5) is holds

    def test_blocked_and_short_arm_links_do_not_raise_the_flag(self):
        """`off_plane` は前提で止めた回線だけ＝遮られた経路は前からの扱いのまま（刻印を増やさない）。"""
        params, terrain = _shaped_link(360.0, "v3")
        got = gr.assess_link(terrain, params.h_tx, params.h_rx, params.freq_mhz,
                             diff_loss_db=0.5, profile="v3")
        assert got.envelope is None and got.off_plane is False

    def test_the_verdict_does_not_vary_the_reflection_and_says_so(self):
        """🔴 判定の口＝v3 は谷越えで地面反射を振らず、刻印 `reflection_off_plane` を名乗る。

        「幅を消したので成立」と読ませない＝刻印が CSV の `scope_notes` 列と帳票の両方に届く。
        """
        from core import disclosure
        from report import report_common
        params, terrain = _shaped_link(360.0, "v2")
        r2 = sim.run_calculation(terrain, params.h_tx, params.h_rx, params)
        assert "ground_reflection" in r2.verdict.flipped_by
        assert r2.verdict.reflection_off_plane is False
        assert "reflection_off_plane" not in disclosure.scope_keys(params, result=r2)
        params.calc_profile = "v3"
        r3 = sim.run_calculation(terrain, params.h_tx, params.h_rx, params)
        assert r3.verdict.reflection_off_plane is True
        assert "ground_reflection" not in r3.verdict.flipped_by
        assert "reflection_off_plane" in disclosure.scope_keys(params, result=r3)
        assert "reflection_off_plane" in report_common.csv_scope_notes(params, r3).split(";")


class TestBoresightGain:
    """I-277: 仰角の大きい回線で高利得のアンテナ＝利得を正面の値のまま使うと名乗る（計算は変えない）。"""

    @pytest.mark.parametrize("profile", ["v1", "v2", "v3"])
    def test_every_profile_carries_the_end_angles_and_names_the_high_gain_end(self, profile):
        """🔴 B-434 の回線（仰角 約 ±6.8°）＝2 dBi では出ず、RX を 12 dBi にすると出る。

        判定はどのプロファイルでも両端の仰角を載せ（v1 の早い return の枝も）、画面の「アンテナの
        向き」と同じ 1 本（`models.end_elevation_angles`）の値。CSV の列と report.txt の口へ届く。
        """
        from core import disclosure
        from report import report_common
        params, terrain = _shaped_link(360.0, profile)
        r = sim.run_calculation(terrain, params.h_tx, params.h_rx, params)
        el = models.end_elevation_angles(terrain, params.h_tx, params.h_rx)
        assert (r.verdict.elev_tx_deg, r.verdict.elev_rx_deg) == el
        assert abs(el[0]) > 3.0 and abs(el[1]) > 3.0
        assert "gain_off_boresight" not in disclosure.scope_keys(params, result=r)
        margin = r.actual_margin
        params.gain_rx = 12.0
        r12 = sim.run_calculation(terrain, params.h_tx, params.h_rx, params)
        assert r12.actual_margin == pytest.approx(margin + 12.0 - _B434_INPUT["gain_rx"])
        assert "gain_off_boresight" in disclosure.scope_keys(params, result=r12)
        assert "gain_off_boresight" in report_common.csv_scope_notes(params, r12).split(";")

    def test_the_scenario_override_of_the_gain_is_what_counts(self):
        """条件探索の上書きの利得で決まる（ベースの利得ではなく、その条件の利得）。"""
        from core import disclosure
        params, terrain = _shaped_link(360.0, "v2")
        r = sim.run_calculation(terrain, params.h_tx, params.h_rx, params)
        assert "gain_off_boresight" in disclosure.scope_keys(params, {"gain_tx": 10.0}, r)
        assert "gain_off_boresight" not in disclosure.scope_keys(params, {"freq_mhz": 920.0}, r)

    def test_report_txt_names_it(self, tmp_path):
        """report.txt（`simulation` が `models.scope_notes` を直に呼ぶ口）にも届く。"""
        from core import i18n
        params, terrain = _shaped_link(360.0, "v2")
        params.gain_tx = 12.0
        r = sim.run_calculation(terrain, params.h_tx, params.h_rx, params)
        sim._save_report(r, params, params.h_tx, params.h_rx, str(tmp_path), terrain=terrain)
        text = (tmp_path / "report.txt").read_text(encoding="utf-8")
        head = i18n.t("html_scope_gain_off_boresight").split("{")[0][:10]
        assert head in text
        assert "{deg}" not in text and "{dbi}" not in text


def test_does_not_change_existing_pipeline():
    """このモジュールを import・呼び出しても既存の計算結果は1桁も動かない（回帰）。"""
    link = LINKS["tokyo_urban_2400"]
    params = _params(link["input"])
    terrain = _terrain(link, params)
    result = sim.run_calculation(terrain, params.h_tx, params.h_rx, params)
    gr.compute_two_ray_envelope(terrain, params.h_tx, params.h_rx, params.freq_mhz)
    result_after = sim.run_calculation(terrain, params.h_tx, params.h_rx, params)
    assert result.actual_margin == result_after.actual_margin
    assert result.total_loss == result_after.total_loss


@pytest.mark.parametrize("dist_m,h_near,h_far", [(1000.0, 2.5, 30.0), (1000.0, 2.5, 150.0)])
def test_specular_point_matches_experiment_formula(dist_m, h_near, h_far):
    """`experiments/phase0_two_ray.py` の式と同じ結果を返す（移植の裏取り）。"""
    import math
    d1, psi = gr.specular_point(dist_m, h_near, h_far)
    assert d1 == pytest.approx(dist_m * h_near / (h_near + h_far))
    assert psi == pytest.approx(math.atan((h_near + h_far) / dist_m))


def test_null_depth_db_zero_reflection_is_zero_db():
    assert gr.null_depth_db(0.0) == 0.0


def test_null_depth_db_full_reflection_is_infinite():
    assert gr.null_depth_db(1.0) == float("inf")


def test_detrended_rms_uses_real_distance_not_sample_index():
    """非等間隔標本の完全な直線斜面は RMS が 0 に近いこと（B-234）。

    `core/ground_reflection.py:89`（旧）が `np.arange(n)`（標本の連番）を
    回帰の x 軸にしており、実際の距離軸ではなかった。距離 `[0, 1, 10]`・
    標高 `2x+5`（完全な直線斜面）の非等間隔標本を渡すと、間隔の粗密が
    傾きの誤差として残差に漏れ、RMS が `3.771m` になっていた（Codex 実測）。
    """
    x = np.array([0.0, 1.0, 10.0])
    values = 2.0 * x + 5.0
    assert gr.detrended_rms(x, values) == pytest.approx(0.0, abs=1e-9)
