"""
tests/test_field_session.py
============================
実測補助アプリ（`apps/field`）の測定セッションの器を検証する。

🔑 **ここで守っているのは「後から足せない約束」**＝データモデルの穴は、測り直し
以外で埋められない。具体的には:
  - 位置・姿勢は「セッション定数」と「サンプルごとの時系列」の両方を許すこと
  - 生値を捨てないこと（換算は書き出すときだけ）
  - 打ち切りのしきい値が刻印に入っていること
  - 時間平均（ウィンドウの件数）と空間平均（置き場所の番号）が別の場所に在ること
  - CLAS の高さは Fix 解のときだけ通すこと

⚠️ **実行時の制約はコメントではなくテストで表す**（コメントは守らないので）。
"""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

import pytest

from apps.field import session as S


# --- 叩き台（各テストが必要なところだけ差し替える） --------------------------


def _calibration(role: str = "rx") -> S.Calibration:
    cal = S.Calibration(
        measured_on="2026-09-19",
        offset_db=-96.0,
        scale_db_per_count=0.5,
        reference_unit_id="ref-01",
        reference_measured_on="2026-09-10",
    )
    if role == "rx":
        return cal
    # TX は SMA 端の実測出力を持つ（_radio の設定 13 dBm・チャネル 6 で測ったもの）。
    return replace(cal, tx_output_dbm=12.4, tx_output_power_cdbm=1300, tx_output_channel=6)


def _radio(config_id: int = 1, sensitivity_dbm: float | None = -98.0) -> S.RadioSettings:
    return S.RadioSettings(
        config_id=config_id,
        firmware_version="0123456789ab",
        band="920",
        channel=6,
        air_sf=7,
        air_bw_khz=500,
        rate_kbps=0,
        tx_power_cdbm=1300,
        tx_interval_ms=100,
        block_ms=0,
        detector="mean",
        integration_window_us=1000,
        integration_samples=10,
        antenna="external",
        sensitivity_dbm=sensitivity_dbm,
    )


def _position(height_source: str = "survey", fix_state: str = "none") -> S.Position:
    return S.Position(
        lat=35.0,
        lon=139.0,
        elevation_m=120.5,
        height_agl_m=45.0,
        height_source=height_source,
        fix_state=fix_state,
        antenna_offset_m=1.2,
    )


def _endpoint(role: str, **kwargs) -> S.Endpoint:
    values = dict(
        role=role,
        measurement_config_id=f"{role}-esp32c6-rod-3m",
        device_id="aa:bb:cc:dd:ee:0" + ("1" if role == "tx" else "2"),
        feeder_loss_db=1.5,
        antenna_gain_dbi=2.0,
        calibration=_calibration(role),
        radio=_radio(sensitivity_dbm=None if role == "tx" else -98.0),   # TX は受けない
        position=_position(),
        orientation=S.Orientation(azimuth_deg=210.0, elevation_deg=-1.0, source="コンパス"),
    )
    values.update(kwargs)
    return S.Endpoint(**values)


def _header(**kwargs) -> S.SessionHeader:
    values = dict(
        session_id="20260919T0100Z-site-a",
        started_utc="2026-09-19T01:00:00Z",
        target_kind="existing_link",
        env_class="rural",
        meas_method="esp32c6-2g4",
        provenance=S.Provenance(
            software_commit="0002066",
            geoid_model="GSIGEO2011",
            censor_min_receive_rate=0.9,
            censor_window_s=10.0,
        ),
        tx=_endpoint("tx"),
        rx=_endpoint("rx"),
    )
    values.update(kwargs)
    return S.SessionHeader(**values)


def _samples(count: int = 3) -> list[S.RxSample]:
    return [
        S.RxSample(
            pc_utc=f"2026-09-19T01:00:0{i}Z",
            radio_time_us=1_000_000 + i * 100_000,
            seq=100 + i,
            tx_id="aa:bb:cc:dd:ee:01",
            rssi_raw=-140 + i,
            noise_floor_raw=-190,
            config_id=1,
            tx_config_id=4,
            sample_seq=7 + i,
            sent_mask=0xFFFFFFFF,
            unsent_total=0,
            spatial_slot=2,
        )
        for i in range(count)
    ]


def _fix(endpoint: str = "rx", fix_state: str = "fix", **kwargs) -> S.PositionFix:
    fix = S.PositionFix(
        utc="2026-09-19T01:00:00.000000Z", pc_utc="2026-09-19T01:00:00.4Z", endpoint=endpoint,
        lat=35.0, lon=139.0, ellipsoid_h_m=155.3, fix_state=fix_state, h_acc_m=0.014,
        v_acc_m=0.02, num_sv=31, diff_soln=1, corr_age_code=2, log_id="gnss-20260919T005900Z",
    )
    return replace(fix, **kwargs)


# --- 往復 --------------------------------------------------------------------


def test_header_round_trip(tmp_path):
    """書いたヘッダがそのまま読み戻ること（刻印と端点を含めて）。"""
    directory = S.create_session(tmp_path, _header())
    loaded = S.read_header(directory)
    assert loaded == _header()


def test_samples_are_append_only(tmp_path):
    """2 回に分けて追記しても、先に書いた行が残っていること。"""
    directory = S.create_session(tmp_path, _header())
    S.append_rx_samples(directory, _samples(2))
    S.append_rx_samples(directory, _samples(3)[2:])
    assert [s.seq for s in S.read_rx_samples(directory)] == [100, 101, 102]


def test_position_fixes_are_optional(tmp_path):
    """位置の時系列は無くても読めること（phase 1 は定数で足りる構成もある）。"""
    directory = S.create_session(tmp_path, _header())
    assert list(S.read_position_fixes(directory)) == []

    fixes = [_fix()]
    S.append_position_fixes(directory, fixes)
    assert list(S.read_position_fixes(directory)) == fixes


def test_tx_must_carry_its_measured_output():
    """TX の校正値に SMA 端の実測出力が無ければ通さないこと（B-258）。

    無いと本体は画面の送信電力（設定値）で予測し、実出力との差が全ウィンドウに同じ向きで乗る。
    """
    bare = S.Calibration(
        measured_on="2026-09-19", offset_db=-96.0, scale_db_per_count=0.5,
        reference_unit_id="ref-01", reference_measured_on="2026-09-10",
    )
    with pytest.raises(S.SessionError, match="実測出力"):
        S.validate_header(_header(tx=_endpoint("tx", calibration=bare)))


def test_rx_must_not_carry_a_tx_output():
    """RX に TX の実測出力があれば止めること（どこかで取り違えて使われ得る）。"""
    with pytest.raises(S.SessionError, match="RX の校正値に TX の実測出力"):
        S.validate_header(_header(rx=_endpoint("rx", calibration=_calibration("tx"))))


@pytest.mark.parametrize(
    "power_cdbm, channel", [(1500, 6), (1300, 11)], ids=["別の送信電力", "別のチャネル"]
)
def test_tx_output_must_match_the_running_setting(power_cdbm, channel):
    """実測出力を測った設定と TX の設定が違えば止めること。"""
    cal = S.Calibration(
        measured_on="2026-09-19", offset_db=-96.0, scale_db_per_count=0.5,
        reference_unit_id="ref-01", reference_measured_on="2026-09-10",
        tx_output_dbm=12.4, tx_output_power_cdbm=power_cdbm, tx_output_channel=channel,
    )
    with pytest.raises(S.SessionError, match="で測ったものですが"):
        S.validate_header(_header(tx=_endpoint("tx", calibration=cal)))


@pytest.mark.parametrize("value", [1240.0, -40.0], ids=["0.01dBm単位のまま", "範囲の下"])
def test_tx_output_outside_the_range_is_refused(value):
    """単位を取り違えた値（0.01 dBm 単位のまま等）を実測出力として通さないこと。"""
    cal = S.Calibration(
        measured_on="2026-09-19", offset_db=-96.0, scale_db_per_count=0.5,
        reference_unit_id="ref-01", reference_measured_on="2026-09-10",
        tx_output_dbm=value, tx_output_power_cdbm=1300, tx_output_channel=6,
    )
    with pytest.raises(S.SessionError, match="範囲の外"):
        S.validate_header(_header(tx=_endpoint("tx", calibration=cal)))


def test_position_fixes_keep_which_endpoint(tmp_path):
    """位置の時系列は両端のものを 1 ファイルに持て、読み戻しで端点を取り違えないこと。

    端点の列が無いと、時系列を持てるのは記録する PC の側だけになる＝両端が動く構成
    （機体どうし）を後から入れるにはセッション形式を作り直すことになる（§5-1）。
    """
    directory = S.create_session(tmp_path, _header())
    fixes = [
        _fix("tx"),
        _fix("rx", "float", lat=35.1, lon=139.1, ellipsoid_h_m=90.2, h_acc_m=0.6, corr_age_code=0),
    ]
    S.append_position_fixes(directory, fixes)
    read = list(S.read_position_fixes(directory))
    assert [f.endpoint for f in read] == ["tx", "rx"]
    assert read == fixes


def test_position_fix_endpoint_outside_vocabulary_is_refused(tmp_path):
    """端点の綴り違いは、書くときも読むときも止まること。"""
    directory = S.create_session(tmp_path, _header())
    with pytest.raises(S.SessionError, match="端点"):
        S.append_position_fixes(
            directory, [_fix("TX")]
        )
    assert list(S.read_position_fixes(directory)) == []

    S.append_position_fixes(directory, [_fix("tx")])
    path = Path(directory) / S.GNSS_FILE
    path.write_text(path.read_text(encoding="utf-8").replace(",tx,", ",both,"), encoding="utf-8")
    with pytest.raises(S.SessionError, match="端点"):
        list(S.read_position_fixes(directory))


@pytest.mark.parametrize("kwargs, message", [
    (dict(utc="2026-09-19T01:00:00"), "UTC ではありません"),   # 現地時刻が混ざる
    (dict(pc_utc="昨日"), "ISO 8601"),
    (dict(diff_soln=2), "補正の印"),
    (dict(corr_age_code=16), "補正の印"),
    (dict(log_id=""), "元の生ログ"),
], ids=["受信機の時刻に時差なし", "PCの時刻が読めない", "補正の印が0か1でない",
        "齢の符号が4ビットに入らない", "元の生ログが空"])
def test_a_position_fix_that_breaks_the_columns_is_refused(tmp_path, kwargs, message):
    """位置の時系列の行は、書く前に時刻・補正の印・元の生ログを確かめること（何も書かずに止まる）。"""
    directory = S.create_session(tmp_path, _header())
    with pytest.raises(S.SessionError, match=message):
        S.append_position_fixes(directory, [_fix(), _fix(**kwargs)])
    assert list(S.read_position_fixes(directory)) == []


def test_header_is_written_atomically(tmp_path):
    """ヘッダの書き込みは一時ファイル経由＝途中の断片が `session.json` に現れない。

    書き込みの途中で落ちた状況を、`json.dump` を失敗させて作る。
    """
    directory = S.create_session(tmp_path, _header())
    before = (directory / S.HEADER_FILE).read_text(encoding="utf-8")

    def explode(*args, **kwargs):
        raise RuntimeError("書き込みの途中で落ちた")

    real_dump = json.dump
    json.dump = explode
    try:
        with pytest.raises(RuntimeError):
            S._write_json_atomic(directory / S.HEADER_FILE, {"session_id": "x"})
    finally:
        json.dump = real_dump

    assert (directory / S.HEADER_FILE).read_text(encoding="utf-8") == before
    # 一時ファイルも残らない（次の測定が「知らないファイル」を見つけないこと）
    assert not list(directory.glob(".session-*"))


# --- 後から足せない約束 ------------------------------------------------------


def test_position_may_be_a_timeseries_instead_of_a_constant(tmp_path):
    """端点の位置は `None`（＝サンプルごとの時系列で決まる構成）も許すこと。

    🔑 固定 2 点だけを前提にすると、機体で測るステージでデータモデルごと書き直しになる。
    """
    header = _header(tx=_endpoint("tx", position=None))
    directory = S.create_session(tmp_path, header)
    assert S.read_header(directory).tx.position is None


def test_time_average_and_spatial_average_live_in_different_places():
    """時間平均は設定側の件数、空間平均はサンプル側の置き場所の番号。

    ⚠️ 1 つの「平均サンプル数」に混ぜると、後から分けられない（量子化・雑音の平均は
    静止でよいが、マルチパスの平均は動かさないと得られない＝役割が違う）。
    """
    assert "integration_samples" in S.RadioSettings.__dataclass_fields__
    assert "spatial_slot" in S.RxSample.__dataclass_fields__
    assert "spatial_slot" not in S.RadioSettings.__dataclass_fields__
    assert "integration_samples" not in S.RxSample.__dataclass_fields__


def test_raw_values_survive_the_round_trip(tmp_path):
    """サンプルは生値のまま残ること（換算値で上書きしないこと）。"""
    directory = S.create_session(tmp_path, _header())
    S.append_rx_samples(directory, _samples(1))
    sample = next(iter(S.read_rx_samples(directory)))
    assert sample.rssi_raw == -140 and isinstance(sample.rssi_raw, int)


def test_to_dbm_does_not_apply_feeder_loss():
    """換算に給電線損を混ぜないこと。

    🔑 本体は残差を `predicted − (meas_dbm + feeder_loss_db)` で計算する＝給電線損は
    CSV の独立した列として渡すもの。ここで足すと**二重に効く**。
    """
    cal = _calibration()
    assert S.to_dbm(-140, cal) == pytest.approx(-140 * 0.5 - 96.0)


def test_censoring_threshold_is_part_of_the_provenance():
    """打ち切りのしきい値が刻印に在ること（後から「どの基準で切ったか」を辿れる）。"""
    assert "censor_min_receive_rate" in S.Provenance.__dataclass_fields__
    assert "censor_window_s" in S.Provenance.__dataclass_fields__


def test_target_kind_is_recorded():
    """既設回線か候補地点かを刻めること（phase 1 の成功例バイアスを後から補正する材料）。"""
    assert S.TARGET_KINDS == ("existing_link", "candidate_site")
    assert "target_kind" in S.SessionHeader.__dataclass_fields__


# --- 語彙と検証 --------------------------------------------------------------


def test_clas_height_requires_a_fix_solution(tmp_path):
    """高さの出どころが CLAS なら解の状態は Fix でなければ通らないこと。

    Float 以下では、誤差がデシメートル〜メートル級に戻ったまま、もっともらしい値として
    全サンプルに乗る（この層のずれは較正の判定そのものを誤らせる）。
    """
    bad = _endpoint("rx", position=_position(height_source="clas_fix", fix_state="float"))
    with pytest.raises(S.SessionError, match="clas_fix"):
        S.create_session(tmp_path, _header(rx=bad))

    good = _endpoint("rx", position=_position(height_source="clas_fix", fix_state="fix"))
    assert S.create_session(tmp_path, _header(rx=good)).is_dir()


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({"target_kind": "既設"}, "測定対象の種別"),
        ({"session_id": ""}, "session_id"),
    ],
)
def test_header_vocabulary_is_closed(tmp_path, kwargs, expected):
    """語彙の外の値・空の ID は保存しないこと（綴り違いが別の意味になるのを防ぐ）。"""
    with pytest.raises(S.SessionError, match=expected):
        S.create_session(tmp_path, _header(**kwargs))


@pytest.mark.parametrize("rate", [0.0, 1.5])
def test_censoring_threshold_must_be_a_receive_rate(tmp_path, rate):
    """しきい値は 0 より大きく 1 以下の受信率。

    0 は「全部欠けたウィンドウだけを打ち切りにする」＝一部だけ届いたウィンドウの**強いパケットだけが
    残った平均**が実測として本体に入る（楽観側へ偏る）。
    """
    provenance = S.Provenance(
        software_commit="0002066",
        geoid_model="GSIGEO2011",
        censor_min_receive_rate=rate,
        censor_window_s=10.0,
    )
    with pytest.raises(S.SessionError, match="打ち切りのしきい値"):
        S.create_session(tmp_path, _header(provenance=provenance))


@pytest.mark.parametrize("sens", [-131.0, -19.0, 0.0])
def test_sensitivity_must_be_a_plausible_level(tmp_path, sens):
    """受信感度は本体が受け付ける範囲（−130〜−20 dBm）でなければ保存しないこと。

    🔑 この値はそのまま打ち切りの「〜未満」として本体へ渡る文面になる＝既定の 0 や
    符号の取り違えを通すと、**もっともらしい文面のまま嘘の下限**が帳票に載る。
    """
    bad = _endpoint("rx", radio=S.RadioSettings(**{
        **{f: getattr(_radio(), f) for f in S.RadioSettings.__dataclass_fields__},
        "sensitivity_dbm": sens,
    }))
    with pytest.raises(S.SessionError, match="受信感度"):
        S.create_session(tmp_path, _header(rx=bad))


def test_antenna_gain_and_feeder_loss_are_separate_fields():
    """アンテナ利得と給電線損を同じ欄にまとめないこと。

    ⚠️ 本体の予測は利得をモデルに持ち、給電線損は持たない（残差の式が別に引く）＝
    1 つに畳むと、どちらの向きで効かせるかを後から決められない。
    """
    assert "antenna_gain_dbi" in S.Endpoint.__dataclass_fields__
    assert "feeder_loss_db" in S.Endpoint.__dataclass_fields__


def test_measurement_config_id_is_required(tmp_path):
    """測定構成 ID が空のセッションは作れないこと。

    これが無いと「ケーブルが 1 本傷んでいた」と後で分かったときに、そのサンプルだけを
    隔離できず全部捨てるしかない。
    """
    with pytest.raises(S.SessionError, match="測定構成 ID"):
        S.create_session(tmp_path, _header(tx=_endpoint("tx", measurement_config_id="")))


def test_the_tx_has_no_sensitivity_and_the_rx_must_have_one(tmp_path):
    """TX は受けないので受信感度を持たせない（値があると、どこかで RX の感度と取り違えて
    「感度以下（〜未満）」の文面に乗り得る）。RX は必須（打ち切りの文面になる）。"""
    with pytest.raises(S.SessionError, match="TX に受信感度"):
        S.create_session(tmp_path, _header(tx=_endpoint("tx", radio=_radio())))
    with pytest.raises(S.SessionError, match="受信感度が範囲の外"):
        S.create_session(tmp_path, _header(rx=_endpoint("rx", radio=_radio(sensitivity_dbm=None))))


def test_roles_are_not_swapped(tmp_path):
    """TX の欄に RX の端点を入れたら落ちること（取り違えは値の意味ごと入れ替わる）。"""
    with pytest.raises(S.SessionError, match="tx"):
        S.create_session(tmp_path, _header(tx=_endpoint("rx")))


def test_existing_session_is_never_reused(tmp_path):
    """同じ session_id のフォルダには作らないこと（追記のみの器に別の測定が混ざる）。"""
    S.create_session(tmp_path, _header())
    with pytest.raises(S.SessionError, match="既に"):
        S.create_session(tmp_path, _header())


def test_unknown_schema_version_is_refused(tmp_path):
    """知らない形式の版を黙って読まないこと。"""
    directory = S.create_session(tmp_path, _header())
    path = directory / S.HEADER_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema_version"] = S.SCHEMA_VERSION + 1
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(S.SessionError, match="セッション形式の版"):
        S.read_header(directory)


def test_schema_6_is_read_as_920(tmp_path):
    """形式 6（920 MHz だけだった）は帯域 920・レート 0・ブロック 0 を補って今の版として読むこと。"""
    directory = S.create_session(tmp_path, _header())
    path = directory / S.HEADER_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema_version"] = 6
    for key in ("tx", "rx"):
        radio = payload[key]["radio"]
        del radio["band"], radio["rate_kbps"], radio["block_ms"]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    header = S.read_header(directory)
    assert header.schema_version == S.SCHEMA_VERSION
    assert (header.rx.radio.band, header.rx.radio.rate_kbps) == ("920", 0)
    assert header.tx.radio.block_ms == 0


def test_schema_7_is_read_as_one_band(tmp_path):
    """形式 7（1 帯域だけだった）はブロック 0（交互に送らない）を補って今の版として読むこと。
    帯域は書いてあるものを使う（920 に書き換えない）。"""
    tx = _endpoint("tx", radio=_radio_2400(None))
    rx = _endpoint("rx", radio=_radio_2400(-98.0))
    directory = S.create_session(tmp_path, _header(tx=tx, rx=rx))
    path = directory / S.HEADER_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema_version"] = 7
    for key in ("tx", "rx"):
        del payload[key]["radio"]["block_ms"]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    header = S.read_header(directory)
    assert header.schema_version == S.SCHEMA_VERSION
    assert (header.tx.radio.band, header.tx.radio.block_ms) == ("2400", 0)


def test_schema_8_without_block_is_refused(tmp_path):
    """今の版でブロック長が欠けたヘッダは読まないこと（黙って 0＝1 帯域と読むと、交互に送った
    セッションの時刻と番号の対応が狂ったまま集計される）。"""
    directory = S.create_session(tmp_path, _header())
    path = directory / S.HEADER_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["tx"]["radio"]["block_ms"]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(S.SessionError, match="項目が足りません"):
        S.read_header(directory)


def test_block_is_accepted_on_the_tx(tmp_path):
    """TX が交互に送る（ブロック 10 秒）セッションを作れること。"""
    tx = _endpoint("tx", radio=replace(_radio(sensitivity_dbm=None), block_ms=10000))
    directory = S.create_session(tmp_path, _header(tx=tx))
    assert S.read_header(directory).tx.radio.block_ms == 10000


@pytest.mark.parametrize("block_ms, message", [
    (999, "ブロック長が範囲の外"),
    (60001, "ブロック長が範囲の外"),
])
def test_block_must_be_in_the_firmware_range(tmp_path, block_ms, message):
    """ブロック長はファームが受ける範囲（1000〜60000 ms）か 0 であること。"""
    tx = _endpoint("tx", radio=replace(_radio(sensitivity_dbm=None), block_ms=block_ms))
    with pytest.raises(S.SessionError, match=message):
        S.create_session(tmp_path, _header(tx=tx))


def test_block_must_hold_one_cycle(tmp_path):
    """ブロック長が送信間隔より短い組は作れないこと（1 ブロックに 1 周期も入らず番号が進まない）。"""
    tx = _endpoint("tx", radio=replace(_radio(sensitivity_dbm=None), tx_interval_ms=5000, block_ms=4000))
    with pytest.raises(S.SessionError, match="送信間隔"):
        S.create_session(tmp_path, _header(tx=tx))


def test_the_rx_has_no_block(tmp_path):
    """RX は送らないのでブロック長を持たせないこと（値があると TX の設定を取り違えて読んだ形）。"""
    rx = _endpoint("rx", radio=replace(_radio(sensitivity_dbm=-98.0), block_ms=10000))
    with pytest.raises(S.SessionError, match="RX の無線設定に送信のブロック長"):
        S.create_session(tmp_path, _header(rx=rx))


def _radio_2400(sensitivity_dbm: float | None) -> S.RadioSettings:
    return replace(_radio(sensitivity_dbm=sensitivity_dbm),
                   band="2400", air_sf=0, air_bw_khz=0, rate_kbps=1000)


def test_tx_and_rx_must_share_the_band(tmp_path):
    """TX と RX の帯域が違うセッションは作れないこと（1 つのセッションは 1 帯域）。"""
    with pytest.raises(S.SessionError, match="帯域が違います"):
        S.create_session(tmp_path, _header(rx=_endpoint("rx", radio=_radio_2400(-98.0))))


def test_2400_session_is_accepted(tmp_path):
    """2.4 GHz（チャネル 1〜13・レートあり・920 の欄は 0）のセッションを作れること。"""
    tx = _endpoint("tx", radio=_radio_2400(None))
    rx = _endpoint("rx", radio=_radio_2400(-98.0))
    directory = S.create_session(tmp_path, _header(tx=tx, rx=rx))
    assert S.read_header(directory).tx.radio.band == "2400"


@pytest.mark.parametrize("band,changes,match", [
    ("920", dict(channel=7), "チャネル"),
    ("2400", dict(channel=0), "チャネル"),
    ("2400", dict(channel=14), "チャネル"),
    ("920", dict(rate_kbps=1000), "rate_kbps"),
    ("2400", dict(air_sf=7), "air_sf"),
    ("920", dict(band="5800"), "帯域"),
])
def test_band_specific_fields_are_checked(tmp_path, band, changes, match):
    """帯域ごとのチャネルの範囲と、その帯域に無い欄が 0 であることを確かめること。"""
    base = _radio(sensitivity_dbm=-98.0) if band == "920" else _radio_2400(-98.0)
    with pytest.raises(S.SessionError, match=match):
        S.create_session(tmp_path, _header(rx=_endpoint("rx", radio=replace(base, **changes))))


def test_unknown_fields_are_not_silently_dropped(tmp_path):
    """知らない項目を黙って捨てないこと（新しい版で足した項目を読み落とさない）。"""
    directory = S.create_session(tmp_path, _header())
    path = directory / S.HEADER_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["tx"]["polarization"] = "vertical"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(S.SessionError, match="polarization"):
        S.read_header(directory)


def test_the_helper_is_not_bundled_with_the_main_app():
    """本体の配布物に `apps/` が混ざらないこと（対で置く「無いことの検査」）。

    ⚠️ いま入っていないのは、配布の道具がこのアプリを引いていないからで、守っている
    からではない。⇒ 同梱一覧に名前が出たら落ちる形で固定する（別アプリを配るなら
    その版で**意図して**この検査を書き換える）。

    4.0 ステージ11a で旧画面の `radiosim.spec` を消した＝見る先を新しい画面の配布の
    道具（`buildtools/build_link.py` の `package_sources()`）へ移した。
    """
    import importlib.util                                      # noqa: PLC0415

    script = Path(__file__).resolve().parent.parent / "buildtools" / "build_link.py"
    spec = importlib.util.spec_from_file_location("build_link_for_field", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    bundled = module.package_sources()
    assert bundled, "同梱する包みを 1 つも読めていない（走査が壊れた）"
    for name, folder in bundled:
        assert name != "apps" and "apps" not in Path(folder).parts, (
            f"build_link.py が apps/ を同梱しようとしている: {name}={folder}。"
            "実測補助は本体とは別のアプリで、本体の配布物には入らない。"
        )


def test_sample_columns_must_match(tmp_path):
    """サンプル CSV の列が違えば読まないこと。"""
    directory = S.create_session(tmp_path, _header())
    (directory / S.SAMPLES_FILE).write_text("seq,rssi_raw\n1,-140\n", encoding="utf-8")
    with pytest.raises(S.SessionError, match="列が違います"):
        list(S.read_rx_samples(directory))


# --- 操作の記録（置き場所の区切り） --------------------------------------------


def _ev(kind: str, second: int, slot: int = S.MOVING_SLOT) -> S.Event:
    return S.Event(f"2026-09-19T01:00:{second:02d}.000000Z", kind, slot)


def test_a_well_formed_sequence_of_operations_passes():
    S.validate_events([
        _ev("place", 0, 0), _ev("move", 10), _ev("place", 20, 1), _ev("stop", 30),
    ])


@pytest.mark.parametrize("events, message", [
    ([_ev("move", 0), _ev("stop", 1)], "place で始まって"),
    ([_ev("place", 0, 0), _ev("place", 1, 1), _ev("stop", 2)], "続いて"),
    ([_ev("place", 0, 0), _ev("move", 1), _ev("place", 2, 0), _ev("stop", 3)], "使い回し"),
    ([_ev("place", 0, 0), _ev("stop", 1), _ev("move", 2)], "stop の後"),
    ([_ev("place", 5, 0), _ev("stop", 4)], "戻って"),
    ([_ev("place", 0, 0), _ev("move", 1, 3), _ev("stop", 2)], "番号が付いて"),
    ([_ev("place", 0, 0)], "stop で終わって"),
    ([], "記録がありません"),
])
def test_a_broken_sequence_of_operations_is_refused(events, message):
    """崩れた並びからウィンドウを作らないこと（区切りを決める材料なので）。

    とくに**置き場所の番号の使い回し**＝同じ番号が 2 か所を指すと、後からどちらの
    場所の値か分からない。
    """
    with pytest.raises(S.SessionError, match=message):
        S.validate_events(events)


def test_an_unfinished_sequence_is_allowed_while_measuring():
    S.validate_events([_ev("place", 0, 0), _ev("move", 1)], finished=False)
    S.validate_events([], finished=False)


def test_times_must_be_utc():
    """時差の無い時刻（PC の現地時刻）を受け付けないこと＝9 時間ずれたまま対応づく。"""
    with pytest.raises(S.SessionError, match="UTC"):
        S.parse_utc("2026-09-19T10:00:00")
    with pytest.raises(S.SessionError, match="UTC"):
        S.parse_utc("2026-09-19T10:00:00+09:00")
    assert S.parse_utc(S.format_utc(S.parse_utc("2026-09-19T01:00:00Z"))).hour == 1


def test_an_event_that_breaks_the_order_is_not_appended(tmp_path):
    """追記の前に、それまでの並びに続けて約束を通るか見ること（書いてから気づかない）。"""
    directory = S.create_session(tmp_path, _header())
    S.append_event(directory, _ev("place", 0, 0))
    with pytest.raises(S.SessionError):
        S.append_event(directory, _ev("place", 1, 1))
    assert [e.kind for e in S.read_events(directory)] == ["place"]
