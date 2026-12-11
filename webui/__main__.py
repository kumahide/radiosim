"""
webui/__main__.py
=================
`python -m webui`＝新しい画面の入口。

順番に意味がある:
1. 設定とログ（`core.config`＝通信の部品〔`ssl`・`requests`〕を読まない）
2. 空きのポートで待ち始め、**先に Edge を起こす**＝この後の読み込み（約 0.18 秒）を
   Edge の立ち上がりと重ねる。ページの接続はサーバーが応え始めるまで待ち行列で待つ
   （I-232 の実測・開発機・温まった状態＝Edge を起こすまで 0.19→0.03 秒・ページが
   状態を取りに来るまで 0.34→0.28 秒。いまはページがサーバーの準備を待つ＝残りは読み込み）
3. `NO_PROXY` に `127.0.0.1` を足す（自分のサーバーへの道がプロキシへ行かない）
4. その後で通信を使う `core` を読む（読んだ時点の通信の設定を固めるため）

truststore はここで入れない＝`core.dem` が初めての通信の直前に入れる（I-232＝起動の
経路で `truststore`・`urllib3`・`requests` を読まない）。

⚠️ import されても起動しない（`main()` の中でだけ core を読む＝`tests/test_smoke.py` が
ヘッドレスで import する）。

🔑 言語は `config.startup_lang` で決める（B-406）＝インストーラのウィザードで選んだ言語
（`install_lang.txt`）→ OS の表示言語 → 英語。骨格の頃（4.0 ステージ8b）は旧画面と並べて
いたので設定を書かないよう `cfg["lang"]` を直に読んでいたが、それではインストーラで
選んだ言語が効かず、初回起動が既定の英語で出ていた。
"""

from __future__ import annotations

import os
import sys
import threading


def _prepare_network() -> None:
    hosts = [h for h in os.environ.get("NO_PROXY", "").split(",") if h.strip()]
    if "127.0.0.1" not in hosts:
        os.environ["NO_PROXY"] = ",".join(hosts + ["127.0.0.1"])


def _fatal(message: str) -> None:
    sys.stderr.write(message + "\n")
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "RadioSim", 0x10)  # type: ignore[attr-defined]
    except Exception:
        pass


def _warn_if_not_the_declared_interpreter(logger) -> bool:
    """宣言と違う Python で起動していたら**ログと標準エラーへ**言う（止めない・I-256 の④）。

    配布物は宣言を持たない＝`interpreter_mismatch()` が `None` を返し、ここは黙る
    （開発機で `python -m webui` を別の Python で起こしたときだけ鳴る＝B-056）。
    画面には出さない＝毎回出るものを目の前に置くと読まずに閉じる習慣がつく（旧画面と同じ判断）。
    """
    from core import runtime_env

    pair = runtime_env.interpreter_mismatch()
    if pair is None:
        return False
    message = runtime_env.mismatch_message(*pair)
    logger.warning(message.replace("\n", " / "))
    sys.stderr.write(f"[WARNING] {message}\n")
    return True


def _startup_lang(cfg: dict) -> str:
    """起動の言語を決め、`cfg` にも入れる（B-406）。

    ⚠️ `cfg` へ入れ直すのを省かない＝`cfg` はこの後サーバーの `app_cfg` になり、
    設定の保存（`settings.apply` → `config.save_app(cfg)`）の土台になる。古い `lang` の
    ままだと、テーマなど別の設定を保存した時点で、種から決めた言語が上書きで消える。
    """
    from core import config

    lang = config.startup_lang(cfg)
    cfg["lang"] = lang
    return lang


def main() -> int:
    from core import config, i18n
    from webui import edge

    logger = config.setup_logging()
    _warn_if_not_the_declared_interpreter(logger)
    cfg = config.load_config()
    # 外部の訳は言語を決める前に読む＝外部の言語コードを選んだ設定でも効く（I-256 の①）
    i18n.load_external(config.LANG_DIR, config.USER_LANG_DIR)
    i18n.set_lang(_startup_lang(cfg))

    browser = edge.find_edge()
    if browser is None:
        _fatal(i18n.t("webui_no_edge"))
        return 1
    listener = edge.Listener()
    profile = os.path.join(config.local_base_dir(), "edge_profile")
    try:
        window = edge.open_window(browser, listener.url, profile)
    except OSError as e:
        listener.sock.close()
        _fatal(f"{i18n.t('webui_no_edge')}\n{e}")
        return 1

    _prepare_network()
    from core import dem
    from core import dem_sources
    from core import tile_sources
    from webui import native_files
    from webui import notices
    from webui import session
    from webui.server import WebServer
    from webui.state import AppState
    from webui.worker import Worker

    dem.set_proxy(cfg.get("proxy_url", ""))
    # 利用者の宣言ファイル（壊れた宣言だけを落として続ける・I-147・I-152）＝計算と地図より先
    dem_sources.load_from(config.USER_DEM_SOURCES_FILE)
    tile_sources.load_from(config.USER_TILE_SOURCES_FILE)
    stop = threading.Event()
    state = AppState(config.select_sim(cfg))         # 入力の集合＝前の起動が書いた sim の鍵
    session.restore(state)                           # 作業面の表と面（B-414）＝計算より先
    saver = session.Saver(state)                     # 版が進んだら両方を書く（B-414）
    notices.post_startup(state)                      # 却下の知らせ（I-256 の①②）
    worker = Worker(state)
    server = WebServer(worker, basemap=cfg.get("basemap_layer", "pale"), on_quit=stop.set,
                       listener=listener, app_cfg=cfg,
                       # 保存・開く画面の持ち主＝Link の窓（前面の窓にしない＝B-424）
                       dialogs=native_files.Dialogs(owner=lambda: edge.app_window(profile)),
                       # 文書はアプリと同じ見た目の別窓（右半分・最大化しない＝I-269・B-400）
                       doc_window=lambda url: edge.open_doc_window(browser, url, profile))
    threading.Thread(target=worker.run_forever, args=(stop,), daemon=True).start()
    threading.Thread(target=server.httpd.serve_forever, daemon=True).start()
    threading.Thread(target=saver.run_forever, args=(stop,), daemon=True).start()
    logger.info("webui: http://127.0.0.1:%d/", server.port)
    notices.start_update_check(state, cfg)           # 既定オフ・1 日 1 回まで（I-256 の⑤）
    try:
        edge.wait_window(window, stop)
    finally:
        stop.set()
        server.httpd.shutdown()
        saver.save_if_changed()                      # 閉じる直前の入力（最後の 1 秒ぶん）
    return 0


if __name__ == "__main__":
    sys.exit(main())
