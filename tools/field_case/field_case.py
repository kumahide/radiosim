"""Field の無線機の箱（タカチ EXPE7-4-6）の正面・背面パネルの加工図（I-262）。

標準ライブラリだけで回る（台座の field_mount.py と違って立体は作らない）:
    python tools\\field_case\\field_case.py [出力先]
出力＝field_case_drawing.svg（A3 横）と field_case_template_a4.svg（1:1 の型紙だけ・A4 縦・箱 2 台分）。
加工図はパネル 2 枚の図（2:1・外から見る）・1:1 の型紙・
穴の高さの根拠の断面（2:1）・穴の表・検査の結果を 1 枚に描く。
検査＝穴が枠の窓に収まるか・穴どうしの肉・背面の並び（外から見た左右）・中の部品との当たり。
NG なら図を出さずに止める。

座標の取り方:
- 台の基板の座標（x, y）は KiCad の値そのまま（apps/field/pcb/field_carrier.kicad_pcb）。
  台は x 50〜105（中心 77.5＝箱の幅の中心）・y 30.2〜76（y 76＝背面パネルの内面に当てる後端）。
- 高さ z＝下カバーの外面から上へ（箱を平置きにした向き・台は下カバーの溝に差す）。
- 奥行き w＝正面パネルの内面から背面へ（w＝y − 30.0・背面パネルの内面が w 46.0）。
- パネルの図の (s, t)＝外から見て右が +s・上カバーの側が +t・原点はパネルの中心（z 17.5）。
  背面は外から見ると s＝x − 77.5、正面は外から見ると左右が逆で s＝77.5 − x。
単位は mm。「実測」は 2026-12-06 に箱と組み込み済みの 1 台目で測った値（D:\\dev\\field-data\\case\\field_case_measure.html の記号）。
"""

from __future__ import annotations

import io
import math
import sys
from pathlib import Path

# ---- ケース EXPE7-4-6（図面 D:\dev\radiosim-refs\EXPE7-4-6\ の p002・p005）---------------------
BODY_W, BODY_H = 60.0, 35.0          # 胴（上下カバー）の断面（図面・当たりの検査はこの小さい方で）
BODY_H_MEAS = 35.6                   # 胴の高さの実測（2026-12-06・図面より 0.6 高い＝どこで増えたかは分からない）
COVER_WALL = 1.8                     # 上下カバーの板の厚み（p002 A-A）
GROOVE_Z = (6.65, 8.35)              # 下カバーの下の溝（幅 1.7・下カバーの外面から 6.65）
PANEL_W, PANEL_H, PANEL_T, PANEL_R = 60.6, 33.2, 1.5, 3.5   # パネル（p005）
PANEL_SCREW = (26.0, 13.5, 3.0)      # 取付の穴 4-Φ3＝52×27（中心から ±26・±13.5）
WIN_W, WIN_H = 42.6, 29.5            # 枠の窓（ここより外は枠に隠れる）＝実測（2026-12-06）。左右の縁は外へふくらむ弧
                                     # （真ん中で 45.0・上の縁の近くで 42.6）＝狭い方の幅の長方形とみなす（安全側）。図面の 41.5 は「有効寸法」
INNER_L = 46.0                       # 前後のパネルの内面どうし（p002 C-C）
FRAME_L = 12.0                       # 枠（コーナーガード）の長さ
CASE_L = 60.0                        # 全長
RECESS = (CASE_L - INNER_L - 2 * PANEL_T) / 2   # パネルの外面から枠の端まで＝5.5
FRAME_OUT = (69.0 - BODY_W) / 2      # 枠が胴より外へ出る量 4.5
PANEL_CZ = (BODY_H + BODY_H_MEAS) / 4   # パネルの中心の高さ＝胴の中央。図面 35 と実測 35.6 の間を取る（17.65）
PANEL_CZ_TOL = (BODY_H_MEAS - BODY_H) / 4   # その不確かさ ±0.15（どちらが正しくても穴の高さの誤差はここまで）
MEAS_TOL = 0.1                       # ノギスで測った長さの誤差の見込み

# ---- 台と部品（apps/field/pcb/field_carrier.kicad_pcb と部品形の説明）------------------------
PCB_CX = 77.5                        # 台の幅の中心＝箱の幅の中心（台 55.0 を溝の底どうし 55.5 に）
PCB_Y_FRONT, PCB_Y_BACK = 30.2, 76.0
Y_PANEL_IN_FRONT = PCB_Y_BACK - INNER_L          # 30.0
CARRIER_T = 1.6
CARRIER_TOP = sum(GROOVE_Z) / 2 + CARRIER_T / 2  # 8.3（溝の中央に置く・遊び ±0.05）
SOCKET_H = 8.5                       # ピンソケットの高さ（HARDWARE.md の部品表）
HEADER_PLASTIC = 2.5                 # XIAO・EV2 のピンヘッダの樹脂（部品の下面＝台の上面 +11.0＝実測 11.0）
UP = CARRIER_TOP + SOCKET_H + HEADER_PLASTIC     # XIAO と EV2 の基板の下面 19.3

LED_X = {"2.4": 58.45, "920": 65.25, "電源": 72.05}   # D3・D2・D1（HARDWARE.md §3 の表）
LED_PIN_Y, LED_FLANGE_Y, LED_TIP_Y = 72.46, 72.46 + 2.54, 72.46 + 7.84   # 足の列・つば・先端
LED_Z = CARRIER_TOP + 2.0            # 部品形 Z2.0＝軸は台の上面から 2.0
LED_D, LED_FLANGE_D = 3.0, 3.8

XIAO_X, XIAO_Y = 84.5, 60.95         # J1（-90° 回転・USB-C は +y＝背面へ向く・面を下に）
XIAO_T = 1.0                         # ⚠️ XIAO の基板の厚み（穴の高さには効かない）
XIAO_EDGE_Y = PCB_Y_BACK - 4.55      # XIAO の縁（HARDWARE.md）
USBC_H = 3.2                         # XIAO の USB-C の受け口の厚み（実測 3.2・面を下に付けるので下へ垂れる）
USBC_BOTTOM_UP = 7.8                 # 台の上面から受け口の下面まで（実測）
USBC_TIP_Y = XIAO_EDGE_Y + 2.0       # 受け口は XIAO の縁から 2.0 出る（実測・部品形の説明）
USB_Z = CARRIER_TOP + USBC_BOTTOM_UP + USBC_H / 2   # 受け口の中心の高さ（実測から直に）
USB_PLUG = (12.0, 6.8)               # UGREEN の USB-C の胴（実測）
USB_PLUG_TIP_Y = XIAO_EDGE_Y + 4.6   # 奥まで挿したときの胴の先端（実測）

EV2_X, EV2_Y = 56.05, 66.0           # J3（90° 回転・局所 (u, v) → 全体 (x + v, y − u)）
EV2_T = 1.4                          # EV2 の基板の厚み（実測）
EV2_BOARD_U = (-1.5, 34.5)           # 基板の外形（局所 u）＝全体 y 67.5〜31.5
EV2_BOARD_V = (-2.85, 18.05)
EV2_SMA_V = 12.61                    # SMA の中心（局所 v）
EV2_SMA_U = (34.5, 48.4)             # SMA の長さ（基板の縁から 13.9）
SMA920_X = EV2_X + EV2_SMA_V         # 68.66
SMA920_THREAD_TOP = 17.6             # 台の下面から 920 の SMA のねじの上端まで（実測）
SMA920_Z = CARRIER_TOP - CARRIER_T + SMA920_THREAD_TOP - 6.35 / 2   # 軸の高さ（実測から直に・ねじの太さ 6.35 も実測）
SMA920_ABOVE_EV2 = SMA920_Z - (UP + EV2_T)   # 軸は EV2 の上面より上（縁に挟む SMA の中心ピンの半径ぶん＝0.3〜0.6 が筋）
EV2_SMA_HEX = 1.5                    # EV2 の SMA の六角の前の面＝基板の縁から（実測）
J4_X, J4_Y = 97.5, (36.0, 41.08)     # ログの口（ピンヘッダ 1×3・縦）
PIN_HEADER_W = 2.54

SMA24_X = 90.5                       # 2.4 の中継線の SMA（位置は選べる＝J4 を避けて 920 から離す）
SMA24_Z = SMA920_Z                   # 920 と同じ高さにそろえる（920 を実測で直せばついてくる）
SMA_THREAD_D = 6.35                  # 1/4-36UNS
SMA_NUT_AF = 8.0                     # パネル用の六角ナット（中継線の付属品・実測）
SMA24_BODY_R = 9.3 / 2               # 中継線の SMA のパネルより内のいちばん太い所の半径（実測 9.3＝角から角）
SMA24_BODY_L = 8.0                   # 同 長さ（肩＝パネルの内面から後ろの端まで・実測）
SMA24_THREAD_L = 10.8                # 同 ねじの長さ（肩から先まで・実測）＝パネルの外へ 10.8−1.5 出る
ANT24_D = 13.0                       # M02-0600100R0A の根元 Φ13（窓の凹み 5.5 の中で回す）
ANT920_D = 20.0                      # 920 のアンテナ TX915-JKS-20 の根元（2026-12-06 経営者が確定）
                                     # ⚠️ 販売店の表記 Φ20＝いちばん太い所とみなした（窓の余り 1.27・上限は Φ22.5）

# ---- 穴 ------------------------------------------------------------------------------------
HOLE_SMA920_D = 7.0                  # EV2 の SMA はパネルに締めない＝位置の誤差を穴で逃がす
HOLE_SMA24_D = 6.5                   # パネル用の SMA はナットで締める（ねじは丸＝D カット無し・実測）
HOLE_LED_D = 3.2
HOLE_USB = (12.8, 7.6)
HOLE_USB_R = 1.0                     # 角の丸み（四隅の下穴の半径）
USB_CORNER_D = 2 * HOLE_USB_R        # 四隅の下穴＝縁が長方形の 2 辺に接する（間を切ってやすりで仕上げる）
USB_CHAIN_WEB = 0.5                  # ⑥ の周りをつなぐ下穴どうしに残す肉の下限（刃が隣の穴へ落ちて逃げない）

MIN_WEB = 1.5                        # 穴どうしの肉
MIN_EDGE = 0.0                       # 窓の縁と穴の縁（窓の中に収まれば良い）
MIN_920_GAP = 0.3                    # EV2 の SMA のねじと穴の片側のすきま（ソケットのがた＋はんだの位置）


def s_back(x: float) -> float:
    """背面を外から見た左右（右が +）。"""
    return x - PCB_CX


def s_front(x: float) -> float:
    """正面を外から見た左右（右が +）＝台を上から見た並びと左右が逆。"""
    return PCB_CX - x


def t_of(z: float) -> float:
    return z - PANEL_CZ


def holes():
    """(番号, パネル, 名前, 形, s, t, 寸法)。形＝circle（寸法＝径）・rect（寸法＝(幅, 高さ)）。"""
    out = [
        (1, "front", "920 MHz の SMA（EV2）", "circle", s_front(SMA920_X), t_of(SMA920_Z), HOLE_SMA920_D),
        (2, "front", "2.4 GHz の SMA（中継線）", "circle", s_front(SMA24_X), t_of(SMA24_Z), HOLE_SMA24_D),
    ]
    for n, key in zip((3, 4, 5), ("2.4", "920", "電源")):
        out.append((n, "back", f"LED（{key}）", "circle", s_back(LED_X[key]), t_of(LED_Z), HOLE_LED_D))
    out.append((6, "back", "USB-C", "rect", s_back(XIAO_X), t_of(USB_Z), HOLE_USB))
    return out


def usb_corners(h) -> list[tuple[float, float]]:
    "⑥ の四隅の下穴の中心 (s, t)。"
    _, _, _, _, s, t, d = h
    ds, dt = d[0] / 2 - USB_CORNER_D / 2, d[1] / 2 - USB_CORNER_D / 2
    return [(s + a * ds, t + b * dt) for b in (1, -1) for a in (-1, 1)]


def usb_chain_steps(h) -> tuple[list[float], list[float]]:
    """⑥ の周りをつなぐ下穴の s の並びと t の並び（四隅を両端に含む）。
    隣どうしの肉が USB_CHAIN_WEB 以上残る範囲で、いちばん多く並べる＝等間隔。"""
    _, _, _, _, s, t, d = h
    out = []
    for c, half in ((s, d[0] / 2 - USB_CORNER_D / 2), (t, d[1] / 2 - USB_CORNER_D / 2)):
        n = max(1, math.floor(2 * half / (USB_CORNER_D + USB_CHAIN_WEB)))   # 間の数
        out.append([c - half + 2 * half * i / n for i in range(n + 1)])
    return out[0], out[1]


def usb_chain(h) -> list[tuple[float, float]]:
    """⑥ の周りの下穴の中心 (s, t)＝上の段（左から）・間の段（左右）・下の段（左から）。四隅を含む。"""
    ss, ts = usb_chain_steps(h)
    top, bot = ts[-1], ts[0]
    mid = [(ss[0], t) for t in reversed(ts[1:-1])] + [(ss[-1], t) for t in reversed(ts[1:-1])]
    return [(s, top) for s in ss] + sorted(mid, key=lambda p: (-p[1], p[0])) + [(s, bot) for s in ss]


def extent(h) -> tuple[float, float, float, float]:
    _, _, _, shape, s, t, d = h
    if shape == "circle":
        return s - d / 2, s + d / 2, t - d / 2, t + d / 2
    return s - d[0] / 2, s + d[0] / 2, t - d[1] / 2, t + d[1] / 2


def edge_gap(a, b) -> float:
    """2 つの穴の縁どうしの最短距離（円と円・円と長方形）。"""
    ea, eb = extent(a), extent(b)
    if a[3] == "circle" and b[3] == "circle":
        return math.hypot(a[4] - b[4], a[5] - b[5]) - a[6] / 2 - b[6] / 2
    dx = max(ea[0] - eb[1], eb[0] - ea[1], 0)
    dy = max(ea[2] - eb[3], eb[2] - ea[3], 0)
    return math.hypot(dx, dy)


# ---- 検査 -----------------------------------------------------------------------------------
def check() -> tuple[list[str], dict]:
    out, bad, info = [], [], {}

    def item(ok: bool, name: str, detail: str):
        out.append(f"  {'OK' if ok else 'NG'}  {name}（{detail}）")
        if not ok:
            bad.append(name)

    hs = holes()
    # 1) 窓に収まる（穴そのもの・2.4 は外のナットとアンテナの根元も）
    for h in hs:
        s0, s1, t0, t1 = extent(h)
        m = min(WIN_W / 2 - max(abs(s0), abs(s1)), WIN_H / 2 - max(abs(t0), abs(t1)))
        info[f"win{h[0]}"] = m
        item(m >= MIN_EDGE, f"{'①②③④⑤⑥'[h[0] - 1]} {h[2]}・穴が枠の窓の中", f"余り {m:.2f}")
    for n, d, name in ((2, ANT24_D, "2.4 のアンテナの根元 Φ13"), (1, ANT920_D, f"920 のアンテナ TX915-JKS-20 の根元 Φ{ANT920_D:g}")):
        h = hs[n - 1]
        m = min(WIN_W / 2 - abs(h[4]) - d / 2, WIN_H / 2 - abs(h[5]) - d / 2)
        item(m >= 0, f"{name}が窓の凹み（深さ {RECESS:g}）で回る", f"余り {m:.2f}")
    # 2) 穴どうしの肉・取付の穴との肉
    for p in ("front", "back"):
        ph = [h for h in hs if h[1] == p]
        for i in range(len(ph)):
            for j in range(i + 1, len(ph)):
                g = edge_gap(ph[i], ph[j])
                item(g >= MIN_WEB, f"{ph[i][2]}・{ph[j][2]}の間の肉", f"{g:.2f}・{MIN_WEB:g} 以上")
        for h in ph:
            g = min(edge_gap(h, (0, p, "", "circle", sx * PANEL_SCREW[0], sy * PANEL_SCREW[1], PANEL_SCREW[2]))
                    for sx in (1, -1) for sy in (1, -1))
            if g < 5.0:
                item(g >= MIN_WEB, f"{h[2]}と取付の穴の肉", f"{g:.2f}")
    # 3) 背面の並び（外から見て左から）＝取り違えやすい所
    back = sorted((h for h in hs if h[1] == "back"), key=lambda h: h[4])
    order = [h[2][4:-1] if h[2].startswith("LED") else h[2] for h in back]
    want = ["2.4", "920", "電源", "USB-C"]
    item(order == want, "背面を外から見た並び（左から）", "｜".join(order))
    front = sorted((h for h in hs if h[1] == "front"), key=lambda h: h[4])
    item(front[0][0] == 2, "正面を外から見た並び（左から）", "｜".join(h[2].split(" の")[0] for h in front))
    # 4) 径の考え方
    g920 = (HOLE_SMA920_D - SMA_THREAD_D) / 2
    item(g920 >= MIN_920_GAP, "920 の穴と EV2 の SMA のねじのすきま（片側）", f"{g920:.2f}・{MIN_920_GAP:g} 以上")
    tol = PANEL_CZ_TOL + MEAS_TOL
    item(tol <= g920, "① の高さの不確かさが 920 の穴のすきまに収まる",
         f"胴の中央 ±{PANEL_CZ_TOL:.2f}＋測り ±{MEAS_TOL:g}＝{tol:.2f}・すきま {g920:.3f}")
    item(0.2 <= SMA920_ABOVE_EV2 <= 0.8, "920 の SMA の軸が EV2 の上面より中心ピンの半径ほど上（測った値どうしの辻褄）",
         f"{SMA920_ABOVE_EV2:.2f}")
    hex_gap = (EV2_Y - EV2_BOARD_U[1]) - Y_PANEL_IN_FRONT - EV2_SMA_HEX
    info["hex_gap"] = hex_gap
    item(hex_gap >= -1e-9, "EV2 の SMA の六角が正面パネルの内面より内", f"すきま {hex_gap:.2f}")
    gusb = ((HOLE_USB[0] - USB_PLUG[0]) / 2, (HOLE_USB[1] - USB_PLUG[1]) / 2)
    item(min(gusb) >= 0.3, "USB-C の穴と胴のすきま（片側）", f"幅 {gusb[0]:.2f}・高さ {gusb[1]:.2f}")
    usb = hs[-1]
    cs = usb_corners(usb)
    inside = all(abs(s - usb[4]) + USB_CORNER_D / 2 <= HOLE_USB[0] / 2 + 1e-9 and abs(t - usb[5]) + USB_CORNER_D / 2 <= HOLE_USB[1] / 2 + 1e-9 for s, t in cs)
    web = HOLE_USB[1] - 2 * USB_CORNER_D
    item(inside and web > 0, "⑥ の四隅の下穴が長方形の中・縦の間に切る所が残る", f"Φ{USB_CORNER_D:g}・間 {web:.2f}")
    chain = usb_chain(usb)
    ss, ts = usb_chain_steps(usb)
    ps, pt = ss[1] - ss[0], ts[1] - ts[0]
    info["usb_chain"] = (len(chain), ps, pt)
    c_in = all(abs(s - usb[4]) + USB_CORNER_D / 2 <= HOLE_USB[0] / 2 + 1e-9 and abs(t - usb[5]) + USB_CORNER_D / 2 <= HOLE_USB[1] / 2 + 1e-9 for s, t in chain)
    c_set = set((round(s, 6), round(t, 6)) for s, t in chain)
    has_corners = all((round(s, 6), round(t, 6)) in c_set for s, t in cs)
    webs = (ps - USB_CORNER_D, pt - USB_CORNER_D)
    item(c_in and has_corners and len(c_set) == len(chain), "⑥ の周りの下穴がみな長方形の中・四隅を含む・重ならない",
         f"Φ{USB_CORNER_D:g} ×{len(chain)}")
    item(USB_CHAIN_WEB - 1e-9 <= min(webs) and max(webs) <= USB_CORNER_D, "⑥ の周りの下穴どうしの肉（刃が逃げない・切って抜ける）",
         f"横 {webs[0]:.2f}・縦 {webs[1]:.2f}・{USB_CHAIN_WEB:g} 以上 {USB_CORNER_D:g} 以下")
    depth = Y_PANEL_IN_FRONT + INNER_L + PANEL_T - USB_PLUG_TIP_Y
    info["usb_depth"] = depth
    item(depth >= 1.0, "USB-C の胴がパネルの穴に入る長さ", f"{depth:.2f}・1.0 以上＝こじる力をパネルで受ける")
    item(LED_FLANGE_Y + 1.0 <= PCB_Y_BACK + 1e-9, "LED のつばがパネルの内面より内", f"つば {LED_FLANGE_Y:.2f}〜{LED_FLANGE_Y + 1:.2f}・内面 {PCB_Y_BACK:g}")
    out_led = LED_TIP_Y - PCB_Y_BACK - PANEL_T
    info["led_out"] = out_led
    item(0 < out_led < RECESS, "LED の先がパネルの外へ出て枠の端より内", f"外へ {out_led:.2f}・枠の端まで {RECESS:g}")
    # 5) 中の部品との当たり
    gx = abs(SMA24_X - J4_X) - SMA24_BODY_R - PIN_HEADER_W / 2
    item(gx >= 0.5, "2.4 の SMA の胴とログの口 J4（x の間）", f"{gx:.2f}・0.5 以上")
    nut_r = SMA_NUT_AF / math.sqrt(3)
    top = BODY_H - COVER_WALL - (SMA24_Z + nut_r)
    item(top >= 0.5, "2.4 の SMA のナットと上カバーの内面", f"{top:.2f}")
    xiao_y0 = XIAO_Y - 10.425
    gy = xiao_y0 - (Y_PANEL_IN_FRONT + SMA24_BODY_L)
    item(gy >= 0.5, "2.4 の SMA の胴と XIAO（奥行き）", f"{gy:.2f}")
    info["spacing"] = abs(hs[0][4] - hs[1][4])
    if bad:
        raise SystemExit("検査で止めた: " + "・".join(bad) + "\n" + "\n".join(out))
    return out, info


# ---- SVG -----------------------------------------------------------------------------------
def esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Sheet:
    def __init__(self):
        self.el: list[str] = []

    def add(self, s: str):
        self.el.append(s)

    def line(self, x1, y1, x2, y2, cls="thin"):
        self.add(f'<line class="{cls}" x1="{x1:.3f}" y1="{y1:.3f}" x2="{x2:.3f}" y2="{y2:.3f}"/>')

    def rect(self, x, y, w, h, cls, r=0.0):
        rr = f' rx="{r:.3f}"' if r else ""
        self.add(f'<rect class="{cls}" x="{x:.3f}" y="{y:.3f}" width="{w:.3f}" height="{h:.3f}"{rr}/>')

    def circle(self, x, y, r, cls):
        self.add(f'<circle class="{cls}" cx="{x:.3f}" cy="{y:.3f}" r="{r:.3f}"/>')

    def poly(self, pts, cls):
        self.add(f'<path class="{cls}" d="M' + " L".join(f"{x:.3f},{y:.3f}" for x, y in pts) + ' Z"/>')

    def text(self, x, y, s, cls="t", rot=0, anchor="start"):
        tr = f' transform="rotate({rot} {x:.3f} {y:.3f})"' if rot else ""
        self.add(f'<text class="{cls}" x="{x:.3f}" y="{y:.3f}" text-anchor="{anchor}"{tr}>{esc(s)}</text>')

    def dim_h(self, x1, x2, y_ref, y, label):
        self.line(x1, y_ref, x1, y + math.copysign(1.2, y - y_ref))
        self.line(x2, y_ref, x2, y + math.copysign(1.2, y - y_ref))
        self.add(f'<line class="dim" x1="{x1:.3f}" y1="{y:.3f}" x2="{x2:.3f}" y2="{y:.3f}" '
                 'marker-start="url(#a)" marker-end="url(#a)"/>')
        self.text((x1 + x2) / 2, y - 0.8, label, "d", anchor="middle")

    def dim_v(self, y1, y2, x_ref, x, label):
        self.line(x_ref, y1, x + math.copysign(1.2, x - x_ref), y1)
        self.line(x_ref, y2, x + math.copysign(1.2, x - x_ref), y2)
        self.add(f'<line class="dim" x1="{x:.3f}" y1="{y1:.3f}" x2="{x:.3f}" y2="{y2:.3f}" '
                 'marker-start="url(#a)" marker-end="url(#a)"/>')
        self.text(x - 0.8, (y1 + y2) / 2, label, "d", rot=-90, anchor="middle")

    def callout(self, x, y, n):
        self.circle(x, y, 2.2, "co")
        self.text(x, y + 0.95, str(n), "con", anchor="middle")

    def svg(self, w=420, h=297) -> str:
        style = """
  text{font-family:'Yu Gothic','Meiryo',sans-serif;fill:#111}
  .t{font-size:2.6px}.d{font-size:2.2px}.h{font-size:4.2px;font-weight:bold}.h2{font-size:3.2px;font-weight:bold}
  .n{font-size:2.35px}.w{font-size:2.35px;fill:#b5470b}.con{font-size:2.5px;font-weight:bold;fill:#fff}
  .panel{fill:#eef2f6;stroke:#111;stroke-width:0.35}.tpl{fill:none;stroke:#111;stroke-width:0.25}
  .win{fill:none;stroke:#2a6fb0;stroke-width:0.25;stroke-dasharray:1.5 0.8}
  .hole{fill:#fff;stroke:#c33;stroke-width:0.4}.corner{fill:none;stroke:#c33;stroke-width:0.25}.screw{fill:#fff;stroke:#777;stroke-width:0.25}
  .sec{fill:url(#hatch);stroke:#111;stroke-width:0.3}.part{fill:#f6efe2;stroke:#7a5b2a;stroke-width:0.25}
  .ghost{fill:none;stroke:#2a6fb0;stroke-width:0.25;stroke-dasharray:1.6 0.8}
  .gtxt{font-size:2.2px;fill:#2a6fb0}
  .thin{stroke:#111;stroke-width:0.13}.dim{stroke:#111;stroke-width:0.15}
  .cl{stroke:#c33;stroke-width:0.13;stroke-dasharray:3 0.8 0.6 0.8}
  .co{fill:#c33;stroke:none}.frame{fill:none;stroke:#111;stroke-width:0.5}
  .tbl{stroke:#999;stroke-width:0.15}"""
        defs = ('<defs><marker id="a" viewBox="0 0 6 6" refX="3" refY="3" markerWidth="2.2" markerHeight="2.2" '
                'orient="auto-start-reverse"><path d="M0,0 L6,3 L0,6 Z" fill="#111"/></marker>'
                '<pattern id="hatch" width="1.4" height="1.4" patternUnits="userSpaceOnUse" '
                'patternTransform="rotate(45)"><rect width="1.4" height="1.4" fill="#f3f3f3"/>'
                '<line x1="0" y1="0" x2="0" y2="1.4" stroke="#333" stroke-width="0.22"/></pattern></defs>')
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">'
                f'<style>{style}</style>{defs}<rect width="{w}" height="{h}" fill="#fff"/>'
                + "\n".join(self.el) + "</svg>\n")


CIRCLED = "①②③④⑤⑥"


def panel_xy(s: float, t: float) -> tuple[float, float]:
    """パネルの左下の角から（加工で使う座標）。"""
    return s + PANEL_W / 2, t + PANEL_H / 2


def draw_panel(sh: Sheet, cx: float, cy: float, k: float, side: str, title: str, template: bool = False):
    """パネルを外から見た図。cx, cy＝パネルの中心の紙の位置・k＝尺度。"""
    P = lambda s, t: (cx + s * k, cy - t * k)  # noqa: E731
    hs = [h for h in holes() if h[1] == side]
    x0, y0 = P(-PANEL_W / 2, PANEL_H / 2)
    sh.rect(x0, y0, PANEL_W * k, PANEL_H * k, "tpl" if template else "panel", PANEL_R * k)
    wx, wy = P(-WIN_W / 2, WIN_H / 2)
    sh.rect(wx, wy, WIN_W * k, WIN_H * k, "win")
    for sx in (1, -1):
        for sy in (1, -1):
            x, y = P(sx * PANEL_SCREW[0], sy * PANEL_SCREW[1])
            sh.circle(x, y, PANEL_SCREW[2] / 2 * k, "screw")
    sh.line(*P(-PANEL_W / 2 - 2, 0), *P(PANEL_W / 2 + 2, 0), "cl")
    sh.line(*P(0, -PANEL_H / 2 - 2), *P(0, PANEL_H / 2 + 2), "cl")
    for h in hs:
        n, _, name, shape, s, t, d = h
        x, y = P(s, t)
        if shape == "circle":
            sh.circle(x, y, d / 2 * k, "hole")
        else:
            # 型紙では外形を細くして下穴の円を埋もれさせない
            sh.rect(x - d[0] / 2 * k, y - d[1] / 2 * k, d[0] * k, d[1] * k, "corner" if template else "hole", HOLE_USB_R * k)
            for cs, ct in usb_chain(h):   # 周りの下穴（四隅を含む）とポンチの十字＝隣の十字と重ならない長さ
                px, py = P(cs, ct)
                sh.circle(px, py, USB_CORNER_D / 2 * k, "corner")
                a = USB_CORNER_D / 2 * k + 0.3
                sh.line(px - a, py, px + a, py, "thin")
                sh.line(px, py - a, px, py + a, "thin")
        if template and shape == "rect":
            continue   # 型紙の ⑥ は真ん中に十字を描かない＝ポンチは周りの下穴だけに打つ
        arm = (max(d) if shape == "rect" else d) / 2 * k + 1.5
        sh.line(x - arm, y, x + arm, y, "thin")
        sh.line(x, y - arm, x, y + arm, "thin")
    if template:
        return
    # 相手の部品（2.4 のナットとアンテナの根元）
    for h in hs:
        if h[0] == 2:
            x, y = P(h[4], h[5])
            r = SMA_NUT_AF / math.sqrt(3) * k
            sh.poly([(x + r * math.cos(math.radians(a)), y + r * math.sin(math.radians(a))) for a in range(0, 360, 60)], "ghost")
            sh.circle(x, y, ANT24_D / 2 * k, "ghost")
        if h[0] == 1:
            x, y = P(h[4], h[5])
            sh.circle(x, y, ANT920_D / 2 * k, "ghost")
    # 番号
    for h in hs:
        x, y = P(h[4], h[5])
        r = (max(h[6]) if h[3] == "rect" else h[6]) / 2 * k
        off = {1: (0, -1), 2: (0, -1), 6: (0, -1)}.get(h[0], (0, 1))
        dy = (13.5 if h[0] == 2 else (r + 4.5 if h[0] in (1, 6) else 0)) if off[1] < 0 else r + 4.5
        sh.callout(x, y + off[1] * dy, h[0])
    # 縦座標（左の縁から X・下の縁から Y）
    xl, yb = P(-PANEL_W / 2, -PANEL_H / 2)
    yline = yb + 9
    pts = [(h[4], h[5]) for h in hs] + [c for h in hs if h[3] == "rect" for c in usb_chain(h)]
    xs = sorted({round(panel_xy(s, t)[0], 2) for s, t in pts} | {0.0, PANEL_W})
    for X in xs:
        x = xl + X * k
        sh.line(x, yb + 0.8 if 0 < X < PANEL_W else yb, x, yline + 0.4)
        sh.text(x - 0.7, yline - 0.3, f"{X:g}", "d", rot=-90)   # 縦書きの字は基線の左へ出る＝線の左に置く
    sh.line(xl, yline + 0.4, xl + PANEL_W * k, yline + 0.4)
    sh.text(xl + PANEL_W * k + 1.5, yline + 0.4, "X（左の縁から）", "d")
    xline = xl - 9
    ys = sorted({round(panel_xy(s, t)[1], 2) for s, t in pts} | {0.0, PANEL_H})
    for Y in ys:
        y = yb - Y * k
        sh.line(xl - 0.8 if 0 < Y < PANEL_H else xl, y, xline - 0.4, y)
        sh.text(xline + 0.5, y - 0.6, f"{Y:g}", "d")
    sh.line(xline - 0.4, yb, xline - 0.4, yb - PANEL_H * k)
    sh.text(xline - 0.4, yb - PANEL_H * k - 5, "Y（下の縁から）", "d", anchor="middle")
    # 外形の寸法
    sh.dim_h(xl, xl + PANEL_W * k, yb, yb + 17, f"{PANEL_W:g}（パネル）")
    sh.dim_h(*P(-WIN_W / 2, PANEL_H / 2)[:1], P(WIN_W / 2, 0)[0], y0, y0 - 5, f"窓 {WIN_W:g}（狭い所）")
    xr = xl + PANEL_W * k
    sh.dim_v(y0, yb, xr, xr + 6, f"{PANEL_H:g}")
    sh.dim_v(*[P(0, WIN_H / 2)[1], P(0, -WIN_H / 2)[1]], xr, xr + 12, f"窓 {WIN_H:g}")
    sh.text(cx, y0 - 10.5, "上カバーの側", "gtxt", anchor="middle")
    sh.text(cx, yb + 23.5, "下カバーの側（台の側）", "gtxt", anchor="middle")
    sh.text(xl, y0 - 14.5, title, "h2")


def draw_section(sh: Sheet, ox: float, oy: float, k: float):
    """高さの根拠＝箱を横から切った断面（w 横・z 縦・正面が左）。ox, oy＝w 0・z 0 の紙の位置。"""
    P = lambda w, z: (ox + w * k, oy - z * k)  # noqa: E731

    def box(w0, w1, z0, z1, cls):
        (x0, y0), (x1, y1) = P(w0, z1), P(w1, z0)
        sh.rect(min(x0, x1), y0, abs(x1 - x0), y1 - y0, cls)

    W = lambda y: y - Y_PANEL_IN_FRONT  # noqa: E731
    # 枠（コーナーガード・相手）
    for w0 in (-PANEL_T - RECESS, INNER_L + PANEL_T + RECESS - FRAME_L):
        box(w0, w0 + FRAME_L, -FRAME_OUT, BODY_H + FRAME_OUT, "ghost")
    # 上下カバーとパネル
    box(-PANEL_T, INNER_L + PANEL_T, 0, COVER_WALL, "sec")
    box(-PANEL_T, INNER_L + PANEL_T, BODY_H - COVER_WALL, BODY_H, "sec")
    pz0, pz1 = PANEL_CZ - PANEL_H / 2, PANEL_CZ + PANEL_H / 2
    box(-PANEL_T, 0, pz0, pz1, "sec")
    box(INNER_L, INNER_L + PANEL_T, pz0, pz1, "sec")
    for z in GROOVE_Z:   # 溝は側壁にある＝この切り口では見えない
        sh.line(*P(-0.2, z), *P(INNER_L + 0.2, z), "ghost")
    # 台・ソケット・樹脂
    box(W(PCB_Y_FRONT), W(PCB_Y_BACK), CARRIER_TOP - CARRIER_T, CARRIER_TOP, "part")
    for yc, n in ((XIAO_Y, 7), (EV2_Y, 1), (EV2_Y - 31.5, 1)):
        half = (n * 2.54 if n > 1 else 2.54) / 2
        box(W(yc - half), W(yc + half), CARRIER_TOP, CARRIER_TOP + SOCKET_H, "part")
        box(W(yc - half), W(yc + half), CARRIER_TOP + SOCKET_H, UP, "ghost")
    # XIAO（面を下に）と USB-C
    box(W(XIAO_EDGE_Y - 21.0), W(XIAO_EDGE_Y), UP, UP + XIAO_T, "part")
    box(W(XIAO_EDGE_Y - 7.35), W(USBC_TIP_Y), UP - USBC_H, UP, "part")
    box(W(USB_PLUG_TIP_Y), INNER_L + PANEL_T + RECESS + 6, USB_Z - USB_PLUG[1] / 2, USB_Z + USB_PLUG[1] / 2, "ghost")
    # EV2 と SMA
    ev_y0, ev_y1 = EV2_Y - EV2_BOARD_U[1], EV2_Y - EV2_BOARD_U[0]
    box(W(ev_y0), W(ev_y1), UP, UP + EV2_T, "part")
    sma_y1 = EV2_Y - EV2_SMA_U[1]
    box(W(sma_y1), W(ev_y0), SMA920_Z - SMA_THREAD_D / 2, SMA920_Z + SMA_THREAD_D / 2, "ghost")
    # LED
    box(W(LED_FLANGE_Y), W(LED_FLANGE_Y + 1.0), LED_Z - LED_FLANGE_D / 2, LED_Z + LED_FLANGE_D / 2, "part")
    box(W(LED_FLANGE_Y + 1.0), W(LED_TIP_Y), LED_Z - LED_D / 2, LED_Z + LED_D / 2, "part")
    sh.line(*P(W(LED_PIN_Y), CARRIER_TOP), *P(W(LED_PIN_Y), LED_Z), "thin")
    sh.line(*P(W(LED_PIN_Y), LED_Z), *P(W(LED_FLANGE_Y), LED_Z), "thin")
    # 中心線と高さの寸法
    for z, name in ((LED_Z, "LED"), (USB_Z, "USB-C"), (SMA920_Z, "SMA")):
        sh.line(*P(-PANEL_T - RECESS - 9, z), *P(INNER_L + PANEL_T + RECESS + 9, z), "cl")
    xr = P(INNER_L + PANEL_T + RECESS + 9, 0)[0]
    xl = P(-PANEL_T - RECESS - 9, 0)[0]
    y0 = P(0, 0)[1]
    sh.dim_v(y0, P(0, LED_Z)[1], xr, xr + 4, f"{LED_Z:.2f}")
    sh.dim_v(y0, P(0, USB_Z)[1], xr, xr + 10, f"{USB_Z:.2f}")
    sh.dim_v(y0, P(0, SMA920_Z)[1], xl, xl - 10, f"{SMA920_Z:.2f}")
    sh.dim_v(y0, P(0, BODY_H)[1], xl, xl - 16, f"{BODY_H:g}")
    sh.dim_v(y0, P(0, CARRIER_TOP)[1], xl, xl - 4, f"{CARRIER_TOP:g}")
    sh.dim_h(*[P(0, 0)[0], P(INNER_L, 0)[0]], y0, y0 + 12, f"パネルの内面どうし {INNER_L:g}")
    sh.dim_h(*[P(-PANEL_T - RECESS, 0)[0], P(-PANEL_T, 0)[0]], y0, y0 + 6, f"{RECESS:g}")
    sh.line(*P(-PANEL_T - RECESS - 9, 0), *P(INNER_L + PANEL_T + RECESS + 9, 0), "thin")
    # 名札
    lab = [
        (W(XIAO_Y), UP + XIAO_T + 1.2, "XIAO（面を下に）", "middle"),
        (W((ev_y0 + ev_y1) / 2) - 3, UP + EV2_T + 1.2, "EV2", "middle"),
        (W(sma_y1) + 0.5, SMA920_Z - SMA_THREAD_D / 2 - 2.2, "920 の SMA", "start"),
        (W(XIAO_Y - 8.89) - 1, CARRIER_TOP + SOCKET_H / 2, f"ソケット {SOCKET_H:g}", "end"),
        (W(XIAO_Y - 8.89) - 1, UP - 1.0, f"ヘッダの樹脂 {HEADER_PLASTIC:g}", "end"),
        (W(PCB_Y_FRONT) + 13, CARRIER_TOP - CARRIER_T - 2.2, f"台 {CARRIER_T:g}（溝 {GROOVE_Z[0]:g}〜{GROOVE_Z[1]:g} の中央）", "start"),
        (INNER_L + PANEL_T + 1, USB_Z + USB_PLUG[1] / 2 + 1.0, "USB の胴", "start"),
        (INNER_L + PANEL_T + 1, LED_Z - LED_D / 2 - 1.6, "LED", "start"),
        (-PANEL_T - RECESS, BODY_H + FRAME_OUT + 1.2, "枠", "start"),
    ]
    for w, z, s, a in lab:
        x, y = P(w, z)
        sh.text(x, y, s, "gtxt", anchor=a)
    x, y = P(-PANEL_T - RECESS - 9, BODY_H + FRAME_OUT + 7)
    sh.text(x, y, "正面（アンテナ）", "t")
    x, y = P(INNER_L + PANEL_T + RECESS + 9, BODY_H + FRAME_OUT + 7)
    sh.text(x, y, "背面（USB-C・LED）", "t", anchor="end")


def drawing(checks: list[str], info: dict) -> str:
    sh = Sheet()
    sh.add('<rect class="frame" x="5" y="5" width="410" height="287"/>')
    sh.text(12, 14, "RadioSim Field 無線機の箱（タカチ EXPE7-4-6）正面・背面パネルの加工図", "h")
    sh.text(12, 19.5, "単位 mm・パネルの図は 2:1 で外（表面＝塗装の面）から見る・座標はパネルの左下の角から・"
            "右上の型紙は 1:1（A3 を 100% で印刷）", "t")

    draw_panel(sh, 90, 80, 2.0, "front", "正面パネル（外から見る・2:1）＝アンテナ 2 本")
    draw_panel(sh, 245, 80, 2.0, "back", "背面パネル（外から見る・2:1）＝LED 3 つと USB-C")

    # 1:1 の型紙
    sh.text(349, 36, "1:1 の型紙（外から見る）", "h2")
    draw_panel(sh, 380, 62, 1.0, "front", "", template=True)
    sh.text(380 - PANEL_W / 2, 62 - PANEL_H / 2 - 1.5, "正面", "t")
    draw_panel(sh, 380, 105, 1.0, "back", "", template=True)
    sh.text(380 - PANEL_W / 2, 105 - PANEL_H / 2 - 1.5, "背面", "t")
    sh.line(355, 133, 405, 133, "dim")
    for x in (355, 405):
        sh.line(x, 131.5, x, 134.5, "dim")
    sh.text(380, 131.5, "印刷の確かめ：ここが 50 mm", "d", anchor="middle")
    sh.text(349, 140, "切り抜いて外面に貼り、十字の中心にポンチを打つ", "d")

    # 断面
    sh.text(30, 168, "高さの根拠＝箱を横から切った断面（2:1・正面が左・下カバーが下・幅の違う部品を重ねて描く）", "h2")
    draw_section(sh, 75, 268, 2.0)

    # 穴の表
    tx, ty = 250, 150
    sh.text(tx, ty, "穴の表（X・Y＝外から見てパネルの左下の角から・穴の中心）", "h2")
    cols = [0, 6, 46, 76, 92, 108]
    head = ["", "穴", "大きさ", "X", "Y", "高さ z（箱の外面から）"]
    ty += 5
    for c, s in zip(cols, head):
        sh.text(tx + c, ty, s, "n")
    for h in holes():
        ty += 3.6
        X, Y = panel_xy(h[4], h[5])
        size = f"Φ{h[6]:g}" if h[3] == "circle" else f"{h[6][0]:g}×{h[6][1]:g}（角 R{HOLE_USB_R:g}）"
        panel = "正面" if h[1] == "front" else "背面"
        row = [CIRCLED[h[0] - 1], f"{panel}・{h[2]}", size, f"{X:.2f}", f"{Y:.2f}", f"{h[5] + PANEL_CZ:.2f}"]
        for c, s in zip(cols, row):
            sh.text(tx + c, ty, s, "n")
        sh.line(tx, ty + 1.1, tx + 160, ty + 1.1, "tbl")
        if h[3] == "rect":   # 周りの下穴（四隅を含む）＝段ごとに 1 行（X が多いので列をまたいで書く）
            n, ps, pt = info["usb_chain"]
            ty += 3.6
            sh.text(tx + cols[1], ty, f"　⑥ の周りの下穴（ポンチ）Φ{USB_CORNER_D:g} ×{n}＝横 {ps:.2f}・縦 {pt:.2f} おき・四隅を含む", "n")
            sh.line(tx, ty + 1.1, tx + 160, ty + 1.1, "tbl")
            chain = [panel_xy(s, t) for s, t in usb_chain(h)]
            rows = sorted({round(y, 6) for _, y in chain}, reverse=True)
            for i, Y in enumerate(rows):
                xs = sorted(x for x, y in chain if abs(y - Y) < 1e-6)
                name = "上の段" if i == 0 else ("下の段" if i == len(rows) - 1 else "間の段（左右）")
                ty += 3.6
                sh.text(tx + cols[1], ty, f"　　{name} ×{len(xs)}＝Y {Y:.2f}・X {'・'.join(f'{x:.2f}' for x in xs)}", "n")
                sh.line(tx, ty + 1.1, tx + 160, ty + 1.1, "tbl")

    notes = [
        ("h2", "決めたこと・決め方"),
        ("n", "背面の並びは外から見て左から 2.4｜920｜電源｜USB-C（台を上から見た並びとは左右が逆）"),
        ("n", f"正面は外から見て左が 2.4・右が 920（間隔 {info['spacing']:.2f}＝J4 を避けられる範囲でいちばん離した）"),
        ("n", f"① は EV2 の SMA を通すだけ（パネルに締めない）＝ねじ Φ{SMA_THREAD_D:g} に Φ{HOLE_SMA920_D:g}"),
        ("n", f"② はパネル用の SMA をナットで締める＝Φ{HOLE_SMA24_D:g}。ナットは内面（導通処理）に当てて GND に落とす"),
        ("n", "パネルの内面は図面上「裏面導通処理」＝塗装を削らなくてよい（外面は塗装）"),
        ("n", f"⑥ は周りに Φ{USB_CORNER_D:g} の下穴 {info['usb_chain'][0]} か所（縁が辺に接する＝角 R{HOLE_USB_R:g}）→ 残った肉（横 {info['usb_chain'][1] - USB_CORNER_D:.1f}・縦 {info['usb_chain'][2] - USB_CORNER_D:.1f}）を切って中を抜き、やすりで {HOLE_USB[0]:g}×{HOLE_USB[1]:g} に仕上げる"),
        ("n", f"USB-C の胴はパネルの穴に {info['usb_depth']:.2f} 入る＝こじる力をパネルで受ける"),
        ("n", f"LED の先はパネルの外へ {info['led_out']:.2f} 出る（枠の端まで {RECESS:g}＝出っ張らない）"),
        ("h2", "実物で測った値（2026-12-06・箱と組み込み済みの 1 台目）"),
        ("n", f"① ② の高さ z {SMA920_Z:.2f}＝台の下面 {CARRIER_TOP - CARRIER_T:.2f}＋ねじの上端まで {SMA920_THREAD_TOP:g}−ねじの半径（軸は EV2 の上面の {SMA920_ABOVE_EV2:.2f} 上）"),
        ("n", f"⑥ の高さ z {USB_Z:.2f}＝台の上面 {CARRIER_TOP:g}＋受け口の下面まで {USBC_BOTTOM_UP:g}＋厚み {USBC_H:g} の半分"),
        ("n", f"胴の高さは実測 {BODY_H_MEAS:g}（図面 {BODY_H:g}）＝パネルの中心を間の z {PANEL_CZ:.2f} に置いた（誤差 ±{PANEL_CZ_TOL:.2f}）"),
        ("n", f"窓は左右が弧＝狭い所 {WIN_W:g}×{WIN_H:g} の長方形とみなす。③ の LED は窓の縁まで余り {info['win3']:.2f}"),
        ("n", f"② の中継線の SMA はねじが丸（D カット無し）・ナット {SMA_NUT_AF:g}・内の胴 Φ{2 * SMA24_BODY_R:g}×{SMA24_BODY_L:g}"),
        ("w", f"⚠️ EV2 の SMA の六角は正面パネルの内面に接する（すきま {info['hex_gap']:.2f}）＝蓋が浮くなら六角の前を確かめる"),
        ("h2", "自動の検査"),
    ] + wrap(checks)
    nx, ny = tx, ty + 6
    for cls, s in notes:
        if cls == "h2":
            ny += 1.0
        sh.text(nx, ny, s, cls)
        ny += 4.2 if cls == "h2" else 3.2
    return sh.svg()


def wrap(checks: list[str], width: int = 66) -> list[tuple[str, str]]:
    names = [c.strip().split(None, 1) for c in checks]
    ng = [n for ok, n in names if ok != "OK"]
    head = f"{len(names)} 項目すべて OK：" if not ng else f"NG {len(ng)} 項目："
    body = "・".join(n.split("（")[0] for _, n in names)
    text = head + body
    return [("n", text[i:i + width]) for i in range(0, len(text), width)]


def template_a4() -> str:
    """1:1 の型紙だけの A4 縦（箱 2 台分＝正面・背面を 2 枚ずつ）。外から見た向き。"""
    sh = Sheet()
    sh.text(15, 16, "RadioSim Field 無線機の箱（EXPE7-4-6）パネルの型紙 1:1", "h")
    sh.text(15, 22, "A4 を 100%（実際のサイズ）で印刷する。外から見た向き＝上カバーの側を上にして、パネルの外面（塗装の面）に貼る", "t")
    cols = (60.0, 150.0)
    rows = (("front", 72.0, "正面（アンテナ）"), ("back", 142.0, "背面（LED・USB-C）"))
    for side, cy, label in rows:
        for i, cx in enumerate(cols):
            draw_panel(sh, cx, cy, 1.0, side, "", template=True)
            top, bot = cy - PANEL_H / 2, cy + PANEL_H / 2
            sh.text(cx - PANEL_W / 2, top - 6, f"{label}・{i + 1} 台目", "t")
            sh.text(cx + 1.5, top - 2, "↑ 上カバーの側", "gtxt")   # 中心線をまたがない
            for h in holes():
                if h[1] != side:
                    continue
                r = (max(h[6]) if h[3] == "rect" else h[6]) / 2
                up = h[6][1] / 2 if h[3] == "rect" else r
                if h[3] == "rect":   # 十字の縦線を避けて右上に
                    sh.text(cx + h[4] + h[6][0] / 2 + 1.0, cy - h[5] - up - 0.6, CIRCLED[h[0] - 1], "n")
                else:
                    sh.text(cx + h[4], cy - h[5] - up - 2.4, CIRCLED[h[0] - 1], "n", anchor="middle")
            legend = ("① Φ7.0（920）・② Φ6.5（2.4）" if side == "front"
                      else f"③④⑤ Φ{HOLE_LED_D:g}（LED）・⑥ {HOLE_USB[0]:g}×{HOLE_USB[1]:g}（周りに Φ{USB_CORNER_D:g} ×{len(usb_chain(holes()[-1]))}）")
            sh.text(cx, bot + 5, legend, "d", anchor="middle")
    # 印刷の確かめ（縦横とも）
    y = 190.0
    sh.line(55, y, 155, y, "dim")
    for x in range(55, 156, 10):
        sh.line(x, y - (2.0 if x in (55, 105, 155) else 1.0), x, y, "dim")
    sh.text(105, y - 3, "印刷の確かめ：ここが 100 mm（横）", "d", anchor="middle")
    sh.line(25, 175, 25, 225, "dim")
    for yy in (175, 225):
        sh.line(23, yy, 27, yy, "dim")
    sh.text(29, 201, "50 mm（縦）", "d")
    ss, ts = usb_chain_steps(holes()[-1])
    webs_txt = f"横 {ss[1] - ss[0] - USB_CORNER_D:.1f}・縦 {ts[1] - ts[0] - USB_CORNER_D:.1f} mm"
    notes = [
        "使い方",
        "1. 横の物差しが 100 mm・縦が 50 mm かを定規で確かめる（違えば印刷の倍率を直す）",
        "2. 外形の線で切り抜き、取付の穴 4 つ（Φ3）をパネルの穴に合わせて貼る",
        f"3. 十字の中心にポンチを打つ。⑥ は真ん中でなく周りの小さい円 {len(usb_chain(holes()[-1]))} か所の十字に打ち、Φ{USB_CORNER_D:g} で開ける",
        f"4. ⑥ は下穴の間に残った肉（{webs_txt}）をカッターか細いやすりで切って中を抜き、長方形の線までやすりで広げる",
        "破線の四角＝枠の窓（ここより外は枠に隠れる）",
        "①② の高さ・⑥ の高さは組み込み済みの 1 台目の実測から出した（2026-12-06）",
    ]
    ny = 238.0
    for i, s in enumerate(notes):
        sh.text(15, ny, s, "h2" if i == 0 else ("w" if s.startswith("⚠️") else "n"))
        ny += 5.0 if i == 0 else 4.2
    return sh.svg(210, 297)


def main() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:\dev\field-data\case")
    out.mkdir(parents=True, exist_ok=True)
    checks, info = check()
    (out / "field_case_drawing.svg").write_text(drawing(checks, info), encoding="utf-8")
    (out / "field_case_template_a4.svg").write_text(template_a4(), encoding="utf-8")
    for h in holes():
        X, Y = panel_xy(h[4], h[5])
        size = f"Φ{h[6]:g}" if h[3] == "circle" else f"{h[6][0]:g}×{h[6][1]:g}"
        print(f"{CIRCLED[h[0] - 1]} {'正面' if h[1] == 'front' else '背面'} {h[2]:<22} {size:<10} X {X:6.2f}  Y {Y:6.2f}  z {h[5] + PANEL_CZ:.2f}")
        if h[3] == "rect":
            for s, t in usb_chain(h):
                cx, cy = panel_xy(s, t)
                print(f"   └ 周りの下穴 Φ{USB_CORNER_D:g}{'':<17} X {cx:6.2f}  Y {cy:6.2f}")
    print("\n".join(checks))
    print(f"出力 → {out}")


if __name__ == "__main__":
    main()
