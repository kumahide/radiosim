"""
tests/test_webui.py
===================
新しい画面（`webui/`・4.0 ステージ8b）の約束。ネットワークも Edge も使わない。

🔒 縛るもの:
- 見出しは**今の版の入力で出したものだけ**を見せる（古い版の結果を今の判定に見せない）
- 入力は知らない鍵を受けない（1 つでもあれば何も変えない）
- 地形に効く欄が変わったら取得中の地形を取り消す・効かない欄では取り消さない
- HTTP は `Host` 違いと鍵なしを 403 で断る・静的ファイルの外へ出ない
- 起動の経路で通信の部品（`truststore`・`urllib3`・`requests`）を読まない（I-232）
"""

from __future__ import annotations

import http.client
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time

import pytest

from core import calc_profile
from core import simulation as sim
from core import units
from webui import server as webserver
from webui.state import AppState, UnknownKeyError
from webui.worker import Worker


class _Result:
    status = "OK"
    verdict = None
    actual_margin = 12.34
    p_rx = -70.0
    eirp = 23.0
    fspl = 100.0
    diff_loss = 3.0
    veg_loss = 0.0
    env_loss = 0.0
    rain_loss = 0.0
    gas_loss = 0.0
    total_loss = 103.0
    slant_dist_km = 12.3456
    blocked_ratio = 250.0          # F1 半径の 2.5 倍まで突き抜けた＝率は 100% で止まる（B-437）


def _endpoints_key(params):
    return (params.lat_tx, params.lon_tx, params.lat_rx, params.lon_rx)


def _no_profile(terrain, params):
    """地形が文字列の偽物のとき＝断面図は作らない（断面図の試験は下の節）。"""
    return None


def _fake_worker(st, calc=None, fetch=None, **kw):
    return Worker(st, fetch=fetch or (lambda p, cb, cancel: "terrain"), key=_endpoints_key,
                  calc=calc or (lambda t, p: _Result()), profile=_no_profile, **kw)


def _scenario_state():
    """条件探索の面（ベース 1 件＝入力の集合の端点・地形は `key` で使い回す道）。"""
    st = AppState()
    st.update({}, workspace="scenario")
    return st


def _row(st):
    """今の版の見出しの先頭の件（選んだ行に出す分）。見出しが作業面の結果でなければ落とす。"""
    got = st.headline()
    assert got["kind"] == "sheet", got
    return got["items"][0]


# ============================================================
# 見出しの不変条件
# ============================================================
def test_headline_shows_the_result_of_the_current_version():
    st = AppState()
    st.publish(st.version, "sheet", overall="OK")
    assert st.headline()["kind"] == "sheet"


def test_headline_hides_a_result_from_an_older_version():
    st = AppState()
    v = st.version
    st.update({"h_tx": "31.0"})
    st.publish(v, "sheet", overall="OK")                # 古い版の結果が後から届いた
    head = st.headline()
    assert head["kind"] == "computing"
    assert head["version"] == st.version


def test_editing_after_a_verdict_turns_the_headline_to_computing():
    st = AppState()
    st.publish(st.version, "sheet", overall="OK")
    st.update({"freq": "920.0"})
    assert st.headline()["kind"] == "computing"


def test_progress_rides_on_computing_only_for_the_current_version():
    st = AppState()
    v = st.version
    st.set_progress(v, 10, 100)
    assert (st.headline()["done"], st.headline()["total"]) == (10, 100)
    st.update({"h_rx": "11.0"})
    st.set_progress(v, 50, 100)                          # 古い版の進み具合は捨てる
    assert "done" not in st.headline()


def test_progress_wakes_the_page_only_when_the_shown_percent_moves():
    # 1 点ごとに起こすと 1 回の取得で千回を超えた（実機の 2217 点）＝画面の百分率が動くときだけ
    st = AppState()
    v = st.version
    st.set_progress(v, 0, 2217)
    rev = st.wait(0, 0)["revision"]
    st.set_progress(v, 1, 2217)                          # 0% のまま
    st.set_progress(v, 22, 2217)                         # 0% のまま
    assert st.wait(0, 0)["revision"] == rev
    assert st.headline()["done"] == 22                   # 値は最新を持つ
    st.set_progress(v, 23, 2217)                         # 1% へ
    assert st.wait(0, 0)["revision"] == rev + 1


def test_computing_cannot_be_published():
    with pytest.raises(ValueError):
        AppState().publish(1, "computing")


def test_there_is_no_single_link_verdict_any_more():
    # I-263＝1 回線の面と一緒に 1 回線の判定（`verdict`）の見出しもなくした
    with pytest.raises(ValueError):
        AppState().publish(1, "verdict", word="OK")


# ============================================================
# 入力の集合
# ============================================================
def test_unknown_key_is_rejected_and_nothing_changes():
    st = AppState()
    v, before = st.snapshot()
    with pytest.raises(UnknownKeyError):
        st.update({"h_tx": "40.0", "lang": "ja"})        # lang は計算の鍵ではない
    assert st.snapshot() == (v, before)


def test_non_string_value_is_rejected():
    with pytest.raises(UnknownKeyError):
        AppState().update({"h_tx": 40.0})


def test_same_value_does_not_bump_the_version():
    st = AppState()
    v, inputs = st.snapshot()
    assert st.update({"h_tx": inputs["h_tx"]}) == v


def test_wait_returns_as_soon_as_something_changed():
    st = AppState()
    first = st.wait(0, timeout=0.01)
    threading.Timer(0.05, lambda: st.update({"h_tx": "33.0"})).start()
    later = st.wait(first["revision"], timeout=5)
    assert later["revision"] > first["revision"]
    assert later["inputs"]["h_tx"] == "33.0"


# ============================================================
# 計算のスレッド
# ============================================================
def test_invalid_input_publishes_an_input_headline():
    st = AppState({"freq": "abc"})
    _fake_worker(st).step()
    got = st.headline()
    assert got["kind"] == "input"
    assert "freq" in got["message"]


def test_a_valid_input_publishes_a_row():
    # 起動したら複数経路の既定の 1 行を計算する（I-263）
    st = AppState()
    _fake_worker(st).step()
    got = st.headline()
    assert got["workspace"] == "batch" and got["overall"] == "OK"
    item = _row(st)
    assert item["word"] == "OK" and item["margin"] == round(12.34, units.DB_DECIMALS)


def test_a_review_carries_the_range_and_the_flipping_assumptions():
    # 判定の帯（ステージ9c）＝前提を振った幅と、REVIEW を裏返す前提の 1 行（帳票と同じ字）
    from core import disclosure, i18n
    from core.verdict import Verdict

    class _Review(_Result):
        verdict = Verdict(word="REVIEW", base_margin=1.2, worst_margin=-2.04,
                          best_margin=3.96, flipped_by=("veg_h", "diff_method"), reviewed=True)

    st = _scenario_state()
    _fake_worker(st, calc=lambda t, p: _Review()).step()
    item = _row(st)
    assert item["word"] == "REVIEW"
    assert (item["worst"], item["best"]) == (round(-2.04, units.DB_DECIMALS),
                                             round(3.96, units.DB_DECIMALS))
    assert item["flipped"] == i18n.t("html_verdict_flipped").format(
        list=disclosure.flipped_list_text({"veg_h", "diff_method"}))


def test_a_sheet_row_carries_the_same_review_facts_as_the_band():
    # B-384・B-385＝作業面の 1 行は、帯に出す幅・前提・0 m の点数を持つ（`_verdict_fields`）
    # （複数経路・条件探索・中継の 3 面とも `_item_fields` を通る）
    from core import disclosure, i18n
    from core.verdict import Verdict
    from webui.worker import _item_fields

    class _Review(_Result):
        verdict = Verdict(word="REVIEW", base_margin=1.2, worst_margin=-2.04, best_margin=3.96,
                          flipped_by=("veg_h",), dem_no_tile=3, dem_invalid_pixel=2, reviewed=True)

    item = _item_fields("asa2400", _Review())
    assert item["word"] == "REVIEW"
    assert (item["worst"], item["best"]) == (round(-2.04, units.DB_DECIMALS),
                                             round(3.96, units.DB_DECIMALS))
    assert item["flipped"] == i18n.t("html_verdict_flipped").format(
        list=disclosure.flipped_list_text({"veg_h"}))
    assert item["dem_notes"] == [i18n.t("html_verdict_no_tile").format(n=3),
                                 i18n.t("html_verdict_invalid_pixel").format(n=2)]
    lab = webserver.labels()
    for k in ("{label}", "{base}", "{worst}", "{best}"):
        assert k in lab["row_range"]


def test_the_row_names_dem_samples_used_as_0m():
    # B-385＝`no_tile_is_sea_level` は DISCLOSED＝画面の帯でも帳票と同じ字で点数を名乗る
    from core import i18n
    from core.verdict import Verdict

    class _Sea(_Result):
        verdict = Verdict(word="OK", base_margin=5.0, worst_margin=4.0, best_margin=6.0,
                          dem_no_tile=7, reviewed=True)

    st = AppState()
    _fake_worker(st, calc=lambda t, p: _Sea()).step()
    assert _row(st)["dem_notes"] == [i18n.t("html_verdict_no_tile").format(n=7)]


def test_the_calc_profile_is_always_named():
    # B-383＝状態の応答が計算方式を持ち、画面の字の表に v1／v2 の名乗りがある
    st = AppState()
    assert st.wait(-1, 0)["calc_profile"] == calc_profile.DEFAULT_PROFILE
    lab = webserver.labels()
    assert "{id}" in lab["calc_profile"] and "v1" in lab["calc_profile_v1"]
    assert "v2" in lab["calc_profile_v2"] and "{" not in lab["calc_profile_v2"]


def test_ok_and_v1_carry_no_flipping_line():
    st = AppState()
    _fake_worker(st).step()
    item = _row(st)
    assert "flipped" not in item and "worst" not in item     # v1（verdict なし）は幅を出さない


def test_unreachable_dem_publishes_a_terrain_headline():
    def fetch(p, cb, cancel):
        raise sim.DemUnreachableError("unreachable")

    st = AppState()
    Worker(st, fetch=fetch, key=_endpoints_key, calc=lambda t, p: _Result(), profile=_no_profile).step()
    assert st.headline()["kind"] == "terrain"


def test_terrain_is_fetched_once_while_only_the_link_budget_changes():
    # 条件探索のベース（入力の集合の端点）の地形は、地形の鍵が同じなら使い回す
    calls = []
    st = _scenario_state()
    w = Worker(st, fetch=lambda p, cb, cancel: calls.append(1) or "terrain",
               key=_endpoints_key, calc=lambda t, p: _Result(), profile=_no_profile)
    w.step()
    w.submit({"p_tx": "13.0"})
    w.step()
    assert len(calls) == 1


def test_the_terrain_is_fetched_again_after_the_map_cache_changed():
    # B-409＝地図のキャッシュを取り直す・消すと、地形の鍵が同じでも持ち越した地形を使わない
    calls = []
    st = _scenario_state()
    w = Worker(st, fetch=lambda p, cb, cancel: calls.append(1) or "terrain",
               key=_endpoints_key, calc=lambda t, p: _Result(), profile=_no_profile)
    w.step()
    w.forget_terrain()
    w.submit({"p_tx": "13.0"})
    w.step()
    assert len(calls) == 2
    w.submit({"p_tx": "14.0"})                            # 取り直した後はまた使い回す
    w.step()
    assert len(calls) == 2


class _BlockingFetch:
    """取得中の状態を作る＝`release` か `cancel` が立つまで戻らない。"""

    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.cancel: "threading.Event | None" = None

    def __call__(self, params, on_progress, cancel):
        self.cancel = cancel
        self.started.set()
        while not self.release.wait(0.01):
            if cancel.is_set():
                raise sim.Cancelled()
        return "terrain"


def _start_fetching():
    st = _scenario_state()                               # 地形の鍵で取り消すのは条件探索の取得
    fetch = _BlockingFetch()
    w = Worker(st, fetch=fetch, key=_endpoints_key, calc=lambda t, p: _Result(), profile=_no_profile)
    th = threading.Thread(target=w.step, daemon=True)
    th.start()
    assert fetch.started.wait(5)
    return st, w, fetch, th


def test_changing_a_terrain_field_cancels_the_running_fetch():
    st, w, fetch, th = _start_fetching()
    w.submit({"start": "34.6000, 132.4118"})
    th.join(5)
    assert fetch.cancel is not None and fetch.cancel.is_set()
    assert st.headline()["kind"] == "computing"         # 取り消しは失敗ではない


def test_changing_a_budget_field_keeps_the_running_fetch():
    st, w, fetch, th = _start_fetching()
    w.submit({"sens": "-90.0"})
    assert fetch.cancel is not None and not fetch.cancel.is_set()
    fetch.release.set()
    th.join(5)
    assert st.headline()["kind"] == "computing"         # 古い版の計算は載せない
    w.step()                                            # 次の手順で最新の入力を計算する
    assert st.headline()["kind"] == "sheet"


# ============================================================
# 入力の列と損失の内訳（Link 1.0 ステージ9a）
# ============================================================
def _form_keys(groups):
    return [f["key"] for g in groups for f in g["fields"]]


def test_the_form_lists_the_fields_in_the_agreed_order():
    # 無線機 → 環境 → 「詳細」（DEM は選べるソースが 1 つなら出さない＝I-153）。
    # 端点と空中線高は左の列に出さない＝行が持つ（I-263＝1 回線の面をなくした）
    from core import dem_sources
    groups = webserver.form()
    assert all("advanced" not in g for g in groups)      # どの群も畳まない（I-265）
    expected = ["freq", "p_tx", "gain_tx", "gain_rx", "sens",
                "env_type", "veg_h", "rain_rate",
                "diff_method", "resolution"]
    if len(dem_sources.all_sources()) > 1:
        expected.append("dem_source")
    assert _form_keys(groups) == expected


def test_every_input_but_the_rice_k_is_on_the_form_or_the_base_row():
    # ステージ6 の決定④＝ライス K の初期値（k_factor）は新しい画面に出さない。入力の集合には残る。
    # 端点と空中線高（入力の集合の鍵）は条件探索の表の「ベース」行の列（I-263）
    from core import config
    from webui import sheets
    keys = _form_keys(webserver.form())
    base = [c["key"] for c in webserver.sheet_spec()["base_ends"]]
    assert base == list(sheets.ENDPOINT_KEYS)
    assert len(keys) == len(set(keys)) and not set(keys) & set(base)
    assert set(keys) | set(base) | {"k_factor", "dem_source"} == set(config.SIM_KEYS)
    assert "k_factor" in AppState().snapshot()[1]


def test_the_dem_source_field_appears_only_with_a_choice(monkeypatch):
    from core import dem_sources
    one = dem_sources.all_sources()[:1]
    monkeypatch.setattr(dem_sources, "all_sources", lambda: one)
    assert "dem_source" not in _form_keys(webserver.form())
    monkeypatch.setattr(dem_sources, "all_sources", lambda: one * 2)
    assert "dem_source" in _form_keys(webserver.form())


def test_every_choice_is_a_value_the_validator_accepts():
    from core import config
    allowed = {"env_type": config.VALID_ENV_TYPES, "diff_method": config.VALID_DIFF_METHODS,
               "resolution": config.VALID_RESOLUTIONS}
    seen = set()
    for g in webserver.form():
        for f in g["fields"]:
            if f["key"] in allowed:
                seen.add(f["key"])
                values = [v for v, _ in f["options"]]
                assert set(values) == set(allowed[f["key"]]), f["key"]
                assert all(text for _, text in f["options"])
                assert config.DEFAULT_CONFIG[f["key"]] in values
            elif "options" not in f:
                assert f["mode"] in ("text", "decimal")
    assert seen == set(allowed)


@pytest.mark.parametrize("lang", ["ja", "en"])
def test_only_the_coordinates_carry_a_hint_that_parses(lang):
    # I-237＝薄字の例は座標の 2 欄だけ（2026-11-08 経営者の選択）。例は打ち込めば通る形であること。
    # 左の列から座標の欄が無くなった（I-263）＝表の送信・受信座標の列（複数経路とベース行）に付く
    from core import coords, i18n
    before = i18n.current_lang()
    i18n.set_lang(lang)
    try:
        assert not [f for g in webserver.form() for f in g["fields"] if "hint" in f]
        spec = webserver.sheet_spec()
        for table in ("batch", "base_ends"):
            hints = {c["key"]: c["hint"] for c in spec[table] if "hint" in c}
            assert set(hints) == {"start", "end"}, table
            for text in hints.values():
                lat, lon = coords.parse_pair(text.split(" ", 1)[1])
                assert 20 < lat < 46 and 122 < lon < 154, text
    finally:
        i18n.set_lang(before)


def test_every_breakdown_row_has_a_value_in_the_selected_row():
    # I-263＝損失の内訳（左の列のリンクバジェット）は選んだ行の値＝どの面の行も全部の項を持つ
    st = AppState()
    _fake_worker(st).step()
    item = _row(st)
    rows = webserver.breakdown()
    assert [r["name"] for r in rows if r["name"] not in item] == []
    assert item["sens"] == float(st.snapshot()[1]["sens"])     # 入力から取る行
    assert all(r["label"] and r["unit"] for r in rows)


@pytest.mark.parametrize("lang", ["ja", "en"])
def test_the_first_time_guide_names_auto_calc_the_env_assumption_and_the_key_numbers(lang):
    # I-261＝実行ボタンが無いこと・環境区分は利用者の仮定・EIRP／FSPL／マージンの意味を画面の中で短く
    from core import i18n
    before = i18n.current_lang()
    i18n.set_lang(lang)
    try:
        tips = {r["name"]: r.get("tip") for r in webserver.breakdown()}
        assert {n for n, t in tips.items() if t} == {"eirp", "fspl", "margin"}
        env = next(f for g in webserver.form() for f in g["fields"] if f["key"] == "env_type")
        assert i18n.t("env_los") in env["tip"]
        assert webserver.labels()["auto_calc"]
    finally:
        i18n.set_lang(before)
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    assert "labels.auto_calc, labels.pick_row" in js and "tr.title = r.tip" in js


def test_a_scenario_row_shows_the_budget_of_its_own_condition():
    # 条件の上書き（受信利得・受信感度）は、その行の内訳の「入力から取る行」に効く
    st = _scenario_state()
    st.update({}, sheets={"scenario": {"mode": "compare", "compare": [{"gain_rx": "7.5", "sens": "-80"}],
                                       "sweep": {"axis": "freq_mhz", "from": "", "to": "", "points": ""}}})
    _fake_worker(st).step()
    base, cond = st.headline()["items"]
    _, inputs = st.snapshot()
    assert base["gain_rx"] == float(inputs["gain_rx"]) and base["sens"] == float(inputs["sens"])
    assert (cond["gain_rx"], cond["sens"]) == (7.5, -80.0)


def test_the_link_budget_is_never_hidden_and_follows_the_row():
    # I-263＝1 回線の面だけで出していた内訳を、どの面でも選んだ行で出す（CSS が隠さない）
    import re
    root = pathlib.Path(webserver.STATIC_ROOT)
    css = (root / "style.css").read_text(encoding="utf-8")
    assert not re.search(r"#budget\s*\{[^}]*display:\s*none", css)
    js = (root / "app.js").read_text(encoding="utf-8")
    body = js[js.index("function showRowReadouts"):]
    body = body[:body.index("\n}\n")]
    assert 'fillReadout("breakdown", it' in body and 'fillReadout("distances", it' in body
    assert "single" not in re.sub(r"//[^\n]*", "", js)


def test_the_distances_sit_in_their_own_table_below_the_link_budget():
    # 斜距離（結果）と水平距離（端点から＝地形の断面と同じ式）は、リンクバジェットの項目に
    # 混ぜず、その下の別の表に出す（2026-11-10 経営者の指示）。字は桁区切りの m
    from core import models
    st = AppState()
    _fake_worker(st).step()
    head = _row(st)                                     # 既定の 1 行＝入力の集合と同じ端点
    params = sim.SimParams(dict(st.snapshot()[1]))
    rows = webserver.distances()
    assert [r["name"] for r in rows] == ["slant", "horiz"]
    assert all(r["text"] and r["label"] and r["unit"] == "m" for r in rows)
    assert not {r["name"] for r in rows} & {r["name"] for r in webserver.breakdown()}
    html = (pathlib.Path(webserver.STATIC_ROOT) / "index.html").read_text(encoding="utf-8")
    assert html.index('id="breakdown"') < html.index('id="distances"')
    assert webserver.labels()["distance"]
    assert head["slant"] == "12,346"
    horiz = models.horizontal_distance_km(params.lat_tx, params.lon_tx, params.lat_rx, params.lon_rx)
    assert head["horiz"] == f"{round(horiz * 1000):,}"


def test_the_antenna_aim_sits_in_its_own_table_below_the_distances():
    # B-436＝3.9 の帳票の「TX指向 (AZ/EL)」が Link の画面から消えていた。距離の下の別の表に、
    # 両端から相手を見た「真方位 / 仰角」を出す。行を指すと真北が基準であることを言う
    from core import i18n
    rows = webserver.aims()
    assert [r["name"] for r in rows] == ["aim_tx", "aim_rx"]
    assert all(r["text"] and r["label"] and r["unit"] == "°" and r["tip"] for r in rows)
    assert not {r["name"] for r in rows} & {r["name"] for r in webserver.distances()}
    html = (pathlib.Path(webserver.STATIC_ROOT) / "index.html").read_text(encoding="utf-8")
    assert html.index('id="distances"') < html.index('id="aims"')
    assert webserver.labels()["aim"] == i18n.t("webui_aim")
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    body = js[js.index("function showRowReadouts"):]
    body = body[:body.index("\n}\n")]
    assert 'fillReadout("aims", it' in body
    assert 'buildReadout("aims", s.aims' in js


def _aim_text(az, el):
    return f"{az:.1f} / {el:+.1f}"


def test_the_antenna_aim_is_read_from_the_ends_of_the_terrain_and_the_heights():
    # 方位は両端で別の値（大圏の逆方位）・仰角は両端の標高＋空中線高から（3.9 の帳票と同じ関数と桁）
    from core import models
    terrain, _ = _real_terrain()
    st = AppState()
    Worker(st, fetch=lambda p, cb, cancel: terrain, key=_endpoints_key,
           calc=lambda t, p: _Result(), profile=_no_profile).step()
    head = _row(st)
    p = sim.SimParams(dict(st.snapshot()[1]))
    tx_abs = float(terrain.raw_elevs[0]) + p.h_tx
    rx_abs = float(terrain.raw_elevs[-1]) + p.h_rx
    dist_m = terrain.horiz_dist_km * 1000.0
    az_tx = models.bearing_deg(p.lat_tx, p.lon_tx, p.lat_rx, p.lon_rx)
    az_rx = models.bearing_deg(p.lat_rx, p.lon_rx, p.lat_tx, p.lon_tx)
    assert head["aim_tx"] == _aim_text(az_tx, models.elevation_angle_deg(tx_abs, rx_abs, dist_m))
    assert head["aim_rx"] == _aim_text(az_rx, models.elevation_angle_deg(rx_abs, tx_abs, dist_m))
    assert head["aim_tx"] != head["aim_rx"]


def test_a_scenario_row_aims_with_its_own_antenna_height():
    # 条件の空中線高の上書きは、その行の仰角に効く（方位は端点だけで決まる＝変わらない）
    terrain, _ = _real_terrain()
    st = _scenario_state()
    st.update({}, sheets={"scenario": {"mode": "compare", "compare": [{"h_tx": "300"}],
                                       "sweep": {"axis": "freq_mhz", "from": "", "to": "", "points": ""}}})
    Worker(st, fetch=lambda p, cb, cancel: terrain, key=_endpoints_key,
           calc=lambda t, p: _Result(), profile=_no_profile).step()
    base, cond = st.headline()["items"]
    az_b, el_b = base["aim_tx"].split(" / ")
    az_c, el_c = cond["aim_tx"].split(" / ")
    assert az_b == az_c and float(el_c) < float(el_b)    # TX を高くすると RX を見下ろす
    assert float(cond["aim_rx"].split(" / ")[1]) > float(base["aim_rx"].split(" / ")[1])


def test_the_fresnel_clearance_sits_in_its_own_table_below_the_aim():
    # B-437＝3.9 の旧画面の「伝搬環境」の枠の F1遮蔽率・F1侵入深さが Link の画面から消えていた。
    # 指向の下の別の表に出す。見出しは断面図の凡例と同じ「第1フレネルゾーン」
    from core import i18n, units
    rows = webserver.clearances()
    assert [r["name"] for r in rows] == ["f1_obs", "f1_depth"]
    assert [r["label"] for r in rows] == [i18n.t("pl_f1_obs"), i18n.t("pl_f1_depth")]
    assert [r["unit"] for r in rows] == ["%", units.F1_DEPTH_UNIT]
    assert all(r["text"] and r["tip"] for r in rows)
    taken = {r["name"] for t in (webserver.breakdown(), webserver.distances(), webserver.aims())
             for r in t}
    assert not {r["name"] for r in rows} & taken
    html = (pathlib.Path(webserver.STATIC_ROOT) / "index.html").read_text(encoding="utf-8")
    assert html.index('id="aims"') < html.index('id="clearances"')
    assert webserver.labels()["clearance"] == i18n.t("legend_fresnel")
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    body = js[js.index("function showRowReadouts"):]
    body = body[:body.index("\n}\n")]
    assert 'fillReadout("clearances", it' in body
    assert 'buildReadout("clearances", s.clearances' in js
    # 計算中・切断中に薄くする節の並びに、値を出す 4 つの節が全部入っている
    sections = js[js.index("const READOUT_SECTIONS"):].split("\n", 1)[0]
    for sec in ("budget", "distance", "aim", "clearance"):
        assert f'"{sec}"' in sections and f'<section id="{sec}">' in html


def test_the_fresnel_clearance_uses_the_csv_digits_and_cap():
    # 値は CSV（`f1_pct`・`f1_depth_x`）と同じ `units` の関数＝率は 100% で頭打ち・深さは打ち切らない
    from core import units
    st = AppState()
    _fake_worker(st).step()
    head = _row(st)
    assert head["f1_obs"] == units.csv_blocked_ratio(_Result.blocked_ratio) == "100.0"
    assert head["f1_depth"] == units.csv_f1_depth(_Result.blocked_ratio) == "2.50"


def test_without_a_terrain_profile_the_aim_stays_empty():
    st = AppState()
    _fake_worker(st).step()                              # 地形が文字列の偽物
    head = _row(st)
    assert "aim_tx" not in head and "aim_rx" not in head and "slant" in head


# ============================================================
# 断面図（Link 1.0 ステージ9b）
# ============================================================
def _real_terrain(n_override=None):
    import numpy as np

    from core import config, models
    params = sim.SimParams(dict(config.DEFAULT_CONFIG))
    n = len(params.sample_fracs)
    raw = 50.0 + 20.0 * np.sin(np.linspace(0.0, 6.0, n))
    terrain = models.calculate_terrain_profile(
        raw, params.lat_tx, params.lon_tx, params.lat_rx, params.lon_rx,
        frac_axis=params.sample_fracs)
    return terrain, params


def test_thinning_keeps_both_ends_and_the_limit():
    from webui.profile import thin
    for n in (1, 2, 1200, 1201, 2217, 5000):
        idx = thin(n, 1200)
        assert idx[0] == 0 and idx[-1] == n - 1
        assert len(idx) <= 1200 and idx == sorted(set(idx))


def test_the_profile_draws_the_same_lines_as_the_report():
    from core import units
    from webui.profile import MAX_POINTS, profile_fields
    terrain, params = _real_terrain()
    p = profile_fields(terrain, params)
    assert len(p["ground"]) <= MAX_POINTS and len(p["d"]) <= MAX_POINTS
    assert len(p["ground_d"]) == len(p["ground"])
    assert len(p["d"]) == len(p["los"]) == len(p["f1"])
    # 両端＝地表の折れ線と標本の線が空中線の足元に届く（B-160 の端の画素）
    length = round(float(units.km_to_m(terrain.horiz_dist_km)), 2)
    assert p["ground_d"][0] == 0.0 and p["ground_d"][-1] == length
    assert p["d"][0] == 0.0 and p["d"][-1] == length
    assert p["tx"][1] == p["ground"][0] and p["rx"][1] == p["ground"][-1]
    # 見通し線は空中線の先から先へ
    assert p["los"][0] == p["tx"][2] and p["los"][-1] == p["rx"][2]
    assert p["tx"][2] == round(p["tx"][1] + params.h_tx, 2)
    assert p["veg_h"] == params.veg_h


def _long_terrain(km_north: float):
    """北へ約 `km_north` km の経路の地形（曲率の注記の試験＝B-438）。"""
    import numpy as np

    from core import config, models
    params = sim.SimParams(dict(config.DEFAULT_CONFIG))
    n = len(params.sample_fracs)
    raw = 50.0 + 20.0 * np.sin(np.linspace(0.0, 6.0, n))
    lat_rx = params.lat_tx + km_north / 111.0
    return models.calculate_terrain_profile(
        raw, params.lat_tx, params.lon_tx, lat_rx, params.lon_tx,
        frac_axis=params.sample_fracs), params


def test_a_long_profile_says_its_terrain_is_curvature_corrected():
    # B-438＝3.9 の旧画面は 30 km 以上の断面図に「曲率補正込み・実標高ではない」を出していた。
    # k とふくらみはサーバーで差し込み、縦倍率は描く大きさで変わるので画面が埋める（`{vexag}` を残す）
    from core import i18n
    from webui.profile import CURVE_NOTE_MIN_KM, profile_fields
    terrain, params = _long_terrain(45.0)
    assert terrain.horiz_dist_km >= CURVE_NOTE_MIN_KM
    note = profile_fields(terrain, params)["curve_note"]
    bulge = float(max(terrain.elevs_with_curve - terrain.raw_elevs))
    assert bulge > 20.0                                  # 45 km の中央は約 30 m 持ち上がる（k=4/3）
    # k は字で採点する（`4/3`）＝実装と同じ整形の式で期待値を作らない（その形が 1.33 を素通しした）
    assert "k=4/3" in note and "1.33" not in note
    assert note == i18n.t("graph_curve_note").format(k="4/3", bulge=bulge, vexag="{vexag}")
    assert f"+{bulge:.0f} m" in note and "{vexag}" in note


def test_the_curvature_note_counts_the_bulge_where_elevations_are_missing():
    # B-440＝欠けた標本は `elevs_with_curve` が 0 m に置いて曲率を足す（B-181）＝図はそこも持ち上げて
    # 描く。注記が欠けた点を除いて差を取ると、中央が欠けた経路で「+0 m」と名乗っていた
    import numpy as np

    from core import models
    from webui.profile import curve_note
    raw = np.full(201, np.nan)
    raw[0] = raw[-1] = 100.0
    terrain = models.calculate_terrain_profile(raw, 35.0, 139.0, 35.54, 139.0)   # 約 60 km
    drawn_mid = float(terrain.elevs_with_curve[100])
    assert drawn_mid > 50.0                              # 図は中央を約 53 m 持ち上げて描く
    note = curve_note(terrain)
    assert f"+{drawn_mid:.0f} m" in note and "+0 m" not in note


def test_a_short_profile_has_no_curvature_note():
    from webui.profile import CURVE_NOTE_MIN_KM, profile_fields
    terrain, params = _long_terrain(CURVE_NOTE_MIN_KM - 5.0)
    assert profile_fields(terrain, params)["curve_note"] is None
    terrain, params = _real_terrain()
    assert profile_fields(terrain, params)["curve_note"] is None


def test_the_curvature_note_is_drawn_with_the_drawn_exaggeration():
    # 画面は描いた軸の幅と高さから縦倍率を出して `{vexag}` を埋め、図の中と絵の代わりの 1 文に出す。
    # 保存の PNG は画面の canvas を写す＝注記も一緒に載る（別に描く口は無い）
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    draw = js[js.index("function drawProfile"):]
    draw = draw[:draw.index("\n}\n")]
    assert "curveNoteText(p, xMax, hi - lo," in draw
    assert "drawCurveNote(g, note," in draw and "(note ? ` ${note}` : \"\")" in draw
    note_fn = js[js.index("function curveNoteText"):]
    assert "fmt(p.curve_note, { vexag:" in note_fn[:note_fn.index("\n}\n")]
    vex = js[js.index("function verticalExaggeration"):]
    assert "(xSpan / ySpan) * (hPx / wPx)" in vex[:vex.index("\n}\n")]
    png = js[js.index("async function saveProfilePng"):]
    png = png[:png.index("\n}\n")]
    assert "drawProfile();" in png and "g.drawImage(src, 0, head);" in png


_WRAP_PROBE = r"""
const fs = require("fs");
const js = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const pick = (head) => { const s = js.indexOf(head); return js.slice(s, js.indexOf("\n}\n", s) + 3); };
const consts = js.split("\n").filter((l) => /^const (WIDE_CHAR|NO_LINE_HEAD) =/.test(l)).join("\n");
const wrap = new Function(`${consts}\n${pick("function wrapCanvasText")}\nreturn wrapCanvasText;`)();
// 字の幅＝和字 11 px・それ以外 6 px（canvas の代わり）
const g = { measureText: (t) => ({ width: [...t].reduce((s, c) => s + (/[^\x00-\x7f]/.test(c) ? 11 : 6), 0) }) };
const en = "Terrain shown with equivalent-earth (k=4/3) curvature: not true elevation (mid-path bulge +30 m; vertical exaggeration approx x120)";
const ja = "地形は等価地球(k=4/3)曲率補正込み・実標高ではありません（中央ふくらみ +30 m・縦倍率 約×120）";
const out = {};
for (const [name, text] of [["en", en], ["ja", ja]]) {
  for (const w of [2000, 500, 300, 160, 90]) out[`${name}${w}`] = wrap(g, text, w);
}
out.long = wrap(g, "Supercalifragilisticexpialidocious", 60);
out.empty = wrap(g, "", 100);
process.stdout.write(JSON.stringify({ out, widths: Object.fromEntries(Object.entries(out).map(
  ([k, v]) => [k, v.map((t) => g.measureText(t).width)])) }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境")
def test_canvas_text_is_wrapped_to_the_drawn_width(tmp_path):
    # B-441＝曲率の注記は括弧の前で 2 行に割るだけで、割った後の 1 行目が幅を超えると右端で切れた。
    # どの幅でも各行が幅に入り、字を落とさず（空白を除いて元と同じ）、英語は語の途中で割らない
    en = ("Terrain shown with equivalent-earth (k=4/3) curvature: not true elevation "
          "(mid-path bulge +30 m; vertical exaggeration approx x120)")
    ja = "地形は等価地球(k=4/3)曲率補正込み・実標高ではありません（中央ふくらみ +30 m・縦倍率 約×120）"
    probe = tmp_path / "probe.js"
    probe.write_text(_WRAP_PROBE, encoding="utf-8")
    r = subprocess.run(["node", str(probe), str(pathlib.Path(webserver.STATIC_ROOT) / "app.js")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    out, widths = got["out"], got["widths"]
    assert out["en2000"] == [en] and out["ja2000"] == [ja]         # 入るなら割らない
    for name, text in (("en", en), ("ja", ja)):
        for w in (500, 300, 160, 90):
            lines = out[f"{name}{w}"]
            assert len(lines) >= 2
            assert all(x <= w for x in widths[f"{name}{w}"]), (name, w, lines)
            assert "".join(lines).replace(" ", "") == text.replace(" ", "")
    en_words = set(en.split())
    for w in (500, 300, 160):                     # 幅 90 は 1 語（equivalent-earth）が入らない＝字で割る

        assert all(word in en_words for line in out[f"en{w}"] for word in line.split())
    # 括弧の前で割るのを先に（幅に入るなら従来の 2 行のまま）
    assert out["ja500"][1].startswith("（")
    # 行の頭に閉じ括弧・句読点を置かない
    assert not any(line[0] in "、。）」・" for w in (300, 160, 90) for line in out[f"ja{w}"])
    # 1 語でも入らない語は字で割る
    assert all(x <= 60 for x in widths["long"]) and "".join(out["long"]) == "Supercalifragilisticexpialidocious"
    assert out["empty"] == []


def test_every_text_drawn_on_the_profile_canvas_is_fitted_to_its_width():
    # B-441 のクラス点検＝断面図に描く字（注記・行を選ぶ前の案内・ホバーの字・保存の PNG の見出しと
    # 凡例）は、どれも描く幅で割るか、幅の中へ寄せる
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    draw = js[js.index("function drawProfile"):]
    draw = draw[:draw.index("\n}\n")]
    assert "said.flatMap((t) => wrapCanvasText(g, t, w - 24))" in draw
    # ホバーの字も図の幅で割ってから寄せる（B-445＝割らずに寄せると、図より長い字が右へはみ出す）
    assert "wrapCanvasText(g, text, w - PAD.l - PAD.r).forEach(" in draw
    assert "Math.max(PAD.l, Math.min(x + 6, w - PAD.r - tw))" in draw
    note = js[js.index("function drawCurveNote"):]
    assert "wrapCanvasText(g, text, plotW - 12)" in note[:note.index("\n}\n")]
    png = js[js.index("async function saveProfilePng"):]
    png = png[:png.index("\n}\n")]
    assert "wrapCanvasText(m, cap[0], W - PAD.l - PAD.r)" in png
    assert "PAD.l + lastW + 24 + legendW > W - PAD.r" in png


def test_the_selected_row_has_a_small_profile():
    terrain, params = _real_terrain()
    st = AppState()
    w = Worker(st, fetch=lambda p, cb, cancel: terrain, key=_endpoints_key,
               calc=lambda t, p: _Result())
    w.step()
    shape = w.profile_for(st.version, 0)                  # 選んだ行の断面（版つき）
    assert shape is not None
    assert len(json.dumps(shape)) < 100_000


def test_the_profile_words_come_from_the_report():
    # 断面図の凡例と軸は帳票と同じ語（成果物の語を画面でも使う）
    from core import i18n
    lab = webserver.labels()
    for key in ("legend_terrain", "legend_vegetation", "legend_los", "legend_fresnel"):
        assert lab[key] == i18n.t(key)
    assert lab["dist_axis"] == i18n.t("graph_dist_axis")
    assert lab["alt_axis"] == i18n.t("graph_alt_axis")
    html = (pathlib.Path(webserver.STATIC_ROOT) / "index.html").read_text(encoding="utf-8")
    for key in ("legend_terrain", "legend_vegetation", "legend_los", "legend_fresnel"):
        assert f'data-label="{key}"' in html


def _css_vars(block: str) -> dict[str, str]:
    import re
    return {k: v.lower() for k, v in re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})\s*;", block)}


def test_the_verdict_colors_are_the_map_colors():
    # 判定の色は地図の PNG と同じ（ライト＝`STATUS_RGB`・ダーク＝この CSS が正典＝4 語とも別の色）。
    # 色は語に添えるだけ＝語ごとの規則が 4 語とも CSS にある（9d・色覚）。
    # 帳票（Pro）の色が同じ表を引くことは Pro 側の試験が見る（Link 1.0 ステージ11b）
    import re
    from report import map_graphics
    css = (pathlib.Path(webserver.STATIC_ROOT) / "style.css").read_text(encoding="utf-8")
    root = re.search(r"^:root\s*\{(.*?)\}", css, flags=re.S | re.M).group(1)
    dark = re.search(r'^:root\[data-theme="dark"\]\s*\{(.*?)\}', css,
                     flags=re.S | re.M).group(1)
    names = {"OK": "ok", "NG": "ng", "REVIEW": "review", "ERROR": "err"}
    light_vars, dark_vars = _css_vars(root), _css_vars(dark)
    for word, name in names.items():
        assert light_vars[name] == "#%02x%02x%02x" % map_graphics.STATUS_RGB[word], word
        assert name in dark_vars, word
        # 帯・表・件数の札は判定の色で塗る（I-264）＝字は地の色
        assert f'[data-word="{word}"] #band-word {{ background: var(--{name}); }}' in css, word
        assert f'.grid td.word[data-word="{word}"] {{ background: var(--{name}); }}' in css, word
        assert f'.chip[data-word="{word}"]:not([data-zero]) {{ background: var(--{name});' in css, word
    assert set(names) == set(map_graphics.STATUS_RGB)
    assert len({dark_vars[n] for n in names.values()}) == len(names), "ダークで 2 語が同じ色"


def test_the_page_carries_the_product_name_and_the_brand():
    # 窓の題は製品名・ロゴは brand.svg をそのまま描く・窓の絵は同じ SVG の `icon` から（I-238）
    from core import version
    root = pathlib.Path(webserver.STATIC_ROOT)
    html = (root / "index.html").read_text(encoding="utf-8")
    assert f"<title>{version.APP_NAME}</title>" in html
    assert '<img id="brand" src="brand.svg"' in html
    js = (root / "app.js").read_text(encoding="utf-8")
    assert 'fetch("brand.svg")' in js and 'getElementById("icon")' in js
    svg = (root / "brand.svg").read_text(encoding="utf-8")
    assert '<g id="icon"' in svg and "data-viewbox=" in svg


def test_the_script_has_no_japanese():
    # 字はサーバーの表から＝JS と HTML に日本語を直書きしない（注記は除く）
    import re
    root = pathlib.Path(webserver.STATIC_ROOT)
    for name, comment in (("app.js", r"//[^\n]*"), ("index.html", r"<!--.*?-->")):
        text = re.sub(comment, "", (root / name).read_text(encoding="utf-8"), flags=re.S)
        cjk = [ch for ch in text if "぀" <= ch <= "鿿"]
        assert cjk == [], name


def test_every_label_the_script_uses_is_served():
    # JS が引く `labels.X` はサーバーの表に全部ある（無いと画面に undefined が出る＝ボタンの字が消える）
    import re
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    used = set(re.findall(r"\blabels\.(\w+)", js))
    assert {"open_project", "save_project", "proj_filetype", "proj_saved"} <= used
    assert sorted(used - set(webserver.labels())) == []
    assert "{path}" in webserver.labels()["proj_saved"]       # JS が差し替える置き場


def test_closing_sends_the_unsent_inputs_before_bye():
    # B-416＝打ちかけ（300ms 待ち）と送りかけの表は、閉じるときに `keepalive` で送ってから
    # `/api/bye` を送る（閉じる直前の入力も次の起動へ持ち越す）
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    body = js[js.index("function sendUnsentOnLeave()"):]
    body = body[:body.index("\n}\n")]
    assert "pending" in body and "dirty" in body and "keepalive: true" in body
    assert '"/api/inputs"' in body and "headers: HEAD" in body
    handler = js[js.index('window.addEventListener("pagehide"'):]
    assert handler.index("sendUnsentOnLeave()") < handler.index("sendBeacon(")


def test_closing_keeps_each_send_inside_the_keepalive_limit():
    # B-417＝`keepalive` の本文は合わせて 64 KiB まで。欄を先に別の送りで出し（大きな表に巻き込まない）、
    # 入らない複数経路の表は直した行だけ（`batch_rows`）。B-418＝返事待ちの送りも載せる
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    body = js[js.index("function sendUnsentOnLeave()"):]
    body = body[:body.index("\n}\n")]
    assert "new Blob([text]).size" in body and "room" in body
    assert body.index("JSON.stringify({ changes })") < body.index("sheets: { [name]: sheets[name] }")
    assert "batchRowsBody()" in body
    assert "sentChanges" in body and "sheetsInFlight" in body
    room = js[js.index("const KEEPALIVE_ROOM"):].split("\n", 1)[0]
    assert "60 * 1024" in room                          # 64 KiB より小さい
    rows = js[js.index("function batchRowsBody()"):]
    rows = rows[:rows.index("\n}\n")]
    assert "b.length === rows.length" in rows and "batch_rows" in rows
    assert "batchInFlight.values()" in rows             # B-420＝返事待ちの写しとも比べる
    send = js[js.index("async function sendSheets()"):]
    send = send[:send.index("\n}\n")]
    assert send.index("batchInFlight.set(seq, sentBatch)") < send.index("await sendInputs")
    assert "batchInFlight.delete(seq)" in send
    pend = js[js.index("async function sendPending()"):]
    pend = pend[:pend.index("\n}\n")]
    assert pend.index("Object.assign(sentChanges, changes)") < pend.index("await sendInputs")
    recv = js[js.index("function receiveSheets(s)"):]
    assert recv.index("batchOnServer = rowsJson(s.batch)") < recv.index("JSON.stringify(s) ===")


_BATCH_ROWS_PROBE = r"""
const fs = require("fs");
const js = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const start = js.indexOf("function batchRowsBody()");
const src = js.slice(start, js.indexOf("\n}\n", start) + 3);
const rowsJson = (rows) => (rows || []).map((r) => JSON.stringify(r));
const probe = new Function("rowsJson", `let sheets = null, batchOnServer = null; const batchInFlight = new Map();
${src}
return (screen, server, flying) => {
  sheets = { batch: screen }; batchOnServer = server; batchInFlight.clear();
  flying.forEach((rows, i) => batchInFlight.set(i + 1, rows));
  const out = batchRowsBody();
  return out === null ? null : Object.keys(JSON.parse(out).batch_rows.rows).map(Number);
};`)(rowsJson);
const row = (i, v) => ({ id: `R${i}`, freq_mhz: String(v) });
const base = Array.from({ length: 600 }, (_, i) => row(i, 5));
const with10 = (v) => base.map((r, i) => (i === 10 ? row(10, v) : r));
const out = {
  // 指摘＝5→7 を送り中に 7→5 と戻した（サーバーは 7 かもしれない）
  reverted: probe(base, rowsJson(base), [rowsJson(with10(7))]),
  // 行を足した表を送っている間に、行 3 を直した（サーバーはまだ 600 行かもしれない）
  added: probe([...base.map((r, i) => (i === 3 ? row(3, 9) : r)), row(600, 5)], rowsJson(base),
               [rowsJson([...base, row(600, 5)])]),
  // 送り中が無い＝返事の来た写しとだけ比べる（B-417 のまま）
  plain: probe(with10(8), rowsJson(base), []),
  // 行の数がどの写しとも違えば送らない
  mismatch: probe([...base, row(600, 5)], rowsJson(base), []),
};
process.stdout.write(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境")
def test_closing_batch_rows_compare_with_every_copy_the_server_may_hold(tmp_path):
    # B-420＝閉じるときの行の差分は、返事の来た写しだけでなく返事待ちの写しとも比べる
    # （送り中に元の値へ戻した行・行を足して送っている間に直したセルを落とさない）
    probe = tmp_path / "probe.js"
    probe.write_text(_BATCH_ROWS_PROBE, encoding="utf-8")
    r = subprocess.run(["node", str(probe), str(pathlib.Path(webserver.STATIC_ROOT) / "app.js")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got == {"reverted": [10], "added": [3], "plain": [10], "mismatch": None}


_SHEET_CHAIN_PROBE = r"""
const fs = require("fs");
const js = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const start = js.indexOf("let sheetChain");
const tail = js.indexOf("async function sendSheets()", start);
const src = js.slice(start, js.indexOf("\n}\n", tail) + 3);
const run = new Function("rowsJson", `
let sheets = { batch: [{ id: "A", v: "5" }] }, batchOnServer = null, sheetTimer = null, inflight = 0, batchSeq = 0;
const dirty = new Set(), sheetsInFlight = {}, batchInFlight = new Map(), RETRY_MS = 2000;
const sent = [], replies = [];
const sendInputs = (body) => { sent.push(JSON.stringify(body.sheets.batch)); return new Promise((ok) => replies.push(ok)); };
const track = (p) => p;
${src}
return (async () => {
  dirty.add("batch"); sheets.batch[0].v = "7"; flushSheet();         // ① 5→7
  await new Promise((r) => setTimeout(r, 0));
  dirty.add("batch"); sheets.batch[0].v = "5"; const last = flushSheet();   // ② 7→5（①の返事の前）
  await new Promise((r) => setTimeout(r, 0));
  const whileFirst = sent.length;                                    // ①の返事の前に②は出ていない
  const busy = inflight;
  replies[0]("ok");
  await new Promise((r) => setTimeout(r, 0));
  replies[1] && replies[1]("ok");
  await last;
  const timerLeft = sheetTimer !== null;                             // 全部届いた後に送り直しが残らない（B-422）
  if (sheetTimer) clearTimeout(sheetTimer);
  return { whileFirst, busy, sent, after: inflight, server: batchOnServer, timerLeft, dirty: dirty.size };
})();`);
run((rows) => (rows || []).map((r) => JSON.stringify(r))).then((out) => process.stdout.write(JSON.stringify(out)));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境")
def test_sheet_sends_go_one_at_a_time(tmp_path):
    # B-421＝サーバーは並列に受けるので、表の送りを重ねると反映の順が入れ替わりうる＝1 本ずつ送り、
    # 並んだ送りは前の返事の後に「その時の写し」を送る。並んで待つ間も送りかけ（ポーリングで戻さない）
    probe = tmp_path / "probe.js"
    probe.write_text(_SHEET_CHAIN_PROBE, encoding="utf-8")
    r = subprocess.run(["node", str(probe), str(pathlib.Path(webserver.STATIC_ROOT) / "app.js")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got["whileFirst"] == 1 and got["busy"] == 2
    assert got["sent"] == ['[{"id":"A","v":"7"}]', '[{"id":"A","v":"5"}]']
    assert got["after"] == 0 and got["server"] == ['{"id":"A","v":"5"}']
    # B-422＝①の終わり際に（②が引き取る前の）送りかけを見て掛けた送り直しが、②が届いた後まで残ると
    # `flushAll()` が「未送信」と見て保存を止める
    assert got["timerLeft"] is False and got["dirty"] == 0


_INPUT_CHAIN_PROBE = r"""
const fs = require("fs");
const js = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const cut = (head, tail) => { const s = js.indexOf(head); const t = js.indexOf(tail, s); return js.slice(s, js.indexOf("\n}\n", t) + 3); };
const fields = cut("let inputChain", "async function sendPending()");
const wsSrc = cut("let wsChain", "function sendWorkspace()");
const run = new Function(`
let timer = null, workspace = "batch", wsPending = 0;
const pending = {}, sentChanges = {}, RETRY_MS = 2000, sent = [], replies = [];
const sendInputs = (body) => { sent.push(JSON.stringify(body)); return new Promise((ok) => replies.push(ok)); };
const track = (p) => p;
const tick = () => new Promise((r) => setTimeout(r, 0));
${fields}
${wsSrc}
return (async () => {
  pending.h_tx = "7"; flush(); await tick();                         // ① 5→7
  pending.h_tx = "5"; const last = flush(); await tick();            // ② 7→5（①の返事の前）
  const fieldsWhileFirst = sent.length;
  replies[0]("ok"); await tick(); await tick();
  replies[1] && replies[1]("ok"); await last;
  workspace = "scenario"; sendWorkspace(); await tick();             // A→B
  workspace = "batch"; sendWorkspace(); await tick();                // B→A（前の返事の前）
  const wsWhileFirst = sent.length - 2;
  replies[2]("ok"); await tick(); await tick();
  replies[3] && replies[3]("ok"); await tick(); await tick();
  return { fieldsWhileFirst, wsWhileFirst, sent, timerLeft: timer !== null, wsPending };
})();`);
run().then((out) => process.stdout.write(JSON.stringify(out)));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境")
def test_field_and_workspace_sends_go_one_at_a_time(tmp_path):
    # B-423＝欄（5→7→5）と面の切り替え（A→B→A）を重ねて送っても、前の返事の後に次を送り、
    # 最後に届くのは今の値・今の面（表の送り〔B-421〕と同じ 1 本ずつ）
    probe = tmp_path / "probe.js"
    probe.write_text(_INPUT_CHAIN_PROBE, encoding="utf-8")
    r = subprocess.run(["node", str(probe), str(pathlib.Path(webserver.STATIC_ROOT) / "app.js")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got["fieldsWhileFirst"] == 1 and got["wsWhileFirst"] == 1
    assert got["sent"] == ['{"changes":{"h_tx":"7"}}', '{"changes":{"h_tx":"5"}}',
                           '{"workspace":"scenario"}', '{"workspace":"batch"}']
    assert got["timerLeft"] is False and got["wsPending"] == 0


def test_saving_waits_for_inputs_already_on_their_way():
    # B-410＝保存の前の送り切りは、送っている最中の送り（左の列・面の表・面の切り替え）も待ち、
    # 届かなかったものが残れば保存へ進まない（呼び手の全部が結果を見る）
    import re
    from core import i18n
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    for head in ("function flush() {", "function flushSheet() {"):   # 並んだ送り（B-421・B-423）も含めて待つ
        part = js[js.index(head):]
        assert "return track(p);" in part[:part.index("\n}\n")]
    ws = js[js.index("function sendWorkspace() {"):]
    assert "track(p)" in ws[:ws.index("\n}\n")]
    body = re.search(r"async function flushAll\(\) \{(.*?)\n\}", js, flags=re.S).group(1)
    assert "while (sending.size) await Promise.allSettled([...sending]);" in body
    assert "wsPending" in body and "return false;" in body
    calls = re.findall(r"[^\n]*flushAll\(\)[^\n]*", js.replace(body, ""))
    calls = [c for c in calls if "async function flushAll" not in c]
    assert len(calls) == 4 and all(c.strip().startswith("if (!(await flushAll())) return") for c in calls), calls
    assert webserver.labels()["save_unsent"] == i18n.t("webui_save_unsent")


def test_the_map_places_points_on_every_workspace():
    # 地図から地点を置く＝左クリックと右クリックの両方を受け、4 つの面それぞれに置き先がある。
    # メニューの TX／RX は旧画面の右クリックの語
    import re
    from core import i18n
    from webui import sheets
    lab = webserver.labels()
    assert lab["place_tx"] == i18n.t("map_menu_place_tx")
    assert lab["place_rx"] == i18n.t("map_menu_place_rx")
    assert lab["map_new_row"] == i18n.t("webui_map_new_row")
    assert "{n}" in lab["map_point_limit"]                     # JS が上限の数を差す置き場
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    assert 'map.on("click contextmenu", onMapClick)' in js
    found = re.search(r"function onMapClick\(e\) \{(.*?)\n\}", js, flags=re.S)
    assert found, "onMapClick が見つからない"
    handled = set(re.findall(r'workspace === "(\w+)"', found.group(1)))
    assert handled == set(sheets.WORKSPACES)


def test_a_batch_row_goes_to_the_scenario_base_with_its_ends_and_heights_only():
    # 複数経路の選んだ行を条件探索で調べる（I-270・経営者「端点と高さだけ渡す」）＝写すのはベース行の
    # 鍵（`sheets.ENDPOINT_KEYS`）だけ。行だけの上書きは全部名前があり、知らせの 1 文に差す
    import re

    from core.batch_csv_schema import CSV_COLUMNS
    from webui import sheets
    lab = webserver.labels()
    assert "{name}" in lab["to_scenario_done"] and "{rest}" in lab["to_scenario_done"]
    assert "{cols}" in lab["to_scenario_rest"]
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    found = re.search(r"function rowToScenario\(at\) \{(.*?)\n\}", js, flags=re.S)
    assert found, "rowToScenario が見つからない"
    assert 'moveToScenario(batchRowEnds(at), "to_scenario_done");' in found.group(1)
    ends = re.search(r"function batchRowEnds\(at\) \{(.*?)\n\}", js, flags=re.S).group(1)
    move = re.search(r"function moveToScenario\(ends, noteKey, extra\) \{(.*?)\n\}", js, flags=re.S).group(1)
    assert "spec.base_ends.forEach" in ends and "setWorkspace(\"scenario\");\n  sendWorkspace();" in move
    overrides = re.search(r"const ROW_OVERRIDES = \[(.*?)\];", js).group(1)
    keys = re.findall(r'"(\w+)"', overrides)
    assert set(keys) == set(webserver.sheet_spec()["row_overrides"]) and set(keys) <= set(CSV_COLUMNS)
    assert not set(keys) & set(sheets.ENDPOINT_KEYS)
    # 選んだ行が無ければ押せない（末尾の行へ落とさない）
    assert "targetButton(labels.to_scenario, () => (selected !== null" in js


def test_batch_lines_carry_names_and_small_ends_without_burying_the_map():
    # 複数経路の各線に経路名の札（B-397）と、選んでいない行の端に小さい T・R（I-271）。
    # 札は重なったら隠す（選んだ行の札が先）・寄せたら数え直す
    import re
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    found = re.search(r"function drawSheetLines\(complete\) \{(.*?)\n\}", js, flags=re.S)
    assert found, "drawSheetLines が見つからない"
    body = found.group(1)
    assert re.search(r'if \(workspace === "batch"\) \{\s*if \(it\.label\) addPathName\(line, it, word\);\s*'
                     r'if \(i !== selected\) addEndMarks\(it, i\);', body)
    assert body.rstrip().endswith("declutterNames();")
    assert 'map.on("zoomend", declutterNames)' in js
    assert "layer.item === selected ? -1 : layer.item" in js       # 選んだ行の札を先に残す
    assert "escapeHtml(it.label)" in js                            # 経路 ID は利用者の字
    css = (pathlib.Path(webserver.STATIC_ROOT) / "style.css").read_text(encoding="utf-8")
    assert ".pin.mini.rx" in css and ".leaflet-tooltip.path-label.hidden" in css


def test_path_names_do_not_measure_themselves_while_drawing():
    # 400 行の表で送りと保存の返事が約 4 秒遅れた（I-276）＝待っていたのは画面の主スレッドで、描き直しの約 9 割が
    # 線のツールチップの札（置くたびに `offsetWidth` を読む）だった。不変条件＝札を置くときに寸法を読まない
    # （中点の印＋CSS で中央へ寄せる）・間引きは全部読んでから全部書く（読みと書きを混ぜない）
    import re
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    add = re.search(r"function addPathName\(line, it, word\) \{(.*?)\n\}", js, flags=re.S).group(1)
    assert "bindTooltip" not in add and "getElement" not in add and "verdictColor" not in add
    assert "L.divIcon(" in add and 'className: "path-name", iconSize: null' in add
    assert 'data-word="${escapeHtml(word || "")}"' in add
    assert "name.item = line.item;" in add and "name.isName = true;" in add
    assert "bindTooltip" not in js                                 # 地図のどこにも常時表示の札を戻さない
    dec = re.search(r"function declutterNames\(\) \{(.*?)\n\}", js, flags=re.S).group(1)
    loops = re.findall(r"\.forEach\(", dec)
    assert len(loops) >= 3                                         # 外す・読む（map）・判定・書く
    assert dec.index('classList.remove("hidden")') < dec.index("getBoundingClientRect") \
        < dec.index('classList.add("hidden")')
    reads = re.search(r"const rects = tips\.map\(\(\[, elm\]\) => elm\.getBoundingClientRect\(\)\);", dec)
    assert reads, "札の寸法はまとめて読む"
    css = (pathlib.Path(webserver.STATIC_ROOT) / "style.css").read_text(encoding="utf-8")
    assert ".path-name .path-label { transform: translate(-50%, -50%); }" in css
    for word, var in (("OK", "--ok"), ("NG", "--ng"), ("REVIEW", "--review"), ("ERROR", "--err")):
        rule = f'.leaflet-tooltip.path-label[data-word="{word}"] {{ border-color: var({var}); }}'
        assert rule in css
        assert css.index(rule) > css.index(".leaflet-tooltip.path-label {")   # 枠の規則より後（同じ強さ）


def test_any_relay_point_can_be_picked_and_removed():
    # 点の表の行を押すか欄に入ると、その点を選ぶ（B-399）。選んだ点は描き直しの外に持つ＝消すと詰めてきた点が
    # 次の対象になり、点を足しても選びが残る。面を替えたら選びを捨てる
    import re
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    assert re.search(r"^let focusPoint = null;", js, flags=re.M)
    found = re.search(r"function renderMultihop\(tools, body\) \{(.*?)\n\}", js, flags=re.S)
    assert found, "renderMultihop が見つからない"
    body = found.group(1)
    assert "let focusPoint" not in body                        # 描き直しで null に戻さない
    assert 'tr.addEventListener("click", pick);' in body and 'tr.addEventListener("focusin", pick);' in body
    assert 'setAttribute("aria-selected", String(k === focusPoint))' in body
    assert "const at = isRelay(focusPoint) ? focusPoint : pts.length - 2;" in body
    ws = re.search(r"function setWorkspace\(key\) \{(.*?)\n\}", js, flags=re.S).group(1)
    assert "focusPoint = null;" in ws
    # 点の表は全部が欄＝選んだ行は欄の地も塗る（`#sheet input` の地より重い規則で）
    assert 'ptable.classList.add("points");' in body
    css = (pathlib.Path(webserver.STATIC_ROOT) / "style.css").read_text(encoding="utf-8")
    assert '#sheet .grid.points tbody tr[aria-selected="true"] input' in css


def test_the_script_finds_the_input_not_its_label():
    # 左の列は `label` と中の欄の両方に同じ `data-key` がある＝`[data-key=…]` だけで探すと先に `label` が
    # 当たり、ドラッグ中の座標や地図から置いた座標が見える欄へ入らない（2026-11-10 の地図の不具合）
    import re
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    code = re.sub(r"//[^\n]*", "", js)
    bare = re.findall(r"""querySelector(?:All)?\(\s*[`'"]\[data-key""", code)
    assert bare == []


# ============================================================
# HTTP
# ============================================================
@pytest.fixture
def web():
    st = AppState()
    w = Worker(st, fetch=lambda p, cb, cancel: "terrain", key=_endpoints_key,
               calc=lambda t, p: _Result(), profile=_no_profile)
    opened = []                                          # 本物のフォルダを開かない
    srv = webserver.WebServer(w, tile=lambda s, z, x, y: ("absent", None), opener=opened.append)
    srv.opened = opened
    th = threading.Thread(target=srv.httpd.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.httpd.shutdown()
    srv.httpd.server_close()


def _request(srv, method, path, *, host=None, token=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    headers = {"Host": host or f"127.0.0.1:{srv.port}"}
    if token:
        headers["X-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    out = (resp.status, resp.read())
    conn.close()
    return out


def test_a_foreign_host_is_forbidden(web):
    assert _request(web, "GET", "/", host="evil.example:80")[0] == 403
    assert _request(web, "GET", "/api/state", host="localhost", token=web.token)[0] == 403


def test_the_api_needs_the_token(web):
    assert _request(web, "GET", "/api/state")[0] == 403
    assert _request(web, "GET", "/api/state", token="wrong")[0] == 403
    assert _request(web, "POST", "/api/inputs", body={"changes": {}})[0] == 403


def test_a_denied_post_is_answered_before_the_close(web):
    """断る口も本文を読み切ってから閉じる（B-411）。受け口に本文が残ったまま閉じると、Windows は
    リセットを送り、送り手が 403 を読む前に `WinError 10053/10054` で切られる。"""
    data = b" " * (900 * 1024)                           # 上限 1 MiB の内＝送り終える前に断られる大きさ
    for _ in range(5):
        conn = http.client.HTTPConnection("127.0.0.1", web.port, timeout=10)
        conn.request("POST", "/api/inputs", body=data,
                     headers={"Host": f"127.0.0.1:{web.port}", "Content-Type": "application/json"})
        time.sleep(0.05)                                 # 断った側が閉じてから応答を読む
        resp = conn.getresponse()
        assert resp.status == 403
        resp.read()
        conn.close()


def test_an_unread_body_is_not_taken_for_the_next_request(web):
    """本文を使わない口でも読み捨てる＝同じ接続の次の要求が本文の残りと取り違えられない（B-411 のクラス）。
    `/api/bye` も同じ口を通るが、呼ぶと 2 秒後にサーバーが終わるのでここでは知らないパスで確かめる。"""
    conn = http.client.HTTPConnection("127.0.0.1", web.port, timeout=10)
    headers = {"Host": f"127.0.0.1:{web.port}", "X-Token": web.token,
               "Content-Type": "application/json"}
    conn.request("POST", "/api/nope", body=b'{"x": 1}', headers=headers)
    resp = conn.getresponse()
    resp.read()
    assert resp.status == 404
    conn.request("GET", "/api/state?after=0", headers=headers)   # 0＝待たずに今の状態
    resp = conn.getresponse()
    assert resp.status == 200
    resp.read()
    conn.close()


def test_the_first_state_carries_the_labels(web):
    code, body = _request(web, "GET", "/api/state?after=0", token=web.token)
    snap = json.loads(body)
    assert code == 200
    assert snap["labels"]["computing"]
    assert snap["form"] and snap["breakdown"] and snap["distances"]
    assert snap["headline"]["kind"] in ("computing", "sheet")
    assert snap["workspace"] == "batch" and len(snap["sheets"]["batch"]) == 1   # 起動は既定の 1 行


def test_inputs_reject_unknown_keys(web):
    code, _ = _request(web, "POST", "/api/inputs", token=web.token,
                       body={"changes": {"proxy_url": "http://x"}})
    assert code == 400
    code, body = _request(web, "POST", "/api/inputs", token=web.token,
                          body={"changes": {"h_tx": "35.0"}})
    assert code == 200 and json.loads(body)["version"] == web.worker.state.version


def test_static_files_are_served_and_cannot_escape(web):
    assert _request(web, "GET", "/")[0] == 200
    assert _request(web, "GET", "/app.js")[0] == 200
    assert _request(web, "GET", "/../server.py")[0] == 404
    assert webserver.resolve_static("/../server.py") is None
    assert webserver.resolve_static("/..%2Fserver.py") is None
    assert webserver.resolve_static("/index.html") is not None


def test_window_title_follows_the_product_name(web, monkeypatch):
    """窓の題（`<title>`）は `version.APP_NAME`＝Pro は `set_app_name` で替える（11c）。"""
    from core import version

    assert "<title>RadioSim Link</title>" in _request(web, "GET", "/")[1].decode("utf-8")
    monkeypatch.setattr(version, "APP_NAME", version.APP_NAME)
    monkeypatch.setattr(version, "APP_FULL", version.APP_FULL)
    version.set_app_name("RadioSim Link Pro")
    assert version.APP_FULL == f"RadioSim Link Pro {version.APP_VERSION}"
    page = _request(web, "GET", "/")[1].decode("utf-8")
    assert page.count("<title>RadioSim Link Pro</title>") == 1
    assert "<title>RadioSim Link</title>" not in page


@pytest.mark.parametrize("lang", ["ja", "en"])
def test_page_names_its_language(web, lang):
    """B-401＝`<html lang>` が画面の言語＝無いと Edge が字から推して翻訳の吹き出しを出す。"""
    from core import i18n
    before = i18n.current_lang()
    i18n.set_lang(lang)
    try:
        page = _request(web, "GET", "/")[1].decode("utf-8")
    finally:
        i18n.set_lang(before)
    assert page.count("<html") == 1
    assert f'<html lang="{lang}" translate="no">' in page


def test_page_asks_not_to_be_translated(web):
    """B-402＝`lang` だけでは Edge が字の中身から推して吹き出しを出す＝訳さない印を 2 つとも付ける。"""
    page = _request(web, "GET", "/")[1].decode("utf-8")
    assert 'translate="no"' in page
    assert '<meta name="google" content="notranslate">' in page


def test_an_absent_tile_is_a_404(web):
    assert _request(web, "GET", "/tile/pale/5/28/12.png")[0] == 404
    assert _request(web, "GET", "/tile/../5/28/12.png")[0] in (403, 404)


def test_leaving_the_page_quits_unless_a_page_comes_back(monkeypatch):
    quit_called = threading.Event()
    st = AppState()
    srv = webserver.WebServer(Worker(st), on_quit=quit_called.set)
    monkeypatch.setattr(webserver, "_LEAVE_GRACE_S", 0.05)
    try:
        srv.page_left()
        srv.page_seen()                                  # 読み直し＝次のページが来た
        assert not quit_called.wait(0.3)
    finally:
        srv.httpd.server_close()


def test_a_mismatched_interpreter_is_told_but_does_not_stop(monkeypatch, capsys):
    # I-256 の④＝開発機で別の Python から起こしたら、ログと標準エラーへ言うだけ（止めない）
    import logging

    import webui.__main__ as m
    from core import runtime_env

    logger = logging.getLogger("radiosim.test_mismatch")
    monkeypatch.setattr(runtime_env, "interpreter_mismatch", lambda: None)
    assert m._warn_if_not_the_declared_interpreter(logger) is False
    assert capsys.readouterr().err == ""
    monkeypatch.setattr(runtime_env, "interpreter_mismatch", lambda: ("C:/a/python.exe", "C:/b/python.exe"))
    assert m._warn_if_not_the_declared_interpreter(logger) is True
    err = capsys.readouterr().err
    assert "C:/a/python.exe" in err and "C:/b/python.exe" in err and "-m webui" in err


def test_the_installer_language_decides_the_first_start(monkeypatch, tmp_path):
    # B-406＝ウィザードで選んだ言語（install_lang.txt）で初回起動が出る。直す前は入口が
    # cfg["lang"] を直に読み、設定ファイルの無い初回は既定の英語で出ていた
    import functools

    import webui.__main__ as m
    from core import config

    seed = tmp_path / "install_lang.txt"
    seed.write_text("japanese", encoding="utf-8")
    conf = tmp_path / "radiosim_conf.json"
    monkeypatch.setattr(config, "INSTALL_LANG_FILE", str(seed))
    monkeypatch.setattr(config, "_os_ui_lang", lambda: "en")       # OS は英語＝種だけが日本語
    monkeypatch.setattr(config, "startup_lang", functools.partial(config.startup_lang, path=str(conf)))
    cfg = config.load_config(str(conf))
    assert cfg["lang"] == "en"
    assert m._startup_lang(cfg) == "ja"
    # 保存の土台（サーバーの app_cfg）にも入る＝別の設定を保存しても英語へ戻らない
    assert cfg["lang"] == "ja"
    assert config.load_config(str(conf))["lang"] == "ja"


_STARTUP_PATH = """
import sys
import webui.__main__ as m
m._prepare_network()
from core import dem
from webui import edge, notices, server, state, worker
print(" ".join(k for k in ("truststore", "urllib3", "requests") if k in sys.modules))
"""


def test_the_startup_path_does_not_load_the_network_parts():
    # I-232＝truststore・urllib3・requests は初めての通信まで読まない（約 0.13 秒）。
    # requests の遅延は 3.15 の `__lazy_modules__`（core/dem.py）＝それより前は先に読む
    root = pathlib.Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root)}
    out = subprocess.run([sys.executable, "-c", _STARTUP_PATH], env=env, cwd=root,
                         capture_output=True, text=True, timeout=60, check=True).stdout.split()
    expected = [] if sys.version_info >= (3, 15) else ["requests"]
    assert out == expected


# ---- 「設定」の枠と知らせの帯（I-257・I-256） ---------------------------------
@pytest.fixture
def saved(monkeypatch):
    """設定の保存を偽物にする（本物の設定ファイルへ書かない）＋言語を元へ戻す。"""
    from core import config as cfg_mod
    from core import i18n
    calls = {"save": [], "seed": 0}
    monkeypatch.setattr(cfg_mod, "save_app", lambda values: calls["save"].append(dict(values)) or True)
    monkeypatch.setattr(cfg_mod, "consume_lang_seed", lambda: calls.__setitem__("seed", calls["seed"] + 1))
    old = i18n.current_lang()
    yield calls
    i18n.set_lang(old)


def test_the_first_state_carries_the_settings(web):
    web.app_cfg.update({"lang": "en", "theme": "dark", "update_check_prerelease": "off"})
    status, raw = _request(web, "GET", "/api/state?after=0", token=web.token)
    assert status == 200
    got = json.loads(raw)["settings"]
    assert got["values"]["theme"] == "dark"
    assert got["values"]["update_check_prerelease"] is False
    assert got["values"]["update_check_auto"] is False
    assert ["en", "English"] in got["choices"]["lang"]
    assert [v for v, _ in got["choices"]["theme"]] == ["system", "light", "dark"]
    assert [v for v, _ in got["choices"]["coord_format"]] == ["dd", "dms"]
    assert got["values"]["coord_format"] == "dd"


def test_a_setting_round_trips_and_is_saved(web, saved):
    status, raw = _request(web, "POST", "/api/settings", token=web.token,
                           body={"key": "theme", "value": "light"})
    assert status == 200
    body = json.loads(raw)
    assert body["reload"] is False and body["settings"]["values"]["theme"] == "light"
    assert web.app_cfg["theme"] == "light" and saved["save"][-1]["theme"] == "light"
    status, raw = _request(web, "POST", "/api/settings", token=web.token,
                           body={"key": "update_check_auto", "value": True})
    assert status == 200 and web.app_cfg["update_check_auto"] == "on"


def test_the_done_notice_setting_is_on_by_default_and_can_be_turned_off(web, saved):
    # I-236＝長い処理の終わりの通知は既定で入（許可は画面が起動ごとに 1 回だけ聞く）。断ったら画面が
    # 切を送る＝設定に覚えて以後は聞かない。☰ の「表示」の ✓ も同じ鍵
    from core import config as cfg_mod
    assert cfg_mod.DEFAULT_CONFIG["notify_done"] == "on"
    assert "notify_done" in cfg_mod.APP_KEYS and "notify_done" not in cfg_mod.SIM_KEYS
    web.app_cfg.pop("notify_done", None)
    status, raw = _request(web, "GET", "/api/state?after=0", token=web.token)
    assert json.loads(raw)["settings"]["values"]["notify_done"] is True
    status, raw = _request(web, "POST", "/api/settings", token=web.token,
                           body={"key": "notify_done", "value": False})
    assert status == 200 and web.app_cfg["notify_done"] == "off"
    assert json.loads(raw)["settings"]["values"]["notify_done"] is False
    assert saved["save"][-1]["notify_done"] == "off"


def test_panes_are_user_settings_on_by_default_and_map_and_table_cannot_both_go(web, saved):
    # I-281＝ペインの表示は利用者の設定（全部の面で共通・`.rsproj` に入れない）。既定は全部入。
    # 地図と表の両方を切ると操作の口が残らない＝2 つ目はサーバーが断り、設定は変えない
    from core import config as cfg_mod
    from core import i18n
    from webui import settings as settings_mod
    for key in settings_mod.PANES:
        assert cfg_mod.DEFAULT_CONFIG[key] == "on" and key in cfg_mod.APP_KEYS
        web.app_cfg.pop(key, None)
    status, raw = _request(web, "GET", "/api/state?after=0", token=web.token)
    st = json.loads(raw)["settings"]
    assert all(st["values"][k] is True for k in settings_mod.PANES)
    assert all(st["labels"][k] for k in (*settings_mod.PANES, "pane_need_one"))
    status, raw = _request(web, "POST", "/api/settings", token=web.token, body={"key": "pane_map", "value": False})
    assert status == 200 and web.app_cfg["pane_map"] == "off"
    status, raw = _request(web, "POST", "/api/settings", token=web.token, body={"key": "pane_sheet", "value": False})
    assert status == 400 and web.app_cfg.get("pane_sheet", "on") == "on"
    assert json.loads(raw)["error"] == i18n.t("webui_pane_need_one")
    # 左の列と右下の図は地図・表と独立に切れる
    for key in ("pane_inputs", "pane_figure"):
        status, raw = _request(web, "POST", "/api/settings", token=web.token, body={"key": key, "value": False})
        assert status == 200 and json.loads(raw)["settings"]["values"][key] is False
    assert saved["save"][-1]["pane_figure"] == "off"


def test_the_screen_hides_panes_by_body_attributes_and_keeps_the_menu_button():
    # I-281＝隠すのは CSS（body の data 属性）。判定の帯（#band）は隠す規則に出てこない。
    # 左の列を畳んでも ☰（#menubar）は残す
    css = (pathlib.Path(webserver.STATIC_ROOT) / "style.css").read_text(encoding="utf-8")
    rules = [line for line in css.splitlines() if line.startswith("body[data-pane-")]
    assert rules and not any("#band" in line for line in rules)
    assert any(':not(#menubar)' in line for line in rules)
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    assert "applyPanes(st.values)" in js and "applyPanes(body.settings.values)" in js


def test_the_scenario_figure_is_a_margin_chart_by_default_and_saves_only_the_profile():
    # I-280＝条件探索の右下は既定でグラフ（振った値とマージン）・切り替えで断面図。切り替えは
    # 条件探索だけに出す。保存の PNG はグラフの形でも断面図（グラフの PNG は作らない＝設計の ⛔）
    import re
    root = pathlib.Path(webserver.STATIC_ROOT)
    js = (root / "app.js").read_text(encoding="utf-8")
    assert 'let figureMode = "chart";' in js
    assert 'const chartShown = () => workspace === "scenario" && figureMode === "chart" && !figureForced;' in js
    draw = js[js.index("function drawProfile"):]
    assert draw[:draw.index("\n}\n")].index("if (chartShown()) { drawChart(); return; }") < 400
    png = js[js.index("async function saveProfilePng"):]
    png = png[:png.index("\n}\n")]
    on, off = png.index("figureForced = true;"), png.index("figureForced = false;")
    assert on < png.index("g.drawImage(src, 0, head);") < off
    # 色だけで区別しない＝判定ごとに点の形（NG ×・REVIEW 菱形・ほか丸）
    mark = re.search(r"function drawMark\(.*?\n\}", js, flags=re.S).group(0)
    assert 'word === "NG"' in mark and 'word === "REVIEW"' in mark and "g.arc(" in mark
    # グラフは新しい計算をしない＝件の margin・worst・best を描くだけ（掃引の値は見出しの values）
    chart = re.search(r"function drawChart\(\) \{.*?\n\}", js, flags=re.S).group(0)
    for name in ("it.margin", "it.worst", "it.best"):
        assert name in chart
    hook = js[js.index("function hookProfile"):js.index("hookProfile();")]
    assert "if (slot) selectRow(slot[2]);" in hook             # 点か棒を押すと表の行を選ぶ
    assert 'sheetMeta = { mode: h.mode, axis: h.axis, values: h.values || [] };' in js
    css = (root / "style.css").read_text(encoding="utf-8")
    assert "#figure-pick { display: none;" in css
    assert 'body[data-ws="scenario"] #figure-pick, body[data-cases="1"] #figure-pick { display: flex; }' in css
    assert 'body:not([data-ws="scenario"]) #figure-pick [data-fig="chart"]' in css   # グラフは条件探索だけ
    html = (root / "index.html").read_text(encoding="utf-8")
    for key in ("fig_chart", "fig_profile", "chart_band"):
        assert f'data-label="{key}"' in html
    assert 'data-aria="fig_pick"' in html and '<p id="chart-note"></p>' in html
    lab = webserver.labels()
    for key in ("fig_pick", "fig_chart", "fig_profile", "chart_band", "chart_wait", "chart_alt_sweep",
                "chart_alt_compare", "chart_note_sweep", "chart_note_compare"):
        assert lab[key], key
    # 図の下の 1 文は固定した前提を名乗る（I-283 の 🔑＝1 軸で裏返らないことを REVIEW の否定に見せない）
    assert "{axis}" in lab["chart_note_sweep"] and "REVIEW" in lab["chart_note_sweep"]


def test_a_review_row_shows_its_assumption_cases_and_sends_only_from_batch_and_multihop():
    # I-283＝REVIEW の行の右下に「前提の内訳」（3 つの面とも）。内訳は断面と一緒に取り・一緒に消す。
    # 送る口は複数経路と中継の区間だけ（条件探索の中では出さない）。送った先の知らせは固定した前提を名乗る
    import re
    root = pathlib.Path(webserver.STATIC_ROOT)
    js = (root / "app.js").read_text(encoding="utf-8")
    assert 'const casesShown = () => figureMode === "cases" && !figureForced;' in js
    draw = js[js.index("function drawProfile"):]
    draw = draw[:draw.index("\n}\n")]
    assert draw.index("if (casesShown()) { drawCases(); return; }") < draw.index("if (chartShown())")
    fetch = re.search(r"async function fetchRowProfile\(h\) \{.*?\n\}", js, flags=re.S).group(0)
    assert "rowCases = got.cases || null;" in fetch
    for name in ("function selectRow", "function setWorkspace"):
        body = js[js.index(name):]
        body = body[:body.index("\n}\n")]
        assert "rowCases = null;" in body, name
    cases = re.search(r"function drawCases\(\) \{.*?\n\}", js, flags=re.S).group(0)
    assert 'workspace !== "scenario"' in cases                  # 条件探索の中では送る口を出さない
    assert "c.fixed" in cases and "labels.cases_summary" in cases
    send = re.search(r"function casesToScenario\(kind\) \{.*?\n\}", js, flags=re.S).group(0)
    assert 'dirty.add("scenario");' in send and "flushSheet();" in send
    assert 'moveToScenario(ends, "cases_sent", { what });' in send
    hop = re.search(r"function hopEnds\(i\) \{.*?\n\}", js, flags=re.S).group(0)
    assert "mh.waypoints[i + 1]" in hop                          # 区間 i＝点 i → 点 i+1（鎖）
    # PNG を作る間は断面の形（内訳の形では canvas が隠れて幅 0）
    assert 'if (figureForced) document.getElementById("profile").dataset.fig = "profile";' in draw
    css = (root / "style.css").read_text(encoding="utf-8")
    assert 'body:not([data-cases="1"]) #figure-pick [data-fig="cases"]' in css
    assert '#profile[data-fig="cases"] #cases { display: block; }' in css
    html = (root / "index.html").read_text(encoding="utf-8")
    assert 'data-fig="cases" data-label="fig_cases"' in html and '<div id="cases"></div>' in html
    lab = webserver.labels()
    for key in ("fig_cases", "cases_moved", "cases_base", "cases_summary", "cases_wait", "cases_send_sweep",
                "cases_send_compare", "cases_sent", "axis_env_type", "axis_diff_method", "list_sep", "margin",
                "col_verdict", "to_scenario_rest"):
        assert lab[key], key
    assert "{n}" in lab["cases_summary"] and "{list}" in lab["cases_send_compare"]
    for key in ("{name}", "{what}", "{rest}", "REVIEW"):
        assert key in lab["cases_sent"], key


def test_long_tasks_tell_their_end_only_from_the_background():
    # I-236 のクラス点検＝終わりのある長い処理は 2 種類（表の計算・地図のキャッシュの取得）。どちらも
    # 同じ口 `tellDone` で知らせ、口は画面が前にあれば何もしない。表の計算は 10 秒以上のときだけ
    import re
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    calls = re.findall(r"^\s*tellDone\(", js, flags=re.M)
    assert len(calls) == 2
    body = re.search(r"function tellDone\([^)]*\) \{(.*?)\n\}", js, flags=re.S).group(1)
    assert body.lstrip().startswith("if (!document.hidden) return;")
    assert "const LONG_MS = 10000;" in js
    assert "watchSheetTask(s.headline);" in js
    sheet = re.search(r"function watchSheetTask\(h\) \{(.*?)\n\}", js, flags=re.S).group(1)
    assert "if (took < LONG_MS) return;" in sheet
    lab = webserver.labels()
    for key in ("title_done", "title_failed", "notify_sheet_done", "notify_sheet_failed",
                "notify_cache_done", "notify_cache_failed"):
        assert lab[key], key


@pytest.mark.parametrize("body", [
    {"key": "coord_format", "value": "dm"},
    {"key": "calc_profile", "value": "v1"},            # 画面からは変えない鍵
    {"key": "theme", "value": "neon"},
    {"key": "lang", "value": "xx"},
    {"key": "update_check_auto", "value": "on"},       # 真偽で送る
    {"key": "proxy_url", "value": "http://a\nb"},
    {"value": "dark"},
])
def test_a_bad_setting_is_refused_and_not_saved(web, saved, body):
    status, _ = _request(web, "POST", "/api/settings", token=web.token, body=body)
    assert status == 400
    assert saved["save"] == []


def test_changing_the_language_asks_for_a_reload(web, saved):
    status, raw = _request(web, "POST", "/api/settings", token=web.token,
                           body={"key": "lang", "value": "ja"})
    assert status == 200 and json.loads(raw)["reload"] is True
    assert saved["seed"] == 1                          # 保存が通ったら種を消費済みに（B-299）
    from core import i18n
    assert i18n.current_lang() == "ja"


def test_changing_the_proxy_reaches_the_terrain_fetch(web, saved, monkeypatch):
    from core import dem
    from core import simulation as sim
    seen = []
    monkeypatch.setattr(dem, "set_proxy", lambda url: seen.append(("proxy", url)))
    monkeypatch.setattr(sim, "clear_terrain_cache", lambda: seen.append(("clear",)))
    status, _ = _request(web, "POST", "/api/settings", token=web.token,
                         body={"key": "proxy_url", "value": "  http://proxy:8080  "})
    assert status == 200
    assert seen == [("proxy", "http://proxy:8080"), ("clear",)]
    assert web.app_cfg["proxy_url"] == "http://proxy:8080"


def test_notices_ride_on_the_long_poll():
    st = AppState()
    rev = st.wait(0, 0)["revision"]
    nid = st.add_notice("warn", "lang/fr.json: rejected")
    snap = st.wait(rev, 1)                             # 知らせで起きる
    assert snap["revision"] > rev
    assert snap["notices"] == [{"id": nid, "kind": "warn", "text": "lang/fr.json: rejected"}]
    with pytest.raises(ValueError):
        st.add_notice("fatal", "x")


def test_the_coordinate_format_is_saved(web, saved):
    status, raw = _request(web, "POST", "/api/settings", token=web.token,
                           body={"key": "coord_format", "value": "dms"})
    assert status == 200
    assert json.loads(raw)["settings"]["values"]["coord_format"] == "dms"
    assert web.app_cfg["coord_format"] == "dms" and saved["save"][-1]["coord_format"] == "dms"


def test_the_basemap_switches_the_map_and_the_png(web, saved, monkeypatch):
    """背景地図＝保存し、画面の地図の元を返し、地図の PNG も同じ背景を読む（I-257 の C）。"""
    from types import SimpleNamespace

    from core import i18n
    from core import tile_sources
    monkeypatch.setattr(tile_sources, "all_sources",
                        lambda: (SimpleNamespace(source_id="osm_local", display_name="My tiles"),))
    status, raw = _request(web, "GET", "/api/state?after=0", token=web.token)
    snap = json.loads(raw)
    assert snap["basemap"]["id"] == "pale" and snap["basemap"]["max_zoom"] > 0
    assert snap["settings"]["choices"]["basemap_layer"][:2] == [
        ["pale", i18n.t("map_layer_pale")], ["photo", i18n.t("map_layer_photo")]]
    assert ["osm_local", "My tiles"] in snap["settings"]["choices"]["basemap_layer"]
    status, raw = _request(web, "POST", "/api/settings", token=web.token,
                           body={"key": "basemap_layer", "value": "photo"})
    assert status == 200
    body = json.loads(raw)
    assert body["basemap"]["id"] == "photo" and body["basemap"]["attribution"]
    assert web.basemap == "photo" and saved["save"][-1]["basemap_layer"] == "photo"
    status, _ = _request(web, "POST", "/api/settings", token=web.token,
                         body={"key": "basemap_layer", "value": "nowhere"})
    assert status == 400 and web.basemap == "photo"


# ---- 「設定」の枠の「ファイル」（I-257 の C） ------------------------------------
def test_loading_parameters_takes_only_the_sim_keys(web, saved):
    """sim の鍵だけ・値は字にする・選択式の知らない値は既定へ・回折の旧名は新名へ。"""
    from core import config as cfg_mod
    text = json.dumps({"freq": 920, "env_type": "moon", "diff_method": "deygout",
                       "theme": "dark", "p_tx": True, "nested": {"a": 1}})
    status, raw = _request(web, "POST", "/api/settings/load_sim", token=web.token, body={"text": text})
    assert status == 200 and json.loads(raw)["message"]
    _, inputs = web.worker.state.snapshot()
    assert inputs["freq"] == "920"
    assert inputs["env_type"] == cfg_mod.DEFAULT_CONFIG["env_type"]
    assert inputs["diff_method"] == "bullington"
    assert inputs["p_tx"] == cfg_mod.DEFAULT_CONFIG["p_tx"]      # 真偽は捨てる
    assert "theme" not in web.app_cfg and saved["save"] == []           # app の鍵は取り込まない


@pytest.mark.parametrize("text", ["{", "[1, 2]"])
def test_an_unreadable_settings_file_says_so(web, text):
    from core import i18n
    status, raw = _request(web, "POST", "/api/settings/load_sim", token=web.token, body={"text": text})
    assert status == 422 and i18n.t("fail_load_settings") in json.loads(raw)["message"]


def test_loading_app_settings_keeps_the_good_values_only(web, saved):
    text = json.dumps({"theme": "dark", "lang": "xx", "basemap_layer": "photo", "freq": "1"})
    status, raw = _request(web, "POST", "/api/settings/load_app", token=web.token, body={"text": text})
    body = json.loads(raw)
    assert status == 200 and body["reload"] is False
    assert body["settings"]["values"]["theme"] == "dark" and body["basemap"]["id"] == "photo"
    assert web.basemap == "photo" and len(saved["save"]) == 1 and saved["seed"] == 0
    assert "freq" not in web.app_cfg and "lang" not in web.app_cfg
    from core import i18n
    status, raw = _request(web, "POST", "/api/settings/load_app", token=web.token,
                           body={"text": json.dumps({"theme": "neon"})})
    assert json.loads(raw)["message"] == i18n.t("dlg_app_settings_none") and len(saved["save"]) == 1
    status, raw = _request(web, "POST", "/api/settings/load_app", token=web.token,
                           body={"text": json.dumps({"lang": "ja"})})
    assert json.loads(raw)["reload"] is True and saved["seed"] == 1


def test_there_is_no_open_results_folder(web, monkeypatch, tmp_path):
    """B-381＝Link は `RESULTS_DIR` へ書かない＝「結果フォルダを開く」の口ごと持たない。"""
    from core import config as cfg_mod
    target = tmp_path / "results"
    monkeypatch.setattr(cfg_mod, "RESULTS_DIR", str(target))
    status, _ = _request(web, "POST", "/api/open_results", token=web.token, body={})
    assert status == 404 and not target.exists() and web.opened == []
    from webui import settings as settings_mod
    assert "open_results" not in settings_mod.payload({})["labels"]


def test_the_language_template_never_overwrites(web, monkeypatch, tmp_path):
    from core import config as cfg_mod
    monkeypatch.setattr(cfg_mod, "USER_LANG_DIR", str(tmp_path / "lang"))
    for _ in range(2):
        status, raw = _request(web, "POST", "/api/lang_template", token=web.token, body={})
        assert status == 200
    names = sorted(p.name for p in (tmp_path / "lang").iterdir())
    assert names == ["_template (2).json", "_template.json"]
    assert "_template (2).json" in json.loads(raw)["message"]
    assert web.opened == [str(tmp_path / "lang")] * 2
    assert json.loads((tmp_path / "lang" / "_template.json").read_text(encoding="utf-8"))["_name"] == "English"


def test_deleting_the_cache_asks_per_source_only_when_there_are_several(web, monkeypatch):
    from types import SimpleNamespace

    from core import dem_cache
    from core import dem_sources
    calls = []
    monkeypatch.setattr(dem_cache, "delete_all_tile_cache",
                        lambda **kw: calls.append(kw) or {"deleted": 3})
    monkeypatch.setattr(dem_cache, "get_cache_breakdown", lambda: {
        "sources": [{"source_id": "gsi", "size_bytes": 1048576}], "basemap": {"size_bytes": 0}})
    one = (SimpleNamespace(source_id="gsi", display_name="GSI"),)
    monkeypatch.setattr(dem_sources, "all_sources", lambda: one)
    status, raw = _request(web, "POST", "/api/cache/breakdown", token=web.token, body={})
    assert status == 200 and json.loads(raw)["sources"] == [] and json.loads(raw)["basemap"] is None
    status, raw = _request(web, "POST", "/api/cache/delete", token=web.token,
                           body={"sources": None, "basemap": True})
    assert status == 200 and "3" in json.loads(raw)["message"] and calls == [{}]
    two = one + (SimpleNamespace(source_id="mine", display_name="Mine"),)
    monkeypatch.setattr(dem_sources, "all_sources", lambda: two)
    status, raw = _request(web, "POST", "/api/cache/breakdown", token=web.token, body={})
    got = json.loads(raw)
    assert [s["id"] for s in got["sources"]] == ["gsi", "mine"] and "1.0" in got["sources"][0]["label"]
    _request(web, "POST", "/api/cache/delete", token=web.token,
             body={"sources": ["mine", "ghost"], "basemap": False})
    assert calls[-1] == {"sources": [two[1]], "include_basemap": False}
    status, _ = _request(web, "POST", "/api/cache/delete", token=web.token, body={"sources": "mine"})
    assert status == 400


# ---- 「地図のキャッシュ」の枠（I-267） ------------------------------------------
_AREA = {"south": 35.0, "west": 139.0, "north": 35.1, "east": 139.1}


def _cache_counts(monkeypatch, total, cached):
    from core import dem_cache
    from core import dem_prefetch
    monkeypatch.setattr(dem_prefetch, "count_bbox_tiles", lambda *a, **kw: total)
    monkeypatch.setattr(dem_cache, "count_cached_areas", lambda *a, **kw: cached)
    monkeypatch.setattr(dem_cache, "get_cache_stats", lambda src=None: {"count": 0, "size_bytes": 0})


def _cache(web, path, body=None):
    status, raw = _request(web, "POST", f"/api/cache/{path}", token=web.token, body=body or {})
    return status, json.loads(raw)


def test_the_map_cache_counts_only_new_areas_against_the_limit(web, monkeypatch):
    from core import i18n
    from webui import map_cache
    status, form = _cache(web, "form")
    assert status == 200 and form["max_areas"] == map_cache.MAX_AREAS == 500
    _cache_counts(monkeypatch, 600, 150)                  # 新しく取るのは 450＝上限の内
    status, d = _cache(web, "ask", {"action": "fetch", "bounds": _AREA})
    assert status == 200 and "450" in d["confirm"]
    status, d = _cache(web, "ask", {"action": "refetch", "bounds": _AREA})   # 取り直しは全部を数える
    assert status == 422 and d["message"] == i18n.t("webui_cache_too_wide").format(n=600, max=500)
    status, d = _cache(web, "start", {"action": "refetch", "bounds": _AREA})  # 始める前にもう一度見る
    assert status == 422
    status, d = _cache(web, "ask", {"action": "delete", "bounds": _AREA})
    assert status == 200 and "150" in d["confirm"]
    _cache_counts(monkeypatch, 40, 40)
    assert _cache(web, "ask", {"action": "fetch", "bounds": _AREA})[1] == {
        "message": i18n.t("webui_cache_all_cached")}
    _cache_counts(monkeypatch, 40, 0)
    assert _cache(web, "ask", {"action": "delete", "bounds": _AREA})[1] == {
        "message": i18n.t("webui_cache_nothing_to_delete")}


def test_the_map_cache_refuses_bad_bodies(web):
    for body in ({"action": "fetch"},
                 {"action": "fetch", "bounds": {**_AREA, "south": 36.0}},      # 南北が逆
                 {"action": "fetch", "bounds": {**_AREA, "west": "x"}},
                 {"action": "nuke", "bounds": _AREA},
                 {"action": "fetch", "bounds": _AREA, "source": "ghost"}):
        assert _cache(web, "ask", body)[0] == 400, body
    assert _cache(web, "overlay", {"bounds": _AREA})[0] == 400                 # ズームが無い
    assert _cache(web, "start", {"action": "delete", "bounds": _AREA})[0] == 400


def test_the_map_cache_overlay_gives_map_rectangles(web, monkeypatch):
    from core import dem_cache
    from webui import map_cache
    _cache_counts(monkeypatch, 12, 3)
    monkeypatch.setattr(dem_cache, "scan_cache_overlay", lambda *a, **kw: [
        {"x": 1, "y": 0, "zoom": 1, "level": "5b"}, {"x": 0, "y": 1, "zoom": 1, "level": "other"}])
    monkeypatch.setattr(dem_cache, "coverage_outline", lambda *a, **kw: [[(35.0, 139.0), (35.1, 139.1)]])
    status, d = _cache(web, "overlay", {"bounds": {**_AREA, "west": -200.0}, "zoom": 11})
    assert status == 200 and (d["total"], d["cached"]) == (12, 3) and "12" in d["text"]
    (s, w), (n, e) = d["cells"][0]["bounds"]
    assert (w, e) == (0.0, 180.0) and s == pytest.approx(0.0, abs=1e-9) and n == pytest.approx(85.0511, abs=1e-3)
    assert [c["color"] for c in d["cells"]] == [map_cache.LEVEL_COLORS["5b"], map_cache.OTHER_COLOR]
    assert d["outline"] == [[[35.0, 139.0], [35.1, 139.1]]]


def _wait_finished(web):
    import time
    for _ in range(200):
        status, d = _cache(web, "progress")
        assert status == 200
        if not d["running"]:
            return d
        time.sleep(0.02)
    raise AssertionError("the fetch never finished")


def test_the_map_cache_fetch_runs_once_and_can_be_cancelled(web, monkeypatch):
    from core import dem_cache
    from core import dem_prefetch
    from core import i18n
    _cache_counts(monkeypatch, 4, 0)
    seen = []

    def slow(*bbox, progress_cb, force, source, cancel):
        seen.append(force)
        progress_cb(1, 4)
        assert cancel.wait(5)
        return {"downloaded_5a": 1, "downloaded_5b": 0, "downloaded_dem": 0, "skipped": 0, "failed": 0}
    monkeypatch.setattr(dem_prefetch, "prefetch_tiles", slow)
    monkeypatch.setattr(dem_cache, "delete_tile_cache", lambda *a, **kw: {"deleted": 9})
    assert _cache(web, "start", {"action": "fetch", "bounds": _AREA}) == (200, {"started": True})
    busy = {"message": i18n.t("webui_cache_busy")}
    assert _cache(web, "start", {"action": "refetch", "bounds": _AREA}) == (409, busy)
    assert _cache(web, "delete_area", {"bounds": _AREA}) == (409, busy)   # 取りながら消さない
    assert _cache(web, "cancel")[0] == 200
    d = _wait_finished(web)
    assert d["message"] == i18n.t("webui_cache_cancelled").format(done=1, total=4) and seen == [False]
    assert "message" not in _cache(web, "progress")[1]                     # 1 度だけ
    assert _cache(web, "delete_area", {"bounds": _AREA})[1] == {
        "message": i18n.t("tm_delete_done").format(deleted=9)}


def test_the_map_cache_fetch_reports_its_result_or_its_failure(web, monkeypatch):
    from core import dem_prefetch
    from core import i18n
    _cache_counts(monkeypatch, 4, 0)
    monkeypatch.setattr(dem_prefetch, "prefetch_tiles", lambda *a, **kw: {
        "downloaded_5a": 2, "downloaded_5b": 1, "downloaded_dem": 0, "skipped": 1, "failed": 0})
    assert _cache(web, "start", {"action": "refetch", "bounds": _AREA})[0] == 200
    assert _wait_finished(web)["message"] == i18n.t("tm_dl_done").format(
        dl5a=2, dl5b=1, dl_dem=0, skipped=1, failed=0)

    def boom(*a, **kw):
        raise OSError("disk full")
    monkeypatch.setattr(dem_prefetch, "prefetch_tiles", boom)
    assert _cache(web, "start", {"action": "fetch", "bounds": _AREA})[0] == 200
    d = _wait_finished(web)
    assert d["error"] == i18n.t("webui_cache_failed").format(error="disk full") and "message" not in d


def test_changing_the_map_cache_makes_the_calculation_forget_its_terrain(web, monkeypatch):
    # B-409＝取得・取り直しの終わり（失敗しても）と削除の後に、計算の持ち越した地形を捨てさせる
    from core import dem_cache
    from core import dem_prefetch
    _cache_counts(monkeypatch, 4, 0)
    forgot = []
    monkeypatch.setattr(web.worker, "forget_terrain", lambda: forgot.append(1))
    monkeypatch.setattr(dem_prefetch, "prefetch_tiles", lambda *a, **kw: {
        "downloaded_5a": 1, "downloaded_5b": 0, "downloaded_dem": 0, "skipped": 0, "failed": 0})
    assert _cache(web, "start", {"action": "refetch", "bounds": _AREA})[0] == 200
    _wait_finished(web)
    assert len(forgot) == 1

    def boom(*a, **kw):
        raise OSError("disk full")
    monkeypatch.setattr(dem_prefetch, "prefetch_tiles", boom)
    assert _cache(web, "start", {"action": "fetch", "bounds": _AREA})[0] == 200
    _wait_finished(web)
    assert len(forgot) == 2
    monkeypatch.setattr(dem_cache, "delete_tile_cache", lambda *a, **kw: {"deleted": 3})
    assert _cache(web, "delete_area", {"bounds": _AREA})[0] == 200
    assert len(forgot) == 3


# ---- 「設定」の枠の「ヘルプ」（I-257 の D） ------------------------------------
def test_the_manual_is_opened_and_a_missing_one_says_so(web, monkeypatch, tmp_path):
    from core import config as cfg_mod
    from core import i18n
    monkeypatch.setattr(cfg_mod, "app_base_dir", lambda: str(tmp_path))
    status, raw = _request(web, "POST", "/api/help/docs", token=web.token, body={})
    assert status == 422 and json.loads(raw)["message"] == i18n.t("dlg_readme_missing")
    assert web.opened == []
    doc = tmp_path / i18n.t("readme_filename")
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("# RadioSim\n", encoding="utf-8")
    status, _ = _request(web, "POST", "/api/help/docs", token=web.token, body={})
    assert status == 200 and len(web.opened) == 1
    if web.opened[0].endswith(".md"):                    # `markdown` が無い環境＝OS の既定のアプリへ
        return
    # 描いた一式は画面の口から配る（I-269）＝窓の口が無ければ既定のブラウザへ URL を渡す
    prefix = f"http://127.0.0.1:{web.port}/docs/"
    assert web.opened[0].startswith(prefix)
    status, raw = _request(web, "GET", web.opened[0][len(f"http://127.0.0.1:{web.port}"):])
    assert status == 200 and b"<h1" in raw
    assert _request(web, "GET", "/docs/../index.html")[0] == 404
    assert _request(web, "GET", "/docs/nothing.html")[0] == 404
    # 別の Host から読まない（ほかの静的ファイルと同じ）
    assert _request(web, "GET", web.opened[0][len(prefix) - 6:], host="evil.example")[0] == 403


def test_the_manual_opens_in_an_app_window_and_falls_back_to_the_browser(web, monkeypatch, tmp_path):
    """文書はアプリと同じ見た目の別窓（I-269）。Edge を起こせなければ既定のブラウザへ。"""
    from core import config as cfg_mod
    from core import i18n
    monkeypatch.setattr(cfg_mod, "app_base_dir", lambda: str(tmp_path))
    doc = tmp_path / i18n.t("readme_filename")
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("# RadioSim\n", encoding="utf-8")
    from webui import docs as docs_mod
    monkeypatch.setattr(docs_mod, "_markdown_to_html", lambda: (lambda text: "<h1>RadioSim</h1>"))
    windows = []
    web.doc_window = windows.append
    assert _request(web, "POST", "/api/help/docs", token=web.token, body={})[0] == 200
    assert len(windows) == 1 and windows[0].startswith(f"http://127.0.0.1:{web.port}/docs/")
    assert web.opened == []

    def broken(url):
        raise OSError("no edge")
    web.doc_window = broken
    assert _request(web, "POST", "/api/help/docs", token=web.token, body={})[0] == 200
    assert web.opened == windows


def test_the_app_window_and_the_document_window_differ_only_in_size():
    from webui import edge
    app = edge.edge_command("msedge.exe", "http://x/", "p")
    doc = edge.edge_command("msedge.exe", "http://x/", "p", maximized=False)
    assert "--start-maximized" in app and doc == [a for a in app if a != "--start-maximized"]
    placed = edge.edge_command("msedge.exe", "http://x/", "p", maximized=False, bounds=(960, 0, 960, 1040))
    assert placed == doc + ["--window-position=960,0", "--window-size=960,1040"]


def test_the_document_window_opens_in_its_own_profile_at_the_side(monkeypatch, tmp_path):
    """B-400＝アプリの窓と同じプロファイルだと、開いている Edge へ渡されて最大化を受け継ぐ
    （大きさの引数も無視される）。文書の窓は隣の別のプロファイルで、右半分の大きさを渡して起こす。"""
    from webui import edge
    started = []

    class FakePopen:
        def __init__(self, args):
            started.append(args)

    monkeypatch.setattr(edge.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(edge, "side_bounds", lambda: (960, 0, 960, 1040))
    app_profile = str(tmp_path / "edge_profile")
    edge.open_doc_window("msedge.exe", "http://127.0.0.1:1/docs/a.html", app_profile)
    args = started[0]
    assert f"--user-data-dir={app_profile}_docs" in args and (tmp_path / "edge_profile_docs").is_dir()
    assert f"--user-data-dir={app_profile}" not in args
    assert "--start-maximized" not in args
    assert args[-2:] == ["--window-position=960,0", "--window-size=960,1040"]
    # 大きさが取れない（Windows の外など）ときは、位置を付けずに最大化しないで起こす
    monkeypatch.setattr(edge, "side_bounds", lambda: None)
    edge.open_doc_window("msedge.exe", "http://127.0.0.1:1/docs/a.html", app_profile)
    assert not any(a.startswith("--window-") for a in started[1])


def test_the_document_window_is_brought_forward(monkeypatch, tmp_path):
    """B-404＝文書の窓を起こすのは裏のサーバー＝Windows が前に出させない。起こす前の窓を覚え、
    新しく見えた文書の Edge の窓を前へ出す（2 つ目からは開いている文書の Edge へ渡される）。"""
    from webui import edge
    before = [(1, 100), (2, 200)]                        # 前からあった窓（アプリの窓など）
    is_300 = {300}.__contains__
    assert edge.new_window(before + [(3, 300)], {1, 2}, is_300) == 3
    assert edge.new_window(before + [(3, 999)], {1, 2}, is_300) is None    # ほかの Edge の窓
    assert edge.new_window(before, {1, 2}, {100}.__contains__) is None     # 前からある窓は出さない

    class Proc:
        pid = 300

        def poll(self):
            return None

    docs = str(tmp_path / "edge_profile_docs")
    lines = {500: f'"msedge.exe" --app=http://x "--user-data-dir={docs}" --no-first-run',
             600: f'"msedge.exe" --app=http://x --user-data-dir={tmp_path / "edge_profile"} --no-first-run',
             700: '"msedge.exe" --profile-directory=Default'}
    monkeypatch.setattr(edge, "command_line", lambda pid: lines.get(pid, ""))
    raised = []

    def fake_raise(hwnd):
        raised.append(hwnd)
        return True

    monkeypatch.setattr(edge, "top_windows", lambda: before + [(3, 300)])
    monkeypatch.setattr(edge, "raise_window", fake_raise)
    monkeypatch.setattr(edge, "foreground", lambda: raised[-1] if raised else 1)
    monkeypatch.setattr(edge, "describe", str)
    assert edge.bring_forward(Proc(), {1, 2}, docs, timeout=1.0, keep=0.2) == 3 and raised == [3]

    class HandedOff(Proc):                               # 2 つ目から＝親はすぐ終わり、窓は開いている文書の Edge に出る
        pid = 400

        def poll(self):
            return 0

    # B-412＝渡した先は前の起動が起こした文書の Edge（pid 500）でもよい＝コマンドラインで見分ける。
    # アプリの窓の Edge（600・プロファイルの名前の頭が同じ）と利用者の Edge（700）の新しい窓は出さない
    monkeypatch.setattr(edge, "top_windows", lambda: before + [(4, 600), (6, 700), (5, 500)])
    assert edge.bring_forward(HandedOff(), {1, 2, 3}, docs, timeout=1.0, keep=0.2) == 5 and raised == [3, 5]
    monkeypatch.setattr(edge, "top_windows", lambda: before + [(4, 600), (6, 700)])
    assert edge.bring_forward(HandedOff(), {1, 2}, docs, timeout=0.3, keep=0.2) is None and raised == [3, 5]


def test_the_app_window_is_brought_forward_too(monkeypatch, tmp_path):
    """B-413＝インストーラの「起動する」は前にいないプロセスから起こす＝アプリの窓も裏で開き、
    灰色のまま描かれなかった。アプリの窓も、起こす前の窓を覚えて、アプリのプロファイルの
    新しい窓を前へ出す（文書の窓のプロファイルとは分ける）。"""
    from webui import edge
    import threading as th
    calls, done = [], th.Event()

    class FakePopen:
        pid = 300

        def __init__(self, args):
            self.args = args

    def fake_forward(proc, before, profile_dir):
        calls.append((proc.pid, before, profile_dir))
        done.set()

    monkeypatch.setattr(edge.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(edge, "top_windows", lambda: [(1, 100), (2, 200)])
    monkeypatch.setattr(edge, "bring_forward", fake_forward)
    app = str(tmp_path / "edge_profile")
    win = edge.open_window("msedge.exe", "http://127.0.0.1:1/#k", app)
    assert done.wait(5) and calls == [(300, {1, 2}, app)]
    assert f"--user-data-dir={app}" in win.proc.args and "--start-maximized" in win.proc.args
    # 裏で開いた窓が灰色のまま描かれない＝Edge の隠れの判定を切る
    assert "--disable-features=CalculateNativeWinOcclusion" in win.proc.args
    done.clear()
    edge.open_doc_window("msedge.exe", "http://127.0.0.1:1/docs/a.html", app)
    assert done.wait(5) and calls[1] == (300, {1, 2}, app + "_docs")


def test_the_window_is_raised_again_when_the_front_moves_away(monkeypatch):
    """B-413＝起こした直後は、起こした側（インストーラ）の窓の閉じなどで前面が動く。見張りの
    あいだ前面がほかへ移ったら出し直す（回数は限る）。出来事はログに残す。"""
    from webui import edge
    front = [7]                                          # いまの前面（7＝インストーラの窓）
    raised = []

    def fake_raise(hwnd):
        raised.append(hwnd)
        front[0] = hwnd
        if len(raised) == 1:                             # 1 回目の直後に前面を奪われる
            front[0] = 8
        return True

    monkeypatch.setattr(edge, "raise_window", fake_raise)
    monkeypatch.setattr(edge, "foreground", lambda: front[0])
    monkeypatch.setattr(edge, "describe", str)
    events = edge.keep_forward(3, keep=0.4)
    assert raised == [3, 3] and front[0] == 3
    assert events[0].endswith("from 7 -> ok") and "from 8" in events[1] and events[-1].endswith("yes")
    # 出し直しは回数を限る＝利用者がほかの窓へ移ったのを奪い続けない
    raised.clear()
    monkeypatch.setattr(edge, "raise_window", lambda h: raised.append(h) or False)
    front[0] = 8
    events = edge.keep_forward(3, keep=0.6, tries=2)
    assert raised == [3, 3] and events[-1].startswith("front at 0.6s: no")


def test_a_profile_is_told_from_the_command_line(tmp_path):
    """B-412＝文書の Edge の見分け。引用符・大文字小文字・頭が同じ別のプロファイル。"""
    from webui import edge
    docs = str(tmp_path / "edge_profile_docs")
    assert edge.runs_profile(f'msedge.exe "--user-data-dir={docs}" --no-first-run', docs)
    assert edge.runs_profile(f"msedge.exe --user-data-dir={docs}", docs)
    # 値だけ引用符＝既に動いていた Edge のコマンドラインの形（B-424 で見つけた）
    assert edge.runs_profile(f'msedge.exe --user-data-dir="{docs}" --no-first-run', docs)
    assert not edge.runs_profile(f'msedge.exe --user-data-dir="{docs}_old"', docs)
    assert not edge.runs_profile(f"msedge.exe --user-data-dir={docs}_old", docs)
    assert not edge.runs_profile(f"msedge.exe --user-data-dir={tmp_path / 'edge_profile'} x", docs)
    assert not edge.runs_profile("", docs)
    if os.name == "nt":
        assert edge.runs_profile(f"msedge.exe --user-data-dir={docs.upper()} x", docs)


def test_the_command_line_of_this_process_can_be_read():
    """B-412＝`command_line` が本物のプロセスで読める（Windows の外は空）。"""
    from webui import edge
    got = edge.command_line(os.getpid())
    if os.name == "nt":
        assert "python" in got.lower() and "pytest" in got.lower()
    else:
        assert got == ""


def test_the_document_page_asks_not_to_be_translated():
    """B-403＝説明書の頁も `lang` だけでは Edge が字の中身から推して吹き出しを出す。"""
    from webui import docs
    page = docs._doc_page("<h1>説明書</h1><p>`pip install` と dBm</p>", "ja")
    assert '<html lang="ja" translate="no">' in page
    assert '<meta name="google" content="notranslate">' in page


def test_the_side_of_the_screen_is_the_right_half_of_the_work_area():
    """右半分は作業領域（タスクバーを除く）から取り、DIP で返す（B-400）。"""
    import sys
    from webui import edge
    got = edge.side_bounds()
    if sys.platform != "win32":
        assert got is None
        return
    assert got is not None
    x, y, w, h = got
    assert w > 0 and h > 0 and x > 0


def test_checking_for_updates_answers_in_one_sentence(web, monkeypatch):
    from types import SimpleNamespace

    from core import i18n
    from core import update_check
    from core import version
    answers = []
    monkeypatch.setattr(update_check, "check", lambda **kw: answers.pop(0)(**kw))
    answers.append(lambda **kw: None)
    status, raw = _request(web, "POST", "/api/help/check_updates", token=web.token, body={})
    assert status == 200 and version.APP_VERSION in json.loads(raw)["message"]
    rel = SimpleNamespace(tag="link-9.9", version="9.9", url="https://example.invalid/r")
    answers.append(lambda **kw: rel)
    status, raw = _request(web, "POST", "/api/help/check_updates", token=web.token, body={})
    text = json.loads(raw)["message"]
    assert status == 200 and "9.9" in text and rel.url in text
    assert i18n.t("update_auto_note") not in text           # 押した確認＝起動時の確認の 1 文は添えない

    def fail(**kw):
        raise update_check.UpdateCheckError("rate_limited")
    answers.append(fail)
    status, raw = _request(web, "POST", "/api/help/check_updates", token=web.token, body={})
    assert status == 422 and i18n.t("fix_retry_later") in json.loads(raw)["message"]


def test_the_diagnostics_zip_takes_only_listed_names(web, monkeypatch, tmp_path):
    """結果は既定で入れない・一覧の外の名前は 400（結果フォルダの外を読ませない）。"""
    import base64
    import io
    import zipfile

    from core import config as cfg_mod
    from core import diagnostics
    results = tmp_path / "results"
    (results / "run1").mkdir(parents=True)
    (results / "run1" / "summary.csv").write_text("a,b\n", encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "RESULTS_DIR", str(results))
    status, raw = _request(web, "POST", "/api/help/diagnostics", token=web.token, body={})
    form = json.loads(raw)
    assert status == 200 and form["results"] == ["run1"] and form["name"].endswith(".zip")
    assert [f["id"] for f in form["facts"]] == list(diagnostics.FACT_ITEMS)
    assert "{path}" in form["saved"]
    for bad in ({"facts": ["secrets"], "results": []}, {"facts": [], "results": ["..\\x"]},
                {"facts": "version", "results": []}):
        assert _request(web, "POST", "/api/help/diagnostics/zip", token=web.token, body=bad)[0] == 400
    status, raw = _request(web, "POST", "/api/help/diagnostics/zip", token=web.token,
                           body={"facts": ["version"], "results": ["run1"]})
    assert status == 200
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(json.loads(raw)["zip"]))) as z:
        names = z.namelist()
    assert "diagnostics.json" in names and any("summary.csv" in n for n in names)


def test_the_settings_frame_labels_the_script_uses_are_served():
    import re

    from webui import settings as settings_mod
    js = (pathlib.Path(webserver.STATIC_ROOT) / "app.js").read_text(encoding="utf-8")
    body = js[js.index("function buildSettings"):js.index("function pickJsonText")]
    used = set(re.findall(r"\bL\.(\w+)", body)) | set(re.findall(r'(?:choice|check)\("(\w+)"\)', body))
    assert sorted(used - set(settings_mod.payload({})["labels"])) == []


def test_the_ends_may_be_written_in_dms_and_compute_in_dd():
    """欄は度分秒でも書ける＝持つのは書いた字・計算の写しは十進度（I-257）。"""
    st = AppState()
    dms = "34°32'34.4\"N, 132°24'42.5\"E"
    st.update({"start": dms, "end": "nonsense"})
    _, calc = st.snapshot()
    lat, lon = (float(v) for v in calc["start"].split(","))
    assert lat == pytest.approx(34 + 32 / 60 + 34.4 / 3600, abs=1e-6)
    assert lon == pytest.approx(132 + 24 / 60 + 42.5 / 3600, abs=1e-6)
    assert calc["end"] == "nonsense"                   # 読めない字はそのまま＝検査が断る
    assert st.wait(0, 0)["inputs"]["start"] == dms     # 画面へ返す欄の字は書き換えない
    doc_inputs, _sheets, _profile = st.document()
    assert doc_inputs["start"] == dms                  # 保存は `project_io.dump` が DD へ直す


# ---- 起動時の知らせ（I-256 の①②⑤） ------------------------------------------
def test_the_reject_reasons_match_the_validator():
    """帯の説明表は `validate_external` が返す理由と 1 対 1（漏れた理由は説明できない）。"""
    import inspect
    from core import i18n
    from webui import notices
    src = inspect.getsource(i18n.validate_external) + inspect.getsource(i18n.load_external)
    reasons = set(re.findall(r'"([a-z_]+)"\)[\])]', src))
    assert reasons == set(notices.REJECT_REASON_KEYS)
    for key in notices.REJECT_REASON_KEYS.values():
        assert i18n.t(key) != key


def test_rejected_translations_say_only_the_reasons_that_happened():
    from core import i18n
    from webui import notices
    assert notices.rejected_translations([("fr", "Français", 10, [])]) is None
    text = notices.rejected_translations([("fr", "Français", 3, [("btn_x", "unknown"), ("y", "unknown")])])
    assert text.splitlines()[0] == i18n.t("lang_ext_title")
    assert "Français" in text and i18n.t("lang_ext_why_unknown") in text
    assert i18n.t("lang_ext_why_artifact") not in text
    assert i18n.t("lang_ext_artifact_note") not in text   # 補足は出た理由にだけ
    assert i18n.t("fix_edit_lang_file") in text


def test_rejected_sources_name_the_file_to_fix():
    from core import i18n
    from webui import notices
    assert notices.rejected_dem_sources([]) is None and notices.rejected_tile_sources([]) is None
    dem = notices.rejected_dem_sources([("mydem", "dem_src_bad_id")])
    tile = notices.rejected_tile_sources([("mytile", "dem_src_bad_id")])
    assert "mydem" in dem and i18n.t("fix_edit_dem_sources_file") in dem
    assert "mytile" in tile and i18n.t("fix_edit_tile_sources_file") in tile


def test_the_startup_check_notices_only_a_new_version(monkeypatch, saved):
    import datetime
    from core import update_check
    from webui import notices
    rel = update_check.Release(version="9.9", tag="link-9.9", url="https://example.invalid/r")
    day = datetime.date(2026, 11, 9)
    st = AppState()
    assert notices.start_update_check(st, {"update_check_auto": "off"}, today=day) is None
    cfg = {"update_check_auto": "on"}
    notices.start_update_check(st, cfg, today=day, check=lambda include_pre: rel).join(5)
    assert cfg["update_check_last"] == "2026-11-09" and saved["save"]   # 打つ前に保存
    got = st.wait(0, 0)["notices"]
    assert len(got) == 1 and got[0]["kind"] == "info" and "9.9" in got[0]["text"]
    assert rel.url in got[0]["text"]
    assert notices.start_update_check(st, cfg, today=day) is None       # 同じ日に 2 度目は打たない

    def fail(include_pre):
        raise update_check.UpdateCheckError("network", "down")
    st2 = AppState()
    notices.start_update_check(st2, {"update_check_auto": "on"}, today=day, check=fail).join(5)
    notices.start_update_check(st2, {"update_check_auto": "on"}, today=day,
                               check=lambda include_pre: None).join(5)
    assert st2.wait(0, 0)["notices"] == []                             # 失敗と「最新」は黙る
