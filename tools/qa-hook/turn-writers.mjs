// RadioSim QA — この番に「誰が書いたか」（I-254）。
//
// 何のため：turn-baseline.mjs で「この番で中身が動いたファイル」だけを見るように
// なったが、作業ツリーは会話どうしで共有なので、**別の会話がこちらの番の最中に
// 書いたファイル**もこちらの分に数えて止めていた（窓口の番の終わりが、Link の製品
// 開発の会話の書きかけ `tests/test_webui_exports.py` の型の指摘で止まった形＝
// 2026-11-09）。メモリのゲート（.claude/turn_scope.py）と同じ方針で絞る。
//
// 仕組み：番の初めの控えの時刻より後に、会話の記録（transcript の jsonl）に残った
// Write/Edit の呼び出しを読み、ファイルごとに書いた会話を集める。**別の会話だけが
// 書き、この会話は書いていない**ファイルを、この番の検査から外す。
//
// ⚠️ 安全側への倒し方：記録が読めない・時刻が無い → 何も外さない（今までどおり見る）。
// ⚠️ 既知の限界（止めすぎ側）：別の会話が Bash 経由で書いたものはこちらの分に数える。
// ⚠️ 見なくなったものも最後には捕まる：コミット前ゲート（pre-commit-gate.mjs）は
// 番と無関係に作業ツリーを見る。

import { closeSync, openSync, readSync, readdirSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join, resolve, sep } from "node:path";

export const WRITE_TOOLS = new Set(["Write", "Edit", "MultiEdit", "NotebookEdit"]);
const TAIL_BYTES = 4 * 1024 * 1024; // 記録は末尾だけ読む（番の初めまで届かなければ何も外さない＝I-274）

const fold = (s) => (process.platform === "win32" ? s.toLowerCase() : s);

/** 道具に渡された絶対パス → リポジトリの相対パス（`/` 区切り）。外なら null。 */
export function keyOf(cwd, p) {
  if (typeof p !== "string" || !p || !isAbsolute(p)) return null;
  const full = resolve(p);
  const base = resolve(cwd);
  if (!fold(full).startsWith(fold(base) + sep)) return null;
  return full.slice(base.length + 1).split(sep).join("/");
}

/** この会話の記録のフォルダと、同じプロジェクト群（radiosim）の記録のフォルダ。 */
export function transcriptDirs(transcriptPath) {
  const dirs = [];
  if (typeof transcriptPath === "string" && transcriptPath) dirs.push(dirname(transcriptPath));
  const root = join(homedir(), ".claude", "projects");
  try {
    for (const d of readdirSync(root, { withFileTypes: true })) {
      const p = join(root, d.name);
      if (d.isDirectory() && d.name.toLowerCase().includes("radiosim") && !dirs.includes(p)) {
        dirs.push(p);
      }
    }
  } catch {
    /* 無い */
  }
  return dirs;
}

function jsonlFiles(dir) {
  const out = [];
  let names;
  try {
    names = readdirSync(dir, { withFileTypes: true });
  } catch {
    return out;
  }
  for (const d of names) {
    const p = join(dir, d.name);
    if (d.isFile() && d.name.endsWith(".jsonl")) out.push(p);
    else if (d.isDirectory()) {
      try {
        for (const s of readdirSync(join(p, "subagents"))) {
          if (s.endsWith(".jsonl")) out.push(join(p, "subagents", s));
        }
      } catch {
        /* 子の記録なし */
      }
    }
  }
  return out;
}

function tailLines(file, size) {
  const len = Math.min(size, TAIL_BYTES);
  const buf = Buffer.alloc(len);
  const fd = openSync(file, "r");
  try {
    readSync(fd, buf, 0, len, size - len);
  } finally {
    closeSync(fd);
  }
  const lines = buf.toString("utf-8").split("\n");
  if (size > len) lines.shift(); // 切れた行を捨てる
  return lines;
}

/** 末尾だけ読んだ記録が `sinceMs` より前まで届いているか（最初の行の時刻で見る＝記録は時刻順）。 */
export function tailReaches(lines, sinceMs) {
  for (const raw of lines) {
    const m = /"timestamp"\s*:\s*"([^"]+)"/.exec(raw);
    if (!m) continue;
    const t = Date.parse(m[1]);
    return Number.isFinite(t) && t < sinceMs;
  }
  return false;
}

/** `sinceMs` 以降に Write/Edit で書かれたファイル（fold 済みの相対パス）→ 書いた会話の集合。
 *
 * ⚠️ 読み切れなかったら null（I-274）＝末尾 4 MiB が番の初めまで届かない記録が 1 本でもあれば、
 * **この会話自身の書き込み**が範囲の外へ落ちたかもしれない。そのとき別の会話の記録だけが残ると
 * 「別の会話だけが書いた」と見えて、自分の書いたファイルを検査から外してしまう（止めなさすぎ側）。
 * ⇒ 何も外さない（`writtenOnlyByOthers` は null に false を返す）。 */
export function writersSince(cwd, sinceMs, dirs) {
  const out = new Map();
  const seen = new Set();
  for (const dir of dirs) {
    for (const file of jsonlFiles(dir)) {
      if (seen.has(file)) continue;
      seen.add(file);
      let st;
      try {
        st = statSync(file);
      } catch {
        continue;
      }
      if (st.mtimeMs < sinceMs) continue;
      let lines;
      try {
        lines = tailLines(file, st.size);
      } catch {
        continue;
      }
      if (st.size > TAIL_BYTES && !tailReaches(lines, sinceMs)) return null;
      for (const raw of lines) {
        if (!raw.includes('"tool_use"')) continue;
        let e;
        try {
          e = JSON.parse(raw);
        } catch {
          continue;
        }
        const t = Date.parse(e.timestamp);
        if (!Number.isFinite(t) || t < sinceMs) continue;
        const sid = String(e.sessionId || "");
        const content = e.message && Array.isArray(e.message.content) ? e.message.content : [];
        for (const c of content) {
          if (!c || c.type !== "tool_use" || !WRITE_TOOLS.has(c.name)) continue;
          const inp = c.input || {};
          const k = keyOf(cwd, inp.file_path || inp.notebook_path);
          if (!k || !sid) continue;
          const key = fold(k);
          if (!out.has(key)) out.set(key, new Set());
          out.get(key).add(sid);
        }
      }
    }
  }
  return out;
}

/** このパス（`dir/` ならその中のどれか）を書いたのが別の会話だけなら true。 */
export function writtenOnlyByOthers(writers, session, path) {
  if (!writers) return false; // 読み切れなかった＝外さない（I-274）
  const k = fold(path);
  const who = new Set();
  if (k.endsWith("/")) {
    for (const [w, sids] of writers) if (w.startsWith(k)) for (const s of sids) who.add(s);
  } else {
    for (const s of writers.get(k) || []) who.add(s);
  }
  return who.size > 0 && !who.has(session);
}
