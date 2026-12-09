"""
apps/field/cli.py
==================
RadioSim Fieldの**コマンドライン**（phase 1・増分4）。リポジトリの直下から:

    python -m apps.field.cli template 雛形.json      … ヘッダの雛形を書き出す
    python -m apps.field.cli record --template 雛形.json --port COM5
                                                      … RX を繋いで測る
    python -m apps.field.cli export セッション 出力.csv
                                                      … 本体のバッチ CSV へ書き出す
    python -m apps.field.cli probe --port-a COM3 --port-b COM4 --root 測定データ
                                                      … 2 台の動作確認（人の操作なし）
    python -m apps.field.cli bench run --port-a COM3 --port-b COM4 --root 測定データ
                                                      … ステージ0 の机上試験（2 台・両方向）
    python -m apps.field.cli bench analyze 机上試験 --ref ref.json --calib-dir 校正
                                                      … 判定と、個体ごとの校正ファイル
    python -m apps.field.cli cont --port COM3 --seconds 60 --ref ref.json
                                                      … 連続送信で TX の出力を測る（2.4 GHz だけ）
    python -m apps.field.cli monitor --port COM4     … 受信を眺めるだけ（何も保存しない）
    python -m apps.field.cli settings --port COM4 --band 2400 --role tx --power 10
                                                      … 機器の設定を表示する・変える
    python -m apps.field.cli gnss log --port COM5 --root 測定データ
                                                      … GNSS の生データを記録する（静止観測）
                             [--ntrip geortk.jp:2101/tamtam]  … NTRIP の補正も流す（ntrip.py）
    python -m apps.field.cli gnss attach gnss-… セッション --endpoint rx
                                                      … 受信機の解をセッションの gnss.csv へ足す

**測っている間のキー**（`record`）
    m … アンテナを動かし始める（次に据えるまでの受信はウィンドウに入れない）
    p … 次の置き場所に据えた（置き場所の番号が 1 つ進む）
    q … 終える（Ctrl+C でも同じ。終了の時刻が記録される）

⚠️ **GUI は作らない**（ステージ2 で運用してから判断する＝§6.1-5C）。ここは入口を並べるだけで、
記録の中身は `recorder.py`、ウィンドウの集計は `aggregate.py` が持つ。
⚠️ シリアルポートには pyserial を使う（`requirements-field.txt`）。**本体の依存には
入れない**＝本体の配布物に要らないものを混ぜない。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess  # nosec B404 — 固定の git 呼び出しだけ（刻印のコミットを取る）
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from apps.field.aggregate import (
    aggregate,
    body_tx_power_notice,
    censored_fraction,
    link_lost_total,
    write_batch_csv,
)
from apps.field.bench import (
    PROBE_MAX_DROP_DB,
    PROBE_MIN_RATE,
    STAGES,
    BenchError,
    BenchRunner,
    LevelChange,
    ProbeLink,
    compare_probe_levels,
    default_plan,
    find_probe_baseline,
    judge_firmware,
    plan_band,
    write_probe,
)
from apps.field.bench_analysis import (
    add_tx_output,
    analyze,
    read_ref,
    ref_template,
    render_markdown,
    write_calibrations,
    write_ref,
    write_report,
)
from apps.field.calib import DeviceCalibration, read_device_calibration
from apps.field.gnss import LOG_BAUD, GnssError, GnssLogger, PortLost, attach_to_session
from apps.field.mavlink.dialect import load_dialect
from apps.field.mavlink.reader import FrameStream, ReadStats, mac, sample_band
from apps.field.ntrip import PASSWORD_ENV, Caster, NtripClient, NtripRelay
from apps.field.recorder import Recorder, check_template, header_template, now_utc, replay
from apps.field.session import (
    BANDS,
    BLOCK_MS_RANGE,
    CHANNELS_BY_BAND,
    GNSS_FILE,
    Event,
    SessionError,
    read_events,
    read_header,
    read_raw,
    read_rx_samples,
    rssi_saturated,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WAIT_HINT_S = 5.0          # 設定が届かないときに案内を出すまでの秒数
_STATUS_EVERY_S = 1.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m apps.field.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("template", help="ヘッダの雛形（JSON）を書き出す")
    p.add_argument("path", type=Path)

    p = sub.add_parser("record", help="RX を繋いで測る")
    p.add_argument("--template", type=Path, required=True)
    p.add_argument("--port", required=True, help="RX の COM ポート（例: COM5）")
    p.add_argument("--baud", type=int, default=115200)
    # 既定を置かない＝作業ディレクトリ（公開リポジトリの直下になりがち）に
    # 測定データが溜まるのを防ぐ。
    p.add_argument("--root", type=Path, required=True,
                   help="セッションのフォルダを作る場所")
    p.add_argument("--calib", type=Path,
                   help="個体ごとの校正ファイルのフォルダ（bench analyze --calib-dir で作る）")

    p = sub.add_parser("export", help="セッションを本体のバッチ CSV へ書き出す")
    p.add_argument("session", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--recover", action="store_true",
                   help="終了の記録が無いセッション（途中で落ちた）を、最後に読めた時刻で"
                        "終えたものとして扱う")

    p = sub.add_parser("probe", help="2 台の動作確認（両方向を短く測る・人の操作なし）")
    p.add_argument("--port-a", required=True)
    p.add_argument("--port-b", required=True)
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--root", type=Path, required=True, help="動作確認のフォルダを作る場所")
    p.add_argument("--seconds", type=float, default=10.0, help="1 方向を測る秒数")
    p.add_argument("--band", choices=BANDS, default="920", help="帯域（2 台ともこれに切り替える）")
    p.add_argument("--power", type=float,
                   help="送信電力（dBm・省略すると帯域の既定＝920 は 13・2400 は 15）")
    p.add_argument("--channel", type=int,
                   help="チャネル（省略すると帯域の既定＝920 は 0・2400 は 1）")
    p.add_argument("--new-baseline", action="store_true",
                   help="受信レベルを前回の合格と比べず、今回を次からの基準にする"
                        "（2 台の置き方を変えたとき）")

    p = sub.add_parser("bench", help="ステージ0 の机上試験")
    bench = p.add_subparsers(dest="bench_command", required=True)
    q = bench.add_parser("plan", help="計画の雛形（JSON）を書き出す")
    q.add_argument("path", type=Path)
    q.add_argument("--band", choices=BANDS, default="920",
                   help="帯域（1 回の机上試験は 1 帯域）")
    q = bench.add_parser("ref", help="ステージ0b の実測値を書く雛形（JSON）を書き出す")
    q.add_argument("path", type=Path)
    q = bench.add_parser("run", help="2 台をつないで測る")
    q.add_argument("--port-a", required=True)
    q.add_argument("--port-b", required=True)
    q.add_argument("--baud", type=int, default=115200)
    q.add_argument("--root", type=Path, required=True, help="机上試験のフォルダを作る場所")
    q.add_argument("--plan", type=Path, help="計画（省略すると --band の既定）")
    q.add_argument("--band", choices=BANDS,
                   help="帯域（省略すると計画の帯域・計画も省略すると 920）")
    q.add_argument("--only", help=f"測るステージをカンマで（{','.join(STAGES)}）")
    q = bench.add_parser("analyze", help="判定する（測り直さずに何度でも）")
    q.add_argument("directory", type=Path)
    q.add_argument("--ref", type=Path, help="ステージ0b の実測値")
    q.add_argument("--calib-dir", type=Path, help="個体ごとの校正ファイルを書くフォルダ")

    p = sub.add_parser("cont", help="連続送信で TX の出力を測る（2.4 GHz だけ・ステージ0b）")
    p.add_argument("--port", required=True)
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--seconds", type=int, default=60)
    p.add_argument("--ref", type=Path, required=True, help="結果を足す ref（無ければ作る）")
    p.add_argument("--reading", choices=("avg", "burst"), default="avg",
                   help="測定器の読みの種類（avg＝平均電力・burst＝バースト中の電力）")
    p.add_argument("--pad-db", type=float, default=0.0,
                   help="SMA 端から測定器までの間に入れた減衰（dB）")

    p = sub.add_parser("settings",
                       help="機器の設定を表示する・変える（変えたら読み戻して確かめる）")
    p.add_argument("--port", required=True, help="機器の COM ポート（例: COM4）")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--band", choices=(*BANDS, "both"),
                   help="帯域（チャネル・間隔・電力は帯域ごとに別に持つ。省略すると機器の今の帯域）。"
                        "both＝TX は 2 帯域をブロックごとに交互に送り・RX は両方を聞く"
                        "（帯域ごとの値を 1 帯域ずつ決めてから最後に both）")
    p.add_argument("--block", type=int,
                   help=f"both の 1 ブロックの長さ（{BLOCK_MS_RANGE[0]}〜{BLOCK_MS_RANGE[1]} ms・"
                        "既定 10000＝機器が持つ）")
    p.add_argument("--role", choices=("tx", "rx"))
    p.add_argument("--channel", type=int,
                   help="920＝0〜6（920.8 MHz＋0.2 MHz×番号）・2400＝1〜13")
    p.add_argument("--interval", type=int, help="送信の間隔（920＝250〜10000・2400＝20〜10000 ms）")
    p.add_argument("--power", type=float,
                   help="送信電力（920＝0〜13 dBm の整数・2400＝2〜20 dBm の 0.25 刻み）")

    p = sub.add_parser("monitor", help="受信を眺めるだけ（何も保存しない・q で終了）")
    p.add_argument("--port", required=True, help="見る機器の COM ポート（例: COM4）")
    p.add_argument("--baud", type=int, default=115200)

    p = sub.add_parser("gnss", help="GNSS 受信機（静止観測）")
    gnss = p.add_subparsers(dest="gnss_command", required=True)
    q = gnss.add_parser("log", help="生データ（RAWX・SFRBX）を記録する（q で終了）")
    q.add_argument("--port", required=True, help="受信機の COM ポート（例: COM5）")
    q.add_argument("--baud", type=int, default=38400,
                   help=f"受信機の始めの速度（記録中は {LOG_BAUD} に上げ、終えたら戻す）")
    q.add_argument("--root", type=Path, required=True, help="記録のフォルダを作る場所")
    q.add_argument("--ntrip", metavar="HOST:PORT/MOUNT",
                   help="NTRIP の補正を受けて受信機へ流す（例: geortk.jp:2101/tamtam）。"
                        "無指定なら流さない")
    q.add_argument("--ntrip-user", help=f"caster の利用者名（パスワードは環境変数 {PASSWORD_ENV}）")
    q = gnss.add_parser("attach", help="生ログの受信機の解（NAV-PVT）を、無線のセッションの"
                                       "期間の分だけそのセッションの gnss.csv へ足す")
    q.add_argument("log", type=Path, help="GNSS の生ログのフォルダ（gnss-…）")
    q.add_argument("session", type=Path, help="無線のセッションのフォルダ（同じ PC で取ったもの）")
    q.add_argument("--endpoint", choices=("tx", "rx"), required=True,
                   help="受信機を置いた端点")
    q.add_argument("--recover", action="store_true",
                   help="終了の記録が無いセッション（途中で落ちた）を、最後に読めた時刻で"
                        "終えたものとして扱う")

    args = parser.parse_args(argv)
    try:
        if args.command == "template":
            return _template(args.path)
        if args.command == "record":
            return _record(args)
        if args.command == "probe":
            return _probe(args)
        if args.command == "bench":
            return _bench(args)
        if args.command == "cont":
            return _cont(args)
        if args.command == "monitor":
            return _monitor(args)
        if args.command == "settings":
            return _settings(args)
        if args.command == "gnss":
            return _gnss_log(args) if args.gnss_command == "log" else _gnss_attach(args)
        return _export(args)
    except SessionError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 2


# --- template ----------------------------------------------------------------


def _template(path: Path) -> int:
    if path.exists():
        print(f"エラー: 既にあります（上書きしません）: {path}", file=sys.stderr)
        return 2
    path.write_text(
        json.dumps(header_template(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"雛形を書き出しました: {path}")
    print("null の欄を埋めてください。rx.radio は受信感度だけ（残りは RX から届きます）。"
          "TX の無線設定は書きません（TX が空中で送り、RX が中継します）。")
    print("校正値は書きません。record --calib で、個体ごとの校正ファイル（bench analyze "
          "--calib-dir で作ったもの）から個体 ID で読んで写します。")
    return 0


def _load_template(
    path: Path, calib_dir: Path | None = None
) -> tuple[dict[str, Any], dict[str, DeviceCalibration] | None]:
    try:
        template = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise SessionError(f"雛形がありません: {path}") from e
    except json.JSONDecodeError as e:
        raise SessionError(f"雛形が JSON として読めません: {path}（{e}）") from e
    calibrations = None
    if calib_dir is not None:
        # 雛形で校正値を書いていない端点だけ、個体 ID で校正ファイルを引く。
        calibrations = {}
        for role in ("tx", "rx"):
            end = template.get(role) or {}
            device = end.get("device_id")
            if "calibration" not in end and isinstance(device, str):
                calibrations[device.lower()] = read_device_calibration(calib_dir, device)
    check_template(template, calibrations)
    return template, calibrations


# --- record ------------------------------------------------------------------


def _record(args: argparse.Namespace) -> int:
    # 現場で気づくと測れないので、繋ぐ前に
    template, calibrations = _load_template(args.template, args.calib)
    recorder = Recorder(args.root, template, software_commit=software_commit(),
                        calibrations=calibrations)
    serial = _import_serial()
    keys = _Keyboard()
    try:
        opened = serial.Serial(args.port, args.baud, timeout=0.1)
    except serial.SerialException as e:
        raise SessionError(f"ポートを開けません: {args.port}（{e}）") from e
    print("RX と TX の設定を待っています…（q で中止）")
    started_wait = time.monotonic()
    hinted = False
    started_at: float | None = None       # 最初の帯域が始まった時
    hinted_bands: set[str] = set()
    reported_errors: set[str] = set()
    last_status = 0.0
    with opened as port:
        try:
            while True:
                chunk = port.read(max(1, port.in_waiting))
                recorder.feed(chunk, now_utc())
                if recorder.state == "stopped":
                    break                                 # 設定が変わった
                if recorder.state == "waiting" and not hinted \
                        and time.monotonic() - started_wait > _WAIT_HINT_S:
                    # RX も TX も設定を 1 秒ごとに送る（増分5）＝届かないのは配線か
                    # ポート・ファームの側（TX なら電波の側）。
                    if any(role == "rx" for _, role in recorder.waiting_for):
                        print("RX の設定が届きません。ポートと RX の電源、RX の役割"
                              "（role rx）を確かめてください。")
                    else:
                        print("TX の設定が届きません（RX は動いています）。TX の電源・"
                              "チャネル・個体 ID（雛形の tx.device_id）を確かめてください。")
                    hinted = True
                if recorder.state in ("placed", "moving"):
                    if started_at is None:
                        started_at = time.monotonic()
                    _hint_late_bands(recorder, started_at, hinted_bands, reported_errors)
                key = keys.poll()
                if key == "q":
                    break
                if key == "m" and recorder.state == "placed":
                    recorder.move(now_utc())
                    print("\n移動中（据えたら p）")
                elif key == "p" and recorder.state == "moving":
                    slot = recorder.place(now_utc())
                    print(f"\n置き場所 {slot} に据えました")
                if time.monotonic() - last_status >= _STATUS_EVERY_S:
                    _print_status(recorder)
                    last_status = time.monotonic()
        except KeyboardInterrupt:
            pass
        finally:
            recorder.stop(now_utc())
    print()
    if recorder.directory is None:
        print("設定が届かないまま終えました（セッションは作っていません）。")
        return 1
    if recorder.config_changed:
        print("RX か TX の設定が途中で変わったので終えました。続けるなら新しいセッションで"
              "測ってください。")
    directories = recorder.directories
    counts = recorder.samples_by_band
    if len(directories) == 1 and not recorder.band_errors:
        print(f"セッション: {recorder.directory}（受信 {recorder.samples_written} 件）")
    else:
        for band, directory in directories.items():
            print(f"セッション（{_band_label(band)}）: {directory}（受信 {counts[band]} 件）")
    for band, reason in recorder.band_errors.items():
        print(f"{_band_label(band)} は記録できませんでした: {reason}")
    for band in _late_bands(recorder):
        print(f"{_band_label(band)} の設定が届かないまま終えました（{_band_label(band)} の"
              "セッションは作っていません）。")
    _print_read_stats(recorder.stats, recorder.foreign)
    return 0


def _band_label(band: str) -> str:
    return {"920": "920 MHz", "2400": "2.4 GHz"}.get(band, band)


def _late_bands(recorder: Recorder) -> list[str]:
    """記録が始まった後も設定を待っている帯域（2 帯域を交互に送る TX の片方）。"""
    if not recorder.directories:
        return []
    return sorted({band for band, _ in recorder.waiting_for if band is not None})


def _hint_late_bands(
    recorder: Recorder, started_at: float, hinted: set[str], reported: set[str]
) -> None:
    """記録が始まった後に、片方の帯域が始まらない・始められないことを 1 回ずつ知らせる。"""
    for band, reason in recorder.band_errors.items():
        if band not in reported:
            print(f"\n{_band_label(band)} は記録できません（もう片方は続けます）: {reason}")
            reported.add(band)
    if time.monotonic() - started_at <= _WAIT_HINT_S:
        return
    for band in _late_bands(recorder):
        if band not in hinted:
            print(f"\n{_band_label(band)} の設定が届きません＝{_band_label(band)} の記録は"
                  "まだ始まっていません（届けば、据えている間ならその置き場所から始めます）。")
            hinted.add(band)


def _print_status(recorder: Recorder) -> None:
    state = {"waiting": "設定待ち", "placed": "据え置き", "moving": "移動中"}.get(
        recorder.state, recorder.state
    )
    slot = "" if recorder.slot is None or recorder.slot < 0 else f" 置き場所 {recorder.slot}"
    counts = recorder.samples_by_band
    if len(counts) > 1 or (counts and _late_bands(recorder)):
        received = "  ".join(f"{_band_label(b)} {n} 件" for b, n in counts.items())
        received = f"受信 {received}"
    else:
        received = f"受信 {recorder.samples_written} 件"
    print(
        f"\r{state}{slot}  {received}"
        f"  CRC 不一致 {recorder.stats.crc_errors}  別の組 {recorder.foreign}   ",
        end="",
        flush=True,
    )


def software_commit() -> str:
    """刻印に入れるコミット。**作業ツリーが汚れていたら `-dirty` を付ける**＝
    コミットの名前だけでは、実際に動いたコードを後から再現できない。"""
    try:
        head = subprocess.run(  # nosec B603,B607 — 固定の git 呼び出し
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=_REPO_ROOT, capture_output=True, text=True, check=True,
        ).stdout.strip()
        dirty = subprocess.run(  # nosec B603,B607 — 固定の git 呼び出し
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=_REPO_ROOT, capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as e:
        raise SessionError(
            f"コミットを取れません（刻印に要ります）: {e}"
        ) from e
    return head + ("-dirty" if dirty else "")


def _import_serial() -> Any:
    try:
        import serial  # type: ignore[import-not-found]
    except ImportError as e:
        raise SessionError(
            "pyserial が入っていません: python -m pip install -r requirements-field.txt"
        ) from e
    return serial


class _Keyboard:
    """押されたキーを待たずに 1 つ返す（Windows のコンソール）。"""

    def __init__(self) -> None:
        try:
            import msvcrt
        except ImportError as e:
            raise SessionError("キー操作は Windows のコンソールでだけ使えます") from e
        self._msvcrt = msvcrt

    def poll(self) -> str | None:
        if not self._msvcrt.kbhit():
            return None
        return self._msvcrt.getwch().lower()


class _KeepAwake:
    """包んだあいだ Windows をスリープさせず、画面も消さない（抜けると元に戻す）。

    バッテリー駆動の X13 は無操作 5 分でスリープし、記録が止まる（2026-10-16 に設定を確認）。
    画面も起こしておく＝Modern Standby の機種は画面が消えると待機に入ることがあり、現場で
    状態の行を見る用にも合う。⚠️ 蓋を閉じたときのスリープは防げない。Windows 以外では何もしない。
    """

    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    ES_DISPLAY_REQUIRED = 0x00000002

    def __init__(self, kernel32: Any = None) -> None:
        if kernel32 is None and sys.platform == "win32":
            import ctypes
            kernel32 = ctypes.windll.kernel32
        self._kernel32 = kernel32
        self.held = False

    def __enter__(self) -> _KeepAwake:
        if self._kernel32 is not None:
            # 前の状態が返る＝0 は失敗
            self.held = self._kernel32.SetThreadExecutionState(
                self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED | self.ES_DISPLAY_REQUIRED
            ) != 0
        return self

    def __exit__(self, *exc: object) -> None:
        if self._kernel32 is not None:
            self._kernel32.SetThreadExecutionState(self.ES_CONTINUOUS)
        self.held = False


def _say_awake(awake: _KeepAwake, during: str) -> None:
    if awake.held:
        print(f"{during}はスリープせず画面も消しません（蓋は開けたままに）")
    else:
        print("⚠️ スリープを止められませんでした＝電源の設定でスリープを切ってください")


# --- export ------------------------------------------------------------------


def _export(args: argparse.Namespace) -> int:
    directory: Path = args.session
    header = read_header(directory)
    events = list(read_events(directory))
    samples = list(read_rx_samples(directory))
    if not events or events[-1].kind != "stop":
        if not args.recover:
            raise SessionError(
                "終了の記録がありません（測定が途中で落ちた）。最後に読めた時刻で"
                "終えたものとして扱うなら --recover を付けてください"
            )
        last = _last_read_time(directory)
        print(f"注意: 終了の記録が無いので、最後に読めた時刻 {last} で終えたものとして扱います")
        events.append(Event(last, "stop"))
    windows = aggregate(header, samples, events)
    write_batch_csv(args.out, header, windows)

    censored = sum(1 for w in windows if w.censored)
    saturated = sum(1 for w in windows if w.saturated)
    print(f"書き出しました: {args.out}")
    print(body_tx_power_notice(header))
    print(f"ウィンドウ {len(windows)} 個・打ち切り {censored} 個（{censored_fraction(windows):.0%}）"
          f"・受信が強すぎて測れない（飽和）{saturated} 個")
    # 電波で届いたのに PC までの間で落ちた分（打ち切りには数えていない）。ウィンドウに振れた分が
    # 総数より少なければ、残りは電波の欠けと混ざっていてどのウィンドウの分か分からなかった。
    lost_on_link = sum(1 for w in windows if w.lost_on_link)
    print(
        f"受信機から PC までの間で落ちたサンプル {link_lost_total(samples)} 件"
        f"（ウィンドウに振った {sum(w.link_lost for w in windows)} 件・全部落ちたウィンドウ {lost_on_link} 個）"
    )
    for slot in sorted({w.spatial_slot for w in windows}):
        members = [w for w in windows if w.spatial_slot == slot]
        cut = sum(1 for w in members if w.censored)
        hot = sum(1 for w in members if w.saturated)
        print(f"  置き場所 {slot}: ウィンドウ {len(members)} 個・打ち切り {cut} 個・飽和 {hot} 個")

    again = replay(directory)
    _print_read_stats(again.stats, again.foreign)
    if again.samples != samples:
        # samples.csv が生ログと食い違う＝どちらかが壊れている。ウィンドウはもう書いたが、
        # そのまま使ってよい状態ではない。
        print(
            "警告: samples.csv と、生ログからの読み直しが一致しません"
            f"（{len(samples)} 件 / {len(again.samples)} 件）",
            file=sys.stderr,
        )
        return 1
    return 0


def _last_read_time(directory: Path) -> str:
    last = None
    for pc_utc, _chunk in read_raw(directory):
        last = pc_utc
    if last is None:
        raise SessionError("生ログが空なので、終えた時刻を決められません")
    return last


def _print_read_stats(stats: Any, foreign: int) -> None:
    """読み取りの健全性。**UART で落ちた分は、電波で届かなかった分と見分けが付かない**
    ので、打ち切りを読む前に必ず見る数（しきい値は受け入れ試験で決める）。"""
    print(
        f"UART: フレーム {stats.frames}・CRC 不一致 {stats.crc_errors}"
        f"（{stats.error_fraction:.2%}）・読み飛ばし {stats.skipped_bytes} バイト"
        f"・末尾の切れ {stats.truncated_tail} バイト・別の組のサンプル {foreign}"
    )


# --- bench -------------------------------------------------------------------


def _bench(args: argparse.Namespace) -> int:
    command = args.bench_command
    if command in ("plan", "ref"):
        path: Path = args.path
        if path.exists():
            print(f"エラー: 既にあります（上書きしません）: {path}", file=sys.stderr)
            return 2
        payload = default_plan(args.band) if command == "plan" else ref_template()
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
        print(f"書き出しました: {path}")
        return 0
    if command == "analyze":
        ref = read_ref(args.ref) if args.ref else None
        report = analyze(args.directory, ref)
        report["firmware_label"] = describe_firmware(report["firmware_version"])
        j, m = write_report(args.directory, report)
        print(render_markdown(report))
        print(f"書き出しました: {m}・{j}")
        if args.calib_dir:
            for line in write_calibrations(report, args.calib_dir):
                print(line)
        return 0
    plan = default_plan(args.band or "920")
    if args.plan:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        # 計画に帯域の欄が無ければ --band（省略なら 920）を足す＝判定が帯域を引けるように。
        plan.setdefault("band", args.band or "920")
        if args.band is not None and plan_band(plan) != args.band:
            raise SessionError(
                f"計画の帯域（{plan_band(plan)}）と --band（{args.band}）が違います")
    stages = tuple(s.strip() for s in args.only.split(",")) if args.only else STAGES
    with _KeepAwake() as awake:
        _say_awake(awake, "試験中")
        serial = _import_serial()
        ports = {
            "a": _ReopeningPort(serial, args.port_a, args.baud),
            "b": _ReopeningPort(serial, args.port_b, args.baud),
        }
        runner = BenchRunner(
            args.root, ports, plan, clock=now_utc, prompt=_prompt, say=print,
            software_commit=software_commit(),
        )
        print(f"机上試験: {runner.directory}")
        try:
            runner.run(stages)
        except KeyboardInterrupt:
            print("\n中断しました（ここまでの記録は残っています）")
            return 1
        except BenchError as e:
            print(f"\n止まりました: {e}（ここまでの記録は残っています）", file=sys.stderr)
            return 2
        finally:
            for port in ports.values():
                port.close()
    print(f"終わりました。判定: python -m apps.field.cli bench analyze {runner.directory}")
    return 0


# --- probe -------------------------------------------------------------------


def _probe(args: argparse.Namespace) -> int:
    defaults = default_plan(args.band)
    power = defaults["power_dbm"] if args.power is None else args.power
    channel = defaults["channel"] if args.channel is None else args.channel
    with _KeepAwake() as awake:
        _say_awake(awake, "動作確認中")
        serial = _import_serial()
        commit = software_commit()
        ports = {
            "a": _ReopeningPort(serial, args.port_a, args.baud),
            "b": _ReopeningPort(serial, args.port_b, args.baud),
        }
        try:
            runner = BenchRunner(
                args.root, ports, {"band": args.band,
                                   "probe": {"seconds": args.seconds, "power_dbm": power,
                                             "channel": channel}},
                clock=now_utc, prompt=_no_prompt, say=print, software_commit=commit,
                purpose="probe",
            )
            print(f"動作確認: {runner.directory}（{args.band} MHz 帯）")
            return run_probe(runner, seconds=args.seconds, power_dbm=power,
                             channel=channel, software_commit=commit,
                             same_source=_same_firmware_source, say=print,
                             new_baseline=args.new_baseline)
        except BenchError as e:
            print(f"\n止まりました: {e}", file=sys.stderr)
            return 2
        finally:
            for port in ports.values():
                port.close()


def run_probe(
    runner: BenchRunner, *, seconds: float, power_dbm: float, channel: int,
    software_commit: str, same_source: Any, say: Any, new_baseline: bool = False,
) -> int:
    """動作確認を回して判定を表示し、`probe.json` に残す。全部合格なら 0、でなければ 1。

    受信レベルは、同じ `root` で同じ 2 台・同じ設定が前に合格したときと比べる（I-245）。
    """
    links = runner.probe(duration_s=seconds, power_dbm=power_dbm, channel=channel)
    firmware = runner.units["a"].config.fields["firmware_version"]   # type: ignore[union-attr]
    fw_ok, fw_note = judge_firmware(firmware, software_commit, same_source)
    crc = {u: unit.stream.stats.crc_errors for u, unit in runner.units.items()}
    crc_ok = not any(crc.values())
    units = {u: unit.device_id for u, unit in runner.units.items()}
    settings = {"band": runner.plan.get("band"), "power_dbm": power_dbm, "channel": channel}
    # 飽和（生値 −256・B-361）した回は受信レベルが測れていない＝比べない（合否は変えない）。
    saturated = sum(link.saturated for link in links)
    baseline = (None if new_baseline or saturated
                else find_probe_baseline(runner.directory.parent, units=units, settings=settings))
    levels = [] if baseline is None else compare_probe_levels(links, units, baseline[1])
    say("\n判定")
    say(f"  {_mark(fw_ok)} ファーム {describe_firmware(firmware)}: {fw_note}")
    for link in links:
        say(f"  {_mark(link.ok)} {_probe_line(link)}")
    if saturated:
        say(f"  ⚠️ 受信が強すぎます（生値 −256＝飽和 {saturated} 件）。2 台を離すか"
            "アッテネータを入れてください。今回は受信レベルを前回と比べず、"
            "次からの基準にもしません")
    elif baseline is None:
        why = ("前回と比べません（--new-baseline）" if new_baseline
               else "同じ 2 台・帯域・電力・チャネルで合格した前回の記録がありません")
        say(f"  ・ 受信レベル: {why}＝今回が合格なら次からの基準です"
            "（基準にする前に BENCH.md の「アンテナの点検」）")
    else:
        for level in levels:
            say(f"  {_mark(level.ok)} {_level_line(level, baseline[0])}")
    levels_ok = all(level.ok for level in levels)
    say(f"  {_mark(crc_ok)} USB の読み取り: "
        + "・".join(f"{u.upper()} の CRC 不一致 {n}" for u, n in crc.items()))
    passed = fw_ok and crc_ok and levels_ok and all(link.ok for link in links)
    if passed:
        say("すべて合格です。")
    else:
        say("合格しなかった項目があります。")
        if not all(link.air_ok for link in links):
            say(f"  受信率の目安は {PROBE_MIN_RATE:.0%} 以上です（動作確認のための目安で、"
                "ステージ0 のしきい値ではありません）。アッテネータを 0 dB にするか、"
                "配線と U.FL の接続を確かめてください。")
        if any(link.usb_lost for link in links) or not crc_ok:
            say("  USB の読み取りで落ちたデータがあります。USB ケーブルを替えるか、"
                "ハブを通さずに PC へ直接つないでください。")
        if not levels_ok:
            say(f"  受信レベルが前回の合格より {PROBE_MAX_DROP_DB:.0f} dB を超えて下がりました。"
                "置き方を変えていなければ、コネクタ（U.FL・SMA）とアンテナの根元を押して"
                "値が戻るか確かめてください（BENCH.md の「アンテナの点検」）。"
                "置き方を変えたなら --new-baseline を付けて測り直してください。")
    path = write_probe(runner.directory, {
        "passed": passed,
        "software_commit": software_commit,
        "firmware": {"version": firmware, "ok": fw_ok, "note": fw_note},
        "units": units,
        "settings": {"band": runner.plan.get("band"), "seconds": seconds,
                     "power_dbm": power_dbm, "channel": channel},
        "min_rate": PROBE_MIN_RATE,
        "links": [dict(asdict(link), rate=link.rate, air_ok=link.air_ok, ok=link.ok)
                  for link in links],
        "crc_errors": crc,
        "level_check": {
            "baseline": None if baseline is None else baseline[0],
            "new_baseline": new_baseline,
            "saturated": saturated > 0,
            "max_drop_db": PROBE_MAX_DROP_DB,
            "links": [dict(tx_unit=x.tx_unit, rx_unit=x.rx_unit, now=x.now, before=x.before,
                           change_db=x.change_db, ok=x.ok) for x in levels],
        },
    })
    say(f"記録: {path}")
    return 0 if passed else 1


def _probe_line(link: ProbeLink) -> str:
    if link.rssi_min is not None:
        level = f"受信レベル（生値）{link.rssi_min}〜{link.rssi_max}・雑音フロア {link.noise_floor}"
    elif link.saturated:
        level = "受信レベル（生値）は測れない"
    else:
        level = "受信なし"
    if link.saturated:
        level += f"・飽和 {link.saturated} 件"
    return (f"{link.tx_unit.upper()}→{link.rx_unit.upper()}: 電波で受信 "
            f"{link.received + link.usb_lost}/{link.sent}（{link.rate:.0%}）・"
            f"USB の欠け {link.usb_lost}・{level}")


def _level_line(level: LevelChange, baseline: str) -> str:
    head = f"{level.tx_unit.upper()}→{level.rx_unit.upper()} の受信レベル（生値の中央値）"
    if level.change_db is None:
        now = "受信なし" if level.now is None else f"{level.now:g}"
        return f"{head} {now}: 前回（{baseline}）と比べられません"
    return (f"{head} {level.now:g}: 前回 {level.before:g}（{baseline}）から "
            f"{level.change_db:+.1f} dB")


def _mark(ok: bool) -> str:
    return "✓" if ok else "✗"


def _no_prompt(message: str) -> str:
    raise BenchError(f"動作確認では人に頼みません: {message}")


# ファームのソース＝ビルドに入るもの。文書（`*.md`）は入らない（B-360）。
_FIRMWARE_SOURCE = ("apps/field/firmware", ":(exclude)apps/field/firmware/*.md")
_SUBJECT_MAX = 30          # 件名を 1 行の表示に収める長さ（超えたら … で切る）


def _same_firmware_source(version: str) -> bool | None:
    """その版と今のコミットで、ファームのソースが同じか（その版が無ければ None）。

    文書（`*.md`）はビルドに入らない＝変わっても焼き直しを求めない（B-360）。
    """
    if not re.fullmatch(r"[0-9a-f]{7,40}", version):
        return None                                   # git に渡すのはコミットの形だけ
    result = subprocess.run(  # nosec B603,B607 — 固定の git 呼び出し（版は 16 進だけ）
        ["git", "diff", "--quiet", version, "HEAD", "--", *_FIRMWARE_SOURCE],
        cwd=_REPO_ROOT, capture_output=True,
    )
    return {0: True, 1: False}.get(result.returncode)


def describe_firmware(version: str) -> str:
    """ファームの版（コミット）を人が読める形にする＝`2026-10-20 版「件名」（版）`。

    日付と件名は、その版までで**最後にファームのソースを変えたコミット**から取る。
    版そのものはビルドした時の HEAD で、その件名はファームと関係ないことが多い
    （台座や文書のコミット）。引けなければ（push されていない・git が無い）版をそのまま返す。
    """
    commit = version.removesuffix("-dirty")
    if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        return version                                # git に渡すのはコミットの形だけ
    try:
        out = subprocess.run(  # nosec B603,B607 — 固定の git 呼び出し（版は 16 進だけ）
            ["git", "log", "-1", "--format=%cs%x09%s", commit, "--", *_FIRMWARE_SOURCE],
            cwd=_REPO_ROOT, capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return version
    if not out:
        return version
    date, subject = out.split("\t", 1)
    subject = re.sub(r"^\w+(\([^)]*\))?!?: ", "", subject)      # feat(field): などを落とす
    if len(subject) > _SUBJECT_MAX:
        subject = subject[:_SUBJECT_MAX - 1] + "…"
    return f"{date} 版「{subject}」（{version}）"


def _prompt(message: str) -> str:
    return input("\n" + message + " ")


class _ReopeningPort:
    """**機器の再起動を跨いで使えるポート。** 設定を変えると機器が再起動する
    （`role`・`power`・`channel`）。USB が一度切れる環境では読み書きが例外になるので、
    閉じて開き直す（開き直せるまでは空の読みを返す）。

    ⚠️ ポートを閉じると機器はリセットされる（README）が、切れたポートを閉じても
    失うものは無い。"""

    REOPEN_EVERY_S = 0.5

    def __init__(self, serial: Any, name: str, baud: int):
        self._serial = serial
        self._name = name
        self._baud = baud
        self._port: Any = None
        self._next_try = 0.0
        self._open(first=True)

    def _open(self, first: bool = False) -> None:
        try:
            self._port = self._serial.Serial(self._name, self._baud, timeout=0.1)
        except self._serial.SerialException as e:
            if first:
                raise SessionError(f"ポートを開けません: {self._name}（{e}）") from e
            self._port = None
            self._next_try = time.monotonic() + self.REOPEN_EVERY_S

    def _lost(self) -> None:
        try:
            self._port.close()
        except Exception:  # nosec B110 — 切れたポートの後始末（失敗しても失うものが無い）
            pass
        self._port = None
        self._next_try = time.monotonic() + self.REOPEN_EVERY_S

    def _ready(self) -> bool:
        if self._port is None and time.monotonic() >= self._next_try:
            self._open()
        if self._port is None:
            time.sleep(0.05)
        return self._port is not None

    @property
    def in_waiting(self) -> int:
        if not self._ready():
            return 0
        try:
            return int(self._port.in_waiting)
        except (self._serial.SerialException, OSError):
            self._lost()
            return 0

    def read(self, size: int) -> bytes:
        if not self._ready():
            return b""
        try:
            return bytes(self._port.read(size))
        except (self._serial.SerialException, OSError):
            self._lost()
            return b""

    def write(self, data: bytes) -> int:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if self._ready():
                try:
                    return int(self._port.write(data))
                except (self._serial.SerialException, OSError):
                    self._lost()
        raise SessionError(f"ポートに書けません: {self._name}")

    def close(self) -> None:
        if self._port is not None:
            self._port.close()
            self._port = None


# --- cont --------------------------------------------------------------------

_CONT_LINE = re.compile(r"^CONT duty=(?P<duty>[0-9.]+) intervals=(?P<intervals>\d+) "
                        r"airtime_us=\d+ span_us=\d+ other_rate=(?P<other>\d+)")


def parse_cont_line(line: str) -> dict[str, float] | None:
    """ファームの連続送信の報告（`radio_wifi.c` の連続送信）を読む。"""
    found = _CONT_LINE.match(line)
    if found is None:
        return None
    return {"duty": float(found["duty"]), "intervals": int(found["intervals"]),
            "other_rate": int(found["other"])}


def burst_dbm(reading_dbm: float, *, kind: str, duty: float, pad_db: float) -> float:
    """SMA 端のバースト中の電力。平均電力計の読みはデューティの分だけ低い。"""
    if not 0.0 < duty <= 1.0:
        raise SessionError(f"デューティが範囲の外です: {duty}")
    value = reading_dbm + pad_db
    if kind == "avg":
        value -= 10 * math.log10(duty)
    return value


_CONT_ONLY_2400 = "cont は 2.4 GHz だけです（settings --band 2400 にしてから）"


def _cont(args: argparse.Namespace) -> int:
    if not 1 <= args.seconds <= 600:
        raise SessionError("--seconds は 1〜600 です")
    # ref は測る前に確かめる＝使えない ref で止まるのが測定と手入力の後だと、測った値が失われる（B-356）。
    # 中身は書く直前に読み直す（_add_to_ref）。
    if args.ref.exists():
        read_ref(args.ref)
    elif not args.ref.parent.is_dir():
        raise SessionError(f"ref を置くフォルダがありません: {args.ref.parent}")
    # 包むのは機器とやり取りするあいだだけ＝測定器の読みを打ち込むのを待つあいだは要らない。
    with _KeepAwake() as awake:
        _say_awake(awake, "測定中")
        serial = _import_serial()
        port = _ReopeningPort(serial, args.port, args.baud)
        dialect = load_dialect()
        stream = FrameStream(dialect=dialect)
        configs: list[Any] = []
        lines: list[str] = []

        def pump(seconds: float) -> None:
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                chunk = port.read(max(1, port.in_waiting))
                configs.extend(m for m in stream.feed(chunk)
                               if m.name == "RADIOSIM_FIELD_CONFIG")
                lines.extend(stream.take_lines())

        def role(m: Any) -> str:
            return dialect.label("RADIOSIM_FIELD_ROLE", m.fields["role"])

        def band(m: Any) -> str:
            return dialect.label("RADIOSIM_FIELD_BAND", m.fields["band"])

        try:
            port.write(b"show\n")
            pump(2.5)
            # RX は近くの TX の設定を中継する＝役割が rx の設定があれば、それが自分で、
            # tx の設定は他の機器のもの（取り違えると他の個体の出力として記録される）。
            own_rx = [m for m in configs if role(m) == "rx"]
            if own_rx:
                if band(own_rx[-1]) != "2400":
                    raise SessionError(_CONT_ONLY_2400)
                own = mac(own_rx[-1].fields["device_id"])
                print("TX に切り替えます（role tx）")
                configs.clear()
                port.write(b"role tx\n")
                pump(6.0)
                mine = [m for m in configs
                        if role(m) == "tx" and mac(m.fields["device_id"]) == own]
            else:
                mine = [m for m in configs if role(m) == "tx"]
            if not mine or len({mac(m.fields["device_id"]) for m in mine}) != 1:
                raise SessionError("TX の設定が届きません（ポート・電源・ファームを確かめてください）")
            config = mine[-1]
            if band(config) != "2400":
                # 920 MHz は AUX の Low が空中の時間と同じでなく、デューティを測れない（I-242）。
                raise SessionError(_CONT_ONLY_2400)
            device = mac(config.fields["device_id"])
            power = config.fields["tx_power_cdbm"]
            channel = config.fields["channel"]
            print(f"個体 {device}・設定 {power / 100:g} dBm・チャネル {channel}")
            lines.clear()
            port.write(f"cont {args.seconds}\n".encode("ascii"))
            last: dict[str, float] | None = None
            until = time.monotonic() + args.seconds + 10
            ended = False
            while time.monotonic() < until and not ended:
                pump(0.2)
                for line in lines:
                    if line.startswith("ERR"):
                        raise SessionError(f"機器が断りました: {line}")
                    parsed = parse_cont_line(line)
                    if parsed is not None:
                        last = parsed
                        print(f"\r連続送信中  デューティ {parsed['duty']:.4f}"
                              f"（補正 {-10 * math.log10(parsed['duty']):+.3f} dB）"
                              f"  他のレート {parsed['other_rate']}   ", end="", flush=True)
                    ended = ended or line.startswith("CONT END")
                lines.clear()
        finally:
            port.close()
    print()
    if last is None:
        raise SessionError("連続送信の報告が届きませんでした")
    if last["other_rate"]:
        raise SessionError("1 Mbps 以外で出たフレームがありました（デューティを使えません）")
    reading = float(_prompt(f"測定器の読み（dBm・{args.reading}）:"))
    instrument = _prompt("測定器の名前（空でも可）:").strip()
    value = burst_dbm(reading, kind=args.reading, duty=last["duty"], pad_db=args.pad_db)
    _add_to_ref(args.ref, {
        "device_id": device, "power_cdbm": power, "channel": channel,
        "dbm": round(value, 3), "measured_on": datetime.now(timezone.utc).date().isoformat(),
        "instrument": instrument, "reading_kind": args.reading, "reading_dbm": reading,
        "pad_db": args.pad_db, "duty": last["duty"],
    })
    print(f"SMA 端の出力 {value:.3f} dBm を {args.ref} に足しました")
    return 0


def _add_to_ref(path: Path, row: dict[str, Any]) -> None:
    """書く直前に読み直して 1 行足す＝測っている間に手で直した値・ほかの帯域を消さない（B-357）。
    読み直せない・書けないときは、測った値をエラーに載せる（手で足せるように・B-358）。"""
    try:
        ref = read_ref(path) if path.exists() else ref_template()
        add_tx_output(ref, "2400", row)
        write_ref(path, ref)
    except (SessionError, OSError) as e:
        raise SessionError(
            f"{e}\n測った値（ref へ手で足してください）: {json.dumps(row, ensure_ascii=False)}"
        ) from e


# --- settings ----------------------------------------------------------------

_SETTINGS_WAIT_S = 15.0       # 返答・再起動後の設定を待つ上限
_SETTINGS_IDENTIFY_S = 2.5    # 自分の設定を見分けるまで読む時間（設定は 1 秒ごとに届く）
# ファームが止まっているときに 1 秒ごとに流す行＝コマンドへの返答ではない。
# E220 の設定に落ちたとき・2.4 GHz の TX の空中のレートが 1 Mbps にならないとき（main.c）と
# 自己検査に落ちたとき。
_STUCK = ("ERR E220", "ERR 空中のレート", "ERR 自己検査")


def settings_changes(args: argparse.Namespace, band: str) -> list[tuple[str, str, Any]]:
    """引数を `(コマンド, 欄, 期待する値)` の並びへ。**送る前に**範囲を確かめる
    （ファームの `settings.c` と同じ範囲・`band` はチャネルなどを効かせる帯域）。帯域は
    最初＝チャネル・間隔・電力は帯域ごとに別に持つので、先に切り替えてから変える。
    役割は最後＝TX にしてから他を変えると、変えるたびに測定の送信が途切れる。

    `both`（I-252）はチャネル・間隔・電力を持たない＝どちらの帯域か決まらない（ファームも
    断る）。帯域ごとに 1 帯域で決めてから、最後に `--band both` で切り替える。ブロック長は
    帯域より先（both にするときにファームが両帯域の間隔と比べる）。"""
    if band not in (*BANDS, "both"):
        raise SessionError(f"知らない帯域です: {band}")
    if band == "both":
        given = [name for name in ("channel", "interval", "power")
                 if getattr(args, name) is not None]
        if given:
            raise SessionError(
                f"both のときは --{'・--'.join(given)} を変えられません（どちらの帯域か決まらない）。"
                "帯域ごとに --band 920／--band 2400 で決めてから、最後に --band both にしてください")
    is2400 = band == "2400"
    out: list[tuple[str, str, Any]] = []
    block = getattr(args, "block", None)
    if block is not None:
        low, high = BLOCK_MS_RANGE
        if not low <= block <= high:
            raise SessionError(f"--block は {low}〜{high} ms です")
        out.append((f"block {block}", "block_ms", block))
    if args.band is not None:
        out.append((f"band {args.band}", "band", args.band))
    if args.channel is not None:
        allowed = CHANNELS_BY_BAND[band]
        if args.channel not in allowed:
            raise SessionError(
                f"--channel は {allowed.start}〜{allowed.stop - 1} です（{band} MHz 帯）")
        out.append((f"channel {args.channel}", "channel", args.channel))
    if args.interval is not None:
        low = 20 if is2400 else 250
        if not low <= args.interval <= 10000:
            raise SessionError(f"--interval は {low}〜10000 ms です（{band} MHz 帯）")
        out.append((f"interval {args.interval}", "tx_interval_ms", args.interval))
    if args.power is not None:
        if is2400:
            if not 2.0 <= args.power <= 20.0 or args.power * 4 != int(args.power * 4):
                raise SessionError("--power は 2〜20 dBm・0.25 刻みです（2400 MHz 帯）")
        elif not 0 <= args.power <= 13 or args.power != int(args.power):
            raise SessionError("--power は 0〜13 dBm の整数です（920 MHz 帯）")
        out.append((f"power {args.power:g}", "tx_power_cdbm", round(args.power * 100)))
    if args.role is not None:
        out.append((f"role {args.role}", "role", 0 if args.role == "tx" else 1))
    return out


def describe_settings(now: dict[str, dict[str, Any]], dialect: Any) -> str:
    """機器の今の設定（帯域 → 欄の辞書＝同じ config_id の CONFIG）を 1 行に。

    both（I-252）なら帯域ごとの値を並べる＝TX は交互に送るブロックの長さ・RX は両方を聞く。
    """
    first = next(iter(now.values()))

    def band_part(fields: dict[str, Any]) -> str:
        return (f"{fields['band']} MHz 帯・チャネル {fields['channel']}・"
                f"間隔 {fields['tx_interval_ms']} ms・出力 {fields['tx_power_cdbm'] / 100:g} dBm")

    role = dialect.label("RADIOSIM_FIELD_ROLE", first["role"])
    if len(now) > 1:
        mode = (f"2 帯域を交互に送る（ブロック {first['block_ms']} ms）" if role == "tx"
                else "2 帯域を両方聞く")
        bands = f"{mode}＝" + "／".join(band_part(f) for f in now.values())
    else:
        bands = band_part(first)
    return (f"{role.upper()} {mac(first['device_id'])}  {bands}・"
            f"ファーム {describe_firmware(first['firmware_version'])}・"
            f"config_id {first['config_id']}")


def _band_state(now: dict[str, dict[str, Any]]) -> str:
    """`920`／`2400`／`both`（同じ config_id の CONFIG が 2 帯域ぶんある）。"""
    return "both" if len(now) > 1 else next(iter(now))


def _read_back(now: dict[str, dict[str, Any]], field: str, dialect: Any) -> Any:
    """機器の今の値（`settings_changes` の欄で）。読み戻せない値は `None`。

    ブロック長が CONFIG に載るのは both の TX だけ（1 帯域と RX は 0＝`main.c`）。
    """
    if field == "band":
        return _band_state(now)
    first = next(iter(now.values()))
    if field == "block_ms":
        both_tx = (len(now) > 1
                   and dialect.label("RADIOSIM_FIELD_ROLE", first["role"]) == "tx")
        return first["block_ms"] if both_tx else None
    if field == "role" or len(now) == 1:
        return first[field]
    return None                       # both のチャネルなど（送る前に断っている）


def apply_settings(
    port: Any, changes: Any, *, say: Any,
    clock: Any = time.monotonic,
) -> dict[str, Any]:
    """機器の今の設定を読み、`changes` を 1 つずつ送り、**再起動後に届いた設定で
    変わったことを確かめる**。最後の設定（最後に届いた CONFIG の欄の辞書）を返す。

    `changes` は並びか、「機器の今の帯域（`920`／`2400`／`both`）→ 並び」の関数（帯域を
    指定しないときは、範囲を確かめるのに機器の帯域が要る＝読んでから組む）。

    RX のポートには中継された TX の設定も流れる＝役割 rx の設定があればそれが
    自分、無ければ自分は TX（`bench.connect` と同じ規則）。以後は個体 ID で選ぶ。

    🔑 機器の「今」＝自分の**最新の config_id の CONFIG を帯域ごとに**（I-252）。both の機器は
    帯域ごとに 1 通ずつ流す＝2 帯域ぶんあれば both。both へ変えたら、同じ config_id で
    両帯域が揃うまで待って確かめる。
    """
    dialect = load_dialect()
    stream = FrameStream(dialect=dialect)
    configs: list[Any] = []
    lines: list[str] = []

    def pump() -> None:
        configs.extend(m for m in stream.feed(port.read(max(1, port.in_waiting)))
                       if m.name == "RADIOSIM_FIELD_CONFIG")
        for line in stream.take_lines():
            if line.startswith(_STUCK):
                raise SessionError(f"機器が止まっています: {line}")
            lines.append(line)

    def wait(done: Any, what: str, at_least: float = 0.0) -> None:
        since = clock()
        while not (done() and clock() - since >= at_least):
            if clock() - since > _SETTINGS_WAIT_S:
                raise SessionError(what)
            pump()

    port.write(b"show\n")
    wait(lambda: bool(configs),
         "設定が届きません（ポート・電源・ファームを確かめてください）",
         at_least=_SETTINGS_IDENTIFY_S)
    rx = [m for m in configs if dialect.label("RADIOSIM_FIELD_ROLE", m.fields["role"]) == "rx"]
    ids = {mac(m.fields["device_id"]) for m in (rx or configs)}
    if len(ids) != 1:
        raise SessionError(f"このポートの機器を 1 台に決められません: {sorted(ids)}")
    own = ids.pop()

    def mine() -> list[Any]:
        return [m for m in configs if mac(m.fields["device_id"]) == own]

    def now() -> dict[str, dict[str, Any]]:
        own_configs = mine()
        latest_id = own_configs[-1].fields["config_id"]
        by_band = {dialect.label("RADIOSIM_FIELD_BAND", m.fields["band"]): m.fields
                   for m in own_configs if m.fields["config_id"] == latest_id}
        return {band: by_band[band] for band in BANDS if band in by_band}

    current = now()
    say(f"現在: {describe_settings(current, dialect)}")
    if callable(changes):
        changes = changes(_band_state(current))
    for line, field, value in changes:
        if _read_back(current, field, dialect) == value:
            say(f"  {line}: 既にこの値です")
            continue
        lines.clear()
        port.write((line + "\n").encode("ascii"))
        replies: list[str] = []

        def answered() -> bool:
            replies[:] = [x for x in lines if x.startswith(("OK", "ERR"))]
            return bool(replies)

        wait(answered, f"「{line}」に返答がありません")
        if replies[0].startswith("ERR"):
            raise SessionError(f"機器が「{line}」を断りました: {replies[0]}")
        if replies[0].startswith("OK 変わっていません"):
            # 読み戻せない値（ブロック長）が既にこの値だった＝機器は再起動しない。
            say(f"  {line}: 既にこの値です")
            continue
        found = re.search(r"config_id=(\d+)", replies[0])
        if found is None:
            raise SessionError(f"「{line}」の返答が想定と違います: {replies[0]}")
        target = int(found.group(1))
        bands_after = value if field == "band" else _band_state(current)
        need = len(BANDS) if bands_after == "both" else 1

        def arrived() -> bool:
            own_configs = mine()
            return (bool(own_configs) and own_configs[-1].fields["config_id"] == target
                    and len(now()) >= need)

        wait(arrived, f"再起動後の設定（config_id={target}）が届きません"
             + ("（both は 2 帯域ぶん）" if need > 1 else ""))
        after = now()
        got = _read_back(after, field, dialect)
        if got is None:
            say(f"  {line}: 送りました（config_id {target}・読み戻せない値です）")
        elif got != value:
            raise SessionError(f"「{line}」を送りましたが、機器の値は {got} のままです")
        else:
            say(f"  {line}: 変わりました（config_id {target}）")
        current = after
    if changes:
        say(f"変更後: {describe_settings(current, dialect)}")
    return mine()[-1].fields


def _settings(args: argparse.Namespace) -> int:
    # 帯域を指定したら、範囲の外はポートを開く前に止める。無指定なら機器の帯域を読んでから。
    changes: Any = (settings_changes(args, args.band) if args.band is not None
                    else (lambda band: settings_changes(args, band)))
    serial = _import_serial()
    port = _ReopeningPort(serial, args.port, args.baud)
    try:
        apply_settings(port, changes, say=print)
    finally:
        port.close()
    return 0


# --- monitor -----------------------------------------------------------------


_Key = tuple[str, str | None]     # (送信機, 受けた無線の帯域＝None は帯域の欄の無い古いファーム)


class MonitorTally:
    """受信を**送信機と帯域ごと**に区切りの間だけ数える（`monitor` の表示用・何も書かない）。

    欠けは 2 つに分ける＝`seq` の飛びは電波と USB の両方で起き、`sample_seq` の飛びは
    受信機から PC までの間だけで起きる（`radiosim_field.xml`）。差が電波の欠け。
    番号が戻ったところ（機器の再起動）は欠けに数えない。

    🔑 帯域で分ける（I-252）＝2 帯域を交互に送る TX の `seq` と、両方を聞く RX の
    `sample_seq` は帯域ごとに別の系列（`radio_e220.c`・`radio_wifi.c` が別々に数える）＝
    混ぜると、帯域が替わるたびに番号が飛んだ・戻ったと読む。
    """

    def __init__(self, dialect: Any) -> None:
        self._dialect = dialect
        self._last: dict[_Key, tuple[int, int, int]] = {}  # → (seq, sample_seq, unsent_total)
        self._configs: set[tuple[str, int, int]] = set()   # (機器, config_id, 帯域)
        self._reset()

    def _reset(self) -> None:
        self._rssi: dict[_Key, list[int]] = {}     # 飽和（生値 −256・B-361）を除く
        self._saturated: dict[_Key, int] = {}
        self._noise: dict[_Key, list[int]] = {}    # 受けたサンプルすべて（受信の数もここから）
        self._air_lost: dict[_Key, int] = {}
        self._usb_lost: dict[_Key, int] = {}
        self._unsent: dict[_Key, int] = {}
        self._sent: dict[str, int] = {}            # TX の控えは帯域を持たない＝送信機ごと

    @property
    def configs_seen(self) -> bool:
        return bool(self._configs)

    def add(self, message: Any) -> str | None:
        """1 メッセージを数える。新しい設定なら、その知らせの行を返す。"""
        f = message.fields
        if message.name == "RADIOSIM_FIELD_CONFIG":
            device = mac(f["device_id"])
            key = (device, f["config_id"], f["band"])
            if key in self._configs:
                return None
            self._configs.add(key)
            role = self._dialect.label("RADIOSIM_FIELD_ROLE", f["role"])
            band = _band_label(self._dialect.label("RADIOSIM_FIELD_BAND", f["band"]))
            power = f"出力 {f['tx_power_cdbm'] / 100:g} dBm・" if role == "tx" else ""
            block = f"交互・ブロック {f['block_ms']} ms・" if role == "tx" and f["block_ms"] else ""
            return (f"設定 {role.upper()} {device}  {band}・{block}チャネル {f['channel']}・"
                    f"{power}ファーム {describe_firmware(f['firmware_version'])}")
        if message.name == "RADIOSIM_FIELD_TX_PACKET":
            tx = mac(f["tx_id"])
            self._sent[tx] = self._sent.get(tx, 0) + 1
            return None
        if message.name != "RADIOSIM_FIELD_RX_SAMPLE":
            return None
        tx = (mac(f["tx_id"]), sample_band(message, self._dialect))
        if rssi_saturated(f["rssi_raw"]):
            self._saturated[tx] = self._saturated.get(tx, 0) + 1
        else:
            self._rssi.setdefault(tx, []).append(f["rssi_raw"])
        self._noise.setdefault(tx, []).append(f["noise_floor_raw"])
        seq, sample_seq, unsent_total = f["seq"], f["sample_seq"], f["unsent_total"]
        last = self._last.get(tx)
        if last is not None and seq > last[0] and sample_seq > last[1]:
            gap = seq - last[0] - 1
            usb = sample_seq - last[1] - 1
            # TX が送らなかった周期（E220 が受け付けなかった）は電波の欠けに数えない（B-355）。
            # 間の数は前後の累計の差（`bench.py` の `unsent_between` と同じ）。
            unsent = min(gap, max(0, unsent_total - last[2]))
            self._usb_lost[tx] = self._usb_lost.get(tx, 0) + usb
            self._unsent[tx] = self._unsent.get(tx, 0) + unsent
            self._air_lost[tx] = self._air_lost.get(tx, 0) + max(0, gap - usb - unsent)
        self._last[tx] = (seq, sample_seq, unsent_total)
        return None

    def lines(self) -> list[str]:
        """区切りの間の集計を 1 送信機・1 帯域で 1 行にして返し、数え直す。"""
        out = []
        for tx, noise in sorted(self._noise.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
            levels = self._rssi.get(tx, [])
            saturated = self._saturated.get(tx, 0)
            if not levels:
                level = f"受信レベル（生値）飽和 {saturated} 件＝測れない"
            else:
                level = (f"受信レベル（生値）平均 {sum(levels) / len(levels):.1f}"
                         f"（{min(levels)}〜{max(levels)}）")
                if saturated:
                    level += f"・飽和 {saturated} 件"
            noise.sort()
            name = tx[0] if tx[1] is None else f"{tx[0]} {_band_label(tx[1])}"
            out.append(
                f"{name}  受信 {len(noise)}  欠け 電波 {self._air_lost.get(tx, 0)}・"
                f"USB {self._usb_lost.get(tx, 0)}・送らず {self._unsent.get(tx, 0)}  {level}  "
                f"雑音フロア {noise[len(noise) // 2]}"
            )
        for tx, sent in sorted(self._sent.items()):
            out.append(f"{tx}  送信 {sent}")
        self._reset()
        return out


def run_monitor(
    port: Any, *, say: Any, stop: Any, clock: Any = time.monotonic,
    stamp: Any = None, every_s: float = _STATUS_EVERY_S,
) -> ReadStats:
    """ポートを読み、`every_s` ごとに受信の集計を表示する。`stop()` が真で終える。

    ⛔ 受信レベルは**生値のまま**出す＝校正を当てないので、表示で dBm を名乗らない。
    """
    stamp = stamp or (lambda: datetime.now().strftime("%H:%M:%S"))
    dialect = load_dialect()
    stream = FrameStream(dialect=dialect)
    tally = MonitorTally(dialect)
    started = last = clock()
    hinted = False
    while not stop():
        for message in stream.feed(port.read(max(1, port.in_waiting))):
            note = tally.add(message)
            if note is not None:
                say(note)
        stream.take_lines()                     # 文字の行（起動表示など）は見せない
        now = clock()
        if not hinted and not tally.configs_seen and now - started > _WAIT_HINT_S:
            say("設定が届きません。ポート・機器の電源・ファームを確かめてください。")
            hinted = True
        if now - last >= every_s:
            rows = tally.lines() or ["受信なし"]
            crc = f"  CRC 不一致（累計）{stream.stats.crc_errors}"
            for row in rows:
                say(f"{stamp()}  {row}{crc}")
            last = now
    return stream.stats


def _monitor(args: argparse.Namespace) -> int:
    serial = _import_serial()
    port = _ReopeningPort(serial, args.port, args.baud)
    keys = _Keyboard()
    print(f"{args.port} を見ています（保存しません・q で終了）")
    try:
        run_monitor(port, say=print, stop=lambda: keys.poll() == "q")
    except KeyboardInterrupt:
        pass
    finally:
        port.close()
    print("終えました")
    return 0


# --- gnss --------------------------------------------------------------------


def _ntrip_settings(args: argparse.Namespace,
                    environ: Mapping[str, str]) -> tuple[Caster, str | None, str | None] | None:
    """`--ntrip` の指定を読む（ポートを開く前に＝指定の誤りで受信機の設定を変えない）。"""
    if args.ntrip is None:
        if args.ntrip_user is not None:
            raise SessionError("--ntrip-user は --ntrip と一緒に指定してください")
        return None
    caster = Caster.parse(args.ntrip)
    password = None
    if args.ntrip_user is not None:
        password = environ.get(PASSWORD_ENV)
        if password is None:
            raise SessionError(f"caster のパスワードを環境変数 {PASSWORD_ENV} に入れてください"
                               "（引数には書かない）")
    return caster, args.ntrip_user, password


class _GnssPort:
    """**`gnss log` のポート。** 切れたら（USB ハブの給電のやり直し・抜き差し＝B-369）pyserial の
    例外を `PortLost` に替えて閉じ、`reopen()` で開き直す。開き直しの後の設定し直しは
    `GnssLogger` がする＝`_ReopeningPort`（無線機）と違い、切れたことを黙って空の読みにしない
    （受信機は再起動して RAM 層の設定を失っているかもしれない）。"""

    def __init__(self, serial: Any, name: str, baud: int):
        self._serial = serial
        self._name = name
        self._baudrate = baud
        try:
            self._port: Any = self._open()
        except (serial.SerialException, OSError) as e:
            raise SessionError(f"ポートを開けません: {name}（{e}）") from e

    def _open(self) -> Any:
        return self._serial.Serial(self._name, self._baudrate, timeout=0.1)

    def _lost(self, e: Exception) -> PortLost:
        try:
            self._port.close()
        except Exception:  # nosec B110 — 切れたポートの後始末（失敗しても失うものが無い）
            pass
        self._port = None
        return PortLost(f"ポートが切れました: {self._name}（{e}）")

    def _live(self) -> Any:
        if self._port is None:
            raise PortLost(f"ポートが切れています: {self._name}")
        return self._port

    @property
    def baudrate(self) -> int:
        return self._baudrate

    @baudrate.setter
    def baudrate(self, baud: int) -> None:
        self._baudrate = baud
        try:
            self._live().baudrate = baud
        except (self._serial.SerialException, OSError) as e:
            raise self._lost(e) from e

    @property
    def in_waiting(self) -> int:
        try:
            return int(self._live().in_waiting)
        except (self._serial.SerialException, OSError) as e:
            raise self._lost(e) from e

    def read(self, size: int) -> bytes:
        try:
            return bytes(self._live().read(size))
        except (self._serial.SerialException, OSError) as e:
            raise self._lost(e) from e

    def write(self, data: bytes) -> int | None:
        try:
            return self._live().write(data)
        except (self._serial.SerialException, OSError) as e:
            raise self._lost(e) from e

    def reopen(self) -> bool:
        """開き直す（開いていれば何もしない）。開けたら True。"""
        if self._port is None:
            try:
                self._port = self._open()
            except (self._serial.SerialException, OSError):
                return False
        return True

    def close(self) -> None:
        if self._port is not None:
            self._port.close()
            self._port = None


def _gnss_log(args: argparse.Namespace) -> int:
    commit = software_commit()
    ntrip = _ntrip_settings(args, os.environ)
    serial = _import_serial()
    keys = _Keyboard()
    port = _GnssPort(serial, args.port, args.baud)
    try:
        logger = GnssLogger(args.root, port, software_commit=commit, port_name=args.port,
                            baud=args.baud, clock=now_utc, reopen=port.reopen)
        print("受信機に問い合わせています…")
        try:
            logger.start()
        except KeyboardInterrupt:
            print("中止しました（記録は作っていません）")
            return 1
        assert logger.version is not None
        print(f"受信機 {logger.version.firmware or logger.version.software}"
              f"（{logger.version.hardware}）・出力と QZSS を RAM 層に設定し、"
              f"{logger.baud_at_start} → {LOG_BAUD} bps に切り替えました（NMEA は止めた）")
        print(f"記録: {logger.directory}（q で終了）")
        relay = None
        if ntrip is not None:
            assert logger.directory is not None
            caster, user, password = ntrip
            client = NtripClient(caster, user, password, clock=now_utc)
            relay = NtripRelay(logger.directory, client, user=user, clock=now_utc)
            client.start()
            print(f"補正: {caster} から受けて受信機へ流します（切れても記録は続け、つなぎ直します）")
        started = time.monotonic()
        last_status = 0.0
        with _KeepAwake() as awake:
            _say_awake(awake, "記録中")
            try:
                while keys.poll() != "q":
                    was_lost = logger.lost
                    logger.poll()           # ポートが切れても投げない（つなぎ直す＝B-369）
                    if logger.lost != was_lost:
                        print("\n" + ("受信機のポートが切れました＝記録は続け、つなぎ直します"
                                      if logger.lost else
                                      "受信機のポートをつなぎ直し、設定し直しました"))
                    if logger.lost:
                        time.sleep(0.05)    # 開き直しを待つ間、空回りしない
                    if relay is not None:
                        relay.pump(logger, logger.last_pvt)  # 切れている間は流さずに残す
                    if time.monotonic() - last_status >= _STATUS_EVERY_S:
                        line = logger.status_line(time.monotonic() - started)
                        if relay is not None:
                            line += f"  {relay.status()}"
                        print(f"\r{line}   ", end="", flush=True)
                        last_status = time.monotonic()
            except KeyboardInterrupt:
                pass
        print()
        try:
            if relay is not None:
                relay.close(logger)
            if logger.stop():
                print(f"受信機を {args.baud} bps・NMEA ありへ戻し、生データの出力と QZSS を"
                      "出荷時へ戻す設定を送りました（RAM 層）")
            else:
                print("受信機のポートが切れたままなので、戻す設定は送っていません"
                      "＝電源が入り直していれば出荷時の設定です")
        except (GnssError, serial.SerialException, OSError) as e:
            print(f"受信機を戻せませんでした（{e}）＝電源を入れ直すと元に戻ります")
    finally:
        port.close()
    print(logger.summary())
    print(logger.solutions())
    if relay is not None:
        print(relay.summary())
    return 0


def _gnss_attach(args: argparse.Namespace) -> int:
    until = None
    events = list(read_events(args.session))
    if args.recover and not (events and events[-1].kind == "stop"):
        until = _last_read_time(args.session)
        print(f"注意: 終了の記録が無いので、最後に読めた時刻 {until} で終えたものとして扱います")
    added = attach_to_session(args.log, args.session, args.endpoint, until=until)
    s = added.states
    print(f"{args.session / GNSS_FILE} へ {args.endpoint} の解を {added.rows} 行足しました"
          f"（Fix {s['fix']}・Float {s['float']}・単独 {s['single']}・なし {s['none']}）")
    if added.untimed:
        print(f"受信機の時刻が確定していなかった {added.untimed} 回は行にしていません")
    return 0


if __name__ == "__main__":
    sys.exit(main())
