#!/usr/bin/env node
// RadioSim QA Stop hook — deterministic gate only.
//
// Fires when Claude finishes a turn. If any *.py changed in the working tree,
// run the DETERMINISTIC GATE (authoritative): pyright + ruff + bandit on the
// changed lines, and pytest — SCOPED to the tests affected by what changed
// (see scopedTests below). Failure -> block with the errors.
// pytest is skipped when it already passed for this exact working-tree content
// AND scope (see pytest-cache.mjs — I-056: same suite, once per turn, for no
// new input).
//
// 🔴 2026-09-13 (I-154): pytest here used to run the WHOLE suite every turn.
// That was correct but got slow as the suite grew (2m29s at I-056 -> 7m28s),
// and a full run costs the same whether one file or fifty changed. The full
// suite still runs once, authoritatively, right before a commit — see
// tools/qa-hook/pre-commit-gate.mjs (a PreToolUse hook on `git commit`/`git
// push`). What is lost by scoping the per-turn run is not detection, only
// timing: a break outside the affected scope is caught at commit time instead
// of the same turn (accepted trade-off — see memory project_qa_gate_timing).
//
// The local-LLM (Qwen) second opinion used to run here as stage 2, then moved
// to pre-push / on-demand. RETIRED 2026-07-26: it returned summaries rather
// than findings and scored 0 on the labelled benchmark, while Codex scored
// 11/11 (experiments/review_benchmark/). Independent review is Codex's job
// now; this gate stays purely deterministic.
//
// Loop safety: once stop_hook_active is set we never block (only inform).
// Never crashes the turn: any unexpected error -> exit 0.
// Config (env): RADIOSIM_PYTHON = the project venv's python.exe. REQUIRED.
// There is deliberately no fallback (see resolvePython): falling back to the
// PATH python is how B-020 happened — the gate would go green against a shared
// interpreter that is not the one the app ships with, and say nothing.

import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { readFileSync } from "node:fs";
import {
  changedPyEntries, changedAllPaths, isDeleted, changedLinesForFile, hookTreeFor,
} from "./git-changes.mjs";
import {
  pytestCacheKey, isCachedPass, recordPass, recordFinish,
  markStart, lastRunWasCut, lastDurationMs,
} from "./pytest-cache.mjs";
import { baselineAt, movedThisTurn, recordBaseline } from "./turn-baseline.mjs";
import { transcriptDirs, writersSince, writtenOnlyByOthers } from "./turn-writers.mjs";

const MAX_OUT = 2500; // cap pytest output fed back to Claude
const MAX_ITEMS = 25; // cap linter findings fed back to Claude
// Warn while there is still headroom under the hook timeout.
// 🔴 The gate's pytest step was killed at a 120s timeout on every turn for 15
// days (2026-08-23) — silently, because a killed process files no report.
// ⚠️ The threshold is derived from the CONFIGURED timeout, never hard-coded: a
// constant here would stop matching the moment someone edits settings, which is
// how the outage started (the suite grew past a ceiling nobody was watching).
const WARN_FRACTION = 0.7;
const FALLBACK_TIMEOUT_MS = 420 * 1000;

/** The Stop-hook timeout configured for this gate, in ms. */
export function gateTimeoutMs(cwd) {
  for (const name of ["settings.local.json", "settings.json"]) {
    let cfg;
    try {
      cfg = JSON.parse(readFileSync(join(cwd, ".claude", name), "utf-8"));
    } catch {
      continue;
    }
    for (const group of cfg?.hooks?.Stop || []) {
      for (const h of group.hooks || []) {
        if (String(h.command || "").includes("gate.mjs") && Number(h.timeout) > 0) {
          return Number(h.timeout) * 1000;
        }
      }
    }
  }
  return FALLBACK_TIMEOUT_MS;
}

function readStdin() {
  try {
    return readFileSync(0, "utf-8");
  } catch {
    return "";
  }
}

// I-166: stdin が空／JSON として読めないのは、Claude Code が Stop フックとして
// 呼んだときには起こらない（常に cwd 等の JSON が渡る）＝起きるのは人がこの
// スクリプトを素で叩いたときだけ。以前は他の早期 return（entries.length===0 等・
// これは毎ターン普通に起きる合法な無言終了なので変えない）と同じ「無言で exit 0」
// に落ちており、「素叩き」と「今回は検査対象が無かった」が手元から区別できな
// かった（I-166 の実測。`tools/qa-hook/pre-commit-gate.mjs` と同じ形）。
function requireStdinInput() {
  const raw = readStdin();
  if (!raw.trim()) {
    process.stderr.write(
      "[gate] stdin が空です＝素で叩いたか配線がずれています。何も検査していません" +
      "（Stop フックの呼び出しでは常に cwd 等の JSON が渡ります）。\n");
    process.exit(2);
  }
  try {
    return JSON.parse(raw);
  } catch {
    process.stderr.write(
      "[gate] stdin を JSON として読めません＝素で叩いたか配線がずれています。" +
      "何も検査していません。\n");
    process.exit(2);
  }
}

function emit(obj) {
  process.stdout.write(JSON.stringify(obj) + "\n");
  process.exit(0);
}

// The project venv lives outside the repo (outside OneDrive) since 2.6a1, so it
// cannot be discovered by looking next to the sources. It must be declared.
// Returns { python } or { error } — never a guess.
// Exported so tools/qa-hook/pre-commit-gate.mjs (the full-suite commit gate,
// I-154) shares the exact same resolution instead of a second copy that could
// drift from this one.
export function resolvePython() {
  const p = process.env.RADIOSIM_PYTHON;
  if (!p) {
    return {
      error:
        "環境変数 RADIOSIM_PYTHON が未設定なので、QA ゲートはどの Python で検査するか決められません。" +
        "プロジェクトの venv の python.exe を指定してください。例:\n" +
        "  setx RADIOSIM_PYTHON D:\\dev\\radiosim\\venv\\Scripts\\python.exe",
    };
  }
  if (!existsSync(p)) {
    return { error: `RADIOSIM_PYTHON が指すファイルがありません:\n  ${p}` };
  }
  return { python: p };
}

// 子プロセスの Python の出力を UTF-8 にそろえる（I-172）。
// ⚠️ 既定では Windows のパイプへの出力が cp932 になり、こちらは utf-8 で読むので
// テストの日本語（assert のメッセージ等）が文字化けしたまま Claude と画面へ出ていた。
// pre-commit-gate.mjs も同じ env で pytest を起動する（読み方を 1 か所にそろえる）。
export function pythonEnv() {
  return { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" };
}

// Run a command, capturing stdout/stderr and exit code even on failure.
function runCmd(cwd, file, args) {
  try {
    const stdout = execFileSync(file, args, {
      cwd,
      env: pythonEnv(),
      encoding: "utf-8",
      stdio: ["ignore", "pipe", "pipe"],
      maxBuffer: 10 * 1024 * 1024,
    });
    return { code: 0, stdout, stderr: "" };
  } catch (err) {
    if (err.code === "ENOENT") return { code: -1, stdout: "", stderr: "", missing: true };
    return {
      code: typeof err.status === "number" ? err.status : 1,
      stdout: err.stdout || "",
      stderr: err.stderr || "",
    };
  }
}

function tail(s, n) {
  s = (s || "").trim();
  return s.length > n ? "…\n" + s.slice(-n) : s;
}

const norm = (p) => String(p).replace(/\\/g, "/");

// Match a tool-reported path (often absolute) to one of our relative keys.
function matchKey(reported, keys) {
  const r = norm(reported);
  return keys.find((k) => r === k || r.endsWith("/" + k) || r.endsWith(k));
}

function parseJson(s) {
  try {
    return JSON.parse(s);
  } catch {
    return null;
  }
}

// --- pytest scope (I-154): affected tests only, not the whole suite --------

// Shared with buildtools/dev_check.py (single source of truth — a second,
// hand-copied table is how one half quietly goes stale while the other keeps
// working; see memory project_qa_gate_timing §注意).
function loadGateScope(cwd) {
  try {
    return JSON.parse(readFileSync(join(cwd, "tools", "qa-hook", "gate-scope.json"), "utf-8"));
  } catch {
    return { always_tests: "tests/test_repo_hygiene.py", extra_gates: [] };
  }
}

// A changed file's own test, by the repo's naming convention (e.g.
// `core/sensitivity.py` -> `tests/test_sensitivity.py`). Only ever ADDS a
// target — a file with no same-named test simply contributes nothing here
// (other files' EXTRA_GATES prefixes may still catch it).
function ownTestFor(path) {
  const base = path.split("/").pop();
  if (!base || !base.endsWith(".py")) return null;
  return `tests/test_${base.slice(0, -3)}.py`;
}

/** The pytest targets this turn's changes justify: each changed file's own
 *  test (if one exists by naming convention) + EXTRA_GATES prefix matches +
 *  ALWAYS_TESTS. Never narrows below ALWAYS_TESTS; only ever adds. */
function scopedTests(cwd, allPaths) {
  const scope = loadGateScope(cwd);
  const targets = new Set([scope.always_tests]);

  for (const raw of allPaths) {
    const path = norm(raw);
    if (/^tests\/test_.*\.py$/.test(path)) {
      // a changed test is its own target — unless the change deleted it
      // (pytest stops on a missing path: 4.0 stage 11a removed 11 old-UI tests)
      if (existsSync(join(cwd, path))) targets.add(path);
      continue;
    }
    const own = ownTestFor(path);
    if (own && existsSync(join(cwd, own))) targets.add(own);
  }

  for (const [prefixes, tests] of scope.extra_gates || []) {
    if (allPaths.some((p) => prefixes.some((pre) => norm(p).startsWith(pre)))) {
      for (const t of tests) targets.add(t);
    }
  }

  return [...targets].sort();
}

// --- diff-scoped linters: only findings on changed lines gate -----------------

// pyright (type errors), diff-scoped to changed lines.
// experiments/ is excluded on purpose: those one-off probes are declared outside
// the type check (experiments/README.md) because they poke at Tk/Win32 internals
// a typed API cannot describe. Gating on them blocks turns over throwaway code —
// ruff (syntax/pyflakes) still covers them, which is what actually protects the
// next person who runs a probe.
function pyrightItems(cwd, py, files, keys, changedLines) {
  const typed = files.filter((f) => !norm(f).startsWith("experiments/"));
  if (!typed.length) return [];
  // --pythonpath は必須（B-165）＝これが無いと venv を activate しないシェルでは
  // import 解決に使う Python を自力で探せず、numpy 等が軒並み未解決になる。
  // 通常は既存の import 行が「変更行」に含まれないため症状が出ないが、新規
  // ファイルは全行が変更行なので必ず踏む（3.3 ステージ2・views/map_adapter.py で発覚）。
  const r = runCmd(cwd, py, ["-m", "pyright", "--pythonpath", py, "--outputjson", ...typed]);
  if (r.missing) return [];
  const data = parseJson(r.stdout);
  if (!data) return [];
  const items = [];
  for (const d of data.generalDiagnostics || []) {
    if (d.severity !== "error") continue;
    const key = matchKey(d.file || "", keys);
    if (!key) continue;
    const line = d.range && d.range.start ? d.range.start.line + 1 : 0;
    if (!changedLines[key] || !changedLines[key].has(line)) continue;
    items.push(`${key}:${line} [pyright${d.rule ? " " + d.rule : ""}] ${d.message.split("\n")[0]}`);
  }
  return items;
}

// ruff (syntax + pyflakes only: E9,F), diff-scoped.
function ruffItems(cwd, py, files, keys, changedLines) {
  const r = runCmd(cwd, py, ["-m", "ruff", "check", "--select", "E9,F", "--output-format", "json", ...files]);
  if (r.missing) return [];
  const data = parseJson(r.stdout);
  if (!Array.isArray(data)) return [];
  const items = [];
  for (const d of data) {
    const key = matchKey(d.filename || "", keys);
    const line = d.location && d.location.row;
    if (!key || !line) continue;
    if (!changedLines[key] || !changedLines[key].has(line)) continue;
    items.push(`${key}:${line} [ruff ${d.code}] ${d.message}`);
  }
  return items;
}

// bandit (security, MEDIUM+ severity, app files only), diff-scoped.
function banditItems(cwd, py, files, keys, changedLines) {
  const appFiles = files.filter((f) => !norm(f).startsWith("tests/"));
  if (!appFiles.length) return [];
  const r = runCmd(cwd, py, ["-m", "bandit", "-f", "json", "-q", ...appFiles]);
  if (r.missing) return [];
  const data = parseJson(r.stdout);
  if (!data) return [];
  const items = [];
  for (const d of data.results || []) {
    if (!["MEDIUM", "HIGH"].includes((d.issue_severity || "").toUpperCase())) continue;
    const key = matchKey(d.filename || "", keys);
    const line = d.line_number;
    if (!key || !line) continue;
    if (!changedLines[key] || !changedLines[key].has(line)) continue;
    items.push(`${key}:${line} [bandit ${d.test_id} ${d.issue_severity}] ${d.issue_text}`);
  }
  return items;
}

function lintSection(title, items) {
  if (!items.length) return null;
  const shown = items.slice(0, MAX_ITEMS);
  const more = items.length > MAX_ITEMS ? `\n…（ほか ${items.length - MAX_ITEMS} 件）` : "";
  return `### ${title}\n${shown.map((i) => "- " + i).join("\n")}${more}`;
}

// Returns { ok, report } for the deterministic gate.
function runDeterministic(cwd, py, entries, allPaths) {
  const failures = [];
  const notes = [];
  const live = entries.filter((e) => !isDeleted(e));
  const files = live.map((e) => e.path);

  if (files.length) {
    // Map each changed file to its changed line numbers (diff-scope).
    const changedLines = {};
    for (const e of live) {
      try {
        changedLines[e.path] = changedLinesForFile(cwd, e);
      } catch {
        changedLines[e.path] = new Set();
      }
    }

    const lint = [
      lintSection("pyright (types)", pyrightItems(cwd, py, files, files, changedLines)),
      lintSection("ruff (E9,F)", ruffItems(cwd, py, files, files, changedLines)),
      lintSection("bandit (MEDIUM+)", banditItems(cwd, py, files, files, changedLines)),
    ].filter(Boolean);
    if (lint.length) failures.push(lint.join("\n\n"));
  }

  // pytest — SCOPED to the tests this turn's changes justify (I-154), not the
  // whole suite (that still runs once, authoritatively, at commit time — see
  // tools/qa-hook/pre-commit-gate.mjs). Skipped when this exact scope already
  // passed for this exact working-tree content (I-056: holding an uncommitted
  // .py re-ran the identical suite every turn; the scope is now part of the
  // cache key so a scoped pass and a full pass never share a slot).
  if (existsSync(join(cwd, "tests"))) {
    const targets = scopedTests(cwd, allPaths);
    const key = pytestCacheKey(cwd, targets.join(","));
    if (!isCachedPass(cwd, key)) {
      // A run that never came back is only visible on the NEXT invocation: the
      // process that gets killed cannot report anything (see markStart).
      if (lastRunWasCut(cwd)) {
        notes.push(
          "⛔ 前回の pytest が**帰ってきていません**（フックの timeout で殺された可能性）。" +
          "その間ゲートは何も検査しておらず、合格も記録できないので**毎ターン最初から走り直します**。" +
          `フックの timeout（.claude/settings.local.json の gate.mjs）と、実測 ${
            Math.round(lastDurationMs(cwd) / 1000)}秒 の突き合わせが要ります。`);
      }
      markStart(cwd, key);
      // `-x`: a failing turn should come back fast. A green run costs the same
      // either way, and the cache only ever records a green run, so stopping at
      // the first failure changes how long a red turn takes, not what passes.
      const started = Date.now();
      const r = runCmd(cwd, py, ["-m", "pytest", "-x", ...targets]);
      const ms = Date.now() - started;
      if (!r.missing && r.code !== 0) {
        recordFinish(cwd, key, false, ms);
        failures.push(`### pytest\n\`\`\`\n${tail(r.stdout + r.stderr, MAX_OUT)}\n\`\`\``);
      } else if (!r.missing) {
        recordPass(cwd, key, ms);
      } else {
        recordFinish(cwd, key, false, ms);   // pytest 自体が無い＝走っていない
      }
      // The precursor of the 15-day outage: the suite creeping up on the ceiling.
      // Warn while there is still room, not after the gate has gone silent.
      const limit = gateTimeoutMs(cwd);
      if (ms > limit * WARN_FRACTION) {
        notes.push(
          `⚠️ スイートが ${Math.round(ms / 1000)} 秒かかりました（フックの timeout は ${
            Math.round(limit / 1000)} 秒＝残り ${Math.round((limit - ms) / 1000)} 秒）。` +
          "**超えた瞬間からゲートは黙って死にます**（2026-08-23 に 15 日間そうなっていた）。" +
          "timeout を上げるか、スイートを速くしてください。");
      }
    }
  }

  return { ok: failures.length === 0, report: failures.join("\n\n"), notes };
}

async function main() {
  const input = requireStdinInput();
  // B-312: not `input.cwd` itself — it follows a Bash `cd` out of the repo, and
  // from there this gate used to find "no git repo" and stay silent every turn.
  const cwd = hookTreeFor(input.cwd || process.cwd());
  const stopActive = Boolean(input.stop_hook_active);

  let entries, allPaths;
  try {
    entries = changedPyEntries(cwd);
    allPaths = changedAllPaths(cwd);
  } catch {
    process.exit(0); // not a git repo
  }

  // 2026-11-10: **この番で中身が動いたファイルだけ**を見る（turn-baseline.mjs）。
  // 作業ツリーは会話どうしで共有なので、別の会話が書きかけで残した赤い `*.py` で、
  // Python に触れていない会話まで毎番止められていた。番の初めの控えが無いとき
  // （未配線・session_id 無し・読めない）は null＝今までどおり全部を見る。
  const session = input.session_id;
  const allNow = allPaths;
  const finish = (code = 0) => {
    // 番を通すときだけ控えを今に進める（block の再入では番の初めを起点のまま）。
    try {
      recordBaseline(cwd, session, allNow);
    } catch {
      /* 次の番は古い控え＝多く見る側に倒れるだけ */
    }
    process.exit(code);
  };
  let moved = null;
  try {
    moved = movedThisTurn(cwd, session, allPaths);
  } catch {
    moved = null;
  }
  // I-254: 動いたもののうち、この番に**別の会話だけ**が Write/Edit で書いたものも外す
  // （共有の作業ツリーで、別の会話がこちらの番の最中に書いた書きかけで止めない）。
  // 記録が読めなければ何も外さない（turn-writers.mjs）。
  if (moved && moved.size) {
    try {
      const at = baselineAt(cwd, session);
      if (at) {
        const writers = writersSince(cwd, at, transcriptDirs(input.transcript_path));
        for (const p of [...moved]) if (writtenOnlyByOthers(writers, session, p)) moved.delete(p);
      }
    } catch {
      /* 外さない＝多く見る側 */
    }
  }
  if (moved) {
    entries = entries.filter((e) => moved.has(e.path));
    allPaths = allPaths.filter((p) => moved.has(p));
  }
  if (entries.length === 0) finish(0);

  // Deterministic gate (authoritative). LLM advisory runs at pre-push / on-demand.
  // An unusable interpreter is a gate FAILURE, not a reason to skip: "no gate
  // ran" must never be reported as "gate is green" (B-020's failure mode).
  const resolved = resolvePython();
  if (resolved.error) {
    const reason = `QA ゲートが走れません。\n\n${resolved.error}`;
    if (stopActive) emit({ systemMessage: `[QA ゲート] 走れません\n\n${resolved.error}` });
    emit({ decision: "block", reason });
  }
  const det = runDeterministic(cwd, resolved.python, entries, allPaths);
  const notes = (det.notes || []).join("\n");
  if (!det.ok) {
    const reason =
      "変更した Python で QA ゲートが赤です。ターンを終える前に直してください:" +
      `\n\n${det.report}${notes ? `\n\n${notes}` : ""}`;
    if (stopActive) emit({ systemMessage: `[QA ゲート] 赤のまま残っています\n\n${det.report}` });
    emit({ decision: "block", reason });
  }
  // ⚠️ **合格しても黙らない**＝ゲート自身の不調（前回の run が帰ってこない／
  // スイートが上限に近づいている）は、合格の裏でこそ起きる。2026-08-23 の 15 日間の
  // 空白は「誰も何も言わなかった」ことで続いた。
  if (notes) {
    process.stdout.write(JSON.stringify({ systemMessage: `[QA ゲート] ${notes}` }) + "\n");
  }
  finish(0);
}

// ⚠️ **import しただけでゲートを走らせない**（2026-08-23 に踏んだ＝ヘルパーを
// 1 つ確かめるつもりで import したら全スイートが走り出した）。フックは
// `node gate.mjs` と直接起動するので、そのときだけ実行する。テストや診断は
// `gateTimeoutMs` のような関数を副作用なしで呼べる。
const invokedDirectly =
  process.argv[1] && import.meta.url.endsWith(process.argv[1].replace(/\\/g, "/").split("/").pop());

if (invokedDirectly) {
  main().catch((err) => {
    process.stderr.write(`qa-gate error: ${err && err.message}\n`);
    process.exit(0);
  });
}
