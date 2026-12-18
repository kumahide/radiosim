"""
i18n.py
=======
UI 文字列翻訳テーブル。t(key) でロケール対応文字列を取得する。

**利用者が言語を足せる**（I-074 と並ぶ 2.8 のコア）＝`lang/<コード>.json` を置くと
言語メニューに現れる。仕組みは軽い＝`t()` は前からキー単位で英語へフォールバック
するので、**外部の表は「上書きできた分だけ」効き、未訳のキーは自動で英語**になる。
⛔ **プラグイン機構は作らない**（設計哲学⑤）＝読むのは JSON 1 種類だけ。

⚠️ **開くのは画面の語だけ**（下の `_ARTIFACT_PREFIXES` で成果物を除く）。レポートや
KML の語まで開くと、**出力契約が利用者ごとに変わる**＝それは `+0.1` ではなく `+1.0`
の話になる（`docs/glossary.md` が「成果物の語は画面の都合で動かさない」と決めた線）。
"""

import json
import os
import re
import string

_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        # ===== Common =====
        "html_lang":            "en",
        "menu_theme":           "Theme",
        "menu_system":          "System",
        "menu_light":           "Light",
        "menu_dark":            "Dark",
        "menu_language":        "Language",
        "lang_en":              "English",
        "lang_ja":              "日本語",
        "lang_changed_msg":     "Restart the app to apply the language change.",
        "menu_settings":        "Settings",
        "settings_display":     "Display",
        "settings_network":     "Network",
        "menu_proxy_settings":  "Proxy Settings...",
        "menu_load_app_settings":"Load App Settings...",
        "menu_delete_all_cache":"Delete All Cache...",
        "btn_lang_template":    "Export Translation Template...",
        "dlg_lang_template_saved": "Translation template saved:\n{path}\n\n"
                                "Edit the values, save it as <language code>.json "
                                "in the lang folder, and it will appear in this menu.",
        "fail_save_lang_template": "The translation template could not be saved.",
        "dlg_proxy_title":      "Proxy Settings",
        "dlg_proxy_url_label":  "Proxy URL",
        "dlg_proxy_hint":       "Leave blank to use system proxy settings.",
        "btn_clear":            "Clear",
        "btn_cancel":           "Cancel",
        "menu_help":            "Help",
        "menu_open_readme":     "Open Documentation",
        "readme_filename":        "docs/developer_en.md",
        "readme_binary_filename": "docs/manual_en.md",
        "dlg_readme_missing":   "Documentation file not found.",
        "dlg_doc_title":        "Documentation",
        "lang_ext_title":       "External language files",
        "lang_ext_rejected":    "Some translations were not applied and are shown in "
                                "English instead.",
        "lang_ext_rejected_file": "{lang} ({n} skipped)",
        "lang_ext_rejected_line": "  - {why}: {n} ({keys})",
        "lang_ext_artifact_note": "Note: \"artifact wording\" is the wording that "
                                "appears in reports, KML, terrain profiles and "
                                "graphs. It is a contract with whatever reads those "
                                "files, so it does not move for the screen (this is "
                                "not a mistake in your translation).",
        "lang_ext_why_artifact": "artifact wording, which cannot be changed",
        "lang_ext_why_unknown":  "key does not exist in English (typo?)",
        "lang_ext_why_placeholder": "placeholders or format differ from English",
        "lang_ext_why_not_text": "value is not text",
        "lang_ext_why_builtin":  "bundled languages cannot be overridden",
        "lang_ext_why_unreadable": "the file could not be loaded (bad content or a "
                                "failed read)",
        # ===== DEM sources declared by the user (3.4 stage1 / I-147) =====
        "dem_src_title":        "DEM source declarations",
        "dem_src_rejected":     "Some declared DEM sources could not be used and "
                                "are not available.",
        "dem_src_rejected_line": "  - {id}: {why}",
        "fix_edit_dem_sources_file": "Fix the entry in dem_sources.toml so it "
                                "matches the format described in the manual, then "
                                "restart RadioSim.",
        "dem_src_bad_id":       "source_id is missing or contains characters "
                                "other than letters, digits, '_' or '-'",
        "dem_src_id_reserved":  "source_id is reserved (gsi_dem / unavailable)",
        "dem_src_id_duplicate": "source_id is used more than once in this file",
        "dem_src_display_name_duplicate": "display_name is already used by "
                                "the built-in GSI source or another entry",
        "dem_src_missing_field": "a required field is missing or empty",
        "dem_src_bad_decode":   "decode is not one of the supported methods",
        "dem_src_bad_layers":   "layers is empty or malformed",
        "dem_src_bad_url":      "url_template must start with https:// and "
                                "contain {z}, {x} and {y}",
        "dem_src_bad_invalid_rgb": "invalid_rgb must be three integers",
        "dem_src_file_unreadable": "the file could not be parsed as TOML",
        "dem_src_bad_table":    "entry is not a table",
        # ===== Background map tile sources declared by the user (3.5 stage3 / I-152) =====
        # 🔑 Reuses several dem_src_* reason keys for identical wording
        # (source_id / required-field / unreadable-file / bad-table messages) —
        # see the comment in core/tile_sources.py:_validate_source.
        "tile_src_title":        "Background map source declarations",
        "tile_src_rejected":     "Some declared background map sources could not be "
                                "used and are not available.",
        "fix_edit_tile_sources_file": "Fix the entry in tile_sources.toml so it "
                                "matches the format described in the manual, then "
                                "restart RadioSim.",
        "tile_src_id_reserved":  "source_id is reserved (pale / photo)",
        "tile_src_display_name_duplicate": "display_name is already used by "
                                "another entry in this file",
        "tile_src_bad_url":      "url must start with https:// and contain "
                                "{z}, {x} and {y}",
        "tile_src_bad_max_zoom": "max_zoom must be an integer from 1 to 22",
        "menu_about":           "About",
        "dlg_about_msg":        "{app}\n\nVersion: {ver}\n{copy}\n\n"
                                "The successor to RadioSim Pro 3.x. Project files "
                                "(.rsproj) saved in 3.x open here too.",
        "menu_check_updates":   "Check for Updates...",
        "dlg_update_title":     "Check for Updates",
        "dlg_update_latest":    "You are using the latest version ({ver}).",
        "dlg_update_available": "A new version is available.\n\n"
                                "Current: {cur}\nNew: {new}\n\n{how}\n\n"
                                "Open the release page?",
        "update_how_installer": "Download the new installer from the release page "
                                "and run it. It replaces the current version; "
                                "settings, cache and saved results are kept.",
        "update_how_portable":  "Download the new ZIP from the release page and "
                                "extract it into a new folder. You can keep using "
                                "the current version side by side; settings and "
                                "results stay in each folder.",
        "update_how_source":    "Check out the tag {tag} from the repository.",
        "menu_check_updates_auto": "Check for Updates at Startup",
        "menu_check_updates_pre": "Include Pre-releases",
        "update_auto_note":     "This notice comes from the startup check (at most "
                                "once a day). To stop it, uncheck Check for Updates "
                                "at Startup in Settings.",
        "menu_diagnostics":     "Save Diagnostic Package...",
        "dlg_diagnostics_title": "Diagnostic Package",
        "dlg_diagnostics_intro": "Pick what to include, then choose where to save "
                                "the zip. Attach it to a bug report or support "
                                "request.",
        "dlg_diagnostics_facts_group": "Environment facts",
        "diag_item_version":     "App version",
        "diag_item_config":      "Settings (coordinates and proxy credentials are "
                                "masked)",
        "diag_item_recent_log":  "Recent log lines (coordinates are masked)",
        "diag_item_cache_stats": "DEM/tile cache statistics",
        "diag_item_environment": "Runtime environment (OS, DPI, proxy configured)",
        "diag_item_paths":       "Storage locations (usernames are masked)",
        "dlg_diagnostics_results_group": "Result files (unchecked by default)",
        "dlg_diagnostics_results_hint": "These may contain your project's "
                                "coordinates. Only check the ones you are willing "
                                "to share.",
        "dlg_diagnostics_no_results": "No saved results found.",
        "btn_save_diagnostics":  "Save...",
        "dlg_diagnostics_saved": "Diagnostic package saved:\n{path}",
        "fail_save_diagnostics": "The diagnostic package could not be saved.",
        "dlg_error":            "Error",
        "dlg_unexpected_error": "Unexpected error",
        # ⚠️ 本文は `fail_unexpected` / `fail_why_aborted` / `fix_retry_or_log` /
        # `fail_log_at` から `core.failure` が組む（I-100）。1 枚の型板に戻さない
        # ＝戻した瞬間に「次に何をすべきか」を書き忘れられる形になる。
        "dlg_ok":               "OK",
        "dlg_close":            "Close",
        "dlg_open_report":      "Open report",
        "dlg_open_folder":      "Open folder",
        "dlg_open_summary":     "Open summary",
        "dlg_open_all":         "Open all pages",
        "dlg_yes":              "Yes",
        "dlg_no":               "No",

        # ===== Launcher =====
        "grp_site_info":        " Site Info ",
        "grp_radio_settings":   " Radio Settings ",
        "grp_environment":      " Environment ",
        "lbl_start":            "TX Coords (Lat, Lon)",
        "lbl_end":              "RX Coords (Lat, Lon)",
        "lbl_h_tx":             "TX Antenna Height (m)",
        "lbl_h_rx":             "RX Antenna Height (m)",
        "lbl_freq":             "Frequency (MHz)",
        "lbl_p_tx":             "TX Power (dBm)",
        "lbl_gain_tx":          "TX Antenna Gain (dBi)",
        "lbl_gain_rx":          "RX Antenna Gain (dBi)",
        "lbl_sens":             "Sensitivity (dBm)",
        "lbl_env_type":         "Env Type",
        "lbl_rain":             "Rain Rate (mm/h)",
        "lbl_diff_method":      "Diffraction Model",
        "diff_opt_bullington":  "Bullington",
        "diff_opt_single":      "Single",
        "lbl_coord_format":     "Coordinate Display",
        "coord_fmt_dd":         "Decimal Degrees (DD)",
        "coord_fmt_dms":        "Degrees Minutes Seconds (DMS)",
        "lbl_veg_h":            "Vegetation Height (m)",
        "lbl_k_factor":         "Rician K-Factor (initial)",
        "lbl_resolution":       "Terrain Resolution",
        # B-151: the level does NOT choose which DEM layer answers (the finest
        # available one always does), so the label must not name a layer. What the
        # level really picks is the pixel grid the samples are placed on, so the
        # label names that pixel. Numbers: `terrain_grid.pixel_size_m` at
        # `LABEL_LAT_DEG` (they vary 3.3-4.4 m across Japan, hence "~").
        # ⚠️ **`px` と縮める**＝`pixels` と綴ると凍結バーがウィンドウ幅を決める（中継経路で
        # 実測 658px > 区間表 647px・B-053 の成果を食う）。ja の「画素」と同じ意味。
        "res_high":             "High ~4 m px",
        "res_medium":           "Medium ~8 m px",
        "res_low":              "Low 20 m spacing",
        "res_readout":          "{n} points  /  approx. {spacing} m apart",
        # B-150: the "high" / "medium" steps place samples on DEM pixel edges, so the
        # samples are NOT evenly spaced. What is shown is the pixel size itself.
        "res_readout_pixel":    "{n} points  /  one per {spacing} m DEM pixel",
        "res_readout_unknown":  "points: enter both coordinates",
        # ⚠️ **凍結バーの欄は狭い**（B-052＝バーがウィンドウ幅を決めてはいけない）ので、
        # この 2 つだけは区切りを詰める（読み取り欄の長い形は上の `res_readout*`）。
        "res_fixed_value":      "{n} pts/{spacing} m",
        "res_fixed_value_pixel": "{n} pts/{spacing}m px",
        "tip_start":            'lat, lon   e.g. "34.54, 132.41"',
        "tip_end":              'lat, lon   e.g. "34.53, 132.41"',
        "tip_rain_rate":        "Rain rate   0 – 200 mm/h",
        "tip_diff_method":      "Diffraction model: Bullington (multiple obstacles) or Single",
        "tip_h_tx":             "TX antenna height   0 – 500 m",
        "tip_h_rx":             "RX antenna height   0 – 500 m",
        "tip_freq":             "Frequency   1 – 100 000 MHz",
        "tip_p_tx":             "TX power   −30 – 60 dBm",
        "tip_gain_tx":          "TX antenna gain   0 – 60 dBi",
        "tip_gain_rx":          "RX antenna gain   0 – 60 dBi",
        "tip_sens":             "Receiver sensitivity   −130 – −20 dBm",
        "tip_veg_h":            "Vegetation height   0 – 100 m",
        # I-261＝環境区分は利用者の仮定（「見通し」を計算した見通しの判定と取り違えない）
        "tip_env_type":         "Env type is your assumption about the surroundings; it sets the Env Loss. \"LoS\" means open ground, not a computed line-of-sight check.",
        "tip_k_factor":         "Rician K-factor (LOS/scatter power ratio)   0 – 30",
        "tip_resolution":       "Spacing between terrain samples. The number of "
                                "points is derived from the path length.",
        "status_ready":         "Ready",
        "status_prefetch":      "Prefetching DEM tiles…",
        "status_prefetch_pct":  "Prefetching DEM tiles… {pct}%",
        "status_fetching":      "Fetching terrain…",
        "status_fetching_pct":  "Fetching terrain… {pct}%",
        "status_rendering":     "Preparing graph…",
        "btn_run":              "Run",
        "menu_file":            "File",
        "menu_load_settings":   "Load Parameters...",
        "dlg_input_error":      "Input Error",
        "dlg_settings_ok":      "Settings imported.",
        "dlg_app_settings_ok":  "App settings imported.",
        "dlg_app_settings_none_title": "No App Settings",
        "dlg_app_settings_none": "The selected file contains no app settings (theme/language/proxy). Nothing was changed.",
        "dlg_select_settings":  "Select settings.json",
        "menu_open_project":    "Open Project...",
        "menu_save_project":    "Save Project As...",
        "dlg_select_project":   "Open project file",
        "dlg_save_project":     "Save project file",
        "proj_filetype":        "RadioSim project",
        "proj_saved":           "Project saved:\n{path}",
        "proj_loaded":          "Project loaded.\nWindows that are already open keep what you see — use \"Apply to this window\" in the bar at the top to pull the project in. Closed windows pick it up when you open them.",
        # 読み込んだあとに各ウィンドウの上へ出すバー（I-061）＝**押したときだけ**差し替える。
        "proj_notice":          "A project was loaded. You can replace what this window holds.",
        "proj_notice_take":     "Apply to this window",
        # 保存の前の確かめの枠に並べ、保存の後は知らせの欄に出す（B-390）
        "proj_warn_confirm":    "Some of what you entered cannot be read and will not be saved. Everything else will be saved.",
        "proj_warn_multihop":   "⚠️ The relay path is not saved because it has values that cannot be read: {reason}",
        "proj_warn_batch_rows": "⚠️ {n} path row(s) are not saved because they have values that cannot be read: {ids}. The other rows are saved.",
        "proj_warn_batch_item": "\"{id}\"",
        "proj_err_not_project": "This is not a RadioSim project file.",
        "proj_err_newer":       "Saved by a newer version of RadioSim (schema {ver}, supported {cur}). Update RadioSim to open it.",
        "proj_err_broken":      "Cannot read the project file: {reason}",
        "dlg_select_app_settings": "Select a settings file (app settings only)",
        "dlg_success":          "Success",

        # ===== Batch Builder =====
        "batch_window_title":   "Multiple Paths",
        "batch_common_cfg":     " Common Settings ",
        "batch_case_info":      " Case Info ",
        "batch_project_name":   "Project",
        "batch_memo":           "Note",
        "batch_exclude_spot":   "Exclude spot measurements from stats",
        "col_id":               "ID",
        "col_start":            "TX (lat, lon)",
        "col_end":              "RX (lat, lon)",
        "col_h_tx":             "h_tx(m)",
        "col_h_rx":             "h_rx(m)",
        "col_freq":             "Freq(MHz)",
        "col_gain_tx":          "Gtx(dBi)",
        "col_gain_rx":          "Grx(dBi)",
        "col_note":             "Remarks",
        "col_dist":             "Dist(m)",
        "lbl_b_freq":           "Freq (MHz)",
        "lbl_b_gain_tx":        "TX Gain (dBi)",
        "lbl_b_gain_rx":        "RX Gain (dBi)",
        "lbl_b_sens":           "Sens (dBm)",
        "lbl_b_veg_h":          "Veg H (m)",
        "lbl_b_k_factor":       "Rician K-Factor",
        "lbl_b_resolution":     "Resolution",
        "lbl_b_rain":           "Rain (mm/h)",
        "lbl_b_diff_model":     "Diff Model",
        "lbl_dem_source":       "DEM Source",
        "btn_add_row":          "+ Add Row",
        "btn_import_csv":       "Import CSV",
        "btn_export_csv":       "Export CSV",
        "btn_template":         "Template",
        "btn_clear_all":        "Clear All",
        "btn_refresh_common":   "↻ From Launcher",
        "hint_common_readonly": "🔒 from Launcher",
        "menu_send_to_single":  "→ Send to Single",
        "menu_update_rf":       "⟳ Update RF from Launcher",
        "menu_dup":             "⧉ Duplicate",
        "menu_del":             "× Delete",
        "batch_starting":       "Starting…",
        "batch_stage_render":   "   Generating report…",
        "batch_stage_summary":  "   Generating summary…",
        "batch_done":           "Done: {dir}",
        "batch_error_msg":      "An error occurred",
        "dlg_clear_msg":        "Remove all {n} row(s)?",
        "dlg_import_confirm":   "This will replace {n} existing row(s).\nContinue?",
        "dlg_import_success":   "{n} path(s) imported.",
        "dlg_import_error":     "Import Error",
        "dlg_export_empty":     "No paths to export.",
        "dlg_export_saved":     "Saved:\n{path}",
        "dlg_export_title":     "Export",
        "dlg_export_error":     "Export Error",
        "dlg_template_saved":   "Template saved:\n{path}",
        "dlg_common_cfg_error": "Common Settings Error",
        "dlg_batch_complete_msg": "Multiple Paths complete.\nSaved to: {dir}\n\n\"Open all pages\" opens report_all.html (Ctrl+P prints every page).",
        "dlg_batch_error":      "Multiple Paths Error",
        "select_batch_csv":     "Select the paths CSV",

        # ===== Graph =====
        "graph_dist_axis":      "Distance [m]",
        "graph_alt_axis":       "Altitude [m]",
        "graph_curve_note":     "Terrain shown with equivalent-earth (k={k}) curvature: not true elevation (mid-path bulge +{bulge:.0f} m; vertical exaggeration approx x{vexag})",
        "legend_terrain":       "Terrain",
        "legend_vegetation":    "Vegetation",
        "legend_los":           "Line of Sight",
        "legend_fresnel":       "1st Fresnel Zone",
        "slider_htx":           "TX Height [m]",
        "slider_hrx":           "RX Height [m]",
        "slider_rain":          "Rain Rate [mm/h]",
        "btn_save_pkg":         "SAVE PACKAGE",
        "dlg_not_ready_title":  "Not Ready",
        "dlg_not_ready_msg":    "No simulation result yet.\nPlease run RUN SIMULATION first.",
        "dlg_saved_title":      "Saved",
        "dlg_saved_msg":        "Package saved:\n{dir}\n\nOpen report.html?",
        "dlg_save_error":       "Save Error",
        "panel_link_budget":    "Link Budget",
        "panel_environment":    "Environment",
        "pl_eirp":              "EIRP",
        "pl_fspl":              "FSPL",
        "pl_diff_loss":         "Diff Loss",
        "pl_veg_loss":          "Veg Loss",
        "pl_env_loss":          "Env Loss",
        "pl_rain_loss":         "Rain Loss",
        "pl_gas_loss":          "Gas Loss",
        "pl_total_loss":        "Total Loss",
        "pl_rx_ant_g":          "RX Ant.G",
        "pl_rx_level":          "RX Level",
        "pl_threshold":         "Threshold",
        "pl_act_margin":        "Act Margin",
        # I-261＝内訳の主な数値の短い説明（指したときだけ出る）
        "tip_pl_eirp":          "EIRP = Tx power + Tx antenna gain",
        "tip_pl_fspl":          "FSPL = free-space path loss (set by distance and frequency only)",
        "tip_pl_margin":        "Margin = Rx level − Rx sensitivity. OK at 0 dB or more",
        "pl_status":            "Status",
        "pl_env_type":          "Env Type",
        "pl_diff_model":        "Diff Model",
        "pl_f1_obs":            "F1 Obs",
        "pl_f1_depth":          "F1 Depth",
        "pl_slant_dist":        "Slant Dist",
        "pl_horiz_dist":        "Horiz Dist",
        "pl_aim_tx":            "TX aim (AZ/EL)",
        "pl_aim_rx":            "RX aim (AZ/EL)",
        "tip_aim":              "Azimuth from true north (clockwise) / elevation above the horizontal. "
                                "A starting direction; fine-tune on site by peaking the received level. "
                                "A magnetic compass reads about 7-9° west of true north in Japan",
        "tip_f1":               "The obstruction share stops at 100%. How far an obstacle reaches past "
                                "the first Fresnel zone is read from the depth, in multiples of the F1 radius",

        # ===== Env types =====
        "env_urban":            "Urban",
        "env_suburban":         "Suburban",
        "env_rural":            "Rural",
        "env_los":              "LoS",
        "env_unspecified":      "Unspecified",

        # ===== HTML per-path report =====
        "html_single_mode":     "Single Mode",  # HTML footer (per-path)
        "html_map_unavailable": "Map unavailable (tiles could not be fetched).",

        # ===== Scenario explorer (A-1 compare / A-2 sweep) =====
        "scn_window_title":     "Condition Explorer",
        "scn_mode":             "Condition Explorer",
        "scn_tab_compare":      "Compare (base + N)",
        "scn_tab_sweep":        "Sweep (1 axis, N points)",
        # 枠名は `Path`＝「固定」は凍結方式の言い方で、🔒 のヒントが既に言っている
        # （同じ意味を 2 通りで言わない・I-048）。中身は col_start / col_end を
        # **共有**する＝バッチと同じ語で座標を呼ぶことを i18n の側で保証する。
        "scn_fixed_group":      " Path ",
        # 凍結バーのラベル＝バッチの列と**同じ語**（`col_start` / `col_end`）。
        # 表記の注記「(lat, lon)」は付けない＝編集できない欄に入力の作法を書いても
        # 使い道が無く、バーの幅だけが伸びる（実測 +270px）。
        "scn_tx_coord":         "TX Coord",
        "scn_rx_coord":         "RX Coord",
        "scn_base":             "Base",
        "scn_cond_n":           "Cond {n}",
        "scn_add_cond":         "+ Condition",
        "scn_del_cond":         "− Condition",
        "scn_result":           "Result",
        "scn_col_label":        "Condition / value",
        "scn_saved_msg":        "Saved:\n{dir}",
        "scn_axis":             "Axis",
        "scn_from":             "From",
        "scn_to":               "To",
        "scn_step":             "Step",
        "scn_points":           "Points",
        "scn_delta":            "±",
        "scn_range_how":        "Range:",
        "scn_range_from_to":    "From / To",
        "scn_range_delta":      "Base ±",
        "scn_phase_fetch":      "Fetching terrain...",
        "scn_phase_calc":       "Calculating conditions...",
        "scn_phase_render":     "Writing report...",
        "scn_err_points":       "Points must be between 2 and {max}.",
        "scn_err_range":        "From and To must differ.",
        "scn_err_step":         "Step must not be 0.",
        "scn_err_no_result":    "Run a scenario first.",
        "scn_err_override":     "Not an overridable parameter: {keys}",
        "scn_err_axis":         "Not a sweepable axis: {axis}",
        "scn_err_value":        "{label}: {reason} (value: {value})",
        "scn_axis_freq_mhz":    "Frequency",
        "scn_axis_p_tx":        "TX Power",
        "scn_axis_gain_tx":     "TX Antenna Gain",
        "scn_axis_gain_rx":     "RX Antenna Gain",
        "scn_axis_sens":        "RX Sensitivity",
        "scn_axis_h_tx":        "TX Antenna Height",
        "scn_axis_h_rx":        "RX Antenna Height",
        "scn_axis_veg_h":       "Vegetation Height",
        "scn_axis_k_factor":    "Rician K-Factor",
        "scn_axis_rain_rate":   "Rain Rate",
        "scn_axis_env_type":    "Env Type",
        "scn_axis_diff_method": "Diffraction Model",

        # ===== HTML summary report =====
        "html_col_gain_tx":     "TX Gain (dBi)",
        "html_col_gain_rx":     "RX Gain (dBi)",
        "html_col_h_tx":        "h_tx (m)",
        "html_col_h_rx":        "h_rx (m)",
        "html_col_diff":        "Diff",
        "html_col_veg":         "Veg",
        "html_col_env":         "Env",
        "html_col_rain":        "Rain",
        "html_col_gas":         "Gas",
        "html_col_slant":       "Slant (m)",
        "html_col_note":        "Remarks",

        # ===== Notes on handling this result (3.0a1) =====
        # 🔑 **成果物が一人歩きした先で効くセクション**＝レポートを受け取った人は、公開文書も
        # 画面の但し書きも見ない。⚠️ **数字は差し込みで受ける**（`{lo}` `{hi}`）＝
        # 範囲の値は `core/models.py` の定数が単一ソースで、字と式が別々に動かない。
        # 前置きの行は畳んで見出しに入れた（I-116）＝「机上のスクリーニング推定」は
        # 捨てられない性格づけだが、独立した 1 行を使うほどではない。
        "html_handling_title":
            "Notes on handling this result (desktop screening estimate)",
        "html_scope_dem_surface":
            "Elevations: bare-earth model (no buildings or trees).",
        "html_scope_veg_uniform":
            "Vegetation height: the single value entered, applied along the whole path.",
        "html_scope_veg_end_clear":
            "Vegetation within {m} m of either end: counted as attenuation only, not as a "
            "diffraction obstacle (a rule-of-thumb clearing around the antennas).",
        "html_scope_env_empirical":
            "Environment loss: empirical figure for the area class.",
        "html_scope_ground_reflection":
            "Ground reflection (two-ray interference): not modelled.",
        "html_scope_reflection_off_plane":
            "Ground reflection range: cannot be estimated on this terrain — the ground at the "
            "reflection point is not flat (it departs from the line joining the ground at the "
            "two ends by at least the lower antenna height), so the verdict does not vary it.",
        "html_scope_gain_off_boresight":
            "Antenna gain: the entered gain is used as the boresight value — at an end that sees "
            "the other end {deg}° or more above or below horizontal with {dbi} dBi or more, the "
            "gain in that direction can be lower, so received power may be overestimated.",
        "html_scope_earth_k_fixed":
            "Earth curvature: fixed at standard-atmosphere K = {k} "
            "(sub-refraction and ducting not covered).",
        "html_scope_diff_bullington":
            "Diffraction: Bullington equivalent knife edge (ITU-R P.526 4.5.1) — "
            "reads low where ridges are well separated; no spherical-earth term.",
        "html_scope_rain_zeroed":
            "Rain attenuation: out of range below {lo} GHz, taken as 0 dB.",
        "html_scope_rain_extrapolated":
            "Rain attenuation: extrapolated (coefficient table ends at {hi} GHz).",
        "html_scope_gas_zeroed":
            "Gas attenuation: out of range below {lo} GHz, taken as 0 dB.",
        "html_scope_gas_extrapolated":
            "Gas attenuation: outside its valid range ({lo}-{hi} GHz).",
        "html_scope_veg_extrapolated":
            "Vegetation coefficient: defined for {lo}-{hi} GHz, extrapolated outside it.",
        "html_scope_veg_discontinuous":
            "Vegetation coefficient: changes to a different formula at {hi} GHz and above, "
            "and the value jumps at that boundary (unverified).",
        "html_scope_diff_veg_serial":
            "Shadowed stretches are charged both diffraction loss and vegetation "
            "attenuation — the total reads high (safe side), and is unverified.",
        "html_scope_resolution_high":
            "Terrain sampled at the \"high\" resolution step: samples placed on the "
            "5 m-layer DEM pixels the path crosses "
            "({px_lo}-{px_hi} m per pixel in Japan); a coarser step lowers the "
            "diffraction loss (up to +407% against \"low\", {m} m spacing, measured "
            "with the 3.x method).",
        "html_scope_resolution_medium":
            "Terrain sampled at the \"medium\" resolution step: samples placed on the "
            "10 m-layer DEM pixels the path crosses "
            "({px_lo}-{px_hi} m per pixel in Japan); a coarser step lowers the "
            "diffraction loss (up to +407% against \"low\", {m} m spacing, measured "
            "with the 3.x method).",
        "html_scope_resolution_low":
            "Terrain sampled at the \"low\" resolution step ({m} m spacing, which "
            "skips DEM pixels by design); a finer step raises the diffraction loss "
            "(up to +407% against \"high\", measured with the 3.x method).",
        # 較正の席（3.5 で埋まる）＝**空でも欄を置く**。欄が無いと「較正した結果」と
        # 「較正していない結果」が同じ顔で出る。
        "html_calib_profile":   "Calibration profile",
        # ⚠️ 「実測と比べていない」とは書かない＝3.4 の実測残差表が同じシートに
        # 載る（B-244）。欠けているのは**実測による補正**のほう。
        "html_calib_none":      "not applied (not corrected with measurements)",
        # 判定の語の意味（4.0 ステージ6・判断点 ①＝`disclosure.verdict_lines`）。
        # 🔑 OK は「評価した前提の範囲で成立」＝振っていない前提も名乗る（B-231・B-232）。
        "html_verdict_scope":
            "Verdict: OK and NG come out the same for every combination of the assumptions "
            "evaluated (vegetation height ±{pct}%, environment class ±1 step, diffraction "
            "model, diffraction + vegetation combination, ground reflection, refilled invalid "
            "DEM pixels); REVIEW flips within them — check on site. Terrain resolution and "
            "DEM elevation error are not varied.",
        "html_verdict_flipped":   "Assumptions that flip this REVIEW: {list}.",
        "html_verdict_flipped_n": "Assumptions that flip the REVIEW rows ({n}): {list}.",
        "html_verdict_axis_veg_h":             "vegetation height",
        "html_verdict_axis_env_type":          "environment class",
        "html_verdict_axis_diff_method":       "diffraction model",
        "html_verdict_axis_diff_veg_compose":  "diffraction + vegetation combination",
        "html_verdict_axis_ground_reflection": "ground reflection",
        "html_verdict_axis_dem_invalid_pixel": "invalid DEM pixels",
        "html_verdict_no_tile":
            "{n} samples with no DEM tile (sea or outside Japan) were computed at 0 m.",
        "html_verdict_invalid_pixel":
            "{n} samples on invalid DEM pixels were computed at 0 m.",

        # ===== 実測残差の層別表（3.4 ステージ6） =====

        # 標高データの出典（B-134）＝**帳票と地形断面図の両方に出す 1 本の字**。
        # ⚠️ **これ以上長くしないこと**（B-135）＝断面図では距離軸のラベルと同じ行に
        # 入るので、機関名まで書いていた頃は**英語で 148px 食い込んでいた**。
        # 🔑 地図タイルの出典（`tm_attr_*`）と**同じ書式**に揃えてある＝「地理院タイル」
        # は固有名なので、機関名を重ねなくても出所は特定できる。
        "html_elev_source_prefix": "Elevation data source",
        "html_calc_profile":    "Calculation profile",
        "html_input_hash":      "Input settings hash",
        "html_terrain_hash":    "Terrain hash",
        "html_hash_combined":   "{value} ({n} combined)",
        "html_elev_source_mixed":  "Multiple (varies by path)",
        "html_elev_source_gsi_dem": "GSI DEM",

        # ===== Tile Manager =====
        "map_window_title":     "Map",
        "map_mode_label":       "Mode:",
        "map_mode_cache":       "Cache Management",
        "map_mode_coords":      "Pick Coordinates",
        "map_mode_append":      "Append to Multiple Paths",
        "map_coords_hint_tx":   "Coordinate pick: click the map to set the TX site.",
        "map_coords_hint_rx":   "Coordinate pick: click the map to set the RX site.",
        "map_append_hint_tx":   "Append paths: click the map to set the TX site (a row is added once RX is set).",
        "map_append_hint_rx":   "Append paths: click the map to set the RX site, then a path row is added.",
        "map_append_added":     "Added path: {pid}",
        "map_marker_tx":        "TX",
        "map_marker_rx":        "RX",
        # 選んでから置き直す（I-098）。**「選択中」は状態**なので、置く先が無い
        # ときのヒントと、選んだ直後の告知と、動かした結果を別のキーで持つ。
        "map_pair_set":         "Coordinate pick: TX and RX are both set.",
        # Right-click menu (B-111): the way to re-place a point whose marker is off-screen.
        "map_menu_place_tx":    "Place TX here",
        "map_menu_place_rx":    "Place RX here",
        "map_selected":         "{label} selected: the next map click moves it there (Esc to cancel).",
        "map_moved":            "Moved {label} ({dist}).",
        "map_move_below_mesh":  "The move is smaller than the terrain mesh ({mesh} m), so the result may not change.",
        "map_select_stale":     "The selected point is no longer there (the window has changed). Select it again.",
        "map_label_path_point": "{role} of path {pid}",
        "map_label_waypoint":   "waypoint {name}",
        "map_move_affordance":  "Click a marker to select it, then click to move it.",
        "map_place_affordance": "Right-click the map to place a site there.",
        "tm_hint":              "Ctrl+drag: download  |  Ctrl+Alt+drag: force re-download  |  Shift+Ctrl+drag: delete  |  drag: pan",
        "tm_cache_source_label":"Target DEM source",
        "tm_dl_title":          "Download",
        "tm_dl_confirm":        "Download DEM for {n} areas?",
        "tm_dl_force_title":    "Force Re-download",
        "tm_dl_force_confirm":  "Force re-download DEM for {n} areas (ignore cache)?",
        "tm_dl_size_hint":      "Estimated size: ~{mb} MB (varies by resolution)",
        "tm_downloading":       "Downloading…",
        "tm_dl_progress":       "Downloading… {done}/{total} ({pct}%)",
        "tm_dl_done":           "Done: 5m-aerial {dl5a}, 5m-photo {dl5b}, 10m {dl_dem} downloaded  /  skipped {skipped}, failed {failed}",
        "tm_dl_done_generic":   "Done: {downloaded} tiles downloaded  /  skipped {skipped}, failed {failed}",
        "tm_delete_title":      "Delete Range",
        "tm_delete_confirm":    "Delete cached tiles for {n} areas? This cannot be undone.",
        "tm_delete_done":       "{deleted} tiles deleted.",
        "tm_delete_all_title":  "Delete All Cache",
        "tm_delete_all_confirm":"Delete ALL cached tiles, including both elevation (DEM) tiles and report map tiles? This cannot be undone.",
        "tm_delete_all_done":   "All cache deleted: {deleted} tiles.",
        "tm_delete_all_basemap":"Report map tiles (basemap)",
        "tm_stats":             "Total cache: {count} tiles / {mb} MB",
        "tm_stats_source":      "{name}: {count} tiles / {mb} MB",
        "tm_cache_size_suffix": " ({mb} MB)",
        "tm_attr_pale":         "Source: GSI Tiles (Pale map)",
        "tm_attr_photo":        "Source: GSI Tiles (Aerial photo)",
        "map_layer_label":      "Basemap",
        "map_layer_pale":       "Pale map",
        "map_layer_photo":      "Aerial photo",

        # ===== Failure messages: the shared shape (I-100) =====
        # 段落 1 = what (+ why) / 段落 2 = what to do next / 段落 3 = details.
        # The wording is assembled in `core/failure.py`; nothing here is a full
        # message on its own.
        "fail_detail_label":    "Details:",
        # 次の一手＝閉じた語彙（`core.failure.FIX_KEYS`）。
        "fix_check_input":      "Correct the highlighted values and run again.",
        "fix_file_write":       "Check that the destination folder is writable and "
                                "that the file is not open in another app, then save "
                                "again (you can also pick a different location).",
        "fix_file_read":        "Check that the file is the one you meant and that it "
                                "is not damaged, then try another file.",
        "fix_retry_or_log":     "Try the same operation once more. If it keeps "
                                "failing, report it together with the log file.",
        "fix_edit_lang_file":   "Fix those keys in the language file so they match "
                                "the English table, then restart the app.",
        "fix_network":          "Check your network connection, and set a proxy if "
                                "your site requires one (Settings > Proxy Settings).",
        "fix_retry_later":      "Wait a while (up to about an hour) and try again.",
        # 何が起きた（操作ごとに 1 つ）
        "fail_unexpected":      "An unexpected error occurred.",
        "fail_why_aborted":     "The operation was stopped.",
        "fail_log_at":          "The full details were written to: {log}",
        "fail_import_csv":      "The CSV could not be imported.",
        "fail_export_csv":      "The CSV could not be exported.",
        "fail_save_template":   "The template could not be saved.",
        "fail_save_graph":      "The terrain profile could not be saved.",
        "fail_save_project":    "The project file could not be saved.",
        "fail_load_project":    "The project file could not be opened.",
        "fail_save_settings":   "The settings could not be saved.",
        "fail_load_settings":   "The app settings could not be loaded.",
        "fail_refresh_common":  "The launcher values could not be taken in.",
        "fail_run_single":      "The run did not finish.",
        "fail_run_batch":       "The Multiple Paths run did not finish.",
        "fail_run_multihop":    "The relay path run did not finish.",
        "fail_run_scenario":    "The condition sweep did not finish.",
        "fail_why_stopped":     "Nothing was written.",
        "fail_update_check":    "Could not check for updates.",
        "fail_why_rate_limited": "GitHub has reached its limit on how often it can "
                                "be asked from this network.",

        # ===== Terrain fetch =====
        # 3 つに割って `failure.message` で組む（I-178＝次の一手 `fix_network` を
        # 更新の確認と分け合うため）。組んだ字は割る前の 1 キーと 1 字も違わない
        # （`tests/test_failure_messages.py` が固定）。
        "fail_dem_unreachable": "Could not download terrain data (DEM).",
        "fail_why_flat_terrain": "The run was stopped so that a flat 0 m terrain "
                                "is not reported as a real result.",

        # ===== Multi-hop (relay) =====
        "mh_window_title":      "Relay Path",
        "mh_role_tx":           "(TX)",
        "mh_role_rx":           "(RX)",
        "mh_role_relay":        "(relay)",
        "mh_route_id":          "Path ID",
        "mh_waypoints":         " Waypoints ",
        "mh_hops_group":        " Section Settings ",
        "mh_result":            " Result ",
        "mh_col_name":          "Name",
        "mh_col_coord":         "Coords (Lat, Lon)",
        "mh_col_height":        "Height (m)",
        "mh_col_section":       "Section",
        "mh_add_point":         "+ Add point",
        "mh_del_point":         "- Remove relay",
        "mh_from_map":          "Pick on map",
        "mh_hint_order":        "Points are used in this order (TX first, RX last).",
        "mh_hint_inherit":      "Leave blank to inherit the common settings.",
        "mh_running":           "Section {i} / {n}…",
        "mh_summary":           "Overall: {status}   {label}: {margin} dB   ({worst})",
        "mh_err_coord":         "Point {no} ({name}): coordinates must be \"lat, lon\" and the height a number.",
        "mh_err_no_map":        "The map is not available from here.",
        "map_mode_waypoints":   "Add waypoints",
        "map_status_waypoint":  "Waypoints: click the map to append a point to the relay path.",
        "mh_err_too_few":       "A relay path needs at least 2 waypoints (TX and RX).",
        "mh_err_too_many":      "Too many sections (max {max}).",
        "mh_err_rf_count":      "Radio settings do not match the sections ({hops} section(s) / {rf} setting(s)).",
        "mh_err_id_too_long":   "Path ID {pid} is too long (max {max}, got {n}).",
        "mh_err_bad_height":    "{name}: antenna height is not a number.",
        "mh_err_height_range":  "{name}: antenna height {val} is out of range (0 - 500 m).",

        # ===== Validation (config) =====
        "err_freq":             "Frequency must be between 1 and 100000 MHz",
        "err_p_tx":             "TX Power must be between -30 and 60 dBm",
        "err_gain_tx":          "TX Antenna Gain must be between 0 and 60 dBi",
        "err_gain_rx":          "RX Antenna Gain must be between 0 and 60 dBi",
        "err_sens":             "Sensitivity must be between -130 and -20 dBm",
        "err_h_tx":             "TX Antenna Height must be between 0 and 500 m",
        "err_h_rx":             "RX Antenna Height must be between 0 and 500 m",
        "err_veg_h":            "Vegetation Height must be between 0 and 100 m",
        "err_k_factor":         "Rician K-Factor must be between 0 and 30",
        "err_resolution":       "Terrain Resolution must be one of",
        "err_rain_rate":        "Rain Rate must be between 0 and 200 mm/h",
        "err_coord_format":     'must be in "lat, lon" format',
        "err_coord_invalid":    "contains an invalid numeric value",
        "err_lat_range":        "Latitude must be between -85.05 and 85.05 (Web Mercator limit)",
        "err_lon_range":        "Longitude must be between -180 and 180",
        "err_coord_identical":  "TX and RX coordinates are identical. Please specify different locations.",
        "err_numeric":          "A numeric value is required",
        "err_not_finite":       "A finite numeric value is required (NaN / Inf are not allowed)",
        "err_env_type":         "env_type must be one of",
        "err_diff_method":      "diff_method must be one of",
        "err_label_start":      "TX Point",
        "err_label_end":        "RX Point",
        # 新しい画面（webui・4.0 ステージ8）
        "webui_computing":      "Updating the verdict…",
        "webui_input":          "Waiting for input",
        "webui_distance":       "Distance",
        "webui_aim":            "Antenna aim",
        "webui_no_terrain":     "No terrain",
        "webui_error":          "Could not calculate",
        "webui_link_word":      "Unknown",
        "webui_link_down":      "The screen has lost its connection to the calculation process.",
        "webui_link_stale":     "The table and profile show the previous result. If this does not clear, restart the app.",
        "webui_link_unsent":    "Your input has not reached the calculation process. Retrying every 2 seconds.",
        "webui_link_rejected":  "The input was not accepted: {why}",
        "webui_save_unsent":    "Not saved: your input has not reached the calculation process yet. Save again once it has.",
        "webui_profile_later":  "The terrain profile will appear here.",
        "webui_no_edge":        "Microsoft Edge was not found. The new screen opens in Edge.",
        "webui_update_available": "A new version is available (current: {cur}, new: {new}).\n"
                                  "{how}\nRelease page: {url}\n{note}",
        "webui_grp_advanced":   "Details",
        "webui_hint_start":     "e.g. 34.54, 132.41",
        "webui_hint_end":       "e.g. 34.53, 132.41",
        "webui_row_range":      "{label}: margin {base} dB at the default assumptions; "
                                "across the assumptions {worst} to {best} dB",
        "webui_calc_profile":   "Calculation profile: {id}",
        "webui_calc_profile_v1": "Calculation profile: v1 (3.9.x method: OK / NG from the "
                                 "default-assumption margin only; assumptions are not varied)",
        "webui_calc_profile_v2": "Calculation profile: v2 (Link 1.0 method: without the Link 1.1 "
                                 "fixes for vegetation near the ends, ground reflection over uneven "
                                 "ground and the DEM elevation sensitivity)",
        "webui_scope_summary":  "Assumptions and scope of this result ({n})",
        "webui_sheet_progress": "{done} / {total}",
        "webui_pick_row":       "Select a row to see its terrain profile.",
        "webui_auto_calc":      "Results update as you type (there is no Run button).",
        "webui_col_verdict":    "Verdict",
        "webui_common_settings": "Common settings",
        "webui_results":        "Results (selected row)",
        "webui_band_all_batch": "All routes",
        "webui_band_all_scenario": "All conditions",
        "webui_band_all_multihop": "All sections",
        "webui_profile_selected": "Selected: {name}",
        # 条件探索の右下のグラフ（I-280）＝振った値とマージン・固定した前提を名乗る（I-283 の 🔑）
        "webui_fig_pick":       "Figure shown at the lower right",
        "webui_fig_chart":      "Chart",
        "webui_fig_profile":    "Profile",
        "webui_chart_band":     "Range over the assumptions (worst to best)",
        "webui_chart_wait":     "The chart of margin against the varied value appears when the calculation finishes.",
        "webui_chart_alt_sweep": "Chart of margin against {axis} ({n} points): the line is the margin, the band is "
                                 "the range over the assumptions and the 0 dB line is the pass level. The values "
                                 "are in the table on the left.",
        "webui_chart_alt_compare": "Chart of margin by condition ({n} conditions): the bars are the margin and the "
                                   "whiskers are the range over the assumptions. The values are in the table on "
                                   "the left.",
        "webui_chart_note_sweep": "Only {axis} is varied; every other input stays as in the base row. Where the "
                                  "band crosses 0 dB the verdict is REVIEW: the assumptions can flip it even if "
                                  "the line itself stays on one side of 0 dB.",
        "webui_chart_note_compare": "Each condition differs from the base only in the cells changed in its row. "
                                    "Where a whisker crosses 0 dB the verdict is REVIEW: the assumptions can flip "
                                    "it even if the bar itself stays on one side of 0 dB.",
        # REVIEW の行の前提の内訳（I-283）＝判定が回した組み合わせと、条件探索で確かめる口
        "webui_fig_cases":      "Assumptions",
        "webui_cases_moved":    "Changed assumptions",
        "webui_cases_base":     "Base (no assumption changed)",
        "webui_cases_summary":  "The {n} combinations of assumptions the verdict was computed over, with the ones "
                                "that flip the verdict first. Assumptions that are not varied (terrain resolution, "
                                "DEM elevation error and so on) are not in this table.",
        "webui_cases_wait":     "Select a REVIEW row to see the combinations of assumptions behind its verdict.",
        "webui_cases_fixed":    "Assumptions that are not inputs: {list}. They cannot be checked in Scenario.",
        "webui_cases_send_sweep": "Check vegetation height in a Scenario sweep",
        "webui_cases_send_compare": "Check {list} in a Scenario comparison",
        "webui_cases_sent":     "Set up Scenario from {name}: {what}. Every other assumption stays as in the base, "
                                "so a result that does not flip here does not cancel the REVIEW of {name}. {rest}",
        "webui_case_compose_max": "larger of diffraction and vegetation loss only",
        "webui_case_refilled":  "invalid DEM pixels refilled from their neighbours",
        # 画面の大きさ・キーボード・読み上げ（I-260）
        "webui_split_lower":    "Divider between the map and the table (drag or use the arrow keys)",
        "webui_split_sheet":    "Divider between the table and the profile (drag or use the arrow keys)",
        "webui_cell_label":     "{row}, {col}",
        "webui_profile_alt":    "Terrain profile of {name} ({word}, {km} km): terrain, vegetation, line of "
                                "sight and the first Fresnel zone. The values are in the {budget} and "
                                "{distance} tables on the left.",
        "webui_save_csv":       "Save Results CSV",
        "webui_save_kml":       "Save KML",
        "webui_no_kml":         "KML is saved only from the multi-path sheet.",
        "webui_save_path_kml":  "Save selected row KML",
        "webui_no_path_kml":    "Select a row that has been computed, then save its KML.",
        "webui_save_map_png":   "Save Map Image",
        "webui_save_profile_png": "Save Profile Image",
        "webui_no_profile":     "There is no terrain profile to save yet. On a sheet, select a row first.",
        "webui_no_result":      "The results are not complete yet. Save after the calculation finishes.",
        "webui_export_busy":    "Creating the file. Please wait.",
        "webui_export_not_here": "This file cannot be saved from this sheet.",
        "webui_export_failed":  "The file could not be created: {error}",
        "webui_file_saved":     "Saved: {path}",
        # Windows の保存・開く画面（B-424）
        "webui_file_busy":      "Another file dialog is already open. Close it and try again.",
        "webui_file_dialog_failed": "The file dialog could not be shown: {error}",
        "webui_file_write_failed": "The file could not be written: {error}",
        "webui_file_read_failed": "The file could not be read: {error}",
        "webui_menu":           "Menu",
        "webui_menu_settings":  "Settings...",
        # 「地図のキャッシュ」の枠（I-267）
        "webui_menu_map_cache": "Map Cache...",
        "webui_cache_title":    "Map Cache",
        "webui_cache_hint":     "Move and zoom the map to choose the area. The buttons act on the area visible on the map.",
        "webui_cache_overlay":  "Show cached areas on the map",
        "webui_cache_lv_5a":    "5 m (laser)",
        "webui_cache_lv_5b":    "5 m (photogrammetry)",
        "webui_cache_lv_dem":   "10 m",
        "webui_cache_fetch":    "Download visible area",
        "webui_cache_refetch":  "Re-download",
        "webui_cache_delete":   "Delete visible area",
        "webui_cache_cancel":   "Stop",
        "webui_cache_visible":  "Visible area: {n} areas ({cached} cached)",
        "webui_cache_too_wide": "The visible area has {n} areas to download; up to {max} at a time. Zoom in and try again.",
        "webui_cache_all_cached": "Everything in the visible area is already cached.",
        "webui_cache_nothing_to_delete": "Nothing is cached in the visible area.",
        "webui_cache_busy":     "A download is in progress. Wait for it to finish or stop it first.",
        "webui_cache_cancelled": "Stopped: {done}/{total} tiles were processed.",
        "webui_cache_cancelling": "Stopping…",
        "webui_cache_failed":   "The download stopped: {error}",
        "webui_map_new_row":    "Add a row with TX here",
        "webui_map_point_limit": "Up to {n} points. Remove a relay before adding one from the map.",
        "webui_del_target":     "{label} ({name})",
        "webui_to_scenario":    "Examine in Scenario",
        "webui_to_scenario_done": "Copied the TX point, RX point and antenna heights of {name} to the Scenario base. {rest}",
        "webui_to_scenario_rest": "Its own {cols} are not in the base; the base keeps the common settings.",
        "webui_feeder_loss":    "Feeder Loss",
        "webui_list_sep":       ", ",
        # 長い処理の終わりの知らせ（I-236）＝裏にいるときだけ
        "webui_notify_done":    "Notify When a Long Task Finishes",
        # ペインの表示（I-281）＝☰ の「表示」の入り切り
        "webui_pane_inputs":    "Show Left Column (Inputs and Results)",
        "webui_pane_map":       "Show Map",
        "webui_pane_sheet":     "Show Table",
        "webui_pane_figure":    "Show Lower-Right Figure",
        "webui_pane_need_one":  "The map and the table cannot both be hidden.",
        "webui_title_done":     "✓ Done",
        "webui_title_failed":   "⚠ Stopped",
        "webui_notify_sheet_done": "The calculation has finished.",
        "webui_notify_sheet_failed": "The calculation stopped.",
        "webui_notify_cache_done": "The map cache download has finished.",
        "webui_notify_cache_failed": "The map cache download stopped.",

        # ===== Validation (batch) =====
        "verr_empty":           "Path list is empty.",
        "verr_duplicate_id":    "Duplicate ID: '{pid}'",
        "verr_invalid_id":      "[{pid}] ID must contain only letters, digits, '_', or '-'",
        "verr_id_too_long":     "[{pid}] ID too long (max {max} chars): {n}",
        "verr_note_too_long":   "[{pid}] Note too long (max {max} chars): {n}",
        "verr_invalid_coord":   "[{pid}] Invalid coordinate or height value.",
        "verr_tx_lat":          "[{pid}] TX latitude out of range: {val}",
        "verr_tx_lon":          "[{pid}] TX longitude out of range: {val}",
        "verr_rx_lat":          "[{pid}] RX latitude out of range: {val}",
        "verr_rx_lon":          "[{pid}] RX longitude out of range: {val}",
        "verr_identical":       "[{pid}] TX and RX coordinates are identical.",
        "verr_h_tx":            "[{pid}] h_tx out of range (0–500): {val}",
        "verr_h_rx":            "[{pid}] h_rx out of range (0–500): {val}",
        "verr_freq":            "[{pid}] freq out of range (1–100000): {val}",
        "verr_gain_tx":         "[{pid}] TX gain out of range (0–60): {val}",
        "verr_gain_rx":         "[{pid}] RX gain out of range (0–60): {val}",
        #: 切り詰めたことを黙らない（I-100＝型の「詳細はどこ」）。
        "verr_more":            "...and {n} more.",

        # ===== Validation (CSV import) =====
        # ⚠️ 画面へ出る字なので i18n を通す（I-100 で英語直書きから移した）。
        "berr_no_header":       "The CSV has no header row.",
        "berr_missing_cols":    "Required columns are missing: {cols}",
        "berr_no_rows":         "The CSV has no data rows.",
        "berr_id_empty":        "Row {line}: 'id' is empty.",
        "berr_coord_format":    "Row {line}: '{key}' must be in \"lat, lon\" format.",
        "berr_coord_invalid":   "Row {line}: '{key}' contains an invalid number: '{val}'",
        "berr_not_number":      "Row {line}: '{key}' is not a number: '{val}'",
    },

    "ja": {
        # ===== Common =====
        "html_lang":            "ja",
        "menu_theme":           "テーマ",
        "menu_system":          "システム",
        "menu_light":           "ライト",
        "menu_dark":            "ダーク",
        "menu_language":        "言語",
        "lang_en":              "English",
        "lang_ja":              "日本語",
        "lang_changed_msg":     "アプリを再起動すると言語が切り替わります。",
        "menu_settings":        "設定",
        "settings_display":     "表示",
        "settings_network":     "通信",
        "menu_proxy_settings":  "プロキシ設定...",
        "menu_load_app_settings":"アプリ設定を読込む...",
        "menu_delete_all_cache":"全キャッシュ削除...",
        "btn_lang_template":    "訳のひな形を書き出す...",
        "dlg_lang_template_saved": "訳のひな形を保存しました:\n{path}\n\n"
                                "値を書き換えて lang フォルダに <言語コード>.json "
                                "として置くと、この言語メニューに現れます。",
        "fail_save_lang_template": "訳のひな形を保存できませんでした。",
        "dlg_proxy_title":      "プロキシ設定",
        "dlg_proxy_url_label":  "プロキシ URL",
        "dlg_proxy_hint":       "空白にするとシステム設定を使用します",
        "btn_clear":            "クリア",
        "btn_cancel":           "キャンセル",
        "menu_help":            "ヘルプ",
        "menu_open_readme":     "ドキュメントを開く",
        "readme_filename":        "docs/developer_ja.md",
        "readme_binary_filename": "docs/manual_ja.md",
        "dlg_readme_missing":   "ドキュメントファイルが見つかりません。",
        "dlg_doc_title":        "ドキュメント",
        "lang_ext_title":       "外部の言語ファイル",
        "lang_ext_rejected":    "一部の訳を採用しませんでした。そのキーは英語の"
                                "まま表示します。",
        "lang_ext_rejected_file": "{lang}（{n} 件）",
        "lang_ext_rejected_line": "  ・{why}: {n} 件（{keys}）",
        "lang_ext_artifact_note": "※「成果物の語」はレポート・KML・断面図・"
                                "グラフに出る語です。読み取る側との約束なので、"
                                "画面の都合では変えません（訳の書き方の誤りでは"
                                "ありません）。",
        "lang_ext_why_artifact": "成果物の語なので変えられません",
        "lang_ext_why_unknown":  "英語にないキーです（綴り違いなど）",
        "lang_ext_why_placeholder": "差し込みや書式が英語と違います",
        "lang_ext_why_not_text": "文字列ではありません",
        "lang_ext_why_builtin":  "同梱の言語は上書きできません",
        # ⚠️ **原因を断定しない**（独立レビュー 21 巡目）＝ここは例外を種類で
        # 絞らずに捕まえる場所なので、書式の誤りだけでなく権限・文字コード・
        # 読み取り中の失敗・トップレベルが配列、のいずれでもここへ来る。
        # **具体的な文言は例の欄に出る**（そちらが実際の診断）。
        "lang_ext_why_unreadable": "ファイルを読み込めません（内容の形式か、読み取りの失敗）",
        # ===== 利用者が足した DEM ソース（3.4 ステージ1・I-147） =====
        "dem_src_title":        "DEM ソースの宣言",
        "dem_src_rejected":     "宣言した DEM ソースの一部を使えませんでした。",
        "dem_src_rejected_line": "  ・{id}: {why}",
        "fix_edit_dem_sources_file": "dem_sources.toml の該当項目をドキュメントの"
                                "書式に合わせて直し、RadioSim を再起動してください。",
        "dem_src_bad_id":       "source_id が無いか、英数字と '_' '-' 以外の文字を"
                                "含んでいます",
        "dem_src_id_reserved":  "source_id が予約語です（gsi_dem / unavailable）",
        "dem_src_id_duplicate": "source_id がファイル内で重複しています",
        "dem_src_display_name_duplicate": "display_name が組み込みの国土地理院、"
                                "または他の宣言と重複しています",
        "dem_src_missing_field": "必須項目が無いか空です",
        "dem_src_bad_decode":   "decode がサポートする方式のいずれでもありません",
        "dem_src_bad_layers":   "layers が空か形式が正しくありません",
        "dem_src_bad_url":      "url_template は https:// で始まり "
                                "{z}・{x}・{y} を含む必要があります",
        "dem_src_bad_invalid_rgb": "invalid_rgb は整数 3 つで指定してください",
        "dem_src_file_unreadable": "ファイルを TOML として解釈できませんでした",
        "dem_src_bad_table":    "項目がテーブル形式ではありません",
        # ===== 利用者が足した背景地図タイルソース（3.5 ステージ3・I-152） =====
        # 🔑 理由キーの一部は `dem_src_*` を再利用（同じ文言の重複を避ける）。
        # 詳細は core/tile_sources.py:_validate_source のコメント。
        "tile_src_title":        "背景地図ソースの宣言",
        "tile_src_rejected":     "宣言した背景地図ソースの一部を使えませんでした。",
        "fix_edit_tile_sources_file": "tile_sources.toml の該当項目をドキュメントの"
                                "書式に合わせて直し、RadioSim を再起動してください。",
        "tile_src_id_reserved":  "source_id が予約語です（pale / photo）",
        "tile_src_display_name_duplicate": "display_name がファイル内の他の宣言と"
                                "重複しています",
        "tile_src_bad_url":      "url は https:// で始まり "
                                "{z}・{x}・{y} を含む必要があります",
        "tile_src_bad_max_zoom": "max_zoom は 1〜22 の整数で指定してください",
        "menu_about":           "バージョン情報",
        "dlg_about_msg":        "{app}\n\nバージョン: {ver}\n{copy}\n\n"
                                "RadioSim Pro 3.x の後継のアプリです。"
                                "3.x で保存したプロジェクトファイル（.rsproj）も開けます。",
        "menu_check_updates":   "更新の確認...",
        "dlg_update_title":     "更新の確認",
        "dlg_update_latest":    "お使いの版（{ver}）が最新です。",
        "dlg_update_available": "新しい版があります。\n\n"
                                "お使いの版: {cur}\n新しい版: {new}\n\n{how}\n\n"
                                "リリースのページを開きますか？",
        "update_how_installer": "リリースのページから新しいインストーラを取得して"
                                "実行してください。 いまの版と置き換わり、設定・"
                                "キャッシュ・保存結果は引き継がれます。",
        "update_how_portable":  "リリースのページから新しいポータブル版（ZIP）を取得し、別のフォルダへ"
                                "展開してください。 いまの版と並べて使えます（設定と"
                                "結果はフォルダごとに分かれます）。",
        "update_how_source":    "リポジトリからタグ {tag} を取得してください。",
        "menu_check_updates_auto": "起動時に更新を確認",
        "menu_check_updates_pre": "プレリリースも知らせる",
        "update_auto_note":     "起動時の確認（一日一回まで）による知らせです。"
                                "設定の「起動時に更新を確認」を外すと止まります。",
        "menu_diagnostics":     "診断パッケージを保存...",
        "dlg_diagnostics_title": "診断パッケージ",
        "dlg_diagnostics_intro": "含める項目を選んでから、ZIP の保存先を指定して"
                                "ください。不具合報告やサポートへの問い合わせに"
                                "添付できます。",
        "dlg_diagnostics_facts_group": "環境事実",
        "diag_item_version":     "アプリのバージョン",
        "diag_item_config":      "設定（座標・プロキシの資格情報は伏字）",
        "diag_item_recent_log":  "直近のログ（座標は伏字）",
        "diag_item_cache_stats": "DEM／タイルキャッシュの統計",
        "diag_item_environment": "実行環境（OS・DPI・プロキシ設定の有無）",
        "diag_item_paths":       "保存先のパス（ユーザー名は伏字）",
        "dlg_diagnostics_results_group": "結果ファイル（既定でチェックなし）",
        "dlg_diagnostics_results_hint": "案件の座標が含まれることがあります。"
                                "共有してよいものだけチェックしてください。",
        "dlg_diagnostics_no_results": "保存済みの結果が見つかりません。",
        "btn_save_diagnostics":  "保存...",
        "dlg_diagnostics_saved": "診断パッケージを保存しました:\n{path}",
        "fail_save_diagnostics": "診断パッケージを保存できませんでした。",
        "dlg_error":            "エラー",
        "dlg_unexpected_error": "予期しないエラー",
        # ⚠️ 本文は `fail_unexpected` / `fail_why_aborted` / `fix_retry_or_log` /
        # `fail_log_at` から `core.failure` が組む（I-100）。1 枚の型板に戻さない
        # ＝戻した瞬間に「次に何をすべきか」を書き忘れられる形になる。
        "dlg_ok":               "OK",
        "dlg_close":            "閉じる",
        "dlg_open_report":      "レポートを開く",
        "dlg_open_folder":      "保存先を開く",
        "dlg_open_summary":     "サマリを開く",
        "dlg_open_all":         "全ページを開く",
        "dlg_yes":              "はい",
        "dlg_no":               "いいえ",

        # ===== Launcher =====
        "grp_site_info":        " サイト情報 ",
        "grp_radio_settings":   " 無線設定 ",
        "grp_environment":      " 伝搬環境 ",
        "lbl_start":            "送信座標（緯度, 経度）",
        "lbl_end":              "受信座標（緯度, 経度）",
        "lbl_h_tx":             "送信アンテナ高（m）",
        "lbl_h_rx":             "受信アンテナ高（m）",
        "lbl_freq":             "周波数（MHz）",
        "lbl_p_tx":             "送信電力（dBm）",
        "lbl_gain_tx":          "送信アンテナ利得（dBi）",
        "lbl_gain_rx":          "受信アンテナ利得（dBi）",
        "lbl_sens":             "受信感度（dBm）",
        "lbl_env_type":         "環境区分",
        "lbl_rain":             "降雨強度（mm/h）",
        "lbl_diff_method":      "回折モデル",
        "diff_opt_bullington":  "Bullington",
        "diff_opt_single":      "Single",
        "lbl_coord_format":     "座標の表示形式",
        "coord_fmt_dd":         "十進度（DD）",
        "coord_fmt_dms":        "度分秒（DMS）",
        "lbl_veg_h":            "植生高（m）",
        "lbl_k_factor":         "初期ライスKファクター",
        "lbl_resolution":       "地形の解像度",
        # B-151：段階は**どの層が答えるかを選んでいない**（常に取れる中で最も細かい層が
        # 答える）ので、ラベルで層を名乗ってはいけない。段階が実際に選んでいるのは
        # **標本を置く画素の格子**なので、その画素を名乗る。数字は
        # `terrain_grid.pixel_size_m`（`LABEL_LAT_DEG`）＝日本で 3.3〜4.4m と振れるので「約」。
        "res_high":             "高 約4m 画素",
        "res_medium":           "中 約8m 画素",
        "res_low":              "低 20m 間隔",
        "res_readout":          "{n} 点  /  実効 約 {spacing} m 間隔",
        # B-150：「高」「中」は DEM 画素の縁に標本を置く＝**等間隔ではない**ので、
        # 「間隔」ではなく*画素の寸法*を出す（平均を出すと等間隔だと読める）。
        "res_readout_pixel":    "{n} 点  /  DEM 画素 {spacing} m ごと",
        "res_readout_unknown":  "点数：送受信の座標を入れてください",
        # ⚠️ **凍結バーの欄は狭い**（B-052＝バーがウィンドウ幅を決めてはいけない）ので、
        # この 2 つだけは区切りを詰める（読み取り欄の長い形は上の `res_readout*`）。
        "res_fixed_value":      "{n} 点/{spacing} m",
        "res_fixed_value_pixel": "{n} 点/画素{spacing}m",
        "tip_start":            '緯度, 経度   例: "34.54, 132.41"',
        "tip_end":              '緯度, 経度   例: "34.53, 132.41"',
        "tip_rain_rate":        "降雨強度   0〜200 mm/h",
        "tip_diff_method":      "回折モデル: Bullington（複数障害物）/ Single",
        "tip_h_tx":             "送信アンテナ高   0〜500 m",
        "tip_h_rx":             "受信アンテナ高   0〜500 m",
        "tip_freq":             "周波数   1〜100000 MHz",
        "tip_p_tx":             "送信電力   −30〜60 dBm",
        "tip_gain_tx":          "送信アンテナ利得   0〜60 dBi",
        "tip_gain_rx":          "受信アンテナ利得   0〜60 dBi",
        "tip_sens":             "受信感度   −130〜−20 dBm",
        "tip_veg_h":            "植生高   0〜100 m",
        "tip_env_type":         "環境区分は周りの様子についての利用者の仮定で、環境損失が変わります。「見通し」は開けた場所の意味で、地形で見通せるかの判定ではありません。",
        "tip_k_factor":         "ライスKファクター（見通し/散乱電力比）   0〜30",
        "tip_resolution":       "地形を刻む間隔。点数は経路の長さから決まります。",
        "status_ready":         "待機中",
        "status_prefetch":      "DEMタイル取得中…",
        "status_prefetch_pct":  "DEMタイル取得中… {pct}%",
        "status_fetching":      "地形データ取得中…",
        "status_fetching_pct":  "地形データ取得中… {pct}%",
        "status_rendering":     "グラフを準備中…",
        "btn_run":              "実行",
        "menu_file":            "ファイル",
        "menu_load_settings":   "パラメータ読込...",
        "dlg_input_error":      "入力エラー",
        "dlg_settings_ok":      "設定を読み込みました。",
        "dlg_app_settings_ok":  "アプリ設定を読み込みました。",
        "dlg_app_settings_none_title": "アプリ設定なし",
        "dlg_app_settings_none": "選択したファイルにアプリ設定（テーマ／言語／プロキシ）がありません。変更はありません。",
        "dlg_select_settings":  "settings.json を選択",
        "menu_open_project":    "プロジェクトを開く...",
        "menu_save_project":    "プロジェクトを保存...",
        "dlg_select_project":   "プロジェクトファイルを開く",
        "dlg_save_project":     "プロジェクトファイルを保存",
        "proj_filetype":        "RadioSim プロジェクト",
        "proj_saved":           "プロジェクトを保存しました:\n{path}",
        "proj_loaded":          "プロジェクトを読み込みました。\n開いているウィンドウはそのままです（上のバーの「内容を取り込む」で差し替えられます）。閉じているウィンドウは、開いたときに反映されます。",
        # 読み込んだあとに各ウィンドウの上へ出すバー（I-061）＝**押したときだけ**差し替える。
        "proj_notice":          "プロジェクトを読み込みました。このウィンドウの内容を差し替えられます。",
        "proj_notice_take":     "内容を取り込む",
        "proj_warn_confirm":    "入力に読めない値があり、次のものは保存されません。ほかは保存します。",
        "proj_warn_multihop":   "⚠️ 中継経路は読めない値があるため保存されません: {reason}",
        "proj_warn_batch_rows": "⚠️ 複数経路の {n} 行は読めない値があるため保存されません: {ids}。ほかの行は保存されます。",
        "proj_warn_batch_item": "「{id}」",
        "proj_err_not_project": "RadioSim のプロジェクトファイルではありません。",
        "proj_err_newer":       "より新しい版の RadioSim で保存されたファイルです（schema {ver} / 対応 {cur}）。RadioSim を更新してください。",
        "proj_err_broken":      "プロジェクトファイルを読めません: {reason}",
        "dlg_select_app_settings": "設定ファイルを選択（アプリ設定のみ）",
        "dlg_success":          "完了",

        # ===== Batch Builder =====
        "batch_window_title":   "複数経路",
        "batch_common_cfg":     " 共通設定 ",
        "batch_case_info":      " 案件情報 ",
        "batch_project_name":   "案件名",
        "batch_memo":           "メモ",
        "batch_exclude_spot":   "スポット測定を統計から除外",
        "col_id":               "ID",
        "col_start":            "送信座標（緯度, 経度）",
        "col_end":              "受信座標（緯度, 経度）",
        "col_h_tx":             "送信高(m)",
        "col_h_rx":             "受信高(m)",
        "col_freq":             "周波数(MHz)",
        "col_gain_tx":          "送信利得(dBi)",
        "col_gain_rx":          "受信利得(dBi)",
        "col_note":             "備考",
        "col_dist":             "水平距離(m)",
        "lbl_b_freq":           "周波数（MHz）",
        "lbl_b_gain_tx":        "送信アンテナ利得（dBi）",
        "lbl_b_gain_rx":        "受信アンテナ利得（dBi）",
        "lbl_b_sens":           "受信感度（dBm）",
        "lbl_b_veg_h":          "植生高（m）",
        "lbl_b_k_factor":       "ライスKファクター",
        "lbl_b_resolution":     "解像度",
        "lbl_b_rain":           "降雨量（mm/h）",
        "lbl_b_diff_model":     "回折モデル",
        "lbl_dem_source":       "DEM ソース",
        "btn_add_row":          "+ 行を追加",
        "btn_import_csv":       "CSVインポート",
        "btn_export_csv":       "CSVエクスポート",
        "btn_template":         "テンプレート",
        "btn_clear_all":        "全削除",
        "btn_refresh_common":   "↻ ランチャーから更新",
        "hint_common_readonly": "🔒 ランチャーの値",
        "menu_send_to_single":  "→ 個別へ送る",
        "menu_update_rf":       "⟳ RF をランチャーで更新",
        "menu_dup":             "⧉ 複製",
        "menu_del":             "× 削除",
        "batch_starting":       "開始中…",
        "batch_stage_render":   "   レポート生成中…",
        "batch_stage_summary":  "   サマリ生成中…",
        "batch_done":           "完了: {dir}",
        "batch_error_msg":      "エラーが発生しました",
        "dlg_clear_msg":        "全 {n} 行を削除しますか？",
        "dlg_import_confirm":   "既存の {n} 行を置き換えます。\n続けますか？",
        "dlg_import_success":   "{n} 経路をインポートしました。",
        "dlg_import_error":     "インポートエラー",
        "dlg_export_empty":     "エクスポートする経路がありません。",
        "dlg_export_saved":     "保存しました:\n{path}",
        "dlg_export_title":     "エクスポート",
        "dlg_export_error":     "エクスポートエラー",
        "dlg_template_saved":   "テンプレートを保存しました:\n{path}",
        "dlg_common_cfg_error": "共通設定エラー",
        "dlg_batch_complete_msg": "複数経路の実行が完了しました。\n保存先: {dir}\n\n「全ページを開く」は report_all.html（Ctrl+P で全ページ分の PDF）です。",
        "dlg_batch_error":      "複数経路 エラー",
        "select_batch_csv":     "経路 CSV を選択",

        # ===== Graph =====
        "graph_dist_axis":      "距離 [m]",
        "graph_alt_axis":       "高度 [m]",
        "graph_curve_note":     "地形は等価地球(k={k})曲率補正込み・実標高ではありません（中央ふくらみ +{bulge:.0f} m・縦倍率 約×{vexag}）",
        "legend_terrain":       "地形",
        "legend_vegetation":    "植生",
        "legend_los":           "見通し線",
        "legend_fresnel":       "第1フレネルゾーン",
        "slider_htx":           "送信アンテナ高 [m]",
        "slider_hrx":           "受信アンテナ高 [m]",
        "slider_rain":          "降雨量 [mm/h]",
        "btn_save_pkg":         "保存",
        "dlg_not_ready_title":  "未実行",
        "dlg_not_ready_msg":    "シミュレーション未実行です。\n先にシミュレーションを実行してください。",
        "dlg_saved_title":      "保存完了",
        "dlg_saved_msg":        "保存しました:\n{dir}\n\nreport.html を開きますか？",
        "dlg_save_error":       "保存エラー",
        "panel_link_budget":    "リンクバジェット",
        "panel_environment":    "伝搬環境",
        "pl_eirp":              "EIRP",
        "pl_fspl":              "FSPL",
        "pl_diff_loss":         "回折損失",
        "pl_veg_loss":          "植生損失",
        "pl_env_loss":          "環境損失",
        "pl_rain_loss":         "降雨損失",
        "pl_gas_loss":          "大気損失",
        "pl_total_loss":        "総損失",
        "pl_rx_ant_g":          "受信利得",
        "pl_rx_level":          "受信レベル",
        "pl_threshold":         "受信感度",
        "pl_act_margin":        "マージン",
        "tip_pl_eirp":          "EIRP は送信電力に送信アンテナ利得を足した値です。",
        "tip_pl_fspl":          "FSPL は自由空間での損失で、距離と周波数だけで決まります。",
        "tip_pl_margin":        "マージンは受信レベルから受信感度を引いた値です。0 dB 以上で OK です。",
        "pl_status":            "判定",
        "pl_env_type":          "環境区分",
        "pl_diff_model":        "回折モデル",
        "pl_f1_obs":            "F1遮蔽率",
        "pl_f1_depth":          "F1侵入深さ",
        "pl_slant_dist":        "斜距離",
        "pl_horiz_dist":        "水平距離",
        "pl_aim_tx":            "TX指向 (AZ/EL)",
        "pl_aim_rx":            "RX指向 (AZ/EL)",
        "tip_aim":              "方位角は真北から時計回り、仰角は水平から上が正です。最初に向ける値なので、"
                                "最後は現場で受信レベルが最大になる方向に合わせます。"
                                "磁石のコンパスは、日本では真北から西へ約 7〜9° ずれます。",
        "tip_f1":               "遮蔽率は 100% で止まります。障害物が第 1 フレネルゾーンを突き抜けた深さは、"
                                "侵入深さ（F1 半径の倍数）で読みます。",

        # ===== Env types =====
        "env_urban":            "市街地",
        "env_suburban":         "郊外",
        "env_rural":            "農村",
        "env_los":              "見通し",
        "env_unspecified":      "未指定",

        # ===== HTML per-path report =====
        "html_single_mode":     "個別シミュレーション",
        "html_map_unavailable": "地図は取得できませんでした（タイル未取得）。",

        # ===== 条件探索（A-1 比較 / A-2 スイープ） =====
        "scn_window_title":     "条件探索",
        "scn_mode":             "条件探索",
        "scn_tab_compare":      "比較（ベース＋条件）",
        "scn_tab_sweep":        "スイープ（1 軸 N 点）",
        "scn_fixed_group":      " 経路 ",
        "scn_tx_coord":         "送信座標",
        "scn_rx_coord":         "受信座標",
        "scn_base":             "ベース",
        "scn_cond_n":           "条件 {n}",
        "scn_add_cond":         "＋ 条件を追加",
        "scn_del_cond":         "− 条件を削除",
        "scn_result":           "結果",
        "scn_col_label":        "条件 / 値",
        "scn_saved_msg":        "保存しました:\n{dir}",
        "scn_axis":             "軸",
        "scn_from":             "開始",
        "scn_to":               "終了",
        "scn_step":             "刻み",
        "scn_points":           "点数",
        "scn_delta":            "±",
        "scn_range_how":        "範囲の指定:",
        "scn_range_from_to":    "開始 / 終了",
        "scn_range_delta":      "ベース ±",
        "scn_phase_fetch":      "地形データ取得中...",
        "scn_phase_calc":       "条件を計算中...",
        "scn_phase_render":     "レポート生成中...",
        "scn_err_points":       "点数は 2〜{max} で指定してください。",
        "scn_err_range":        "開始と終了は別の値にしてください。",
        "scn_err_step":         "刻みは 0 以外の値にしてください。",
        "scn_err_no_result":    "先に実行してください。",
        "scn_err_override":     "上書きできない項目です: {keys}",
        "scn_err_axis":         "スイープできない軸です: {axis}",
        "scn_err_value":        "{label}: {reason}（値: {value}）",
        "scn_axis_freq_mhz":    "周波数",
        "scn_axis_p_tx":        "送信電力",
        "scn_axis_gain_tx":     "送信アンテナ利得",
        "scn_axis_gain_rx":     "受信アンテナ利得",
        "scn_axis_sens":        "受信感度",
        "scn_axis_h_tx":        "送信アンテナ高",
        "scn_axis_h_rx":        "受信アンテナ高",
        "scn_axis_veg_h":       "植生高",
        "scn_axis_k_factor":    "ライスKファクター",
        "scn_axis_rain_rate":   "降雨強度",
        "scn_axis_env_type":    "環境区分",
        "scn_axis_diff_method": "回折モデル",

        # ===== HTML summary report =====
        "html_col_gain_tx":     "送信利得 (dBi)",
        "html_col_gain_rx":     "受信利得 (dBi)",
        "html_col_h_tx":        "送信高 (m)",
        "html_col_h_rx":        "受信高 (m)",
        "html_col_diff":        "回折 (dB)",
        "html_col_veg":         "植生 (dB)",
        "html_col_env":         "環境 (dB)",
        "html_col_rain":        "降雨 (dB)",
        "html_col_gas":         "大気 (dB)",
        "html_col_slant":       "斜距離 (m)",
        "html_col_note":        "備考",

        # ===== 結果の取扱に関する補足（3.0a1） =====
        "html_handling_title":  "結果の取扱に関する補足（机上のスクリーニング推定）",
        "html_scope_dem_surface":
            "標高：地表面モデル（建物・樹木を含まない）",
        "html_scope_veg_uniform":
            "植生高：入力した一律の値を経路全体に適用",
        "html_scope_veg_end_clear":
            "両端から {m} m 以内の植生：回折の障害物に入れず、植生減衰だけで計上"
            "（アンテナの周りの開けた幅としての経験則）",
        "html_scope_env_empirical":
            "環境損失：選んだ区分の経験値",
        "html_scope_ground_reflection":
            "地面反射（2 波干渉）：考慮なし",
        "html_scope_reflection_off_plane":
            "地面反射の幅：この地形では見積もれない（反射点の地面が、両端の地面を結ぶ直線から"
            "低いほうのアンテナ高以上外れる）ため、判定で振っていない",
        "html_scope_gain_off_boresight":
            "アンテナ利得：入力した利得を正面の値のまま使用（相手を見る仰角が上下とも {deg}° 以上で利得が"
            " {dbi} dBi 以上の端では、その方向の利得が下がりうるため、受信電力を高めに見積もりうる）",
        "html_scope_earth_k_fixed":
            "地球曲率：標準大気 K = {k} 固定（サブリフラクション・ダクトは対象外）",
        "html_scope_diff_bullington":
            "回折：Bullington 等価ナイフエッジ（ITU-R P.526 §4.5.1）。"
            "尾根どうしが離れているほど小さめに出て、球面回折の項は含まない",
        "html_scope_rain_zeroed":
            "降雨減衰：{lo} GHz 未満は範囲外のため 0 dB",
        "html_scope_rain_extrapolated":
            "降雨減衰：外挿（係数表は {hi} GHz まで）",
        "html_scope_gas_zeroed":
            "大気減衰：{lo} GHz 未満は範囲外のため 0 dB",
        "html_scope_gas_extrapolated":
            "大気減衰：有効範囲（{lo}〜{hi} GHz）の外",
        "html_scope_veg_extrapolated":
            "植生減衰の係数：{lo}〜{hi} GHz の定義域外を外挿",
        "html_scope_veg_discontinuous":
            "植生減衰の係数：{hi} GHz 以上は別の式に切り替わり、境目で値が跳ぶ（未検証）",
        "html_scope_diff_veg_serial":
            "遮蔽区間：回折損と植生減衰を重ねて計上するため、"
            "合計は大きめ（安全側）に出る。合成方法自体は未検証",
        "html_scope_resolution_high":
            "地形の解像度は「高」（経路が通る 5m 層 DEM 画素に合わせて標本を置いて計算・"
            "1 画素は日本で {px_lo}〜{px_hi} m）。段階を粗くすると回折損は小さく出るため、"
            "「低」（{m} m 間隔）との実測差は 3.x の方式で最大 +407%",
        "html_scope_resolution_medium":
            "地形の解像度は「中」（経路が通る 10m 層 DEM 画素に合わせて標本を置いて計算・"
            "1 画素は日本で {px_lo}〜{px_hi} m）。段階を粗くすると回折損は小さく出るため、"
            "「低」（{m} m 間隔）との実測差は 3.x の方式で最大 +407%",
        "html_scope_resolution_low":
            "地形の解像度は「低」（{m} m 間隔で画素を飛ばして計算）。段階を細かくすると"
            "回折損が増えるため、「高」との実測差は 3.x の方式で最大 +407%",
        "html_calib_profile":   "較正プロファイル",
        "html_calib_none":      "未適用（実測による補正なし）",
        "html_verdict_scope":
            "判定：OK・NG は、評価した前提（植生高 ±{pct}%・環境区分 ±1 段・回折モデル・"
            "回折損と植生減衰の合算・地面反射・DEM の無効画素の埋め直し）のどの組み合わせでも"
            "同じ側に出た判定。REVIEW はその中で裏返る（現地確認）。地形の解像度と DEM 標高の"
            "誤差は振っていない",
        "html_verdict_flipped":   "この REVIEW を裏返す前提：{list}",
        "html_verdict_flipped_n": "REVIEW の行（{n} 件）を裏返す前提：{list}",
        "html_verdict_axis_veg_h":             "植生高",
        "html_verdict_axis_env_type":          "環境区分",
        "html_verdict_axis_diff_method":       "回折モデル",
        "html_verdict_axis_diff_veg_compose":  "回折損と植生減衰の合算",
        "html_verdict_axis_ground_reflection": "地面反射",
        "html_verdict_axis_dem_invalid_pixel": "DEM の無効画素",
        "html_verdict_no_tile":
            "DEM のタイルが無い標本（海上・日本域外）{n} 点は標高 0 m として計算した",
        "html_verdict_invalid_pixel":
            "DEM の無効画素の標本 {n} 点は標高 0 m として計算した",

        # ===== 実測残差の層別表（3.4 ステージ6） =====

        # 標高データの出典（B-134／B-216）
        "html_elev_source_prefix": "標高データの出典",
        "html_calc_profile":    "計算プロファイル",
        "html_input_hash":      "入力設定のハッシュ",
        "html_terrain_hash":    "地形のハッシュ",
        "html_hash_combined":   "{value}（{n} 件をまとめた値）",
        "html_elev_source_mixed":  "複数（経路ごとに異なる）",
        "html_elev_source_gsi_dem": "国土地理院 DEM",

        # ===== Tile Manager =====
        "map_window_title":     "地図",
        "map_mode_label":       "モード:",
        "map_mode_cache":       "キャッシュ管理",
        "map_mode_coords":      "座標入力",
        "map_mode_append":      "複数経路へ連続追加",
        "map_coords_hint_tx":   "座標入力: 地図をクリックして TX（送信点）を指定します。",
        "map_coords_hint_rx":   "座標入力: 地図をクリックして RX（受信点）を指定します。",
        "map_append_hint_tx":   "連続追加: 地図をクリックして TX（送信点）を指定します（RX 指定で1行追加）。",
        "map_append_hint_rx":   "連続追加: 地図をクリックして RX（受信点）を指定すると、複数経路に 1 行追加されます。",
        "map_append_added":     "行を追加しました: {pid}",
        "map_marker_tx":        "TX",
        "map_marker_rx":        "RX",
        # 選んでから置き直す（I-098）。**「選択中」は状態**なので、置く先が無い
        # ときのヒントと、選んだ直後の告知と、動かした結果を別のキーで持つ。
        "map_pair_set":         "座標入力: TX と RX は指定済みです。",
        # 右クリックメニュー（B-111）＝**マーカーが画面の外にあっても置き直せる**口。
        "map_menu_place_tx":    "ここに TX を置く",
        "map_menu_place_rx":    "ここに RX を置く",
        "map_selected":         "{label} を選択中: 次に地図をクリックするとそこへ移します（Esc で取り消し）。",
        "map_moved":            "{label} を移動しました（{dist}）。",
        "map_move_below_mesh":  "移動量が地形メッシュ（{mesh} m）より小さいため、計算結果は変わらないことがあります。",
        "map_select_stale":     "選んでいた点が見当たりません（ウィンドウ側が変わりました）。選び直してください。",
        "map_label_path_point": "経路 {pid} の {role}",
        "map_label_waypoint":   "地点 {name}",
        "map_move_affordance":  "マーカーを選ぶと次のクリックで移せます。",
        "map_place_affordance": "右クリックでその場所へ置き直せます。",
        "tm_hint":              "Ctrl＋ドラッグ:DL ／ Ctrl+Alt＋ドラッグ:強制再取得 ／ Shift＋Ctrl＋ドラッグ:削除 ／ ドラッグ:地図移動",
        "tm_cache_source_label":"対象 DEM ソース",
        "tm_dl_title":          "ダウンロード",
        "tm_dl_confirm":        "対象 {n} エリアの DEM をダウンロードしますか？",
        "tm_dl_force_title":    "強制再取得",
        "tm_dl_force_confirm":  "対象 {n} エリアの DEM を強制再取得しますか？（キャッシュ無視）",
        "tm_dl_size_hint":      "目安: 約 {mb} MB（精度により変動）",
        "tm_downloading":       "ダウンロード中…",
        "tm_dl_progress":       "ダウンロード中… {done}/{total} ({pct}%)",
        "tm_dl_done":           "完了: 5m航空 {dl5a}, 5m写真 {dl5b}, 10m {dl_dem} DL  /  スキップ {skipped}, 失敗 {failed}",
        "tm_dl_done_generic":   "完了: {downloaded} 枚 DL  /  スキップ {skipped}, 失敗 {failed}",
        "tm_delete_title":      "範囲削除",
        "tm_delete_confirm":    "対象 {n} エリアのキャッシュを削除しますか？この操作は元に戻せません。",
        "tm_delete_done":       "{deleted}枚削除しました。",
        "tm_delete_all_title":  "全キャッシュ削除",
        "tm_delete_all_confirm":"標高(DEM)タイルとレポート地図タイルの両方を含む、全キャッシュタイルを削除しますか？この操作は元に戻せません。",
        "tm_delete_all_done":   "全キャッシュを削除しました: {deleted}枚",
        "tm_delete_all_basemap":"レポート地図タイル（背景地図）",
        "tm_stats":             "キャッシュ総量: {count}枚 / {mb} MB",
        "tm_stats_source":      "{name}: {count}枚 / {mb} MB",
        "tm_cache_size_suffix": "（{mb} MB）",
        "tm_attr_pale":         "出典: 地理院タイル（淡色地図）",
        "tm_attr_photo":        "出典: 地理院タイル（航空写真）",
        "map_layer_label":      "背景",
        "map_layer_pale":       "淡色地図",
        "map_layer_photo":      "航空写真",

        # ===== 失敗メッセージの型（I-100） =====
        # 段落 1 = 何が起きた（＋なぜ止めた）／段落 2 = 次に何をすべきか／
        # 段落 3 = 詳細。組み立ては `core/failure.py`。
        "fail_detail_label":    "詳細:",
        # 次の一手＝閉じた語彙（`core.failure.FIX_KEYS`）。
        "fix_check_input":      "指摘された値を直して、もう一度実行してください。",
        "fix_file_write":       "保存先のフォルダに書き込めるか、同じ名前のファイルが"
                                "他のアプリで開かれていないかを確認して、保存し直して"
                                "ください（別の場所を選ぶこともできます）。",
        "fix_file_read":        "開こうとしたファイルが目的のものか、壊れていないかを"
                                "確認して、別のファイルで試してください。",
        "fix_retry_or_log":     "同じ操作をもう一度試してください。それでも起きる場合は、"
                                "ログファイルを添えて報告してください。",
        "fix_edit_lang_file":   "言語ファイルの該当キーを英語の表に合わせて直し、"
                                "アプリを開き直してください。",
        "fix_network":          "ネットワーク接続を確認してください。社内ネットワークなどで"
                                "プロキシが必要な場合は、設定 > プロキシ設定 で指定してください。",
        "fix_retry_later":      "しばらく（長くて一時間ほど）待ってから、もう一度試してください。",
        # 何が起きた（操作ごとに 1 つ）
        "fail_unexpected":      "予期しないエラーが起きました。",
        "fail_why_aborted":     "処理は中断しました。",
        "fail_log_at":          "詳しい内容は次の場所に書き出しました: {log}",
        "fail_import_csv":      "CSV を取り込めませんでした。",
        "fail_export_csv":      "CSV を書き出せませんでした。",
        "fail_save_template":   "テンプレートを保存できませんでした。",
        "fail_save_graph":      "断面図を保存できませんでした。",
        "fail_save_project":    "プロジェクトファイルを保存できませんでした。",
        "fail_load_project":    "プロジェクトファイルを開けませんでした。",
        "fail_save_settings":   "設定を保存できませんでした。",
        "fail_load_settings":   "アプリ設定を読み込めませんでした。",
        "fail_refresh_common":  "ランチャーの値を取り込めませんでした。",
        "fail_run_single":      "実行を最後まで完了できませんでした。",
        "fail_run_batch":       "複数経路の実行を最後まで完了できませんでした。",
        "fail_run_multihop":    "中継経路の実行を最後まで完了できませんでした。",
        "fail_run_scenario":    "条件探索の実行を最後まで完了できませんでした。",
        "fail_why_stopped":     "ファイルには何も書かれていません。",
        "fail_update_check":    "更新を確認できませんでした。",
        "fail_why_rate_limited": "このネットワークから GitHub へ問い合わせられる"
                                "回数の上限に達しています。",

        # ===== Terrain fetch =====
        # 3 つに割って `failure.message` で組む（英語側の注記を参照）。
        "fail_dem_unreachable": "地形データ（DEM）を取得できませんでした。",
        "fail_why_flat_terrain": "標高 0m の平坦な地形を結果として出さないよう、"
                                "実行を中止しました。",

        # ===== Multi-hop (relay) =====
        "mh_window_title":      "中継経路",
        "mh_role_tx":           "(送信)",
        "mh_role_rx":           "(受信)",
        "mh_role_relay":        "(中継)",
        "mh_route_id":          "経路 ID",
        "mh_waypoints":         " 地点 ",
        "mh_hops_group":        " 区間ごとの設定 ",
        "mh_result":            " 結果 ",
        "mh_col_name":          "名前",
        "mh_col_coord":         "座標（緯度, 経度）",
        "mh_col_height":        "アンテナ高(m)",
        "mh_col_section":       "区間",
        "mh_add_point":         "＋ 地点を追加",
        "mh_del_point":         "− 中継点を削除",
        "mh_from_map":          "地図から選択",
        "mh_hint_order":        "この順に経路をたどります（先頭が送信点・末尾が受信点）。",
        "mh_hint_inherit":      "空欄は共通設定を引き継ぎます。",
        "mh_running":           "区間 {i} / {n} を計算中…",
        "mh_summary":           "全体判定: {status}   {label}: {margin} dB   （{worst}）",
        "mh_err_coord":         "地点 {no}（{name}）: 座標は「緯度, 経度」、アンテナ高は数値で入力してください。",
        "mh_err_no_map":        "このウィンドウからは地図を開けません。",
        "map_mode_waypoints":   "中継点を追加",
        "map_status_waypoint":  "中継点の追加: 地図をクリックすると経路に地点を足します。",
        "mh_err_too_few":       "中継経路には地点が 2 つ以上必要です（送信点と受信点）。",
        "mh_err_too_many":      "区間が多すぎます（最大 {max}）。",
        "mh_err_rf_count":      "無線設定の数が区間数と合っていません（区間 {hops} / 設定 {rf}）。",
        "mh_err_id_too_long":   "経路 ID「{pid}」が長すぎます（最大 {max} 文字・現在 {n} 文字）。",
        "mh_err_bad_height":    "「{name}」: アンテナ高が数値ではありません。",
        "mh_err_height_range":  "「{name}」: アンテナ高 {val} が範囲外です（0〜500 m）。",

        # ===== Validation (config) =====
        "err_freq":             "周波数は 1〜100000 MHz の範囲で入力してください",
        "err_p_tx":             "送信電力は −30〜60 dBm の範囲で入力してください",
        "err_gain_tx":          "送信アンテナ利得は 0〜60 dBi の範囲で入力してください",
        "err_gain_rx":          "受信アンテナ利得は 0〜60 dBi の範囲で入力してください",
        "err_sens":             "受信感度は −130〜−20 dBm の範囲で入力してください",
        "err_h_tx":             "送信アンテナ高は 0〜500 m の範囲で入力してください",
        "err_h_rx":             "受信アンテナ高は 0〜500 m の範囲で入力してください",
        "err_veg_h":            "植生高は 0〜100 m の範囲で入力してください",
        "err_k_factor":         "ライスKファクターは 0〜30 の範囲で入力してください",
        "err_resolution":       "地形の解像度は次のいずれかにしてください",
        "err_rain_rate":        "降雨強度は 0〜200 mm/h の範囲で入力してください",
        "err_coord_format":     '"緯度, 経度" の形式で入力してください',
        "err_coord_invalid":    "座標に無効な数値が含まれています",
        "err_lat_range":        "緯度は −85.05〜85.05 の範囲で入力してください（Web Mercator 限界値）",
        "err_lon_range":        "経度は −180〜180 の範囲で入力してください",
        "err_coord_identical":  "送信座標と受信座標が同一です。異なる座標を指定してください。",
        "err_numeric":          "数値を入力してください",
        "err_not_finite":       "有限の数値を入力してください（NaN / Inf は使えません）",
        "err_env_type":         "env_type は次のいずれかです",
        "err_diff_method":      "diff_method は次のいずれかです",
        "err_label_start":      "送信点",
        "err_label_end":        "受信点",
        # 新しい画面（webui・4.0 ステージ8）
        "webui_computing":      "判定を更新しています…",
        "webui_input":          "入力待ち",
        "webui_distance":       "距離",
        "webui_aim":            "アンテナの指向",
        "webui_no_terrain":     "地形なし",
        "webui_error":          "計算できませんでした",
        "webui_link_word":      "不明",
        "webui_link_down":      "画面と計算の処理がつながっていません。",
        "webui_link_stale":     "表と断面図は前の結果です。戻らなければアプリを起動し直してください。",
        "webui_link_unsent":    "入力が計算の処理へ届いていません。2 秒ごとに送り直しています。",
        "webui_link_rejected":  "入力を受け付けませんでした: {why}",
        "webui_save_unsent":    "入力が計算の処理へ届いていないため、保存しませんでした。届いてからもう一度保存してください。",
        "webui_profile_later":  "ここに地形の断面図が出ます。",
        "webui_no_edge":        "Microsoft Edge が見つかりません。新しい画面は Edge で開きます。",
        "webui_update_available": "新しい版があります（お使いの版: {cur}・新しい版: {new}）。\n"
                                  "{how}\nリリースのページ: {url}\n{note}",
        "webui_grp_advanced":   "詳細",
        "webui_hint_start":     "例: 34.54, 132.41",
        "webui_hint_end":       "例: 34.53, 132.41",
        "webui_row_range":      "{label}：既定の前提のマージン {base} dB・前提を振った幅 {worst}〜{best} dB",
        "webui_calc_profile":   "計算プロファイル：{id}",
        "webui_calc_profile_v1": "計算プロファイル：v1（3.9.x の方式。既定の前提のマージンだけで"
                                 " OK / NG を決め、前提は振らない）",
        "webui_calc_profile_v2": "計算プロファイル：v2（Link 1.0 の方式。両端の近くの植生・平らでない地面の"
                                 "地面反射・DEM 標高の感度の Link 1.1 の直しを含まない）",
        "webui_scope_summary":  "この結果の前提と適用範囲（{n} 件）",
        "webui_sheet_progress": "{done} / {total} 件",
        "webui_pick_row":       "行を選ぶと、その経路の断面図が出ます。",
        "webui_auto_calc":      "入力すると自動で計算します（実行ボタンはありません）。",
        "webui_col_verdict":    "判定",
        "webui_common_settings": "共通設定",
        "webui_results":        "結果（選択中の行）",
        "webui_band_all_batch": "全経路の集計",
        "webui_band_all_scenario": "全条件の集計",
        "webui_band_all_multihop": "全区間の集計",
        "webui_profile_selected": "選択中：{name}",
        # 条件探索の右下のグラフ（I-280）＝振った値とマージン・固定した前提を名乗る（I-283 の 🔑）
        "webui_fig_pick":       "右下に出す図",
        "webui_fig_chart":      "グラフ",
        "webui_fig_profile":    "断面図",
        "webui_chart_band":     "前提の幅（最悪〜最良）",
        "webui_chart_wait":     "計算が終わると、振った値とマージンのグラフが出ます。",
        "webui_chart_alt_sweep": "{axis} を振ったときのマージンのグラフ（{n} 点）。折れ線がマージン、帯が前提の幅、"
                                 "0 dB の線が合否の境です。数値は左の表にあります。",
        "webui_chart_alt_compare": "条件ごとのマージンのグラフ（{n} 件）。棒がマージン、ひげが前提の幅です。"
                                   "数値は左の表にあります。",
        "webui_chart_note_sweep": "振ったのは「{axis}」の 1 軸だけで、ほかの入力はベースの行のままです。帯が 0 dB "
                                  "をまたぐ点は REVIEW です。折れ線が 0 dB の片側にあっても、前提によって判定が"
                                  "裏返ることがあります。",
        "webui_chart_note_compare": "各条件がベースと違うのは、その行で変えた欄だけです。ひげが 0 dB をまたぐ条件は "
                                    "REVIEW です。棒が 0 dB の片側にあっても、前提によって判定が裏返ることがあります。",
        # REVIEW の行の前提の内訳（I-283）＝判定が回した組み合わせと、条件探索で確かめる口
        "webui_fig_cases":      "前提の内訳",
        "webui_cases_moved":    "変えた前提",
        "webui_cases_base":     "基準（どの前提も変えない）",
        "webui_cases_summary":  "判定が回した前提の組み合わせ {n} 通りです。判定が裏返る組を上に並べています。"
                                "振っていない前提（地形の解像度・DEM 標高の誤差など）はこの表に入りません。",
        "webui_cases_wait":     "REVIEW の行を選ぶと、その判定が回した前提の組み合わせが出ます。",
        "webui_cases_fixed":    "入力では動かせない前提：{list}。条件探索では確かめられません。",
        "webui_cases_send_sweep": "植生高を条件探索の掃引で確かめる",
        "webui_cases_send_compare": "{list}を条件探索の比較で確かめる",
        "webui_cases_sent":     "{name} を条件探索のベースにしました（{what}）。ほかの前提はベースのまま"
                                "固定しています。ここで裏返らなくても、{name} の REVIEW が消えたことにはなりません。{rest}",
        "webui_case_compose_max": "回折損と植生減衰の大きいほうだけ",
        "webui_case_refilled":  "DEM の無効画素を前後から埋め直し",
        # 画面の大きさ・キーボード・読み上げ（I-260）
        "webui_split_lower":    "地図と表の仕切り（つかんで動かすか、矢印キーで動かします）",
        "webui_split_sheet":    "表と断面図の仕切り（つかんで動かすか、矢印キーで動かします）",
        "webui_cell_label":     "{row}・{col}",
        "webui_profile_alt":    "{name} の断面図（{word}・{km} km）。地形・植生・見通し線・第 1 フレネル"
                                "ゾーンを描いた図です。数値は左の「{budget}」と「{distance}」の表にあります。",
        "webui_save_csv":       "結果の CSV を保存",
        "webui_save_kml":       "KML を保存",
        "webui_no_kml":         "KML は複数経路の面だけで保存できます。",
        "webui_save_path_kml":  "選んだ行の KML を保存",
        "webui_no_path_kml":    "計算できた行を選んでから、その行の KML を保存してください。",
        "webui_save_map_png":   "地図の画像を保存",
        "webui_save_profile_png": "断面図の画像を保存",
        "webui_no_profile":     "保存する断面図がまだありません。作業面では先に行を選んでください。",
        "webui_no_result":      "結果がまだそろっていません。計算が終わってから保存してください。",
        "webui_export_busy":    "ファイルを作っています。しばらくお待ちください。",
        "webui_export_not_here": "このファイルはこの作業面からは保存できません。",
        "webui_export_failed":  "ファイルを作れませんでした: {error}",
        "webui_file_saved":     "保存しました: {path}",
        # Windows の保存・開く画面（B-424）
        "webui_file_busy":      "ファイルを選ぶ画面がもう 1 つ開いています。閉じてから、もう一度押してください。",
        "webui_file_dialog_failed": "ファイルを選ぶ画面を出せませんでした: {error}",
        "webui_file_write_failed": "ファイルを書けませんでした: {error}",
        "webui_file_read_failed": "ファイルを読めませんでした: {error}",
        "webui_menu":           "メニュー",
        "webui_menu_settings":  "設定...",
        # 「地図のキャッシュ」の枠（I-267）
        "webui_menu_map_cache": "地図のキャッシュ...",
        "webui_cache_title":    "地図のキャッシュ",
        "webui_cache_hint":     "地図を動かして拡大・縮小し、範囲を決めます。ボタンは地図にいま見えている範囲に効きます。",
        "webui_cache_overlay":  "取得済みの範囲を地図に重ねる",
        "webui_cache_lv_5a":    "5 m（レーザ）",
        "webui_cache_lv_5b":    "5 m（写真測量）",
        "webui_cache_lv_dem":   "10 m",
        "webui_cache_fetch":    "見えている範囲を取得",
        "webui_cache_refetch":  "取り直す",
        "webui_cache_delete":   "見えている範囲を削除",
        "webui_cache_cancel":   "取り消す",
        "webui_cache_visible":  "見えている範囲: {n} エリア（取得済み {cached}）",
        "webui_cache_too_wide": "見えている範囲で取得するのは {n} エリアです。1 回に取得できるのは {max} エリアまでです。地図を拡大してから、もう一度押してください。",
        "webui_cache_all_cached": "見えている範囲は、すべて取得済みです。",
        "webui_cache_nothing_to_delete": "見えている範囲に、取得済みのものはありません。",
        "webui_cache_busy":     "取得の最中です。終わるのを待つか、取り消してから押してください。",
        "webui_cache_cancelled": "取り消しました: {done}/{total} 枚まで進んでいました。",
        "webui_cache_cancelling": "取り消しています…",
        "webui_cache_failed":   "取得が止まりました: {error}",
        "webui_map_new_row":    "ここを TX に行を追加",
        "webui_map_point_limit": "地点は {n} 個までです。地図から足す前に、中継点を削除してください。",
        "webui_del_target":     "{label}（{name}）",
        "webui_to_scenario":    "条件探索で調べる",
        "webui_to_scenario_done": "{name} の送信点・受信点・空中線高を条件探索のベースへ写しました。{rest}",
        "webui_to_scenario_rest": "この行だけの{cols}はベースに入らず、共通設定のままです。",
        "webui_feeder_loss":    "給電線損",
        "webui_list_sep":       "・",
        # 長い処理の終わりの知らせ（I-236）＝裏にいるときだけ
        "webui_notify_done":    "長い処理が終わったら通知する",
        # ペインの表示（I-281）＝☰ の「表示」の入り切り
        "webui_pane_inputs":    "左の列（入力と結果）を表示",
        "webui_pane_map":       "地図を表示",
        "webui_pane_sheet":     "表を表示",
        "webui_pane_figure":    "右下の図を表示",
        "webui_pane_need_one":  "地図と表の両方は隠せません。",
        "webui_title_done":     "✓ 完了",
        "webui_title_failed":   "⚠ 停止",
        "webui_notify_sheet_done": "計算が終わりました。",
        "webui_notify_sheet_failed": "計算が止まりました。",
        "webui_notify_cache_done": "地図のキャッシュの取得が終わりました。",
        "webui_notify_cache_failed": "地図のキャッシュの取得が止まりました。",

        # ===== Validation (batch) =====
        "verr_empty":           "経路リストが空です。",
        "verr_duplicate_id":    "ID が重複しています: '{pid}'",
        "verr_invalid_id":      "[{pid}] ID に使用できるのは英数字・'_'・'-' のみです",
        "verr_id_too_long":     "[{pid}] ID が長すぎます（最大 {max} 文字）: {n} 文字",
        "verr_note_too_long":   "[{pid}] 備考が長すぎます（最大 {max} 文字）: {n} 文字",
        "verr_invalid_coord":   "[{pid}] 座標またはアンテナ高に無効な値があります。",
        "verr_tx_lat":          "[{pid}] TX緯度が範囲外: {val}",
        "verr_tx_lon":          "[{pid}] TX経度が範囲外: {val}",
        "verr_rx_lat":          "[{pid}] RX緯度が範囲外: {val}",
        "verr_rx_lon":          "[{pid}] RX経度が範囲外: {val}",
        "verr_identical":       "[{pid}] TX と RX の座標が同一です。",
        "verr_h_tx":            "[{pid}] h_tx が範囲外 (0〜500): {val}",
        "verr_h_rx":            "[{pid}] h_rx が範囲外 (0〜500): {val}",
        "verr_freq":            "[{pid}] 周波数が範囲外 (1〜100000): {val}",
        "verr_gain_tx":         "[{pid}] 送信利得が範囲外 (0〜60): {val}",
        "verr_gain_rx":         "[{pid}] 受信利得が範囲外 (0〜60): {val}",
        #: 切り詰めたことを黙らない（I-100＝型の「詳細はどこ」）。
        "verr_more":            "…ほか {n} 件あります。",

        # ===== 入力の検証（CSV 取り込み） =====
        # ⚠️ 画面へ出る字なので i18n を通す（I-100 で英語直書きから移した）。
        "berr_no_header":       "CSV に見出し行がありません。",
        "berr_missing_cols":    "必須の列がありません: {cols}",
        "berr_no_rows":         "CSV にデータ行がありません。",
        "berr_id_empty":        "{line} 行目: 'id' が空です。",
        "berr_coord_format":    "{line} 行目: '{key}' は「緯度, 経度」の形式で書いてください。",
        "berr_coord_invalid":   "{line} 行目: '{key}' に無効な数値があります: '{val}'",
        "berr_not_number":      "{line} 行目: '{key}' が数値ではありません: '{val}'",
    },
}

_lang = "en"

def set_lang(lang: str) -> None:
    global _lang
    if lang in _STRINGS:
        _lang = lang

def available_languages() -> list:
    """`set_lang()` が受ける言語コード＝同梱の 2 つ ＋ 読み込めた外部訳。

    **`set_lang` と同じ表（`_STRINGS`）から答える**のが肝（2026-08-14・B-086）。
    呼ぶ側が `("en", "ja")` と書くと、外部の訳を足しても**そこだけ古いまま黙って
    残る**＝実際に `launcher_menu._on_load_app_settings` がそうなっていて、
    `lang: "fr"` を書いた設定を読み戻しても言語だけ捨てられていた。
    ⇒ **「選べるか」を判定する口をここ 1 つにする。**

    ⚠️ 表示名が要るのは言語メニューだけなので、そちらは `external_languages()`
    （コードと表示名の対）を使う。ここが返すのは**コードだけ**。
    """
    return list(_STRINGS)

def current_lang() -> str:
    """いま使っている言語コード。

    文字列だけでなく**書体の選択にも効く**（日本語は日本語グリフを持つ書体で
    ないと、Windows のフォントリンクで漢字だけ別書体に落ちる＝B-026）。
    """
    return _lang

def t(key: str) -> str:
    """現在の言語でキーに対応する文字列を返す。未定義の場合は英語フォールバック。"""
    return _STRINGS.get(_lang, _STRINGS["en"]).get(key, _STRINGS["en"].get(key, key))

# ============================================================
# 外部の言語ファイル（利用者が足す訳）
# ============================================================
#: 言語メニューに出す表示名。⚠️ **その言語自身の字で書く**（`Français`）＝選ぶ人は
#: いま読めない言語の画面に居るので、英語名では自分の言語を見つけられない。
_EXTERNAL_NAME_KEY = "_name"
#: **開かないキー**＝成果物（HTML レポート・KML）の語。出力契約なので画面の都合で
#: 動かさない（数は 3.x の実測＝`html_*` 70 + `pl_*` 18。帳票だけの鍵は Link 1.0
#: ステージ11b で Pro へ移した）。
#: ⚠️ **`env_` と `scn_axis_` は動的に組まれる**（`t(f"env_{result.env_type}")` /
#: `t(f"scn_axis_{axis}")`）＝**キーの名前がコードのどこにも書かれていない**ので、
#: 1 つずつ数える形では必ず落ちる。⇒ 族ごと締め出す（2026-08-16・B-101 の 2 巡目）。
#: ⚠️ **環境区分の語は画面にも出る**（ランチャーの選択欄）。それでも締め出す側に
#: 置くのは、同じ語がレポートと断面図に焼き込まれるから＝**成果物が勝つ**。
_ARTIFACT_PREFIXES = ("html_", "pl_", "env_", "scn_axis_")

#: 🔴 **接頭辞では表せない成果物の語**（B-101）。**名前の形と「どこに出るか」は
#: 一致していなかった**＝実測で `report/` の成果物モジュールが使う 70 キーのうち
#: 19 キーが `html_` / `pl_` の外にあり、外部訳で上書きできてしまっていた。
#:
#: ⚠️ **この集合は手で書いた一覧なので、必ず実装からずれる**（B-090＝地図モードの
#: 手書き一覧が 3 モード時代のまま残っていたのと同じ型）。⇒ ずれを人の注意で
#: 防ごうとせず、**`tests/test_i18n_external.py` が成果物モジュールの `t()` を
#: 走査して、ここに無いキーがあれば落ちる**（規約でなくゲートで押さえる）。
#:
#: ⚠️ **6 キーは画面にも出る**（`graph_*` / `legend_*`）。ただし**その「画面」は
#: 断面図そのもの**＝保存すれば同じ図が成果物になるので、開けば結局出力契約が動く。
#: ⇒ 締め出す側に置く。
#: 帳票（中継経路の HTML・条件探索のグラフ・単位の括り方など）だけの鍵は Link 1.0
#: ステージ11b で Pro の `register_strings` へ移した＝足した鍵は `_REGISTERED_KEYS`
#: で締め出す（ここには書かない）。
_ARTIFACT_KEYS = frozenset({
    # 断面図（PNG＝成果物。画面に出ている図と同一）
    "graph_alt_axis", "graph_dist_axis",
    "legend_fresnel", "legend_los", "legend_terrain", "legend_vegetation",
    # 条件探索の面の名前＝画面のタブにも出るが、帳票（Pro）の足にも焼く
    "scn_mode",
    # 地図タイルの出典表記（B-133＝3.0b1 で帳票の地図にも焼くようになった）。
    # ⚠️ **画面（地図ウィンドウの右下）にも出るが、締め出す側に置く**＝同じ語が帳票の
    # 地図 PNG に焼き込まれ、**出典の表示義務を果たしているのはその字**だから。
    # 外部訳で書き換えられると、義務を負う刻印が利用者ごとに変わる。
    "tm_attr_pale", "tm_attr_photo",
})
#: 同梱の言語は外部から上書きさせない（`ja.json` を置いて日本語を差し替えられると、
#: 用語集ゲートが守っている画面語彙が黙って外れる）。
_BUILTIN_LANGS = ("en", "ja")

#: `register_strings` で足した鍵（Link 1.0 ステージ11b）。足すのは帳票（Pro）の語
#: ＝成果物の語なので、外部訳では開かない（`validate_external` が `"artifact"` で
#: 却下し、`translatable_keys` から除く）。
_REGISTERED_KEYS: set = set()

def register_strings(tables: dict) -> None:
    """別の部品（Pro の帳票）が持つ訳を同梱の表へ足す（Link 1.0 ステージ11b）。

    `tables` は `{"en": {鍵: 値}, "ja": {鍵: 値}}`。同梱の 2 言語だけを受ける
    （外部訳の言語へ足すと、その言語の検査〔`validate_external`〕を素通りする）。

    🔴 **既にある鍵を別の値で上書きしない**＝公開側の画面語彙を Pro が黙って
    書き換えると、用語集ゲートが守っている語が外れる。⇒ 値が違えば `ValueError`。
    同じ値は通す（Pro のモジュールを読み直しても落ちない）。全部を確かめてから
    書く＝途中で落ちても表は元のまま。
    """
    for lang, table in tables.items():
        if lang not in _BUILTIN_LANGS:
            raise ValueError(f"register_strings: unsupported language {lang!r}")
        if not isinstance(table, dict):
            raise ValueError(f"register_strings: table for {lang!r} is not a dict")
        base = _STRINGS[lang]
        for key, value in table.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise ValueError(f"register_strings: non-text entry {key!r}")
            if key in base and base[key] != value:
                raise ValueError(
                    f"register_strings: {lang}.{key} already has another value")
    for lang, table in tables.items():
        _STRINGS[lang].update(table)
        _REGISTERED_KEYS.update(table)

def _is_artifact_key(key: str) -> bool:
    """成果物の語か（外部訳で開かない鍵）。"""
    return (key.startswith(_ARTIFACT_PREFIXES) or key in _ARTIFACT_KEYS
            or key in _REGISTERED_KEYS)

_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")

def _placeholders(text: str) -> set:
    """`{dir}` `{n}` のような差し込み名の集合。"""
    return set(_PLACEHOLDER_RE.findall(text))

def _format_signature(text: str) -> "set | None":
    """差し込み 1 つ 1 つの **(名前, 変換, 書式指定)** の集合（読めなければ `None`）。

    🔴 **名前だけを比べる形は、入れ子で抜けられる**（2026-08-16・独立レビュー
    18 巡目のクラス指摘を実測で確認）＝`"{n:{n}q}"` は名前の集合が英語と一致し、
    書式としても読めるので採用されるが、**実値が整数だと表示時に
    `ValueError: Unknown format code 'q'` になる**。⚠️ *指摘に添えられていた例
    （`"{n:q}"`）は既に塞がっていた*——名前の抽出が `n:q` を 1 つの名前として
    拾うため。**例は外れていたがクラスは実在した**ので処方はこちらで決めた。

    ⇒ **書式指定は言語ではない**（値の見せ方であって訳ではない）。⇒ 訳に許すのは
    *文の中の位置を変えること*だけで、`{…}` の中身は英語と同じであることを要求する。
    """
    try:
        return {(name, conv, spec)
                for _lit, name, spec, conv in string.Formatter().parse(text)
                if name is not None}
    except ValueError:
        return None                          # 書式として読めない＝採用しない

class _AnyValue:
    """どんな書式指定にも応じる値（検査用）。属性・添字も自分を返す。"""

    def __format__(self, spec: str) -> str:
        return ""

    def __getattr__(self, name: str) -> "_AnyValue":
        return self

    def __getitem__(self, key) -> "_AnyValue":
        return self

class _AnyMapping(dict):
    """どの差し込み名にも `_AnyValue` を返す（名前の一致は別途見る）。"""

    def __missing__(self, key):                      # noqa: D105
        return _AnyValue()

def _is_valid_format(text: str) -> bool:
    """`str.format()` に渡して壊れない書式文字列か（B-103）。

    🔴 **差し込み名の集合を比べるだけでは足りない**＝`"… {n} 件 {"` は集合が
    英語と一致するので採用され、**表示の瞬間に `ValueError` で止まる**（実測）。
    集合は正規表現で「対になった括弧」しか拾わないため、**対になっていない
    括弧はそもそも集合に現れない**＝比べても差が出ない。

    🔴 **`Formatter().parse()` に聞くだけでも足りない**（2026-08-16・独立レビュー
    が直しの不備として指摘・実測）＝`parse()` は**変換指定子を検証しない**ので
    `"{dir!z:{dir}}"` を読み通してしまい、表示時に `ValueError: Unknown
    conversion specifier` になる。⇒ **本番と同じ `format` を実際に通す**。
    *代役を本物に寄せる*＝B-099 で学んだのと同じ形（寛容な代役はその分だけ
    検査を空振りさせる）。

    ⚠️ 値は `_AnyValue`＝**差し込み名の当たり外れはここで見ない**（それは
    `_placeholders` の突き合わせの仕事）。ここが見るのは**書式そのもの**。
    """
    try:
        text.format_map(_AnyMapping())
    except (ValueError, KeyError, IndexError, AttributeError, TypeError):
        return False
    return True

def validate_external(table: dict) -> tuple:
    """外部の訳 1 本を検査し、`(採用する訳, 却下した (キー, 理由) の列)` を返す。

    **純関数**＝ファイルにもグローバルにも触らない（検査だけを単体で試せる形）。

    🔴 **黙って壊れさせない**（B-025 と同型）＝いちばん危ないのは**差し込みの取り違え**。
    実測で **57 キーが `{…}` を持つ**ので、訳す人が括弧を落とすと `str.format` が
    `KeyError` を投げ、**その画面を開いた瞬間にアプリが止まる**。⇒ 読み込みの時点で
    en と突き合わせ、**合わないキーは採用しない**（そのことは呼び出し側が画面で言う）。
    """
    base = _STRINGS["en"]
    accepted: dict = {}
    rejected: list = []
    for key, value in table.items():
        if key == _EXTERNAL_NAME_KEY:
            continue
        if not isinstance(value, str):
            rejected.append((key, "not_text"))
        elif key not in base:
            rejected.append((key, "unknown"))
        elif _is_artifact_key(key):
            rejected.append((key, "artifact"))
        elif not _is_valid_format(value):
            rejected.append((key, "placeholder"))
        elif _format_signature(value) != _format_signature(base[key]):
            # 名前だけでなく**変換と書式指定まで**英語と同じであることを要求する
            # （入れ子で抜けられた＝18 巡目）。`_placeholders` はここに含まれる。
            rejected.append((key, "placeholder"))
        else:
            accepted[key] = value
    return accepted, rejected

#: 直近の読み込みの報告＝`(コード, 表示名, 採用数, 却下した (キー, 理由) の列)`。
_external_reports: list = []

def external_reports() -> list:
    """直近の `load_external()` の報告（画面で知らせるのは呼び出し側の仕事）。"""
    return list(_external_reports)

def external_languages() -> list:
    """言語メニューへ足す `(コード, 表示名)`。読み込めた言語だけが並ぶ。"""
    return [(code, name) for code, name, _n, _rej in _external_reports]

def load_external(*dir_paths: str) -> list:
    """`<dir>/<コード>.json` を読み、**使える訳だけ**登録する。報告を返す。

    複数ディレクトリを渡せる（I-130＝同梱の読み取り専用 `LANG_DIR` と、利用者が
    書ける `USER_LANG_DIR` の両方を見る）。**同じコードが複数箇所にあれば後に
    渡した方が勝つ**（`_STRINGS` への代入も報告も上書きされる）。

    ⚠️ **1 本が壊れていても他は読む**＝ここで例外を投げると、訳を 1 つ置き損ねた
    利用者がアプリごと起動できなくなる。読めなかったファイルは報告に載せて次へ進む。
    """
    global _external_reports
    # ⚠️ **`.append` の形をそのまま残す**＝`tests/test_i18n_external.py` の
    # `_reasons_produced_by_i18n` がソースを AST 走査し、`X.append((.., "理由"))`
    # の形から却下理由の語彙を機械で拾う。ここを辞書代入に書き換えると走査が
    # 理由を読み落とし、画面に説明の無い理由が出ても検査が気づかなくなる。
    merged: dict[str, tuple] = {}
    for dir_path in dir_paths:
        if not os.path.isdir(dir_path):
            continue
        reports: list = []
        for name in sorted(os.listdir(dir_path)):
            if not name.endswith(".json"):
                continue
            code = name[:-len(".json")]
            if code in _BUILTIN_LANGS or not code:
                reports.append((code, code, 0, [("", "builtin")]))
                continue
            try:
                with open(os.path.join(dir_path, name), encoding="utf-8") as f:
                    table = json.load(f)
                if not isinstance(table, dict):
                    raise ValueError("top level is not an object")
            # ⚠️ 例外の種類を絞らない＝JSON の壊れ方は無数にあるので、先に列挙する
            # より「読めなければ理由を持って次へ」が正しい（理由は報告に載り画面
            # へ出る）。
            except Exception as ex:  # noqa: BLE001
                # ⚠️ **理由は決まった語彙のまま**＝以前は `f"unreadable: {ex}"` と
                # 理由そのものに詳細を埋めていたので、**画面の説明表に載らず内部の
                # 字がそのまま出た**（B-105 の 2 巡目・独立レビュー 20 巡目）。⇒
                # 詳細はキーの側（このタプルの第 1 要素＝例に出る欄）へ置く。
                reports.append((code, code, 0, [(str(ex), "unreadable")]))
                continue
            accepted, rejected = validate_external(table)
            shown = table.get(_EXTERNAL_NAME_KEY)
            _STRINGS[code] = accepted
            reports.append(
                (code, shown if isinstance(shown, str) and shown else code,
                 len(accepted), rejected))
        # 同じディレクトリ内の重複コード（同名 .json は無い）はそのままだが、
        # **後のディレクトリが同じコードを勝たせる**ため、辞書へ順に上書きする。
        for entry in reports:
            merged[entry[0]] = entry
    _external_reports = list(merged.values())
    return external_reports()

def translatable_keys() -> dict:
    """訳せるキーと英語の値（成果物の語＝`_is_artifact_key` は除く）。

    ここに載らないキーを外部訳ファイルに書いても `validate_external` が
    `"artifact"` で却下するだけなので、ひな形には最初から入れない（I-109）。
    """
    return {
        key: value for key, value in _STRINGS["en"].items()
        if not _is_artifact_key(key)
    }

def write_template(path: str) -> None:
    """訳のひな形（全キー＋英語の値）を `path` へ JSON で書き出す（I-109）。

    利用者は値だけ書き換えて `lang/<言語コード>.json` として置けば、言語メニュー
    に現れる。先頭の `_name` はその言語自身の字（`Français` 等）に書き換える欄。
    """
    data = {_EXTERNAL_NAME_KEY: "English"}
    data.update(translatable_keys())
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
