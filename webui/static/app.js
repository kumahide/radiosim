// 新しい画面（Link 1.0）。字と欄の並びはすべてサーバーの表から＝ここに日本語を書かない。
"use strict";

const TOKEN = location.hash.slice(1);
const HEAD = { "X-Token": TOKEN, "Content-Type": "application/json" };
const DEBOUNCE_MS = 300;

let labels = {};
// 結果の表（リンクバジェットと距離の項目）＝表の id → サーバーの行の表
const readoutRows = { breakdown: [], distances: [], aims: [], clearances: [] };
// 選んだ行の値を出す左の列の節（計算中・切断中は前の値を薄く出す）
const READOUT_SECTIONS = ["budget", "distance", "aim", "clearance"];
let dbDigits = 1;                          // dB の桁（サーバーの `units.DB_DECIMALS` で上書き）
let revision = 0;
let map = null;
const pending = {};
const sentChanges = {};                    // 送って返事を待っている欄（B-418）
let timer = null;

function fmt(text, values) {
  return text.replace(/\{(\w+)\}/g, (m, k) => (k in values ? values[k] : m));
}

function applyLabels() {
  document.querySelectorAll("[data-label]").forEach((el) => {
    el.textContent = labels[el.dataset.label] || "";
  });
  // 字を持たない部品（仕切り＝I-260）は読み上げ名と、指したときの説明に
  document.querySelectorAll("[data-aria]").forEach((el) => {
    el.setAttribute("aria-label", labels[el.dataset.aria] || "");
    el.title = labels[el.dataset.aria] || "";
  });
}

// ---- 入力の列（サーバーの `form()` を並べる） ------------------------------
function buildField(f) {
  const label = document.createElement("label");
  // 数と選択式は語の右に置いて 1 行（990px に収める）。座標の欄は左の列に無い（行が持つ・I-263）
  label.className = "row";
  const name = document.createElement("span");
  name.textContent = f.label;
  label.appendChild(name);
  let el;
  if (f.options) {
    el = document.createElement("select");
    f.options.forEach(([value, text]) => {
      const o = document.createElement("option");
      o.value = value;
      o.textContent = text;
      el.appendChild(o);
    });
    el.addEventListener("change", onEdit);
  } else {
    el = document.createElement("input");
    el.spellcheck = false;
    el.autocomplete = "off";
    el.inputMode = f.mode === "decimal" ? "decimal" : "text";
    if (f.hint) el.placeholder = f.hint;   // 空にしたときだけ見える書式の例（I-237）
    el.addEventListener("input", onEdit);
  }
  el.dataset.key = f.key;
  label.dataset.key = f.key;
  if (f.tip) label.title = f.tip;
  label.appendChild(el);
  return label;
}

function buildForm(groups) {
  const root = document.getElementById("form");
  root.replaceChildren();
  // どの群も同じ見出しつきの枠（畳まない＝I-265）
  groups.forEach((g) => {
    const box = document.createElement("fieldset");
    const legend = document.createElement("legend");
    legend.textContent = g.title;
    box.appendChild(legend);
    box.className = "group";
    g.fields.forEach((f) => box.appendChild(buildField(f)));
    root.appendChild(box);
  });
}

function buildReadout(id, rows) {
  readoutRows[id] = rows;
  const table = document.getElementById(id);
  table.replaceChildren();
  rows.forEach((r) => {
    const tr = document.createElement("tr");
    tr.dataset.name = r.name;
    const th = document.createElement("th");
    th.textContent = r.label;
    const td = document.createElement("td");
    td.className = "num";
    const unit = document.createElement("td");
    unit.className = "unit";
    unit.textContent = r.unit;
    tr.append(th, td, unit);
    if (r.tip) tr.title = r.tip;                       // 主な数値の短い説明（I-261）
    table.appendChild(tr);
  });
}

// 結果の表の値を `src`（見出しか作業面の 1 件）から埋める。無い名前は空
function fillReadout(id, src) {
  readoutRows[id].forEach((r) => {
    const td = document.querySelector(`#${id} tr[data-name="${r.name}"] td.num`);
    if (!td) return;
    if (!(r.name in src)) td.textContent = "";
    else td.textContent = r.text ? String(src[r.name]) : Number(src[r.name]).toFixed(r.digits);
  });
}

// 左の列のリンクバジェット（損失の内訳）と「距離」の項目＝選んだ行の値（断面図・帯と同じく選んだ行に
// 連動・選ぶ前は空・I-263）。計算中は前の値を残して薄くする（今の版の値ではない）
function showRowReadouts() {
  const fresh = !!headline && headline.kind === "sheet" && headline.workspace === workspace;
  const it = selected === null ? null : sheetItems[selected];
  for (const id of READOUT_SECTIONS) document.getElementById(id).dataset.stale = fresh ? "" : "1";
  fillReadout("breakdown", it || {});
  fillReadout("distances", it || {});
  fillReadout("aims", it || {});
  fillReadout("clearances", it || {});
  showProfileTitle(it);
}

// 断面図の頭＝選んだ行の名前と判定（I-259＝帯の全体の集計と取り違えない）。選ぶ前は空
function showProfileTitle(it) {
  const title = document.getElementById("profile-title");
  if (!it) { title.replaceChildren(); return; }
  const name = el("span", { textContent: fmt(labels.profile_selected || "{name}", { name: it.label || "" }) });
  const chip = el("span", { className: "chip", textContent: it.word || "" });
  chip.dataset.word = it.word || "";
  title.replaceChildren(name, chip);
}

// ---- 見出し ---------------------------------------------------------------
function showHeadline(h) {
  headline = h;
  showSheetResults(h);
  showProfile(h);
  const band = document.getElementById("band");
  const word = document.getElementById("band-word");
  const detail = document.getElementById("band-detail");
  band.dataset.kind = h.kind;
  band.dataset.word = h.kind === "sheet" ? h.overall || "" : h.word || "";
  // 作業面の語と件数は全体の集計＝その面の名乗りを前に（I-259）。計算中も同じ面の集計
  const all = h.kind === "sheet" || h.kind === "computing" ? labels[`band_all_${h.workspace || workspace}`] : "";
  document.getElementById("band-all").textContent = all || "";
  if (h.kind === "sheet") {
    // 作業面＝全件そろえば全体の語と語ごとの件数（0 件も言う）・途中は進み具合
    word.textContent = h.overall || fmt(labels.sheet_progress || "", { done: h.done, total: h.total });
    // 語ごとの件数の札（I-264）＝1 件以上は判定の色・0 件は枠だけ。4 語とも必ず出す
    detail.replaceChildren(...Object.keys(h.counts || {}).map((k) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.dataset.word = k;
      if (!h.counts[k]) chip.dataset.zero = "1";
      chip.textContent = `${k} ${h.counts[k]}`;
      return chip;
    }));
  } else if (h.kind === "computing") {
    word.textContent = labels.computing || "";
    detail.textContent = h.total
      ? fmt(labels.fetching_pct || "", { pct: Math.floor((100 * h.done) / h.total) })
      : "";
  } else {
    word.textContent = labels[h.kind] || "";
    detail.textContent = h.message || "";
  }
  showBandExtras();
  showRowReadouts();
  showLink();
  sayBand();
}

// 判定の読み上げ（I-260）＝帯の語が決まったとき（全件そろった・誤り・つながらない）だけ、帯の字を
// 1 文にして `#band-say`（`aria-live`）へ。計算中と途中の件数の刻みは言わない・同じ文は繰り返さない
function sayBand() {
  const band = document.getElementById("band");
  const kind = band.dataset.kind;
  if (kind === "computing" || (kind === "sheet" && !band.dataset.word)) return;
  const say = bandText();
  const box = document.getElementById("band-say");
  if (box.textContent !== say) box.textContent = say;
}

// 帯の字を 1 文に（読み上げと、終わりの通知の本文＝I-236）
function bandText() {
  const text = (id) => [...document.getElementById(id).childNodes].map((n) => n.textContent.trim()).filter(Boolean);
  return [...text("band-all"), ...text("band-word"), ...text("band-detail")].join(" ");
}

// ---- 長い処理の終わりの知らせ（I-236） ----------------------------------------------
// 2026-12-06 経営者の選択＝表の計算（地形の取得を含む）は 10 秒以上かかったときだけ・地図のキャッシュは
// 取得の終わりと失敗。画面が前にあるときは何も出さない（`document.hidden` のときだけ）。
// - 窓の題（タスクバーの字）の頭に「✓ 完了」（失敗は「⚠ 停止」）＝許可によらず出し、前に戻ったら消す。
// - ブラウザの通知＝設定 `notify_done` が入で、許可があるときだけ。許可は起動して初めての長い処理で、画面が
//   前にあれば 1 回だけ聞く（Link は起動ごとにポートが変わる＝ブラウザの許可は起動をまたいで残らない）。
//   断ったら設定を切に送る（以後は聞かない・☰ の「表示」で入れ直せる）。途中の進み具合では出さない。
const LONG_MS = 10000;
const longTask = { since: 0, timer: null, seen: false, asked: false, mark: "" };
let appSettings = null;                          // 設定の今の値（`buildSettings` が置く）
let sendSetting = null;                          // 設定を 1 つ送る口（同上）
const baseTitle = document.title;

function notifyWanted() {
  return !!(appSettings && appSettings.values.notify_done) && "Notification" in window;
}

// 許可を聞く＝画面が前にあり、まだ決まっていない（`default`）ときに起動ごと 1 回だけ。
// `force`＝☰ で入れ直した（押した手で聞く＝設定の返事を待たない）
async function askNotify(force) {
  if (!("Notification" in window) || document.hidden || Notification.permission !== "default") return;
  if (!force && (longTask.asked || !notifyWanted())) return;
  longTask.asked = true;
  let got;
  try { got = await Notification.requestPermission(); } catch (e) { return; }
  if (got === "denied" && sendSetting) sendSetting("notify_done", false);
}

// 長い処理が終わった＝裏にいれば窓の題に印を付け、許可があれば通知を 1 回出す
function tellDone(ok, text, detail) {
  if (!document.hidden) return;
  longTask.mark = (ok ? labels.title_done : labels.title_failed) || "";
  document.title = `${longTask.mark} ${baseTitle}`;
  if (!notifyWanted() || Notification.permission !== "granted") return;
  // 出せない環境（例外）は題の印だけ
  try {
    const n = new Notification(text || baseTitle, { body: detail || "", tag: "radiosim-link-done" });
    n.onclick = () => { window.focus(); n.close(); };
  } catch (e) {
    return;
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  if (longTask.mark) {
    longTask.mark = "";
    document.title = baseTitle;
  }
  if (longTask.seen) askNotify(false);           // 裏にいる間に長くなった処理＝前に戻ったときに聞く
});

// 表の計算＝見出しで計算中かを読む（全件そろう・誤りで止まる＝終わり）。10 秒を越えたら許可を聞く
function watchSheetTask(h) {
  const busy = h.kind === "computing" || (h.kind === "sheet" && h.done !== h.total);
  if (busy) {
    if (!longTask.since) {
      longTask.since = Date.now();
      longTask.timer = setTimeout(() => { longTask.seen = true; askNotify(false); }, LONG_MS);
    }
    return;
  }
  if (!longTask.since) return;
  const took = Date.now() - longTask.since;
  longTask.since = 0;
  clearTimeout(longTask.timer);
  if (took < LONG_MS) return;
  const ok = h.kind === "sheet";
  tellDone(ok, ok ? labels.notify_sheet_done : labels.notify_sheet_failed, bandText());
}

// ---- 画面と計算の処理のつながり（B-388） -----------------------------------------
// 不変条件「画面の判定はいま画面に出ている入力から計算したもの。そうでない間は『計算中』か『不明』」。
// 受け取り（`poll`）が落ちている間・入力が届いていない間は、帯を「不明」と理由の 1 文にし、
// 表・断面図・内訳を薄くする（前の結果のまま有効に見せない）。届かなかった入力は 2 秒ごとに送り直す。
const RETRY_MS = 2000;
const link = { recv: false, send: "" };    // send＝"" | "down" | 断られた理由の 1 文

function linkReason() {
  const join = (a, b) => (/。$/.test(a) ? a + b : `${a} ${b}`);   // 日本語の文の間に空白を入れない
  if (link.recv) return join(labels.link_down || "", labels.link_stale || "");
  if (link.send === "down") return join(labels.link_unsent || "", labels.link_stale || "");
  return link.send;
}

function setLink(kind, value) {
  if (link[kind] === value) return;
  link[kind] = value;
  if (headline) showHeadline(headline);    // 戻ったら今の見出しで描き直す・落ちたら上書きする
}

// 帯を描いた最後に上書きする（送りだけ落ちている間も `poll` の成功で帯が戻らないように）
function showLink() {
  const why = linkReason();
  document.getElementById("band").dataset.link = why ? "lost" : "";
  if (!why) return;
  const band = document.getElementById("band");
  band.dataset.kind = "link";
  band.dataset.word = "";
  document.getElementById("band-word").textContent = labels.link_word || "";
  document.getElementById("band-detail").textContent = why;
  for (const id of ["band-all", "band-range", "band-flipped", "band-notes"]) document.getElementById(id).textContent = "";
  showBandScope([]);
  for (const id of ["sheet", "profile", ...READOUT_SECTIONS]) document.getElementById(id).dataset.stale = "1";
  drawSheetLines();
}

// サーバーへの POST＝つながらなければ `ok: false` と「つながっていません」の 1 文を返す応答の代わり
// （呼び手はいつもの `!r.ok` の道で 1 文を出す＝ブラウザの英語の例外を画面に出さない）
async function post(url, body) {
  try {
    return await fetch(url, { method: "POST", headers: HEAD, body: JSON.stringify(body || {}) });
  } catch (e) {
    const message = labels.link_down || String(e);
    return { ok: false, status: 0, json: async () => ({ message, error: message }) };
  }
}

// 送っている最中の入力の送り（`flush`・`flushSheet`・`sendWorkspace`）＝保存の前に待つ（B-410）
const sending = new Set();
function track(promise) {
  sending.add(promise);
  const done = () => { sending.delete(promise); };
  promise.then(done, done);
  return promise;
}

// 入力を送る＝"ok"・"down"（届かない＝呼び手が送り直す）・"rejected"（断られた＝理由を帯に出し、送り直さない）
async function sendInputs(body) {
  const r = await post("/api/inputs", body);
  if (r.ok) { setLink("send", ""); return "ok"; }
  if (r.status === 0 || r.status >= 500) { setLink("send", "down"); return "down"; }
  const d = await r.json().catch(() => ({}));
  setLink("send", fmt(labels.link_rejected || "", { why: d.message || d.error || String(r.status) }));
  return "rejected";
}

// 帯の判定の事情＝余裕度の幅・裏返る前提・0 m の点数（字はサーバーが帳票と同じ形で作る）と計算方式。
// 選んだ行の事情（B-384・判断点 ②＝どの面も同じ REVIEW の中身を表す）。
// 選ぶ前・計算中・別の面の結果のときは出さない（古い行の事情を今の結果に見せない）
function showBandExtras() {
  const range = document.getElementById("band-range");
  const flipped = document.getElementById("band-flipped");
  const notes = document.getElementById("band-notes");
  const h = headline || {};
  let src = null;
  if (h.kind === "sheet" && h.workspace === workspace && selected !== null) {
    src = (h.items || [])[selected] || null;
  }
  const has = !!src && "worst" in src && "best" in src;
  range.textContent = !has ? ""
    : fmt(labels.row_range || "", { worst: dB(src.worst), best: dB(src.best), label: src.label, base: dB(src.margin) });
  flipped.textContent = (src && src.flipped) || "";
  notes.textContent = ((src && src.dem_notes) || []).join(" · ");
  showBandScope((src && src.scope) || []);
  // 前の版の方式（v1＝3.9.x・v2＝Link 1.0）は何が違うかまで名乗る。既定（v3）は名前だけ
  const older = { v1: labels.calc_profile_v1, v2: labels.calc_profile_v2 }[calcProfile];
  document.getElementById("band-profile").textContent = older
    || fmt(labels.calc_profile || "", { id: calcProfile || "" });
}

// この結果の前提（B-393）＝字はサーバーが帳票と同じ形で作る。開け閉めは利用者のまま（中身だけ差し替える）
function showBandScope(lines) {
  const box = document.getElementById("band-scope");
  box.hidden = lines.length === 0;
  box.querySelector("summary").textContent = fmt(labels.scope_summary || "", { n: lines.length });
  const list = box.querySelector("ul");
  list.replaceChildren(...lines.map((text) => {
    const li = document.createElement("li");
    li.textContent = text;
    return li;
  }));
}

// 座標の欄＝十進度でも度分秒でも読む（`core/coords.py` の `_parse_one` と同じ規則・I-257）。
// サーバーは計算の写しで同じ規則で十進度へ直す＝ここは線とピンを引くためだけの読み。
const DMS_RE = /^\s*(\d+(?:\.\d+)?)\s*[°\s]\s*(?:(\d+(?:\.\d+)?)\s*['′\s]\s*)?(?:(\d+(?:\.\d+)?)\s*["″\s]?\s*)?([NSEWnsew])?\s*$/;
const DD_RE = /^\s*[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*$/;

function parseCoordPart(text) {
  if (DD_RE.test(text)) return parseFloat(text);
  const m = DMS_RE.exec(text);
  if (!m) return NaN;
  const value = parseFloat(m[1]) + parseFloat(m[2] || "0") / 60 + parseFloat(m[3] || "0") / 3600;
  return m[4] && "SWsw".includes(m[4]) ? -value : value;
}

function parseLatLon(text) {
  const parts = String(text).split(",").map(parseCoordPart);
  return parts.length === 2 && parts.every(Number.isFinite) ? parts : null;
}

// 度分秒＝秒は小数 1 桁・60.0 に丸まったら桁上げして秒は 0 に置く（`coords._format_dms_one`・B-034）
function dmsPart(value, positive, negative) {
  const hemi = value >= 0 ? positive : negative;
  const v = Math.abs(value);
  let deg = Math.trunc(v);
  const remMin = (v - deg) * 60;
  let minutes = Math.trunc(remMin);
  let seconds = (remMin - minutes) * 60;
  if (Math.round(seconds * 10) / 10 >= 60) {
    seconds = 0;
    minutes += 1;
  }
  if (minutes >= 60) {
    minutes -= 60;
    deg += 1;
  }
  const sec = seconds.toFixed(1).padStart(4, "0");
  return `${deg}°${String(minutes).padStart(2, "0")}'${sec}"${hemi}`;
}

// 欄へ書き戻す表記＝設定の「座標の表記」（`coordFormat`）に従う
let coordFormat = "dd";
function coordText(lat, lng) {
  return coordFormat === "dms"
    ? `${dmsPart(lat, "N", "S")}, ${dmsPart(lng, "E", "W")}`
    : `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
}

// 入力の集合の欄＝左の列（`input`／`select`）と、条件探索の「ベース」行の端点と空中線高（`data-base`・I-263）。
// ⚠️ 左の列は包む `label` にも同じ `data-key` がある＝`[data-key=…]` だけで探すと先に `label` が当たる
const FIELD = "#form :is(input, select)[data-key], #sheet-body input[data-base]";
const baseOf = (key) => document.querySelector(`#sheet-body input[data-base="${key}"]`);
// ベースの端点の今の字＝欄があれば欄（打ちかけ・ドラッグ中も）、無ければ入力の集合
const baseText = (key) => { const c = baseOf(key); return c ? c.value : (current[key] || ""); };

function showInputs(inputs) {
  current = inputs;
  document.querySelectorAll(FIELD).forEach((el) => {
    const key = el.dataset.key || el.dataset.base;
    if (document.activeElement !== el && !(key in pending)) el.value = inputs[key] || "";
  });
  showInherited();
}

// 表の空欄の薄字と条件探索のベース行の読むだけの値＝共通設定の今の値（I-259）。`data-inherit` は入力の集合の鍵
function showInherited() {
  document.querySelectorAll("#sheet-body [data-inherit]").forEach((e) => {
    const v = current[e.dataset.inherit] || "";
    if (e.tagName === "INPUT") e.placeholder = v;
    else e.textContent = e.choice ? e.choice(v) : v;
  });
}

// ---- 地図 -----------------------------------------------------------------
let cursor = null;
let dragging = false;

function escapeHtml(text) {
  const box = document.createElement("span");
  box.textContent = text;
  return box.innerHTML;
}

// 背景地図のタイル＝`{id, attribution, max_zoom}`（サーバーが渡す）。替えたら外して張り直す（I-257 の C）。
// 出典（B-133）＝地理院タイルの表示義務。字は帳票へ焼く地図と同じ 1 本（サーバが渡す）。
// 宣言した外部ソースの字は利用者のファイルの生の字＝HTML として読ませない。
// ソースの最大ズームより先はタイルを拡大して見せる（`maxNativeZoom`＝無いタイルを取りに行かない）。
let baseLayer = null;
function setBasemap(b) {
  if (!map || !b) return;
  if (baseLayer) map.removeLayer(baseLayer);
  baseLayer = L.tileLayer(`/tile/${b.id}/{z}/{x}/{y}.png`, {
    maxZoom: 18, maxNativeZoom: Math.min(b.max_zoom || 18, 18),
    attribution: escapeHtml(b.attribution || ""),
  }).addTo(map);
  baseLayer.bringToBack();
}

function initMap(basemap) {
  map = L.map("map", { zoomControl: true });
  // 前置き（Leaflet の名前と外のリンク）は出さない＝手元の道具から外へ誘わない。
  map.attributionControl.setPrefix(false);
  setBasemap(basemap);
  map.setView([35.0, 135.0], 5);
  cursor = L.marker([0, 0], {
    interactive: false, opacity: 0, keyboard: false,
    icon: L.divIcon({ className: "", iconSize: [10, 10], iconAnchor: [5, 5], html: '<div class="cursor"></div>' }),
  }).addTo(map);
  sheetLayer = L.layerGroup().addTo(map);
  map.on("zoomend", declutterNames);       // 寄せると札の間が開く＝隠した札を数え直す（B-397）
  // 作業面を変えると下の段の高さが変わる＝地図と断面図の両方を見張る
  const resized = new ResizeObserver(() => { map.invalidateSize(); drawProfile(); });
  resized.observe(document.getElementById("map"));
  resized.observe(document.getElementById("profile"));
  // 地図から地点を置く。小窓が開いていた左クリックは閉じるだけ（同じ所に開き直さない）
  map.on("preclick", () => { menuWasOpen = !!placeMenu && map.hasLayer(placeMenu); });
  map.on("click contextmenu", onMapClick);
}

// ---- 地図から地点を置く（3 つの面とも） ---------------------------------------
// 置き先は面ごと:
// - 条件探索＝表の「ベース」行の送信・受信座標（入力の集合の鍵・I-263）
// - 複数経路＝選んだ行の送信・受信座標（選んでいなければ、そこを TX にした行を足して選ぶ）
// - 中継経路＝座標が空の地点を上から埋め、空が無ければ末尾に地点を足す
// 左クリックは空の端点をその順に埋める。埋める所が無ければ（右クリックはいつも）置き先を選ぶメニューを出す。
// 書く字は選んだ表記。ベース行は待たずに 1 回だけ送り、表は面の入力を丸ごと送る（打ったときと同じ道）。
let placeMenu = null;
let menuWasOpen = false;
let placedOnMap = false;            // 地図から置いた後は、全部が見えているかぎり寄せ直さない


// 地図から置いた後に寄せるか＝見えている範囲から出たときだけ寄せる
const shouldFit = (bounds) => !(placedOnMap && map.getBounds().contains(bounds));

function placeEnd(key, ll) {
  placedOnMap = true;
  const value = latLonText(ll);
  const cell = baseOf(key);
  if (cell) cell.value = value;
  pending[key] = value;
  showInputs(Object.assign({}, current, { [key]: value }));   // 返事を待たずにピンを立てる
  if (timer) clearTimeout(timer);
  flush();
  drawSheetLines();                                            // 条件探索の仮のピン
}

function openPlaceMenu(ll, items) {
  const box = el("div", { className: "place-menu" },
    items.map(([text, act]) => button(text, () => { map.closePopup(); act(); })));
  placeMenu = L.popup({ closeButton: false, className: "place-popup", offset: [0, -4] })
    .setLatLng(ll).setContent(box).openOn(map);
}

function placeOnBase(ll, left) {
  if (left && !parseLatLon(baseText("start"))) return placeEnd("start", ll);
  if (left && !parseLatLon(baseText("end"))) return placeEnd("end", ll);
  openPlaceMenu(ll, [[labels.place_tx, () => placeEnd("start", ll)], [labels.place_rx, () => placeEnd("end", ll)]]);
}

function nextRowId(rows) {
  const used = rows.map((r) => parseInt(r.id, 10)).filter(Number.isFinite);
  return String(used.length ? Math.max(...used) + 1 : rows.length + 1);
}

function placeOnRow(ll, left) {
  const rows = sheets.batch;
  const row = selected !== null && selected < rows.length ? rows[selected] : null;
  const setCell = (key) => {
    placedOnMap = true;
    row[key] = latLonText(ll);
    renderSheet();
    markDirty(0);
  };
  const newRow = () => {
    placedOnMap = true;
    // 高さは末尾の行の値（無ければ入力の集合の値）を入れておく（空だとその行はすぐ ERROR＝地図に線が
    // 出ない）。ボタンで足す行は空のまま
    const last = rows[rows.length - 1] || {};
    rows.push({ id: nextRowId(rows), start: latLonText(ll), h_tx: last.h_tx || current.h_tx || "",
      h_rx: last.h_rx || current.h_rx || "" });
    renderSheet();
    selectRow(rows.length - 1);
    markDirty(0);
  };
  if (!row) return newRow();
  if (left && !parseLatLon(row.start || "")) return setCell("start");
  if (left && !parseLatLon(row.end || "")) return setCell("end");
  openPlaceMenu(ll, [[labels.place_tx, () => setCell("start")], [labels.place_rx, () => setCell("end")],
    [labels.map_new_row, newRow]]);
}

function placeWaypoint(ll) {
  const mh = sheets.multihop;
  const pts = mh.waypoints;
  const note = document.getElementById("sheet-note");
  const empty = pts.find((p) => !parseLatLon(p.coord || ""));
  let point = empty;
  if (!point && pts.length >= spec.limits.waypoints) {
    note.textContent = fmt(labels.map_point_limit || "", { n: spec.limits.waypoints });
    return;
  }
  if (!point) {
    point = { name: "", coord: "", h: "" };
    pts.push(point);
    syncHops(mh);
  }
  point.coord = latLonText(ll);
  // 高さが空なら入力の集合の値を入れておく（先頭＝送信アンテナ高・ほか＝受信アンテナ高）。空のままだと計算できない
  if (!String(point.h || "").trim()) point.h = (pts.indexOf(point) === 0 ? current.h_tx : current.h_rx) || "";
  note.textContent = "";
  placedOnMap = true;
  renderSheet();
  markDirty(0);
}

function onMapClick(e) {
  const left = e.type === "click";
  if (left && menuWasOpen) return;
  const ll = e.latlng.wrap();
  if (workspace === "scenario") placeOnBase(ll, left);
  else if (!sheets || !spec) return;
  else if (workspace === "batch") placeOnRow(ll, left);
  else if (workspace === "multihop") placeWaypoint(ll);
}

const latLonText = (ll) => coordText(ll.lat, ll.lng);

// ホバーの位置を測る線の両端＝選んだ件の両端（無ければ null）
function hoverEnds() {
  const it = selected === null ? null : sheetItems[selected];
  return it && it.tx && it.rx ? [L.latLng(it.tx), L.latLng(it.rx)] : null;
}

function onPathHover(e) {
  const ends = hoverEnds();
  if (!ends) return;
  const a = map.latLngToLayerPoint(ends[0]);
  const b = map.latLngToLayerPoint(ends[1]);
  const p = e.layerPoint;
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len2 = dx * dx + dy * dy;
  if (len2 > 0) setHover(Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2)));
}

// ---- 断面図（地図と連動＝ホバーの位置を両方に出す） -----------------------
let profile = null;
// 選んだ行の前提の内訳（I-283）＝REVIEW の件だけ `/api/profile` が `cases` を付ける。断面と一緒に取り・一緒に消す
let rowCases = null;
let hoverFrac = null;
// 条件探索の右下の図（I-280）＝"chart"（振った値とマージンのグラフ・既定）か "profile"（断面図）
let figureMode = "chart";
let figureForced = false;                  // 断面図の PNG を作る間だけ＝グラフの形でも断面図を描く
let sheetMeta = {};                        // 条件探索の見出しの形（mode・axis・values）
let chartSlots = [];                       // グラフの押せる所＝[左端 px, 右端 px, 件の番号]
const PAD = { l: 56, r: 16, t: 10, b: 34 };

function showProfile(h) {
  // 選んだ行の断面（`/api/profile` で版つきで取る）。版が進めば薄くする（内訳と同じ）
  const box = document.getElementById("profile");
  box.dataset.stale = h.kind === "sheet" && profileFor === `${h.version}:${selected}` ? "" : "1";
  fetchRowProfile(h);
  drawProfile();
}

function cssColor(name) {
  return getComputedStyle(document.getElementById("profile")).getPropertyValue(name).trim();
}

// 目盛りの刻み＝1・2・5 × 10^n
function niceStep(span, count) {
  const raw = span / Math.max(1, count);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const r = raw / mag;
  return (r <= 1 ? 1 : r <= 2 ? 2 : r <= 5 ? 5 : 10) * mag;
}

function profileExtent(p) {
  const ys = [];
  p.ground.forEach((v) => { if (v !== null) { ys.push(v); if (p.veg_h) ys.push(v + p.veg_h); } });
  p.los.forEach((v, i) => {
    if (v !== null && p.f1[i] !== null) ys.push(v + p.f1[i], v - p.f1[i]);
  });
  ys.push(p.tx[2], p.rx[2]);
  const finite = ys.filter(Number.isFinite);
  let lo = Math.min(...finite);
  let hi = Math.max(...finite);
  const margin = Math.max((hi - lo) * 0.06, 2);
  return [lo - margin, hi + margin];
}

// 地表の高さ（ホバーの字）＝折れ線を距離で補間
function groundAt(p, d) {
  const xs = p.ground_d;
  let i = 1;
  while (i < xs.length - 1 && xs[i] < d) i++;
  const x0 = xs[i - 1], x1 = xs[i], y0 = p.ground[i - 1], y1 = p.ground[i];
  if (y0 === null || y1 === null) return null;
  return x1 > x0 ? y0 + ((y1 - y0) * (d - x0)) / (x1 - x0) : y0;
}

function drawProfile() {
  // PNG を作る間は断面の形に＝内訳の形では canvas が隠れていて幅が 0（I-283）
  if (figureForced) document.getElementById("profile").dataset.fig = "profile";
  else syncFigure();
  if (casesShown()) { drawCases(); return; }          // REVIEW の行の前提の内訳（I-283）
  if (chartShown()) { drawChart(); return; }          // 条件探索のグラフの形（I-280）
  const canvas = document.getElementById("profile-canvas");
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (!w || !h) return;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const g = canvas.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const fg = getComputedStyle(document.body).color;
  const muted = cssColor("color");
  g.font = '12px "Segoe UI", "Yu Gothic UI", sans-serif';
  // 凡例は描く層だけ＝植生高 0 m なら「植生」を出さない（B-392）
  document.querySelector("#legend .vegetation").hidden = !(profile && profile.veg_h);
  if (!profile) {
    g.fillStyle = muted;
    g.textAlign = "center";
    const pick = selected === null;
    // 選んだ行が ERROR なら、断面の代わりにその 1 文（表では行の `title` にしか出ない）
    const it = selected !== null ? sheetItems[selected] : null;
    const why = it && it.word === "ERROR" && it.message;
    // 行を選ぶ前は「入力すると自動で計算」を先に（I-261＝初めての人が実行ボタンを探さない）
    const lines = why ? [why] : pick ? [labels.auto_calc, labels.pick_row] : [labels.profile_later];
    const said = lines.filter(Boolean);
    // 狭い窓でも両端で切れないよう、1 文ずつ描く幅で割る（B-441 のクラス点検）
    const drawn = said.flatMap((t) => wrapCanvasText(g, t, w - 24));
    drawn.forEach((t, i) => g.fillText(t, w / 2, h / 2 + (i - (drawn.length - 1) / 2) * 20));
    canvas.setAttribute("aria-label", said.join(" "));  // 絵の代わりの 1 文＝描いた字と同じ（I-260）
    return;
  }
  const p = profile;
  // 絵の代わりの 1 文（I-260）＝選んだ行の名前・判定・距離と、数値の載っている左の表の名前
  const shown = (selected !== null && sheetItems[selected]) || {};
  const xMax = p.rx[0] || 1;
  const [lo, hi] = profileExtent(p);
  // 曲率補正込みの注記（B-438）＝長い経路だけ。絵の代わりの 1 文にも同じ字を足す
  const note = curveNoteText(p, xMax, hi - lo, w - PAD.l - PAD.r, h - PAD.t - PAD.b);
  canvas.setAttribute("aria-label", fmt(labels.profile_alt || "", {
    name: shown.label || "", word: shown.word || "", km: ((p.rx[0] || 0) / 1000).toFixed(2),
    budget: labels.budget || "", distance: labels.distance || "",
  }) + (note ? ` ${note}` : ""));
  const px = (d) => PAD.l + (d / xMax) * (w - PAD.l - PAD.r);
  const py = (v) => h - PAD.b - ((v - lo) / (hi - lo)) * (h - PAD.t - PAD.b);

  // 目盛りと格子
  g.lineWidth = 1;
  g.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue("--line").trim();
  g.fillStyle = muted;
  const yStep = niceStep(hi - lo, 4);
  g.textAlign = "right";
  for (let v = Math.ceil(lo / yStep) * yStep; v <= hi; v += yStep) {
    const y = py(v);
    g.beginPath(); g.moveTo(PAD.l, y); g.lineTo(w - PAD.r, y); g.stroke();
    g.fillText(String(Math.round(v)), PAD.l - 6, y + 4);
  }
  const xStep = niceStep(xMax, 8);
  g.textAlign = "center";
  for (let d = 0; d <= xMax + 1e-9; d += xStep) {
    g.fillText(String(Math.round(d)), px(d), h - PAD.b + 14);
  }
  g.fillText(labels.dist_axis || "", PAD.l + (w - PAD.l - PAD.r) / 2, h - 4);
  g.save();
  g.translate(12, PAD.t + (h - PAD.t - PAD.b) / 2);
  g.rotate(-Math.PI / 2);
  g.fillText(labels.alt_axis || "", 0, 0);
  g.restore();

  // 地表と植生（帳票と同じ＝地表は下端から塗る・植生は地表の上に veg_h）
  const area = (top, bottom, color) => {
    g.beginPath();
    p.ground_d.forEach((d, i) => (i ? g.lineTo(px(d), py(top(i))) : g.moveTo(px(d), py(top(i)))));
    for (let i = p.ground_d.length - 1; i >= 0; i--) g.lineTo(px(p.ground_d[i]), py(bottom(i)));
    g.closePath();
    g.fillStyle = color;
    g.fill();
  };
  const gr = (i) => (p.ground[i] === null ? lo : p.ground[i]);
  const top = (i) => gr(i) + (p.veg_h || 0);
  area(gr, () => lo, cssColor("--pf-terrain"));
  if (p.veg_h) area(top, gr, cssColor("--pf-vegetation"));

  // 第 1 フレネルゾーン（標本の位置で ±F1）と見通し線。塗りは地表（と植生）より上だけ＝
  // 地形の茶に水色を重ねると植生の緑に見える（B-392）。地形に食い込む所は縁の線で見せる
  const zone = () => {
    g.beginPath();
    p.d.forEach((d, i) => (i ? g.lineTo(px(d), py(p.los[i] + p.f1[i])) : g.moveTo(px(d), py(p.los[i] + p.f1[i]))));
    for (let i = p.d.length - 1; i >= 0; i--) g.lineTo(px(p.d[i]), py(p.los[i] - p.f1[i]));
    g.closePath();
  };
  g.save();
  const last = p.ground_d.length - 1;
  g.beginPath();
  g.moveTo(0, py(top(0)));
  p.ground_d.forEach((d, i) => g.lineTo(px(d), py(top(i))));
  g.lineTo(w, py(top(last)));
  g.lineTo(w, 0);
  g.lineTo(0, 0);
  g.closePath();
  g.clip();
  zone();
  g.fillStyle = cssColor("--pf-fresnel");
  g.fill();
  g.restore();
  zone();
  g.strokeStyle = cssColor("--pf-fresnel-edge");
  g.lineWidth = 1;
  g.stroke();
  g.beginPath();
  g.setLineDash([6, 4]);
  g.strokeStyle = cssColor("--pf-los");
  g.lineWidth = 1.5;
  p.d.forEach((d, i) => (i ? g.lineTo(px(d), py(p.los[i])) : g.moveTo(px(d), py(p.los[i]))));
  g.stroke();
  g.setLineDash([]);

  // 空中線＝足元から絶対高まで
  g.strokeStyle = cssColor("--pf-antenna");
  g.lineWidth = 3;
  [p.tx, p.rx].forEach(([d, foot, top]) => {
    g.beginPath(); g.moveTo(px(d), py(foot)); g.lineTo(px(d), py(top)); g.stroke();
  });

  // 曲率の注記は線の上に描く（保存の PNG もこの絵を写すので一緒に載る）
  const noteLines = drawCurveNote(g, note, w - PAD.l - PAD.r, muted);

  // ホバーの位置（字は注記の下＝重ねない）
  if (hoverFrac !== null) {
    const d = hoverFrac * xMax;
    const x = px(d);
    g.strokeStyle = fg;
    g.lineWidth = 1;
    g.beginPath(); g.moveTo(x, PAD.t); g.lineTo(x, h - PAD.b); g.stroke();
    const ground = groundAt(p, d);
    const text = `${Math.round(d)} m · ${labels.legend_terrain || ""} ${ground === null ? "-" : ground.toFixed(1)} m`;
    g.fillStyle = fg;
    g.textAlign = "left";
    // 図の幅で行に割り（B-445＝割らずに左の縁へ留めると、図より長い字が右へはみ出す）、
    // 行ごとに線の右へ置く。右端に届く行は図の右の縁に揃える＝どの行も図の幅に入る
    wrapCanvasText(g, text, w - PAD.l - PAD.r).forEach((t, i) => {
      const tw = g.measureText(t).width;
      g.fillText(t, Math.max(PAD.l, Math.min(x + 6, w - PAD.r - tw)), PAD.t + 12 + (noteLines + i) * NOTE_LINE_PX);
    });
  }
}

const NOTE_LINE_PX = 14;

// 縦倍率＝縦方向が横方向の何倍に引き伸ばされて見えるか（`models.vertical_exaggeration` と同じ式）。
// 描いた軸の幅と高さ（px）と、軸に載せた距離と高さの幅（m）から出す＝窓の大きさで変わる
function verticalExaggeration(xSpan, ySpan, wPx, hPx) {
  if (!(ySpan > 0 && wPx > 0 && hPx > 0)) return 0;
  return (xSpan / ySpan) * (hPx / wPx);
}

// 「地形は等価地球の曲率補正込み・実標高ではない」の 1 文（3.9 の旧画面と同じ語・B-438）。
// k とふくらみはサーバーが差し込み済み（`webui/profile.py` の `curve_note`）・縦倍率だけここで
// 埋める。短い経路はサーバーが送らない＝空
function curveNoteText(p, xSpan, ySpan, plotW, plotH) {
  if (!p.curve_note) return "";
  return fmt(p.curve_note, { vexag: String(Math.round(verticalExaggeration(xSpan, ySpan, plotW, plotH))) });
}

// 注記を図の左上に描く（3.9 の旧画面と同じ所）。描いた行数を返す
function drawCurveNote(g, text, plotW, color) {
  if (!text) return 0;
  g.save();
  g.font = 'italic 11px "Segoe UI", "Yu Gothic UI", sans-serif';
  g.fillStyle = color;
  g.textAlign = "left";
  // 図の幅に入るよう割る（狭い窓でも右端で切れない＝B-441）
  const lines = wrapCanvasText(g, text, plotW - 12);
  lines.forEach((t, i) => g.fillText(t, PAD.l + 6, PAD.t + 12 + i * NOTE_LINE_PX));
  g.restore();
  return lines.length;
}

// 和字（かな・漢字・全角の記号）＝1 字ずつ割れる。それ以外は空白で割る（英語は語の途中で割らない）
const WIDE_CHAR = /[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]/;
// 行の頭に置かない字（閉じ括弧・句読点）＝前の行の末に付ける
const NO_LINE_HEAD = /^[\u3001\u3002\uff0c\uff0e\uff09\u300d\u300f\uff3d\uff5d\u3015\u30fb]$/;

// canvas に描く 1 文を、幅 maxW に入る行に割る（B-441）。入るならそのまま 1 行。
// 入らなければ括弧の前で割るのを先に（注記の本文と括弧の中の数字を分ける）、それでも入らない
// 部分は語（英語）か字（日本語）の切れ目で割る。1 語でも入らない語は字で割る
function wrapCanvasText(g, text, maxW) {
  if (!text) return [];
  const fits = (t) => g.measureText(t).width <= maxW;
  if (fits(text)) return [text];
  const cut = Math.max(text.lastIndexOf("（"), text.lastIndexOf(" ("));
  const parts = cut > 0 ? [text.slice(0, cut), text.slice(cut).trim()] : [text];
  const out = [];
  parts.forEach((part) => {
    const tokens = [];
    (part.match(/\s+|\S/gu) || []).forEach((ch) => {
      const prev = tokens.length ? tokens[tokens.length - 1] : "";
      const joins = !/\s/.test(ch) && !WIDE_CHAR.test(ch) && prev && !/\s/.test(prev) && !WIDE_CHAR.test(prev.slice(-1));
      if (joins) tokens[tokens.length - 1] += ch;
      else tokens.push(ch);
    });
    let line = "";
    const flush = () => { if (line.trim()) out.push(line.trim()); line = ""; };
    tokens.forEach((tok) => {
      if (NO_LINE_HEAD.test(tok) || fits(line + tok)) { line += tok; return; }
      flush();
      if (/\s/.test(tok)) return;
      if (fits(tok)) { line = tok; return; }
      [...tok].forEach((ch) => { if (line && !fits(line + ch)) flush(); line += ch; });
    });
    flush();
  });
  return out;
}

function setHover(frac) {
  hoverFrac = frac;
  const ends = hoverEnds();
  if (cursor) {
    if (frac === null || !ends) {
      cursor.setOpacity(0);
    } else {
      const [a, b] = ends;
      cursor.setLatLng([a.lat + (b.lat - a.lat) * frac, a.lng + (b.lng - a.lng) * frac]).setOpacity(1);
    }
  }
  drawProfile();
}

function hookProfile() {
  const canvas = document.getElementById("profile-canvas");
  canvas.addEventListener("mousemove", (e) => {
    if (chartShown() || !profile) return;              // グラフの形にホバーの位置は無い
    const right = canvas.clientWidth - PAD.r;
    setHover(Math.max(0, Math.min(1, (e.offsetX - PAD.l) / (right - PAD.l))));
  });
  canvas.addEventListener("mouseleave", () => setHover(null));
  // グラフの点か棒を押すと表の行を選ぶ（表と地図の連動と同じ向き）
  canvas.addEventListener("click", (e) => {
    if (!chartShown()) return;
    const slot = chartSlots.find(([a, b]) => e.offsetX >= a && e.offsetX < b);
    if (slot) selectRow(slot[2]);
  });
  document.querySelectorAll("#figure-pick button").forEach((b) => b.addEventListener("click", () => {
    figureMode = b.dataset.fig;
    drawProfile();
  }));
}
hookProfile();

// ---- 条件探索のグラフ（I-280）＝掃引は振った値とマージンの折れ線・比較は条件ごとの棒 ----------
// 新しい計算はしない＝件の `margin`・`worst`・`best`・`word` を描くだけ。グラフの PNG は作らない
const chartShown = () => workspace === "scenario" && figureMode === "chart" && !figureForced;
const casesShown = () => figureMode === "cases" && !figureForced;

function chartIsSweep() {
  return (sheetMeta.mode || (sheets && sheets.scenario && sheets.scenario.mode)) === "sweep";
}

// 振った軸の名前（単位つき）＝表の見出しと同じ字
function chartAxisText() {
  const key = sheetMeta.axis || (sheets && sheets.scenario && sheets.scenario.sweep.axis) || "";
  const name = ((spec && spec.sweep_axes) || []).find(([k]) => k === key);
  return withUnit(name ? name[1] : key, axisUnit(key));
}

// 頭の切り替えの印・凡例の出し分け・図の下の前提の 1 文。
// 「前提の内訳」のボタンは、選んだ行に内訳があるか内訳の形のときだけ（3 つの面とも）＝`body[data-cases]`。
// 「グラフ」は条件探索だけ（`style.css`）
function syncFigure() {
  const chart = chartShown();
  const shown = casesShown() ? "cases" : chart ? "chart" : "profile";
  document.getElementById("profile").dataset.fig = shown;
  document.body.dataset.cases = rowCases || figureMode === "cases" ? "1" : "";
  document.querySelectorAll("#figure-pick button").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.fig === shown));
  });
  const note = chart ? (chartIsSweep() ? labels.chart_note_sweep : labels.chart_note_compare) : "";
  document.getElementById("chart-note").textContent = fmt(note || "", { axis: chartAxisText() });
}

// ---- REVIEW の行の前提の内訳（I-283）＝判定が回した組み合わせごとの変えた前提・余裕度・判定 ----------
// 新しい計算はしない＝サーバーが判定と同じ数を並べて返す（`webui/worker._cases_fields`）。
// 固定した前提を名乗る＝要約の 1 文（振っていない前提）と、入力では動かせない前提の 1 文
function drawCases() {
  const box = document.getElementById("cases");
  const c = rowCases;
  if (!c) {
    box.replaceChildren(el("p", { className: "cases-wait", textContent: labels.cases_wait || "" }));
    return;
  }
  const sep = labels.list_sep || ", ";
  const [table, tbody] = [el("table", { className: "cases-table" }), el("tbody")];
  table.append(el("thead", {}, [el("tr", {}, [labels.cases_moved, labels.margin, labels.col_verdict]
    .map((t) => el("th", { textContent: t || "" })))]), tbody);
  c.rows.forEach((r) => {
    const word = el("span", { className: "chip", textContent: r.word });
    word.dataset.word = r.word;
    const tr = el("tr", {}, [
      el("td", { textContent: r.n ? r.moved.join(sep) : labels.cases_base || "" }),
      el("td", { className: "num", textContent: `${dB(r.margin)} dB` }),
      el("td", {}, [word]),
    ]);
    if (r.flips) tr.className = "flip";
    if (!r.n) tr.classList.add("base");
    tbody.append(tr);
  });
  const parts = [el("p", { textContent: fmt(labels.cases_summary || "", { n: c.rows.length }) }), table];
  if (c.fixed) parts.push(el("p", { className: "cases-fixed", textContent: c.fixed }));
  // 送る口＝複数経路と中継の区間だけ（条件探索の中ではもう条件探索にいる）
  const send = c.send || {};
  if (workspace !== "scenario" && (send.sweep || send.compare)) {
    const tools = el("div", { className: "cases-send" });
    if (send.sweep) tools.append(button(labels.cases_send_sweep, () => casesToScenario("sweep")));
    if (send.compare) tools.append(button(casesCompareText(send.compare), () => casesToScenario("compare")));
    parts.push(tools);
  }
  box.replaceChildren(...parts);
}

// 比較で送る前提の名前（例「環境区分、回折モデル」）＝条件の鍵の順
function casesCompareText(compare) {
  const keys = [...new Set(compare.flatMap((cond) => Object.keys(cond)))];
  return fmt(labels.cases_send_compare || "", {
    list: keys.map((k) => labels[`axis_${k}`] || k).join(labels.list_sep || ", "),
  });
}

// 選んだ行（複数経路の行・中継の区間）を条件探索のベースにして、裏返った前提を振る形を組む（I-283）。
// 端点と空中線高の写し方は「条件探索へ」（`rowToScenario`）と同じ＝行・区間だけの上書きはベースに入れず 1 文で知らせる
function casesToScenario(kind) {
  const send = rowCases && rowCases.send;
  if (!send || selected === null) return;
  const what = kind === "sweep" ? labels.cases_send_sweep : casesCompareText(send.compare);
  const sc = sheets.scenario;
  let ends;
  if (workspace === "batch") {
    if (selected >= sheets.batch.length) return;
    ends = batchRowEnds(selected);
  } else {
    ends = hopEnds(selected);
    if (!ends) return;
  }
  if (kind === "sweep") {
    sc.mode = "sweep";
    sc.sweep = Object.assign({}, sc.sweep, send.sweep);
  } else {
    sc.mode = "compare";
    sc.compare = send.compare.map((cond) => Object.assign({}, cond));
  }
  dirty.add("scenario");                   // 今の面でなく条件探索の表を送る（`markDirty` は今の面に付く）
  moveToScenario(ends, "cases_sent", { what });
  flushSheet();
}

// 中継の区間 i の両端（鎖＝点 i → 点 i+1）＝座標と高さを条件探索のベースへ
function hopEnds(i) {
  const mh = sheets.multihop;
  const a = mh.waypoints[i];
  const b = mh.waypoints[i + 1];
  if (!a || !b) return null;
  const pick = (v) => String(v || "").trim();
  const changes = {};
  [["start", a.coord], ["end", b.coord], ["h_tx", a.h], ["h_rx", b.h]].forEach(([k, v]) => {
    if (pick(v)) changes[k] = pick(v);
  });
  const name = (k, p) => pick(p.name) || `P${k + 1}`;
  const hop = mh.hop_rf[i] || {};
  const rest = BATCH_INHERIT.filter((k) => pick(hop[k])).map((k) => (spec.row_overrides || {})[k] || k);
  return { changes, name: `${name(i, a)} → ${name(i + 1, b)}`, rest };
}

// 判定ごとの点の形（色だけで区別しない）＝OK 丸・REVIEW 菱形・NG ×
function drawMark(g, word, x, y, r) {
  const color = verdictColor(word);
  g.fillStyle = color;
  g.strokeStyle = color;
  g.lineWidth = 2.5;
  g.beginPath();
  if (word === "NG") {
    g.moveTo(x - r, y - r); g.lineTo(x + r, y + r);
    g.moveTo(x + r, y - r); g.lineTo(x - r, y + r);
    g.stroke();
    return;
  }
  if (word === "REVIEW") {
    const d = r + 1.5;
    g.moveTo(x, y - d); g.lineTo(x + d, y); g.lineTo(x, y + d); g.lineTo(x - d, y);
    g.closePath();
  } else {
    g.arc(x, y, r, 0, 2 * Math.PI);
  }
  g.fill();
}

const chartNum = (v) => (v === undefined || v === null ? NaN : Number(v));
const tickText = (v) => String(Number(Number(v).toPrecision(6)));

// 幅に入らない字は末尾を「…」に（比較の条件名）
function fitText(g, text, maxW) {
  if (g.measureText(text).width <= maxW) return text;
  let t = text;
  while (t.length > 1 && g.measureText(`${t}…`).width > maxW) t = t.slice(0, -1);
  return `${t}…`;
}

function drawChart() {
  const canvas = document.getElementById("profile-canvas");
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  chartSlots = [];
  if (!w || !h) return;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const g = canvas.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const fg = getComputedStyle(document.body).color;
  const muted = cssColor("color");
  g.font = '12px "Segoe UI", "Yu Gothic UI", sans-serif';
  const sweep = chartIsSweep();
  const items = sheetItemsWs === "scenario" ? sheetItems : [];
  const values = sheetMeta.values || [];
  const pts = items.map((it, i) => ({
    i, it, word: it.word,
    x: sweep ? chartNum(i < values.length ? values[i] : it.label) : i,
    m: chartNum(it.margin), lo: chartNum(it.worst), hi: chartNum(it.best),
  }));
  const drawn = pts.filter((p) => Number.isFinite(p.m) && Number.isFinite(p.x));
  if (!drawn.length) {
    // まだ件が無い（計算中・入力待ち）か、全件が ERROR＝その 1 文
    const err = items.find((it) => it.word === "ERROR" && it.message);
    const said = [err ? err.message : labels.chart_wait || ""].filter(Boolean);
    g.fillStyle = muted;
    g.textAlign = "center";
    const lines = said.flatMap((t) => wrapCanvasText(g, t, w - 24));
    lines.forEach((t, k) => g.fillText(t, w / 2, h / 2 + (k - (lines.length - 1) / 2) * 20));
    canvas.setAttribute("aria-label", said.join(" "));
    return;
  }
  const axisText = chartAxisText();
  canvas.setAttribute("aria-label", fmt((sweep ? labels.chart_alt_sweep : labels.chart_alt_compare) || "", {
    axis: axisText, n: String(drawn.length),
  }));

  // 縦の範囲＝マージン・前提の幅・0 dB を入れる
  const ys = [0];
  drawn.forEach((p) => [p.m, p.lo, p.hi].forEach((v) => { if (Number.isFinite(v)) ys.push(v); }));
  let lo = Math.min(...ys);
  let hi = Math.max(...ys);
  const padY = Math.max((hi - lo) * 0.08, 1);
  lo -= padY;
  hi += padY;
  const plotW = w - PAD.l - PAD.r;
  const plotH = h - PAD.t - PAD.b;
  const py = (v) => h - PAD.b - ((v - lo) / (hi - lo)) * plotH;
  let px;
  if (sweep) {
    const xs = drawn.map((p) => p.x);
    let x0 = Math.min(...xs);
    let x1 = Math.max(...xs);
    if (x1 === x0) { x0 -= 1; x1 += 1; }
    const padX = (x1 - x0) * 0.04;
    x0 -= padX;
    x1 += padX;
    px = (x) => PAD.l + ((x - x0) / (x1 - x0)) * plotW;
  } else {
    const slot = plotW / Math.max(1, items.length);
    px = (i) => PAD.l + (i + 0.5) * slot;
  }

  // 目盛りと格子
  const line = getComputedStyle(document.documentElement).getPropertyValue("--line").trim();
  g.lineWidth = 1;
  g.strokeStyle = line;
  g.fillStyle = muted;
  g.textAlign = "right";
  const yStep = niceStep(hi - lo, 4);
  for (let v = Math.ceil(lo / yStep) * yStep; v <= hi; v += yStep) {
    const y = py(v);
    g.beginPath(); g.moveTo(PAD.l, y); g.lineTo(w - PAD.r, y); g.stroke();
    g.fillText(tickText(v), PAD.l - 6, y + 4);
  }
  g.textAlign = "center";
  if (sweep) {
    const xs = drawn.map((p) => p.x);
    const span = Math.max(...xs) - Math.min(...xs) || 1;
    const xStep = niceStep(span, Math.max(2, Math.floor(plotW / 70)));
    for (let x = Math.ceil(Math.min(...xs) / xStep) * xStep; x <= Math.max(...xs) + 1e-9; x += xStep) {
      g.fillText(tickText(x), px(x), h - PAD.b + 14);
    }
    g.fillText(axisText, PAD.l + plotW / 2, h - 4);
  } else {
    const slot = plotW / Math.max(1, items.length);
    items.forEach((it, i) => g.fillText(fitText(g, it.label || "", slot - 4), px(i), h - PAD.b + 14));
  }
  g.save();
  g.translate(12, PAD.t + plotH / 2);
  g.rotate(-Math.PI / 2);
  g.fillText(withUnit(labels.margin, "dB"), 0, 0);
  g.restore();

  // 0 dB の線（合否の境）
  g.strokeStyle = fg;
  g.lineWidth = 1.5;
  g.beginPath(); g.moveTo(PAD.l, py(0)); g.lineTo(w - PAD.r, py(0)); g.stroke();

  const band = verdictColor("REVIEW");
  if (sweep) {
    // 前提の幅の帯と折れ線＝値の順に。マージンの無い件（ERROR）で切る
    const order = drawn.slice().sort((a, b) => a.x - b.x);
    const runs = [];
    order.forEach((p) => {
      const prev = runs.length ? runs[runs.length - 1] : null;
      const last = prev && prev[prev.length - 1];
      const gap = last && pts.slice(Math.min(last.i, p.i) + 1, Math.max(last.i, p.i)).some((q) => !Number.isFinite(q.m));
      if (!prev || gap) runs.push([p]);
      else prev.push(p);
    });
    g.save();
    g.globalAlpha = 0.25;
    g.fillStyle = band;
    runs.forEach((run) => {
      const ok = run.filter((p) => Number.isFinite(p.lo) && Number.isFinite(p.hi));
      if (!ok.length) return;
      g.beginPath();
      ok.forEach((p, k) => (k ? g.lineTo(px(p.x), py(p.hi)) : g.moveTo(px(p.x), py(p.hi))));
      for (let k = ok.length - 1; k >= 0; k--) g.lineTo(px(ok[k].x), py(ok[k].lo));
      g.closePath();
      g.fill();
      if (ok.length === 1) g.fillRect(px(ok[0].x) - 3, py(ok[0].hi), 6, py(ok[0].lo) - py(ok[0].hi));
    });
    g.restore();
    g.strokeStyle = fg;
    g.lineWidth = 1.5;
    runs.forEach((run) => {
      g.beginPath();
      run.forEach((p, k) => (k ? g.lineTo(px(p.x), py(p.m)) : g.moveTo(px(p.x), py(p.m))));
      g.stroke();
    });
    // 押せる所＝隣の点との中ほどで区切る
    order.forEach((p, k) => {
      const left = k ? (px(order[k - 1].x) + px(p.x)) / 2 : 0;
      const right = k < order.length - 1 ? (px(p.x) + px(order[k + 1].x)) / 2 : w;
      chartSlots.push([left, right, p.i]);
    });
  } else {
    // 比較＝0 dB からマージンまでの棒・前提の幅のひげ
    const slot = plotW / Math.max(1, items.length);
    const barW = Math.min(36, slot * 0.5);
    drawn.forEach((p) => {
      const x = px(p.x);
      const top = Math.min(py(0), py(p.m));
      g.save();
      g.globalAlpha = 0.35;
      g.fillStyle = verdictColor(p.word);
      g.fillRect(x - barW / 2, top, barW, Math.abs(py(p.m) - py(0)));
      g.restore();
      if (Number.isFinite(p.lo) && Number.isFinite(p.hi)) {
        g.strokeStyle = fg;
        g.lineWidth = 1.5;
        g.beginPath();
        g.moveTo(x, py(p.lo)); g.lineTo(x, py(p.hi));
        g.moveTo(x - 6, py(p.lo)); g.lineTo(x + 6, py(p.lo));
        g.moveTo(x - 6, py(p.hi)); g.lineTo(x + 6, py(p.hi));
        g.stroke();
      }
    });
    items.forEach((it, i) => chartSlots.push([px(i) - slot / 2, px(i) + slot / 2, i]));
  }

  // 判定の点（選んだ件は輪で囲む）
  drawn.forEach((p) => {
    const x = px(p.x);
    const y = py(p.m);
    if (p.i === selected) {
      g.strokeStyle = fg;
      g.lineWidth = 1.5;
      g.beginPath(); g.arc(x, y, 9, 0, 2 * Math.PI); g.stroke();
    }
    drawMark(g, p.word, x, y, 4.5);
  });
}

// ---- 作業面（ステージ10c）＝切り替え・面の表・地図の全経路・行の断面図 ------------
let spec = null;                           // サーバーの `sheet_spec()`
let sheetExports = [];                     // 外から足した成果物（`webui/addons.py`・13a）＝Lite は空
let workspace = "batch";
let current = {};                          // 入力の集合（ベースの行と区間の薄字）
let sheets = null;                         // 面の入力＝画面で直した写し（送る元）
let batchOnServer = null;                  // サーバーが持つと分かっている複数経路の表（行ごとの JSON・B-417）
const batchInFlight = new Map();           // 送り番号 → 返事を待っている表の写し（届いたかは分からない・B-420）
let batchSeq = 0;                          // 表を送った番号（`batchInFlight` の鍵）
const sheetsInFlight = {};                 // 返事を待っている面の送りの数（B-418）
const rowsJson = (rows) => (rows || []).map((r) => JSON.stringify(r));
const dirty = new Set();                   // 送りかけの面
let sheetTimer = null;
let inflight = 0;
let wsPending = 0;
let headline = { kind: "computing" };
let calcProfile = null;                    // 開いたファイルの計算方式（`v1`／`v2`・B-383）
let sheetItems = [];                       // 直近の作業面の結果（表と地図）
let sheetItemsWs = null;
let selected = null;                       // 選んだ行（件の番号）
// 中継の点の表で選んだ点（点の番号・B-399）＝描き直しの外に持つ（点を足す・消す・ポーリングで描き直しても残る）
let focusPoint = null;
let profileFor = null;                     // 手元の断面の "版:件"
let sheetLayer = null;
let fittedSig = "";

const dB = (v) => Number(v).toFixed(dbDigits);

function el(tag, props, children) {
  const e = document.createElement(tag);
  Object.assign(e, props || {});
  (children || []).forEach((c) => e.append(c));
  return e;
}

function button(text, onClick, disabled) {
  const b = el("button", { type: "button", textContent: text || "", disabled: !!disabled });
  b.addEventListener("click", onClick);
  return b;
}

// 対象を名乗るボタン（B-389）＝`target()` が `{at, name}` か null（対象が無い＝押せない）。削除と
// 「条件探索で調べる」（I-270）。選び直し・地点の欄へ入る・欄を打つたびに `refreshDelete()` で名乗り直す
let targetButtons = [];
const refreshDelete = () => targetButtons.forEach((f) => f());
function targetButton(label, target, act) {
  const b = button(label, () => {
    const t = target();
    if (t) act(t.at);
  });
  const refresh = () => {
    const t = target();
    b.textContent = t ? fmt(labels.del_target || "{label} ({name})", { label: label || "", name: t.name }) : label || "";
    b.disabled = !t;
  };
  targetButtons.push(refresh);
  refresh();
  return b;
}
const deleteButton = targetButton;

// 共通設定を引き継ぐ欄＝空欄の薄字は共通設定の今の値（`showInherited` が追う・I-259）
function inheritInput(obj, key, inputKey) {
  const i = cellInput(obj, key, "num", current[inputKey] || "");
  i.dataset.inherit = inputKey;
  return i;
}

// 表の欄＝打ったら面の入力を丸ごと送る（300ms 待つ）
function cellInput(obj, key, cls, placeholder) {
  const i = el("input", { value: obj[key] || "", className: cls || "", spellcheck: false, autocomplete: "off" });
  i.cellOf = [obj, key];                   // 地図のピンが動かしている間に、この欄を探して字を替える
  if (placeholder) i.placeholder = placeholder;
  i.addEventListener("input", () => { obj[key] = i.value; markDirty(DEBOUNCE_MS); });
  return i;
}

const cellInputOf = (obj, key) => [...document.querySelectorAll("#sheet-body input")]
  .find((i) => i.cellOf && i.cellOf[0] === obj && i.cellOf[1] === key);

function cellSelect(obj, key, options, blank) {
  const s = el("select");
  if (blank) s.append(el("option", { value: "", textContent: "" }));
  options.forEach(([v, t]) => s.append(el("option", { value: v, textContent: t })));
  s.value = obj[key] || "";
  s.addEventListener("change", () => { obj[key] = s.value; markDirty(0); });
  return s;
}

function td(child, cls) {
  const c = el("td", { className: cls || "" });
  if (child !== undefined) c.append(child);
  return c;
}

// `pinned`＝先頭の 4 列（名前と結果の 3 列）を横に送っても左に残す表（I-260・`withResults` の表）
function gridTable(heads, pinned) {
  const table = el("table", { className: pinned ? "grid pinned" : "grid" });
  table.append(el("thead", {}, [el("tr", {}, heads.map((h) => el("th", { textContent: h || "" })))]));
  const body = el("tbody");
  table.append(body);
  return [table, body];
}

// 列見出しの単位（I-259）＝語の後ろに括弧で（列の字 `col_freq` の「周波数(MHz)」と同じ形）
const withUnit = (label, unit) => (unit ? `${label || ""}(${unit})` : label || "");
const axisUnit = (key) => (spec && spec.units && spec.units[key]) || "";

// 結果の 3 列（判定・マージン・受信レベル）は名前の列のすぐ右＝入力の列が多くても横に送らずに見える
const resultHeads = () => [labels.col_verdict, withUnit(labels.margin, "dB"), withUnit(labels.p_rx, "dBm")];
const withResults = (heads) => heads.slice(0, 1).concat(resultHeads(), heads.slice(1));

// 結果の 3 列を持つ行（先頭の欄＝名前の後ろに差す）＝件の番号で結果を差す
function itemRow(item, cells) {
  const results = ["word result", "num result", "num result"].map((c) => td(undefined, c));
  const tr = el("tr", {}, cells.slice(0, 1).concat(results, cells.slice(1)));
  tr.dataset.item = String(item);
  tr.tabIndex = -1;                        // 行そのものにも焦点が当たる（上下キーで選ぶ・I-260＝`markRows`）
  // 押しても、Tab で行の欄に入っても選ぶ（キーボードでも断面図が追う・I-260）。同じ行なら選び直さない
  const pick = () => { if (selected !== item) selectRow(item); };
  tr.addEventListener("click", pick);
  tr.addEventListener("focusin", pick);
  return tr;
}

// 選んだ行の印と、Tab で入る行（選んだ行・無ければ先頭の 1 行だけ＝行ごとに Tab を止めない・I-260）
function markRows() {
  const rows = [...document.querySelectorAll("#sheet-body tr[data-item]")];
  const any = rows.some((tr) => Number(tr.dataset.item) === selected);
  rows.forEach((tr, k) => {
    const me = Number(tr.dataset.item) === selected;
    tr.setAttribute("aria-selected", String(me));
    tr.tabIndex = me || (!any && k === 0) ? 0 : -1;
  });
}

// 上下キーで隣の行へ（I-260）＝行に焦点があれば行を、欄にあれば隣の行の同じ列の欄へ（焦点が入ると選ぶ）。
// 選択式の欄は上下で値を替えるので動かさない
function onSheetKey(ev) {
  if ((ev.key !== "ArrowUp" && ev.key !== "ArrowDown") || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
  const t = ev.target;
  const tr = t.closest && t.closest("tr[data-item]");
  if (!tr || t.tagName === "SELECT") return;
  const rows = [...tr.closest("table").querySelectorAll("tr[data-item]")];
  const next = rows[rows.indexOf(tr) + (ev.key === "ArrowUp" ? -1 : 1)];
  if (!next) return;
  ev.preventDefault();
  const cell = t === tr ? null : next.cells[t.closest("td").cellIndex];
  const field = cell && cell.querySelector("input, select");
  if (field) { field.focus(); return; }
  selectRow(Number(next.dataset.item));
  next.focus();
}

// 名前と結果の 3 列の左の位置＝見出しの幅を測って表の変数へ（`style.css` の `.grid.pinned`・I-260）
function pinColumns() {
  document.querySelectorAll("#sheet-body table.pinned").forEach((t) => {
    const heads = t.tHead.rows[0].cells;
    let x = 0;
    for (let k = 1; k < 4 && k < heads.length; k++) {
      x += heads[k - 1].getBoundingClientRect().width;
      t.style.setProperty(`--pin${k}`, `${x}px`);
    }
  });
}

// 表の欄の読み上げ名＝「行名・列名」（I-260）。行名は先頭の欄の字（打つ欄ならその値・空なら行の番号）
function labelRow(tr) {
  const table = tr.closest("table");
  const heads = [...table.tHead.rows[0].cells].map((th) => th.textContent);
  const first = tr.cells[0];
  const box = first && first.querySelector("input");
  const k = [...tr.parentElement.rows].indexOf(tr);
  const row = (box ? box.value.trim() : first ? first.textContent.trim() : "") || tr.dataset.fallback || String(k + 1);
  [...tr.cells].forEach((c, i) => {
    c.querySelectorAll("input, select").forEach((f) => {
      f.setAttribute("aria-label", fmt(labels.cell_label || "{row} {col}", { row, col: heads[i] || "" }));
    });
  });
}

function labelCells() {
  document.querySelectorAll("#sheet-body table.grid tbody tr").forEach(labelRow);
}

function markDirty(delay) {
  refreshDelete();                         // 名前や ID の欄を打ったら、削除のボタンの名乗りも替える
  dirty.add(workspace);
  if (sheetTimer) clearTimeout(sheetTimer);
  sheetTimer = setTimeout(flushSheet, delay);
}

// 表の送りは 1 本ずつ（B-421＝サーバーは並列に受けるので、重ねて送ると反映の順が入れ替わり、
// 後から直した値が先の送りで上書きされうる）。前の送りの返事を待ってから、その時の送りかけを送る。
// 並んで待っている間も「送りかけ」＝ポーリングの面で画面を戻さない（`inflight`）
let sheetChain = Promise.resolve();

function flushSheet() {
  sheetTimer = null;
  inflight++;
  const p = sheetChain.then(sendSheets).finally(() => { inflight--; });
  sheetChain = p.catch(() => {});
  return track(p);
}

async function sendSheets() {
  // 送りかけを全部ここで引き取る＝待っているタイマー（打ちかけ・前の送りの送り直し）も外す（B-422＝
  // 並んだ送りの前の送りが終わり際に掛けた送り直しが、全部届いた後まで残って保存を止めていた）
  if (sheetTimer) { clearTimeout(sheetTimer); sheetTimer = null; }
  const body = {};
  dirty.forEach((name) => { body[name] = sheets[name]; });
  dirty.clear();
  const names = Object.keys(body);
  if (!names.length) return;               // 前の送りが載せ終えた
  const sentBatch = body.batch ? rowsJson(body.batch) : null;   // 送った時点の写し（後で打ち直しても変わらない）
  const seq = sentBatch ? ++batchSeq : 0;
  if (sentBatch) batchInFlight.set(seq, sentBatch);
  names.forEach((name) => { sheetsInFlight[name] = (sheetsInFlight[name] || 0) + 1; });
  try {
    // 届かなければ面を送りかけへ戻して送り直す（今の写しを送る＝待つ間の打ち直しも載る・B-388）
    const got = await sendInputs({ sheets: body });
    if (got === "down") names.forEach((name) => dirty.add(name));
    else if (got === "ok" && sentBatch) batchOnServer = sentBatch;   // 1 本ずつなので返事の順＝反映の順
  } finally {
    batchInFlight.delete(seq);
    names.forEach((name) => { sheetsInFlight[name] -= 1; });
  }
  if (dirty.size && !sheetTimer) sheetTimer = setTimeout(flushSheet, RETRY_MS);
}

// 面の切り替えを送る＝届くまで送り直す（その間はポーリングの古い面で戻さない）。
// 1 本ずつ送り、順が来た時の面を送る（B-423＝A→B→A と重ねても、サーバーが最後に反映するのは今の面）
let wsChain = Promise.resolve();

function sendWorkspace() {
  wsPending++;
  const p = wsChain.then(async () => {
    const key = workspace;
    const got = await sendInputs({ workspace: key });
    return got === "down" && key === workspace;        // 届かず、面もそのまま＝送り直す
  });
  wsChain = p.catch(() => {});
  track(p).then((retry) => {
    if (!retry) { wsPending--; return; }
    setTimeout(() => { wsPending--; sendWorkspace(); }, RETRY_MS);
  }, () => { wsPending--; });
}

function sheetBusy() {
  const a = document.activeElement;
  const typing = a && document.getElementById("sheet").contains(a) && /^(INPUT|SELECT)$/.test(a.tagName);
  // ピンを動かしている間もポーリングの面で差し替えない（つかんでいる行・点を古い写しにしない）
  return sheetTimer !== null || inflight > 0 || typing || dragging;
}

// ポーリングの面の入力＝表の中に焦点が無く送りかけも無いときだけ描き直す
function receiveSheets(s) {
  if (!s || (sheets && sheetBusy())) return;
  batchOnServer = rowsJson(s.batch);       // サーバーが持つ表＝閉じるときに直した行を見分ける元（B-417）
  if (sheets && JSON.stringify(s) === JSON.stringify(sheets)) return;
  sheets = s;
  renderSheet();
}

function buildTabs() {
  const nav = document.getElementById("tabs");
  nav.replaceChildren();
  spec.workspaces.forEach((w) => {
    const b = button(w.label, () => {
      if (w.key === workspace) return;
      wsNote = null;                       // 人が面を替えたら、前の面へ移したときの知らせは消す
      setWorkspace(w.key);
      sendWorkspace();                     // 送り終えるまでポーリングの古い面で戻さない
    });
    b.setAttribute("role", "tab");
    b.dataset.ws = w.key;
    nav.append(b);
  });
}

// 面を移したときの知らせ（I-270）＝`{ws, text}`。ポーリングの返事の行き違いで面が一度戻っても、
// その面へ戻ったときにまた出す（人がタブで面を替えるまで持つ）
let wsNote = null;

function setWorkspace(key) {
  const changed = key !== workspace;
  workspace = key;
  document.body.dataset.ws = key;
  document.querySelectorAll("#tabs button").forEach((b) => {
    b.setAttribute("aria-selected", String(b.dataset.ws === key));
  });
  if (!changed) return;
  if (map) map.closePopup();                       // 地点を置くメニューの置き先は面ごとに違う
  selected = null;
  focusPoint = null;
  profile = null;
  rowCases = null;
  profileFor = null;
  hoverFrac = null;
  if (key !== sheetItemsWs) sheetItems = [];
  document.getElementById("sheet-note").textContent = wsNote && wsNote.ws === key ? wsNote.text : "";
  renderSheet();
  drawSheetLines();
  drawProfile();
  showRowReadouts();
  showBandExtras();
}

function renderSheet() {
  const tools = document.getElementById("sheet-tools");
  const body = document.getElementById("sheet-body");
  tools.replaceChildren();
  body.replaceChildren();
  targetButtons = [];
  if (!spec || !sheets) return;
  if (workspace === "batch") renderBatch(tools, body);
  else if (workspace === "scenario") renderScenario(tools, body);
  else renderMultihop(tools, body);
  tools.append(button(labels.save_csv, saveSheetCsv));   // 成果物の保存は道具の右端（10d）
  // KML は複数経路だけ＝全件の `summary.kml` と、選んだ行の詳しい `path.kml`（I-263＝1 回線の面で
  // 保存できた形を残す）。中継・条件探索は旧画面にも無い
  if (workspace === "batch") tools.append(button(labels.save_kml, saveSheetKml), button(labels.save_path_kml, saveRowKml));
  // 外から足した成果物（`webui/addons.py`・13a）＝この面のものだけ右端に。何も足されていなければ何も出ない
  sheetExports.filter((x) => x.workspaces.includes(workspace))
    .forEach((x) => tools.append(button(x.label, (ev) => saveSheetExport(x, ev.currentTarget))));
  labelCells();
  showSheetResults(headline);
}

// 複数経路の空欄が共通設定を引き継ぐ列（`batch._parse_csv_row` の `_opt_float`＝空なら共通設定）
const BATCH_INHERIT = ["freq", "gain_tx", "gain_rx"];

// 行の名前＝ID か、空なら行の番号（削除・条件探索のボタンが名乗る）
const batchRowName = (rows, at) => String(rows[at].id || "").trim() || String(at + 1);

// 行だけが持てる値（`core.batch_csv_schema` の任意列）のうち条件探索のベースへ写さないもの＝計算の値を
// 替えるのは `freq`・`gain_tx`・`gain_rx`。`feeder_loss_db`・`env_class` は実測の記録で計算を変えない
// （`core.residuals` が分類に使うだけ）が、写さないことは同じなので一緒に知らせる
const ROW_OVERRIDES = ["freq", "gain_tx", "gain_rx", "feeder_loss_db", "env_class"];

// 選んだ行を条件探索で調べる（I-270・経営者「端点と高さだけ渡す」）＝行の送信点・受信点・空中線高を
// 条件探索のベース（入力の集合の `start`・`end`・`h_tx`・`h_rx`）へ写し、面を条件探索へ移す。
// 行だけの上書きはベースに入れない（ベースは共通設定＝ほかの面の計算を変えない）＝あれば 1 文で知らせる。
// 空の欄は写さない（ベースの今の値を残す）
function rowToScenario(at) {
  moveToScenario(batchRowEnds(at), "to_scenario_done");
}

// 複数経路の行 at の端点と空中線高・名前・ベースへ写さない上書きの列名
function batchRowEnds(at) {
  const row = sheets.batch[at];
  const changes = {};
  spec.base_ends.forEach((c) => {
    const v = String(row[c.key] || "").trim();
    if (v) changes[c.key] = v;
  });
  const rest = ROW_OVERRIDES.filter((k) => String(row[k] || "").trim())
    .map((k) => (spec.row_overrides || {})[k] || k);
  return { changes, name: batchRowName(sheets.batch, at), rest };
}

// 端点と空中線高をベースへ写して面を条件探索へ移す。知らせの 1 文は `labels[noteKey]`（`{name}`・`{rest}`＋extra）
function moveToScenario(ends, noteKey, extra) {
  const { changes, name, rest } = ends;
  Object.assign(pending, changes);
  showInputs(Object.assign({}, current, changes));   // 返事を待たずにベース行へ（`placeEnd` と同じ）
  if (timer) clearTimeout(timer);
  flush();
  const sep = labels.list_sep || ", ";
  const restText = rest.length ? fmt(labels.to_scenario_rest || "", { cols: rest.join(sep) }) : "";
  wsNote = { ws: "scenario", text: fmt(labels[noteKey] || "", Object.assign({ name, rest: restText }, extra)).trim() };
  setWorkspace("scenario");
  sendWorkspace();
}

// 複数経路＝行の追加・削除（選んだ行・無ければ末尾）・CSV の読み込み
function renderBatch(tools, body) {
  const rows = sheets.batch;
  tools.append(
    button(labels.add_row, () => {
      rows.push({ id: nextRowId(rows) });
      renderSheet();
      markDirty(0);
    }),
    deleteButton(labels.del_row, () => {
      if (!rows.length) return null;
      const at = selected !== null && selected < rows.length ? selected : rows.length - 1;
      return { at, name: batchRowName(rows, at) };
    }, (at) => {
      rows.splice(at, 1);
      selected = null;
      renderSheet();
      markDirty(0);
    }),
    el("span", { className: "sep" }),
    // 選んだ行だけ（選んでいなければ押せない＝末尾の行へは落とさない）
    targetButton(labels.to_scenario, () => (selected !== null && selected < rows.length
      ? { at: selected, name: batchRowName(rows, selected) } : null), rowToScenario),
    el("span", { className: "sep" }),
    button(labels.import_csv, () => document.getElementById("csv-file").click()),
  );
  const cols = spec.batch;
  const [table, tbody] = gridTable(withResults(cols.map((c) => c.label)), true);
  rows.forEach((r, i) => {
    tbody.append(itemRow(i, cols.map((c) => {
      if (BATCH_INHERIT.includes(c.key)) return td(inheritInput(r, c.key, c.key));
      const cls = c.key === "start" || c.key === "end" ? "coord" : c.key === "note" || c.key === "id" ? "text" : "num";
      return td(cellInput(r, c.key, cls, c.hint));
    })));
  });
  body.append(el("div", { className: "hint", textContent: labels.hint_inherit || "" }), table);
}

async function importCsv(file) {
  const note = document.getElementById("sheet-note");
  note.className = "";
  note.textContent = "";
  const r = await post("/api/batch_csv", { text: await file.text() });
  if (!r.ok) {
    const e = await r.json().catch(() => ({}));
    note.textContent = e.message || e.error || String(r.status);   // 見出しの誤りは表の上に出す
  }
}

// ---- 仕切り（I-260）＝地図と下の段の高さ・表と断面図の幅を変える ------------------------------
// 値は割合で `style` に書く（窓の大きさが変わっても比が残る）。どちらの側も最低 SPLIT_MIN px は残す。
// つかんで動かすか、焦点を当てて矢印キーで 1 段 SPLIT_STEP %。地図と断面図は ResizeObserver が描き直す
const SPLIT_MIN = 140;
const SPLIT_STEP = 4;

function makeSplit(bar, target, vertical) {
  // vertical＝上下に動かす（地図と下の段）。全体＝地図＋下の段の高さ／下の段の幅
  const whole = () => (vertical
    ? document.getElementById("map").offsetHeight + target.offsetHeight
    : target.parentElement.clientWidth);
  const size = () => (vertical ? target.offsetHeight : target.offsetWidth);
  const set = (px) => {
    const all = whole();
    if (all <= 2 * SPLIT_MIN) return;
    const v = Math.min(Math.max(px, SPLIT_MIN), all - SPLIT_MIN);
    // 割合の元は箱の親＝下の段の高さは右の列（帯と切り替えの行を含む）・表の幅は下の段
    const base = vertical ? target.parentElement.clientHeight : target.parentElement.clientWidth;
    if (vertical) target.style.height = `${(100 * v) / base}%`;
    else target.style.flexBasis = `${(100 * v) / base}%`;
    bar.setAttribute("aria-valuenow", String(Math.round((100 * v) / all)));
  };
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.setAttribute("aria-controls", target.id);
  bar.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    bar.setPointerCapture(ev.pointerId);
    bar.dataset.drag = "1";
    const from = vertical ? ev.clientY : ev.clientX;
    const start = size();
    const move = (e) => set(start + (vertical ? from - e.clientY : (e.clientX - from)));
    const stop = () => {
      delete bar.dataset.drag;
      bar.removeEventListener("pointermove", move);
      bar.removeEventListener("pointerup", stop);
      bar.removeEventListener("pointercancel", stop);
    };
    bar.addEventListener("pointermove", move);
    bar.addEventListener("pointerup", stop);
    bar.addEventListener("pointercancel", stop);
  });
  // 下の段は上へ動かすと広がる＝上キーで広げる。表は右へ動かすと広がる＝右キーで広げる
  const keys = vertical ? { ArrowUp: 1, ArrowDown: -1 } : { ArrowRight: 1, ArrowLeft: -1 };
  bar.addEventListener("keydown", (ev) => {
    if (!(ev.key in keys)) return;
    ev.preventDefault();
    set(size() + (keys[ev.key] * SPLIT_STEP * whole()) / 100);
  });
  bar.setAttribute("aria-valuenow", String(Math.round((100 * size()) / (whole() || 1))));
}

makeSplit(document.getElementById("split-lower"), document.getElementById("lower"), true);
makeSplit(document.getElementById("split-sheet"), document.getElementById("sheet"), false);

// ペインの表示（I-281）＝設定の `pane_*`（全部の面で共通）を body の data 属性へ。隠すのは CSS。
// 出し直した地図と断面図は寸法が 0 から戻る＝ResizeObserver も描き直すが、ここでも 1 度描き直す
const PANES = ["pane_inputs", "pane_map", "pane_sheet", "pane_figure"];

function applyPanes(values) {
  const b = document.body.dataset;
  const was = PANES.map((k) => b[paneAttr(k)] || "").join();
  PANES.forEach((k) => { b[paneAttr(k)] = values[k] === false ? "off" : ""; });
  if (PANES.map((k) => b[paneAttr(k)]).join() === was) return;
  requestAnimationFrame(() => { map.invalidateSize(); drawProfile(); });
}

function paneAttr(key) {
  return key.replace(/_(\w)/g, (_m, c) => c.toUpperCase());     // pane_map → paneMap（data-pane-map）
}

// 表のキーボード（I-260）＝上下キーで行を移る。先頭の欄（名前・ID）を打ったらその行の読み上げ名を替える
document.getElementById("sheet-body").addEventListener("keydown", onSheetKey);
document.getElementById("sheet-body").addEventListener("input", (ev) => {
  const c = ev.target.closest("td");
  if (c && c.cellIndex === 0) labelRow(c.parentElement);
});

document.getElementById("csv-file").addEventListener("change", (ev) => {
  const f = ev.target.files[0];
  ev.target.value = "";
  if (f) importCsv(f);
});

// 条件探索の「ベース」行の端点と空中線高＝入力の集合の鍵へ書く（I-263＝左の列から移した）。
// 左の列の欄と同じ道＝打ったら待って 1 回送る（面の入力ではない）
function baseCell(c) {
  const key = c.key;
  const i = el("input", {
    value: key in pending ? pending[key] : current[key] || "",
    className: key === "start" || key === "end" ? "coord" : "num", spellcheck: false, autocomplete: "off",
  });
  i.dataset.base = key;
  if (c.hint) i.placeholder = c.hint;
  i.addEventListener("input", onEdit);
  return td(i);
}

// 条件探索＝比較（行＝条件・先頭のベースは端点と空中線高を打ち、ほかは左の列の値を読むだけ）と
// 掃引（軸・開始・終了か刻み・点数＋ベース行の端点と空中線高）
function renderScenario(tools, body) {
  const ends = spec.base_ends;
  const endOf = (key) => ends.find((c) => c.key === key);
  const coords = ends.filter((c) => c.key === "start" || c.key === "end");
  const sc = sheets.scenario;
  const mode = (m, text) => {
    const b = button(text, () => { sc.mode = m; renderSheet(); markDirty(0); });
    b.setAttribute("aria-pressed", String(sc.mode === m));
    return b;
  };
  tools.append(mode("compare", labels.tab_compare), mode("sweep", labels.tab_sweep), el("span", { className: "sep" }));
  if (sc.mode === "compare") {
    tools.append(
      button(labels.add_cond, () => { sc.compare.push({}); renderSheet(); markDirty(0); },
        sc.compare.length >= spec.limits.compare),
      // ベース（件 0）は消さない＝選んだのがベースなら末尾の条件
      deleteButton(labels.del_cond, () => {
        if (!sc.compare.length) return null;
        const at = selected !== null && selected >= 1 && selected <= sc.compare.length ? selected - 1 : sc.compare.length - 1;
        return { at, name: fmt(labels.cond_n || "{n}", { n: at + 1 }) };
      }, (at) => {
        sc.compare.splice(at, 1);
        selected = null;
        renderSheet();
        markDirty(0);
      }),
    );
    const cols = spec.compare;
    const [table, tbody] = gridTable(withResults([""].concat(coords.map((c) => c.label),
      cols.map((c) => withUnit(c.label, axisUnit(c.key))))), true);
    const choice = (c, v) => ((c.options || []).find(([k]) => k === v) || [v, v])[1];
    // ベースの読むだけの値＝共通設定の今の値（左の列を替えたら追う）
    const readOnly = (c) => {
      const cell = td(choice(c, current[c.input] || ""), "num");
      cell.dataset.inherit = c.input;
      cell.choice = (v) => choice(c, v);
      return cell;
    };
    // ベース＝送信・受信座標と空中線高は打つ欄（条件は空中線高だけ上書きでき、座標は全条件で同じ）
    const base = itemRow(0, [td(labels.base, "name")].concat(coords.map(baseCell), cols.map((c) => (
      endOf(c.input) ? baseCell(endOf(c.input)) : readOnly(c)))));
    base.className = "base";
    tbody.append(base);
    sc.compare.forEach((cond, i) => {
      tbody.append(itemRow(i + 1, [td(fmt(labels.cond_n || "", { n: i + 1 }), "name")].concat(coords.map(() => td()), cols.map((c) => td(
        c.options ? cellSelect(cond, c.key, c.options, true) : inheritInput(cond, c.key, c.input),
      )))));
    });
    body.append(table);
  } else {
    const sw = sc.sweep;
    const unit = axisUnit(sw.axis);       // 開始・終了は振る軸の単位（I-259）
    // 軸を替えたら描き直す＝表の見出しと開始・終了の単位を新しい軸に（送るのは `cellSelect` の口）
    const axisPick = cellSelect(sw, "axis", spec.sweep_axes, false);
    axisPick.addEventListener("change", renderSheet);
    // 範囲は「終了」か「刻み」で打つ（I-282）＝切り替えた欄を描き直す。両方の値は持ち続ける（空の by は終了）
    if (sw.by !== "step") sw.by = "to";
    const byPick = cellSelect(sw, "by", [["to", withUnit(labels.to, unit)], ["step", withUnit(labels.step, unit)]], false);
    byPick.addEventListener("change", renderSheet);
    tools.append(
      el("label", {}, [labels.axis || "", axisPick]),
      el("label", {}, [withUnit(labels.from, unit), cellInput(sw, "from", "num")]),
      el("label", {}, [byPick, cellInput(sw, sw.by, "num")]),
      el("label", {}, [labels.points || "", cellInput(sw, "points", "num")]),
    );
    tools.querySelectorAll("input").forEach((i) => { i.style.width = "64px"; });
    const axis = (spec.sweep_axes.find(([k]) => k === sw.axis) || ["", ""])[1];
    // 先頭の tbody＝ベース行（端点と空中線高を打つ・件ではない＝結果の列は空）。掃引の行は次の tbody
    const [table, tbody] = gridTable(withResults([withUnit(axis, unit)]).concat(ends.map((c) => c.label)), true);
    const base = el("tr", { className: "base" }, [td(labels.base, "name")].concat(resultHeads().map(() => td()), ends.map(baseCell)));
    tbody.append(base);
    table.append(el("tbody", { id: "sweep-rows" }));
    body.append(table);
  }
}

// 掃引の行は結果の件から作る（入力は軸・範囲・点数とベース行だけ）。点数が同じでも範囲や刻みを
// 替えると値が替わる＝行の数が同じなら値の字だけ書き直す（I-282 の写しで、古い値の字が残っていた）
function fillSweepRows() {
  const tbody = document.getElementById("sweep-rows");
  if (!tbody) return;
  if (tbody.children.length === sheetItems.length) {
    [...tbody.children].forEach((tr, i) => { tr.firstChild.textContent = sheetItems[i].label; });
    return;
  }
  const blanks = () => spec.base_ends.map(() => td());
  tbody.replaceChildren(...sheetItems.map((it, i) => itemRow(i, [td(it.label, "num")].concat(blanks()))));
}

// 区間の表の行数を点の数 − 1 にそろえる（足りなければ空欄＝共通設定の行を足す）
function syncHops(mh) {
  const want = Math.max(0, mh.waypoints.length - 1);
  while (mh.hop_rf.length < want) mh.hop_rf.push({ freq: "", gain_tx: "", gain_rx: "" });
  mh.hop_rf.length = want;
}

// 中継＝経路 ID・備考・点の表（名前・座標・高さ）と区間の表（空欄は共通設定）
function renderMultihop(tools, body) {
  const mh = sheets.multihop;
  const pts = mh.waypoints;
  const name = (i) => (pts[i] && pts[i].name.trim()) || `P${i + 1}`;
  const isRelay = (i) => i !== null && i >= 1 && i <= pts.length - 2;
  tools.append(
    // 空なら計算・保存で `P1-P{点の数}` が付く＝薄字で見せる（`sheets.auto_path_id` と同じ字）
    el("label", {}, [labels.route_id || "", cellInput(mh, "path_id", "text", `P1-P${pts.length}`)]),
    el("label", {}, [labels.note || "", cellInput(mh, "note", "text")]),
    el("span", { className: "sep" }),
    button(labels.add_point, () => { pts.push({ name: "", coord: "", h: "" }); syncHops(mh); renderSheet(); markDirty(0); },
      pts.length >= spec.limits.waypoints),
    // 消すのは中継点だけ（B-389）＝先頭（送信点）と末尾（受信点）は消さない。点の表で選んだ点（行を押すか
    // 欄に入る・B-399）が中継点ならそれ、無ければ（または端点なら）末尾の中継点。端点を替えるときは欄を書き換える
    deleteButton(labels.del_point, () => {
      if (pts.length < 3) return null;
      const at = isRelay(focusPoint) ? focusPoint : pts.length - 2;
      return { at, name: name(at) };
    }, (at) => {
      pts.splice(at, 1);
      mh.hop_rf.splice(Math.max(0, Math.min(at - 1, mh.hop_rf.length - 1)), 1);
      syncHops(mh);
      selected = null;
      // 選んでいた点を消したら、同じ位置へ詰めてきた点を選ぶ（受信点なら 1 つ前）＝続けて消せる
      if (focusPoint === at && !isRelay(at)) focusPoint = isRelay(at - 1) ? at - 1 : null;
      else if (focusPoint !== null && focusPoint > at) focusPoint -= 1;   // 受信点を選んでいた＝受信点のまま
      renderSheet();
      markDirty(0);
    }),
  );
  const [ptable, pbody] = gridTable(spec.waypoints.map((c) => c.label));
  ptable.classList.add("points");
  // 点の行を押すか欄に入ると選ぶ（区間の表の行と同じ印＝`aria-selected`）。区間の表の選びとは別
  const markPoints = () => [...pbody.children].forEach((tr, k) => tr.setAttribute("aria-selected", String(k === focusPoint)));
  pts.forEach((p, i) => {
    const tr = el("tr", {}, spec.waypoints.map((c) => td(cellInput(p, c.key, c.key === "coord" ? "coord" : c.key === "h" ? "num" : "text"))));
    const pick = () => {
      if (focusPoint === i) return;
      focusPoint = i;
      markPoints();
      refreshDelete();
    };
    tr.addEventListener("click", pick);
    tr.addEventListener("focusin", pick);
    tr.dataset.fallback = `P${i + 1}`;         // 名前が空の点の読み上げ名（区間の名前と同じ）
    pbody.append(tr);
  });
  markPoints();
  const [htable, hbody] = gridTable(withResults([labels.section].concat(spec.hops.map((c) => c.label))), true);
  mh.hop_rf.forEach((hop, i) => {
    hbody.append(itemRow(i, [td(`${name(i)} → ${name(i + 1)}`, "name")].concat(
      spec.hops.map((c) => td(inheritInput(hop, c.key, c.key))))));
  });
  body.append(el("h3", { textContent: labels.waypoints || "" }), ptable,
    el("h3", { textContent: labels.hops || "" }), el("div", { id: "hint", className: "hint", textContent: labels.hint_inherit || "" }), htable);
}

// 見出しの結果を表の結果の列へ（件の番号で差す）。今の面の今の版でなければ薄くする
function showSheetResults(h) {
  const fresh = h.kind === "sheet" && h.workspace === workspace;
  if (fresh) {
    sheetItems = h.items || [];
    sheetItemsWs = workspace;
    if (workspace === "scenario") sheetMeta = { mode: h.mode, axis: h.axis, values: h.values || [] };
  }
  document.getElementById("sheet").dataset.stale = fresh ? "" : "1";
  fillSweepRows();
  document.querySelectorAll("#sheet-body tr[data-item]").forEach((tr) => {
    const i = Number(tr.dataset.item);
    const it = sheetItems[i];
    const [w, m, p] = tr.querySelectorAll("td.result");
    w.textContent = it ? it.word : "";
    w.dataset.word = it ? it.word : "";
    m.textContent = it && "margin" in it ? dB(it.margin) : "";
    p.textContent = it && "p_rx" in it ? dB(it.p_rx) : "";
    tr.title = (it && it.message) || "";
  });
  markRows();
  pinColumns();                             // 結果の字で列の幅が変わる
  drawSheetLines(fresh && h.done === h.total);
}

function verdictColor(word) {
  const name = { OK: "--ok", NG: "--ng", REVIEW: "--review", ERROR: "--err" }[word] || "--wait";
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// 面の入力から立てるピン＝計算の結果を待たずに置いた所が見え、ドラッグで動かせる
// 複数経路＝選んだ行の T・R／中継＝各地点の番号／条件探索＝ベース行の T・R
// 各ピンは [位置, 字, 書き手]。書き手 `write(LatLng, 離したか)` は動かしている間は欄だけを替え、離したら送る
function draftPins() {
  const out = [];
  const add = (text, label, write) => {
    const at = parseLatLon(text || "");
    if (at) out.push([at, label, write]);
  };
  // 表の行・点＝欄の字を替え、離したら面の入力を丸ごと送る（打ったときと同じ道）
  const cell = (obj, key) => (ll, done) => {
    obj[key] = latLonText(ll);
    const input = cellInputOf(obj, key);
    if (input) input.value = obj[key];
    if (!done) return;
    placedOnMap = true;
    renderSheet();
    markDirty(0);
  };
  // ベース行（入力の集合）＝欄の字を替え、離したら 1 回だけ送る
  const field = (key) => (ll, done) => {
    if (done) return placeEnd(key, ll);
    const input = baseOf(key);
    if (input) input.value = latLonText(ll);
  };
  if (workspace === "batch" && sheets && selected !== null && sheets.batch[selected]) {
    const row = sheets.batch[selected];
    add(row.start, "T", cell(row, "start"));
    add(row.end, "R", cell(row, "end"));
  } else if (workspace === "multihop" && sheets) {
    sheets.multihop.waypoints.forEach((p, i) => add(p.coord, String(i + 1), cell(p, "coord")));
  } else if (workspace === "scenario") {
    add(baseText("start"), "T", field("start"));
    add(baseText("end"), "R", field("end"));
  }
  return out;
}

function makeDraftPin([at, text, write]) {
  const marker = L.marker(at, {
    draggable: true, keyboard: false, zIndexOffset: 1000,   // 選んでいない行の小さい T・R より上
    icon: L.divIcon({ className: "", iconSize: [22, 22], iconAnchor: [11, 11], html: `<div class="pin draft">${text}</div>` }),
  }).addTo(sheetLayer);
  // 動かしている間は欄と線が一緒に動き、離したときに 1 回だけ送る（地形の取得は端点が決まったときだけ）。
  // 線は結果の線のうち、つかんだ所を端に持つもの（複数経路は選んだ行・条件探索は 1 本・中継は前後の区間）
  let ends = [];
  marker.on("dragstart", () => {
    dragging = true;
    const from = marker.getLatLng();
    ends = [];
    sheetLayer.eachLayer((layer) => {
      if (!(layer instanceof L.Polyline)) return;
      if (workspace === "batch" && layer.item !== selected) return;   // 同じ地点を持つほかの行は動かさない
      layer.getLatLngs().forEach((p, i) => { if (p.equals(from, 1e-6)) ends.push([layer, i]); });
    });
  });
  marker.on("drag", (e) => {
    write(e.latlng.wrap(), false);
    ends.forEach(([line, i]) => {
      const pts = line.getLatLngs();
      pts[i] = e.latlng;
      line.setLatLngs(pts);
    });
  });
  marker.on("dragend", () => {
    dragging = false;
    ends = [];
    write(marker.getLatLng().wrap(), true);
  });
}

// 複数経路の選んでいない行の端の小さい T・R（I-271）＝押すとその行を選ぶ（選んだ行は動かせる大きいピン）
function addEndMarks(it, i) {
  [[it.tx, "T", ""], [it.rx, "R", " rx"]].forEach(([at, text, cls]) => {
    const mark = L.marker(at, {
      keyboard: false, bubblingMouseEvents: false,
      icon: L.divIcon({ className: "", iconSize: [16, 16], iconAnchor: [8, 8], html: `<div class="pin mini${cls}">${text}</div>` }),
    }).addTo(sheetLayer);
    mark.on("click", () => selectRow(i));
  });
}

// 線の中ほどの経路名の札（B-397＝旧画面の I-001 の札）。複数経路だけ＝中継は地点の番号のピン・
// 条件探索は 1 本で名前が要らない。
// 札は線のツールチップでなく、中点に置く印（`divIcon`）にする（I-276）＝Leaflet の常時表示のツールチップは
// 置くたびに札の寸法（`offsetWidth`）を読み、400 本では 1 回の描き直しが約 1 秒かかった。印は寸法を読まず、
// 中央へ寄せるのは CSS（`.path-name .path-label`）、枠の色は判定の語（`data-word`）で CSS が決める
function addPathName(line, it, word) {
  const at = map.unproject(map.project(it.tx, 0).add(map.project(it.rx, 0)).divideBy(2), 0);
  const name = L.marker(at, {
    pane: "tooltipPane", interactive: false, keyboard: false,
    icon: L.divIcon({
      className: "path-name", iconSize: null,
      html: `<div class="leaflet-tooltip path-label" data-word="${escapeHtml(word || "")}">${escapeHtml(it.label)}</div>`,
    }),
  }).addTo(sheetLayer);
  name.item = line.item;
  name.isName = true;
}

// 札が重なったら後のものを隠す（選んだ行の札が先・ほかは表の順）＝線が多くても地図が字で埋まらない。
// 寄せると広がって出てくる（`zoomend` で数え直す）。
// 読み（`getBoundingClientRect`）と書き（`hidden`）を混ぜない＝混ぜると 1 枚ごとに配置を計算し直す（I-276）
function declutterNames() {
  if (!sheetLayer) return;
  const tips = [];
  sheetLayer.eachLayer((layer) => {
    const mark = layer.isName && layer.getElement();
    if (mark) tips.push([layer.item === selected ? -1 : layer.item, mark.firstChild]);
  });
  tips.sort((a, b) => a[0] - b[0]);
  tips.forEach(([, elm]) => elm.classList.remove("hidden"));
  const rects = tips.map(([, elm]) => elm.getBoundingClientRect());
  const kept = [];
  const hide = [];
  rects.forEach((r, k) => {
    const hit = kept.some((q) => r.left < q.right && q.left < r.right && r.top < q.bottom && q.top < r.bottom);
    if (hit) hide.push(tips[k][1]);
    else kept.push(r);
  });
  hide.forEach((elm) => elm.classList.add("hidden"));
}

// 地図＝各件の送信→受信を語の色で・選んだ件を太く。全件そろって座標の組が変われば全体へ合わせる
// 複数経路は各線に経路名の札（B-397）と、選んでいない行の端に小さい T・R（I-271）
// ピンを動かしている間は描き直さない（つかんでいるピンを消さない）
function drawSheetLines(complete) {
  if (!sheetLayer || dragging) return;
  sheetLayer.clearLayers();
  draftPins().forEach(makeDraftPin);
  const stale = document.getElementById("sheet").dataset.stale === "1";
  const bounds = [];
  // 条件探索は全件が同じ経路＝1 本だけ（選んだ件の語・選んでいなければ全体の語）
  const one = workspace === "scenario";
  const whole = headline.kind === "sheet" && headline.overall ? headline.overall : "";
  sheetItems.forEach((it, i) => {
    if (!it.tx || !it.rx) return;
    if (one && (selected !== null ? i !== selected : i !== 0)) return;
    const word = one && selected === null ? whole : it.word;
    const line = L.polyline([it.tx, it.rx], {
      color: verdictColor(word), weight: i === selected || one ? 6 : 3, opacity: stale ? 0.45 : 0.9,
      bubblingMouseEvents: false,          // 線を押したら行を選ぶだけ（地点を置くメニューを開かない）
    }).addTo(sheetLayer);
    line.item = i;                         // ピンを動かすとき、どの件の線かを見分ける
    line.on("click", () => selectRow(i));
    if (workspace === "batch") {
      if (it.label) addPathName(line, it, word);
      if (i !== selected) addEndMarks(it, i);
    }
    if (i === selected) {
      line.on("mousemove", onPathHover);
      line.on("mouseout", () => setHover(null));
    }
    bounds.push(it.tx, it.rx);
  });
  const sig = JSON.stringify(bounds);
  if (complete && bounds.length && sig !== fittedSig) {
    fittedSig = sig;
    if (shouldFit(L.latLngBounds(bounds))) map.fitBounds(L.latLngBounds(bounds), { padding: [40, 40], maxZoom: 15 });
  }
  declutterNames();
}

function selectRow(i) {
  selected = i;
  profile = null;
  rowCases = null;
  profileFor = null;
  hoverFrac = null;
  markRows();
  drawSheetLines();
  showProfile(headline);
  showRowReadouts();
  showBandExtras();
  refreshDelete();
}

// 選んだ行の断面図＝その件が今の版で済んでいれば 1 回だけ取る（版が変われば取り直す）
async function fetchRowProfile(h) {
  if (selected === null || h.kind !== "sheet" || h.workspace !== workspace) return;
  if (selected >= (h.items || []).length) return;        // まだその件が済んでいない
  const key = `${h.version}:${selected}`;
  if (profileFor === key) return;
  profileFor = key;
  let r;
  try {
    r = await fetch(`/api/profile?v=${h.version}&item=${selected}`, { headers: HEAD });
  } catch (e) {
    r = { ok: false, status: 0 };
  }
  if (profileFor !== key) return;                         // 待つ間に選び直した
  if (r.status === 0 || r.status >= 500) {
    // 届かない＝取れなかった印を消して 2 秒後に取り直す（同じ版のまま取り直さないことが無いように・B-388）
    profileFor = null;
    setTimeout(() => { if (headline === h) fetchRowProfile(h); }, RETRY_MS);
    return;
  }
  const got = r.ok ? await r.json() : {};
  profile = got.profile || null;
  rowCases = got.cases || null;
  document.getElementById("profile").dataset.stale = headline.version === h.version ? "" : "1";
  drawProfile();
}

// ---- 窓の絵（I-238）＝`brand.svg` の `<g id="icon">` を単独の SVG にして favicon へ ----------
// 元は brand.svg の 1 つ（exe の icon.ico も同じ `icon` から焼く）＝ここで絵を書き写さない。
async function setFavicon() {
  try {
    const text = await (await fetch("brand.svg")).text();
    const doc = new DOMParser().parseFromString(text, "image/svg+xml");
    const icon = doc.getElementById("icon");
    const defs = doc.querySelector("defs");
    if (!icon || !defs) return;
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", icon.getAttribute("data-viewbox") || "0 0 256 256");
    svg.appendChild(defs.cloneNode(true));                 // `<use href="#mark">` の参照先
    const use = document.createElementNS(ns, "use");
    use.setAttribute("href", "#icon");
    svg.appendChild(use);
    const blob = new Blob([new XMLSerializer().serializeToString(svg)], { type: "image/svg+xml" });
    const link = document.createElement("link");
    link.rel = "icon";
    link.href = URL.createObjectURL(blob);
    document.head.appendChild(link);
  } catch (e) {
    // 絵が無くても画面は動く（窓の絵は既定のまま）
  }
}
setFavicon();

// 欄の送りも 1 本ずつ（B-423＝表の送り〔B-421〕と同じ穴＝5→7 を送った返事の前に 7→5 と戻して送ると、
// サーバーが後の送りを先に反映して 7 に戻りうる）。並んだ送りは順が来た時の送りかけ（`pending`）を送る＝
// 待つ間に打ち直した値も最後の 1 本に載る。並んでいる間の値は `pending` に残る＝ポーリングで戻さない
let inputChain = Promise.resolve();

function flush() {
  timer = null;
  const p = inputChain.then(sendPending);
  inputChain = p.catch(() => {});
  return track(p);
}

async function sendPending() {
  if (timer) { clearTimeout(timer); timer = null; }   // 待っている送り直しもここで引き取る（B-422 と同じ）
  const changes = Object.assign({}, pending);
  if (!Object.keys(changes).length) return;           // 前の送りが載せ終えた
  Object.keys(pending).forEach((k) => delete pending[k]);
  Object.assign(sentChanges, changes);     // 返事を待つ間に閉じても、閉じるときの送りに載せる（B-418）
  const got = await sendInputs({ changes });
  Object.keys(changes).forEach((k) => { if (sentChanges[k] === changes[k]) delete sentChanges[k]; });
  if (got !== "down") return;
  // 届かなければ送りかけへ戻す（待つ間に打ち直した値は上書きしない）・2 秒後に送り直す（B-388）
  Object.keys(changes).forEach((k) => { if (!(k in pending)) pending[k] = changes[k]; });
  if (!timer) timer = setTimeout(flush, RETRY_MS);
}

function onEdit(ev) {
  pending[ev.target.dataset.key || ev.target.dataset.base] = ev.target.value;   // 左の列かベース行
  if (timer) clearTimeout(timer);
  // 選択式は打ち間違いの途中が無い＝待たずに送る
  timer = setTimeout(flush, ev.target.tagName === "SELECT" ? 0 : DEBOUNCE_MS);
}

// ============================================================
// `.rsproj` の開く・保存（ステージ10d）＝中身はサーバーが作る。JS はファイルの API で読み書きするだけ
// （Edge の `showSaveFilePicker`／`showOpenFilePicker`・無ければダウンロードと `<input type=file>`）
// ============================================================
function projNote(text, isErr) {
  const note = document.getElementById("proj-note");
  note.className = isErr ? "err" : "";
  note.textContent = text || "";
  note.title = text || "";
}

const PROJ_TYPES = () => [{ description: labels.proj_filetype, accept: { "application/json": [".rsproj"] } }];

// 打ちかけ（300ms 待ち）を先に送り、送っている最中の送りも届くまで待つ＝保存する中身を画面に
// 見えている値にそろえる（B-410）。届かなかった（送り直しを待っている）ものが残れば知らせの欄に
// 赤で 1 文を出して false＝呼び手は保存へ進まない
async function flushAll() {
  if (timer) { clearTimeout(timer); flush(); }
  if (sheetTimer) { clearTimeout(sheetTimer); flushSheet(); }
  while (sending.size) await Promise.allSettled([...sending]);
  if (timer || sheetTimer || dirty.size || Object.keys(pending).length || wsPending) {
    projNote(labels.save_unsent || "", true);
    return false;
  }
  return true;
}

// ---- Windows の保存・開く画面（B-424） ----------------------------------------
// 組織のポリシーのある Edge は、ファイルの API・ダウンロード・ファイルを選ぶ画面をそれぞれ断れる
// （会社 PC で Link の保存が 1 つもできなかった）＝Windows ではサーバー（Python）が Windows の画面を
// 出して読み書きする。真偽はサーバーが最初の `/api/state` で渡す（偽＝Windows の外＝Edge の API）
let nativeFiles = false;

// 画面の種類（`showSaveFilePicker` の `types`）から、Windows の画面のフィルタの拡張子と説明
function typeArgs(types) {
  const t = (types && types[0]) || {};
  const exts = Object.values(t.accept || {})[0] || [];
  return { ext: exts[0] || ".bin", desc: t.description || "" };
}

// 失敗は画面の 1 文を持つ Error を投げる（呼び手の catch が知らせの欄へ出す）
async function nativeCall(url, init) {
  let r;
  try {
    r = await fetch(url, Object.assign({ method: "POST" }, init));
  } catch (e) {
    throw new Error(labels.link_down || String(e));
  }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.message || d.error || String(r.status));
  return d;
}

// 保存の画面を出す＝`{id, path}`・閉じたら null
async function nativePickSave(name, types) {
  const d = await nativeCall("/api/file/pick_save",
    { headers: HEAD, body: JSON.stringify(Object.assign({ name }, typeArgs(types))) });
  return d.cancelled ? null : d;
}

// 選んだ先へ中身（文字列＝UTF-8・Blob）を書く＝書いたフルパス
async function nativeWrite(id, data) {
  const d = await nativeCall(`/api/file/write?id=${encodeURIComponent(id)}`,
    { headers: { "X-Token": TOKEN, "Content-Type": "application/octet-stream" }, body: data });
  return d.path;
}

// 開く画面を出して読む＝`{text, path}`・閉じたら null
async function nativePickOpen(types) {
  const d = await nativeCall("/api/file/pick_open", { headers: HEAD, body: JSON.stringify(typeArgs(types)) });
  return d.cancelled ? null : d;
}

// 選んだ場所へ 1 つ書く（Windows＝Windows の保存の画面・ほか＝Edge の `showSaveFilePicker`・無ければ
// ダウンロード）。書いた名前（Windows はフルパス）を返す。
// 中身は文字列か Blob（画像）。選ぶ画面を閉じたら null（何もしない）・書けなければ知らせの欄に赤で出して null
// （出し先を替えるときは `onError(文)`＝「設定」の枠は枠の `err` へ出す）
async function saveTextFile(data, name, types, mime, onError) {
  try {
    if (nativeFiles) {
      const p = await nativePickSave(name, types);
      return p === null ? null : await nativeWrite(p.id, data);
    }
    if (window.showSaveFilePicker) {
      const h = await window.showSaveFilePicker({ suggestedName: name, types });
      const w = await h.createWritable();
      await w.write(data);
      await w.close();
      return h.name;
    }
    const a = el("a", { href: URL.createObjectURL(new Blob([data], { type: mime })), download: name });
    a.click();
    URL.revokeObjectURL(a.href);
    return name;
  } catch (e) {
    if (e && e.name === "AbortError") return null;     // 選ぶ画面を閉じた＝何もしない
    const text = e && e.message ? e.message : String(e);
    if (onError) onError(text); else projNote(text, true);
    return null;
  }
}

// 作るのに時間がかかるもの（サーバーが図を焼く）＝**先に**保存先を選ばせてから作って書く。
// `showSaveFilePicker` は押してから数秒しか窓を出せない＝作るのを待ってから出すと
// 「Must be handling a user gesture」で断られる（13a・経営者の Edge で帳票が保存できなかった）。
// `produce()` は中身（文字列か Blob）を返す。失敗なら知らせの欄に自分で出して null を返す。
// 選んだのに作れなかったときは、選んだ時点でできた空のファイルを消す（中身のあるファイルは触らない）
async function pickThenSave(name, types, mime, produce) {
  if (nativeFiles) {                                    // Windows の画面＝選んだ時点ではファイルを作らない
    try {
      const p = await nativePickSave(name, types);
      if (p === null) return null;
      const data = await produce();
      return data === null ? null : await nativeWrite(p.id, data);
    } catch (e) {
      projNote(e && e.message ? e.message : String(e), true);
      return null;
    }
  }
  if (!window.showSaveFilePicker) {
    const data = await produce();
    return data === null ? null : saveTextFile(data, name, types, mime);
  }
  let h;
  try {
    h = await window.showSaveFilePicker({ suggestedName: name, types });
  } catch (e) {
    if (e && e.name === "AbortError") return null;     // 選ぶ画面を閉じた＝何もしない
    projNote(e && e.message ? e.message : String(e), true);
    return null;
  }
  const data = await produce();
  try {
    if (data === null) {
      if ((await h.getFile()).size === 0 && h.remove) await h.remove();
      return null;
    }
    const w = await h.createWritable();
    await w.write(data);
    await w.close();
    return h.name;
  } catch (e) {
    if (data !== null) projNote(e && e.message ? e.message : String(e), true);
    return null;
  }
}

async function saveProject() {
  projNote("");
  if (!(await flushAll())) return;
  const r = await post("/api/project/save");
  if (!r.ok) {
    const e = await r.json().catch(() => ({}));
    projNote(e.message || e.error || String(r.status), true);
    return;
  }
  const d = await r.json();
  const warnings = d.warnings || [];
  const write = async () => {
    const name = await saveTextFile(d.text, d.name, PROJ_TYPES(), "application/json");
    if (name === null) return;
    // 保存した旨（ファイル名）と、保存しなかったものの警告を 1 行に（全文は欄の title にも）
    const warn = warnings.join(" ");
    projNote([labels.proj_saved.replace("{path}", name).replace(/\s*\n\s*/g, " "), warn].filter(Boolean).join(" "), !!warn);
  };
  if (!warnings.length) { await write(); return; }
  // 保存されないものがあれば、ファイルを選ぶ前に枠で全文を見せて選ばせる（B-390）
  showTask(labels.save_project, [
    el("div", { textContent: d.confirm }),
    ...warnings.map((w) => el("div", { className: "warn", textContent: w })),
  ], [button(d.cancel, () => task.dlg.close()), button(d.go, () => { task.dlg.close(); write(); })]);
}

// 作業面の結果の CSV（出力契約の `summary.csv`／`scenario.csv`／`hops.csv`）＝中身はサーバーが作る。
// 全件そろう前は 409＋1 文（知らせの欄に赤）
const CSV_TYPES = [{ description: "CSV", accept: { "text/csv": [".csv"] } }];

const KML_TYPES = [{ description: "KML", accept: { "application/vnd.google-earth.kml+xml": [".kml"] } }];

// 作業面の成果物を 1 つ保存する（CSV・KML 共通）＝中身はサーバーが作る
async function saveSheetFile(url, types, mime, body) {
  projNote("");
  if (!(await flushAll())) return;
  const r = await post(url, body);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { projNote(d.message || d.error || String(r.status), true); return; }
  const name = await saveTextFile(d.text, d.name, types, mime);
  if (name !== null) projNote(labels.file_saved.replace("{path}", name));
}

function saveSheetCsv() { return saveSheetFile("/api/sheet/csv", CSV_TYPES, "text/csv"); }
function saveSheetKml() {
  return saveSheetFile("/api/sheet/kml", KML_TYPES, "application/vnd.google-earth.kml+xml");
}
// 選んだ行の詳しい KML（`path.kml`＝地形・見通し・フレネル・遮蔽区間・I-263）。選ぶ前は 1 文だけ
function saveRowKml() {
  if (selected === null) { projNote(labels.no_path_kml || "", true); return Promise.resolve(); }
  return saveSheetFile("/api/sheet/kml", KML_TYPES, "application/vnd.google-earth.kml+xml", { item: selected });
}

// 外から足した成果物（`webui/addons.py`・13a）を 1 つ保存する。作るのに時間がかかる（図を焼く）
// ＝先に保存先を選ばせ（`pickThenSave`）、作っている間はボタンを止めて知らせの欄に 1 文（二度押しで 2 本作らない）
async function saveSheetExport(x, btn) {
  if (btn) btn.disabled = true;
  try {
    projNote("");
    const types = [{ description: x.description, accept: { [x.mime]: [x.suffix] } }];
    const name = await pickThenSave((x.filenames || {})[workspace] || x.key + x.suffix, types, x.mime, async () => {
      if (!(await flushAll())) return null;
      projNote(labels.export_busy || "");
      const r = await post("/api/sheet/export", { key: x.key });
      const d = await r.json().catch(() => ({}));
      projNote("");
      if (!r.ok) { projNote(d.message || d.error || String(r.status), true); return null; }
      return d.text;
    });
    if (name !== null) projNote(labels.file_saved.replace("{path}", name));
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ---- 画面の画像（10d）＝地図と断面図を別々に（2026-11-08 経営者） --------------------
const PNG_TYPES = [{ description: "PNG", accept: { "image/png": [".png"] } }];
const ZIP_TYPES = [{ description: "ZIP", accept: { "application/zip": [".zip"] } }];

// 地図＝帳票と同じ絵をサーバーが焼く（Leaflet の絵はタイルの canvas が無く PNG にできない）
// ＝タイルを取りに行くので時間がかかり得る＝先に保存先を選ばせる（`pickThenSave`）
async function saveMapPng() {
  projNote("");
  // 選んだ件はいまの値を取っておく＝保存先を選んでいる間に選び直しても、押したときの 1 本を描く
  const item = selected;
  const name = await pickThenSave("map.png", PNG_TYPES, "image/png", async () => {
    if (!(await flushAll())) return null;
    // 選んだ件を渡す＝条件探索の 1 本を画面と同じ語で描く（B-391）
    const r = await post("/api/image/map", item !== null ? { item } : {});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { projNote(d.message || d.error || String(r.status), true); return null; }
    const bytes = Uint8Array.from(atob(d.png), (c) => c.charCodeAt(0));
    return new Blob([bytes], { type: "image/png" });
  });
  if (name !== null) projNote(labels.file_saved.replace("{path}", name));
}

// 断面図の上の 1 行＝(左の字＝[名前]・語・余裕度, 語の色)＝選んだ行
function profileCaption() {
  // 今の版・今の面の結果で、断面図もその行の今の版のものだけ（計算中の古い断面を結果の画像にしない・B-386）
  const fresh = headline.kind === "sheet" && headline.workspace === workspace
    && profileFor === `${headline.version}:${selected}`
    && document.getElementById("profile").dataset.stale !== "1";
  const it = selected === null || !fresh ? null : sheetItems[selected];
  if (!it) return null;
  const m = "margin" in it ? `  ${labels.margin || ""} ${dB(it.margin)} dB` : "";
  // 計算方式を名乗る（B-394＝画像だけを渡されても v1 の OK と v2 の OK を見分けられる）
  const p = calcProfile ? `  ${fmt(labels.calc_profile || "", { id: calcProfile })}` : "";
  return [`${it.label}  ${it.word}${m}${p}`, it.word];
}

// 断面図＝画面の canvas に、上の 1 行（語と余裕度＋凡例）を足して PNG に（ホバーの線は描かない）
async function saveProfilePng() {
  projNote("");
  const cap = profileCaption();
  if (!profile || !cap) { projNote(labels.no_profile || "", true); return; }
  const src = document.getElementById("profile-canvas");
  const keep = hoverFrac;
  hoverFrac = null;
  figureForced = true;                     // 条件探索のグラフの形でも、保存するのは断面図（I-280）
  drawProfile();
  const dpr = window.devicePixelRatio || 1;
  const W = src.width / dpr;
  // 上の字の行割り（B-441 のクラス点検）＝見出しは描く幅で割り、凡例は見出しの最後の行の右に
  // 入らなければ次の行へ（狭い窓で見出しと凡例が重ならず、右端で切れない）
  const CAP_FONT = '600 14px "Segoe UI", "Yu Gothic UI", sans-serif';
  const LEGEND_FONT = '12px "Segoe UI", "Yu Gothic UI", sans-serif';
  const m = el("canvas").getContext("2d");
  m.font = CAP_FONT;
  const capLines = wrapCanvasText(m, cap[0], W - PAD.l - PAD.r);
  const lastW = m.measureText(capLines[capLines.length - 1] || "").width;
  m.font = LEGEND_FONT;
  const legend = [["legend_fresnel", "--pf-fresnel"], ["legend_los", "--pf-los"],
    ["legend_vegetation", "--pf-vegetation"], ["legend_terrain", "--pf-terrain"]]
    .filter(([k]) => k !== "legend_vegetation" || profile.veg_h)
    .map(([k, c]) => [k, c, labels[k] || ""]);
  const legendW = legend.reduce((s, [, , t]) => s + m.measureText(t).width + 30, -14);
  const legendRow = PAD.l + lastW + 24 + legendW > W - PAD.r;   // 凡例に 1 行を足すか
  const rows = capLines.length + (legendRow ? 1 : 0);
  const head = Math.round((6 + rows * 20) * dpr);              // 1 行なら 26 px（従来どおり）
  const out = el("canvas", { width: src.width, height: src.height + head });
  const g = out.getContext("2d");
  g.fillStyle = getComputedStyle(document.body).backgroundColor;
  g.fillRect(0, 0, out.width, out.height);
  g.drawImage(src, 0, head);
  hoverFrac = keep;
  figureForced = false;
  drawProfile();
  g.scale(dpr, dpr);
  g.textBaseline = "middle";
  g.font = CAP_FONT;
  g.fillStyle = verdictColor(cap[1]);
  g.textAlign = "left";
  capLines.forEach((t, i) => g.fillText(t, PAD.l, 13 + i * 20));
  // 凡例（画面では canvas の外の字＝画像だけ見ても線が読めるように右に並べる）
  g.font = LEGEND_FONT;
  const ly = 13 + (rows - 1) * 20;
  let x = W - PAD.r;
  legend.forEach(([k, c, t]) => {
    x -= g.measureText(t).width;
    g.fillStyle = getComputedStyle(document.body).color;
    g.fillText(t, x, ly);
    x -= 16;
    g.fillStyle = cssColor(c);
    g.fillRect(x, ly - 5, 11, 11);
    if (k === "legend_fresnel") {
      g.strokeStyle = cssColor("--pf-fresnel-edge");
      g.lineWidth = 1;
      g.strokeRect(x + 0.5, ly - 4.5, 10, 10);
    }
    x -= 14;
  });
  const blob = await new Promise((done) => out.toBlob(done, "image/png"));
  if (!blob) { projNote(labels.no_profile || "", true); return; }
  const name = await saveTextFile(blob, "profile.png", PNG_TYPES, "image/png");
  if (name !== null) projNote(labels.file_saved.replace("{path}", name));
}

async function openProjectText(text) {
  projNote("");
  // 打ちかけは捨てる（開いたファイルを古い打ちかけで上書きしない）
  if (timer) { clearTimeout(timer); timer = null; }
  Object.keys(pending).forEach((k) => delete pending[k]);
  if (sheetTimer) { clearTimeout(sheetTimer); sheetTimer = null; }
  dirty.clear();
  const r = await post("/api/project/open", { text });
  if (!r.ok) {
    const e = await r.json().catch(() => ({}));
    projNote(e.message || e.error || String(r.status), true);
  }
  // 開けたら画面はポーリング（`receiveSheets`／`showInputs`）で描き直る
}

async function openProject() {
  if (nativeFiles) {                                    // Windows の開く画面（B-424）
    let got;
    try {
      got = await nativePickOpen(PROJ_TYPES());
    } catch (e) {
      projNote(e && e.message ? e.message : String(e), true);
      return;
    }
    if (got) await openProjectText(got.text);
    return;
  }
  if (!window.showOpenFilePicker) { document.getElementById("proj-file").click(); return; }
  let file;
  try {
    const [h] = await window.showOpenFilePicker({ types: PROJ_TYPES() });
    file = await h.getFile();
  } catch (e) {
    if (e && e.name === "AbortError") return;
    projNote(e && e.message ? e.message : String(e), true);
    return;
  }
  await openProjectText(await file.text());
}

document.getElementById("proj-file").addEventListener("change", async (ev) => {
  const f = ev.target.files[0];
  ev.target.value = "";
  if (f) await openProjectText(await f.text());
});

// ---- テーマ・「設定」の枠・起動時の知らせ（I-257・I-256） ---------------------
// テーマ＝`<html data-theme>` を明暗のどちらかに決める（暗色の値は CSS の 1 か所だけ）。
// システムなら OS の明暗に追従する。
let themeChoice = "system";
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

function applyTheme(choice) {
  if (choice) themeChoice = choice;
  const dark = themeChoice === "dark" || (themeChoice === "system" && darkQuery.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  if (map) {                                     // canvas と地図の線は CSS の色を描いた時に読む
    drawProfile();
    drawSheetLines();
  }
}
darkQuery.addEventListener("change", () => applyTheme());

// 1 項目を替えるたびに保存する＝枠のボタンは閉じるだけ。言語は字の表を読み直す。
// 座標の表記を替えたら、入力の集合の端点（条件探索のベース行）を新しい表記で書き直して送る（旧画面の
// `coords.reformat` と同じ＝読めない字はそのまま）。複数経路・中継の表の座標は書き換えない（旧画面も
// 1 回線の欄だけ＝I-263 で欄がベース行へ移った）。
function reformatCoords() {
  const changes = {};
  ["start", "end"].forEach((key) => {
    const was = baseText(key);
    const ll = parseLatLon(was);
    if (!ll) return;
    const text = coordText(ll[0], ll[1]);
    if (text !== was) {
      const cell = baseOf(key);
      if (cell) cell.value = text;
      changes[key] = text;
    }
  });
  if (!Object.keys(changes).length) return;
  Object.assign(pending, changes);
  if (timer) clearTimeout(timer);
  flush();
}

// 背景地図の切り替え＝地図の右上（経営者の目視 2026-11-09＝設定の枠でなく、地図の上ですぐ替えられる所へ）。
// 値は設定の `basemap_layer` と同じ 1 つ＝替えたら保存してタイルを張り直す。失敗したら選び直す前へ戻し、字は欄の下。
let baseSwitch = null;
function buildBaseSwitch(st, name, send) {
  if (!map) return;
  if (baseSwitch) map.removeControl(baseSwitch);
  const pick = el("select", { title: name });
  pick.setAttribute("aria-label", name);
  st.choices.basemap_layer.forEach(([v, t]) => pick.append(el("option", { value: v, textContent: t })));
  pick.value = st.values.basemap_layer;
  const fail = el("div", { className: "err", role: "alert" });
  let current = pick.value;
  pick.addEventListener("change", async () => {
    fail.textContent = "";
    const ok = await send("basemap_layer", pick.value, (text) => { fail.textContent = text; });
    if (ok) current = pick.value;
    else pick.value = current;
  });
  baseSwitch = L.control({ position: "topright" });
  baseSwitch.onAdd = () => {
    const box = el("div", { className: "leaflet-bar basemap-switch" }, [pick, fail]);
    L.DomEvent.disableClickPropagation(box);
    L.DomEvent.disableScrollPropagation(box);
    return box;
  };
  baseSwitch.addTo(map);
}

// ---- 「地図のキャッシュ」の枠（I-267） ------------------------------------------------
// 2026-12-06 経営者の選択「いま見えている範囲で（推奨）」＝範囲は地図にいま見えている範囲。
// 枠はモードレス（地図の左下の部品）＝開いたまま地図を動かして範囲を決める。取得済みの範囲の
// 重ねは `moveend` で聞き直す（世代で古い答えを捨てる＝B-270）。閉じたら重ねも消す。
// 取得は裏で 1 本＝枠を閉じても続き、開き直すと進み具合（終わっていれば結果の 1 文）が出る。
let cachePanel = null;                     // 開いている枠の外箱
let cacheOpening = false;

async function cachePost(url, body) {
  const r = await post(url, body);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.message || d.error || String(r.status));
  return d;
}

async function openMapCache(title) {
  if (cachePanel) { cachePanel.focus(); return; }
  if (!map || cacheOpening) return;
  cacheOpening = true;
  let f;
  try {
    f = await cachePost("/api/cache/form");
  } catch (e) {
    showTask(title);
    task.err.textContent = String((e && e.message) || e);
    return;
  } finally {
    cacheOpening = false;
  }
  const text = (e) => String((e && e.message) || e);
  const err = el("div", { className: "err", role: "alert" });
  const note = el("div", { className: "note", role: "status" });
  const visible = el("div", { className: "hint" });
  const layer = L.layerGroup().addTo(map);
  const pick = f.sources.length
    ? el("select", {}, f.sources.map((s) => el("option", { value: s.id, textContent: s.label })))
    : null;
  if (pick && f.sources.some((s) => s.id === current.dem_source)) pick.value = current.dem_source;
  const source = () => (pick ? pick.value : null);
  const showOverlay = el("input", { type: "checkbox", checked: true });
  const legend = el("div", { className: "legend" }, f.legend.map((g) => el("span", {}, [
    el("i", { style: `background:${g.color}` }), el("span", { textContent: g.label })])));
  const area = () => {
    const b = map.getBounds();
    return { south: b.getSouth(), west: b.getWest(), north: b.getNorth(), east: b.getEast() };
  };
  let gen = 0;
  const refresh = async () => {
    const g = ++gen;
    legend.hidden = !showOverlay.checked || (source() || f.legend_source) !== f.legend_source;
    try {
      const d = await cachePost("/api/cache/overlay", { bounds: area(), zoom: map.getZoom(), source: source() });
      if (g !== gen) return;                       // 地図がまた動いた・閉じた
      visible.textContent = d.text;
      layer.clearLayers();
      if (!showOverlay.checked) return;
      d.cells.forEach((c) => L.rectangle(c.bounds, { stroke: false, fillColor: c.color, fillOpacity: 0.35,
        interactive: false }).addTo(layer));
      d.outline.forEach((loop) => L.polygon(loop, { color: f.outline_color, weight: 2, fill: false,
        interactive: false }).addTo(layer));
    } catch (e) {
      if (g === gen) err.textContent = text(e);
    }
  };
  const confirmBox = el("div", { className: "confirm", hidden: true });
  const clear = () => {
    err.textContent = "";
    note.textContent = "";
    confirmBox.hidden = true;
    confirmBox.replaceChildren();
  };
  const bFetch = button(f.fetch, () => ask("fetch"));
  const bRefetch = button(f.refetch, () => ask("refetch"));
  const bDelete = button(f.delete, () => ask("delete"));
  const bStop = button(f.cancel_job, () => cachePost("/api/cache/cancel").catch((e) => { err.textContent = text(e); }));
  bStop.hidden = true;
  const setBusy = (busy) => {
    [bFetch, bRefetch, bDelete].forEach((b) => { b.disabled = busy; });
    if (pick) pick.disabled = busy;
    bStop.hidden = !busy;
  };
  let timer = null;
  const watch = async () => {
    timer = null;
    let d;
    try {
      d = await cachePost("/api/cache/progress");
    } catch (e) {
      err.textContent = text(e);
      setBusy(false);
      return;
    }
    if (!cachePanel) return;
    setBusy(d.running);
    if (d.running) {
      note.textContent = d.text;
      timer = setTimeout(watch, 500);
      return;
    }
    if (d.message || d.error) {                    // 終わった 1 文（1 度だけ来る）
      note.textContent = d.message || "";
      err.textContent = d.error || "";
      refresh();
      // 裏にいれば窓の題と通知で知らせる（I-236）。枠を閉じている間に終わった分は開いたときに出る＝前にいる
      tellDone(!d.error, d.error ? labels.notify_cache_failed : labels.notify_cache_done, d.error || d.message);
    }
  };
  // 確かめた時の範囲で進める（OK を押す前に地図が動いても、確かめた範囲の数のとおりに）
  const run = async (action, body) => {
    clear();
    try {
      if (action === "delete") {
        note.textContent = (await cachePost("/api/cache/delete_area", body)).message;
        refresh();
        return;
      }
      await cachePost("/api/cache/start", body);
    } catch (e) {
      err.textContent = text(e);
      return;
    }
    longTask.seen = true;                          // 取得は長い処理＝OK を押した手で通知の許可を聞く（I-236）
    askNotify(false);
    setBusy(true);
    watch();
  };
  const ask = async (action) => {
    clear();
    const body = { action, bounds: area(), source: source() };
    let d;
    try {
      d = await cachePost("/api/cache/ask", body);
    } catch (e) {
      err.textContent = text(e);
      return;
    }
    if (d.message) {
      note.textContent = d.message;
      return;
    }
    confirmBox.replaceChildren(el("div", { className: "msg", textContent: d.confirm }),
      el("div", { className: "actions" }, [button(f.cancel, clear), button(f.ok, () => run(action, body))]));
    confirmBox.hidden = false;
  };
  const close = () => {
    gen += 1;
    if (timer) clearTimeout(timer);
    map.off("moveend", refresh);
    layer.remove();
    ctl.remove();
    cachePanel = null;
  };
  const head = el("h3", { textContent: f.title });
  const box = el("div", { className: "leaflet-bar cache-panel", tabIndex: -1 }, [
    head,
    el("div", { className: "hint", textContent: f.hint }),
    ...(pick ? [el("label", {}, [el("span", { textContent: f.source_label }), pick])] : []),
    el("label", { className: "check" }, [showOverlay, el("span", { textContent: f.overlay })]),
    legend,
    visible,
    el("div", { className: "buttons" }, [bFetch, bRefetch, bDelete, bStop]),
    confirmBox,
    err,
    note,
    el("div", { className: "actions" }, [button(f.close, close)]),
  ]);
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-label", f.title);
  box.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") { ev.stopPropagation(); close(); }
  });
  L.DomEvent.disableClickPropagation(box);
  L.DomEvent.disableScrollPropagation(box);
  const ctl = L.control({ position: "bottomleft" });
  ctl.onAdd = () => box;
  ctl.addTo(map);
  cachePanel = box;
  if (pick) pick.addEventListener("change", () => { clear(); refresh(); });
  showOverlay.addEventListener("change", refresh);
  map.on("moveend", refresh);
  refresh();
  watch();                                         // 閉じている間に走っていた・終わっていた取得
  box.focus();
}

// ---- 「設定…」の枠・メニューの項目の枠（I-257・I-268） ------------------------------
// ☰ の項目のうち、確かめてから進むもの（キャッシュの削除・診断）と結果の 1 文（読込・更新の確認・
// バージョン情報）は `#task` の枠に出す＝見出しは押した項目の字。「設定…」の枠は通信と訳のひな形だけ。
const task = {
  dlg: document.getElementById("task"),
  err: el("div", { className: "err", role: "alert" }),
  note: el("div", { className: "note", role: "status" }),
  close: "OK",
};

// 枠を開く（開いていれば中身だけ替える）。`actions` を渡さなければ「OK」で閉じるだけ
function showTask(title, children, actions) {
  task.err.textContent = "";
  task.note.textContent = "";
  task.dlg.replaceChildren(
    el("h2", { textContent: String(title).replace(/\s*(\.\.\.|…)$/, "") }),   // 項目の「…」は見出しに持ち込まない
    el("div", { className: "body" }, children || []),
    task.err,
    task.note,
    el("div", { className: "actions" }, actions || [button(task.close, () => task.dlg.close())]),
  );
  if (!task.dlg.open) task.dlg.showModal();
}

function buildSettings(st) {
  applyTheme(st.values.theme);
  applyPanes(st.values);
  coordFormat = st.values.coord_format || "dd";
  const L = st.labels;
  task.close = L.close;
  const dlg = document.getElementById("settings");
  const err = el("div", { className: "err", role: "alert" });
  // 1 つ替えるたびに保存＝通れば true。失敗の字は `fail` へ（無ければ「設定…」の枠の下）
  const send = async (key, value, fail) => {
    err.textContent = "";
    try {
      const r = await post("/api/settings", { key, value });
      const body = await r.json();
      if (!r.ok) throw new Error(body.error || String(r.status));
      if (body.reload) {
        location.reload();
        return true;
      }
      st.values = body.settings.values;              // メニューの ✓ を今の値に
      applyTheme(body.settings.values.theme);
      applyPanes(body.settings.values);
      if (body.basemap) setBasemap(body.basemap);
      if (key === "coord_format") {
        coordFormat = body.settings.values.coord_format;
        reformatCoords();
      }
      return true;
    } catch (e) {
      const text = String((e && e.message) || e);
      if (fail) fail(text);
      else err.textContent = text;
      return false;
    }
  };
  appSettings = st;                                // 終わりの知らせが読む・断ったら切を送る（I-236）
  sendSetting = (key, value) => send(key, value, () => {});
  buildBaseSwitch(st, L.basemap_layer, send);
  // 「通信」は 2 列の格子＝左に語・右に欄（`label.field` は格子へ子を出すだけ）。
  // 語の無い行（注記・チェック）は右の列にそろえる
  const field = (text, control) => el("label", { className: "field" }, [el("span", { textContent: text }), control]);
  const check = (key) => {
    const c = el("input", { type: "checkbox", checked: !!st.values[key] });
    c.addEventListener("change", () => send(key, c.checked));
    return el("label", { className: "check" }, [c, el("span", { textContent: L[key] })]);
  };
  const proxy = el("input", { type: "text", value: st.values.proxy_url || "", spellcheck: false, autocomplete: "off" });
  proxy.addEventListener("change", () => send("proxy_url", proxy.value));
  const note = el("div", { className: "note", role: "status" });
  // メニューの項目の口＝結果の 1 文と失敗は `#task` の枠に（見出しは押した項目の字）
  const call = async (title, url, body) => {
    try {
      const r = await post(url, body);
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.message || d.error || String(r.status));
      return d;
    } catch (e) {
      showTask(title);
      task.err.textContent = String((e && e.message) || e);
      return null;
    }
  };
  const say = (title, d) => {
    if (!d || !d.message) return;
    showTask(title);
    task.note.textContent = d.message;
  };
  const loadFile = async (title, url) => {
    let text;
    try {
      text = await pickJsonText();
    } catch (e) {                                  // 選ぶ画面を出せない・読めない（B-424）
      showTask(title);
      task.err.textContent = String((e && e.message) || e);
      return;
    }
    if (text === null) return;
    const d = await call(title, url, { text });
    if (!d) return;
    if (d.reload) { location.reload(); return; }
    if (d.settings) {                              // アプリ設定＝枠とメニューを今の値で組み直す
      buildSettings(d.settings);
      setBasemap(d.basemap);
      reformatCoords();
    }
    say(title, d);
  };
  const askDelete = async (title) => {
    const d = await call(title, "/api/cache/breakdown");
    if (!d) return;
    const picks = d.sources.map((s) => {
      const c = el("input", { type: "checkbox", checked: true });
      c.dataset.id = s.id;
      return el("label", { className: "check" }, [c, el("span", { textContent: s.label })]);
    });
    const base = d.basemap === null ? null : el("input", { type: "checkbox", checked: true });
    const done = async () => {
      const ids = d.sources.length ? picks.map((p) => p.querySelector("input"))
        .filter((c) => c.checked).map((c) => c.dataset.id) : null;
      const r = await call(title, "/api/cache/delete", { sources: ids, basemap: base ? base.checked : true });
      if (r) say(title, r);
    };
    showTask(title, [
      el("div", { textContent: d.confirm }),
      ...picks,
      ...(base ? [el("label", { className: "check" }, [base, el("span", { textContent: d.basemap })])] : []),
    ], [button(d.cancel, () => task.dlg.close()), button(d.ok, done)]);
  };
  // 診断は保存の前に何が入るかを見せて選ばせる（I-257 の D）
  // （環境事実は既定でチェック・結果は既定でチェックなし＝案件の座標が入る）
  const askDiagnostics = async (title) => {
    const d = await call(title, "/api/help/diagnostics");
    if (!d) return;
    const pick = (value, text, on) => {
      const c = el("input", { type: "checkbox", checked: on });
      c.dataset.id = value;
      return el("label", { className: "check" }, [c, el("span", { textContent: text })]);
    };
    const facts = d.facts.map((f) => pick(f.id, f.label, true));
    const results = d.results.map((r) => pick(r, r, false));
    const chosen = (picks) => picks.map((p) => p.querySelector("input"))
      .filter((c) => c.checked).map((c) => c.dataset.id);
    const save = async () => {
      const z = await call(title, "/api/help/diagnostics/zip", { facts: chosen(facts), results: chosen(results) });
      if (!z) return;
      const bytes = Uint8Array.from(atob(z.zip), (c) => c.charCodeAt(0));
      const name = await saveTextFile(new Blob([bytes], { type: "application/zip" }), d.name, ZIP_TYPES,
        "application/zip", (text) => { task.err.textContent = text; });
      if (name === null) return;
      showTask(title);
      task.note.textContent = d.saved.replace("{path}", name);
    };
    showTask(title, [
      el("div", { textContent: d.intro }),
      el("h4", { textContent: d.facts_group }),
      ...facts,
      el("h4", { textContent: d.results_group }),
      el("div", { className: "hint", textContent: d.results_hint }),
      results.length ? el("div", { className: "list" }, results) : el("div", { className: "hint", textContent: d.no_results }),
    ], [button(d.cancel, () => task.dlg.close()), button(d.save, save)]);
    task.dlg.querySelector(".body").classList.add("diag");
  };
  // 更新の確認は待つ＝枠を先に開いて「…」を出し、二度押しさせない
  let checking = false;
  const checkUpdates = async () => {
    if (checking) return;
    checking = true;
    showTask(L.check_updates);
    task.note.textContent = "…";
    try { say(L.check_updates, await call(L.check_updates, "/api/help/check_updates")); } finally { checking = false; }
  };
  const about = () => {
    showTask(L.about);
    task.note.textContent = L.about_text;
  };
  // 「設定…」の枠＝通信と、言語の訳のひな形
  const template = button(L.lang_template, async () => {
    err.textContent = "";
    note.textContent = "";
    try {
      const r = await post("/api/lang_template");
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.message || d.error || String(r.status));
      note.textContent = d.message || "";
    } catch (e) {
      err.textContent = String((e && e.message) || e);
    }
  });
  dlg.replaceChildren(
    el("h2", { textContent: L.title }),
    el("div", { className: "set-grid" }, [
      el("h3", { textContent: L.network }),
      field(L.proxy_url, proxy),
      el("div", { className: "hint under", textContent: L.proxy_hint }),
      check("update_check_auto"),
      check("update_check_prerelease"),
      el("h3", { textContent: L.lang }),
      el("div", { className: "under" }, [template]),
    ]),
    err,
    note,
    el("div", { className: "actions" }, [button(L.close, () => dlg.close())]),
  );
  const openSettings = () => {
    err.textContent = "";
    note.textContent = "";
    dlg.showModal();
  };
  // メニューの「表示」＝選ぶ項目（✓ は今の値）。失敗の字は `#task` の枠に
  const radios = (key) => st.choices[key].map(([v, t]) => ({
    text: t,
    checked: st.values[key] === v,
    run: () => send(key, v, (text) => { showTask(L[key]); task.err.textContent = text; }),
  }));
  buildMenu(L.menu, () => [
    { text: L.file, sub: [
      { text: labels.open_project, run: openProject, keys: "Ctrl+O" },
      { text: labels.save_project, run: saveProject, keys: "Ctrl+S" },
      "sep",
      { text: labels.save_map_png, run: saveMapPng },
      { text: labels.save_profile_png, run: saveProfilePng },
      "sep",
      { text: L.load_sim, run: () => loadFile(L.load_sim, "/api/settings/load_sim") },
      { text: L.load_app, run: () => loadFile(L.load_app, "/api/settings/load_app") },
      "sep",
      { text: L.map_cache, run: () => openMapCache(L.map_cache) },
      { text: L.delete_cache, run: () => askDelete(L.delete_cache) },
    ] },
    { text: L.view, sub: [
      { text: L.lang, sub: radios("lang") },
      { text: L.theme, sub: radios("theme") },
      { text: L.coord_format, sub: radios("coord_format") },
      "sep",
      // 入れ直したときは押した手で許可を聞く（I-236）
      { text: L.notify_done, checked: !!st.values.notify_done, toggle: true, run: () => {
        const on = !st.values.notify_done;
        send("notify_done", on, (text) => { showTask(L.notify_done); task.err.textContent = text; });
        if (on) askNotify(true);
      } },
      "sep",
      // ペインの入り切り（I-281）＝地図と表は片方が切れているともう片方を切れない（押せない項目にして字で言う）
      ...PANES.map((key) => {
        const other = { pane_map: "pane_sheet", pane_sheet: "pane_map" }[key];
        const locked = !!other && st.values[key] && !st.values[other];
        return { text: L[key], checked: !!st.values[key], toggle: true, disabled: locked,
          hint: locked ? L.pane_need_one : "",
          run: () => send(key, !st.values[key], (text) => { showTask(L[key]); task.err.textContent = text; }) };
      }),
    ] },
    { text: L.settings_item, run: openSettings },
    { text: L.help, sub: [
      { text: L.open_docs, run: () => call(L.open_docs, "/api/help/docs") },
      { text: L.diagnostics, run: () => askDiagnostics(L.diagnostics) },
      { text: L.check_updates, run: checkUpdates },
      { text: L.about, run: about },
    ] },
  ]);
}

// ---- 左上の ☰ メニュー（I-268） -------------------------------------------------
// 2026-12-06 経営者の選択「入れ子のメニュー」＝☰ を押すと「ファイル ▸・表示 ▸・設定…・ヘルプ ▸」、
// 項目に乗せる（または → キー）と右へ子のメニューが開く。項目は data で組む＝
//   { text, run, keys }（押すと閉じて run）／{ text, sub: [...] }（子のメニュー）／
//   { text, checked, run }（選ぶ項目＝✓）／{ text, checked, toggle: true, run }（入り切り＝✓）／"sep"（区切り）
//   どの項目にも disabled（押せない）と hint（理由の字＝title と読み上げ）を足せる（I-281）
// キー＝↑↓ で動く・→ と Enter で子を開く・← と Esc で 1 段戻る・Tab と外の押下で全部閉じる。
let menuOf = () => [];
const menuBtn = document.getElementById("menu-btn");
const menuRoot = document.getElementById("menu");

function menuButtons(list) {
  return [...list.children].map((c) => c.querySelector(":scope > .menu-item")).filter(Boolean);
}

function closeSub(entry) {
  const sub = entry.querySelector(":scope > .menu-list");
  if (!sub || sub.hidden) return;
  sub.querySelectorAll(".menu-entry").forEach(closeSub);
  sub.hidden = true;
  entry.querySelector(":scope > .menu-item").setAttribute("aria-expanded", "false");
}

function openSub(entry) {
  const list = entry.parentElement;
  [...list.children].forEach((c) => { if (c !== entry && c.classList.contains("menu-entry")) closeSub(c); });
  const sub = entry.querySelector(":scope > .menu-list");
  if (!sub) return null;
  // 列（`#inputs`）は巻く箱＝子は画面に固定で置き、項目の右に出す（列の幅で切られない）
  const r = entry.getBoundingClientRect();
  sub.style.left = `${r.right - 2}px`;
  sub.style.top = `${r.top - 4}px`;
  sub.hidden = false;
  const h = sub.offsetHeight;
  if (r.top - 4 + h > window.innerHeight) sub.style.top = `${Math.max(0, window.innerHeight - h - 4)}px`;
  entry.querySelector(":scope > .menu-item").setAttribute("aria-expanded", "true");
  return sub;
}

function menuList(items, list) {
  items.forEach((it) => {
    if (it === "sep") {
      list.append(el("div", { className: "sep", role: "separator" }));
      return;
    }
    const radio = it.checked !== undefined;
    const b = el("button", { type: "button", className: "menu-item", tabIndex: -1 }, [
      el("span", { className: "mark", textContent: it.checked ? "✓" : "" }),
      el("span", { className: "text", textContent: it.text || "" }),
      el("span", { className: it.sub ? "keys arrow" : "keys", textContent: it.sub ? "▸" : (it.keys || "") }),
    ]);
    b.setAttribute("role", it.toggle ? "menuitemcheckbox" : radio ? "menuitemradio" : "menuitem");
    if (radio) b.setAttribute("aria-checked", it.checked ? "true" : "false");
    if (it.keys) b.setAttribute("aria-keyshortcuts", it.keys.replace("Ctrl", "Control"));
    // 押せない項目（I-281）＝焦点は当たる（矢印キーで通り過ぎられる）・押しても何もしない・理由は title と読み上げに
    if (it.disabled) b.setAttribute("aria-disabled", "true");
    if (it.hint) {
      b.title = it.hint;
      b.setAttribute("aria-description", it.hint);
    }
    const entry = el("div", { className: "menu-entry" }, [b]);
    if (it.sub) {
      b.setAttribute("aria-haspopup", "menu");
      b.setAttribute("aria-expanded", "false");
      const sub = el("div", { className: "menu-list", role: "menu", hidden: true });
      sub.setAttribute("aria-label", it.text || "");
      menuList(it.sub, sub);
      entry.append(sub);
      b.addEventListener("click", () => {
        const s = openSub(entry);
        if (s) menuButtons(s)[0].focus();
      });
    } else {
      b.addEventListener("click", () => {
        if (it.disabled) return;
        closeMenu(false);
        it.run();
      });
    }
    // 乗せたら兄弟の子を閉じ、子のある項目は子を開く（キーで動いた場所も同じ）
    b.addEventListener("mouseenter", () => {
      b.focus();
      if (it.sub) openSub(entry);
      else [...list.children].forEach((c) => { if (c.classList.contains("menu-entry")) closeSub(c); });
    });
    list.append(entry);
  });
}

function openMenu() {
  menuRoot.replaceChildren();
  menuList(menuOf(), menuRoot);
  const r = menuBtn.getBoundingClientRect();
  menuRoot.style.left = `${r.left}px`;
  menuRoot.style.top = `${r.bottom + 2}px`;
  menuRoot.hidden = false;
  menuBtn.setAttribute("aria-expanded", "true");
  menuButtons(menuRoot)[0].focus();
}

function closeMenu(focusButton) {
  if (menuRoot.hidden) return;
  menuRoot.hidden = true;
  menuRoot.replaceChildren();
  menuBtn.setAttribute("aria-expanded", "false");
  if (focusButton) menuBtn.focus();
}

function buildMenu(name, items) {
  menuOf = items;
  menuBtn.title = name;
  menuBtn.setAttribute("aria-label", name);
  menuRoot.setAttribute("aria-label", name);
  if (!menuRoot.hidden) closeMenu(false);          // 字が替わった（言語・読込）＝開き直してもらう
}

menuBtn.addEventListener("click", () => { if (menuRoot.hidden) openMenu(); else closeMenu(true); });
menuRoot.addEventListener("keydown", (ev) => {
  const b = ev.target.closest(".menu-item");
  if (!b) return;
  const entry = b.parentElement;
  const list = entry.parentElement;
  const buttons = menuButtons(list);
  const i = buttons.indexOf(b);
  const parentEntry = list === menuRoot ? null : list.parentElement;
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
    const n = buttons.length;
    buttons[(i + (ev.key === "ArrowDown" ? 1 : n - 1)) % n].focus();
  } else if (ev.key === "Home" || ev.key === "End") {
    buttons[ev.key === "Home" ? 0 : buttons.length - 1].focus();
  } else if (ev.key === "ArrowRight" && b.getAttribute("aria-haspopup")) {
    const s = openSub(entry);
    if (s) menuButtons(s)[0].focus();
  } else if ((ev.key === "ArrowLeft" || ev.key === "Escape") && parentEntry) {
    closeSub(parentEntry);
    parentEntry.querySelector(":scope > .menu-item").focus();
  } else if (ev.key === "Escape") {
    closeMenu(true);
  } else if (ev.key === "Tab") {
    closeMenu(false);
    return;                                        // 次の欄へは素直に動かす
  } else {
    return;
  }
  ev.preventDefault();
  ev.stopPropagation();
});
window.addEventListener("resize", () => closeMenu(false));
document.addEventListener("pointerdown", (ev) => {
  if (!menuRoot.hidden && !ev.target.closest("#menubar")) closeMenu(false);
});
// 近道（I-268 のクラス点検②）＝プロジェクトの開く・保存。枠が開いている間は効かせない
document.addEventListener("keydown", (ev) => {
  if (!(ev.ctrlKey || ev.metaKey) || ev.altKey || ev.shiftKey) return;
  const key = ev.key.toLowerCase();
  if (key !== "o" && key !== "s") return;
  ev.preventDefault();
  if (document.querySelector("dialog[open]")) return;
  closeMenu(false);
  if (key === "o") openProject(); else saveProject();
});

// 設定の JSON を 1 つ選んで本文を返す（選ぶ画面を閉じたら null）。Windows は Windows の開く画面
// （B-424）・API の無い環境は `<input type=file>`。読めなければ画面の 1 文の Error を投げる
const JSON_TYPES = [{ description: "JSON", accept: { "application/json": [".json"] } }];
async function pickJsonText() {
  if (nativeFiles) {
    const got = await nativePickOpen(JSON_TYPES);
    return got ? got.text : null;
  }
  try {
    if (window.showOpenFilePicker) {
      const [h] = await window.showOpenFilePicker({ types: JSON_TYPES });
      return await (await h.getFile()).text();
    }
    const input = el("input", { type: "file", accept: ".json,application/json" });
    const file = await new Promise((done) => {
      input.addEventListener("change", () => done(input.files[0] || null));
      input.click();
    });
    return file ? await file.text() : null;
  } catch (e) {
    if (e && e.name === "AbortError") return null;
    throw e;
  }
}

// 知らせ＝サーバーは起動 1 回ぶんを全部返す。閉じた印はこのページだけが持つ。
const dismissed = new Set();
let noticeSig = "";

function showNotices(list) {
  const shown = (list || []).filter((n) => !dismissed.has(n.id));
  const sig = shown.map((n) => n.id).join(",");
  if (sig === noticeSig) return;                 // 長いポーリングのたびに組み直さない
  noticeSig = sig;
  document.getElementById("notices").replaceChildren(...shown.map((n) => {
    const row = el("div", {}, [el("span", { textContent: n.text })]);
    row.dataset.kind = n.kind;
    row.append(button("×", () => {
      dismissed.add(n.id);
      showNotices(list);
    }));
    return row;
  }));
}

async function poll() {
  for (;;) {
    try {
      // サーバーは 20 秒で返す＝30 秒返らなければ固まったと見なす（黙って待ち続けない・B-388）
      const r = await fetch(`/api/state?after=${revision}`, { headers: HEAD, signal: AbortSignal.timeout(30000) });
      if (!r.ok) throw new Error(String(r.status));
      const s = await r.json();
      if (s.labels) {
        labels = s.labels;
        applyLabels();
        buildForm(s.form || []);
        buildReadout("breakdown", s.breakdown || []);
        buildReadout("distances", s.distances || []);
        buildReadout("aims", s.aims || []);
        buildReadout("clearances", s.clearances || []);
        if (Number.isInteger(s.db_digits)) dbDigits = s.db_digits;
        if (!map) initMap(s.basemap || { id: "pale" });
        sheetExports = s.sheet_exports || [];       // 面を並べる前に（道具の列が読む・13a）
        nativeFiles = s.native_files === true;      // 保存・開くは Windows の画面（B-424）
        if (s.sheet_spec) {
          spec = s.sheet_spec;
          buildTabs();
        }
        if (s.settings) buildSettings(s.settings);
      }
      revision = s.revision;
      showNotices(s.notices);
      receiveSheets(s.sheets);
      if (!wsPending) setWorkspace(s.workspace || "batch");
      showInputs(s.inputs);
      calcProfile = s.calc_profile || null;
      link.recv = false;                   // 帯はすぐ下の `showHeadline` で描く
      showHeadline(s.headline);
      watchSheetTask(s.headline);          // 長い計算の終わりの知らせ（I-236）
    } catch (e) {
      setLink("recv", true);               // 黙って待たない＝帯を「不明」にして 1 秒ごとにつなぎ直す（B-388）
      await new Promise((ok) => setTimeout(ok, 1000));
    }
  }
}

// 閉じる前に、まだ送っていない入力（打ちかけの 300ms 待ち・送り直し待ち）と表を送る＝閉じる直前の
// 入力も次の起動へ持ち越す（B-416）。`keepalive` の送りはページが消えても届く（`sendBeacon` と違い
// 鍵の頭を付けられる）。届かなくても閉じるのは止めない。
// ⚠️ `keepalive` の本文は合わせて 64 KiB まで（B-417＝既定の行で 300 行の表が約 70 KB）＝欄を先に
// 別の送りで出し（表が大きくても欄は落とさない）、表は面ごとに入るものだけ送る。入らない複数経路の
// 表は、サーバーが持つ写しと違う行だけ（`batch_rows`）。返事を待っている送り（ページと一緒に
// 打ち切られうる）も載せる（B-418＝欄は `sentChanges`・表は `sheetsInFlight`）
const KEEPALIVE_ROOM = 60 * 1024;          // 64 KiB から頭の分を残す

// 比べる元は、サーバーが持ちうる写しの全部＝返事の来た写しと、返事を待っている写し（どちらが
// 届いているかは分からない）。どれか 1 つとでも違う行は送る（B-420＝送り中に元へ戻した行・
// 行を足して送っている間に直したセルを落とさない）。行の数が違う写しとは合わせようがない
function batchRowsBody() {
  const rows = (sheets && sheets.batch) || [];
  const bases = [batchOnServer, ...batchInFlight.values()].filter((b) => b && b.length === rows.length);
  if (!bases.length) return null;
  const changed = {};
  rows.forEach((r, i) => {
    const text = JSON.stringify(r);
    if (bases.some((b) => b[i] !== text)) changed[i] = r;
  });
  return Object.keys(changed).length ? JSON.stringify({ batch_rows: { n: rows.length, rows: changed } }) : null;
}

function sendUnsentOnLeave() {
  let room = KEEPALIVE_ROOM;
  const send = (text) => {
    const size = new Blob([text]).size;
    if (size > room) return false;
    room -= size;
    fetch("/api/inputs", { method: "POST", headers: HEAD, body: text, keepalive: true }).catch(() => {});
    return true;
  };
  const changes = Object.assign({}, sentChanges, pending);   // 新しい打鍵が勝つ
  if (Object.keys(changes).length) send(JSON.stringify({ changes }));
  if (!sheets) return;
  const names = new Set(dirty);
  Object.keys(sheetsInFlight).forEach((name) => { if (sheetsInFlight[name] > 0) names.add(name); });
  names.forEach((name) => {
    if (send(JSON.stringify({ sheets: { [name]: sheets[name] } })) || name !== "batch") return;
    const rows = batchRowsBody();
    if (rows) send(rows);
  });
}

window.addEventListener("pagehide", () => {
  sendUnsentOnLeave();                           // `/api/bye` より先（閉じの 2 秒の内に届く）
  navigator.sendBeacon(`/api/bye?t=${encodeURIComponent(TOKEN)}`);
});
applyTheme();                                    // 設定が届くまでは OS の明暗
poll();
