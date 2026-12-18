"""
tests/test_verdict.py
=====================
判定の口（`core/verdict.py`・4.0 ステージ6）の試験。ネットワーク不要＝ゴールデンの標高から作る。
"""
import copy
import json
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import calc_profile, dem, models, verdict
from core import simulation as sim

_DATA = os.path.join(os.path.dirname(__file__), "data", "golden_links.json")
with open(_DATA, encoding="utf-8") as _f:
    LINKS = {link["id"]: link for link in json.load(_f)["links"]}


def _params(inp: dict, profile: str = calc_profile.V2) -> sim.SimParams:
    p = sim.SimParams({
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
    return sim.with_calc_profile(p, profile)


def _run(link_id: str, profile: str = calc_profile.V2, raw=None, status=None):
    link = LINKS[link_id]
    p = _params(link["input"], profile)
    t = models.calculate_terrain_profile(
        raw_elevs=np.array(link["raw_elevs"] if raw is None else raw, dtype=float),
        lat_tx=p.lat_tx, lon_tx=p.lon_tx, lat_rx=p.lat_rx, lon_rx=p.lon_rx,
        frac_axis=p.sample_fracs)
    t.dem_status = status
    return sim.run_calculation(t, p.h_tx, p.h_rx, p)


class TestAggregate:
    def test_ng_beats_review_beats_ok(self):
        assert verdict.aggregate(["OK", "REVIEW", "OK"]) == "REVIEW"
        assert verdict.aggregate(["OK", "REVIEW", "NG"]) == "NG"
        assert verdict.aggregate(["OK", "OK"]) == "OK"

    def test_error_and_empty_are_error(self):
        assert verdict.aggregate(["NG", "ERROR"]) == "ERROR"
        assert verdict.aggregate([]) == "ERROR"

    def test_counts_name_every_word(self):
        assert verdict.counts(["OK", "NG", "NG"]) == {"OK": 1, "REVIEW": 0, "NG": 2, "ERROR": 0}


@pytest.mark.parametrize("link_id", list(LINKS))
def test_status_is_the_verdict_word_and_brackets_the_base(link_id):
    r = _run(link_id)
    v = r.verdict
    assert r.status == v.word and v.base_margin == r.actual_margin
    assert v.worst_margin <= r.actual_margin <= v.best_margin
    flips = (v.worst_margin < 0) if r.actual_margin >= 0 else (v.best_margin >= 0)
    assert (v.word == "REVIEW") == flips, "REVIEW は両向き（基準 OK で最悪が NG・基準 NG で最良が OK）"
    assert bool(v.flipped_by) == (v.word == "REVIEW")


@pytest.mark.parametrize("link_id", [i for i, link in LINKS.items()
                                     if not link["input"].get("resolution")])
def test_v1_keeps_the_39_verdict(link_id):
    """v1 は 3.9 のまま＝基準の余裕度だけで OK／NG（判断点 ⑨）。

    段階で解いた回線は v1 と v2 で標本の置き方が違う（B-339）＝点数固定の回線だけで見る。
    """
    r = _run(link_id, calc_profile.V1)
    assert r.status == ("OK" if r.actual_margin >= 0 else "NG")
    assert r.verdict.worst_margin is None


def test_fetch_failure_is_error_in_v2_only():
    raw = np.array(LINKS["nara_ikoma"]["raw_elevs"], dtype=float)
    raw[5] = np.nan
    assert _run("nara_ikoma", raw=raw).status == "ERROR"
    assert _run("nara_ikoma", calc_profile.V1, raw=raw).status in ("OK", "NG")


def test_invalid_pixels_are_filled_by_interpolation_and_counted():
    raw = np.array([10.0, 0.0, 0.0, 40.0, 0.0])
    st = np.array([dem.ElevStatus.VALUE, dem.ElevStatus.INVALID_PIXEL, dem.ElevStatus.INVALID_PIXEL,
                   dem.ElevStatus.VALUE, dem.ElevStatus.NO_TILE], dtype=np.int8)
    even = np.linspace(0.0, 1.0, 5)
    np.testing.assert_allclose(verdict.fill_invalid_pixels(raw, st, even), [10.0, 20.0, 30.0, 40.0, 0.0])
    assert verdict.fill_invalid_pixels(raw, None, even) is None


def test_invalid_pixels_are_filled_along_the_distance_not_the_sample_number():
    """B-407＝「高」「中」の標本は画素の縁で不等間隔＝連番で内挿すると埋めた標高がずれる。"""
    raw = np.array([10.0, 0.0, 0.0, 100.0])
    st = np.array([dem.ElevStatus.VALUE, dem.ElevStatus.INVALID_PIXEL, dem.ElevStatus.INVALID_PIXEL,
                   dem.ElevStatus.VALUE], dtype=np.int8)
    filled = verdict.fill_invalid_pixels(raw, st, np.array([0.0, 0.1, 0.2, 1.0]))
    np.testing.assert_allclose(filled, [10.0, 19.0, 28.0, 100.0])
    link = LINKS["morioka_iwate"]
    n = len(link["raw_elevs"])
    status = np.zeros(n, dtype=np.int8)
    status[3:6] = int(dem.ElevStatus.INVALID_PIXEL)
    status[-1] = int(dem.ElevStatus.NO_TILE)
    v = _run("morioka_iwate", status=status).verdict
    assert (v.dem_invalid_pixel, v.dem_no_tile, v.dem_fetch_failed) == (3, 1, 0)


def test_invalid_pixel_that_flips_is_review():
    """埋め直しで裏返る回線は REVIEW（I-247 の (b)）＝深く埋めた谷を「無効画素」と名乗らせる。"""
    link = LINKS["morioka_iwate"]
    raw = np.array(link["raw_elevs"], dtype=float)
    n = len(raw)
    mid = slice(n // 2 - 3, n // 2 + 3)
    blocked = raw.copy()
    blocked[mid] = raw.max() + 2000.0          # 無効画素が山として読まれた
    status = np.zeros(n, dtype=np.int8)
    status[mid] = int(dem.ElevStatus.INVALID_PIXEL)
    r = _run("morioka_iwate", raw=blocked, status=status)
    assert r.actual_margin < 0
    assert r.status == "REVIEW" and "dem_invalid_pixel" in r.verdict.flipped_by


def test_a_flip_that_needs_two_assumptions_at_once_is_review(monkeypatch):
    """🔑 全組み合わせ（I-235・宣言 `every_combination_not_one_axis`）＝植生高だけ・環境区分だけでは
    裏返らず、2 つを同時に不利へ動かすと NG になる回線は REVIEW。1 軸ずつに戻すと OK が出る。
    """
    link = LINKS["nara_ikoma"]                 # 植生あり・環境区分は中ほど（±1 段が両側にある）
    p = _params(link["input"])
    t = models.calculate_terrain_profile(
        raw_elevs=np.array(link["raw_elevs"], dtype=float),
        lat_tx=p.lat_tx, lon_tx=p.lon_tx, lat_rx=p.lat_rx, lon_rx=p.lon_rx,
        frac_axis=p.sample_fracs)

    def fake_margins(terrain, h_tx, h_rx, params, rain_rate, *, veg_h, env_type, diff_method):
        m = 1.0 - 0.6 * (veg_h != params.veg_h) - 0.6 * (env_type != params.env_type)
        return m, m, 0.0

    monkeypatch.setattr(verdict, "_margins", fake_margins)
    monkeypatch.setattr(verdict.ground_reflection, "envelope_for_link", lambda *a, **k: None)
    v = verdict.judge(t, p.h_tx, p.h_rx, p, p.rain_rate, base_margin=1.0)
    assert v.word == "REVIEW" and v.worst_margin == pytest.approx(-0.2)
    assert v.flipped_by == ("veg_h", "env_type")
    # I-283＝組み合わせを値つきで持ち出す（語と幅は同じ組から）。基準の組は前提が空
    assert len(v.cases) == v.combinations
    assert min(m for _, m in v.cases) == pytest.approx(v.worst_margin)
    assert ((), 1.0) in v.cases
    moved = [dict(c) for c, m in v.cases if m == pytest.approx(-0.2)]
    assert moved and all(set(c) >= {"veg_h", "env_type"} for c in moved)
    assert all(list(c) == [a for a in verdict.AXES if a in c] for c in moved)   # 並びは AXES の順

    # 画面の内訳（webui）＝基準が先頭・裏返る組が次・植生高は掃引・環境区分は比較で送る
    from webui import worker
    f = worker._cases_fields(v, p)
    assert f["rows"][0]["n"] == 0 and f["rows"][1]["flips"]
    assert f["send"]["sweep"]["axis"] == "veg_h" and f["send"]["sweep"]["points"] == "13"
    assert {k for c in f["send"]["compare"] for k in c} == {"env_type"}
    assert "fixed" not in f                                    # 動かせない前提では裏返っていない
    assert worker._cases_fields(verdict.Verdict("OK", 1.0, cases=v.cases), p) is None


def test_golden_review_count_matches_the_stage6_measurement():
    """着手の測り（I-235 の「対応」＝31 本で REVIEW 13 本）と同じ数。"""
    words = [_run(i).status for i in LINKS]
    assert verdict.counts(words)["REVIEW"] == 13


@pytest.mark.parametrize("word", verdict.WORDS)
def test_the_map_image_gives_each_word_its_own_colour(word):
    """地図の PNG の色が、4 語のどれでも別の色に落ちる。

    REVIEW を NG や ERR へ潰す対応表が残ると、同じ回線が面ごとに違う色になる。
    画面（webui）の色は `test_webui::test_the_verdict_colors_are_the_map_colors` が見る。
    帳票の CSS クラスと表の行の色は Pro へ移した（Link 1.0 ステージ11b）＝Pro 側の試験が
    この表と突き合わせる。
    """
    from report import map_graphics
    assert word in map_graphics.STATUS_RGB
    assert set(map_graphics.STATUS_RGB) == set(verdict.WORDS)
    assert len(set(map_graphics.STATUS_RGB.values())) == len(verdict.WORDS)


class TestDisclosure:
    """開示が判定の語の意味と裏返る前提を名乗る（`disclosure.verdict_lines`・判断点 ①）。

    帳票の面（HTML）に同じ行が載ることは Pro 側の同名の試験が見る（Link 1.0 ステージ11b）。
    """

    def _link(self, word):
        return next(i for i in LINKS if _run(i).status == word)

    def _review_link(self):
        return self._link("REVIEW")

    def test_v1_adds_nothing(self):
        """v1 は 3.9 の帳票のまま＝前提を振っていないのに「評価した前提」と書かない。"""
        from core import disclosure
        r = _run("nara_ikoma", calc_profile.V1)
        assert disclosure.verdict_lines([r.verdict]) == []
        assert disclosure.handling_text((), verdicts=[r.verdict]) == disclosure.handling_text(())

    def test_ok_names_what_was_and_was_not_varied(self):
        from core import disclosure, i18n
        from core.sensitivity import VEG_PERTURB_FRAC
        lines = disclosure.verdict_lines([_run(self._link("OK")).verdict])
        assert len(lines) == 1, "OK だけなら裏返る前提の行は出ない"
        assert lines[0] == i18n.t("html_verdict_scope").format(pct=f"{VEG_PERTURB_FRAC * 100:g}")
        assert "{" not in lines[0]

    def test_review_lists_the_flipping_assumptions_in_the_text_report(self, tmp_path):
        from core import disclosure, i18n
        link_id = self._review_link()
        r = _run(link_id)
        names = [i18n.t(f"html_verdict_axis_{a}") for a in r.verdict.flipped_by]
        lines = disclosure.verdict_lines([r.verdict])
        assert all(n in lines[1] for n in names) and "{" not in lines[1]
        p = _params(LINKS[link_id]["input"])
        sim._save_report(r, p, p.h_tx, p.h_rx, str(tmp_path))
        text = (tmp_path / "report.txt").read_text(encoding="utf-8")
        assert lines[1] in text

    def test_several_rows_count_the_review_rows(self):
        from core import disclosure, i18n
        ok = _run(self._link("OK")).verdict
        rev = _run(self._review_link()).verdict
        lines = disclosure.verdict_lines([ok, rev, rev])
        assert lines[1].startswith(i18n.t("html_verdict_flipped_n").split("{n}")[0])
        assert "2" in lines[1]

    def test_dem_samples_at_0m_are_counted(self):
        """404 の点（0 m のまま使う）と無効画素の点を、行をまたいで足して名乗る。"""
        from core import disclosure, i18n
        link = LINKS["morioka_iwate"]
        status = np.zeros(len(link["raw_elevs"]), dtype=np.int8)
        status[3:6] = int(dem.ElevStatus.INVALID_PIXEL)
        status[-1] = int(dem.ElevStatus.NO_TILE)
        v = _run("morioka_iwate", status=status).verdict
        lines = disclosure.verdict_lines([v, v])
        assert i18n.t("html_verdict_no_tile").format(n=2) in lines
        assert i18n.t("html_verdict_invalid_pixel").format(n=6) in lines
        assert not any("html_verdict" in line for line in disclosure.verdict_lines([v]))

    def test_the_text_report_passes_the_verdicts(self):
        """🔒 `report.txt` も判定を渡す（帳票の 4 面は Pro 側の試験が数える）。"""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "core", "simulation.py"), encoding="utf-8") as f:
            assert "verdicts=" in f.read()


def test_scenario_and_params_are_not_mutated():
    link = LINKS["nara_ikoma"]
    p = _params(link["input"])
    before = copy.copy(p.__dict__)
    t = models.calculate_terrain_profile(
        raw_elevs=np.array(link["raw_elevs"], dtype=float),
        lat_tx=p.lat_tx, lon_tx=p.lon_tx, lat_rx=p.lat_rx, lon_rx=p.lon_rx, frac_axis=p.sample_fracs)
    sim.run_calculation(t, p.h_tx, p.h_rx, p)
    assert p.__dict__ == before
