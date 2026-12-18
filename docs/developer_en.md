Version 1.0

![RadioSim Link](../webui/static/brand.svg)

> **Intended reader**: developers who run it from source or work on the code.
> If you only want to know how to use the app, see [manual_en.md](manual_en.md).

> 📣 **RadioSim Link is the successor to RadioSim Pro 3.x.** `.rsproj` files saved by 3.x open in Link 1.0, and are then calculated with the same method as 3.9.x (see [manual_en.md](manual_en.md#project-files-rsproj)).

A desktop simulator for screening radio link propagation characteristics before field surveys.
Automatically retrieves DEM (Digital Elevation Model) data from the Geospatial Information Authority of Japan (GSI) and visualizes terrain profiles, diffraction loss, vegetation attenuation, and link budgets in real time.

---

## Table of Contents

1. [Overview](#overview)
2. [Building the Windows Binary](#building-the-windows-binary)
3. [Requirements](#requirements)
4. [File Structure](#file-structure)
5. [Installation &amp; Launch (from source)](#installation--launch-from-source)
6. [The menu (☰)](#the-menu-)
7. [Map](#map)
8. [The Shared Parts of the Screen (Left Column, Top Bar, Profile)](#the-shared-parts-of-the-screen-left-column-top-bar-profile)
9. [Usage — Multiple Paths](#usage--multiple-paths)
10. [Usage — Condition Explorer](#usage--condition-explorer-compare--sweep)
11. [Usage — Relay Path](#usage--relay-path)
12. [Input Parameters](#input-parameters)
13. [Calculation Models](#calculation-models)
14. [DEM Retrieval Logic](#dem-retrieval-logic)
15. [Saving — where and what](#saving--where-and-what)
16. [Project Files (.rsproj)](#project-files-rsproj)
17. [Architecture](#architecture)
18. [Development Environment](#development-environment)
19. [Testing](#testing)
20. [Known Limitations](#known-limitations)
21. [Reporting Bugs](#reporting-bugs)
22. [Copyright](#copyright)

---

## Overview

RadioSim Link is a tool designed specifically for **pre-survey screening** in radio link design.
Enter the coordinates, antenna heights, and radio settings for the TX (transmitter) and RX (receiver) stations, and the tool automatically retrieves GSI elevation data, draws a terrain cross-section, and determines link budget viability within seconds.

### Key Features

#### Execution flows (three)

Also **the unit of class review** — when fixing a defect, always ask whether it applies to all three plus the map (four faces).

| Flow | Implementation | Source of truth for input |
| --- | --- | --- |
| **Multiple Paths** | `batch.py` | The table on the workspace (CSV I/O). At the first start it holds one default path, so a single link is that one row (Link 1.0 stage 11j dropped the Single Link workspace) |
| **Condition Explorer (compare / sweep)** | `scenario.py` | A pinned path plus a condition list. **One DEM fetch + N pure computations** (leaning on the pipeline being two-phase) |
| **Relay Path** | `multihop.py` | The waypoint list; sections are derived. Regenerative relay model, so **the overall margin is the min** (the tightest section). The overall word aggregates the section words (`verdict.aggregate()`, NG > REVIEW > OK — see "the overall word" below), so it is not necessarily the min section's word. Reported alongside the per-section breakdown |

The screen is `webui/` (a local HTTP server opened in Edge's app mode). The three workspaces are switched at the top right, and `webui/worker.py` runs the calculations on a background thread.

#### Map

- **Map** (`webui/static/app.js`, Leaflet): one, at the top right. Drag the end-point pins (T, R) to enter coordinates (one calculation is requested when you let go); switch the background map at its top right; hover over the profile and that point shows on the map

#### Calculation models (`models.py` — pure functions, zero side effects)

- Automatic terrain profile generation from GSI DEM PNG tiles (5 m / 10 m mesh)
- Earth curvature correction (standard atmosphere K = 4/3, fixed)
- Diffraction loss calculation using Bullington / Fresnel-Kirchhoff methods
- Vegetation attenuation (LoS intrusion depth model)
- Environmental loss (4 categories: Urban / Suburban / Rural / LoS)
- Rain attenuation (ITU-R P.838-3) and gaseous attenuation (ITU-R P.676-13 Annex 2)

#### Output (`report/` builds the content and it is written where you choose in the save dialog — all headless)

- The workspace's results CSV (`summary.csv`, `hops.csv`, `scenario.csv`). Columns follow the output contract (`core/output_contract.py`)
- KML (`summary.kml` for every row of Multiple Paths, `path.kml` for the row selected in the table)
- PNG images of the map and the profile
- No results folder is created (each artifact is saved, one at a time, where you choose). Link has no A4 reports (a feature of the former product, RadioSim Pro 3.x)

#### Reusing input

- **Project files (`.rsproj`)**: coordinates, all parameters, batch rows, explorer conditions and the waypoint list bundled into one file (**never results, never app settings**)
- **Project info (name + free note)**: the new screen has no fields for it. The project info of an opened `.rsproj` is carried over when you save it again

#### Interface

- The verdict band (the verdict word, its details, and the range from varying the assumptions) and the breakdown (link budget) in the left column, for the row selected in the table
- The terrain profile (`webui/profile.py` builds what is drawn). Hovering over it is linked to the map
- Switchable coordinate notation (DD / DMS; `coords.py` is pure)
- Japanese / English UI (`i18n.py` is the single source) — plus **user-supplied languages** (`lang/<code>.json`). `t()` has always fallen back to English per key, so an external table takes effect **only as far as it overrides**. ⛔ No plugin mechanism (one JSON shape, nothing else). ⚠️ **Artifact keys (`html_*` / `pl_*`) are not opened** — that would make the output contract vary per user. **A key whose placeholders (`{n}` …) differ from English is not applied, and the app says so on screen at startup** (applying it would make `str.format` raise `KeyError` and take that screen down — nothing breaks silently)
- Theme (Light / Dark / System auto), switched under ☰ ▸ Display

### Accuracy Statement

The horizontal resolution of the built-in GSI DEM is 5–10 m. The calculations are not calibrated against measurements, so no error range ("±N dB") is claimed for diffraction loss. Where varying the assumptions (vegetation height, environment class, diffraction method and so on) flips the verdict, the verdict reads `REVIEW` (a site check is recommended) — that shows how much the result depends on the assumptions, not an error range. ⚠️ **Terrain resolution and DEM elevation error are not varied.** The combined loss of several overlapping obstacles has not been checked against measurements or a reference implementation either (described below).
This tool is intended solely for screening purposes — determining whether a field survey is necessary — and must not be used as the basis for final link design decisions.

---

## Building the Windows Binary

The build lays out a distribution folder with python.org's **embeddable Python**, the dependencies and the product's sources. No exe of our own is produced: the app starts with `pythonw.exe -m webui`, which carries the Python Software Foundation's signature (Link 1.0 switched to this after Smart App Control blocked the PyInstaller-built exe twice). All the checks and steps live in `buildtools/build_link.py`; `build.bat` is its entry point.

### Prerequisites

- **`RADIOSIM_PYTHON`** (**required**): the `python.exe` of the virtual environment the tests run in. Dependencies are copied from this Python's site-packages, so what ships is what was verified. → [Development Environment](#development-environment)
- **`RADIOSIM_EMBED_ZIP`** (**required**): python.org's embeddable zip, for the same version as `RADIOSIM_PYTHON` (the extension modules in `vendor\` are built for that version, so a different version stops the build)
- ⚠️ **The Python used for the build needs Tk 9**, because the icon is drawn from `webui/static/brand.svg` with Tk 9's SVG loading (the Windows build of Python 3.15 ships Tk 9.0; check it with `python -c "import tkinter; print(tkinter.TkVersion)"`). The distribution itself does not use Tk

> **Why declare it instead of discovering it**: `build.bat` used to build with whatever Python was on `PATH`, so the binary shipped with transitive dependencies that differed from the ones pytest had verified — including the TLS CA bundle. Any search-or-fallback logic would make that mismatch succeed silently, so a missing declaration **stops the build**.

### Build Steps

```bat
build.bat
```

`buildtools/build_link.py` goes through these steps in order and aborts the build at the first mismatch:

| Step | Action |
| --- | --- |
| 1 | Confirm it is running under `RADIOSIM_PYTHON`, and check that `RADIOSIM_EMBED_ZIP` exists and has the right version |
| 2 | Extract the embeddable Python, and limit `python3XX._pth` to the standard library, `vendor` and `app` |
| 3 | Copy the runtime dependencies into `vendor\`. Abort if a version differs from the pin in `requirements.txt`, or if the dependencies of a dependency are not closed within what is copied |
| 4 | Copy `core/`, `report/` and `webui/` into `app\` and compile `.pyc`; add the bundled documents (the `.md` files and images reachable from the Japanese and English manuals), `LICENSE`, `icon.ico` and `version.txt` |
| 5 | **Check for missing modules**: import every product module with the built tree's `python.exe`, and abort if any fails (the development machine has everything installed, so running from source never shows what is missing) |
| 6 | Add `portable.txt` and the launcher `RadioSimLink.cmd`, and pack the zip |

`build.bat clean` removes regenerable artifacts, caches, logs, and distribution zips.

- **Kept**: the virtual environment and the **repo-root** `terrain_cache/`, `results/`, `basemap_pale/` (data from source runs — expensive to refetch, or user-owned)
- **Removed**: **everything** under the build output. ⚠️ **That includes the `terrain_cache/` and `results/` the app created next to itself when started from the distribution folder** — they are part of the build output and a normal build recreates them anyway.
- **Removed (repo root)**: the Edge profiles of source runs, `edge_profile/` and `edge_profile_docs/` (several hundred MB together). The next start recreates them, but as Edge's first run (sign-ins and remembered save folders are gone). The repo-root `radiosim_conf.json` and `radiosim_session.json` (the last inputs) are kept.

### Output

`dist/` at the repository root.

```
dist/
├── RadioSimLink/                  ← the distribution folder
│   ├── python.exe / pythonw.exe   ← embeddable Python (standard library in a zip)
│   ├── vendor/                    ← runtime dependencies
│   ├── app/                       ← core / report / webui
│   ├── docs/                      ← bundled documents
│   └── LICENSE / icon.ico / version.txt
├── RadioSimLink-<version>.zip     ← the portable build
└── RadioSimLink-Setup-<version>.exe  ← with build.bat installer
```

The version is read at run time from `core/version.py`'s `APP_VERSION` (do not copy it into this guide — a copy goes stale on the day the version is raised).

### Creating a Distribution Package

`build.bat` (no arguments, or `build.bat link`) **builds the ZIP itself**: adding `portable.txt` and `RadioSimLink.cmd` to the distribution folder and packing it into `dist\RadioSimLink-<version>.zip` is part of the build. Users who extract the zip start the app from `RadioSimLink.cmd`.

`core.config.is_portable()` branches on whether `portable.txt` exists (its absence means "the install location may be read-only", so the app writes to OS-standard locations such as `%APPDATA%` instead).

### Building the Installer (Inno Setup)

```bat
build.bat installer
```

Builds the same distribution folder, then produces `RadioSimLink-Setup-<version>.exe` with `installer/link.iss` (Inno Setup) (`build.bat link-installer` does the same). **`portable.txt` is not bundled** — the install is always treated as non-portable (settings, cache and logs go to OS-standard locations; each result is written where you choose when you save it).

- **Prerequisites**: [Inno Setup 7](https://jrsoftware.org/isinfo.php) installed (`winget install JRSoftware.InnoSetup.7`) and the environment variable `RADIOSIM_ISCC` pointing at the full path to `ISCC.exe`. A per-user install puts it in `%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe`, a machine-wide one in `C:\Program Files (x86)\Inno Setup 7\ISCC.exe` (set it with `setx RADIOSIM_ISCC "C:\...\ISCC.exe"` in cmd, or `setx RADIOSIM_ISCC "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe"` in PowerShell — **`%LOCALAPPDATA%` is not expanded by PowerShell**, so pasting it there stores the literal string). The build aborts if it is unset or points at a nonexistent file.
  - **Released installers are built with Inno Setup 7** — the build checks the compiler's version and stops if it is not 7. The gate exists to stop a 6-built installer from shipping unnoticed (upstream development moved to 7 after 6.7.3, 2026-05-26). Declare `RADIOSIM_ISCC_ANY_VERSION=1` to build with another version on purpose.
- **Default install location**: `{autopf}\RadioSim Link` (`PrivilegesRequired=lowest` — falls back to the user's own profile without admin rights, or lets an admin choose).
- **Output**: the same `dist/` as the distribution folder (`RadioSimLink-Setup-<version>.exe`).
- **Signing**: if `RADIOSIM_SIGNTOOL` is defined, the installer is signed (left unsigned otherwise). Released builds are currently unsigned. ⚠️ **An unsigned build actually being blocked was confirmed on 2026-09-07** — Windows 11 Smart App Control (⚠️ **not limited to clean installs**; offered in certain regions only) refuses to run the setup body that the installer extracts into `%TEMP%` (see the troubleshooting table below). **Obtaining a certificate was declined (2026-09-11)**: a self-signed certificate does not help (Smart App Control requires a trusted signer or established reputation), and while free OV-class services (SignPath Foundation) and EV certificates both appear to clear the gate on paper, adding an external dependency to every release was judged not worth it for a solo developer. The portable ZIP is the permanent guidance. In 3.x the exe of our own extracted from the ZIP was blocked as well (confirmed on the development machine on 2026-10-24). From Link 1.0 the app starts with the signed `pythonw.exe`; if it is still blocked, users are told to ask their organization's administrator (same section of the user manual).

### Product name and outside packages

A private layer on top borrows this tool to build its own distribution. `--product` changes the distribution's name (folder, zip, installer, the launcher `.cmd`, Start menu), and `--license` adds its license next to `LICENSE`. `--package name=folder` and `--entry name` add a package from outside this repository to `app\` and point the launcher at it (the public code does not know the names of the layers on top). ⛔ The installer's AppId and install location do not change, so that it replaces Lite in the same place and keeps its settings and cache.

### Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ModuleNotFoundError` on launch | The build's missing-module check does not read imports inside functions. Add the missing distribution to the dependency list in `buildtools/build_link.py` (or `--runtime-dist` for an outside package) and rebuild |
| Error messages not visible | Start `python.exe -m webui` from a command prompt in the distribution folder and the exception shows there (`pythonw.exe` has no console) |
| SmartScreen warning on target machine | Expected for an unsigned installer — click "More info" → "Run anyway" |
| Installer aborts with "Error 4551: This file is blocked by application control policy" on target machine | **Not SmartScreen — an outright execution block, with no way to continue.** Windows 11 Smart App Control (⚠️ **not limited to clean installs** — there are several ways it ends up on, and we deliberately do not enumerate them; all that matters here is whether it is on right now on that machine) or an organization's application control policy is rejecting the unsigned `setup.tmp` that Inno Setup extracts into `%TEMP%`. **It is not a Mark-of-the-Web issue, so "Unblock" does nothing.** Point the user at the portable ZIP — this is the permanent guidance (code signing was evaluated and declined). If that is blocked too, the user should ask their organization's administrator. See "When Windows blocks the installer" in `docs/manual_en.md` |
| Checking whether this is happening on a given machine | `Get-WinEvent -LogName Microsoft-Windows-CodeIntegrity/Operational` records the blocked file and policy ID under EventID `3033` / `3077`. Smart App Control state lives in `HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy` under `VerifiedAndReputablePolicyState` (`0`=off / `1`=on and enforcing / `2`=evaluation) |

---

## Requirements

| Item     | Requirement                                                   |
| -------- | ------------------------------------------------------------- |
| OS       | Windows 10/11 (macOS / Linux may work but are untested)       |
| Python   | 3.12 or later — required by pinned numpy 2.5 (tested on 3.15) |
| Internet | Required for DEM retrieval (fetched tiles are cached locally) |

### Dependencies

```
python -m pip install -r requirements.txt
```

**[`requirements.txt`](../requirements.txt) is the single source of versions** (pinned, so a source run gets what the binary ships). Installing by name leaves the versions floating and duplicates the table below.

| Library    | Purpose |
| ---------- | ------- |
| numpy      | Vector computation for terrain and propagation calculations |
| matplotlib | Charts in the Pro reports (the public app does not use it; it stays listed because Pro uses the same pinned version) |
| requests   | HTTP retrieval of GSI DEM tiles and the update check |
| Pillow     | PNG tile image decoding and drawing the map images in the outputs |
| markdown   | Turns the document into HTML for "Open Documentation" under ☰ ▸ Help (optional — without it the `.md` file opens as is) |
| truststore | SSL certificate verification in corporate proxy environments (optional — works without it) |

---

## File Structure

```
radiosim/
│   # Layers are directories. Dependencies run one way: webui -> report -> core.
│   # Anything used by two layers goes to the lower one (no `shared/` catch-all).
│
├── core/                 # Foundation: calculation, data, config. Pulls neither tkinter nor matplotlib
│   ├── models.py         # Pure calculation logic (no side effects)
│   ├── diffraction.py    # Diffraction loss (Bullington edge; spherical-earth term NOT implemented)
│   ├── atmosphere.py     # Rain attenuation (ITU-R P.838-3) and gas attenuation (P.676-13 Annex 2)
│   ├── ground_reflection.py # Ground-reflection (two-ray) amplitude envelope, never mixed into received power (pure)
│   ├── sensitivity.py    # Perturbation re-run, produces margin[dB] ranges (model unchanged; pure)
│   ├── residuals.py      # Residual vs. measurement: layered median/spread by env class × band × distance band (pure)
│   ├── assumptions.py    # Container for declaring each formula's preconditions next to it (ASSUMPTIONS), plus the list of formula-free modules
│   ├── simulation.py     # ViewModel / orchestrator
│   ├── config.py         # App config I/O, input validation, logging (minimal external deps)
│   ├── dem.py            # DEM/pale tile single-point fetch, elevation decode, tile cache I/O, proxy (external deps confined)
│   ├── dem_sources.py    # DEM source declaration file (URL/decode method/invalid value/attribution/terms)
│   ├── tile_sources.py   # Background map tile source declaration file (URL/max zoom/attribution/terms)
│   ├── dem_cache.py      # Tile cache inventory, coverage display, deletion
│   ├── dem_prefetch.py   # Area prefetch (bbox -> positions, priority descent, worker pool)
│   ├── terrain_grid.py   # DEM grid and terrain resolution (level -> sample count, pure functions)
│   ├── scenario.py       # Condition explorer runner (A-1 compare / A-2 sweep; phases; headless)
│   ├── coords.py         # Coordinate notation conversion (DD <-> DMS, pure functions)
│   ├── units.py          # Distance display formatting (internal km -> displayed m, pure functions)
│   ├── output_contract.py # Column spec of the artifact CSVs = single source of the output contract (pure data)
│   ├── batch_csv_schema.py # Column spec of the batch input CSV (names/order/required-optional) = single source (pure data)
│   ├── disclosure.py     # Wording of the "Notes on handling this result" section in the reports (assumptions, scope notes, pure functions)
│   ├── calc_profile.py   # Calculation profile ID and the input-settings and terrain hashes (pure functions)
│   ├── verdict.py        # The single verdict point (OK / REVIEW / NG / ERROR from every combination of varied assumptions, aggregation and counts)
│   ├── engine.py         # The entry points into the calculation core (cancellable terrain fetch, calculation, one-item-at-a-time run of a workspace)
│   ├── runtime_env.py    # Runtime facts (frozen or not, bundle root, resolved write targets)
│   ├── env_facts.py      # Environment-facts collection layer (version, config, recent log, cache stats, env info; coordinates redacted)
│   ├── diagnostics.py    # Builds the diagnostic-package zip (usernames masked in the storage-path list; artifacts opt-in)
│   ├── i18n.py           # Multilingual string table + validation/loading of lang/*.json
│   ├── failure.py        # The shape of failure messages (what happened / what to do next / details)
│   ├── update_check.py   # Check for Updates (asks GitHub Releases; picking what to announce is a pure function)
│   └── version.py        # Version information
├── report/               # The layer that produces output: workspace row types and deliverables (CSV, KML, map PNG, .rsproj), headless. The reports live in Pro (Link 1.0 stage 11b)
│   ├── batch.py          # Multiple Paths row types and checks (PathRow, PathResult, reading one row, conversion to SimParams)
│   ├── multihop.py       # Relay path (A-3) input types and checks (waypoints to hops, min aggregation, hops.csv)
│   ├── project.py        # Project file (.rsproj) I/O — bundles the whole input set
│   ├── report_common.py  # Shared deliverable parts (CSV cell sanitizing and the two trailing columns, text size burned into figures; pure)
│   ├── report_path.py    # path.kml for a single link
│   ├── report_summary.py # summary.csv and summary.kml for Multiple Paths
│   ├── report_scenario.py # scenario.csv for the condition explorer
│   ├── report_map.py     # Headless path-overlay map PNG and its attribution text
│   └── map_graphics.py   # Pure-PIL map overlay drawing (single source of the verdict colors)
├── webui/                # The screen (local HTTP + Edge app mode). Entry point: `python -m webui`
│   ├── __main__.py       # `python -m webui` entry (starts Edge first; `core/dem.py` injects truststore just before the first request; settings are read only)
│   ├── state.py          # Input set and headline (never shows a result from an older input version)
│   ├── session.py        # Carries the input set and the workspace tables over to the next start (writes when the version advances, restores at startup, does not carry the calculation method)
│   ├── sheets.py         # Workspace inputs (batch, scenario, relay held as screen strings; typed only to run or save)
│   ├── native_files.py   # Shows the Windows save and open dialogs from the Python side and reads/writes the file (an Edge with organization policies can block its file API)
│   ├── project_io.py     # .rsproj save and open (screen inputs <-> ProjectDoc; the file format stays in report/project.py)
│   ├── exports.py        # Workspace deliverable bodies (CSV, KML, map PNG; the save path writes the file, native_files.py on Windows)
│   ├── addons.py         # A port for adding workspace deliverables from outside (`register_sheet_export`; with nothing registered, the screen is unchanged)
│   ├── worker.py         # The single calculation thread (terrain fetch is cancellable; workspaces run item by item)
│   ├── profile.py        # Terrain profile data (same lines as the report; thinned to 1200 points; the curvature note from 30 km)
│   ├── readouts.py       # The rows of the result tables in the left column (Link Budget, Distance, Antenna aim, 1st Fresnel Zone)
│   ├── settings.py       # The ☰ menu's labels and current values (`payload`) and the Settings... panel (language, theme, coordinate notation, proxy, update check at startup, background map, notifications)
│   ├── files.py          # The three items under ☰ ▸ File (load parameters, load app settings, clear all caches) and the translation template
│   ├── support.py        # ☰ ▸ Help (check for updates, diagnostic package)
│   ├── map_cache.py      # ☰ ▸ File ▸ Map Cache (fetch ahead, refetch or clear the terrain for the visible area)
│   ├── docs.py           # Open Documentation under ☰ ▸ Help (turns the Markdown into HTML, serves it from the screen's server and opens it in a separate window that looks like the app)
│   ├── notices.py        # Notices at startup (languages or declaration files that failed to load, a new version; a dismissible band over the map)
│   ├── server.py         # HTTP bound to 127.0.0.1 only (per-launch token, Host check, static files)
│   ├── edge.py           # Opens Edge in app mode with a dedicated profile
│   └── static/           # Screen shell (HTML, JS, CSS, Leaflet)
│
│   # Applications other than the main one live here. `apps/*` may import core/ only
│   # (never another app). The main application still sits at the repository root.
│
├── apps/
│   └── field/           # Field-measurement helper (separate app, in development; not part of the main build)
│       ├── session.py    # Measurement session (one run = one folder: JSON header + append-only CSV)
│       ├── aggregate.py  # Groups received samples into windows, marks censored ones, writes the batch CSV
│       ├── recorder.py   # Records while measuring (appends UART bytes and operator actions to the session; rebuilds samples from the raw log)
│       ├── calib.py      # Per-unit calibration files (written by the bench test, copied into a session by unit ID)
│       ├── bench.py      # Stage-0 bench test (swaps the two units' roles by command, measures both directions, keeps raw logs and steps) and a probe that needs no operator
│       ├── bench_analysis.py # Bench-test evaluation (recounts from the raw logs: linearity, dither, receive rate, calibration files)
│       ├── gnss.py       # GNSS receiver raw-data logger (static observation: queries the version, enables outputs in the RAM layer only, keeps the UBX stream as is)
│       ├── ntrip.py      # Receives NTRIP corrections (RTCM 3) from a caster, forwards them to the receiver on the logger's port and keeps them (`gnss log --ntrip`)
│       ├── cli.py        # Command line (header template, record, export to the batch CSV, probe, bench test, continuous transmit, GNSS logging)
│       ├── mavlink/      # Message definitions for samples and settings (both the firmware and the PC side generate from here)
│       │   ├── dialect.py # Reads the definition XML and builds the wire field order and CRCs
│       │   ├── reader.py  # Splits a UART log into frames and turns them into received samples
│       │   └── gen_c.py   # Generates the firmware's C header (with golden frames) from the definition XML
│       └── firmware/     # Transmitter/receiver firmware (XIAO ESP32C6, ESP-IDF; steps in README.md)
├── docs/                 # Documentation (both developer- and user-facing; only README.md stays at the root)
│   ├── developer_ja.md   # Japanese developer documentation
│   ├── developer_en.md   # This file
│   ├── manual_ja.md      # Japanese user manual (bundled into the exe; opened by Help → Open Documentation)
│   ├── manual_en.md      # English user manual (same)
│   ├── glossary.md       # Glossary of on-screen terms, bilingual (enforced by tests/test_i18n_glossary.py)
│   ├── screenshots.md    # How to shoot the screenshots (coordinates, conditions, expected values, where they go)
│   └── images/           # Those screenshots and the figures (architecture_*.svg = the layer diagram); also bundled into the exe
├── buildtools/           # Build and development tools (belong to no layer)
│   ├── build_link.py     # Assembles the distribution (embeddable Python, vendor, zip, installer); called by `build.bat`
│   ├── architecture_figure.py # Generates the layer diagram (docs/images/architecture_*.svg)
│   ├── dev_check.py      # One command for post-change verification (see "Testing")
│   └── deploy_qa_fixtures.py # Deploys the manual-verification config files (qa_fixtures/)
├── installer/
│   └── link.iss          # Installer definition (Inno Setup)
├── README.md             # Repository entry point (the one read first on GitHub)
│
│   # Tests are listed by **name only** — the "Testing" table is the source of truth
│   # for what each one does (the same description must not live in two places).
│   # The exception is anything the table cannot list (files that are not `test_*.py`).
│
└── tests/
    ├── test_models.py
    ├── test_golden_links.py   # Regression corpus (golden link-budget values + purity invariants)
    ├── golden_corpus_gen.py  # Corpus generator (run manually; fetches real DEM)
    ├── test_ground_reflection.py  # Ground-reflection amplitude envelope (3.4 step 4)
    ├── test_model_preconditions.py  # Checks model preconditions against every corpus link
    ├── test_assumptions.py  # Closed-world gate for the formula-precondition declarations
    ├── test_p526_reference.py  # Reference-case corpus (diffraction formulas vs. P.526 exact values and hand calculations)
    ├── test_sensitivity.py    # Perturbation re-run engine (3.4 step 4)
    ├── test_residuals.py      # Residual-vs-measurement calculation (3.4 step 5)
    ├── test_simulation.py
    ├── test_config.py
    ├── test_dem.py
    ├── test_dem_bilinear.py
    ├── test_dem_sources.py
    ├── test_tile_sources.py
    ├── test_batch.py
    ├── test_report.py
    ├── test_scenario.py
    ├── test_multihop.py
    ├── test_field_session.py
    ├── test_field_aggregate.py
    ├── test_field_mavlink.py
    ├── test_field_recorder.py
    ├── test_field_firmware.py
    ├── test_field_bench.py
    ├── test_field_monitor.py
    ├── test_field_gnss.py
    ├── test_field_ntrip.py
    ├── test_project.py
    ├── test_report_map.py
    ├── test_coords.py
    ├── test_terrain_grid.py
    ├── test_units.py
    ├── test_version.py
    ├── test_update_check.py
    ├── test_output_contract.py
    ├── test_calc_profile.py
    ├── test_verdict.py
    ├── test_engine.py
    ├── test_runner_logging.py
    ├── test_failure_messages.py
    ├── test_build_link.py
    ├── test_i18n_glossary.py
    ├── test_i18n_key_duplication.py
    ├── test_i18n_external.py
    ├── test_layers.py
    ├── test_paths.py
    ├── test_write_locations.py
    ├── test_smoke.py
    ├── test_webui.py
    ├── test_webui_docs.py
    ├── test_webui_workspace.py
    ├── test_webui_session.py
    ├── test_webui_exports.py
    ├── test_webui_project.py
    ├── test_webui_native_files.py
    ├── test_webui_review_contract.py
    ├── test_docs_consistency.py
    ├── test_env_consistency.py
    ├── test_experiments_probes.py
    ├── test_env_facts.py
    ├── test_diagnostics.py
    ├── test_repo_hygiene.py
    ├── test_dev_check.py
    ├── test_qa_fixtures.py
    ├── test_claude_hooks.py
    ├── test_codex_review_tool.py
    ├── test_autorun_tool.py
    ├── test_qa_gate_cache.py
    ├── test_pre_commit_gate.py
    ├── test_commit_gate_scope.py
    ├── test_release_check.py
    └── test_hook_shim.py
```

---

## Installation & Launch (from source)

```bash
# Move into the repository (requirements.txt and webui/ live here)
cd radiosim

# Install dependencies (requirements.txt is the single source of versions —
# pinned so that a source run matches what ships in the binary)
python -m pip install -r requirements.txt

# For running the tests or building, add the development set (PYYAML_FORCE_LIBYAML=0:
# the PyYAML that bandit uses has no wheel for Python 3.15 and builds from source,
# so skip its C extension — same as "Development Environment" below)
PYYAML_FORCE_LIBYAML=0 python -m pip install -r requirements-dev.txt

# Launch (the screen opens in Microsoft Edge's app mode)
python -m webui
```

The following directory is created automatically in the project root on first launch:

| Directory          | Contents                              |
| ------------------ | ------------------------------------- |
| `terrain_cache/` | Disk cache for DEM tiles              |

Link does not write into a results folder (`results/`). Each artifact is written, one at a time, where you choose when saving. So the ☰ menu has no "Open Results Folder", and the uninstaller does not offer anything under Documents for deletion.

---

## The menu (☰)

There is no menu bar. **☰** at the top of the left column opens a nested menu: **File ▸ / Display ▸ / Settings... / Help ▸** (on 2026-12-06 it gathered the former Settings panel at the right end of the top band and the project tools at the top of the right column into one; the full tree is in [The menu (☰) in the user manual](../docs/manual_en.md#the-menu-)). The server hands over the menu's labels, current values and choices in `webui/settings.py`'s `payload`; on the screen (`webui/static/app.js`), `buildSettings` builds the list of items (a function handed to `buildMenu`), and `menuList` rebuilds it with the current values each time ☰ is pressed. Labels come from the `i18n.py` dictionaries as the single source.

- **Keys**: the items are nested `role="menu"` lists. ↑↓ and Home / End move, → / Enter opens a submenu, ← / Esc goes back one level; Tab or a click outside closes it. Ctrl+O / Ctrl+S (open / save a project) work only while no `dialog` is open
- **Each change is saved at once** (`settings.apply` checks it, then calls `config.save_app`). Display items show the current value with ✓ (`menuitemradio`, `menuitemcheckbox`)
- Items that need a confirmation (Delete All Cache, the diagnostic package) and items whose result is one sentence (loading, Check for Updates, About) use the `#task` panel (`showTask`; its heading is the clicked item's label). No dialogs. "Settings..." is the `#settings` panel and holds only the three network items and the translation template
- **The background map** (`basemap_layer`) is switched not in the menu but in the box at the map's top right (it is saved through the same `settings.apply`) → [Map](#map)
- The table's CSV and KML differ from workspace to workspace, so they stay as tools above the table, not in the menu

### Display and Settings

Selections are persisted to `radiosim_conf.json` (implemented in `webui/settings.py`; the keys it handles are `KEYS`). Language, theme, coordinate display and notifications are under ☰ ▸ Display; the rest are in the Settings... panel.

| Item                 | Options                     | Description                                                     |
| -------------------- | --------------------------- | ----------------------------------------------------------------- |
| Language             | English / 日本語 (plus your own) | UI language. Changing it reloads the screen (the screen's text is built from the table at startup) |
| Export Translation Template... | —                 | Writes every translatable key and its English value as `_template.json` (`webui/files.py`'s `write_lang_template`). The browser's save dialog cannot choose its initial folder, so it writes straight into `USER_LANG_DIR` and never overwrites → [Adding your own UI language](../docs/manual_en.md#adding-your-own-ui-language) |
| Theme                | System / Light / Dark       | The screen's light or dark look                                   |
| Coordinate Display   | Decimal Degrees (DD) / Degrees Minutes Seconds (DMS) | How coordinates are **displayed** (`coords.py`) → below |
| Proxy URL            | URL entry                   | Explicit HTTP proxy URL (blank = OS proxy settings) → below       |
| Check for Updates at Startup | Checkbox | Off by default (only when `update_check_auto` is `"on"`). At startup, `webui/notices.py`'s `start_update_check` looks at `update_check.auto_due()` on a background thread; if true, the attempt date (`update_check_last`) is saved **before** the query, so a failure never causes a second query the same day. Only a newer version is announced, in the band over the map; up to date and failures go to the log only |
| Include Pre-releases | Checkbox | `update_check_prerelease`: `"on"` / `"off"` is the user's choice; the default `""` means "decided by the current version" (`update_check.want_prerelease()`: off on a final release, on on RC/a/b). The check mark shows that resolved value. Toggling it fixes `"on"`/`"off"` from then on. Applies to both the manual and the startup check |
| Notify When a Long Task Finishes | ✓ under ☰ "Display" | `notify_done`, default `"on"`. Only while the screen is in the background (`document.hidden`), the end or failure of a sheet calculation that took 10 seconds or more and of a map cache download is announced once with a browser notification (`tellDone` in `app.js`). Permission is asked once, at the first long task after startup (Link picks a new port at every start, so the browser's permission does not carry over). Declining makes the screen send `"off"`. The "✓ Done" prefix on the window title ("⚠ Stopped" on failure) is shown regardless of this value and removed when the screen comes back to the front |

### File

Home for operations that **reach out to files or the OS** (implemented in `webui/files.py`).

| Item                | Description                                                              |
| ------------------- | -------------------------------------------------------------------------- |
| Open Project... / Save Project As... | Reads and writes `.rsproj` (Ctrl+O / Ctrl+S; `openProject` / `saveProject` in `app.js`) → [Project Files (.rsproj)](#project-files-rsproj) |
| Save Map Image / Save Profile Image | → [Saving — where and what](#saving--where-and-what) |
| Load Parameters...  | Turns **simulation parameters only** from a settings file into input changes (`sim_changes`; app keys are discarded) |
| Load App Settings... | Imports **only** the app keys of Display and Settings (language, theme, coordinate display, background, proxy) from a settings file (`settings.apply_many`) |
| Map Cache...        | Opens the Map cache panel at the bottom left of the map (`openMapCache`) → [Map cache](#map-cache) |
| Delete All Cache... | Deletes all downloaded DEM / map tiles (confirmed in the `#task` panel). Only when there are two or more DEM sources does it ask which sources to delete |

> **"Load Parameters" and "Load App Settings" are mutually exclusive in scope** — the former covers simulation parameters, the latter the Display and Settings items. **Neither writes the other's territory** (so opening someone else's file never flips your display language or network settings).

### Help

| Item        | Description                          |
| ----------- | -------------------------------------- |
| Open Documentation | `webui/docs.py`. Turns the manual (in the distribution) or this document (running from source) into HTML with `markdown`, serves it from the screen's server (`/docs/…` on `127.0.0.1`) and opens it in a separate Edge app-mode window on the right half of the screen, not maximized, so it can sit beside the app (in its own profile, `edge_profile_docs` next to the app's: with the same profile it is handed to the app window's Edge and inherits its maximized state). Bundled files the documents link to (`LICENSE` and so on) are served as plain text under `/docs/files/…` (an http window cannot open `file://`). If Edge cannot be started the URL goes to the default browser; if the HTML cannot be made, the `.md` opens in the OS's default app |
| Save Diagnostic Package... | `webui/support.py` lists in the `#task` panel what will go in before saving (environment facts selected by default; `results/` artifacts not), and `core/diagnostics.py` builds the zip. Names sent from the screen are accepted only if they are in that list → [Help section of the user manual](../docs/manual_en.md#help) |
| Check for Updates... | `core/update_check.py` asks GitHub Releases only when clicked (follows the proxy setting). Up to date, a newer version and failures all come back as one sentence in the `#task` panel. Never downloads or replaces anything |
| About       | Shows the version from `version.py` as one sentence in the `#task` panel |

### Notices at startup

`webui/notices.py`. Reports on translations and declaration files that failed to load, and a newer version found by the update check at startup, appear in **a dismissible band over the map** (they do not stop work and appear at every startup). The functions that build the text are pure, and the tests call them directly.

### Coordinate Format (DD / DMS)

**A notation (display) setting, not an input mode.** `coords.parse_pair` accepts both DD and DMS leniently and everything is normalised to DD before the calculation (values reaching `simulation.SimParams` are always DD).

The screen owns the rewriting of the fields (`reformatCoords` in `webui/static/app.js`), and it runs **on a notation switch, on loading app settings, and when a map pin is moved (written back in the chosen notation)**. On a notation switch or a settings load, **only the TX and RX end points of the Condition Explorer Base row** are rewritten (the single-link fields moved into that row), and **unreadable input is left as typed** (not being reformatted is itself the sign that it was not read). ⚠️ Coordinates in the Multiple Paths table and the Relay Path points are not rewritten (they are kept as typed, and `webui/sheets.py` converts them to types when running and saving).

### Proxy Settings

If DEM tile retrieval requires an HTTP proxy (e.g. on a corporate network), enter it in **Proxy URL** under ☰ ▸ Settings...:

```
http://proxy.example.com:8080
```

- It takes effect as soon as it is confirmed (`dem.set_proxy`, and the remembered terrain is dropped) — no restart required
- Leaving it blank reverts to OS proxy settings (system settings / environment variables)
- `truststore` integration with the Windows certificate store is also active to handle corporate SSL inspection
- If the elevation server is entirely unreachable with no proxy set, the run **aborts on consecutive failures** and says so, instead of quietly finishing on flat terrain

---

## Map

<img src="images/shot_map.png" width="600" alt="Map with pins on the transmit and receive points and the path between them; dragging an end pin enters its coordinates">

There is exactly one map, at the top right of the screen, shared by all three workspaces (`webui/static/app.js`, Leaflet). No separate window opens. The core simulation works without the map; the map is a convenience for entering input and looking at results.

- **Path lines and pins**: each item in the workspace's table is drawn as a line from its transmit point to its receive point, colored by its verdict. The item selected in the table is drawn thicker, and clicking a line on the map selects that row in the table. Condition Explorer draws a single line, since every item shares the same path. Once every item is in and the set of coordinates has changed, the map zooms to fit them all (after a point was placed from the map, only when they no longer fit in view: `shouldFit`). Lines use `bubblingMouseEvents: false`, so clicking one only selects its row and does not reach the map click below. Pins built from the workspace input (`draftPins`, `makeDraftPin`) show placed points before the calculation finishes and can be dragged. **One computation is requested when you let go** (terrain is fetched only once an endpoint is settled): while dragging, the cell text (table cells are found with `cellInputOf`) and the result lines ending at the grabbed point move (in Multiple Paths only the selected item's line, told apart by `line.item`); on release a table posts with `markDirty(0)` and the Condition Explorer's Base row (the input set) with `placeEnd`. During a drag `drawSheetLines` does not redraw and `sheetBusy` stops the poll from swapping in the workspace input, so the row or point being dragged never becomes a stale copy
- **Path-name badges and small T/R** (Multiple Paths only): `drawSheetLines` adds `addPathName` (a permanent Leaflet tooltip outlined in the verdict colour) to each line and `addEndMarks` (`.pin.mini`, transmitter filled, receiver hollow, clicking selects the row) to the ends of rows that are not selected. `declutterNames` checks overlaps, keeping the selected row's badge first and the others in table order, and hides the ones that overlap (recounted on `zoomend`). Relay Paths has numbered point pins and Scenario has one line, so neither shows badges. The saved map image (`report_map.render_paths_map`) already drew badges for up to 16 lines and filled/hollow dots for transmitter/receiver
- **Placing points from the map** (`onMapClick` dispatches by workspace): Condition Explorer writes the table's Base row endpoints (`placeOnBase`, i.e. the input set's `start` / `end`). Multiple Paths writes the selected row (`placeOnRow`); with no row selected it adds and selects a row, and when both ends are set the menu also offers "Add a row with TX here" (`webui_map_new_row`). Rows added from the map take the `h_tx` / `h_rx` of the last row in the table (or of the input set when there is none) (an empty height turns the row into ERROR at once and no line is drawn; rows added with the button stay empty). Relay Path (`placeWaypoint`) fills the first point with empty coordinates, otherwise appends one; an empty height becomes the input set's `h_tx` for the first point and `h_rx` for the others. At the limit (`MAX_WAYPOINTS`) it shows `webui_map_point_limit` in `#sheet-note`. Writes to a table post the whole workspace input, the same way as typing (`markDirty(0)`)
- **Linked with the profile**: hovering over the profile marks that spot on the map. The other way round, hovering over a line on the map (the line of the item selected in the table) shows that spot on the profile
- **Basemap**: switched in the box at the top right (pale map, aerial photo, and any basemap added through a declaration file). The choice is saved in the `basemap_layer` setting, and the saved map PNG uses the same background. Tiles are fetched through the local server (`/tile/` in `webui/server.py`) and kept in the cache. Attribution that must be shown appears at the bottom right of the map

### Map cache

☰ ▸ File ▸ **Map Cache...** opens a small panel at the bottom left of the map (`openMapCache` in `app.js`; the content is `webui/map_cache.py`). The panel is modeless: you move the map with it open to decide the area. **The area is the part of the map visible now** (no tool to draw an area — the owner's choice of 2026-12-06).

<img src="images/shot_map_cache.png" width="600" alt="The Map Cache panel open at the bottom left of the map: a switch for the overlay with its colour legend, the number of areas visible and how many are cached, and the buttons to download, re-download and delete; on the map, the cached area is painted in colour and outlined in blue">

| Endpoint | Role |
| --- | --- |
| `/api/cache/form` | The panel's labels, the DEM sources (a choice is offered only when there are two or more) and the color legend of the fetched layers |
| `/api/cache/overlay` | One sentence with the visible area count and how many are fetched, plus the rectangles of fetched cells and their outline (asked again on the map's `moveend`; older answers are dropped by generation) |
| `/api/cache/ask` | One confirming sentence for fetch / re-download / delete (area count and a size estimate). Over the limit it refuses with 422 |
| `/api/cache/start`, `progress`, `cancel` | Runs fetch / re-download on a single background thread (`CacheJob`), reports progress, cancels. A second job while one runs gets 409 |
| `/api/cache/delete_area` | Deletes the fetched tiles in the visible area (409 during a fetch, so tiles are never deleted while being fetched) |

- 🔴 **The limit `MAX_AREAS` = 500 areas** (the unit cell is one zoom-14 tile for GSI; about 50 km square). Only areas newly fetched count (re-download counts all). The old screen had no such limit; this keeps design principle ④ (consideration for external APIs) as a number
- The fetch itself is `core/dem_prefetch.py` (tiles already present and **readable** are not fetched again; re-download bypasses the cache). To keep network modules off the startup path, `dem_cache` and `dem_prefetch` are imported inside the functions
- Closing the panel does not stop a fetch; reopening it shows the progress or the finishing sentence (handed over only once). If it finishes while the screen is in the background, it goes through the long-task notice (`tellDone`)
- To delete the whole cache, use ☰ ▸ File ▸ **Delete All Cache...**

---

## The Shared Parts of the Screen (Left Column, Top Bar, Profile)

<img src="images/shot_profile.png" width="720" alt="Multiple Paths screen: the radio and environment fields and the link budget of the row selected in the table in the left column, the verdict in the top bar, the map at upper right, and the terrain profile of the selected row at lower right">

At the first start (no earlier input) the **Multiple Paths** workspace opens with one default path in its table (from then on `webui/session.py` brings back the tables and the workspace as they were closed; `empty` in `webui/sheets.py`: a row copying the input set's endpoints and antenna heights, `default_row`). Link 1.0 stage 11j dropped the Single Link workspace (a single link gives the same result as one row of Multiple Paths). A `.rsproj` saved from Single Link (a file without a table) is opened by `project_io.load` as one Multiple Paths row built from the file's endpoints. **There is no Run button.** When you change a field in the left column, the screen waits a moment (`DEBOUNCE_MS`) and sends only the changed field to the server (`/api/inputs`); an edit to a table sends the whole workspace input; the computation thread (`webui/worker.py`) then recomputes with that version of the input. Until a row is selected, the profile's place shows a sentence saying that results update as you type (`webui_auto_calc`). This section covers the parts shared by the three workspaces.

### 1. The input fields in the left column

The order and wording of the fields have one source, `_FORM` in `webui/server.py`; the screen (`webui/static/app.js`) only lays them out. The left column is titled **Common settings** (`webui_common_settings`) on the same line as ☰: its values are the ones the table's blank cells take over. A blank cell shows the current value it takes over in faint text (`showInherited`; a cell's `data-inherit` names the input-set key) and follows when the left column changes. A cell filled in on a row (an override) does not change.

| Group | Fields |
| --- | --- |
| Radio Settings | Frequency (MHz), TX power (dBm), TX / RX antenna gain (dBi), sensitivity (dBm) |
| Environment | Environment category (Urban / Suburban / Rural / LoS), vegetation height (m), rain rate (mm/h) |
| Details | Diffraction model, terrain resolution, DEM source (shown only when two or more sources can be chosen) |

- The endpoints and antenna heights are not in the left column (not in `_FORM`): the table rows, the relay points and the Condition Explorer's Base row carry them. The Base row's four cells (`base_ends` in `sheet_spec`) write the input set's `start` / `end` / `h_tx` / `h_rx` (`baseCell`, the same path as a left-column field). Coordinate cells accept decimal degrees or degrees-minutes-seconds ([Coordinate Format (DD / DMS)](#coordinate-format-dd--dms)); the coordinate columns show a format example in faint text only while empty (the column's `hint` in `sheet_spec`)
- The environment category's tooltip (`tip_env_type`) says it is **the user's assumption** about the surroundings and that "LoS" is not a line-of-sight check over the terrain
- Each field's tooltip gives its range. A value outside it does not go on to the computation; the top bar shows "Waiting for input" with a one-sentence reason (the check is `config.validate_config`; ranges are in [Input Parameters](#input-parameters))
- There is no Rician K field. The value stays in the input set (`webui/state.py`) and is kept when a project file is read or written
- **Terrain resolution** has three levels: High ~4 m px / Medium ~8 m px / Low 20 m spacing. ⚠️ **The level names the size of the pixel the samples are placed on**, not *which elevation data is read* (elevations always come from **the finest layer available**, whichever level you pick). The pixel is 3.3-4.4 m across depending on latitude, hence the "~". **You pick only the level; the app resolves the points.** "High" and "Medium" place a sample **wherever the path crosses a DEM pixel edge or a line joining pixel centres**, and read the elevation **interpolated** from the surrounding pixels (a 3.x file opened with calculation profile `v1` places them on pixel edges only, without interpolation). Either way the samples are **not evenly spaced** and the count follows from the path's length, bearing and latitude ("Low" alone keeps a 20 m even spacing and, as the *coarse but fast* level, skips pixels). On an extremely long path whose count hits the upper limit, "High" and "Medium" fall back to even spacing too. Default: Medium

The **Link Budget** table under the fields lists, **for the row selected in the table**, the terms from EIRP through total loss, RX level and sensitivity to margin, in the order they are added and subtracted (rows are `_BREAKDOWN`; values are the numbers of the same name in each workspace item, `worker._item_fields`; a Condition Explorer item uses the RX gain and sensitivity with that condition's overrides applied). The Distance table is the selected row's too (`showRowReadouts` in `app.js`). Both are empty until a row is selected; while computing, the previous values are drawn faded, to show they are not those of the current input. Pointing at the EIRP, FSPL and margin rows shows a short explanation (`_BREAKDOWN_TIPS`).

### 2. Fetching terrain and computing

There is one computation thread. One pass is: "take a copy of the version, check it, terrain, compute, publish it as that version's headline".

1. **Terrain**: when the key built from the endpoints, samples, level and DEM source (`engine.terrain_key`) matches the terrain on hand, nothing is fetched again. Otherwise `engine.fetch_terrain` fetches an elevation for each sample (fetched tiles stay in the disk cache). If an input that changes the terrain key arrives during a fetch, the old fetch is cancelled; when only fields that do not affect terrain change, the fetch finishes and the computation uses the latest input
2. **Computation**: `engine.calculate` is pure computation on top of the terrain and never touches the network. Changing an antenna height or the transmit power does not fetch terrain again, so the verdict comes back at once

When the elevation server cannot be reached, the top bar shows "No terrain" with a one-sentence reason (the app does not quietly compute over flat terrain).

> **Date of the terrain data**: cached tiles are not fetched again, so the acquisition date carried on the terrain (`TerrainProfile.dem_acquired`) is not the run date but **the date the tiles the elevations were read from were saved on this PC** (the cache file's modification time, `dem.tile_acquired_date`). When the path spans several dates it is a range from oldest to newest. Computing this value never touches the network. To recompute with fresh tiles, use Re-download in the [map cache](#map-cache), or delete them with Delete All Cache under ☰ ▸ File, and let it compute again.

### 3. The verdict in the top bar

The bar at the top of the right column is **the summary of every item in the workspace**; its words are headed by the workspace's name for it (`webui_band_all_batch` "All routes", `_scenario` "All conditions", `_multihop` "All sections"), so it is not mistaken for the selected row's verdict. Once every item is in, it shows the overall word (OK / REVIEW / NG / ERROR) and the count for each word (`verdict.aggregate`, `verdict.counts`). Select a row in the table and it shows that row's margin at the default assumptions, its spread across the assumptions and the assumptions that would flip a REVIEW (the server writes the text; `worker._item_fields` copies them from `_verdict_fields`). If any samples had no elevation data and were computed as 0 m (at sea or outside Japan), or fell on invalid DEM pixels, the bar also gives their count. The calculation profile in use (normally `v3`; `v2` when a Link 1.0 file is open; `v1` when a 3.x file is open) is always shown on the right of the bar. For `v1` and `v2` it also says how that method differs from the current one. 🔑 **The verdict in the bar is only ever one computed from the input now on screen.** While computing, it shows "Updating the verdict…" with the fetch progress, and no old verdict is left standing.

### 4. The profile

The terrain profile of the row selected in the table is drawn on a canvas at the bottom right (`drawProfile` in `app.js`; the shapes come from the server's `webui/profile.py`, built from the same lines as the report). The left of its heading shows "Selected: (row name)" (`webui_profile_selected`) and that row's verdict (`showProfileTitle`).

| Element | Description |
| --- | --- |
| Terrain | The ground with earth curvature correction (filled from the bottom) |
| Vegetation | The vegetation height above the ground |
| Line of sight | A dashed line joining the tips of the TX and RX antennas |
| 1st Fresnel zone | A band of ±F1 around the line of sight at each sample |
| Bars at both ends | The TX and RX antennas (from the foot to the tip) |

Hovering shows the distance and ground elevation at that spot, and marks the same spot on the map ([Map](#map)).

### 5. Screen size and keyboard

The premise is that nothing is cut off within the usable height of about 990 px on an FHD screen.

- **Dividers**: two, between the map and the lower part and between the table and the profile (in `index.html`; `makeSplit` in `app.js`). Drag one, or focus it and use the arrow keys. A minimum width is kept on both sides. The accessible names and tooltips are `webui_split_lower` and `webui_split_sheet`
- **Fixed columns**: the tables that carry results (built with `withResults`, which adds verdict, margin and RX level after the name) keep their first four columns at the left when scrolled sideways (`pinned` in `gridTable`; `pinColumns` measures the heading widths into the table's variables; `.grid.pinned` in `style.css`). Old results are faded by laying the background color over them, not with `opacity` (so cells scrolled under the fixed columns do not show through)
- **Selecting rows**: Tab stops only on the selected row, or the first row when none is selected (`markRows`). ↑↓ move to the next row when a row has focus, or to the same column's cell in the next row when a cell has focus (`onSheetKey`). Focus entering a cell is enough to select its row, and the profile follows (`itemRow`)
- **Screen readers**: table cells are named "row name, column name" (`webui_cell_label`, `labelRow` / `labelCells`); the profile is one sentence with the selected row's name, verdict and distance (`webui_profile_alt`). The verdict is read out from an invisible sentence only when the bar's word is settled (`sayBand`; progress counts while computing are not read)
- **Units in column headings**: `withUnit` appends them in brackets (dB and dBm for the result columns; for Condition Explorer overrides and the sweep's From / To, `_AXIS_UNITS` in `server.py`; the `scn_axis_*` labels, which also appear in reports, are not changed)

### 6. Carrying input around

The input you had when you closed the app **comes back at the next start** (`webui/session.py`). The radio and environment fields go to `radiosim_conf.json` through `config.save_sim`; the Multiple Paths, Condition Explorer and Relay Path tables and the open workspace go to `radiosim_session.json` in the same folder. It writes only when the input version has advanced, checks once a second, and writes once more on close. The last keystrokes before closing (inside the 0.3 s wait, or still awaiting a reply) are sent when the screen closes (`pagehide`) with `keepalive` (`sendUnsentOnLeave`). A `keepalive` body is limited to 64 KiB in all, so the fields go first in a send of their own, and a Multiple Paths table too large to fit sends only its edited rows (`batch_rows` in `/api/inputs`, refused when the row count differs). The calculation method (`calc_profile`) does not carry over (it is a property of the file, so the next start uses the default). To keep your work in a file, use **Save Project As...** under ☰ ▸ File ([Project Files (.rsproj)](#project-files-rsproj)); to take only the conditions from another settings file, use **Load Parameters...** in the same [File](#file) menu. For saving results, see [Saving — where and what](#saving--where-and-what).

---

## Usage — Multiple Paths

<img src="images/shot_batch.png" width="720" alt="Multiple Paths screen: a table with one path per row, each returning its verdict (OK / REVIEW / NG), margin and RX level after the run; the selected row's line is drawn thicker on the map and its profile is shown below">

Choose **Multiple Paths** in the workspace switch at the top right and a table appears under the map. Editing the table waits a moment, then sends the workspace's whole input (`sheets` in `/api/inputs`); every row is fetched and computed one at a time (`engine.run_paths`). Results come back to the three columns right after the first column (verdict, margin, RX level) as each row finishes, and once every row is in, the top bar shows the overall word and the count for each word. Select a row and the top bar also shows that row's margin at the default assumptions, its range across the assumptions and the assumptions that flip it (the table's Margin is the value at the default assumptions).

### Design: one set of common input, rows carry only the paths

The radio and environment fields are one set shared by all three workspaces (the left column). The left column has no endpoint or antenna height fields (each row carries its own), and its fields are the common settings for every row. A row whose frequency or gains are blank inherits the common settings. The table keeps the text exactly as typed (`webui/sheets.py`) and converts it to types only when running and saving.

### Input Methods

**Manual entry**: type the ID, coordinates, antenna heights, frequency, TX / RX gains and note into the table's cells. The table shows the 9 CSV columns (`_BATCH_SHOWN`); the measurement columns are kept but not shown.

- **+ Add Row**: adds a blank row at the end (its ID follows the numeric IDs already present)
- **× Delete**: deletes the selected row (the last one if none is selected)
- **Examine in Scenario** (`rowToScenario`): sends only `start`, `end`, `h_tx` and `h_rx` of the selected row (`spec.base_ends`) to the input set (like the base row, from `pending` through `flush`) and moves to Scenario. Empty cells are not copied. The values only a row holds (`ROW_OVERRIDES`: `freq`, `gain_tx`, `gain_rx`, `feeder_loss_db`, `env_class` — the first three change the calculation; the last two are measurement records and do not) do not go into the base; when present, `webui_to_scenario_rest` is shown in `#sheet-note`. The note is tied to the workspace with `wsNote`, so a poll answer that briefly switches back does not erase it. The button is the same `targetButton` as Delete (names its target, cannot be pressed with no row selected)
- **Import CSV**: reads a CSV and replaces the table (`/api/batch_csv`). A header error is shown in one sentence above the table

⚠️ **An error in a row makes only that row ERROR**; the other rows are computed (`sheets.batch_plan`). The one-sentence error is kept on the row, and selecting the row shows it where the profile goes.

#### CSV Format

Required columns: `id, start, end, h_tx, h_rx`

Optional columns: `freq, gain_tx, gain_rx, note, meas_dbm, meas_method, feeder_loss_db, env_class`

```csv
id,start,end,h_tx,h_rx,freq,gain_tx,gain_rx,note,meas_dbm,meas_method,feeder_loss_db,env_class
path01,"34.54, 132.41","34.53, 132.40",30.0,10.0,2400,12.5,8.0,Main link,-78.5,spot,2.1,suburban
path02,"34.55, 132.42","34.52, 132.39",20.0,15.0,,,,Sub link,,,,
```

- `start` / `end` take the form "lat, lon" and must be enclosed in double quotes
- `freq` / `gain_tx` / `gain_rx` fall back to the common settings when omitted (they are **per-link identifying attributes** that may differ per path). Environment category, rain rate and diffraction model are set once in the common settings
- Older CSVs without `gain_tx` / `gain_rx` columns still load as they are (backward compatible; gains inherit the common settings)
- Column names are **case-insensitive and ignore surrounding spaces** (`ID,Start,…` loads fine). `id` values must be unique **case-insensitively** (`p01` and `P01` are rejected as duplicates)
- `meas_dbm` / `meas_method` / `feeder_loss_db` / `env_class` are optional columns for matching field measurements (the single source of the columns is `CSV_COLUMNS` in `core/batch_csv_schema.py`; the values read land on `batch.PathRow` attributes). `core/residuals.py` computes the layered residual statistics (environment class × band × distance band); the report that tabulates them is Pro's Multiple Paths summary report (Pro also uses `compute_layered_stats(exclude_spot=True)`, which leaves spot measurements out of the statistics). `meas_method` is expected to be `spot` or `mean`. **These can only be recorded at measurement time**, so see the manual's ["Recording field measurements"](manual_en.md#recording-field-measurements) for the user-facing procedure

### Map and profile

The map draws a line from each row's transmit point to its receive point in the verdict's color, and selecting a row draws it thicker. Clicking a line on the map selects that row, and the profile of the selected row alone is fetched from the server (`/api/profile`; the profiles of all rows are not carried in the headline).

### Cancelling a run

🔑 **When the input version moves on during a run, every running item is cancelled and the run starts again on the new version** (even a one-character edit to the table would leave every running item with a result from the old input). This is a different rule from the Condition Explorer terrain fetch's "cancel only when the terrain key differs".

---

## Usage — Condition Explorer (Compare / Sweep)

<img src="images/shot_scenario.png" width="620" alt="Condition Explorer comparison view: one path under four conditions of differing frequency and gain, with the verdict and margin side by side and only the last condition NG">

Choose **Condition Explorer** in the workspace switch at the top right. It is the workspace that **takes one fixed path and digs into it under different conditions**; the path is the table's Base row endpoints and antenna heights (the input set's `start` / `end` / `h_tx` / `h_rx`, which `SimParams(inputs)` picks up as they are), and the computation lives in `core/scenario.py`. For the step-by-step operation see [manual_en.md](manual_en.md) — what follows is the implementation side.

- **Terrain is fetched once.** Condition Explorer runs `scenario.evaluate()` on the terrain of the base endpoints. When the terrain key is the same nothing is fetched again, so re-running the conditions never re-downloads DEM (which is exactly how this workspace is used). Evaluation is pure computation, so every item is gathered and published in one go
- **A condition is a delta.** `Condition` is an override dict on top of the base, and `scenario.OVERRIDABLE` is the single source of the fields that may be overridden. **Coordinates and terrain resolution are not in it** (comparing paths themselves is what Multiple Paths is for). Compare allows up to `MAX_COMPARE_CONDITIONS` items
- **The base endpoints are the table's Base row**. On the "Base" row at the top of the compare table you type the TX / RX coordinates and the TX / RX antenna heights (written to the input set); its other cells only mirror the left column. The sweep table carries the same Base row at its top (not an item, so its result cells stay empty). A blank in a condition follows the base, and the blank shows the base value in faint text
- **Compare and sweep share one computation path.** The switch above the table picks compare (base plus conditions) or sweep (one axis, N points). A sweep holds only the axis, start, end and point count; `conditions` in `webui/sheets.py` lowers it into a list of `Condition`s via `linspace_values()` → `sweep_conditions(axis, values)` and passes that to `evaluate()`. Axes are `SWEEP_AXES`; the point count is capped by `MAX_SWEEP_POINTS`. **Only the input construction branches**; evaluation and the result types (`ScenarioRun` / `ScenarioPoint`) are single
- **Validation precedes the fetch.** `validate_base()` rejects bad base values before the fetch (failing after the fetch throws away the user's wait). Conditions validate themselves in `Condition`
- **One line on the map.** Every item shares the same path, so the map draws a single line (in the selected item's word color, or the overall word's color when nothing is selected). Every profile shares the same terrain; only an antenna height override changes the lines
- `run_scenario()`, which runs from the fetch through to the reports (declaring the weights of fetch, computation and deliverables with `Phase` / `Phases` to report progress), still lives in `core/scenario.py`. The new screen does not use it

---

## Usage — Relay Path

<img src="images/shot_multihop.png" width="620" alt="Relay Path screen: three waypoints (transmit, relay, receive) with the verdict, margin and RX level returned per section in the table">

Choose **Relay Path** in the workspace switch at the top right. It assumes **regenerative relaying** (receive, then transmit again), so each section gets its own independent link budget. The model lives in `report/multihop.py` and the run in `webui/worker.py` (computes the sections one at a time and gathers them into a `MultiHopRun`). The route ID (when empty, `multihop_path` in `webui/sheets.py` gives `P1-P{number of points}`; calculation, saving and export all go through it. It is not built from the point names because the ID is still checked against the 3.x rule — letters, digits, `_` and `-`, up to 12 characters, since 3.x used it as an output folder name. Link itself creates no results folder) and note sit above the tables; below them are the waypoint table (name, coordinates, height) and the per-section settings table (frequency, TX / RX gains; blanks inherit the common settings).

- **A route is a point list plus a connection rule.** `MultiHopPath` holds a list of `Waypoint`s and a per-section `HopRF`; sections are derived by `links(path)` (so the meaning of the ordering is not re-spelled everywhere). **Height belongs to the `Waypoint` only** — a relay has one antenna, so there is deliberately no way to give the RX height of the previous section and the TX height of the next different values. The cap is `MAX_HOPS` (waypoints: `MAX_WAYPOINTS` in `webui/sheets.py`)
- **Topology is declared in one place.** `TOPOLOGIES` lists chain and star, but **only `SUPPORTED_TOPOLOGIES` may actually run**. The read, write and run layers all consult that one declaration, and `require_runnable()` is the gate. The aggregates (`ok` / `worst` / `overall_margin`) carry **chain semantics**, so for anything other than a chain they stop rather than quietly return a number (a min over a star means nothing)
- **The run layer is the same as Multiple Paths.** `hop_rows(path)` lowers the sections into `batch.PathRow`s, and the computation thread feeds them to the same `engine.run_paths()` as Multiple Paths. ⚠️ **One section = one DEM fetch**, so the volume fetched scales with the number of sections (adjacent sections share an endpoint, so the tile cache does help). A malformed waypoint puts the whole chain into "Waiting for input" (unlike the per-row ERROR of Multiple Paths)
- **`batch.PathResult.status` is the single source of the verdict.** A section whose computation failed drops out of OK here. The overall margin is the tightest section's (the overall word comes from `verdict.aggregate()` below) — **losses are never summed**
- **`verdict.aggregate()` returns the overall word.** It uses the same words as a section, NG > REVIEW > OK, and **if any section is `ERROR`, so is the whole**. ⛔ Do not build the word out of the `run.ok` boolean — `ok` can only answer "did the chain close", so "could not be judged" collapses into "did not close" and disagrees with the section table and the way the counts are tallied
- **Adding or removing a waypoint must not shift the section settings.** "+ Add point" appends at the end; "- Remove relay" drops the relay point selected in the point table (a click on a row or focus in one of its fields selects it; the choice lives in the module variable `focusPoint` in `app.js` and survives a redraw; when none is selected, or an end point is, it drops the last relay point) **together with the settings of the section coming into it**. Section settings are held by position, so removing only the waypoint would shift the frequency and gains of the later sections by one — **the screen would still look natural while computing with another section's settings**
- **Relay points are meant to be placed, not moved around to explore.** Every move triggers a fresh fetch; sweeping heights or conditions is Condition Explorer's job

---

## Input Parameters

### Validation Ranges

| Parameter         | Min                            | Max     | Unit   |
| ----------------- | ------------------------------ | ------- | ------ |
| Frequency         | 1                              | 100,000 | MHz    |
| TX Power          | -30                            | 60      | dBm    |
| TX/RX Gain        | 0                              | 60      | dBi    |
| Sensitivity       | -130                           | -20     | dBm    |
| TX/RX Height      | 0                              | 500     | m      |
| Vegetation Height | 0                              | 100     | m      |
| Rician K-Factor   | 0                              | 30      | —     |
| Terrain Resolution | High / Medium / Low           | —       | —      |
| Rain Rate         | 0                              | 200     | mm/h   |
| Env Type          | Urban / Suburban / Rural / LoS | —      |        |
| Diff Method       | bullington / single            | —      |        |

---

## Calculation Models

### Earth Curvature Correction

Radio waves are refracted by the atmosphere and bend more than the Earth's curvature alone. This is modeled using the effective Earth radius factor K. This tool uses the standard atmosphere value (K = 4/3 ≈ 1.333) as a fixed internal constant.

```
Effective Earth radius  Re = R_earth × K  (K = 4/3, fixed)
Curvature correction   Δh(d) = d × (D - d) / (2 × Re)  [m]
```

| K value      | Meaning                                     |
| ------------ | ------------------------------------------- |
| 4/3 ≈ 1.333 | Standard atmosphere (value used by this tool) |
| K > 4/3      | Atmospheric duct (waves bend more strongly) |
| K < 4/3      | Sub-refractive conditions                   |

### Fresnel Zone

The 1st Fresnel zone radius (ITU-R P.526):

```
r₁(d) = √(λ × d₁ × d₂ / (d₁ + d₂))
```

When the 1st Fresnel zone is obstructed by terrain or vegetation, diffraction loss occurs.

### Diffraction Loss

#### Bullington Method (default, ITU-R P.526 4.5.1)

Replaces several obstacles with a single **equivalent knife edge**: two tangent lines are drawn from each end to the terrain point of maximum elevation angle, and their intersection becomes the obstacle. The standard correction term `(1 - exp(-Luc/6)) x (10 + 0.02 x d[km])` is then applied.

🔑 **Version 3.0 replaced the previous custom Deygout implementation with this** (history under Known Limitations). The reason was not accuracy but **continuity**: the old implementation counted obstacles, so **changing vegetation height or antenna height by 1 m could change the count and move the result by 84 dB** (raising an antenna by 1 m made the link 84 dB worse). The equivalent edge moves continuously as the terrain moves, so a change in the number of obstacles no longer makes the result jump. On a link where the vegetation height exceeds the antenna height, however, the diffraction loss still jumps by tens of dB for a different reason (see Known Limitations).

⚠️ **This does not claim compliance with ITU-R P.526 or P.452.** Only this one method from P.526 4.5.1 is implemented; the **spherical-earth term** added by the full method of P.452 4.2.1 (Delta-Bullington), clutter, and ducting are not included.

#### Fresnel-Kirchhoff Loss J(ν)

```
J(ν) = max(0, 6.9 + 20 × log₁₀(√((ν - 0.1)² + 1) + ν - 0.1))  [dB]  (ν > -0.8)
J(ν) = 0                                                          (ν ≤ -0.8)
```

#### Single Method

Applies J(ν) only to the maximum ν across all sample points. Fast, but it does not represent the combined loss of multiple ridges.

### Vegetation Attenuation

```
Intrusion depth(d) = clip(veg_top(d) - LoS(d), 0, vegetation height)
Weight(d)          = clip(intrusion depth / r₁(d), 0, 1)
Effective length   = Σᵢ [(weight(dᵢ) + weight(dᵢ₊₁)) / 2 × (dᵢ₊₁ − dᵢ)]
Veg Loss           = min(effective length × coeff, 45 dB)
```

> **The effective length is integrated over the actual distance between adjacent samples**
> (trapezoidal rule, `np.trapezoid(weight, d)`). Samples are not necessarily evenly spaced, so it is
> not computed as "sum of weights × a fixed spacing". Each end sample covers half an interval
> (corrected in 3.0).

> ⚠️ **The intrusion depth is capped at the vegetation height.** The thickness of vegetation the
> signal can pass through is at most the canopy height; anything beyond that is the ground itself
> blocking the line of sight, which the diffraction loss already accounts for.
> **A vegetation height of 0 m therefore always yields 0 dB** (corrected in 3.0).

| Frequency band  | coeff (`v2`/`v3`, Link 1.0 and later) | coeff (`v1`, the 3.9.x method) |
| --------------- | --------------------------------- | ------------------------------ |
| Below 1 GHz     | 0.20 × f^0.7                     | 0.12 × f^0.5                  |
| 1–6 GHz        | 0.20 × f^0.7                     | 0.20 × f^0.7                  |
| 6 GHz and above | 0.35 × f^0.9                     | 0.35 × f^0.9                  |

> ⚠️ **Link 1.0 (calculation profile `v2`) changed the coefficient below 1 GHz.** The separate branch below 1 GHz
> (`0.12 × f^0.5`) was dropped; the 1–6 GHz formula is used below 1 GHz as well. The ITU-R P.833 measurements
> (106 MHz–2.1 GHz) fall on a single curve (`0.194 × f^0.70`) that is practically the 1–6 GHz formula, so there was no basis
> for switching formulas at 1 GHz (the switch made the coefficient jump by a factor of 1.67 across 1 GHz).
> **Vegetation loss below 1 GHz is larger**: running the 32 verification paths at 922 MHz with a 3 m vegetation height,
> the 15 paths with vegetation loss gain +0.00 to +14.87 dB (median +6.04 dB); the 2 paths at the 45 dB cap do not move.
> ⚠️ **The 6 GHz boundary is unchanged** (there are no measurements on the far side of it). Links at 6 GHz and above with a
> vegetation height entered carry the note "the value jumps at that boundary (unverified)" under "Assumptions and scope of this result" in the verdict bar (`veg_discontinuous` in the CSV `scope_notes` column). Project files saved by
> 3.x open with `v1` and keep the 3.9.x coefficients.

### Environmental Loss

```
Env Loss = base + slant_dist × dist_c
```

> ⚠️ **Shadowing-derived quantities (F1 obstruction ratio, diffraction loss) are not included.**
> Terrain blocking the line of sight is already expressed by the diffraction loss; folding it into
> the environmental loss as well would double-count it (removed in 3.0).

| Environment | base | dist_c | min | max  |
| ----------- | ---- | ------ | --- | ---- |
| Urban       | 10.0 | 1.20   | 6.0 | 30.0 |
| Suburban    | 6.0  | 0.80   | 3.0 | 30.0 |
| Rural       | 4.0  | 0.50   | 2.0 | 25.0 |
| LoS         | 2.0  | 0.30   | 1.0 | 15.0 |

### Rain Attenuation (ITU-R P.838-3)

```
γ_R = k × R^α  [dB/km]
Rain Loss = γ_R × d_slant
```

Rain sensitivity at 2.4 GHz is very low (≈ 0.1 dB/km at 100 mm/h). Practical impact begins above 10 GHz.

### Gaseous Attenuation (ITU-R P.676-13 Annex 2)

```
γ_total = γ_O₂ + γ_H₂O  [dB/km]
Gas Loss = γ_total × d_slant
```

### Link Budget

```
EIRP       = P_tx + G_tx                             [dBm]
FSPL       = 20×log₁₀(d) + 20×log₁₀(f) - 147.55   [dB]
Total Loss = FSPL + Diff + Veg + Env + Rain + Gas   [dB]
P_rx       = EIRP + G_rx - Total Loss               [dBm]
Act Margin = P_rx - Sensitivity                     [dB]
Status     = OK (≥ 0 dB) / NG (< 0 dB)                 ← v1 (the 3.9 method)
             v2, v3: REVIEW if varying the assumptions flips it; ERROR if any terrain sample failed to download
```

---

## DEM Retrieval Logic

### Data Sources

| Layer ID      | Resolution           | Zoom | Coverage                      |
| ------------- | -------------------- | ---- | ----------------------------- |
| `dem5a_png` | 5 m (airborne LiDAR) | 15   | Urban areas, mountain regions |
| `dem5b_png` | 5 m (photogrammetry) | 15   | Wider coverage than dem5a     |
| `dem_png`   | 10 m (base map)      | 14   | Nationwide                    |

Layers are tried in order: `dem5a_png` → `dem5b_png` → `dem_png`. If a higher-priority layer returns 404, a missing-data pixel `(128, 0, 0)`, or a pixel of exactly 0 m `(0, 0, 0)`, the next layer is used. The area prefetch uses the same rule to decide which lower layers to download or keep. A normal prefetch also reads the cached 5 m tiles at positions without a 10 m tile and re-examines them under the same rule (from 3.8). This fills in the lower layers that an area prefetched before 3.7 may lack under exactly-0 m pixels.

### Caching Strategy

- **Tile prefetch**: At simulation start, all tiles within the TX/RX bounding box are pre-downloaded to the disk cache (supports offline use and speeds up batch processing). **Only while the built-in GSI source is selected**; a declared DEM source skips it (range download and force re-download in Cache Management cover every source from 3.6)
- **Memory cache**: Tiles stored in process memory (key: `(layer_id, xtile, ytile)`)
- **Disk cache**: Tiles saved to `terrain_cache/{layer_id}/{xtile}/{ytile}.png`, persists across sessions. From 3.6, DEM sources added via a declaration file are kept separately under `terrain_cache/external/{source_id}/{definition hash}/{layer_id}/…` (`DEM_EXTERNAL_SUBDIR` in `core/dem.py`, so they cannot collide with built-in names)
- **Terrain cache**: If TX/RX coordinates, sample count, resolution level and DEM source match a previous run, DEM retrieval is skipped entirely. Deleting or force-refetching cached tiles advances an invalidation epoch (`_cache_epoch` in `core/dem.py`); entries from an older epoch are not used, and a result whose fetch overlapped an epoch change is not stored

---

## Saving — where and what

Link does not write to a results folder (`results/`). Each press of a save tool writes one file to the place the user chooses. The content is built on the Python side (`webui/exports.py`, `webui/project_io.py`).

On Windows, the Python side (`webui/native_files.py`) also shows the dialog and writes the file. The screen (`saveTextFile` in `webui/static/app.js`) asks `/api/file/pick_save` to show the Windows save dialog and hands the content to `/api/file/write`. Opening works the same way: `/api/file/pick_open` shows the Windows open dialog and reads the file. Edge's file API is not used there because an Edge with organization policies can block the file API, downloads and file selection dialogs separately (on an organization-managed PC, no file could be saved at all). The dialog's owner is the Link window (with the foreground window as owner, switching to another app right after clicking would freeze that app until the dialog closes). Outside Windows, Edge's save dialog (`showSaveFilePicker`) is used, and when that is not available, the file is written as a download.

Anything slow to build, such as the map image, asks for the save location first and builds afterwards (`pickThenSave`), because Edge can open its save dialog only within a few seconds of the click. If the build fails, nothing is written (with Edge's save dialog, the empty file created at the chosen location is removed). The saved location, or the reason a save failed, appears in the notice area at the top of the right column.

| Tool | Where | File written (default name) | Built by |
| --- | --- | --- | --- |
| **Open Project...** / **Save Project As...** | ☰ ▸ File (from any workspace; Ctrl+O / Ctrl+S) | `.rsproj` (the default name comes from the project name) | `webui/project_io.py` → [Project Files (.rsproj)](#project-files-rsproj) |
| **Save Results CSV** | Right end of the table's tools | Multiple Paths: `summary.csv` (a single link is one row); Relay Path: `hops.csv`; Condition Explorer: `scenario.csv` (columns in the output contract below) |
| **Save KML** | Right end of the Multiple Paths table's tools | `summary.kml` of every row. Relay Path and Condition Explorer have no KML |
| **Save selected row KML** | Right end of the Multiple Paths table's tools | `path.kml` of the row selected in the table (terrain, line of sight, Fresnel zone, obstructed spans) via `/api/sheet/kml` with `{"item": n}` (`item` of `exports.sheet_kml`). A row that could not be computed, or a number outside the table, gives 409 + `webui_no_path_kml` |
| **Save Map Image** | ☰ ▸ File | `map.png` (north up, lines in the verdict's color) | `exports.map_png` (Leaflet's picture does not hold its tiles in a canvas and cannot become a PNG, so the server renders it; nothing is saved if the background tiles cannot be fetched) |
| **Save Profile Image** | ☰ ▸ File | `profile.png` (the on-screen profile plus a line with the word and the margin, and a legend; the hover line is not drawn) | `saveProfilePng` in `app.js` (from the on-screen canvas) |

- **CSV, KML and the map image can be saved once the results for the input now on screen are all in.** While computing, while waiting for input, or before every item is in, nothing is saved and the notice area gives the reason in red (the server returns 409). For the profile image in a workspace, select a row first.
- Just before saving, any half-typed input (the 300 ms wait) is sent first, so that what is saved matches the values visible on screen.
- The diagnostic package (ZIP) is saved from [Help](#help) under ☰.

### Output column specification (the output contract) and its change policy

Spreadsheet formulas and roll-up scripts reference **column names and their order directly**. RadioSim therefore treats the **file name, column names, column order and value format of every machine-readable artifact as a contract**, governed by the following policy (written down in 3.0).

- **New columns are appended at the end only.** Existing columns never move (some readers address them by position).
- **Removing, renaming or redefining a column is announced one version ahead.** The announcement goes into both the CHANGELOG and this document (one alone does not reach a reader who only has the binary).
- **The value format (unit, decimals, clamping) is part of the contract too.** When a unit changes, the column name changes with it (e.g. `slant_km` → `slant_m` in 2.5), so an old formula fails loudly instead of reading the wrong number.
- **The file name is part of the contract.** When "what one row means" changes, we add a **new file** rather than new columns (e.g. the relay path writes `hops.csv` instead of pushing per-section columns into `summary.csv`).

⚠️ **This policy is not a promise never to change anything** — it is the road a change has to travel.

> 📣 **What changed in RadioSim Link 1.1** (no column changed):
> - **Input you start fresh is calculated with calculation profile `v3`** (the `calc_profile` column reads `v3`). It fixes the two items under "Accuracy" in "Known Limitations" below (vegetation near the ends, and ground reflection over uneven ground). `scope_notes` gains the values `veg_end_clear` and `reflection_off_plane`, and also `gain_off_boresight`, which appears under every method. Files saved by Link 1.0 still open with `v2`.
> - **How much the numbers moved**: the 31 verification paths were run with the Link 1.0 method (`v2`) and the Link 1.1 method (`v3`). Only the 5 paths whose vegetation height reaches the antenna height moved, and all 5 went from `REVIEW` to `OK` (diffraction loss fell to 0 dB on all 5, and the margin rose by up to +71.27 dB). The other 26 paths did not move.

> 📣 **What changed in RadioSim Link 1.0 (announced in 3.4–3.9.1, change policy 2)**:
> - **The `status` column now has four words** (`OK` / `NG` / `REVIEW` / `ERROR`). The column name, its position, and the 0 dB margin line between `OK` and `NG` are unchanged. What changed is which margin is held against that line. The notice said "OK if it holds even under pessimistic assumptions, NG if it fails even under optimistic ones"; in practice the verdict is decided from the margins of **every combination** of the varied assumptions. `OK` means **the link closes within the assumptions evaluated**; terrain resolution and DEM elevation error are not varied. A sample whose terrain fetch failed on the network makes the row `ERROR` (samples with no elevation tile — at sea or outside Japan — are computed at 0 m, and the verdict bar gives how many below it). The words are defined under "The four `status` words" below. **`ERROR` is not renamed.** If your code reads `status == "OK"` as a yes/no, handle `REVIEW` separately as "needs review" (treating everything other than `OK` as a failure drops links that a site check would confirm).
> - **Two columns were appended** (the calculation profile ID `calc_profile` and the input-settings hash `input_hash`). No existing column moved.
> - **A `scope_notes` column (the assumption stamps) was appended to `summary.csv`, `hops.csv` and `scenario.csv`** (an addition outside the advance notice; columns are only ever appended at the end, as the rules say). Its values are listed under "Assumption stamps (`scope_notes`)" below.
> - **The on-screen/report "Rice K factor" (current value) was removed.** It was a display-only estimate computed from the diffraction loss as `initial_k − diff_loss / 3`; the "3" had no cited basis, and with the product default (initial value 10) it read 0 on every path whose diffraction loss exceeded 30 dB (measured in 3.4). It was never used in the calculation, so no other number moves.
> - **Vegetation loss below 1 GHz is now larger.** This was not in the notice (the column contract does not change, so change policy 2 does not apply), but numbers move, so it is stated here. What changed and by how much is under [Vegetation Attenuation](#vegetation-attenuation). The way terrain elevation is read (interpolated between samples) and the ground-reflection range on terrain-blocked paths (no longer shown on paths that carry diffraction loss) changed as well.
> - **How much the numbers moved**: the 31 verification paths were run with the 3.9.x method (calculation profile `v1`) and the Link 1.0 method (`v2`). 13 paths moved to `REVIEW` (9 from `OK`, 4 from `NG`); none flipped between `OK` and `NG`. The margin moved on 28 paths, by more than 1 dB on 9 (the largest drop −13.32 dB from vegetation loss, the largest rise +11.62 dB from diffraction loss).
> - Project files saved by 3.x open with the 3.9.x method (`v1`) (→ [Project Files (.rsproj)](#project-files-rsproj)).

> 🔴 **Changed in 3.9 (announced in 3.8)**: **The minimum supported Python version, for running from source, rose from 3.11 to 3.12.** This has no effect if you use the packaged exe. `numpy` moved from 2.4.4 to 2.5.3 at the same time. We compared the calculation results and the output CSVs before and after the update and confirmed that not a single value changed (the comparison is `experiments/numeric_parity_probe.py`).

⚠️ **Free-text columns (`note` / `error` / `label`) are prefixed with `'` when the value starts with `=` `+` `@` and similar**, so spreadsheets do not evaluate them as formulas. Values that read as numbers (a negative margin, for instance) are written as they are.

**The four `status` words** (calculation profile `v2` and `v3`): the status is decided not by the single margin computed under the default assumptions, but by the margins of every combination of varied assumptions. What is varied: vegetation height (±30% of the value entered), area class (up to the neighbouring class), the diffraction method (single and Bullington) and how diffraction loss and vegetation loss are combined (their sum or the larger of the two), in every combination, each combination also taken at both ends of the ground-reflection swing (the cancelling side and the reinforcing side; the ground reflection is not varied on an obstructed path, nor, under `v3`, on a path flagged as having uneven ground at the reflection point — `reflection_off_plane` in `scope_notes`); plus one run, under the default assumptions, with missing land pixels of the elevation data filled from their neighbours.

- `OK` = **the link closes within the assumptions evaluated** (margin ≥ 0 dB in every combination). Terrain resolution and the error of the DEM elevations are not varied, so they are not covered.
- `NG` = margin < 0 dB in every combination.
- `REVIEW` = **the result flips with the assumptions** (it closes under the default assumptions but fails in the worst combination, or fails under the defaults but closes in the best one). A site check is recommended.
- `ERROR` = no status could be given (the calculation or the artifacts failed, or some terrain samples are missing because fetching them failed).
- `margin_db` and the other numbers are always the values under the default assumptions, whatever the word.
- Code that reads everything other than `OK` as a failure will also drop the `REVIEW` links. Treat `REVIEW` separately, as “check”.
- Calculation profile `v1` (the 3.9.x method, used when an older project without a calculation profile is opened) decides `OK` / `NG` from the default margin alone, as 3.9.x did, and never gives `REVIEW`.

**Assumption stamps (`scope_notes`)**: the assumptions and scope that apply to the row's result, written as the names below joined with `;` (for example `dem_surface;env_empirical;ground_reflection;earth_k_fixed;resolution_low`). The names are the same in every display language. They carry the same content as "Assumptions and scope of this result" in the verdict band on screen. Empty on rows where the calculation did not run.

| Name | Meaning |
| --- | --- |
| `dem_surface` | Elevations are a bare-earth model (no buildings or trees). Always present |
| `veg_uniform` | The vegetation height entered is applied as one value along the whole path (when the vegetation height is above 0) |
| `veg_end_clear` | Vegetation within 30 m of either end is not counted as a diffraction obstacle, only as vegetation attenuation (a rule-of-thumb clearing around the antennas; calculation profile `v3`; when the vegetation height is above 0) |
| `env_empirical` | Environment loss is an empirical figure for the chosen area class. Always present |
| `ground_reflection` | The received level leaves out ground reflection (two-ray interference). Always present |
| `reflection_off_plane` | The ground at the reflection point departs from the line joining the ground at the two ends by at least the lower antenna height, so the ground-reflection range cannot be estimated and the verdict does not vary it (calculation profile `v3`; on that link only) |
| `gain_off_boresight` | The gain entered is used as the boresight value. Present when an end with 8 dBi or more sees the other end 3° or more above or below horizontal (the gain in that direction can be lower, so the received power may read high) |
| `earth_k_fixed` | The effective earth-radius factor is fixed at the standard-atmosphere 4/3. Always present |
| `diff_bullington` | Diffraction uses Bullington (reads low where ridges are well separated; no spherical-earth term) |
| `resolution_high` / `resolution_medium` / `resolution_low` | The terrain resolution step ("low" uses 20 m spacing and skips DEM pixels) |
| `rain_zeroed` / `rain_extrapolated` | Rain attenuation taken as 0 dB below 1 GHz / extrapolated beyond the coefficient table (40 GHz) |
| `gas_zeroed` / `gas_extrapolated` | Gas attenuation taken as 0 dB below 1 GHz / outside its valid range (1-350 GHz) |
| `veg_extrapolated` | The vegetation coefficient is extrapolated outside its defined range (1-6 GHz) (calculation profile `v1`) |
| `veg_discontinuous` | The vegetation coefficient switches to a different formula at 6 GHz and above, and the value jumps at that boundary (calculation profile `v2` and `v3`; unverified) |
| `diff_veg_serial` | Shadowed stretches are charged both diffraction loss and vegetation attenuation (the total reads high; unverified) |

#### `summary.csv` (Multiple Paths — **one row per path**)

| Column | Unit | Meaning |
| --- | --- | --- |
| `id` | — | Path ID (the `id` of the input CSV) |
| `status` | — | Status (`OK` / `REVIEW` / `NG` / `ERROR`; see “The four `status` words” above) |
| `freq_mhz` | MHz | Frequency |
| `gain_tx_dbi` | dBi | TX antenna gain |
| `gain_rx_dbi` | dBi | RX antenna gain |
| `h_tx` | m | TX antenna height |
| `h_rx` | m | RX antenna height |
| `rx_dbm` | dBm | RX level |
| `margin_db` | dB | Margin (RX level − threshold) |
| `fspl_db` | dB | Free-space path loss |
| `diff_db` | dB | Diffraction loss |
| `veg_db` | dB | Vegetation attenuation |
| `env_db` | dB | Environmental loss |
| `rain_db` | dB | Rain attenuation |
| `gas_db` | dB | Gaseous attenuation |
| `total_loss_db` | dB | Total loss |
| `slant_m` | m | Slant distance (integer) |
| `f1_pct` | % | F1 obstruction (**clamped at 100%**) |
| `note` | — | The note from the input CSV (free text) |
| `error` | — | Why it failed; empty for a path that succeeded |
| `f1_depth_x` | ×F1 | F1 intrusion depth — how many F1 radii the obstruction reaches into the zone (**not capped**). When `f1_pct` reads 100, `1.00` means *exactly* full obstruction while `2.50` means it reaches 2.5 F1 radii past the line of sight |
| `samples` | points | How many terrain samples were taken for this link. It is **derived per row** from the resolution level and the path, so it differs from row to row within one CSV. Note that on "high" and "medium" the samples are **not evenly spaced** (they sit where the path crosses a DEM pixel edge or a line joining pixel centres — pixel edges only under `v1` — except when the count hits the upper limit; "low" keeps a 20 m even spacing), so **the individual spacings cannot be derived from this count** (only the average spacing can be approximated, as `horiz_m ÷ (samples − 1)`); the pixel size that actually applies is stated under "Assumptions and scope of this result" in the verdict bar |
| `horiz_m` | m | Horizontal distance between the two ends (integer). `slant_m` includes the antenna-height and elevation difference, so use this — not `slant_m` — for effective spacing (`horiz_m ÷ (samples − 1)` is still only an approximation for resolution levels whose samples are not evenly spaced) |
| `dem_fail_pct` | % | Share of terrain samples where the DEM fetch failed because of a network problem or an unexpected error (such as a tile that could not be decoded) (**not capped**). Legitimate sea-level (0 m) values and points where GSI simply has no data (404 — sea, outside Japan) are not counted |
| `calc_profile` | — | Calculation profile ID (`v3` is the Link 1.1 calculation method, `v2` the Link 1.0 one, `v1` the 3.9.x one). Empty on rows whose input could not be resolved |
| `input_hash` | — | Hash of the input settings (text starting with `i1-`). The same value means the same inputs that determine the calculation. It leaves out the calculation profile and the terrain (the same settings can give different numbers once the elevation data is re-fetched). Empty on rows whose input could not be resolved |
| `scope_notes` | — | The names of the assumptions and scope that apply to the row's result, joined with `;` (see "Assumption stamps (`scope_notes`)" above). Empty on rows where the calculation did not run |

⚠️ **A row may carry numbers even when `status` is `ERROR`** — the calculation went through and only the artifacts (graph, report) failed to be written. The `error` column says what is missing.

#### `hops.csv` (Relay Path — **one row per section**, N rows per path)

| Column | Unit | Meaning |
| --- | --- | --- |
| `group_id` | — | Path ID (the same value on every section of that path) |
| `hop_index` | — | Section number (starts at 1) |
| `hop_id` | — | Section ID |
| `from` | — | Name of the waypoint the section starts at |
| `to` | — | Name of the waypoint the section ends at |
| `status` | — | Status of the section (`OK` / `REVIEW` / `NG` / `ERROR`; see “The four `status` words” above) |
| `freq_mhz` | MHz | Frequency |
| `gain_tx_dbi` | dBi | TX antenna gain |
| `gain_rx_dbi` | dBi | RX antenna gain |
| `h_tx` | m | TX antenna height |
| `h_rx` | m | RX antenna height |
| `rx_dbm` | dBm | RX level |
| `margin_db` | dB | Margin |
| `slant_m` | m | Slant distance (integer) |
| `f1_pct` | % | F1 obstruction (**clamped at 100%**) |
| `error` | — | Why it failed; empty for a section that succeeded |
| `f1_depth_x` | ×F1 | F1 intrusion depth — how many F1 radii the obstruction reaches into the zone (**not capped**). When `f1_pct` reads 100, `1.00` means *exactly* full obstruction while `2.50` means it reaches 2.5 F1 radii past the line of sight |
| `samples` | points | How many terrain samples were taken for this section. It is **derived per section** from the resolution level and the section (its length, bearing and latitude), so it differs between sections of one route |
| `dem_fail_pct` | % | Share of terrain samples where the DEM fetch failed because of a network problem or an unexpected error (such as a tile that could not be decoded) (**not capped**). Each section fetches its own terrain, so this differs between sections |
| `calc_profile` | — | Calculation profile ID (`v3` is the Link 1.1 calculation method, `v2` the Link 1.0 one, `v1` the 3.9.x one). Empty on rows whose input could not be resolved |
| `input_hash` | — | Hash of the input settings (text starting with `i1-`). The same value means the same inputs that determine the calculation. It leaves out the calculation profile and the terrain (the same settings can give different numbers once the elevation data is re-fetched). Empty on rows whose input could not be resolved |
| `scope_notes` | — | The names of the assumptions and scope that apply to the row's result, joined with `;` (see "Assumption stamps (`scope_notes`)" above). Empty on rows where the calculation did not run |

⚠️ **Losses are never chained across sections** (a regenerative relay receives and transmits anew). The overall status takes the heaviest section status in the order `NG` > `REVIEW` > `OK`, and it is **`ERROR` whenever any section could not be judged (`ERROR`)** (the screen shows `ERROR` as well).

#### `scenario.csv` (Condition Explorer — **one row per condition**, one per point in a sweep)

| Column | Unit | Meaning |
| --- | --- | --- |
| `label` | — | Condition name (the axis value in a sweep) |
| `axis_value` | — | The condition name in compare mode (same value as `label`), or the axis value in a sweep |
| `status` | — | Status (`OK` / `REVIEW` / `NG` / `ERROR`; see “The four `status` words” above) |
| `rx_dbm` | dBm | RX level |
| `margin_db` | dB | Margin |
| `total_loss_db` | dB | Total loss |
| `fspl_db` | dB | Free-space path loss |
| `diff_db` | dB | Diffraction loss |
| `veg_db` | dB | Vegetation attenuation |
| `env_db` | dB | Environmental loss |
| `rain_db` | dB | Rain attenuation |
| `gas_db` | dB | Gaseous attenuation |
| `f1_pct` | % | F1 obstruction (**clamped at 100%**) |
| `slant_m` | m | Slant distance (integer) |
| `freq_mhz` | MHz | Frequency used for this condition |
| `p_tx_dbm` | dBm | TX power |
| `gain_tx_dbi` | dBi | TX antenna gain |
| `gain_rx_dbi` | dBi | RX antenna gain |
| `sens_dbm` | dBm | Threshold |
| `h_tx` | m | TX antenna height |
| `h_rx` | m | RX antenna height |
| `veg_h` | m | Vegetation height |
| `rain_mmh` | mm/h | Rain rate |
| `env_type` | — | Env type |
| `diff_method` | — | Diffraction model |
| `f1_depth_x` | ×F1 | F1 intrusion depth — how many F1 radii the obstruction reaches into the zone (**not capped**). When `f1_pct` reads 100, `1.00` means *exactly* full obstruction while `2.50` means it reaches 2.5 F1 radii past the line of sight |
| `axis` | — | Name of the sweep axis (e.g. `freq_mhz`); empty in compare mode |
| `dem_fail_pct` | % | Share of terrain samples where the DEM fetch failed because of a network problem or an unexpected error (such as a tile that could not be decoded) (**not capped**). The condition explorer fetches terrain once and holds it fixed while varying conditions, so **every row carries the same value** |
| `calc_profile` | — | Calculation profile ID (`v3` is the Link 1.1 calculation method, `v2` the Link 1.0 one, `v1` the 3.9.x one). Empty on rows whose input could not be resolved |
| `input_hash` | — | Hash of the input settings (text starting with `i1-`). The same value means the same inputs that determine the calculation. It leaves out the calculation profile and the terrain (the same settings can give different numbers once the elevation data is re-fetched). Empty on rows whose input could not be resolved |
| `scope_notes` | — | The names of the assumptions and scope that apply to the row's result, joined with `;` (see "Assumption stamps (`scope_notes`)" above). Empty on rows where the calculation did not run |

⚠️ Sweeping `freq_mhz` / `h_tx` / `h_rx` / `veg_h` still puts a same-named fixed column (e.g. `freq_mhz`) alongside `axis_value` — they mean different things: `axis_value` is the value being swept, while the fixed column is **the actual value used for every parameter in that row**.

#### `terrain_profile.csv` (Single Mode — **one row per terrain sample**)

⚠️ **The save actions of the Link screen do not write this file** (the CSV for a single link is one row of the multi-path `summary.csv`). The writer, `_save_terrain_csv` in `core/simulation.py`, is still there, and the output-contract check pins its columns.

| Column | Unit | Meaning |
| --- | --- | --- |
| `Distance_m` | m | Horizontal distance from the TX site (0.1 m resolution) |
| `Elevation_m` | m | Elevation, raw — before the earth-curvature correction (0.01 m resolution). **A sample that could not be fetched because of a network problem or an unexpected error (such as a tile that could not be decoded) is an empty cell** (announced in 3.2, applied in 3.3 — rule 2; `dem.get_elevation` returns `nan` only when `network_failed()` is true; the flag is raised on an unexpected exception too). ⚠️ **`0.0` is not always sea level** — a sample where every layer ran out on 404 (sea, outside Japan) and a pixel with missing data also return `0.0`, and `elev_source` still carries that source's `source_id`. The empty cell and `elev_source` distinguish only those failed fetches |
| `elev_source` | — | Where this sample's elevation came from: the `source_id` returned by `dem_sources.resolve()`. Two values are reserved — `gsi_dem` (the built-in GSI DEM) and `unavailable` (network problem or unexpected error) — and samples from a user-declared external source carry that source's `source_id` (the value set is open) |
| `calc_profile` | — | Calculation profile ID (`v3` is the Link 1.1 calculation method, `v2` the Link 1.0 one, `v1` the 3.9.x one). Empty on rows whose input could not be resolved |
| `input_hash` | — | Hash of the input settings (text starting with `i1-`). The same value means the same inputs that determine the calculation. It leaves out the calculation profile and the terrain (the same settings can give different numbers once the elevation data is re-fetched). Empty on rows whose input could not be resolved |

⚠️ **The row count is exactly the number of terrain samples taken for that run** (derived from the resolution level and the path).

⚠️ **Under calculation profile `v1`, "high" and "medium" produce a staircase** (unless the count hits the upper limit on an extremely long path, where they fall back to even spacing). Under `v1` elevation is constant inside one DEM pixel, so each pixel the path crosses contributes **two rows — where the path enters it and where it leaves**. Distances are written at 0.1 m resolution, so **two neighbouring rows can show the same distance** (a different elevation on the second one is the pixel boundary). `v2` and `v3` interpolate elevations, so there is no staircase (and the spacing is still uneven). "Low" stays evenly spaced.

---

## Project Files (.rsproj)

A format that bundles **the whole input set** into one JSON file. It is read and written from **Open Project...** / **Save Project As...** under ☰ ▸ File (Ctrl+O / Ctrl+S). The file's shape and the rules for reading and writing it belong to [`project.py`](../report/project.py) (headless); moving between it and the screen's input is handled by `webui/project_io.py`. The round trip with the screen is a JSON string, and the save path writes the file (on Windows, Link itself shows the Windows save dialog and writes it; see [Saving — where and what](#saving--where-and-what)).

### What it bundles

| Section | Contents |
| --- | --- |
| `meta` | Project name and free note (Link's screen has no field for them; the values of an opened file are carried over when saving) |
| `params` | The values of the input fields in the left column (coordinates always DD) |
| `batch` | Multiple Paths rows (keyed by `PathRow` attribute names, not CSV column names) |
| `scenario` | Condition Explorer's condition set (**kept as the on-screen strings**) |
| `multihop` | Relay Path's list of waypoints and per-section RF |
| `calc_profile` | The calculation profile ID (`v3` / `v2` / `v1`) |

**Never included**: results (that is the job of the save tools), app settings (theme / language / proxy / coordinate format), window position and size. App settings are excluded so that opening someone else's project cannot switch your language or proxy the moment it opens; both the reader and the writer go through `config.select_sim`.

### Compatibility rules

- `schema_version` is **a single integer for the whole document** (no per-section versions).
- **Unknown keys are ignored, missing keys fall back to defaults, and a newer version is rejected** (the same style as `config.load_config`).
- `app_version` / `saved_at` are stamps and are **never used to decide how to read the file**.
- Values that are not readable numbers (NaN / Inf) are never written (no non-standard JSON is produced).
- **The calculation profile is opened as the file has it and written back as it is.** A 3.x file with no calculation profile opens as `v1` (the 3.9.x method) and stays `v1` when saved again. A Link 1.0 file (`v2`) likewise opens as `v2` and stays `v2`. A newly started input, and the input restored from the last session, use the default, `v3` (`calc_profile.DEFAULT_PROFILE`; restoring does not carry a method over). The method is not a field on screen; it is held separately from the input set.

### How saving and opening work

- **Saving**: a workspace with unreadable values (Multiple Paths rows, relay waypoints) is left out of the save on its own, and a warning appears in the notice area (being able to save mid-input comes first, and nothing is dropped silently). A table with no rows and a relay with no waypoints are not written as sections at all.
- **Opening**: the input and the three workspaces are **replaced all together** (nothing of the previous input is left). Input field keys missing from the file get their defaults, and sections missing from the file become empty workspaces (the exception is a file saved from the Single Link workspace: `project_io.load` makes one Multiple Paths row from its endpoints). A file that cannot be read (a newer format, or broken contents: `ProjectError` in `report/project.py`) changes nothing, and the reason is shown in red in the notice area. Half-typed input from just before opening is discarded (so that old half-typed input does not overwrite the file just opened).

---

## Architecture

### Layer Structure

![RadioSim Link layer structure: a one-way dependency from webui/ (the screen — local HTTP and Edge) to report/ (the headless layer that produces output) to core/ (the foundation — calculation, data and configuration), listing the modules of each layer with their role.](images/architecture_en.svg)

**The figure is generated — do not edit the SVG by hand.** Both `docs/images/architecture_en.svg` and `architecture_ja.svg` are written from a single table in `buildtools/architecture_figure.py` (bands → cards → rows of module / Japanese role / English role). Every coordinate, card size and the figure size are computed, and text widths are estimated with an upper bound measured over the candidate fonts, so a long role widens the card instead of running past it. The build tools are not part of the distributed binary; use the repository.

When you add a module, add a row to the table and regenerate:

```powershell
& "$env:RADIOSIM_PYTHON" buildtools/architecture_figure.py
```

`tests/test_docs_consistency.py` fails if an SVG differs from the generator's output (a hand edit, or a table change you forgot to regenerate), if any text runs into the next one or past its box, and if the figure misses a module. If you change the fonts in the table, run `buildtools/architecture_figure.py --measure` on Windows, paste its output into `_ASCII_EM`, and run the tests there (the font check is skipped on CI, which has no Windows fonts).

---

## Development Environment

Dependencies are declared in **two files** (the third row below belongs to the separate field-measurement helper):

| File | Contents | Ships in the binary? |
| --- | --- | --- |
| `requirements.txt` | Runtime dependencies (numpy / matplotlib / requests …) | **Yes** |
| `requirements-dev.txt` | Testing and static analysis (pytest / pytest-cov / pyright / ruff / bandit) | **No** |
| `requirements-field.txt` | pyserial, used by the field-measurement helper (`apps/field`) to open the serial port. Not needed by the tests (CI does not install it) | **No** (separate app) |

They are separate because mixing development tooling into the runtime dependency list risks bundling it into the distribution (`buildtools/build_link.py` copies the dependencies in `requirements.txt` into the distribution's `vendor\`). **Both are pinned** to the versions the gates were green against; an unpinned `requirements.txt` would mean the release was built with whatever versions were newest that day.

```bat
rem 1. Create the virtual environment (preferably outside any cloud-synced folder:
rem    a venv bakes in absolute paths, so syncing it is useless on another machine).
rem    ⚠️ Create it from a Python that bundles Tk 9 (see the build Prerequisites). If the
rem    first python on PATH has Tk 8.6, build.bat stops in that venv. Name the Python
rem    version through the py launcher, and first confirm that Tk reports 9.0
py -3.15 -c "import tkinter; print(tkinter.TkVersion)"
py -3.15 -m venv D:\dev\radiosim\venv

rem 2. Install both dependency sets at their pinned versions.
rem    PYYAML_FORCE_LIBYAML=0: the PyYAML that bandit uses has no wheel for Python 3.15
rem    and is built from source, so keep it from building the C extension (no C
rem    compiler needed; CI does the same)
set PYYAML_FORCE_LIBYAML=0
D:\dev\radiosim\venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt

rem 3. Declare that interpreter as the single environment used for both
rem    verification and builds (reopen the shell afterwards)
setx RADIOSIM_PYTHON D:\dev\radiosim\venv\Scripts\python.exe
```

`tests/test_env_consistency.py` verifies that the versions actually installed in the interpreter running pytest match the pins in `requirements.txt`, so drift fails the suite the moment it appears.

Once declared, **launch the app with that interpreter too**:

```powershell
& "$env:RADIOSIM_PYTHON" -m webui
```

Launching with a different interpreter logs a warning (to the log file and stderr) and **continues** — it does not stop. Two interpreters can share the same Python version while differing in library versions, so "it started" is not evidence that the environment matches. The warning never appears where the variable is not declared, nor in the distribution (`is_packaged()`).

## Testing

**Run tests with the declared interpreter (`RADIOSIM_PYTHON`).**

```powershell
& "$env:RADIOSIM_PYTHON" -m pytest tests/ -v
& "$env:RADIOSIM_PYTHON" -m pytest tests/ --cov
```

> ⚠️ **Do not use a bare `python -m pytest`.** A different interpreter drifts from
> the pins in `requirements.txt`, so **the versions you verified stop matching the
> ones that go into the exe** (`build.bat` always builds with the declared
> interpreter). If `RADIOSIM_PYTHON` is set and you start pytest with another
> Python, `tests/conftest.py` stops the run and explains why. **Nothing happens
> where the variable is unset** (CI, a fresh clone), so `python -m pytest` is fine there.

> 🖥 **Declare `RADIOSIM_HEADLESS=1` where there is no display.** The checks that
> measure the real size of the text baked into figures stop when the Windows fonts
> cannot be loaded: **with the declaration they skip, without it they fail.**
> Skipping on a machine where the product should run turns a run that *checked
> nothing* into a green one (observed in the old-screen era, 2026-08-07: 106 of 112
> GUI tests skipped, exit code 0). A full run in a declared environment does not
> leave the display-run stamp either. A full run also **fails when more than 25%
> of the tests skip**, whatever the reason.

### One command for post-change verification (`dev-check`)

`bandit` and `git diff --check` are needed alongside `pytest`, so there is a single
entry point that runs them together.

```powershell
# Everything, with the same coverage gate as CI (to confirm the whole tree by hand)
& "$env:RADIOSIM_PYTHON" buildtools/dev_check.py

# While iterating — state the scope explicitly
& "$env:RADIOSIM_PYTHON" buildtools/dev_check.py --tests tests/test_multihop.py
```

- **This is not the pre-commit gate.** The Claude Code hook
  (`tools/qa-hook/pre-commit-gate.mjs`) picks, on every `git commit`, either an
  island's tests or the full suite depending on what the change touches, and
  before `git push` always proves the whole tree green. Passes are recorded
  against the content that was tested, so a full pass on the same content is not
  run again; and when the only change since the last full pass is the version
  line (`APP_VERSION` in `core/version.py`), both the commit and the push run just
  the tests that read the version string. Before either, it first runs the
  real-data checks of the ledger, roadmap and memory (`test_claude_hooks.py -k
  test_real_`, about 2 s), so an issue marked done before its commit exists is
  caught at once instead of at the end of the suite. `dev_check.py` is the entry point
  you run by hand without that hook; its scope is decided by its arguments alone.
- **`ruff` and `pyright` are not run here.** `pytest` already runs both from inside
  `tests/test_repo_hygiene.py`, so invoking them again would run the same checks
  twice and split the target list across two places.
- **`tests/test_repo_hygiene.py` is always added, even to a narrowed scope** — the
  static analysis lives there, so dropping it means *going green without running a
  single static check*.
- **Changed files are only ever read to ADD gates, never to remove them** (touching
  `docs/` adds `test_docs_consistency.py`). Guessing which tests are "related" and
  dropping the rest creates a path that silently falls out of the run.
- **The coverage gate applies to full runs only.** On a partial run the layers you
  did not exercise count as 0%, so it would fail every time.
- Output is **one line per check plus an excerpt of whatever failed**. Use
  `--full-output` for the raw text.

### Configuration files for manual verification (`qa_fixtures/`)

In the portable layout, the user declaration files (`dem_sources.toml` /
`tile_sources.toml`) and user-added display languages (under `lang\`) are read
from next to `pythonw.exe`, i.e. `dist\RadioSimLink\`. That folder is rebuilt on every
build, so anything placed there by hand disappears each time. The **master copies
therefore live in `qa_fixtures/` and are deployed after the build**.

```powershell
& "$env:RADIOSIM_PYTHON" buildtools/deploy_qa_fixtures.py            # into dist\RadioSimLink\
& "$env:RADIOSIM_PYTHON" buildtools/deploy_qa_fixtures.py --repo     # when checking from source
& "$env:RADIOSIM_PYTHON" buildtools/deploy_qa_fixtures.py --appdata  # when checking the installed build
& "$env:RADIOSIM_PYTHON" buildtools/deploy_qa_fixtures.py --remove   # remove what was deployed
```

- ⛔ **Never called from `build.bat`.** Deploying mid-build would put the
  verification settings into the distributed zip and installer. Deploy only
  **after** the build has finished.
- The destination is **asked of the product code** (`core.config.USER_DEM_SOURCES_FILE`).
  Copying the path here would drift silently the day the product moves it. The
  language file (`qa_fixtures/lang/qa_fr.json`) goes under `lang\` rather than
  directly into the destination (the same place as `core.config.USER_LANG_DIR`).
- What each file is there to verify is in `qa_fixtures/README.md`. The masters hold
  **only valid declarations**; to check that errors are rejected, break a copy
  (broken masters would raise an error notice during every other check).
- `tests/test_qa_fixtures.py` **loads them through the product's own readers**. The
  declaration format moves with the versions; a stale master means *looking at a
  configuration mistake instead of the feature you meant to check*, and it
  **looks the same** — the selector simply does not appear.

### Test Suite

| File                       | Coverage                                                                        |
| -------------------------- | ------------------------------------------------------------------------------- |
| `test_models.py`         | Terrain profile, diffraction, vegetation, rain, gas, link budget                |
| `test_scenario.py`       | Condition explorer (single DEM fetch + N conditions, phase progress, non-mutating overrides, axis selection) |
| `test_multihop.py`       | Relay paths (waypoint-to-hop derivation, shared relay height, losses never chained, min aggregation, every layer refusing the same unsupported topologies) |
| `test_project.py`        | Project files (`.rsproj` round-trip, app settings never imported, missing section means "not held", newer schema rejected, corrupt files) |
| `test_field_session.py` | Measurement sessions of the field-measurement helper (`apps/field`): header round-trip, samples are append-only, the header is written atomically, endpoint positions accept both a session constant and a time series, time averaging and spatial averaging live in separate fields, raw values are never overwritten with converted ones, feeder loss is not folded into the conversion, a CLAS height is accepted only with a Fix solution, out-of-vocabulary values and an empty measurement-configuration ID are rejected |
| `test_field_aggregate.py` | Window aggregation and censoring in the field-measurement helper (`apps/field`): windows are cut on sequence numbers, a partly received window yields no value, a window that received nothing still exists as a row, spatial-slot boundaries come from the operator log (what was lost just before a move or the stop does not disappear, a slot that received nothing still gets windows, samples received while moving go into no window), windows never cross a settings or spatial-slot change, the mean is taken in the dB domain, the TX feeder loss is not counted twice, the batch CSV is written atomically |
| `test_field_recorder.py` | Recording and the command line of the field-measurement helper (`apps/field`): a frame split across serial reads is not lost (any split gives the same messages and error counts), no session is created before the RX settings arrive but the raw bytes before that are kept, samples rebuilt from the raw log match what was written live, an unfilled template or another unit's calibration does not start a recording, a settings change ends the session, samples from another pair are not written, a session without a stop record is not exported silently |
| `test_field_mavlink.py` | MAVLink decoding in the field-measurement helper (`apps/field`): the wire field order follows type size rather than XML order, CRC_EXTRA is derived from the definition, a truncated payload is zero-filled, a frame that fails its CRC never becomes a sample, an unknown message id is skipped whole so the error count is not inflated, a cut-off tail is distinguished from corruption, the frame link sequence is never used as the measurement sequence number, and frames lost on the UART surface as censoring |
| `test_field_firmware.py` | The boundary between the measurement helper's (`apps/field`) firmware and PC side: the generated C header matches the definition XML; the golden frames embedded in the header decode on the PC side to their values (the firmware checks at boot that it can build the same frames); the golden values cannot hide a wrong field order or sign; nothing is sent before the self-test; the config is resent every second and the PC side does not stop recording on a resend, but does stop on a real change; no logs go over USB |
| `test_field_bench.py` | Stage-0 bench test and calibration files of the field-measurement helper (`apps/field`). Simulates two units and the RF path: roles are swapped by command so each attenuator step needs one knob turn for both directions; the relayed partner config is not mistaken for the unit's own; nominal inputs never produce a dBm calibration file; with power-meter readings the RX offsets and the TX output table (with its source) come out without re-measuring; leaks, missing dither and saturation are caught; losses on the way to the PC are not mixed with radio losses; the calibration file is copied by unit ID for the running setting; continuous transmit uses the measurement transmit path and its report format is read the same way on the PC; the probe measures both directions without asking the operator anything and fails samples lost on the USB separately from radio losses (a sequence reset is not counted); the firmware version is checked against the repository commit, and a version reported by the device is passed to git only when it is hex; a probe folder is never evaluated as a bench test |
| `test_field_monitor.py` | The `monitor` command of the field-measurement helper (`apps/field`), which only shows reception and writes nothing: losses are split into radio and USB (the gap in `seq` minus the gap in `sample_seq`); a sequence reset after a restart is not counted as a loss; a config is announced once and again when it changes, and only a TX config shows the output power; a quiet second says so and CRC errors are shown. Also the `settings` command that shows and changes a unit's settings: out-of-range values are stopped before sending; the role is sent last; the unit's own config is read, not a relayed TX config; a unit that acknowledges a change but keeps the old value is caught; a refusal from the unit is reported as is |
| `test_field_gnss.py` | The GNSS raw-data logger of the field-measurement helper (`apps/field`, `gnss log`): UBX frames are found in a byte stream mixed with NMEA and split across reads, and broken frames are counted; the version is queried before the outputs are set in the RAM layer only, and the folder is made only after an ACK (no folder on a NAK or silence); while logging, UART1 is raised to 115200 with NMEA off, no folder is made if the receiver does not answer at the new speed, and the speed is put back at the end (a receiver left at the logging speed by an earlier run is still found); bytes received before the header are kept, and the raw log equals the bytes received; missing RAWX epochs are counted, but a receiver restart is not; an unreadable message does not stop the logging |
| `test_field_ntrip.py` | NTRIP correction forwarding of the field-measurement helper (`apps/field`, `gnss log --ntrip`): the caster spec is read, and credentials are sent only with a user name; GGA is made from NAV-PVT and is not sent without a solution; RTCM 3 framing is checked against the published 1005 sample down to the CRC and the station position, and broken frames and false headers are counted without losing the next frame; the reply head (ICY, HTTP, source table, 401) is told apart, a refusal is reported with its reason and the client reconnects (the wait doubles, and resets after corrections arrived); silence drops the connection and a stop ends quietly; data reach the receiver in the order received, the same bytes are kept in the folder, and the password is written nowhere |
| `test_golden_links.py`   | Regression corpus: freezes every `LinkBudgetResult` field for the representative links in `tests/data/golden_links.json` (recomputed from stored real-DEM elevations, no network) plus the purity invariants A-1/A-2 rely on |
| `test_ground_reflection.py` | Ground-reflection (two-ray) amplitude envelope: applicability guard when the specular point sits too close to either end, and a regression that this module never changes the existing calculation path (3.4 step 4) |
| `test_model_preconditions.py` | Checks each model's preconditions (its domain of validity) against every link in the regression corpus. The current predicate: no ground-reflection envelope on a link with diffraction loss (a terrain-obstructed path). Known counterexamples are marked per link with a strict xfail carrying the issue ID, so fixing them turns into a red xpass. It also checks that the corpus contains both shapes, so the predicate is never vacuous |
| `test_assumptions.py` | Closed-world gate for the formula-precondition declarations. Every `core/` module has exactly one of `ASSUMPTIONS` (each precondition marked as checked at the entry, disclosed in the stamp, or open) or an entry in the formula-free list, and every function, constant, stamp key, test and issue ID a declaration names must exist. It also runs mutations (delete a declaration, change one character of a name, add a module) every time to prove the gate fires |
| `test_p526_reference.py` | Reference-case corpus (a check that is not self-regression). Compares only the diffraction formulas the product uses against values fixed outside the product: the J(ν) approximation against exact Fresnel-integral values at 11 points (tolerance 0.15 dB), and three single knife-edge hand calculations plus four synthetic Bullington (P.526 §4.5.1) profiles (tolerance 0.01 dB). It also checks that typical slips (a constant, the earth bulge, a sign) turn red (4.0 step 1) |
| `test_sensitivity.py`    | Perturbation re-run engine: every axis brackets the baseline, axes for inputs that are not in use stay absent, the diffraction/vegetation composition swap (sum vs. the larger of the two), multi-hop argmin flipping (3.4 step 4) |
| `test_residuals.py`      | Residual-vs-measurement calculation: band/distance-band edges, the direction of the feeder-loss correction, per-layer (env class × band × distance band) median/IQR/count, spot-measurement exclusion (3.4 step 5) |
| `test_simulation.py`     | DEM fetch (parallel, cache, error handling), calculation, save (report coords)  |
| `test_config.py`         | Input validation, config I/O (app/sim split), i18n key coverage                 |
| `test_dem.py`            | DEM decoding, tile fetch/prefetch, proxy/session, cache deletion/stats, coverage outline |
| `test_dem_bilinear.py`   | Calculation profile v2-and-later terrain reading (bilinear, 4 neighbours from the same layer, missing neighbours) plus its sample placement and fetch wiring |
| `test_dem_sources.py`    | DEM source declarations (URL template, decode-method dispatch, GSI/Terrarium/Mapbox Terrain-RGB formulas) |
| `test_tile_sources.py`   | Background map tile source declarations (URL/max_zoom/attribution validation, reserved IDs, duplicate display-name rejection) |
| `test_batch.py`          | CSV row validation, `_make_params` (per-row overrides and falling back to the base), obstruction segments, guarding CSV cells against formula injection |
| `test_report.py`         | KML generation (lon-lat order, obstruction), every deliverable face carries the handling section, deliverable text never explains with the "=" form |
| `test_report_map.py`     | Path map generation (lon/lat to pixel, bounding box, zoom choice within the tile cap) |
| `test_coords.py`         | Coordinate conversion (DD/DMS parse, format, roundtrip, hemisphere sign, errors)|
| `test_terrain_grid.py`   | Terrain resolution (level -> sample positions, level ordering, **no DEM pixel skipped in real tile coordinates and both chord edges sampled**, where the ceiling bites, a single place that resolves it, no numeric sample-count input) |
| `test_units.py`          | Distance display formatting (km -> m, digit grouping, raw values for CSV, arrays)|
| `test_version.py`        | Version string -> the Windows 4-number version (`core.version.version_tuple`). Checks the **ordering** a -> b -> RC -> final, so a final release never looks numerically older than its own RCs (the conversion used to live inside the spec, out of reach of any test) |
| `test_update_check.py`   | Check for Updates (`core/update_check.py`). Final-release users hear only of final releases, RC/a/b users also of RCs; drafts, unreadable tags and URLs outside the repository are dropped; rate limit / unreachable / unreadable are told apart; the how-to-install sentence follows the distribution. The startup check is off by default, runs at most once a day (the attempt date is saved before the query), stays silent when up to date or on failure, and a manual click while it is pending shows its answer. Include Pre-releases: untouched follows the current version, a choice wins over it, and it reaches both the manual and the startup query. Splitting the DEM-unreachable message into 3 keys leaves its text unchanged |
| `test_calc_profile.py`   | Calculation profile and the two hashes (every input accounted for, which inputs move the value and which do not, `.rsproj` read/write and old files, the last two CSV columns, the stamp on the reports) |
| `test_engine.py`         | The entry points into the calculation core (the synchronous fetch passes only the given arguments, the terrain carries the acquisition dates and per-sample status, items come back one at a time in order, one failure is folded, cancelling or an unreachable DEM stops the whole run) |
| `test_verdict.py`        | The single verdict point (four words, every combination of varied assumptions, REVIEW in both directions, ground reflection and filled invalid pixels, aggregation and counts, v1 keeps three words, the same colour key in every layer) |
| `test_output_contract.py`| Column spec of the artifact CSVs (the registry counts every writer, headers come from the contract, one value per column, the variable column of the explorer) |
| `test_runner_logging.py` | Background runs (explorer) log their failures **with a traceback** |
| `test_i18n_glossary.py`  | On-screen wording gate (checks the glossary in [glossary.md](glossary.md) — **bilingual: every rule carries its English counterpart, and each row's `定義` cell ends with an English sentence; the `en` column is the wording to use on screen** — against every i18n string: no avoided synonym reaches the screen, every listed term is actually in use, and the table does not contradict itself) |
| `test_i18n_key_duplication.py` | i18n key gate (**no two keys hold the same on-screen wording**; fixing only one of them would put two words on screen). Artifact wording — report HTML and plot images — is out of scope: aligning screen and artifact names belongs to the output-contract release |
| `test_i18n_external.py` | Gate for **user-supplied languages** (`lang/<code>.json`). **The rejection side is the point**: keys whose placeholders (`{n}` …) differ from English, keys unknown to English, artifact wording (`html_*` / `pl_*`) and non-string values are not applied, and the bundled `ja` / `en` cannot be overridden. Also checks that untranslated keys fall back to English and that one broken file does not stop the others. Includes **one test that demonstrates the `KeyError` you would get if the check were removed** — if that reason ever disappears, that test fails and says so |
| `test_layers.py`         | Layering gate (dependencies flow one way: webui -> report -> core; no import-time cycles; `core/` pulls no GUI toolkit or plotting library; no layer is empty, which would make the checks vacuous; public code never names the private layer on top (`radiosim_pro`), not even through string imports, and never holds its folder) |
| `test_failure_messages.py` | Failure dialogs are built from the shared **shape** (what happened / what to do next / details); the "what to do next" vocabulary stays closed; CSV import validation goes through i18n |
| `test_build_link.py` | Stop rules of the new UI's packaging tool (`buildtools/build_link.py`): reading pins, dependency closure, the `._pth` lines, the 4-number version, the `build.bat link` door sitting before the old UI's gates, and baking `icon.ico` from the logo/icon source (`webui/static/brand.svg`), plus the door for outside packages (`--package NAME=FOLDER` and `--entry`, which lets a layer on top borrow this tool) |
| `test_qa_fixtures.py`    | The manual-verification config files (`qa_fixtures/`) still load through the product's own readers, still satisfy the condition that makes the DEM-source selectors appear (at least one source besides the built-in one), and stay in sync with the file list the deployer (`buildtools/deploy_qa_fixtures.py`) copies |
| `test_dev_check.py`      | Gate for the verification runner itself (`buildtools/dev_check.py`). Detects a **hand-written gate table that has rotted and silently adds nothing**, and pins that a narrowed scope still picks up the static-analysis gate, that the coverage gate applies to full runs only, and that the output stays a summary |
| `test_paths.py`          | Write-target path resolution (config, results, log and DEM cache do not depend on the current directory; portable installs resolve to the legacy locations; static guard that the resolver is not re-implemented elsewhere) **plus test-run isolation** (tests never read the developer's real settings nor write into the repository: constants, default arguments and the open log handler) |
| `test_write_locations.py` | Migration to OS-standard write locations (%APPDATA% etc.), portable detection (`portable.txt`), staged Known Folder fallback (API failure → env var → default), and migration from the legacy layout (copy only, legacy files kept, new files never overwritten, cache excluded from migration) (3.1) |
| `test_smoke.py`          | Import smoke for all modules, the three layers (`core/`, `report/`, `webui/`) pull no tkinter + network-block gate self-check + static guard on thread creation rules (no ThreadPoolExecutor, daemon=True) |
| `test_webui.py`          | New screen (`webui/`): the headline shows only results of the current input version, unknown input keys are rejected, a terrain-affecting edit cancels the running fetch, HTTP refuses a foreign Host or a missing token, static files cannot escape their root |
| `test_webui_docs.py`     | New screen documentation viewer: bundled images inside the root are inlined as data URIs, links between documents point at the pages made alongside or at served bundled files, links that cannot open keep only their text, every reachable document is made and only listed names are served, pages declare `color-scheme: light` and carry a title, packaged builds open the manual and source runs the developer guide, without `markdown` the `.md` opens as is, a missing document says so |
| `test_webui_workspace.py` | New screen workspace inputs: one update bumps the version once whatever it changes, a bad shape is refused without changing anything, typing follows the old windows with the same error words, importing does not load `report`; workspace runs: published item by item with the aggregate and counts once complete, input errors refused before any fetch, any newer version cancels unconditionally, the scenario reuses the terrain of its base endpoints |
| `test_webui_session.py` | New screen input carry-over: the input set, the three workspace tables and the open workspace come back at the next start, app settings in the settings file are kept, nothing is written until the version advances, the calculation method is not carried, only a broken sheet is dropped, an unreadable file counts as none, a failed write does not stop the app, the entry writes once more on close |
| `test_webui_native_files.py` | Windows save/open dialog endpoints: the chosen path is written once, content over 1 MiB, closing the dialog does nothing, a second dialog gets 409, a dialog that cannot open / a failed write / an unreadable file is one sentence, no temporary file is left, UTF-8 with a BOM is read, the first state tells the page, the suggested name loses folders and bad letters, every function calling Edge's file API branches to the Windows dialogs first, the dialog's owner is the frontmost Link window and never the foreground window (no owner when none is found or the lookup fails) |
| `test_webui_project.py` | New screen `.rsproj` save and open: inputs and sheets survive the round trip, the same file the classic screen reads, coordinates in DD, an unreadable sheet is left out with a warning, a 3.x v1 file opens as v1 and saves as v1, the opened project name carries into the next save, an unreadable file is a 422 that changes nothing |
| `test_webui_exports.py` | New screen workspace results CSV: batch, relay and scenario rows and words match the screen table, a bad row is one ERROR row, a newer version hides the old results, the same bytes as the classic writer, a 409 until every item is done; KML for the batch sheet only, with OK / REVIEW / NG / Error folders and no line for a row without coordinates; the map image draws the same lines as the screen, is a 409 before the verdict and a 503 without a background |
| `test_webui_review_contract.py` | Decision point ② done condition: one link the real core judges REVIEW shows the same word, margin, counts, CSV status column and map line on the batch, scenario and relay sheets, and lands in the REVIEW folder of the batch KML; the REVIEW purple is the same in the screen CSS and JS, the reports and both KML files; the selected row's `summary.csv` row and `path.kml` carry the same REVIEW and purple (an error row gets no KML) |
| `test_docs_consistency.py` | Docs vs code consistency (section-level module/test/dependency enumeration)     |
| `test_env_consistency.py` | Runtime environment vs requirements.txt pins (all lines pinned, installed versions match) |
| `test_experiments_probes.py` | Static gate keeping the probes under `experiments/` in step with the product. Calls into `core`/`report` collected via AST must `bind` against the current signature, and a probe printing characters the default console cannot encode must rebuild `sys.stdout`. The probes are never executed here (their argument, data, network and hardware prerequisites differ too much for CI) — they are only read. The number of calls actually checked is asserted too, so the gate cannot pass silently |
| `test_env_facts.py`      | Gate for the environment-facts collection layer (`core/env_facts.py`). TX/RX coordinates embedded in the log or config are redacted (`start`/`end`, the log's `start=(…) end=(…)`, the DEM warning's `lat=… lon=…`); a proxy URL keeps its host but has its credentials masked; `collect()` returns the 5 keys shared by the stamp and the diagnostics ZIP |
| `test_diagnostics.py`    | Gate for the diagnostic package (`core/diagnostics.py`). Usernames in the storage-path list are masked; no artifact is included in the zip by default (only the ones explicitly picked land under `results/`); the zip is written atomically (no partial zip or leftover temp file on failure) |
| `test_repo_hygiene.py`   | Guard against files that must never be tracked (OneDrive sync-conflict copies, non-publishable classes, runtime logs, oversized files). Shares one decision path with `.git/hooks/pre-commit`, so commit time and CI enforce the same rule |
| `test_claude_hooks.py`   | Local dev hook (`.claude/`) issue-ledger parsing: state annotations, ID 000, archive placement, and done-item evidence (commit refs). **Skipped in CI** because the target is git-ignored (local pytest only) |
| `test_codex_review_tool.py` | Independent-review driver (`tools/codex_review/run.ps1`). Pins the **core of reviewer independence** (prompt read from a file, only the diff path and base substituted, `read-only` fixed, the raw answer written to a file before we read it) and the **claims the script must not make**: `-C` plus `read-only` do not narrow what Codex can read (measured with a canary), so an assertion to the contrary is banned — paired with a check that the honest disclosure has not been deleted |
| `test_autorun_tool.py` | Session relay (`tools/autorun/relay.ps1`), which reads the handoff note the previous session wrote and starts the next interactive session. Pins what we claim about it: the prompt is read from a file with only three slots, the session runs as a background interactive session that never skips hooks or permission prompts, the environment for the budget hook is passed both at launch and through the settings, and a handoff note with an incomplete header stops the relay before anything starts. Only the `-DryRun` plan is inspected (neither git nor claude is touched). ⚠️ **Skipped where `pwsh` is missing** |
| `test_qa_gate_cache.py`  | QA gate rerun-suppression cache (`tools/qa-hook/pytest-cache.mjs`): the key must track working-tree *content*, so any real change re-runs the suite and an unchanged tree does not. ⚠️ **Skipped where `node` is unavailable** (the target itself has been tracked since 2026-08-12) |
| `test_pre_commit_gate.py` | The commit-island decision in the pre-commit gate (`tools/qa-hook/pre-commit-gate.mjs`): one path outside the island falls back to the full suite, a rename counts its source path too, an empty change set is full, and no repo-wide scanner is missing from an island's test list. A change of the `APP_VERSION` line alone, on top of the last full pass, is proven by the tests that read the version string (for the commit and the push alike). The real-data preflight selects every `test_real_` test, and its refusal says "close issues after the commit" and "the `git add` in the same command did not run either". ⚠️ **Skipped where `node` is unavailable** |
| `test_commit_gate_scope.py` | What those islands actually declare. The `docs` and `qa-gate` islands must scope (a manual-only change lands in an island) without over-reaching (product code, the version string, language files and `conftest.py` all fall back to the full suite; the one exception, a change of the `APP_VERSION` line alone since the last full pass, belongs to `test_pre_commit_gate.py`). The `field` island claims only `apps/field/`; any other app under `apps/` falls back to the full suite. A changed test file that falls in an island still runs every `tests_walkers` entry. A commit of `core/`, `report/`, `webui/` and tests only runs the full suite minus the tools' tests that import no product code (`full_minus`); any other path falls back to the full suite, and a push is always full. The list holds only tools' tests, and a tools test that reads the real product tree is put back through `keep`. It also re-derives, from the tests' own source (AST), that no test reading a `docs/` file is missing from the island. ⚠️ **Skipped where `node` is unavailable** |
| `test_release_check.py` | The release-boundary advisory (`tools/qa-hook/release-check.mjs`) raises 🔴🔴 only when something is confirmed red or untested. The display-run stamp is keyed to the `tests/` content that was actually tested, so a run made just before a commit counts for that commit, and reverting a change after the run marks it untested again (the writer in `tests/conftest.py` and the reader in the `.mjs` are checked against each other in a scratch repository). A CI run still in progress is reported as running, not red, and the run is looked up on the current branch. ⚠️ **Skipped where `node` is unavailable** |
| `test_hook_shim.py` | The gate-hook shim (`tools/qa-hook/hook-shim.mjs`) passes the gate's exit 0 / 2 through unchanged and turns anything else (a conflict marker, a syntax error, a failed import, an interpreter that will not start) into exit 2 "the gate is broken". Only a re-entered Stop is reported instead of blocked. Every `.mjs` under `tools/qa-hook/` passes `node --check`. Locally, every blocking hook is wired through the shim. ⚠️ **Skipped where `node` is unavailable** |

### Independent review (showing the diff to an outside reviewer)

Green gates are a necessary condition, not a sufficient one. **Whoever wrote the code reads it for what it was meant to do**, which makes gaps in its guarantees structurally invisible to them. Before an RC or a release, hand the diff to an outside reviewer (Codex).

```powershell
& tools\codex_review\run.ps1 -Mode code -Base <previous tag>   # code
& tools\codex_review\run.ps1 -Mode docs                        # documents
& tools\codex_review\run.ps1 -Mode direction                   # direction (before starting a new version; non-blocking)
```

- The prompt lives in `tools/codex_review/prompt_*.txt` and is **never retyped per run**. Only the diff path and the base are substituted, so there is no opening through which to inject a viewpoint ("look at X").
- What goes over is the raw `git diff` output — never summarised or excerpted.
- The direction pass hands over the same material as the document pass (memory and the public documents); only the prompt (`prompt_direction.txt`) differs. It looks along three axes: whether the plans for the main product and its sibling products agree, whether current decisions risk backtracking later, and whether the project's direction is drifting.
- The answer lands verbatim in `.qa/codex_review/round<N>_<mode>_codex_raw.md` **before we read it**, so a summary can always be checked against the original.
- The reviewer cannot write (`-s read-only`). **Findings come from the reviewer, prescriptions from us** — it does not carry the project's design intent, so its prescriptions are often off.
- ⚠️ **`read-only` means "cannot write", not "can only read here"** (measured with a canary). The staging directory for the document pass makes the intended scope *explicit*; it does **not** guarantee that anything outside it stays hidden.
- The memory location can be declared with `RADIOSIM_MEMORY_DIR` (otherwise derived from the repository path).

---

## Known Limitations

### Accuracy

- DEM horizontal resolution (5–10 m for the built-in GSI DEM; a declared DEM source may be coarser) is the hard ceiling for accuracy; individual building obstructions are not modeled
- The Bullington method is an approximation for multiple obstacles. The calculations are not calibrated against measurements, so no error range (±N dB) can be given. **The combined loss of several overlapping obstacles has not been checked against measurements or a reference implementation**
- 🔴 **Diffraction loss can come out too high or too low, and there is no way to tell in advance which paths are trustworthy.** Version 3.0 replaced the diffraction model with the **Bullington equivalent knife edge (ITU-R P.526 4.5.1)**, removing two defects: the divergence that drove mountain paths to hundreds or thousands of dB, and a **discontinuity that moved the result by 84 dB when vegetation height or antenna height changed by 1 m** (raising an antenna by 1 m made the diffraction loss 84 dB worse). A jump with a different cause, on links where the vegetation height exceeds the antenna height, is fixed in the Link 1.1 method (`v3`; see the item after next). **The possibility of being wrong has not gone away**: (1) the combined loss has only been placed alongside two structurally different methods (Epstein-Peterson and the previous custom implementation) to check its order of magnitude — it has **not been checked against measurements or a reference implementation**; (2) **where two or more ridges are well separated the result reads low** (a known property of this method, accepted by the standard that defines it); (3) on a single hill it now reads **higher** than before, by the standard correction term; (4) **a finer terrain resolution raises the diffraction loss** (measured with the 3.x method: up to +407% from the 20 m "low" step to the pixel-edge "high" step); under the 3.x method (calculation profile `v1`), sampling *within* "high" no longer has a step size to tune - `v1` elevations are constant inside a pixel, so placing the samples on the pixel edges removes that degree of freedom entirely (measured: 27.02 dB at 210 pixel-edge samples against a converged 27.014 dB at 250 000 samples); the methods of Link 1.0 and later (`v2`, `v3`) interpolate elevations, and this convergence has not been checked for them; (5) the **spherical-earth term is not included**, so a **long, flat path with low antennas beyond the radio horizon** (over sea or tidal flats) can read low — none of the 26 representative paths of the 3.0-era corpus met that condition (the links added since have not been checked for it), but **the product does not check for it**. ⚠️ **Neither the amount of relief nor the Fresnel blockage tells you which paths are affected** — relief is not a predictor. ⚠️ **Fresnel blockage is capped at 100% everywhere it is shown** (screen, report, CSV) even though the internal raw value goes above it, so the percentage will not warn you.
- 🛡 **What you can do about it**: switch "Diffraction Model" to `Single`, run the path again, and compare the two numbers. **Where they differ substantially, do not trust the default (Bullington) value** — the verdict may read NG, but **you cannot tell from these numbers whether that NG is correct**. ⚠️ **This does not tell you which one is right.** A large gap means the result **depends heavily on the choice of model** — that is the diagnosis. **A small gap does not guarantee accuracy either**, since neither value has been checked against measurements or a reference implementation. ⚠️ `Single` does not represent the combined loss of several obstacles (it looks at one point only) and does not apply the standard correction term, so it **comes out lower than Bullington**. ⚠️ How that relates to the true value is equally unknown — it does not mean `Single` is the safer side
- 🔴 **The jump in diffraction loss when the vegetation height exceeds the antenna height is fixed in the Link 1.1 method (calculation profile `v3`).** The Link 1.0 method (`v2`) adds the vegetation height uniformly to the ground at every sample, the end points included (`obstruction_surface` in `calculate_propagation`, `core/models.py`). Bullington also takes the samples just inside each end as tangent candidates, so once an antenna sits inside the canopy, the vegetation wall right next to it becomes the main diffracting obstacle and the diffraction loss jumps by tens of dB (on a link with 10 m antennas at both ends, from 0 dB to about 66 dB as the vegetation height goes from 9 m to 11 m). `v3` (`calc_profile.clears_vegetation_near_ends`) does not add vegetation within `models.VEG_END_CLEAR_M` (30 m) of either end to `obstruction_surface` (the one surface both diffraction methods and the blockage read), and still counts the vegetation attenuation uniformly (scope note `veg_end_clear`, assumption `vegetation_clear_near_ends`). ⚠️ **The 30 m is a rule of thumb** (not a measured value). Vegetation beyond 30 m stays on the diffraction surface, so raising the vegetation height still raises the diffraction loss from there (on the valley-crossing link used for the check, stepping the vegetation height by 0.1 m, the largest step fell from 25.57 dB under `v2` to 5.78 dB under `v3`). The loss on a link whose antenna is inside the canopy still cannot be estimated correctly. A Link 1.0 file (`v2`) keeps the calculation as it was
- 🔴 **On a line-of-sight link across a valley or a slope, the Link 1.1 method (calculation profile `v3`) no longer gives a ground-reflection range, and says so instead.** The ground-reflection range (`compute_two_ray_envelope` in `core/ground_reflection.py`) places the reflection point and the grazing angle from the two antenna heights above ground alone (a flat-ground assumption), and measures the roughness around the reflection point after removing a linear trend. On a link across a valley the line of sight passes hundreds of metres above the valley floor, yet the calculation treats it as a grazing reflection between two antennas 10 m above the ground, and counts a tilted slope as smooth, so under the Link 1.0 method (`v2`) a link with a comfortable margin can read REVIEW from the ground-reflection range alone (it never reads NG from it). `v3` (`calc_profile.checks_reflection_plane`) gives no envelope when the ground at the reflection point departs from the line joining the ground at the two ends by at least the lower antenna height (`ground_reflection.flat_ground_holds`); the verdict then does not vary the ground reflection and sets `Verdict.reflection_off_plane` (scope note `reflection_off_plane`; the assumption `reflection_ground_is_flat` is a GUARD). ⚠️ **This does not mean there is no ground reflection**: the ground reflection over that terrain cannot be estimated, so it is not varied. No model of reflection off an arbitrary slope has been added. A Link 1.0 file (`v2`) keeps the calculation as it was
- The vegetation model is empirical; species, density, and seasonal variation are not accounted for
- Environmental loss coefficients are empirical; suitability for specific regions is not guaranteed

### Data Coverage

- **The built-in DEM (GSI) covers Japan only.** GSI tiles do not cover areas outside Japan; with the DEM source left at GSI, coordinates outside Japan will return elevation 0 m. Users can add an external DEM source (a remote XYZ PNG tile service) via the `dem_sources.toml` declaration file in the settings folder (`core/dem_sources.py`), which does provide elevation outside Japan. The map window's background can also be extended via `tile_sources.toml` (`core/tile_sources.py`, 3.5 onwards); with one added, map-click coordinate picking works outside Japan too. **The built-in background maps (pale map, aerial photo) themselves stay fixed to GSI tiles**, so aerial-photo confirmation remains Japan-only. **From 3.6, the path map embedded in reports (`report/report_map.py` via `core/dem.py:fetch_basemap_tiles`) instead follows whichever background source was last selected in the map window** (the built-in `pale`/`photo`, or a declared external source's `source_id`; persisted to `basemap_layer` in `core/config.py`), so selecting an external source makes it appear outside Japan too (cache: `pale` keeps the existing `terrain_cache/basemap_pale/`, everything else goes under `terrain_cache/basemap/<source_id>/`)
- `dem5a_png` / `dem5b_png` (5 m) do not cover the entire country; missing areas fall back to `dem_png` (10 m)
- Ocean, lakes, and missing data areas are treated as elevation 0 m

### Path Length

- Paths up to 20 km are recommended for screening purposes
- Longer distances exceed the practical accuracy limits of this tool

### Operation

- The terrain cache is cleared on restart; the disk cache persists across sessions

---

## Reporting Bugs

Please report bugs and feature requests via [GitHub Issues](https://github.com/kumahide/radiosim/issues).

**Attach the zip created by Help → "Save Diagnostic Package..." (`core/diagnostics.py`).** It bundles the version, settings, recent log, cache statistics, environment info, and storage paths; coordinates and credentials are masked automatically. Usernames are masked only in the storage-path list; paths inside the recent log and other items keep the username (see [Help](#help)). Result files are unchecked by default, so you choose whether to include project data.

---

## Copyright

© 2026 BearValley AI Craftworks. All rights reserved.

This software is distributed under the **MIT License** ([LICENSE](../LICENSE)), commercial use included.
