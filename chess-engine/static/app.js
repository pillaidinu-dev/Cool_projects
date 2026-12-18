"use strict";

// Gambit web client. The server is stateless: we send the start FEN and the moves.
// Two modes share one board: "play" (against the engine) and "study" (analysis board).

const START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const GLYPH = { k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟" };
const TEXT_STYLE = "︎"; // ask for the text (not emoji) presentation
const ELO = { 1: 600, 2: 800, 3: 1000, 4: 1200, 5: 1350, 6: 1500, 7: 1650, 8: 1800, 9: 1900, 10: 2000 };
const SOURCE_LABEL = { stockfish: "Stockfish", book: "Opening book", tablebase: "Tablebase", search: "Search", final: "Game over" };
const MARK_SYMBOL = { inaccuracy: "?!", mistake: "?", blunder: "??" };
const MARK_NAME = { inaccuracy: "an inaccuracy", mistake: "a mistake", blunder: "a blunder" };
const MARK_COLOR = { inaccuracy: "#e6c34a", mistake: "#f0913a", blunder: "#ef5350" };
const LIVE_ANALYSIS_TIME = 1.0;     // seconds per position with the server's engine
const SF_LIVE_TIME = 2.0;           // with Stockfish in the browser (it shows progress as it goes)
const liveTime = () => (sf.ok ? SF_LIVE_TIME : LIVE_ANALYSIS_TIME);
const MAX_PGN_FILE = 4 * 1024 * 1024;
const LIVE_POLL_MS = 15000;
const LIVE_LINES = 3;                // candidate moves shown with their own win/draw/loss
const LIB_KEY = "gambit.files";      // PGN files saved in this browser
const LIB_MAX_FILES = 40;
// Win/draw/loss model, the same as the server's (engine/engine.py: WDL_A, WDL_B).
const WDL_A = 110, WDL_B = 55;

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const app = {
  mode: "play",
  startFen: START_FEN,  // the line currently on the board ...
  moves: [],            // ... as sent to the server
  pos: null,            // last /api/state response
  player: "white",
  level: Number(localStorage.getItem("gambit.level") || 5),
  flipped: false,
  showEval: localStorage.getItem("gambit.showEval") !== "0",
  thinking: false,
  token: 0,             // bumps whenever the position changes, to drop stale responses
  selected: null,
  arrows: [],
  lastEval: null,
  lastInfo: null,
  playView: null,       // saved play-mode game while studying
  studyFlipped: false,
  games: [],            // games from the last PGN load
  study: null,
  cache: new Map(),     // line -> {time, analysis}
  analyzeTimer: null,
  live: null,           // the Lichess broadcast round being followed
  livePoll: null,
  currentFileId: null,  // library file on the board
};

// ---------------------------------------------------------------- server

// On the free hosting plan the server sleeps when idle, and while it wakes up (or
// restarts after an update) the host answers with its own web page instead of our
// JSON. Wait and try again a few times rather than failing with a parse error.
const WAKE_RETRIES = [2000, 4000, 8000, 15000, 25000];

async function request(path, init) {
  for (let attempt = 0; ; attempt++) {
    let res = null;
    try {
      res = await fetch(path, init);
    } catch (_) { /* network error: the server may be restarting */ }
    const type = res ? res.headers.get("Content-Type") || "" : "";
    if (res && type.includes("application/json")) {
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || res.statusText);
      return data;
    }
    if (attempt >= WAKE_RETRIES.length) {
      throw new Error("The server isn't answering right now. Wait a minute and try again.");
    }
    showWaking(true);
    await new Promise((r) => setTimeout(r, WAKE_RETRIES[attempt]));
  }
}

function showWaking(on) {
  let el = document.getElementById("wakeNote");
  if (!el) {
    el = document.createElement("div");
    el.id = "wakeNote";
    el.className = "wake-note";
    el.textContent = "The server is waking up. This can take up to a minute…";
    document.body.appendChild(el);
  }
  el.hidden = !on;
  clearTimeout(showWaking.timer);
  if (on) showWaking.timer = setTimeout(() => { el.hidden = true; }, 30000);
}

async function api(path, body) {
  const data = await request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  showWaking(false);
  return data;
}

async function apiGet(path) {
  const data = await request(path);
  showWaking(false);
  return data;
}

const payload = (extra = {}) => ({ fen: app.startFen, moves: app.moves, ...extra });
const lineKey = (fen, moves) => fen + "|" + moves.join(" ");

function cacheGet(key, time, lines = 1) {
  const hit = app.cache.get(key);
  return hit && hit.time >= time && hit.lines >= lines ? hit.analysis : null;
}

function cachePut(key, time, analysis, lines = 1) {
  const hit = app.cache.get(key);
  if (hit && hit.time >= time && hit.lines >= lines) return;
  app.cache.set(key, { time, lines, analysis });
  if (app.cache.size > 3000) app.cache.delete(app.cache.keys().next().value);
}

// Analysis comes from Stockfish running in this browser when it can, otherwise from the
// server's own engine. opts.live: a search that a newer live search may cut short;
// opts.onInfo: called as Stockfish deepens, with {depth, nodes, nps, eval (White's view)}.
async function fetchAnalysis(fen, moves, time, lines = 1, opts = {}) {
  const key = lineKey(fen, moves);
  const hit = cacheGet(key, time, lines);
  if (hit) return hit;
  if (await sfAvailable()) {
    const raw = await sfAnalyse(fen, moves, time, lines, opts);
    if (raw === null) return null;                   // replaced by a newer search
    const data = await api("/api/describe", { fen, moves, raw });
    if (data.analysis && !raw.partial) cachePut(key, time, data.analysis, lines);
    return data.analysis;
  }
  const data = await api("/api/analyze", { fen, moves, time, lines });
  if (data.analysis) cachePut(key, time, data.analysis, lines);
  return data.analysis;
}

// ------------------------------------------------------ Stockfish (browser)
// Stockfish 19 lite, single-threaded WebAssembly, in a Web Worker: about 1.8 MB,
// downloaded once and cached. It speaks UCI over postMessage. Searches run one at a
// time; a live search is stopped when a newer one comes in, while review searches
// always run to the end so the review is not cut short.

const SF_PATH = "/stockfish/stockfish-19-lite-single.js";
const sf = { worker: null, ready: null, ok: null, job: null, chain: Promise.resolve(), liveGen: 0, multipv: 0 };

function sfAvailable() {
  if (sf.ok !== null) return Promise.resolve(sf.ok);
  if (!sf.ready) {
    sf.ready = new Promise((resolve) => {
      if (typeof Worker === "undefined" || typeof WebAssembly === "undefined") return resolve(false);
      let w;
      const fail = () => { try { w && w.terminate(); } catch (_) { /* ignore */ } resolve(false); };
      const timer = setTimeout(fail, 20000);
      try {
        w = new Worker(SF_PATH);
      } catch (_) {
        clearTimeout(timer);
        return resolve(false);
      }
      w.onerror = () => { clearTimeout(timer); fail(); };
      w.onmessage = (e) => {
        const line = String(e.data);
        if (line === "uciok") {
          w.postMessage("setoption name UCI_ShowWDL value true");
          w.postMessage("setoption name Hash value 32");
          w.postMessage("isready");
        } else if (line === "readyok") {
          clearTimeout(timer);
          sf.worker = w;
          w.onmessage = (ev) => sfLine(String(ev.data));
          resolve(true);
        }
      };
      w.postMessage("uci");
    });
  }
  return sf.ready.then((ok) => {
    sf.ok = ok;
    renderEngineName();
    return ok;
  });
}

function sfLine(line) {
  const job = sf.job;
  if (!job) return;
  if (line.startsWith("bestmove")) {
    sf.job = null;
    job.finish();
    return;
  }
  if (!line.startsWith("info ") || !line.includes(" pv ")) return;
  if (/ (lowerbound|upperbound) /.test(line)) return;
  const num = (name) => {
    const m = line.match(new RegExp(` ${name} (-?\\d+)`));
    return m ? Number(m[1]) : null;
  };
  const k = num("multipv") || 1;
  const wdl = line.match(/ wdl (\d+) (\d+) (\d+)/);
  const entry = {
    depth: num("depth"),
    cp: num("cp"),
    mate: line.includes(" score mate ") ? num("mate") : null,
    wdl: wdl ? [Number(wdl[1]), Number(wdl[2]), Number(wdl[3])] : null,
    pv: line.split(" pv ")[1].trim().split(/\s+/),
  };
  if (entry.mate !== null) entry.cp = null;
  job.lines[k - 1] = entry;
  job.nodes = num("nodes") || job.nodes;
  job.nps = num("nps") || job.nps;
  if (k === 1 && job.onInfo) {
    const sign = job.whiteToMove ? 1 : -1;
    const ev = entry.mate !== null ? { mate: entry.mate * sign } : { cp: entry.cp * sign };
    job.onInfo({ depth: entry.depth, nodes: job.nodes, nps: job.nps, eval: ev });
  }
}

function sfAnalyse(fen, moves, time, lines, opts = {}) {
  const gen = opts.live ? ++sf.liveGen : null;
  // A newer live search stops the live search that is running now.
  if (opts.live && sf.job && sf.job.live) {
    sf.job.stopped = true;
    sf.worker.postMessage("stop");
  }
  const run = () => new Promise((resolve) => {
    if (opts.live && gen !== sf.liveGen) return resolve(null);   // a newer one is queued
    const whiteToMove = (moves.length % 2 === 0) !== blackStarts(fen);
    const job = {
      live: !!opts.live, lines: [], nodes: 0, nps: 0, onInfo: opts.onInfo, whiteToMove,
      started: performance.now(), stopped: false,
      finish() {
        resolve({
          lines: this.lines.filter(Boolean).slice(0, lines),
          nodes: this.nodes, nps: this.nps,
          time: (performance.now() - this.started) / 1000,
          partial: this.stopped,
        });
      },
    };
    sf.job = job;
    if (sf.multipv !== lines) {
      sf.worker.postMessage(`setoption name MultiPV value ${lines}`);
      sf.multipv = lines;
    }
    sf.worker.postMessage(`position fen ${fen}` + (moves.length ? ` moves ${moves.join(" ")}` : ""));
    sf.worker.postMessage(`go movetime ${Math.round(time * 1000)}`);
  });
  const p = sf.chain.then(run);
  sf.chain = p.catch(() => {});
  return p;
}

function renderEngineName() {
  $("engineTitle").textContent = sf.ok ? "Stockfish 19" : "Engine";
}

// --------------------------------------------------------------- helpers

function parseFen(fen) {
  const rows = fen.split(" ")[0].split("/");
  const squares = {};
  rows.forEach((row, i) => {
    let file = 0;
    for (const ch of row) {
      if (/\d/.test(ch)) { file += Number(ch); continue; }
      squares["abcdefgh"[file] + (8 - i)] = ch;
      file++;
    }
  });
  return squares;
}

const colorOf = (piece) => (piece === piece.toUpperCase() ? "white" : "black");
const turnOf = () => (app.pos ? app.pos.turn : "white");
const blackStarts = (fen) => fen.split(" ")[1] === "b";
const engineToMove = () => app.mode === "play" && app.pos && !app.pos.status.over && turnOf() !== app.player;

function moveNumber(i, fen) {
  // i = index of the move in the line, counted from the start position
  const k = i + (blackStarts(fen) ? 1 : 0);
  return { num: Number(fen.split(" ")[5] || 1) + Math.floor(k / 2), white: k % 2 === 0 };
}

function moveLabel(i, san, fen) {
  const { num, white } = moveNumber(i, fen);
  return white ? `${num}.${san}` : `${num}...${san}`;
}

function squareXY(sq) {
  const f = "abcdefgh".indexOf(sq[0]);
  const r = Number(sq[1]) - 1;
  return app.flipped ? { x: 7 - f, y: r } : { x: f, y: 7 - r };
}

function formatEval(ev) {
  if (!ev) return "—";
  if (ev.result) return ev.result === "1/2-1/2" ? "½-½" : ev.result;
  if (ev.tb !== undefined) {
    if (ev.tb >= 2) return "White wins (tablebase)";
    if (ev.tb <= -2) return "Black wins (tablebase)";
    return "Draw (tablebase)";
  }
  if (ev.mate !== undefined) return ev.mate > 0 ? `White mates in ${ev.mate}` : `Black mates in ${-ev.mate}`;
  const p = ev.cp / 100;
  return (p > 0 ? "+" : "") + p.toFixed(2);
}

function compactEval(ev) {
  if (!ev) return "?";
  if (ev.result) return formatEval(ev);
  if (ev.mate !== undefined) return (ev.mate > 0 ? "+M" : "-M") + Math.abs(ev.mate);
  const p = (ev.cp || 0) / 100;
  return (p > 0 ? "+" : "") + p.toFixed(1);
}

// White's winning chances, 0..1 (the curve Lichess uses for its game reviews).
function winProb(ev) {
  if (!ev) return 0.5;
  if (ev.result) return ev.result === "1-0" ? 1 : ev.result === "0-1" ? 0 : 0.5;
  if (ev.mate !== undefined) return ev.mate > 0 ? 1 : 0;
  return 1 / (1 + Math.exp(-0.00368208 * (ev.cp || 0)));
}

function cpOf(ev) {
  if (!ev) return 0;
  if (ev.result) return ev.result === "1-0" ? 1000 : ev.result === "0-1" ? -1000 : 0;
  if (ev.mate !== undefined) return ev.mate > 0 ? 1000 : -1000;
  return Math.max(-1000, Math.min(1000, ev.cp || 0));
}

function shortEval(ev) {
  if (!ev) return "0.0";
  if (ev.result) return ev.result === "1/2-1/2" ? "½" : ev.result;
  if (ev.tb !== undefined) return ev.tb >= 2 ? "1-0" : ev.tb <= -2 ? "0-1" : "½";
  if (ev.mate !== undefined) return "M" + Math.abs(ev.mate);
  return Math.abs(ev.cp / 100).toFixed(1);
}

function wdlOfEval(ev) {
  // White's chances in whole percent, as the server computes them.
  if (!ev) return null;
  if (ev.result) {
    if (ev.result === "1-0") return { w: 100, d: 0, l: 0 };
    if (ev.result === "0-1") return { w: 0, d: 0, l: 100 };
    return { w: 0, d: 100, l: 0 };
  }
  if (ev.mate !== undefined) return ev.mate > 0 ? { w: 100, d: 0, l: 0 } : { w: 0, d: 0, l: 100 };
  if (ev.tb !== undefined) return ev.tb >= 2 ? { w: 100, d: 0, l: 0 } : ev.tb <= -2 ? { w: 0, d: 0, l: 100 } : { w: 0, d: 100, l: 0 };
  const logistic = (x) => 1 / (1 + Math.exp(Math.max(-60, Math.min(60, x))));
  const w = Math.round(100 * logistic((WDL_A - ev.cp) / WDL_B));
  const l = Math.round(100 * logistic((WDL_A + ev.cp) / WDL_B));
  return { w, d: 100 - w - l, l };
}

const wdlOf = (r) => (r ? r.wdl || wdlOfEval(r.eval) : null);

function wdlBar(wdl, compact = false) {
  const bar = `<div class="wdl-bar" title="White ${wdl.w}% · Draw ${wdl.d}% · Black ${wdl.l}%">` +
    `<span class="w" style="width:${wdl.w}%"></span><span class="d" style="width:${wdl.d}%"></span>` +
    `<span class="l" style="width:${wdl.l}%"></span></div>`;
  const text = compact
    ? `<div class="wdl-text"><span>W ${wdl.w}%</span><span>D ${wdl.d}%</span><span>B ${wdl.l}%</span></div>`
    : `<div class="wdl-text"><span>White wins <b>${wdl.w}%</b></span><span>Draw <b>${wdl.d}%</b></span>` +
      `<span>Black wins <b>${wdl.l}%</b></span></div>`;
  return bar + text;
}

// ---------------------------------------------------------------- render

function renderBoard() {
  const board = $("board");
  board.innerHTML = "";
  const pieces = parseFen(app.pos.fen);
  const last = app.pos.last_move || (app.mode === "puzzle" && !app.moves.length && pz.data ? pz.data.lastMove : null);
  const targets = new Set();
  if (app.selected) {
    for (const uci of app.pos.legal) if (uci.startsWith(app.selected)) targets.add(uci.slice(2, 4));
  }
  for (let y = 0; y < 8; y++) {
    for (let x = 0; x < 8; x++) {
      const f = app.flipped ? 7 - x : x;
      const r = app.flipped ? y : 7 - y;
      const sq = "abcdefgh"[f] + (r + 1);
      const el = document.createElement("div");
      el.className = "sq " + ((f + r) % 2 ? "light" : "dark");
      el.dataset.sq = sq;
      if (last && (last.slice(0, 2) === sq || last.slice(2, 4) === sq)) el.classList.add("last");
      if (app.selected === sq) el.classList.add("selected");
      if (app.mode === "puzzle" && pz.hintSq === sq) el.classList.add("hint");
      if (app.pos.check === sq) el.classList.add("check");
      if (targets.has(sq)) {
        el.classList.add("target");
        const movingPawn = (pieces[app.selected] || "").toLowerCase() === "p";
        if (pieces[sq] || (movingPawn && sq[0] !== app.selected[0])) el.classList.add("capture");
      }
      if (x === 0) el.insertAdjacentHTML("beforeend", `<span class="coord rank">${r + 1}</span>`);
      if (y === 7) el.insertAdjacentHTML("beforeend", `<span class="coord file">${"abcdefgh"[f]}</span>`);
      const p = pieces[sq];
      if (p) {
        const span = document.createElement("span");
        span.className = "piece " + (colorOf(p) === "white" ? "w" : "b");
        span.textContent = GLYPH[p.toLowerCase()] + TEXT_STYLE;
        el.appendChild(span);
      }
      board.appendChild(el);
    }
  }
  renderArrows();
}

function renderArrows() {
  const svg = $("arrows");
  svg.querySelectorAll("line").forEach((l) => l.remove());
  const list = app.mode === "study" && km.on ? km.arrows : app.arrows;
  for (const a of list) {
    const from = squareXY(a.uci.slice(0, 2));
    const to = squareXY(a.uci.slice(2, 4));
    const dx = to.x - from.x, dy = to.y - from.y;
    const shorten = 0.32 / Math.hypot(dx, dy);
    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.setAttribute("x1", from.x + 0.5);
    line.setAttribute("y1", from.y + 0.5);
    line.setAttribute("x2", from.x + 0.5 + dx * (1 - shorten));
    line.setAttribute("y2", from.y + 0.5 + dy * (1 - shorten));
    line.setAttribute("class", a.kind);
    line.setAttribute("marker-end", `url(#head-${a.kind})`);
    svg.appendChild(line);
  }
}

function renderStatus() {
  const s = $("status");
  const st = app.pos.status;
  s.classList.toggle("thinking", app.thinking);
  s.classList.remove("good", "bad");
  if (app.mode === "puzzle") {
    renderPuzzleStatus();
    return;
  }
  if (st.over) {
    let msg;
    if (st.reason === "checkmate") {
      const winner = st.result === "1-0" ? "White" : "Black";
      if (app.mode === "study") msg = `Checkmate — ${winner} wins`;
      else msg = winner.toLowerCase() === app.player ? "Checkmate — you win!" : "Checkmate — Gambit wins";
    } else {
      msg = `Draw by ${st.reason}`;
    }
    s.textContent = `${msg} (${st.result})`;
  } else if (app.thinking) {
    s.textContent = "Gambit is thinking";
  } else if (app.mode === "study") {
    const side = turnOf() === "white" ? "White" : "Black";
    s.textContent = `${side} to move` + (app.study.variation ? " · your line" : "");
  } else {
    s.textContent = app.pos.check ? "Check! Your move" : "Your move";
  }
  $("opening").textContent = app.pos.opening || "";
}

function renderMoves() {
  const ol = $("moves");
  ol.innerHTML = "";
  const study = app.mode === "study" ? app.study : null;
  const fen = study ? study.startFen : app.startFen;
  const sans = study ? study.mainSan : app.pos.san;
  const marks = study && study.review ? study.review.marks : [];
  const currentIdx = study ? (study.variation ? -1 : study.ply - 1) : sans.length - 1;
  const baseIdx = study && study.variation ? study.variation.base - 1 : -2;
  ol.classList.toggle("clickable", !!study);

  const cell = (i) => {
    if (i < 0 || i >= sans.length) return `<span class="mv">${i < 0 ? "…" : ""}</span>`;
    const mark = marks[i];
    const cls = ["mv"];
    if (i === currentIdx) cls.push("current");
    if (i === baseIdx) cls.push("base");
    if (mark === "book") cls.push("book");
    const sym = MARK_SYMBOL[mark] ? `<span class="mark ${mark}">${MARK_SYMBOL[mark]}</span>` : "";
    const after = study && study.review ? wdlOf(study.review.results[i + 1]) : null;
    const tip = after ? ` title="After ${esc(sans[i])}: White ${after.w}% · Draw ${after.d}% · Black ${after.l}%"` : "";
    return `<span class="${cls.join(" ")}" data-ply="${i + 1}"${tip}>${esc(sans[i])}${sym}</span>`;
  };

  const offset = blackStarts(fen) ? 1 : 0;
  const startNo = Number(fen.split(" ")[5] || 1);
  for (let k = 0; k < sans.length + offset; k += 2) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="num">${startNo + k / 2}.</span>${cell(k - offset)}${cell(k + 1 - offset)}`;
    ol.appendChild(li);
  }
  // Keep the current move visible by scrolling the move list only, never the page.
  const cur = ol.querySelector(".current");
  if (cur) {
    const lr = ol.getBoundingClientRect(), cr = cur.getBoundingClientRect();
    if (cr.top < lr.top) ol.scrollTop += cr.top - lr.top - 4;
    else if (cr.bottom > lr.bottom) ol.scrollTop += cr.bottom - lr.bottom + 4;
  } else if (!study) {
    ol.scrollTop = ol.scrollHeight;
  }
  renderVariation();
}

function renderVariation() {
  const box = $("variationLine");
  const v = app.mode === "study" && app.study.variation;
  box.hidden = !v;
  $("variationBar").hidden = !v;
  if (!v) return;
  const fen = app.study.startFen;
  const parts = v.moves.map((_, k) => {
    const san = v.sans[k] || "…";
    const cls = k === v.idx - 1 ? "vm current" : "vm";
    // Standard notation: number every White move, and Black's only when it starts the line.
    const { white } = moveNumber(v.base + k, fen);
    const text = white || k === 0 ? moveLabel(v.base + k, san, fen) : san;
    return `<span class="${cls}" data-vidx="${k + 1}">${esc(text)}</span>`;
  });
  box.innerHTML = `Your line: ${parts.join(" ")}`;
}

function renderEval(ev) {
  if (ev !== undefined) app.lastEval = ev;
  const bar = $("evalBar");
  bar.classList.toggle("hidden", !app.showEval || (app.mode === "puzzle" && puzzleHidesEval()));
  bar.classList.toggle("flipped", app.flipped);
  const share = 100 * winProb(app.lastEval);
  $("evalFill").style.height = share + "%";
  const label = $("evalLabel");
  label.textContent = shortEval(app.lastEval);
  const atBottom = (share >= 50) !== app.flipped;   // the number sits on the side that is ahead
  label.style.top = atBottom ? "auto" : "4px";
  label.style.bottom = atBottom ? "4px" : "auto";
}

function renderInfo(info) {
  app.lastInfo = info;
  if (!info) {
    for (const id of ["infoSource", "infoEval", "infoDepth", "infoNodes", "infoNps"]) $(id).textContent = "—";
    // Keep the old chances, candidate moves and line in place (faded) until new ones
    // arrive: hiding them would shrink the panel and make the page, and the board, jump.
    for (const id of ["infoWdl", "topMoves", "infoPv"]) $(id).classList.add("stale");
    return;
  }
  for (const id of ["infoWdl", "topMoves", "infoPv"]) $(id).classList.remove("stale");
  const wdl = info.source === "book" ? null : wdlOf(info);
  $("infoWdl").hidden = !(app.showEval && wdl);
  if (app.showEval && wdl) $("infoWdl").innerHTML = wdlBar(wdl);
  const lines = app.showEval && info.lines && info.lines.length > 1 ? info.lines : [];
  $("topMoves").hidden = !lines.length;
  $("topMoves").innerHTML = lines.map((ln) => {
    const w = ln.wdl || wdlOfEval(ln.eval);
    const label = moveLabel(app.moves.length, ln.san, app.startFen);
    const click = app.mode === "study" ? "clickable" : "";
    return `<li class="${click}" data-uci="${esc(ln.move)}" title="${esc((ln.pv || []).join(" "))}">` +
      `<span class="tm-san">${esc(label)}</span><span class="tm-eval">${esc(compactEval(ln.eval))}</span>` +
      `<div>${wdlBar(w, true)}</div></li>`;
  }).join("");
  const src = SOURCE_LABEL[info.source] || info.source || "—";
  $("infoSource").innerHTML = info.source ? `<span class="badge ${esc(info.source)}">${esc(src)}</span>` : "—";
  let evalText = app.showEval ? formatEval(info.eval) : "hidden";
  if (info.tablebase && app.showEval) {
    const tb = info.tablebase;
    if (tb.dtm) evalText += ` · mate in ${Math.ceil(tb.dtm / 2)}`;
    else if (tb.dtz) evalText += ` · DTZ ${tb.dtz}`;
  }
  $("infoEval").textContent = info.source === "book" ? "theory" : evalText;
  $("infoDepth").textContent = info.depth || "—";
  $("infoNodes").textContent = info.nodes ? info.nodes.toLocaleString() : "—";
  $("infoNps").textContent = info.nps ? `${(info.nps / 1000).toFixed(1)}k nodes/s` : "—";
  const pv = app.showEval ? (info.pv || []).join(" ") : "";
  const book = info.book && info.book.length ? `Book: ${info.book.join(", ")}` : "";
  $("infoPv").textContent = [pv && `Line: ${pv}`, book].filter(Boolean).join("\n");
}

function renderControls() {
  $("levelValue").textContent = app.level;
  $("levelElo").textContent = `(~${ELO[app.level]} Elo)`;
  $("level").value = app.level;
  $("showEval").checked = app.showEval;
  if (app.mode === "puzzle") {
    renderPuzzleControls();
    return;
  }
  if (app.mode === "play") {
    $("undo").disabled = app.moves.length === 0;
    $("hint").disabled = app.thinking || app.pos.status.over;
    $("studyThis").disabled = app.moves.length === 0;
    return;
  }
  const s = app.study;
  const v = s.variation;
  const atStart = !v && s.ply === 0;
  const atEnd = v ? v.idx >= v.moves.length : s.ply >= s.mainline.length;
  $("navFirst").disabled = atStart;
  $("navPrev").disabled = atStart;
  $("navNext").disabled = atEnd;
  $("navLast").disabled = !v && s.ply >= s.mainline.length;
  const running = s.review && s.review.running;
  const stale = s.review && s.review.done < s.mainline.length + 1;
  $("reviewBtn").textContent = running ? "Stop" : stale ? "Update review" : s.review ? "Review again" : "Review game";
  $("reviewBtn").disabled = !running && s.mainline.length === 0;
  $("reviewTime").disabled = !!running;
}

function render() {
  renderBoard();
  renderStatus();
  renderMoves();
  renderEval();
  renderControls();
  if (app.mode === "study") {
    renderGameHeader();
    renderReview();
  }
}

// ------------------------------------------------------------- play mode

async function refresh() {
  const token = app.token;
  const pos = await api("/api/state", payload());
  if (token !== app.token) return false;
  app.pos = pos;
  app.selected = null;
  render();
  return true;
}

async function afterPlayMove() {
  app.arrows = [];
  if (!(await refresh())) return;
  if (engineToMove()) engineMove();
}

async function engineMove() {
  const token = ++app.token;
  app.thinking = true;
  renderStatus();
  renderControls();
  try {
    const data = await api("/api/move", payload({ level: app.level }));
    if (token !== app.token) return;
    app.thinking = false;
    if (data.engine) {
      app.moves.push(data.engine.move);
      if (data.engine.eval) renderEval(data.engine.eval);
      renderInfo(data.engine);
    }
    app.pos = data.state;
    app.arrows = [];
    render();
  } catch (err) {
    if (token !== app.token) return;
    app.thinking = false;
    $("status").textContent = "Engine error: " + err.message;
  }
}

function showAnalysis(a, kind = "best") {
  if (a.eval) renderEval(a.eval);
  renderInfo(a);
  app.arrows = a.move ? [{ uci: a.move, kind }] : [];
  renderArrows();
}

async function analyzeNow(kind = "best", time = liveTime(), lines = LIVE_LINES) {
  if (!app.pos || app.pos.status.over) return null;
  const token = app.token;
  try {
    const onInfo = (i) => {
      if (token !== app.token) return;
      app.lastEval = i.eval;
      renderEval(i.eval);
      $("infoEval").textContent = app.showEval ? formatEval(i.eval) : "hidden";
      $("infoDepth").textContent = i.depth || "—";
      $("infoNodes").textContent = i.nodes ? i.nodes.toLocaleString() : "—";
      $("infoNps").textContent = i.nps ? `${(i.nps / 1000).toFixed(1)}k nodes/s` : "—";
    };
    const a = await fetchAnalysis(app.startFen, app.moves.slice(), time, lines, { live: true, onInfo });
    if (token !== app.token || !a) return null;
    showAnalysis(a, kind);
    return a;
  } catch (err) {
    if (token === app.token) $("status").textContent = "Analysis error: " + err.message;
    return null;
  }
}

function newGame(fen = START_FEN) {
  app.token++;
  app.thinking = false;
  app.startFen = fen;
  app.moves = [];
  app.arrows = [];
  app.lastEval = null;
  const choice = $("color").value;
  app.player = choice === "random" ? (Math.random() < 0.5 ? "white" : "black") : choice;
  app.flipped = app.player === "black";
  renderInfo(null);
  afterPlayMove();
}

// ---------------------------------------------------------- puzzle trainer
// Puzzles come from the server (/api/puzzle: the Lichess puzzle database). The position
// is the one after the opponent's move; you find the moves of the solution, and the
// opponent's replies are played for you. A puzzle counts as solved if you get every move
// right at the first try (any mate counts, where the puzzle ends in mate). Your puzzle
// rating, streak and per-theme results are kept in this browser.

const PZ_KEY = "gambit.puzzles";
const PZ_THEMES = {
  mix: "Mixed", hangingPiece: "Hanging piece", fork: "Fork", pin: "Pin", skewer: "Skewer",
  discoveredAttack: "Discovered attack", doubleAttack: "Double attack", trappedPiece: "Trapped piece",
  mateIn1: "Mate in 1", mateIn2: "Mate in 2", mateIn3: "Mate in 3", backRankMate: "Back-rank mate",
  sacrifice: "Sacrifice", defensiveMove: "Defensive move",
  opening: "Opening", middlegame: "Middlegame", endgame: "Endgame",
};
const PZ_REPLY_MS = 450;     // pause before the opponent's reply
const PZ_UNDO_MS = 800;      // how long a wrong move stays on the board

function loadPuzzleStats() {
  let s = {};
  try { s = JSON.parse(localStorage.getItem(PZ_KEY)) || {}; } catch (_) { /* start fresh */ }
  return {
    rating: s.rating || 1000, games: s.games || 0, solved: s.solved || 0,
    streak: s.streak || 0, best: s.best || 0,
    history: s.history || [], themes: s.themes || {}, seen: s.seen || [],
    theme: PZ_THEMES[s.theme] ? s.theme : "mix", diff: s.diff || "auto",
  };
}

const pz = {
  stats: loadPuzzleStats(),
  data: null,         // the puzzle on the board
  step: 0,            // index into data.solution of the next move
  color: "white",     // the side you play
  state: "idle",      // idle | loading | solving | solved | failed | error
  missed: false,      // a wrong move or "show solution": the result is a miss
  recorded: false,    // the result has gone into the rating
  busy: false,        // a reply or take-back is on its way
  hintSq: null,
  message: "",
  tone: "",
  delta: null,
  saved: null,        // {moves, flipped} while another tab is open
};

// Lichess's theme tags, readable; length tags (short, long...) say nothing useful here.
const PZ_SKIP = new Set(["oneMove", "short", "long", "veryLong", "master", "masterVsMaster", "superGM"]);
const themeName = (t) => (PZ_SKIP.has(t) ? "" : PZ_THEMES[t] ||
  t.replace(/([a-z])([A-Z0-9])/g, "$1 $2").replace(/^./, (c) => c.toUpperCase()).replace(/ ([A-Z])(?=[a-z])/g, (m) => m.toLowerCase()));
const savePuzzleStats = () => localStorage.setItem(PZ_KEY, JSON.stringify(pz.stats));
const puzzleHidesEval = () => pz.state !== "solved" && pz.state !== "failed";
const sideName = (c) => (c === "white" ? "White" : "Black");

function puzzleDifficulty() {
  const d = pz.stats.diff;
  if (d !== "auto") return d;
  // Lichess's difficulties sit around 1500 -600/-300/0/+300/+600.
  const r = pz.stats.rating;
  return r < 1050 ? "easiest" : r < 1350 ? "easier" : r < 1650 ? "normal" : r < 1950 ? "harder" : "hardest";
}

async function loadPuzzle() {
  const token = ++app.token;
  pz.state = "loading";
  pz.message = "Loading a puzzle";
  pz.tone = "";
  pz.data = null;
  pz.hintSq = null;
  pz.delta = null;
  renderPuzzlePanel();
  $("status").textContent = pz.message;
  const exclude = pz.stats.seen.slice(-60).join(",");
  const q = new URLSearchParams({ theme: pz.stats.theme, difficulty: puzzleDifficulty(), exclude });
  try {
    const { puzzle } = await apiGet("/api/puzzle?" + q);
    if (token !== app.token || app.mode !== "puzzle") return;
    startPuzzle(puzzle);
  } catch (err) {
    if (token !== app.token) return;
    pz.state = "error";
    pz.message = "Couldn't load a puzzle: " + err.message;
    pz.tone = "bad";
    renderPuzzlePanel();
    $("status").textContent = pz.message;
  }
}

function startPuzzle(puzzle, retry = false) {
  app.token++;
  pz.data = puzzle;
  pz.step = 0;
  pz.color = puzzle.fen.split(" ")[1] === "w" ? "white" : "black";
  pz.state = "solving";
  pz.missed = retry ? pz.missed : false;
  pz.recorded = retry;
  pz.busy = false;
  pz.hintSq = null;
  if (!retry) pz.delta = null;
  pz.message = `Find the best move for ${sideName(pz.color)}`;
  pz.tone = "";
  app.startFen = puzzle.fen;
  app.moves = [];
  app.arrows = [];
  app.flipped = pz.color === "black";
  app.lastEval = null;
  renderInfo(null);
  if (!retry) {
    pz.stats.seen = pz.stats.seen.filter((id) => id !== puzzle.id).concat(puzzle.id).slice(-300);
    savePuzzleStats();
  }
  refresh().then(() => renderPuzzlePanel());
}

function enterPuzzle() {
  renderPuzzlePanel();
  if (pz.data && pz.saved) {
    app.startFen = pz.data.fen;
    app.moves = pz.saved.moves;
    app.flipped = pz.saved.flipped;
    app.arrows = [];
    renderInfo(null);
    refresh().then(() => renderPuzzlePanel());
  } else {
    loadPuzzle();
  }
}

function leavePuzzle() {
  pz.busy = false;
  pz.saved = { moves: app.moves.slice(), flipped: app.flipped };
}

function recordPuzzle(ok) {
  if (pz.recorded || !pz.data) return;
  pz.recorded = true;
  const st = pz.stats;
  const k = st.games < 20 ? 40 : st.games < 60 ? 24 : 16;     // settle fast at first
  const expected = 1 / (1 + Math.pow(10, (pz.data.rating - st.rating) / 400));
  const before = st.rating;
  st.rating = Math.max(100, Math.round(st.rating + k * ((ok ? 1 : 0) - expected)));
  pz.delta = st.rating - before;
  st.games++;
  if (ok) st.solved++;
  st.streak = ok ? st.streak + 1 : 0;
  st.best = Math.max(st.best, st.streak);
  st.history = st.history.concat({ id: pz.data.id, ok, r: pz.data.rating }).slice(-30);
  for (const t of pz.data.themes) {
    if (!PZ_THEMES[t] || t === "mix") continue;
    const e = st.themes[t] || { ok: 0, n: 0 };
    e.n++;
    if (ok) e.ok++;
    st.themes[t] = e;
  }
  savePuzzleStats();
}

async function puzzleMove(uci) {
  if (pz.state !== "solving" || pz.busy) return;
  const expected = pz.data.solution[pz.step];
  const token = ++app.token;
  pz.busy = true;
  pz.hintSq = null;
  app.moves.push(uci);
  if (!(await refresh())) return;
  if (token !== app.token) return;
  const mate = app.pos.status.over && app.pos.status.reason === "checkmate";
  if (uci === expected || mate) {
    pz.step++;
    if (mate || pz.step >= pz.data.solution.length) return finishPuzzle();
    pz.message = "Correct — keep going";
    pz.tone = "good";
    renderStatus();
    setTimeout(() => puzzleReply(token), PZ_REPLY_MS);
    return;
  }
  pz.missed = true;
  recordPuzzle(false);
  pz.message = "Not the move — try again";
  pz.tone = "bad";
  renderStatus();
  renderPuzzlePanel();
  setTimeout(async () => {
    if (token !== app.token) return;
    app.moves.pop();
    await refresh();
    if (token !== app.token) return;
    pz.busy = false;
    renderBoard();
    renderPuzzleControls();
  }, PZ_UNDO_MS);
}

async function puzzleReply(token) {
  if (token !== app.token) return;
  app.moves.push(pz.data.solution[pz.step]);
  pz.step++;
  const t = ++app.token;
  if (!(await refresh()) || t !== app.token) return;
  pz.busy = false;
  if (pz.step >= pz.data.solution.length) return finishPuzzle();   // (does not happen with Lichess puzzles)
  pz.message = pz.missed ? `Your move again (${sideName(pz.color)})` : "Correct — keep going";
  renderStatus();
  renderBoard();
  renderPuzzleControls();
}

function finishPuzzle() {
  pz.busy = false;
  const ok = !pz.missed;
  recordPuzzle(ok);
  pz.state = ok ? "solved" : "failed";
  pz.message = ok ? "Solved!" + (pz.stats.streak > 2 ? ` ${pz.stats.streak} in a row` : "") : "Puzzle complete";
  pz.tone = ok ? "good" : "";
  render();
  renderPuzzlePanel();
  analyzeNow("best");      // what the engine thinks, now it gives nothing away
}

async function showSolution() {
  if (pz.state !== "solving" || pz.busy) return;
  pz.missed = true;
  recordPuzzle(false);
  pz.busy = true;
  pz.hintSq = null;
  renderPuzzlePanel();
  const token = ++app.token;
  while (pz.step < pz.data.solution.length) {
    app.moves.push(pz.data.solution[pz.step]);
    pz.step++;
    pz.message = "Solution";
    if (!(await refresh()) || token !== app.token) return;
    if (pz.step < pz.data.solution.length) await new Promise((r) => setTimeout(r, 650));
    if (token !== app.token) return;
  }
  finishPuzzle();
}

function renderPuzzleStatus() {
  const s = $("status");
  s.textContent = pz.message;
  if (pz.tone) s.classList.add(pz.tone);
  const d = pz.data;
  $("opening").textContent = d && pz.state !== "solving" && pz.state !== "loading"
    ? `Puzzle ${d.id} · rated ${d.rating}` : "";
}

function renderPuzzleControls() {
  const solving = pz.state === "solving";
  $("pzHint").disabled = !solving || pz.busy;
  $("pzSolution").disabled = !solving || pz.busy;
  $("pzNext").disabled = pz.state === "loading";
  $("pzNext").textContent = solving ? "Skip" : "Next puzzle";
  $("pzAfter").hidden = !(pz.state === "solved" || pz.state === "failed");
}

function renderPuzzlePanel() {
  const st = pz.stats;
  $("pzRating").textContent = st.rating;
  const dl = $("pzDelta");
  dl.textContent = pz.delta ? (pz.delta > 0 ? "+" : "") + pz.delta : "";
  dl.className = "pz-delta " + (pz.delta > 0 ? "up" : pz.delta < 0 ? "down" : "");
  $("pzStreak").textContent = st.streak + (st.best ? ` (best ${st.best})` : "");
  $("pzSolved").textContent = `${st.solved}/${st.games}`;
  $("pzTheme").value = st.theme;
  $("pzDiff").value = st.diff;
  const d = pz.data;
  const done = pz.state === "solved" || pz.state === "failed";
  if (d) $("pzLink").href = d.url;
  $("pzInfo").textContent = !d ? "" : done
    ? `Themes: ${d.themes.map(themeName).filter(Boolean).join(", ")}` + (d.source === "offline" ? " · from Gambit's built-in set" : "")
    : `You play ${sideName(pz.color)} · difficulty ${puzzleDifficulty()}`;
  $("pzHistory").innerHTML = st.history.slice(-20).map((h) =>
    `<a class="${h.ok ? "ok" : "miss"}" href="https://lichess.org/training/${esc(h.id)}" target="_blank" rel="noopener" ` +
    `title="${h.ok ? "Solved" : "Missed"} · rated ${h.r}"></a>`).join("");
  // Themes, weakest first, once there are a couple of tries in them.
  const rows = Object.entries(st.themes).filter(([t, e]) => PZ_THEMES[t] && e.n >= 2)
    .sort((a, b) => a[1].ok / a[1].n - b[1].ok / b[1].n || b[1].n - a[1].n).slice(0, 8);
  $("pzThemes").innerHTML = rows.map(([t, e]) => {
    const pct = Math.round((100 * e.ok) / e.n);
    return `<li data-theme="${esc(t)}" title="Train ${esc(PZ_THEMES[t])}"><span>${esc(PZ_THEMES[t])} <span class="muted">${e.ok}/${e.n}</span></span>` +
      `<span class="bar"><span style="width:${pct}%"></span></span><span class="pct">${pct}%</span></li>`;
  }).join("");
  $("pzThemesNote").hidden = rows.length > 0;
  if (app.mode === "puzzle") renderPuzzleControls();
}

$("pzTheme").innerHTML = Object.entries(PZ_THEMES).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
$("pzTheme").onchange = (e) => {
  pz.stats.theme = e.target.value;
  savePuzzleStats();
  if (pz.state !== "solving" || !app.moves.length) loadPuzzle();
};
$("pzDiff").onchange = (e) => {
  pz.stats.diff = e.target.value;
  savePuzzleStats();
  if (pz.state !== "solving" || !app.moves.length) loadPuzzle();
};
$("pzNext").onclick = () => loadPuzzle();
$("pzSolution").onclick = () => showSolution();
$("pzRetry").onclick = () => { if (pz.data) startPuzzle(pz.data, true); };
$("pzHint").onclick = () => {
  if (pz.state !== "solving" || pz.busy) return;
  pz.hintSq = pz.data.solution[pz.step].slice(0, 2);
  renderBoard();
};
$("pzThemes").onclick = (e) => {
  const li = e.target.closest("li[data-theme]");
  if (!li) return;
  pz.stats.theme = li.dataset.theme;
  savePuzzleStats();
  loadPuzzle();
};
$("pzAnalyse").onclick = () => {
  const d = pz.data;
  if (!d || !app.pos) return;
  stopReview();
  stopLive();
  app.games = [];
  renderPicker();
  app.study = newStudy({
    headers: { Event: `Lichess puzzle ${d.id} (rated ${d.rating})`, White: "?", Black: "?", Result: "*" },
    fen: d.fen,
    moves: app.moves.slice(),
    san: app.pos.san.slice(),
    ply: 0,
    error: null,
  });
  app.studyFlipped = app.flipped;
  setMode("study");
};

// ------------------------------------------------------------ study mode

function newStudy(game) {
  return {
    headers: game ? game.headers : null,
    startFen: game ? game.fen : START_FEN,
    mainline: game ? [...game.moves] : [],
    mainSan: game ? [...game.san] : [],
    editable: !game,       // the free board: your moves extend the main line
    ply: game && game.ply ? game.ply : 0,
    variation: null,       // {base, moves, sans, idx}: your own line branching off at ply `base`
    review: null,
    error: game ? game.error : null,
    id: game ? game.id : null,
    clocks: game && game.clocks ? [...game.clocks] : [],
    live: false,           // true while this game comes from a Lichess round being followed
    newMoves: 0,           // moves that arrived while you were looking elsewhere
  };
}

function studyLine() {
  const s = app.study;
  if (s.variation) return s.mainline.slice(0, s.variation.base).concat(s.variation.moves.slice(0, s.variation.idx));
  return s.mainline.slice(0, s.ply);
}

async function showStudyPosition() {
  const s = app.study;
  if (!s.variation && s.ply === s.mainline.length) s.newMoves = 0;
  app.token++;
  clearTimeout(app.analyzeTimer);
  app.startFen = s.startFen;
  app.moves = studyLine();
  app.arrows = [];
  if (!(await refresh())) return;
  if (s.variation) {
    const sans = app.pos.san.slice(s.variation.base);
    sans.forEach((san, k) => { s.variation.sans[k] = san; });
    renderVariation();
  } else if (s.editable) {
    app.pos.san.forEach((san, k) => { s.mainSan[k] = san; });
    renderMoves();
  }
  scheduleAnalysis();
}

function reviewResultHere() {
  const s = app.study;
  if (!s.review || s.variation) return null;
  return s.review.results[s.ply] || null;
}

function scheduleAnalysis() {
  clearTimeout(app.analyzeTimer);
  scheduleStats();
  const s = app.study;
  if (!$("engineOn").checked) {
    app.arrows = [];
    renderArrows();
    renderInfo(null);
    renderEval(null);
    return;
  }
  const known = cacheGet(lineKey(app.startFen, app.moves), 0) || reviewResultHere();
  if (known) showAnalysis(known);
  if (app.pos.status.over) {
    const r = app.pos.status.result;
    renderEval({ result: r });
    renderInfo({ source: "final", eval: { result: r } });
    return;
  }
  if (s.review && s.review.running && known) return;   // the review will refine it
  if (cacheGet(lineKey(app.startFen, app.moves), liveTime(), LIVE_LINES)) return;
  if (!known) renderInfo(null);
  // Wait a moment so that stepping quickly through a game does not queue searches.
  app.analyzeTimer = setTimeout(() => analyzeNow("best", liveTime()), 250);
}

function studyMove(uci) {
  kmClose();
  const s = app.study;
  const v = s.variation;
  if (v) {
    if (v.moves[v.idx] !== uci) {
      v.moves = v.moves.slice(0, v.idx).concat(uci);
      v.sans = v.sans.slice(0, v.idx);
    }
    v.idx++;
  } else if (s.mainline[s.ply] === uci) {
    s.ply++;
  } else if (s.editable) {
    s.mainline = s.mainline.slice(0, s.ply).concat(uci);
    s.mainSan = s.mainSan.slice(0, s.ply);
    s.ply++;
    stopReview();
    s.review = null;
  } else {
    s.variation = { base: s.ply, moves: [uci], sans: [], idx: 1 };
  }
  showStudyPosition();
}

function goTo(ply) {
  kmClose();
  const s = app.study;
  s.variation = null;
  s.ply = Math.max(0, Math.min(s.mainline.length, ply));
  showStudyPosition();
}

function navNext() {
  kmClose();
  const s = app.study;
  const v = s.variation;
  if (v) {
    if (v.idx >= v.moves.length) return;
    v.idx++;
  } else {
    if (s.ply >= s.mainline.length) return;
    s.ply++;
  }
  showStudyPosition();
}

function navPrev() {
  kmClose();
  const s = app.study;
  const v = s.variation;
  if (v) {
    if (v.idx > 1) v.idx--;
    else { s.ply = v.base; s.variation = null; }
  } else {
    if (s.ply === 0) return;
    s.ply--;
  }
  showStudyPosition();
}

function renderGameHeader() {
  const s = app.study;
  const h = s.headers;
  let html;
  if (!h && s.note) {
    html = `<div class="players">${esc(s.note)}</div><div class="meta">Move the pieces for either side to explore.</div>`;
  } else if (!h) {
    html = `<div class="meta">Free analysis board: move the pieces for either side, or load a game below.</div>`;
  } else {
    const side = (name, elo) => esc(name || "?") + (elo ? ` <span class="meta">(${esc(elo)})</span>` : "");
    const meta = [h.Event, h.Round && `Round ${h.Round}`, h.Date, h.Result].filter(Boolean).map(esc).join(" · ");
    html = `<div class="players">${side(h.White, h.WhiteElo)} – ${side(h.Black, h.BlackElo)}</div>` +
      (meta ? `<div class="meta">${meta}</div>` : "");
  }
  const wc = clockAt(s, true), bc = clockAt(s, false);
  if (wc !== null || bc !== null) {
    html += `<div class="clocks"><span class="meta">Clocks</span> White ${fmtClock(wc)} · Black ${fmtClock(bc)}</div>`;
  }
  if (s.newMoves) {
    html += `<div class="new-move">${s.newMoves} new move${s.newMoves > 1 ? "s" : ""}. Press ⏭ to catch up.</div>`;
  }
  if (s.error) html += `<div class="error">PGN problem: ${esc(s.error)}. Moves after it were skipped.</div>`;
  $("gameHeader").innerHTML = html;
}

function renderPicker() {
  const picker = $("gamePicker");
  picker.hidden = app.games.length < 2;
  picker.innerHTML = "";
  app.games.forEach((g, i) => {
    const h = g.headers;
    const opt = document.createElement("option");
    opt.value = i;
    const round = h.Round && !app.live ? ` · R${h.Round}` : "";
    const state = g.live
      ? ` · live, move ${moveNumber(Math.max(0, g.moves.length - 1), g.fen).num}`
      : ` ${h.Result && h.Result !== "*" ? h.Result.replace("1/2-1/2", "½-½") : g.moves.length ? "" : "· not started"}`;
    opt.textContent = `${i + 1}. ${h.White || "?"} – ${h.Black || "?"}${state}${round}`;
    picker.appendChild(opt);
  });
  const cur = app.study ? app.games.findIndex((g) => g.id === app.study.id) : -1;
  if (cur >= 0) picker.value = cur;
}

function clockAt(s, white) {
  // The clock shown after this side's latest move at the current position.
  if (!s.clocks.length) return null;
  const ply = s.variation ? s.variation.base : s.ply;
  for (let i = Math.min(ply, s.clocks.length) - 1; i >= 0; i--) {
    if (moveNumber(i, s.startFen).white === white && s.clocks[i] !== null) return s.clocks[i];
  }
  return null;
}

function fmtClock(sec) {
  if (sec === null || sec === undefined) return "–";
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), x = sec % 60;
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return (h ? `${h}:` : "") + `${mm}:${String(x).padStart(2, "0")}`;
}

function openGame(i) {
  stopReview();
  const g = app.games[i];
  app.study = newStudy(g);
  if (app.live) {
    app.study.live = true;
    if (g.live) app.study.ply = g.moves.length;   // a game in progress: jump to the latest move
  }
  $("gamePicker").value = i;
  app.flipped = false;
  showStudyPosition();
}

function defaultFileName(games) {
  const h = games[0].headers;
  if (games.length > 1) return `${h.Event || "Games"} (${games.length} games)`;
  if (h.White || h.Black) return `${h.White || "?"} – ${h.Black || "?"}`;
  return h.Event || "Pasted game";
}

// Loads PGN text. Returns null on success, or an error message.
// opts: name (file name), save (keep it in the library), open (put it on the board), fileId
async function loadPgnText(text, opts = {}) {
  const { save = true, open = true } = opts;
  let data;
  try {
    data = await api("/api/pgn", { pgn: text });
  } catch (err) {
    return err.message;
  }
  let fileId = opts.fileId || null;
  let note = "";
  if (save) {
    fileId = libAdd(opts.name || defaultFileName(data.games), text, data.games.length);
    if (!fileId) note = "Opened, but it is too big to keep in this browser's storage.";
  }
  if (open) {
    stopLive();
    app.currentFileId = fileId;
    app.games = data.games;
    renderPicker();
    $("loadBox").open = false;
    openGame(0);
  }
  renderLibrary();
  if (note) $("pgnError").textContent = note;
  return null;
}

// ------------------------------------------------------- file library
// Uploaded and pasted PGNs are kept in localStorage, newest first, so you can come
// back to them. When storage is full the oldest files are dropped.

function libLoad() {
  try {
    const list = JSON.parse(localStorage.getItem(LIB_KEY) || "[]");
    return Array.isArray(list) ? list : [];
  } catch {
    return [];
  }
}

function libStore(list) {
  list = list.slice(0, LIB_MAX_FILES);
  while (list.length) {
    try {
      localStorage.setItem(LIB_KEY, JSON.stringify(list));
      return list;
    } catch {
      list.pop();                 // over quota: drop the oldest and retry
    }
  }
  localStorage.removeItem(LIB_KEY);
  return [];
}

function libAdd(name, text, games) {
  const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  const others = libLoad().filter((f) => f.text !== text);   // re-uploading moves it to the top
  const stored = libStore([{ id, name, games, size: text.length, savedAt: Date.now(), text }, ...others]);
  return stored.some((f) => f.id === id) ? id : null;
}

function libRemove(id) {
  libStore(libLoad().filter((f) => f.id !== id));
  if (app.currentFileId === id) app.currentFileId = null;
  renderLibrary();
}

function fmtSize(chars) {
  return chars < 1024 ? `${chars} B` : chars < 1024 * 1024 ? `${Math.round(chars / 1024)} KB` : `${(chars / 1048576).toFixed(1)} MB`;
}

function renderLibrary() {
  const files = libLoad();
  $("fileLib").hidden = !files.length;
  $("fileList").innerHTML = files.map((f) => {
    const date = new Date(f.savedAt).toLocaleDateString(undefined, { month: "short", day: "numeric" });
    const games = `${f.games} game${f.games === 1 ? "" : "s"}`;
    const active = f.id === app.currentFileId ? " active" : "";
    return `<li class="file${active}" data-file="${esc(f.id)}" title="Open ${esc(f.name)}">` +
      `<span class="fname">${esc(f.name)}</span><span class="fmeta">${games} · ${fmtSize(f.size)} · ${date}</span>` +
      `<button class="fdel" data-del="${esc(f.id)}" title="Remove from this browser" aria-label="Remove">×</button></li>`;
  }).join("");
}

async function handleFiles(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  if (app.mode !== "study") setMode("study");
  $("pgnError").textContent = "";
  const errors = [];
  let opened = false;
  // A screenshot or PDF goes to the position reader; only the first one is read.
  const visual = files.find(isVisualFile);
  if (visual) {
    if (files.filter(isVisualFile).length > 1) errors.push("Read the first image only: drop images one at a time");
    recognizeFile(visual);
  }
  for (const f of files) {
    if (isVisualFile(f)) continue;
    if (f.size > MAX_PGN_FILE) {
      errors.push(`${f.name}: over 4 MB, split it into smaller files`);
      continue;
    }
    const err = await loadPgnText(await f.text(), { name: f.name, open: !opened });
    if (err) errors.push(`${f.name}: ${err}`);
    else opened = true;
  }
  if (errors.length) $("pgnError").textContent = errors.join(" · ");
}

// ------------------------------------------------- live Lichess broadcasts

function fmtWhen(ms) {
  if (!ms) return "";
  return new Date(ms).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function stopLive() {
  clearTimeout(app.livePoll);
  if (app.live) app.currentFileId = null;
  app.live = null;
  $("liveBrowser").hidden = true;
  renderLiveStatus();
}

function renderLiveStatus() {
  const el = $("liveStatus");
  const live = app.live;
  el.className = "live-status";
  if (!live) { el.textContent = ""; return; }
  if (live.error) {
    el.textContent = `⚠ ${live.error}, retrying`;
  } else if (!app.games.length) {
    el.textContent = "Waiting for games";
  } else if (live.finished) {
    el.textContent = "Round finished";
  } else {
    const ago = Math.max(0, Math.round((Date.now() - live.fetchedAt) / 1000));
    el.textContent = `● LIVE · ${ago < 5 ? "just updated" : `updated ${ago}s ago`}`;
    el.classList.add("on");
  }
}

async function browseBroadcasts() {
  $("liveError").textContent = "";
  $("liveBrowse").disabled = true;
  try {
    const d = await apiGet("/api/lichess/broadcasts");
    const picker = $("tourPicker");
    picker.innerHTML = `<option value="">Choose a tournament…</option>`;
    for (const b of d.broadcasts) {
      const opt = document.createElement("option");
      opt.value = b.tour.id;
      const r = b.round;
      const when = r.ongoing ? "" : r.finished ? "" : r.startsAt ? ` (${fmtWhen(r.startsAt)})` : "";
      opt.textContent = `${r.ongoing ? "● LIVE · " : ""}${b.tour.name} — ${r.name || ""}${when}`;
      picker.appendChild(opt);
    }
    $("liveBrowser").hidden = false;
    $("roundPicker").hidden = true;
  } catch (err) {
    $("liveError").textContent = err.message;
  } finally {
    $("liveBrowse").disabled = false;
  }
}

async function openTour(tourId, roundId = null, gameId = null) {
  $("liveError").textContent = "";
  try {
    const d = await apiGet(`/api/lichess/tour?id=${encodeURIComponent(tourId)}`);
    stopLive();
    app.currentFileId = null;
    renderLibrary();
    app.live = { tourId, tour: d.tour, rounds: d.rounds, roundId: null, finished: false, fetchedAt: 0, error: null };
    const tp = $("tourPicker");
    if (![...tp.options].some((o) => o.value === tourId)) {
      tp.insertAdjacentHTML("beforeend", `<option value="${esc(tourId)}">${esc(d.tour.name || tourId)}</option>`);
    }
    tp.value = tourId;
    const rp = $("roundPicker");
    rp.innerHTML = "";
    for (const r of d.rounds) {
      const opt = document.createElement("option");
      opt.value = r.id;
      const tail = r.ongoing ? " · live" : r.finished ? " · finished" : r.startsAt ? ` · ${fmtWhen(r.startsAt)}` : "";
      opt.textContent = `${r.ongoing ? "● " : ""}${r.name}${tail}`;
      rp.appendChild(opt);
    }
    rp.hidden = false;
    $("liveBrowser").hidden = false;
    await openRound(roundId || d.defaultRoundId, gameId);
  } catch (err) {
    $("liveError").textContent = err.message;
  }
}

async function openRound(roundId, gameId = null) {
  if (!roundId || !app.live) return;
  $("liveError").textContent = "";
  stopReview();
  $("roundPicker").value = roundId;
  try {
    const d = await apiGet(`/api/lichess/round?id=${encodeURIComponent(roundId)}`);
    const live = app.live;
    if (!live) return;
    Object.assign(live, { roundId, finished: d.finished, fetchedAt: Date.now(), error: null });
    app.games = d.games;
    renderPicker();
    if (d.games.length) {
      let idx = d.games.findIndex((g) => g.id === gameId);
      if (idx < 0) idx = d.games.findIndex((g) => g.live);
      openGame(Math.max(0, idx));
    } else {
      const round = live.rounds.find((r) => r.id === roundId) || {};
      app.study = newStudy();
      app.study.editable = false;
      app.study.live = true;
      app.study.headers = { Event: live.tour.name, Round: round.name,
                            Date: round.startsAt ? `starts ${fmtWhen(round.startsAt)}` : undefined };
      showStudyPosition();
    }
  } catch (err) {
    $("liveError").textContent = err.message;
  }
  renderLiveStatus();
  schedulePoll();
}

function schedulePoll() {
  clearTimeout(app.livePoll);
  if (!app.live || app.live.finished) return;
  app.livePoll = setTimeout(pollLive, LIVE_POLL_MS);
}

async function pollLive() {
  const live = app.live;
  if (!live) return;
  if (app.mode !== "study" || document.hidden) { schedulePoll(); return; }
  const roundId = live.roundId;
  try {
    const d = await apiGet(`/api/lichess/round?id=${encodeURIComponent(roundId)}`);
    if (app.live !== live || live.roundId !== roundId) return;
    Object.assign(live, { finished: d.finished, fetchedAt: Date.now(), error: null });
    mergeRound(d.games);
  } catch (err) {
    if (app.live === live) live.error = err.message;
  }
  renderLiveStatus();
  schedulePoll();
}

function mergeRound(games) {
  const s = app.study;
  app.games = games;
  if (!s.live) { renderPicker(); return; }
  const g = games.find((x) => x.id === s.id);
  if (!g) {
    renderPicker();
    if (!s.id && games.length) {            // the round has just started
      const idx = games.findIndex((x) => x.live);
      openGame(Math.max(0, idx));
    }
    return;
  }
  updateLiveGame(s, g);
  renderPicker();
}

function updateLiveGame(s, g) {
  const old = s.mainline;
  const appended = g.moves.length >= old.length && old.every((m, i) => m === g.moves[i]);
  s.headers = g.headers;
  s.clocks = g.clocks ? [...g.clocks] : [];
  if (appended) {
    const added = g.moves.length - old.length;
    const following = !s.variation && s.ply === old.length;
    s.mainline = [...g.moves];
    s.mainSan = [...g.san];
    if (s.review) {
      for (let k = 0; k < added; k++) {
        s.review.results.push(null);
        s.review.marks.push(null);
        s.review.cpLoss.push(null);
      }
    }
    if (added && following) {
      s.ply = s.mainline.length;            // you were at the latest move: follow the game
      showStudyPosition();
      return;
    }
    s.newMoves += added;
    renderGameHeader();
    renderMoves();
    renderControls();
    if (s.review) renderReview();
    return;
  }
  // Lichess corrected the game (a mistyped move was fixed): take its version.
  stopReview();
  s.review = null;
  s.mainline = [...g.moves];
  s.mainSan = [...g.san];
  s.ply = Math.min(s.ply, s.mainline.length);
  if (s.variation && s.variation.base > s.mainline.length) s.variation = null;
  showStudyPosition();
}

// ----------------------------------------------------------- game review

function moverIsWhite(i) {
  return moveNumber(i, app.study.startFen).white;
}

function finalResult(s, i) {
  // Analysis of a finished position comes back empty: score it from the result.
  const lastSan = s.mainSan[i - 1] || "";
  const result = lastSan.endsWith("#") ? (moverIsWhite(i - 1) ? "1-0" : "0-1") : "1/2-1/2";
  return { source: "final", eval: { result }, wdl: wdlOfEval({ result }), move: null, san: null,
           pv: [], pv_uci: [], book: [] };
}

function classify(review, s, i) {
  const before = review.results[i];
  const after = review.results[i + 1];
  if (!before || !after) return;
  const white = moverIsWhite(i);
  const sign = white ? 1 : -1;
  const lossWp = sign * (winProb(before.eval) - winProb(after.eval));
  const cpLoss = Math.max(0, sign * (cpOf(before.eval) - cpOf(after.eval)));
  let mark = null;
  if (before.book && before.book.includes(s.mainSan[i])) mark = "book";
  else if (s.mainline[i] === before.move) mark = "best";
  else if (lossWp >= 0.15) mark = "blunder";
  else if (lossWp >= 0.10) mark = "mistake";
  else if (lossWp >= 0.05) mark = "inaccuracy";
  review.marks[i] = mark;
  review.cpLoss[i] = mark === "book" || mark === "best" ? 0 : cpLoss;
}

function stopReview() {
  if (app.study && app.study.review) app.study.review.running = false;
}

async function runReview() {
  const s = app.study;
  if (s.review && s.review.running) { stopReview(); renderControls(); return; }
  const n = s.mainline.length;
  if (!n) return;
  const time = Number($("reviewTime").value);
  const review = {
    results: new Array(n + 1).fill(null),
    marks: new Array(n).fill(null),
    cpLoss: new Array(n).fill(null),
    running: true,
    done: 0,
    time,
    error: null,
  };
  s.review = review;
  renderControls();
  renderReview();
  for (let i = 0; i <= n; i++) {
    if (!review.running || app.study !== s || s.review !== review) break;
    let a;
    try {
      a = await fetchAnalysis(s.startFen, s.mainline.slice(0, i), time);
    } catch (err) {
      review.error = err.message;
      break;
    }
    if (s.review !== review) return;
    review.results[i] = a || finalResult(s, i);
    review.done = i + 1;
    if (i > 0) classify(review, s, i - 1);
    if (app.mode === "study" && app.study === s) {
      renderReview();
      renderMoves();
      if (!s.variation && s.ply === i && $("engineOn").checked) showAnalysis(review.results[i]);
    }
  }
  review.running = false;
  if (app.study === s) {
    renderControls();
    renderReview();
    renderMoves();
  }
}

function renderReview() {
  const s = app.study;
  const review = s.review;
  const show = !!review;
  $("reviewProgress").hidden = !(review && (review.running || review.error));
  $("graphBox").hidden = !show;
  $("reviewSummary").hidden = !(review && review.done > 1);
  if (!show) { $("insight").hidden = true; $("kmBar").hidden = true; kmClose(); return; }

  const total = s.mainline.length + 1;
  $("reviewFill").style.width = `${(100 * review.done) / total}%`;
  $("reviewText").textContent = review.error
    ? `Stopped: ${review.error}`
    : `Analyzing position ${Math.min(review.done + 1, total)} of ${total}`;
  renderGraph();
  renderSummary();
  if (!km.on) renderInsight();
  renderMomentsBar();
}

function renderGraph() {
  const s = app.study;
  const review = s.review;
  const svg = $("graph");
  const W = 300, H = 80;
  const n = Math.max(1, s.mainline.length);
  const pts = [];
  review.results.forEach((r, i) => { if (r) pts.push([(i / n) * W, H * (1 - winProb(r.eval))]); });
  let html = "";
  if (pts.length) {
    const lastX = pts[pts.length - 1][0];
    const line = pts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
    html += `<polygon class="area" points="0,${H} ${line} ${lastX.toFixed(1)},${H}"/>`;
  }
  html += `<line class="mid" x1="0" y1="${H / 2}" x2="${W}" y2="${H / 2}"/>`;
  review.marks.forEach((m, i) => {
    const r = review.results[i + 1];
    if (!MARK_COLOR[m] || !r) return;
    const x = ((i + 1) / n) * W, y = H * (1 - winProb(r.eval));
    html += `<circle class="dot" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.6" fill="${MARK_COLOR[m]}"/>`;
  });
  const ply = s.variation ? s.variation.base : s.ply;
  const cx = (ply / n) * W;
  html += `<line class="cursor" x1="${cx}" y1="0" x2="${cx}" y2="${H}"/>`;
  svg.innerHTML = html;
}

function renderSummary() {
  const s = app.study;
  const review = s.review;
  const stats = { white: { inaccuracy: 0, mistake: 0, blunder: 0, loss: 0, n: 0 },
                  black: { inaccuracy: 0, mistake: 0, blunder: 0, loss: 0, n: 0 } };
  review.marks.forEach((m, i) => {
    if (review.cpLoss[i] === null) return;
    const st = stats[moverIsWhite(i) ? "white" : "black"];
    if (st[m] !== undefined) st[m]++;
    st.loss += review.cpLoss[i];
    st.n++;
  });
  const h = s.headers || {};
  const row = (name, st) =>
    `<tr><td>${esc(name)}</td><td class="mark inaccuracy">${st.inaccuracy}</td><td class="mark mistake">${st.mistake}</td>` +
    `<td class="mark blunder">${st.blunder}</td><td>${st.n ? Math.round(st.loss / st.n) : "—"}</td></tr>`;
  $("reviewSummary").innerHTML =
    `<tr><th></th><th title="Inaccuracies">?!</th><th title="Mistakes">?</th><th title="Blunders">??</th>` +
    `<th title="Average centipawn loss per move (lower is better)">Avg loss</th></tr>` +
    row(h.White || "White", stats.white) + row(h.Black || "Black", stats.black);
}

function renderInsight() {
  const s = app.study;
  const review = s.review;
  const box = $("insight");
  const i = s.ply - 1;                      // the move that led to this position
  if (s.variation || i < 0 || !review.results[i + 1] || review.marks[i] === undefined) {
    box.hidden = true;
    return;
  }
  const before = review.results[i];
  const after = review.results[i + 1];
  const mark = review.marks[i];
  const played = moveLabel(i, s.mainSan[i], s.startFen);
  const best = before.san ? moveLabel(i, before.san, s.startFen) : null;
  const evals = `${compactEval(before.eval)} → ${compactEval(after.eval)}`;
  let html, cls;
  if (MARK_NAME[mark]) {
    cls = mark;
    html = `<b>${esc(played)}${MARK_SYMBOL[mark]}</b> is ${MARK_NAME[mark]} (${esc(evals)}).` +
      (best ? ` Best was <b>${esc(best)}</b> (${esc(compactEval(before.eval))}).` : "");
    if (before.pv_uci && before.pv_uci.length) html += `<br><button id="showBetter">Show the better line</button>`;
  } else if (mark === "best") {
    cls = "good";
    html = `<b>${esc(played)}</b> is the engine's top choice (${esc(compactEval(after.eval))}).`;
  } else if (mark === "book") {
    cls = "good";
    html = `<b>${esc(played)}</b> is opening theory.`;
  } else {
    cls = "good";
    html = `<b>${esc(played)}</b> is a good move (${esc(evals)}).` +
      (best ? ` The engine slightly preferred <b>${esc(best)}</b>.` : "");
  }
  const wb = wdlOf(before), wa = wdlOf(after);
  if (wb && wa) {
    const white = moverIsWhite(i);
    const who = white ? "White" : "Black";
    const win = (w) => (white ? w.w : w.l);
    html += `<div class="wdl-line">${who}'s chances: win ${win(wb)}%, draw ${wb.d}% → ` +
      `win ${win(wa)}%, draw ${wa.d}%</div>`;
  }
  box.className = "insight " + cls;
  box.innerHTML = html;
  box.hidden = false;
  const btn = $("showBetter");
  if (btn) {
    btn.onclick = () => {
      s.variation = { base: i, moves: before.pv_uci.slice(), sans: before.pv.slice(), idx: 1 };
      showStudyPosition();
    };
  }
}

// ---------------------------------------------------------- key moments
// After a game review: walk through the mistakes and blunders on the main board. For each
// one, the position before it shows the move played (red arrow) and the better move
// (green). "What happened" steps through the move and the opponent's best answer to it
// (blue); "The better line" plays out the engine's line instead.

const PIECE_NAME = { p: "pawn", n: "knight", b: "bishop", r: "rook", q: "queen", k: "king" };
const KM_MARKS = new Set(["mistake", "blunder"]);
const km = { on: false, list: [], k: 0, line: "happened", step: 0, frames: [], arrows: [], text: "" };

function kmMoments() {
  const s = app.study;
  if (!s || !s.review) return [];
  const side = $("kmSide").value;
  const out = [];
  s.review.marks.forEach((m, i) => {
    if (!KM_MARKS.has(m) || !s.review.results[i] || !s.review.results[i + 1]) return;
    const white = moverIsWhite(i);
    if (side === "white" && !white) return;
    if (side === "black" && white) return;
    out.push(i);
  });
  return out;
}

function renderMomentsBar() {
  const s = app.study;
  const review = s && s.review;
  const ready = review && !review.running && review.done > 1;
  $("kmBar").hidden = !ready || km.on;
  if (!ready) return;
  const list = kmMoments();
  $("kmStart").disabled = !list.length;
  $("kmChips").innerHTML = list.length
    ? list.map((i, k) => `<button class="${review.marks[i]}" data-k="${k}">` +
        `${esc(moveLabel(i, s.mainSan[i], s.startFen))}${MARK_SYMBOL[review.marks[i]]}</button>`).join("")
    : `<span class="none">No mistakes or blunders for this side. Nice!</span>`;
}

// A short sentence about a move: what it takes, and whether it checks or mates.
function describeCapture(fen, uci, san) {
  const pieces = parseFen(fen);
  let target = pieces[uci.slice(2, 4)];
  if (!target && (pieces[uci.slice(0, 2)] || "").toLowerCase() === "p" && uci[0] !== uci[2]) target = "p"; // en passant
  const parts = [];
  if (target) parts.push(`taking the ${PIECE_NAME[target.toLowerCase()]} on ${uci.slice(2, 4)}`);
  if (san.endsWith("#")) parts.push("checkmate");
  else if (san.endsWith("+")) parts.push("with check");
  return parts.join(", ");
}

// On narrow screens the walkthrough sits right under the board, where you are looking;
// on wide ones it stays in the review card beside the board.
const KM_NARROW = window.matchMedia("(max-width: 1239px)");
function placeMomentsPanel() {
  const panel = $("kmPanel");
  if (KM_NARROW.matches) $("boardNav").after(panel);
  else $("kmBar").after(panel);
}
KM_NARROW.addEventListener("change", placeMomentsPanel);

async function kmOpen(k) {
  const s = app.study;
  km.list = kmMoments();
  if (!km.list.length) return;
  placeMomentsPanel();
  // Looking at one side's mistakes: see the board from that side.
  const side = $("kmSide").value;
  if (side !== "both") app.flipped = side === "black";
  km.on = true;
  km.k = Math.max(0, Math.min(k, km.list.length - 1));
  km.line = "happened";
  km.step = 0;
  $("kmPanel").hidden = false;
  $("kmBar").hidden = true;
  $("insight").hidden = true;
  await kmBuild();
  kmShow();
}

function kmClose() {
  if (!km.on) return;
  km.on = false;
  km.arrows = [];
  $("kmPanel").hidden = true;
  if (app.study) {
    renderMomentsBar();
    renderInsight();
  }
  renderArrows();
}

// Frames: {ply, variation, arrows, cap} for both lines of the current moment.
async function kmBuild() {
  const s = app.study;
  const review = s.review;
  const i = km.list[km.k];
  const before = review.results[i];
  const after = review.results[i + 1];
  const played = s.mainline[i];
  const playedLabel = moveLabel(i, s.mainSan[i], s.startFen);
  const arrow = (uci, kind) => (uci ? [{ uci, kind }] : []);
  const happened = [
    { ply: i, variation: null, arrows: arrow(played, "played").concat(arrow(before.move, "better")),
      cap: "Before the move: red was played, green was better" },
    { ply: i + 1, variation: null, arrows: arrow(after.move, "reply"), cap: playedLabel },
  ];
  // The opponent's best answer, as a line off the main line.
  const punish = (after.pv_uci || []).slice(0, 4);
  punish.forEach((_, j) => {
    const next = punish[j + 1];
    happened.push({ ply: i + 1, variation: { base: i + 1, moves: punish.slice(), sans: (after.pv || []).slice(), idx: j + 1 },
                    arrows: arrow(next, j % 2 ? "reply" : "played"),
                    cap: moveLabel(i + 1 + j, (after.pv || [])[j] || "…", s.startFen) + (j === 0 ? " (the best answer)" : "") });
  });
  const best = (before.pv_uci || []).slice(0, 5);
  const better = [{ ply: i, variation: null, arrows: arrow(before.move, "better"), cap: "The better move (green)" }];
  best.forEach((_, j) => {
    const next = best[j + 1];
    better.push({ ply: i, variation: { base: i, moves: best.slice(), sans: (before.pv || []).slice(), idx: j + 1 },
                  arrows: arrow(next, j % 2 ? "better" : "reply"),
                  cap: moveLabel(i + j, (before.pv || [])[j] || "…", s.startFen) });
  });
  km.frames = { happened, better };

  // The words. The captures need the positions, from the server.
  const mark = review.marks[i];
  const white = moverIsWhite(i);
  const me = white ? "White" : "Black", them = white ? "Black" : "White";
  let fenBefore = null, fenAfter = null;
  try {
    const [a, b] = await Promise.all([
      api("/api/state", { fen: s.startFen, moves: s.mainline.slice(0, i) }),
      api("/api/state", { fen: s.startFen, moves: s.mainline.slice(0, i + 1) }),
    ]);
    fenBefore = a.fen; fenAfter = b.fen;
  } catch (_) { /* the text then leaves out what is captured */ }
  // Chances on the same scale as the review graph (Lichess's curve): 50% is level.
  const chance = (r) => Math.round(100 * (white ? winProb(r.eval) : 1 - winProb(r.eval)));
  let html = `<span class="played">${esc(playedLabel)}${MARK_SYMBOL[mark]}</span> is ${MARK_NAME[mark]}.` +
    ` ${me}'s chances go from ${chance(before)}% to ${chance(after)}%.`;
  if (after.san && after.move) {
    const how = fenAfter ? describeCapture(fenAfter, after.move, after.san) : "";
    html += ` It allows <span class="reply">${esc(moveLabel(i + 1, after.san, s.startFen))}</span>` +
      (how ? `, ${esc(how)}` : "") + ".";
    if (s.mainline[i + 1] && s.mainline[i + 1] !== after.move) html += ` (${them} missed it in the game.)`;
  }
  if (before.san && before.move) {
    const how = fenBefore ? describeCapture(fenBefore, before.move, before.san) : "";
    html += ` Better was <span class="better">${esc(moveLabel(i, before.san, s.startFen))}</span>` +
      (how ? `, ${esc(how)}` : "") + ".";
  }
  km.text = html;
}

function kmShow() {
  const s = app.study;
  const frames = km.frames[km.line];
  km.step = Math.max(0, Math.min(km.step, frames.length - 1));
  const f = frames[km.step];
  const i = km.list[km.k];
  $("kmPanel").className = "km-panel " + s.review.marks[i];
  $("kmCount").textContent = `Moment ${km.k + 1} of ${km.list.length}`;
  $("kmText").innerHTML = km.text;
  $("kmHappened").classList.toggle("active", km.line === "happened");
  $("kmBetter").classList.toggle("active", km.line === "better");
  $("kmBetter").disabled = km.frames.better.length < 2;
  $("kmCap").textContent = f.cap;
  $("kmBack").disabled = km.step === 0;
  $("kmFwd").disabled = km.step >= frames.length - 1;
  $("kmPrev").disabled = km.k === 0;
  $("kmNext").disabled = km.k >= km.list.length - 1;
  km.arrows = f.arrows;
  s.ply = f.ply;
  s.variation = f.variation ? { ...f.variation, moves: f.variation.moves.slice(), sans: f.variation.sans.slice() } : null;
  showStudyPosition();
}

async function kmGoMoment(k) {
  km.k = k;
  km.line = "happened";
  km.step = 0;
  await kmBuild();
  kmShow();
}

$("kmStart").onclick = () => kmOpen(0);
$("kmChips").onclick = (e) => { const b = e.target.closest("button[data-k]"); if (b) kmOpen(Number(b.dataset.k)); };
$("kmSide").onchange = () => { localStorage.setItem("gambit.kmSide", $("kmSide").value); renderMomentsBar(); };
$("kmSide").value = localStorage.getItem("gambit.kmSide") || "both";
$("kmClose").onclick = kmClose;
$("kmHappened").onclick = () => { km.line = "happened"; km.step = 0; kmShow(); };
$("kmBetter").onclick = () => { km.line = "better"; km.step = 0; kmShow(); };
$("kmBack").onclick = () => { km.step--; kmShow(); };
$("kmFwd").onclick = () => { km.step++; kmShow(); };
$("kmPrev").onclick = () => kmGoMoment(km.k - 1);
$("kmNext").onclick = () => kmGoMoment(km.k + 1);

// ----------------------------------------------------------- user moves

function tryMove(from, to) {
  const candidates = app.pos.legal.filter((u) => u.startsWith(from + to));
  if (!candidates.length) return false;
  if (candidates.length > 1) {
    showPromotion(candidates, from);
    return true;
  }
  playUserMove(candidates[0]);
  return true;
}

function playUserMove(uci) {
  app.selected = null;
  if (app.mode === "puzzle") {
    puzzleMove(uci);
    return;
  }
  if (app.mode === "study") {
    studyMove(uci);
    return;
  }
  app.token++;
  app.moves.push(uci);
  afterPlayMove();
}

function showPromotion(candidates, from) {
  const box = $("promo");
  box.innerHTML = "";
  const white = colorOf(parseFen(app.pos.fen)[from]) === "white";
  for (const piece of ["q", "r", "b", "n"]) {
    const uci = candidates.find((u) => u.endsWith(piece));
    if (!uci) continue;
    const btn = document.createElement("button");
    btn.innerHTML = `<span class="piece ${white ? "w" : "b"}">${GLYPH[piece]}${TEXT_STYLE}</span>`;
    btn.onclick = () => { box.hidden = true; playUserMove(uci); };
    box.appendChild(btn);
  }
  box.onclick = (e) => { if (e.target === box) { box.hidden = true; app.selected = null; renderBoard(); } };
  box.hidden = false;
}

function canMovePiece(sq) {
  if (app.thinking || !app.pos || app.pos.status.over) return false;
  const p = parseFen(app.pos.fen)[sq];
  if (!p || colorOf(p) !== turnOf()) return false;
  if (app.mode === "puzzle") return pz.state === "solving" && !pz.busy && turnOf() === pz.color;
  return app.mode === "study" || turnOf() === app.player;
}

// ------------------------------------------------------- mouse and touch

let drag = null;

function squareFromPoint(x, y) {
  const el = document.elementFromPoint(x, y);
  const sq = el && el.closest(".sq");
  return sq ? sq.dataset.sq : null;
}

$("board").addEventListener("pointerdown", (e) => {
  const sqEl = e.target.closest(".sq");
  if (!sqEl || !app.pos) return;
  const sq = sqEl.dataset.sq;
  if (app.selected && app.selected !== sq && tryMove(app.selected, sq)) return;
  if (!canMovePiece(sq)) {
    app.selected = null;
    renderBoard();
    return;
  }
  app.selected = sq;
  renderBoard();
  const pieceEl = $("board").querySelector(`[data-sq="${sq}"] .piece`);
  if (!pieceEl) return;
  const ghost = pieceEl.cloneNode(true);
  ghost.classList.add("drag-ghost");
  ghost.style.left = e.clientX + "px";
  ghost.style.top = e.clientY + "px";
  document.body.appendChild(ghost);
  pieceEl.classList.add("dragging");
  drag = { from: sq, ghost, pieceEl, moved: false };
  e.preventDefault();
});

window.addEventListener("pointermove", (e) => {
  if (!drag) return;
  drag.moved = true;
  drag.ghost.style.left = e.clientX + "px";
  drag.ghost.style.top = e.clientY + "px";
});

window.addEventListener("pointerup", (e) => {
  if (!drag) return;
  const { from, ghost, pieceEl, moved } = drag;
  drag = null;
  ghost.remove();
  pieceEl.classList.remove("dragging");
  if (!moved) return;            // a plain click keeps the piece selected
  const to = squareFromPoint(e.clientX, e.clientY);
  if (to && to !== from) tryMove(from, to);
});

// ------------------------------------------------------------------ tabs

function setMode(mode) {
  if (mode === app.mode) return;
  if (app.mode === "study") kmClose();
  app.token++;
  app.thinking = false;
  clearTimeout(app.analyzeTimer);
  app.selected = null;
  if (app.mode === "play") {
    app.playView = { startFen: app.startFen, moves: app.moves.slice(), flipped: app.flipped,
                     lastEval: app.lastEval, lastInfo: app.lastInfo };
  } else if (app.mode === "puzzle") {
    leavePuzzle();
  } else {
    app.studyFlipped = app.flipped;
  }
  app.mode = mode;
  $("tabPlay").classList.toggle("active", mode === "play");
  $("tabPuzzle").classList.toggle("active", mode === "puzzle");
  $("tabStudy").classList.toggle("active", mode === "study");
  $("playPanel").hidden = mode !== "play";
  $("puzzlePanel").hidden = mode !== "puzzle";
  $("studyPanel").hidden = mode !== "study";
  $("boardNav").hidden = mode !== "study";
  $("reviewCard").hidden = mode !== "study";
  $("statsCard").hidden = mode !== "study";
  app.arrows = [];
  if (mode === "study") {
    if (!app.study) app.study = newStudy();
    app.flipped = app.studyFlipped;
    renderInfo(null);
    showStudyPosition();
  } else if (mode === "puzzle") {
    enterPuzzle();
  } else {
    const pv = app.playView;
    app.startFen = pv.startFen;
    app.moves = pv.moves;
    app.flipped = pv.flipped;
    app.lastEval = pv.lastEval;
    renderInfo(pv.lastInfo);
    renderVariation();
    refresh().then((ok) => { if (ok && engineToMove()) engineMove(); });
  }
}

$("tabPlay").onclick = () => setMode("play");
$("tabStudy").onclick = () => setMode("study");
$("tabPuzzle").onclick = () => setMode("puzzle");

// ------------------------------------------------------- play controls

$("newGame").onclick = () => newGame();

$("level").oninput = (e) => {
  app.level = Number(e.target.value);
  localStorage.setItem("gambit.level", app.level);
  renderControls();
};

$("flip").onclick = () => { app.flipped = !app.flipped; render(); };

$("undo").onclick = () => {
  app.token++;
  app.thinking = false;
  if (!app.moves.length) return;
  app.moves.pop();
  // Go back to the last position where it was the player's move.
  const startTurn = blackStarts(app.startFen) ? "black" : "white";
  const turnAfter = (n) => (n % 2 === 0 ? startTurn : startTurn === "white" ? "black" : "white");
  while (app.moves.length && turnAfter(app.moves.length) !== app.player) app.moves.pop();
  app.arrows = [];
  refresh().then((ok) => { if (ok && engineToMove()) engineMove(); });
};

$("hint").onclick = async () => {
  $("hint").disabled = true;
  try {
    const a = await analyzeNow("hint", 1.5);
    if (a) $("status").textContent = `Hint: ${a.san}`;
  } finally {
    renderControls();
  }
};

$("studyThis").onclick = () => {
  if (!app.moves.length) return;
  const gambit = `Gambit (level ${app.level})`;
  const result = app.pos.status.result || "*";
  stopReview();
  app.study = newStudy({
    headers: {
      White: app.player === "white" ? "You" : gambit,
      Black: app.player === "black" ? "You" : gambit,
      Event: "Game vs Gambit",
      Result: result,
    },
    fen: app.startFen,
    moves: app.moves.slice(),
    san: app.pos.san.slice(),
    ply: app.moves.length,
    error: null,
  });
  stopLive();
  app.games = [];
  renderPicker();
  app.studyFlipped = app.flipped;
  setMode("study");
};

// ------------------------------------------------------ study controls

$("navFirst").onclick = () => goTo(0);
$("navPrev").onclick = navPrev;
$("navNext").onclick = navNext;
$("navLast").onclick = () => goTo(app.study.mainline.length);
$("studyFlip").onclick = () => { app.flipped = !app.flipped; render(); };
$("backToGame").onclick = () => {
  const s = app.study;
  if (!s.variation) return;
  s.ply = s.variation.base;
  s.variation = null;
  showStudyPosition();
};
$("engineOn").onchange = () => scheduleAnalysis();
$("reviewBtn").onclick = runReview;
$("gamePicker").onchange = (e) => openGame(Number(e.target.value));
$("loadPgn").onclick = async () => {
  $("pgnError").textContent = "";
  const text = $("pgnInput").value.trim();
  if (looksLikeFen(text) && !text.includes("\n")) {     // a position, not a game
    $("fenInput").value = text;
    $("loadFen").click();
    return;
  }
  const err = await loadPgnText($("pgnInput").value);
  if (err) $("pgnError").textContent = err;
};

$("fileList").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-del]");
  if (del) {
    const f = libLoad().find((x) => x.id === del.dataset.del);
    if (f && confirm(`Remove "${f.name}" from this browser?`)) libRemove(f.id);
    return;
  }
  const li = e.target.closest("[data-file]");
  const f = li && libLoad().find((x) => x.id === li.dataset.file);
  if (!f) return;
  $("pgnError").textContent = "";
  const err = await loadPgnText(f.text, { save: false, fileId: f.id });
  if (err) $("pgnError").textContent = err;
});

// Drag PGN files anywhere onto the page.
let dragDepth = 0;
const hasFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
window.addEventListener("dragenter", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragDepth++;
  document.body.classList.add("dragging");
});
window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener("dragleave", (e) => {
  if (!hasFiles(e)) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) document.body.classList.remove("dragging");
});
window.addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragDepth = 0;
  document.body.classList.remove("dragging");
  handleFiles(e.dataTransfer.files);
});

$("topMoves").addEventListener("click", (e) => {
  const li = e.target.closest("[data-uci]");
  if (li && app.mode === "study" && app.pos && app.pos.legal.includes(li.dataset.uci)) studyMove(li.dataset.uci);
});
$("liveBrowse").onclick = browseBroadcasts;
$("tourPicker").onchange = (e) => { if (e.target.value) openTour(e.target.value); };
$("roundPicker").onchange = (e) => openRound(e.target.value);
$("liveOpen").onclick = async () => {
  const url = $("liveUrl").value.trim();
  if (!url) return;
  $("liveError").textContent = "";
  try {
    const r = await apiGet(`/api/lichess/resolve?url=${encodeURIComponent(url)}`);
    await openTour(r.tourId, r.roundId, r.gameId);
  } catch (err) {
    $("liveError").textContent = err.message;
  }
};
$("liveUrl").addEventListener("keydown", (e) => { if (e.key === "Enter") $("liveOpen").click(); });
setInterval(renderLiveStatus, 5000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && app.live && !app.live.finished) pollLive();
});

$("pgnFile").onchange = (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  handleFiles(files);
};

$("moves").addEventListener("click", (e) => {
  const mv = e.target.closest("[data-ply]");
  if (mv && app.mode === "study") goTo(Number(mv.dataset.ply));
});

$("variationLine").addEventListener("click", (e) => {
  const vm = e.target.closest("[data-vidx]");
  if (!vm || !app.study.variation) return;
  app.study.variation.idx = Number(vm.dataset.vidx);
  showStudyPosition();
});

$("graph").addEventListener("click", (e) => {
  const s = app.study;
  if (!s || !s.mainline.length) return;
  const rect = e.currentTarget.getBoundingClientRect();
  goTo(Math.round(((e.clientX - rect.left) / rect.width) * s.mainline.length));
});

document.addEventListener("keydown", (e) => {
  if (!$("editor").hidden) {
    if (e.key === "Escape") closeEditor();
    return;
  }
  if (app.mode !== "study" || e.target.closest("input, textarea, select")) return;
  if (km.on) {
    const kmKeys = {
      ArrowLeft: () => { if (!$("kmBack").disabled) $("kmBack").click(); },
      ArrowRight: () => { if (!$("kmFwd").disabled) $("kmFwd").click(); },
      ArrowUp: () => { if (!$("kmPrev").disabled) $("kmPrev").click(); },
      ArrowDown: () => { if (!$("kmNext").disabled) $("kmNext").click(); },
      Escape: kmClose,
    };
    if (kmKeys[e.key]) {
      e.preventDefault();
      kmKeys[e.key]();
      return;
    }
  }
  const keys = {
    ArrowLeft: navPrev,
    ArrowRight: navNext,
    ArrowUp: () => goTo(0),
    Home: () => goTo(0),
    ArrowDown: () => goTo(app.study.mainline.length),
    End: () => goTo(app.study.mainline.length),
  };
  if (keys[e.key]) {
    e.preventDefault();
    keys[e.key]();
  }
});

// ----------------------------------------------------------- shared

$("showEval").onchange = (e) => {
  app.showEval = e.target.checked;
  localStorage.setItem("gambit.showEval", app.showEval ? "1" : "0");
  renderEval();
  renderInfo(app.lastInfo);
};

$("copyPgn").onclick = () => navigator.clipboard.writeText(app.pos.pgn);
$("copyFen").onclick = () => navigator.clipboard.writeText(app.pos.fen);

// A FEN's first field is the board: eight ranks of pieces and digits split by "/".
const looksLikeFen = (text) => /^[1-8pnbrqkPNBRQK]+(\/[1-8pnbrqkPNBRQK]+){7}$/.test(text.trim().split(/\s+/)[0] || "");

// Moves or a PGN pasted where a FEN was expected (or the other way round): open what it is.
async function loadPastedGame(text, errorBox) {
  if (app.mode !== "study") setMode("study");
  const err = await loadPgnText(text);
  if (err) errorBox.textContent = `That isn't a FEN, and it couldn't be read as moves either: ${err}`;
}

$("loadFen").onclick = async () => {
  const fen = $("fenInput").value.trim();
  $("fenError").textContent = "";
  if (!fen) return;
  if (!looksLikeFen(fen)) {
    await loadPastedGame(fen, $("fenError"));
    if (!$("fenError").textContent) $("fenInput").value = "";
    return;
  }
  try {
    await api("/api/state", { fen, moves: [] });
  } catch (err) {
    $("fenError").textContent = err.message;
    return;
  }
  if (app.mode === "study") {
    stopReview();
    stopLive();
    app.study = newStudy();
    app.study.startFen = fen;
    showStudyPosition();
  } else {
    newGame(fen);
  }
};

// ------------------------------------------- positions from images and PDFs
// Screenshots, photos and PDF pages go to /api/recognize, which reads the board with
// Claude's vision. The result always opens in the editor first, so you can check it
// and fix any square before analysing.

const IMAGE_MAX_EDGE = 1568;                 // larger images are scaled down by the API anyway
const IMAGE_MAX_BYTES = 4.5 * 1024 * 1024;
const PDF_MAX_BYTES = 15 * 1024 * 1024;
const PALETTE = ["K", "Q", "R", "B", "N", "P", "", "k", "q", "r", "b", "n", "p"];
const features = { recognize: null };

const isPdf = (f) => f.type === "application/pdf" || /\.pdf$/i.test(f.name || "");
const isImage = (f) => (f.type || "").startsWith("image/") || /\.(png|jpe?g|webp|gif|heic|heif)$/i.test(f.name || "");
const isVisualFile = (f) => isPdf(f) || isImage(f);

function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",")[1]);
    r.onerror = () => reject(new Error("could not read the file"));
    r.readAsDataURL(blob);
  });
}

function loadImage(blob) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => resolve({ img, url });
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("this browser cannot open that image. Save it as PNG or JPEG and try again"));
    };
    img.src = url;
  });
}

const canvasBlob = (canvas, type, q) => new Promise((res) => canvas.toBlob(res, type, q));

// Any image the browser can open (including HEIC in Safari) -> a PNG or JPEG the API accepts,
// at most IMAGE_MAX_EDGE pixels on the long side.
async function prepareImage(file) {
  const { img, url } = await loadImage(file);
  const w = img.naturalWidth, h = img.naturalHeight;
  const scale = Math.min(1, IMAGE_MAX_EDGE / Math.max(w, h));
  const okType = ["image/png", "image/jpeg", "image/webp", "image/gif"].includes(file.type);
  if (okType && scale === 1 && file.size <= IMAGE_MAX_BYTES) return { blob: file, type: file.type, url };
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(w * scale);
  canvas.height = Math.round(h * scale);
  canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
  let blob = await canvasBlob(canvas, "image/png");
  let type = "image/png";
  if (!blob || blob.size > IMAGE_MAX_BYTES) {
    blob = await canvasBlob(canvas, "image/jpeg", 0.92);
    type = "image/jpeg";
  }
  return { blob, type, url };
}

async function recognizeFile(file) {
  if (app.mode !== "study") setMode("study");
  if (features.recognize === false) {
    $("pgnError").textContent = "Reading boards from images is not switched on for this server. " +
      "Use “Set up a position” to place the pieces by hand.";
    openEditor({ fen: app.pos ? app.pos.fen : START_FEN, flipped: app.flipped });
    return;
  }
  let data, type, previewUrl = null;
  try {
    if (isPdf(file)) {
      if (file.size > PDF_MAX_BYTES) throw new Error("PDF over 15 MB: export just the pages with the diagram");
      data = await blobToBase64(file);
      type = "application/pdf";
    } else {
      const prepared = await prepareImage(file);
      data = await blobToBase64(prepared.blob);
      type = prepared.type;
      previewUrl = prepared.url;
    }
  } catch (err) {
    $("pgnError").textContent = `${file.name || "Image"}: ${err.message}`;
    return;
  }
  const token = ++editor.token;
  openEditor({ fen: "8/8/8/8/8/8/8/8 w - - 0 1", preview: previewUrl, busy: true,
               name: file.name || "pasted screenshot" });
  try {
    const res = await api("/api/recognize", { data, media_type: type });
    if (token !== editor.token) return;
    showBoards(res.boards);
  } catch (err) {
    if (token !== editor.token) return;
    editor.busy = false;
    $("edStatus").innerHTML = `<span class="error">${esc(err.message)}</span> You can still place the pieces by hand.`;
    renderEditor();
  }
}

// ------------------------------------------------------------ position editor

const editor = { squares: {}, turn: "w", castle: "", tool: "K", flipped: false, boards: [],
                 token: 0, busy: false, label: "", source: "" };

function fenToEditor(fen) {
  const parts = fen.split(" ");
  editor.squares = parseFen(fen);
  editor.turn = parts[1] === "b" ? "b" : "w";
  editor.castle = parts[2] && parts[2] !== "-" ? parts[2] : "";
}

// Castling only where king and rook still stand on their squares.
function possibleCastling() {
  const sq = editor.squares, out = [];
  if (sq.e1 === "K") { if (sq.h1 === "R") out.push("K"); if (sq.a1 === "R") out.push("Q"); }
  if (sq.e8 === "k") { if (sq.h8 === "r") out.push("k"); if (sq.a8 === "r") out.push("q"); }
  return out;
}

function editorFen() {
  const rows = [];
  for (let r = 8; r >= 1; r--) {
    let row = "", empty = 0;
    for (const f of "abcdefgh") {
      const p = editor.squares[f + r];
      if (!p) { empty++; continue; }
      if (empty) { row += empty; empty = 0; }
      row += p;
    }
    rows.push(row + (empty || ""));
  }
  const allowed = possibleCastling();
  const castle = [...editor.castle].filter((c) => allowed.includes(c)).join("") || "-";
  return `${rows.join("/")} ${editor.turn} ${castle} - 0 1`;
}

function editorProblems() {
  const all = Object.entries(editor.squares);
  const count = (p) => all.filter(([, x]) => x === p).length;
  const out = [];
  if (count("K") !== 1) out.push(count("K") ? "White has more than one king" : "White needs a king");
  if (count("k") !== 1) out.push(count("k") ? "Black has more than one king" : "Black needs a king");
  if (all.some(([sq, p]) => p.toLowerCase() === "p" && (sq[1] === "1" || sq[1] === "8"))) {
    out.push("pawns cannot stand on the first or last rank");
  }
  if (count("P") > 8 || count("p") > 8) out.push("a side has more than 8 pawns");
  return out;
}

function renderEditor() {
  const board = $("edBoard");
  board.innerHTML = "";
  for (let y = 0; y < 8; y++) {
    for (let x = 0; x < 8; x++) {
      const f = editor.flipped ? 7 - x : x;
      const r = editor.flipped ? y : 7 - y;
      const sq = "abcdefgh"[f] + (r + 1);
      const el = document.createElement("div");
      el.className = "sq " + ((f + r) % 2 ? "light" : "dark");
      el.dataset.sq = sq;
      if (x === 0) el.insertAdjacentHTML("beforeend", `<span class="coord rank">${r + 1}</span>`);
      if (y === 7) el.insertAdjacentHTML("beforeend", `<span class="coord file">${"abcdefgh"[f]}</span>`);
      const p = editor.squares[sq];
      if (p) el.insertAdjacentHTML("beforeend",
        `<span class="piece ${colorOf(p) === "white" ? "w" : "b"}">${GLYPH[p.toLowerCase()]}${TEXT_STYLE}</span>`);
      board.appendChild(el);
    }
  }
  board.classList.toggle("busy", editor.busy);
  $("edPalette").innerHTML = PALETTE.map((p) => {
    const label = p ? `<span class="piece ${colorOf(p) === "white" ? "w" : "b"}">${GLYPH[p.toLowerCase()]}${TEXT_STYLE}</span>` : "⌫";
    const title = p ? `${colorOf(p) === "white" ? "White" : "Black"} ${{ k: "king", q: "queen", r: "rook", b: "bishop", n: "knight", p: "pawn" }[p.toLowerCase()]}` : "Eraser";
    return `<button class="pal${editor.tool === p ? " active" : ""}" data-p="${p}" title="${title}" aria-label="${title}">${label}</button>`;
  }).join("");
  $("edTurn").value = editor.turn;
  const allowed = possibleCastling();
  document.querySelectorAll("#editor [data-c]").forEach((box) => {
    box.disabled = !allowed.includes(box.dataset.c);
    box.checked = !box.disabled && editor.castle.includes(box.dataset.c);
  });
  const problems = editorProblems();
  $("edWarn").innerHTML = problems.length ? `<span class="error">Fix before analysing: ${esc(problems.join("; "))}.</span>` : "";
  $("edUse").disabled = editor.busy || problems.length > 0;
}

function openEditor({ fen, preview = null, busy = false, name = "", flipped = false }) {
  editor.busy = busy;
  editor.boards = [];
  editor.flipped = flipped;
  editor.source = name;
  editor.label = name ? `Position from ${name}` : "Set-up position";
  fenToEditor(fen);
  const img = $("edPreview");
  if (img.dataset.url) URL.revokeObjectURL(img.dataset.url);
  img.hidden = !preview;
  img.dataset.url = preview || "";
  if (preview) img.src = preview; else img.removeAttribute("src");
  $("edBoards").hidden = true;
  $("editorTitle").textContent = name ? "Check the position" : "Set up a position";
  $("edStatus").innerHTML = busy
    ? `<span class="spinner"></span> Reading the board from ${esc(name)}… this takes a few seconds.`
    : name ? "" : "Pick a piece below, then click squares to place it. Click again (or use ⌫) to remove.";
  $("editor").hidden = false;
  document.body.classList.add("modal-open");
  renderEditor();
}

function showBoards(boards) {
  editor.busy = false;
  editor.boards = boards;
  const pick = $("edBoards");
  pick.hidden = boards.length < 2;
  pick.innerHTML = boards.map((b, i) => `<option value="${i}">${i + 1}. ${esc(b.label)}</option>`).join("");
  useBoard(0);
}

function useBoard(i) {
  const b = editor.boards[i];
  fenToEditor(b.fen);
  editor.flipped = !b.white_at_bottom;
  editor.label = `Position from ${editor.source}` + (editor.boards.length > 1 ? ` (${b.label})` : "");
  const notes = [];
  notes.push(b.confidence === "high" ? "Read with high confidence." :
             `Read with ${b.confidence} confidence: compare it square by square with your image.`);
  if (!b.side_known) notes.push("The image does not show whose move it is, so check “To move”.");
  if (b.notes) notes.push(b.notes);
  if (b.warnings.length) notes.push(`Problems found: ${b.warnings.join("; ")}.`);
  $("edStatus").innerHTML = `<strong>Check the board against your image</strong> and fix any square before analysing. ` +
    esc(notes.join(" "));
  renderEditor();
}

function closeEditor() {
  editor.token++;
  editor.busy = false;
  $("editor").hidden = true;
  document.body.classList.remove("modal-open");
}

async function useEditorPosition() {
  const fen = editorFen();
  try {
    await api("/api/state", { fen, moves: [] });
  } catch (err) {
    $("edWarn").innerHTML = `<span class="error">${esc(err.message)}. Check that the side not to move is not in check.</span>`;
    return;
  }
  const flipped = editor.flipped;
  const note = editor.label;
  closeEditor();
  if (app.mode !== "study") setMode("study");
  stopReview();
  stopLive();
  app.games = [];
  app.currentFileId = null;
  renderPicker();
  renderLibrary();
  app.study = newStudy();
  app.study.startFen = fen;
  app.study.note = note;
  app.flipped = flipped;
  showStudyPosition();
}

$("edBoard").addEventListener("click", (e) => {
  const el = e.target.closest("[data-sq]");
  if (!el || editor.busy) return;
  const sq = el.dataset.sq;
  if (!editor.tool || editor.squares[sq] === editor.tool) delete editor.squares[sq];
  else editor.squares[sq] = editor.tool;
  renderEditor();
});
$("edBoard").addEventListener("contextmenu", (e) => {
  const el = e.target.closest("[data-sq]");
  if (!el || editor.busy) return;
  e.preventDefault();
  delete editor.squares[el.dataset.sq];
  renderEditor();
});
$("edPalette").addEventListener("click", (e) => {
  const b = e.target.closest("[data-p]");
  if (!b) return;
  editor.tool = b.dataset.p;
  renderEditor();
});
$("edTurn").onchange = (e) => { editor.turn = e.target.value; renderEditor(); };
document.querySelectorAll("#editor [data-c]").forEach((box) => {
  box.onchange = () => {
    const c = box.dataset.c;
    editor.castle = box.checked ? editor.castle + c : editor.castle.replace(c, "");
    renderEditor();
  };
});
$("edBoards").onchange = (e) => useBoard(Number(e.target.value));
$("edFlip").onclick = () => { editor.flipped = !editor.flipped; renderEditor(); };
$("edClear").onclick = () => { editor.squares = {}; editor.castle = ""; renderEditor(); };
$("edStart").onclick = () => { fenToEditor(START_FEN); renderEditor(); };
$("edUse").onclick = useEditorPosition;
$("edCancel").onclick = closeEditor;
$("edClose").onclick = closeEditor;
$("editor").addEventListener("click", (e) => { if (e.target.id === "editor") closeEditor(); });
$("setupBtn").onclick = () => {
  // Start from the position on the board, so it is easy to tweak.
  openEditor({ fen: app.pos ? app.pos.fen : START_FEN, flipped: app.flipped });
};

// Paste a screenshot (on a Mac, ⌘⇧⌃4 copies a screenshot to the clipboard).
window.addEventListener("paste", (e) => {
  const t = e.target;
  if (t && (t.tagName === "TEXTAREA" || (t.tagName === "INPUT" && t.type !== "file"))) return;
  const item = [...(e.clipboardData ? e.clipboardData.items : [])].find((i) => i.kind === "file" && i.type.startsWith("image/"));
  if (!item) return;
  e.preventDefault();
  const file = item.getAsFile();
  if (file) recognizeFile(file);
});

apiGet("/api/features").then((f) => {
  features.recognize = !!f.recognize;
  features.explorer = !!f.explorer;
  if (!f.recognize) $("imageNote").textContent = "Reading screenshots is off on this server.";
}).catch(() => {});

// ------------------------------------------- game statistics (Lichess explorer)
// How often each move was played here, and how those games ended: in master games or
// in rated Lichess games. These are real results, unlike the engine's chances.

const STATS_SHOWN = 8;
const stats = { db: localStorage.getItem("gambit.statsDb") || "masters", cache: new Map(), timer: null, token: 0 };

function scheduleStats() {
  clearTimeout(stats.timer);
  if (app.mode !== "study" || !app.pos) return;
  const fen = app.pos.fen;
  const key = stats.db + "|" + fen;
  const hit = stats.cache.get(key);
  if (hit) return renderStats(hit);
  $("statsMoves").classList.add("stale");
  const token = ++stats.token;
  stats.timer = setTimeout(async () => {
    try {
      const data = await apiGet(`/api/explorer?db=${stats.db}&fen=${encodeURIComponent(fen)}`);
      stats.cache.set(key, data);
      if (stats.cache.size > 1000) stats.cache.delete(stats.cache.keys().next().value);
      if (token === stats.token) renderStats(data);
    } catch (err) {
      if (token === stats.token) renderStats({ error: err.message });
    }
  }, 300);
}

function renderStats(data) {
  $("dbMasters").classList.toggle("active", stats.db === "masters");
  $("dbLichess").classList.toggle("active", stats.db === "lichess");
  const list = $("statsMoves");
  list.classList.remove("stale");
  if (data.error) {
    $("statsHead").innerHTML = `<span class="muted">${esc(data.error)}</span>`;
    list.innerHTML = "";
    return;
  }
  const where = stats.db === "masters" ? "master games" : "rated Lichess games (1800+)";
  if (!data.games) {
    $("statsHead").innerHTML = `<span class="muted">No ${where} reached this position.</span>`;
    list.innerHTML = "";
    return;
  }
  const name = data.opening ? `<div class="stats-opening">${esc(data.opening.eco)} ${esc(data.opening.name)}</div>` : "";
  $("statsHead").innerHTML = name +
    `<div class="muted" title="How often each move was played here, and how those games ended">${data.games.toLocaleString()} ${where}</div>`;
  const click = app.mode === "study" ? "clickable" : "";
  list.innerHTML = data.moves.slice(0, STATS_SHOWN).map((m) => {
    const p = m.pct;
    const label = moveLabel(app.moves.length, m.san, app.startFen);
    const tip = `${m.games.toLocaleString()} games · White won ${p.w}% · drawn ${p.d}% · Black won ${p.b}%` +
      (m.rating ? ` · average rating ${m.rating}` : "");
    return `<li class="${click}" data-uci="${esc(m.uci)}" title="${esc(tip)}">` +
      `<span class="st-san">${esc(label)}</span>` +
      `<span class="st-games">${fmtGames(m.games)}<small>${m.share}%</small></span>` +
      `<div>${wdlBar({ w: p.w, d: p.d, l: p.b }, true)}</div></li>`;
  }).join("");
}

function fmtGames(n) {
  if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + "M";
  if (n >= 1e4) return Math.round(n / 1e3) + "k";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return String(n);
}

function setStatsDb(db) {
  if (db === stats.db) return;
  stats.db = db;
  localStorage.setItem("gambit.statsDb", db);
  scheduleStats();
}
$("dbMasters").onclick = () => setStatsDb("masters");
$("dbLichess").onclick = () => setStatsDb("lichess");
$("statsMoves").addEventListener("click", (e) => {
  const li = e.target.closest("[data-uci]");
  if (li && app.mode === "study" && app.pos && app.pos.legal.includes(li.dataset.uci)) studyMove(li.dataset.uci);
});

// ---------------------------------------------------------------- start

renderLibrary();
newGame();
// Start loading Stockfish in the background so it is ready when you open the analysis board.
setTimeout(() => sfAvailable(), 1500);
