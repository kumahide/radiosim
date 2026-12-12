"""
webui/readouts.py
=================
左の列の「結果（選択中の行）」の表の**行の並び**（見出しの名前・語・単位・説明）。

画面（`app.js` の `buildReadout`）はこの並びを組むだけで、値は見出しの同じ名前の欄
（`webui/worker.py` の `_item_fields`）から埋める。表ごとに 1 つの関数＝リンクバジェット・距離・
アンテナの指向・第1フレネルゾーン。`webui/server.py` から割り出した（B-437＝分割閾値）。
"""

from __future__ import annotations

from typing import Any

from core import i18n
from core import units

#: 損失の内訳（入力の列の下）＝(見出しの鍵, 字の鍵, 単位)。上から足し引きの順。
_BREAKDOWN = (
    ("eirp", "pl_eirp", "dBm"),
    ("fspl", "pl_fspl", "dB"),
    ("diff_loss", "pl_diff_loss", "dB"),
    ("veg_loss", "pl_veg_loss", "dB"),
    ("env_loss", "pl_env_loss", "dB"),
    ("rain_loss", "pl_rain_loss", "dB"),
    ("gas_loss", "pl_gas_loss", "dB"),
    ("total_loss", "pl_total_loss", "dB"),
    ("gain_rx", "pl_rx_ant_g", "dBi"),
    ("p_rx", "pl_rx_level", "dBm"),
    ("sens", "pl_threshold", "dBm"),
    ("margin", "pl_act_margin", "dB"),
)

#: 内訳の主な数値の短い説明（I-261＝初めての人向け・指したときだけ出す）＝見出し → 字の鍵。
#: 🔑 説明を足しすぎない（⑧）＝式で言える 3 つだけ。損失の項は名前が意味を言う。
_BREAKDOWN_TIPS = {"eirp": "tip_pl_eirp", "fspl": "tip_pl_fspl", "margin": "tip_pl_margin"}

#: 距離の項目（リンクバジェットの下の別の表）＝(見出しの鍵, 字の鍵, 単位)。
#: リンクバジェットの足し引きの項ではないので、同じ表に混ぜない（2026-11-10 経営者の指示）。
_DISTANCES = (
    ("slant", "pl_slant_dist", "m"),
    ("horiz", "pl_horiz_dist", "m"),
)

#: アンテナの向きの項目（距離の表の下の別の表・B-436）＝(見出しの鍵, 字の鍵, 単位)。
#: 3.9 の帳票の「TX指向 (AZ/EL)」と同じ語。値は「真方位 / 仰角」の 1 つの字。
_AIMS = (
    ("aim_tx", "pl_aim_tx", "°"),
    ("aim_rx", "pl_aim_rx", "°"),
)

#: 第 1 フレネルゾーンの遮り方の項目（指向の表の下の別の表・B-437）＝(見出しの鍵, 字の鍵, 単位)。
#: 3.9 の旧画面の「伝搬環境」の枠の 2 行と同じ語。率は 100% で頭打ち＝突き抜けた分は深さで読む（I-077）。
_CLEARANCES = (
    ("f1_obs", "pl_f1_obs", "%"),
    ("f1_depth", "pl_f1_depth", units.F1_DEPTH_UNIT),
)


def breakdown() -> "list[dict[str, Any]]":
    """損失の内訳の行の表（値は見出しの同じ名前の欄・桁は `units.DB_DECIMALS`）。"""
    rows = [{"name": n, "label": i18n.t(k), "unit": u, "digits": units.DB_DECIMALS}
            for n, k, u in _BREAKDOWN]
    for r in rows:
        if r["name"] in _BREAKDOWN_TIPS:
            r["tip"] = i18n.t(_BREAKDOWN_TIPS[r["name"]])
    return rows


def distances() -> "list[dict[str, Any]]":
    """距離の項目の行の表（値は見出しの同じ名前の欄）。

    見出しには整形済みの字（`units.format_distance`＝桁区切りあり）が載る＝`text` の行は
    JS が桁をそろえずそのまま出す。
    """
    return [{"name": n, "label": i18n.t(k), "unit": u, "text": True}
            for n, k, u in _DISTANCES]


def aims() -> "list[dict[str, Any]]":
    """アンテナの向きの項目の行の表（値は見出しの同じ名前の欄＝整形済みの字・B-436）。

    行を指すと出る説明＝真北が基準であることと、磁石のコンパスとのずれ（3.9 と同じ注記）。
    """
    tip = i18n.t("tip_aim")
    return [{"name": n, "label": i18n.t(k), "unit": u, "text": True, "tip": tip}
            for n, k, u in _AIMS]


def clearances() -> "list[dict[str, Any]]":
    """第 1 フレネルゾーンの遮り方の項目の行の表（値は見出しの同じ名前の欄＝整形済みの字・B-437）。

    行を指すと出る説明＝率は 100% で止まり、突き抜けた深さは侵入深さで読むこと。
    """
    tip = i18n.t("tip_f1")
    return [{"name": n, "label": i18n.t(k), "unit": u, "text": True, "tip": tip}
            for n, k, u in _CLEARANCES]
