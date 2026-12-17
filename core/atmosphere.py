"""
core/atmosphere.py
==================
降雨減衰（ITU-R P.838-3）と大気減衰（ITU-R P.676-13 Annex 2・簡易式）。純関数・numpy も使わない。

🔑 **`core/models.py` から割った**（Link 1.1 ステージ1・分割の閾値＝`tests/test_repo_hygiene.py`）。
`models` が名前を再輸出する＝`models.calculate_rain_loss` / `models.RAIN_MIN_GHZ` などは今までどおり動く。
🔴 範囲の定数は**刻印（`models.scope_notes`）と同じもの**を指す＝式と開示が別々に動かない。
"""
import bisect
import math

#: 降雨減衰（P.838-3）を計算する下限 [GHz]。これ未満は 0 dB として扱う。
RAIN_MIN_GHZ: float = 1.0

#: P.838-3 の係数表が持つ上限 [GHz]。これを超える周波数は**端値でクランプ**する
#: ＝内挿ではなく外挿なので、刻印の対象。
RAIN_TABLE_MAX_GHZ: float = 40.0

#: 大気減衰（P.676-13 Annex 2）の有効範囲 [GHz]。下側の外は 0 dB として扱う。
GAS_RANGE_GHZ: tuple[float, float] = (1.0, 350.0)


# ============================================================
# 降雨減衰  ITU-R P.838-3
# ============================================================

# 係数テーブル (freq_GHz, kH, aH, kV, aV)
# 出典: ITU-R P.838-3 Table 1 & 2（水平・垂直偏波）
# 対数補間用に log10(freq) を使う
_P838_TABLE: list[tuple] = [
    #  GHz      kH        aH       kV        aV
    (  1.0, 0.0000387, 0.912,  0.0000352, 0.880),
    (  2.0, 0.000154,  0.963,  0.000138,  0.923),
    (  4.0, 0.000650,  1.121,  0.000591,  1.075),
    (  6.0, 0.00175,   1.308,  0.00155,   1.265),
    (  7.0, 0.00301,   1.332,  0.00265,   1.312),
    (  8.0, 0.00454,   1.327,  0.00395,   1.310),
    ( 10.0, 0.0101,    1.276,  0.00887,   1.264),
    ( 12.0, 0.0188,    1.217,  0.0168,    1.200),
    ( 15.0, 0.0367,    1.154,  0.0335,    1.128),
    ( 20.0, 0.0751,    1.099,  0.0691,    1.065),
    ( 25.0, 0.124,     1.061,  0.113,     1.030),
    ( 30.0, 0.187,     1.021,  0.167,     1.000),
    ( 35.0, 0.263,     0.979,  0.233,     0.963),
    ( 40.0, 0.350,     0.939,  0.310,     0.929),
]


def _p838_coeffs(freq_mhz: float) -> tuple[float, float]:
    """
    P.838-3 の係数 k, α を対数補間で返す（水平偏波固定）。
    範囲外は端値でクランプ。
    """
    freq_ghz = freq_mhz / 1000.0
    freqs = [r[0] for r in _P838_TABLE]

    if freq_ghz <= freqs[0]:
        row = _P838_TABLE[0]
        return row[1], row[2]
    if freq_ghz >= freqs[-1]:
        row = _P838_TABLE[-1]
        return row[1], row[2]

    # 対数補間
    idx = bisect.bisect_left(freqs, freq_ghz)
    f0, kH0, aH0 = freqs[idx-1], _P838_TABLE[idx-1][1], _P838_TABLE[idx-1][2]
    f1, kH1, aH1 = freqs[idx],   _P838_TABLE[idx][1],   _P838_TABLE[idx][2]

    t = math.log10(freq_ghz / f0) / math.log10(f1 / f0)
    k = 10 ** (math.log10(kH0) + t * (math.log10(kH1) - math.log10(kH0)))
    a = aH0 + t * (aH1 - aH0)
    return k, a


def calculate_rain_loss(
    freq_mhz: float,
    slant_dist_km: float,
    rain_rate: float,
) -> float:
    """
    降雨減衰 [dB]（ITU-R P.838-3）。

    Args:
        freq_mhz     : 周波数 [MHz]
        slant_dist_km: スラント距離 [km]
        rain_rate    : 降雨率 [mm/h]（0 なら 0 dB を返す）

    Notes:
        - 偏波: 水平（H）固定。
                H は V より減衰が大きい傾向があり、
                スクリーニング用途では安全側の推定になる。
                V 列は _P838_TABLE に定義済みだが現在未使用。
        - 等価路程長補正: 地上短距離用途では d_eff = d_slant で近似
        - 1 GHz 未満: 降雨減衰は実用上無視できるため 0 dB
          （下限は `RAIN_MIN_GHZ`＝**刻印 `scope_notes` と同じ定数**）
    """
    if rain_rate <= 0.0 or freq_mhz < RAIN_MIN_GHZ * 1000.0:
        return 0.0
    k, alpha = _p838_coeffs(freq_mhz)
    gamma_r  = k * (rain_rate ** alpha)   # 比減衰量 [dB/km]
    return float(gamma_r * slant_dist_km)


# ============================================================
# 大気減衰  ITU-R P.676-13 Annex 2（簡易式）
# ============================================================

def calculate_gas_loss(
    freq_mhz: float,
    slant_dist_km: float,
    temperature_c: float = 20.0,
    water_vapor_density: float = 7.5,
) -> float:
    """
    大気減衰 [dB]（ITU-R P.676-13 Annex 2 簡易式）。

    酸素吸収と水蒸気吸収の比減衰量を計算し、スラント距離をかける。

    Args:
        freq_mhz            : 周波数 [MHz]
        slant_dist_km       : スラント距離 [km]
        temperature_c       : 気温 [℃]（デフォルト 20℃）
        water_vapor_density : 水蒸気密度 [g/m³]（デフォルト 7.5 g/m³）

    Notes:
        - 有効範囲: 1〜350 GHz（P.676-13 Annex 2）＝`GAS_RANGE_GHZ`
          （**刻印 `scope_notes` と同じ定数**）
        - 1 GHz 未満は誤差が大きくなるため 0 dB を返す
        - 60 GHz 付近の酸素吸収ピーク（約 15 dB/km）も再現する
    """
    freq_ghz = freq_mhz / 1000.0
    if freq_ghz < GAS_RANGE_GHZ[0]:
        return 0.0

    T  = temperature_c + 273.15   # 絶対温度 [K]
    p  = 1013.25                   # 標準大気圧 [hPa]
    rho = water_vapor_density      # 水蒸気密度 [g/m³]

    # ── 酸素吸収（P.676-13 Annex 2 式 (3)）──────────────────────
    f  = freq_ghz
    r_p = p / 1013.25
    r_t = 288.15 / T

    # 式 (3a)
    # NOTE: (54.0 - f) は f > 54 GHz で負になるため abs() で実数化する。
    #       P.676-13 Annex 2 の経験式は 54 GHz 付近の酸素吸収ピークを
    #       近似するもので、高周波側では絶対値を取るのが正しい扱い。
    gamma_O2 = (
        (7.2 * r_t**2.8) / (f**2 + 0.34 * r_p**2 * r_t**1.6)
        + (0.62 * _xi3(r_p)) / (abs(54.0 - f) ** (1.16 * _xi1(r_p)) + 0.83 * _xi2(r_p))
    ) * f**2 * r_p**2 * r_t**3 * 1e-3

    # ── 水蒸気吸収（P.676-13 Annex 2 式 (4)）───────────────────
    eta1 = 0.955 * r_p * r_t**0.68 + 0.006 * rho
    eta2 = 0.735 * r_p * r_t**0.50 + 0.0353 * r_t**4 * rho

    gamma_H2O = (
        (3.98 * eta1 * math.exp(2.23 * (1 - r_t)))
        / ((f - 22.235)**2 + 9.42 * eta1**2) * _g(f, 22.0)
        + (11.96 * eta1 * math.exp(0.7 * (1 - r_t)))
        / ((f - 183.310)**2 + 11.14 * eta1**2)
        + (0.081 * eta1 * math.exp(6.44 * (1 - r_t)))
        / ((f - 321.226)**2 + 6.29 * eta1**2)
        + (3.66 * eta1 * math.exp(1.6 * (1 - r_t)))
        / ((f - 325.153)**2 + 9.22 * eta1**2)
        + (25.37 * eta1 * math.exp(1.09 * (1 - r_t)))
        / ((f - 380.0)**2 + 1e-6)
        + (17.4 * eta1 * math.exp(1.46 * (1 - r_t)))
        / ((f - 448.0)**2 + 1e-6)
        + (844.6 * eta1 * math.exp(0.17 * (1 - r_t)))
        / ((f - 557.0)**2 + 1e-6) * _g(f, 557.0)
        + (290.0 * eta1 * math.exp(0.41 * (1 - r_t)))
        / ((f - 752.0)**2 + 1e-6) * _g(f, 752.0)
        + (8.3328e4 * eta2 * math.exp(0.99 * (1 - r_t)))
        / ((f - 1780.0)**2 + 1e-6) * _g(f, 1780.0)
    ) * f**2 * r_t**2.5 * rho * 1e-4

    gamma_total = max(0.0, gamma_O2) + max(0.0, gamma_H2O)
    return float(gamma_total * slant_dist_km)


def _xi1(r_p: float) -> float:
    return _phi(r_p, 1.0, 0.0717, -1.8132, 0.0156, -1.6515)

def _xi2(r_p: float) -> float:
    return _phi(r_p, 1.0, 0.5146, -4.6368, -0.1921, -5.7416)

def _xi3(r_p: float) -> float:
    return _phi(r_p, 1.0, 0.3026, -4.4511, -0.1896, -4.8662)

def _phi(r_p: float, r_t: float, a: float, b: float, c: float, d: float) -> float:
    return r_p**a * r_t**b * math.exp(c * (1 - r_p) + d * (1 - r_t))

def _g(f: float, f_i: float) -> float:
    """P.676-13 式 (4) の線形形状因子 g(f, f_i)。"""
    return 1.0 + ((f - f_i) / (f + f_i)) ** 2
