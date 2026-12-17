"""
ground_reflection.py
=====================
地面反射（2波干渉）の**振幅の包絡線**だけを持つ層。純粋計算のみ・副作用ゼロ。

🔑 **受信電力そのものには一切混ぜない**（ロードマップ 3.4 決定）＝ヌルの「位置」は
GCS/アンテナ高が数十cm動くだけで総取っ替えになり、10mメッシュのDEMで当てるのは
原理的に不可能（`experiments/phase0_two_ray.py` の結論）。予測してよいのは
「振幅がどれだけ振れ得るか」という**幅**だけ。

式の出典は `experiments/phase0_two_ray.py`（2026-07-26・段階0の机上検証）と同じ:
  - 平面大地の鏡面反射点・擦過角
  - Ament の粗面低減 rho_s = exp(-2*(2*pi*sigma*sin(psi)/lambda)**2)
  - レイリーの粗度基準 sigma < lambda/(8*sin(psi))

`core/diffraction.py`（B-130 分割）と同じ位置づけの独立モジュール。3.4 ステージ4
では `models.py` から呼ばない・再輸出もしない＝配線は帳票の面（ステージ6）で行う。
"""
import math
from dataclasses import dataclass

import numpy as np

from core import calc_profile
from core.assumptions import GUARD, Assumption

C_LIGHT: float = 299_792_458.0

#: 乾いた地面・水平偏波の擦過入射における反射係数の代表値（|Gamma|）。
#: `experiments/phase0_two_ray.py` と同じ値（2026-07-26 決定の運用値）。
GAMMA0: float = 0.95

#: 反射点から両端までの距離がこれ未満なら「幅」を出さない [m]。
#: 🔑 **判断根拠**＝ロードマップの「ドローンのように反射点が端に寄る幾何
#: （GCS前方3〜80m）は10mメッシュDEMで分解できない」に対応する下限。
#: 200m は該当帯（〜80m）から十分離れており、後述の ~100m デトレンドウィンドウが
#: 経路の外にはみ出さない余裕も持つ（判断は経験則・数値ではなく文献値ではない）。
MIN_ARM_M: float = 200.0

#: sigma_h を推定するデトレンドウィンドウの半幅 [m]（`experiments/phase0_two_ray.py` の
#: 実 DEM 粗さ測定と同じ ~100m ウィンドウ）。
SIGMA_WINDOW_HALF_M: float = 50.0

#: 破壊的側（ヌル）の頭打ち [dB]。無限大は「参考値」として意味を持たない
#: （植生減衰の上限45dBと同じ考え方＝頭打ちが無いと極端な数字が独り歩きする）。
NULL_DEPTH_CAP_DB: float = 40.0

#: 建設的側（2波が完全同相のときの物理上限）[dB] = 20*log10(1+1)。
#: ⚠️ **粗さに依らず固定**＝同相条件が成立する位置を予測することは、まさに
#: 「予測してはいけないヌルの位置」と同じ問題なので、粗さで割り引かない
#: 絶対上限をそのまま出す（destructive 側は逆に粗さで見積もる＝非対称は意図的）。
CONSTRUCTIVE_GAIN_DB: float = 6.0

#: 式の前提（I-239・器と 3 値の意味は `core/assumptions.py`）。
ASSUMPTIONS: tuple[Assumption, ...] = (
    Assumption("arms_resolvable", "反射点から両端まで `MIN_ARM_M` 以上（端へ寄る反射点は 10m の DEM で分解できない）",
               GUARD, ("MIN_ARM_M",), "tests/test_ground_reflection.py::test_reflection_near_end_returns_none"),
    # 🔑 **v2 以降（既定を含む）は入口で確かめる**（`envelope_for_link`＝回折損 > 0 なら出さない・B-338）。
    # ⚠️ v1（3.x のプロジェクトを当時の数字で開く旧方式）は遮蔽を見ずに出す＝旧方式の再現として
    # 意図して残す。製品の既定が v1 へ戻ったら open に戻す
    # ＝`tests/test_model_preconditions.py::TestTwoRayEnvelopePreconditions
    # ::test_the_declaration_follows_the_default_profile` が赤で知らせる。
    Assumption("both_rays_unobstructed", "直接波と反射波がどちらも地形に遮られない（2 波の干渉は両方が届く経路の話）",
               GUARD, ("envelope_for_link",),
               "tests/test_model_preconditions.py::TestTwoRayEnvelopePreconditions"
               "::test_no_envelope_on_a_blocked_path",
               issue="B-338", origin="`experiments/phase0_two_ray.py`＝ドローン（機体は上空で直接波は常に届く）"),
    # 🔑 **既定の v3 は入口で確かめる**（`flat_ground_holds`・B-434）＝外れた回線は包絡線を出さず、
    # 刻印 `reflection_off_plane` で「見積もれない」と名乗る。⚠️ v1・v2（前の版のファイルを当時の
    # 数字で開く旧方式）は地形の起伏を見ずに出す＝旧方式の再現として意図して残す。製品の既定が
    # v2 以前へ戻ったら OPEN に戻す＝`tests/test_model_preconditions.py::TestTwoRayEnvelopePreconditions
    # ::test_the_flat_ground_declaration_follows_the_default_profile` が赤で知らせる。
    Assumption("reflection_ground_is_flat",
               "反射点の地面が、両端の地面を結ぶ直線から低いほうのアンテナ高以上は外れない"
               "（平面大地の反射点と擦過角が実際の地形で成り立つ）",
               GUARD, ("flat_ground_holds",),
               "tests/test_ground_reflection.py::TestFlatGround::test_a_valley_crossing_gets_no_envelope_in_v3",
               issue="B-434", origin="`experiments/phase0_two_ray.py`＝ドローン（反射面は地上局の前の平らな地面）"),
)


@dataclass
class TwoRayEnvelope:
    """1回線ぶんの地面反射（2波干渉）振幅包絡線。"""
    frac:                 float   # 反射点の経路上の位置（TX=0.0〜RX=1.0）
    sigma_h_m:            float   # DEM から自動推定した地表のうねり（RMS）[m]
    grazing_deg:          float   # 擦過角 [deg]
    roughness:            str     # "smooth" | "rough"（レイリー粗度基準との比較）
    null_depth_db:        float   # 破壊的側の振幅低下の見積り [dB]（0〜40）
    constructive_gain_db: float   # 建設的側の物理上限 [dB]（固定 6.0）


def specular_point(dist_m: float, h_near: float, h_far: float) -> tuple[float, float]:
    """平面大地の鏡面反射点までの水平距離 [m]（`h_near` 側から測る）と擦過角 [rad]。"""
    d1 = dist_m * h_near / (h_near + h_far)
    psi = math.atan((h_near + h_far) / dist_m)
    return d1, psi


def rayleigh_sigma_max(psi: float, lam: float) -> float:
    """鏡面反射が成立する粗さの上限 [m]（レイリーの粗度基準）。"""
    return lam / (8.0 * math.sin(psi))


def specular_reduction(sigma_m: float, psi: float, lam: float) -> float:
    """粗面による鏡面成分の低減係数 rho_s（Ament）。"""
    g = (2.0 * math.pi * sigma_m * math.sin(psi)) / lam
    return math.exp(-2.0 * g * g)


def null_depth_db(gamma_eff: float) -> float:
    """実効反射係数 |Gamma_eff| のときのヌルの深さ [dB]（直接波を 0dB 基準）。"""
    residual = abs(1.0 - abs(gamma_eff))
    if residual <= 0.0:
        return float("inf")
    return -20.0 * math.log10(residual)


def detrended_rms(x: np.ndarray, values: np.ndarray) -> float:
    """一次傾斜を除いた残差の RMS [m]（区間の「うねり」＝ sigma_h）。

    ⚠️ **`x` は標本の連番ではなく実距離**（B-234）＝標本は等間隔とは限らない
    （B-150）ので、標本の並び順を等間隔と仮定して `np.arange(n)` を回帰の
    x 軸にすると、完全な直線斜面（平面）でも間隔の粗密が傾きの誤差として
    residual に漏れ、RMS が偽の粗さを示す。
    """
    n = len(values)
    if n < 3:
        return 0.0
    x = np.asarray(x, dtype=float)
    mean_x = x.mean()
    mean_y = float(values.mean())
    sxx = float(np.sum((x - mean_x) ** 2))
    if sxx <= 0.0:
        return 0.0
    sxy = float(np.sum((x - mean_x) * (values - mean_y)))
    slope = sxy / sxx
    res = values - (mean_y + slope * (x - mean_x))
    return float(np.sqrt(np.mean(res ** 2)))


def compute_two_ray_envelope(
    terrain,
    h_tx: float,
    h_rx: float,
    freq_mhz: float,
) -> "TwoRayEnvelope | None":
    """固定回線（両端に高さがある）を前提に、地面反射の振幅包絡線を見積もる。

    ⚠️ **ドローンのように反射点が端へ寄る幾何は対象外**＝`MIN_ARM_M` 未満なら
    `None` を返す（RadioSim for Drone 側は地表種別をユーザーが選ぶ別実装になる）。

    Args:
        terrain:  `models.TerrainProfile`（`raw_elevs` / `d_km_axis` / `horiz_dist_km` を使う）
        h_tx:     TX アンテナの地上高 [m]
        h_rx:     RX アンテナの地上高 [m]
        freq_mhz: 周波数 [MHz]
    """
    dist_m = float(terrain.horiz_dist_km) * 1000.0
    if dist_m <= 0.0 or h_tx <= 0.0 or h_rx <= 0.0:
        return None

    d1, psi = specular_point(dist_m, float(h_tx), float(h_rx))
    d2 = dist_m - d1
    if d1 < MIN_ARM_M or d2 < MIN_ARM_M:
        return None
    if psi <= 0.0:
        return None

    lam = C_LIGHT / (float(freq_mhz) * 1e6)

    # 反射点周辺 ±SIGMA_WINDOW_HALF_M の標本から sigma_h を自動推定する。
    # ⚠️ 標本は等間隔とは限らない（B-150）ので、距離ウィンドウで選ぶ（インデックスウィンドウは使わない）。
    d_m_axis = np.asarray(terrain.d_km_axis, dtype=float) * 1000.0
    in_window = np.abs(d_m_axis - d1) <= SIGMA_WINDOW_HALF_M
    window_x = d_m_axis[in_window]
    window_elevs = np.asarray(terrain.raw_elevs, dtype=float)[in_window]
    valid = ~np.isnan(window_elevs)
    window_x = window_x[valid]
    window_elevs = window_elevs[valid]
    if len(window_elevs) < 3:
        return None
    sigma_h_m = detrended_rms(window_x, window_elevs)

    sigma_max = rayleigh_sigma_max(psi, lam)
    roughness = "smooth" if sigma_h_m < sigma_max else "rough"

    rho_s = specular_reduction(sigma_h_m, psi, lam)
    gamma_eff = GAMMA0 * rho_s
    depth_db = min(null_depth_db(gamma_eff), NULL_DEPTH_CAP_DB)

    return TwoRayEnvelope(
        frac                 = d1 / dist_m,
        sigma_h_m            = sigma_h_m,
        grazing_deg          = math.degrees(psi),
        roughness            = roughness,
        null_depth_db        = depth_db,
        constructive_gain_db = CONSTRUCTIVE_GAIN_DB,
    )


def ground_departure_m(terrain, frac: float) -> float:
    """反射点の地面が、両端の地面を結ぶ直線からどれだけ外れるか [m]（上が正・B-434）。

    地面は曲率を足した標高（`elevs_with_curve`＝植生を含まない・`nan` を持たない）＝平面大地の
    式は「両端のアンテナ高が反射面からの高さ」と置くので、地球のふくらみも反射面の外れに数える。
    """
    d_m = np.asarray(terrain.d_km_axis, dtype=float) * 1000.0
    ground = np.asarray(terrain.elevs_with_curve, dtype=float)
    at_point = float(np.interp(float(frac) * d_m[-1], d_m, ground))
    chord = float(ground[0]) + (float(ground[-1]) - float(ground[0])) * float(frac)
    return at_point - chord


def flat_ground_holds(terrain, h_tx: float, h_rx: float, frac: float) -> bool:
    """平らな地面の前提が、この回線の反射点で成り立つか（v3・B-434）。

    🔑 **しきい値＝低いほうのアンテナ高**（2026-12-18 経営者の選択）＝反射点の地面が両端の地面を
    結ぶ直線からそれ以上外れると、反射点と擦過角を両端の地上高だけで決める式
    （`specular_point`）の幾何が、実際の地形と別物になる（谷を越える回線は谷底から数百 m 上を
    通るのに、地上高 10 m ですれすれに当たる反射として数える）。
    測り＝`issue_evidence/B-434_05_flatness_probe.py`（B-434 の回線 −360 m・ゴールデンで包絡線の
    出る 2 本は +4.9 m／−5.5 m＝アンテナ高 20 m／15 m の内側）。
    """
    departure = ground_departure_m(terrain, frac)
    return math.isfinite(departure) and abs(departure) < min(float(h_tx), float(h_rx))


@dataclass(frozen=True)
class ReflectionAssessment:
    """製品の口の答え＝包絡線と、平らな地面の前提の外で出さなかったか。"""
    envelope:  "TwoRayEnvelope | None"
    off_plane: bool = False   # 前提の外で出さなかった（v3・B-434＝刻印 `reflection_off_plane` で名乗る）


def assess_link(
    terrain,
    h_tx: float,
    h_rx: float,
    freq_mhz: float,
    *,
    diff_loss_db: float,
    profile: str,
) -> ReflectionAssessment:
    """製品の口＝計算の方式に従って、1 本の回線の包絡線を出すか決める（B-338・B-434）。

    🔴 **v2 以降は直接波が地形に遮られた経路（回折損 > 0）で出さない**＝2 波の干渉は直接波と
    反射波が両方届く経路の話。遮られた経路で幅を出すと、前提の成り立たない数字が感度表に
    載り、1 本の回線の帳票では「地面反射は含まない」の開示まで外れる。
    🔴 **v3 は反射点の地面が平らでない経路でも出さず、`off_plane` で知らせる**（B-434）＝
    呼び手は刻印で「見積もれない」と名乗る（「幅を消したので成立」と読ませない）。
    v1 は 3.4〜3.9.x の方式のまま＝遮蔽を見ない（旧プロジェクトを当時の数字で開く）。

    ⚠️ `off_plane` は**式が幅を出せたのに前提で止めた回線だけ**＝腕が短い（`MIN_ARM_M`）・
    遮られた経路は前からの扱いのまま（刻印を増やさない）。

    Args:
        diff_loss_db: 基準の回折損 [dB]（`models.calculate_propagation` の `diff_loss`）。
        profile:      計算のプロファイル（`core.calc_profile`）。
    """
    if calc_profile.two_ray_needs_clear_path(profile) and diff_loss_db > 0.0:
        return ReflectionAssessment(None)
    envelope = compute_two_ray_envelope(terrain, h_tx, h_rx, freq_mhz)
    if (envelope is not None and calc_profile.checks_reflection_plane(profile)
            and not flat_ground_holds(terrain, h_tx, h_rx, envelope.frac)):
        return ReflectionAssessment(None, off_plane=True)
    return ReflectionAssessment(envelope)


def envelope_for_link(
    terrain,
    h_tx: float,
    h_rx: float,
    freq_mhz: float,
    *,
    diff_loss_db: float,
    profile: str,
) -> "TwoRayEnvelope | None":
    """`assess_link` の包絡線だけ（感度表＝帳票の面が引く）。"""
    return assess_link(terrain, h_tx, h_rx, freq_mhz,
                       diff_loss_db=diff_loss_db, profile=profile).envelope
