"use strict";

// Gambit web client. The server is stateless: we send the start FEN and the moves.

const START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const GLYPH = { k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟" };
const TEXT_STYLE = "︎"; // ask for the text (not emoji) presentation
const ELO = { 1: 600, 2: 800, 3: 1000, 4: 1200, 5: 1350, 6: 1500, 7: 1650, 8: 1800, 9: 1900, 10: 2000 };
const SOURCE_LABEL = { book: "Opening book", tablebase: "Tablebase", search: "Search" };

const $ = (id) => document.getElementById(id);

const app = {
  startFen: START_FEN,
  moves: [],
  pos: null,            // last /api/state response
  player: "white",
  level: Number(localStorage.getItem("gambit.level") || 5),
  flipped: false,
  analysis: false,
  showEval: localStorage.getItem("gambit.showEval") !== "0",
  thinking: false,
  token: 0,             // bumps whenever the game changes, to drop stale responses
  selected: null,
  arrows: [],
  lastEval: null,
  lastInfo: null,
};

// ---------------------------------------------------------------- server

async function api(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

const payload = (extra = {}) => ({ fen: app.startFen, moves: app.moves, ...extra });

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
const engineToMove = () => !app.analysis && app.pos && !app.pos.status.over && turnOf() !== app.player;

function squareXY(sq) {
  const f = "abcdefgh".indexOf(sq[0]);
  const r = Number(sq[1]) - 1;
  return app.flipped ? { x: 7 - f, y: r } : { x: f, y: 7 - r };
}

function formatEval(ev) {
  if (!ev) return "—";
  if (ev.tb !== undefined) {
    if (ev.tb >= 2) return "White wins (tablebase)";
    if (ev.tb <= -2) return "Black wins (tablebase)";
    return "Draw (tablebase)";
  }
  if (ev.mate !== undefined) return ev.mate > 0 ? `White mates in ${ev.mate}` : `Black mates in ${-ev.mate}`;
  const p = ev.cp / 100;
  return (p > 0 ? "+" : "") + p.toFixed(2);
}

function evalShare(ev) {
  // White's share of the bar, 0..100.
  if (!ev) return 50;
  if (ev.mate !== undefined) return ev.mate > 0 ? 100 : 0;
  const cp = ev.cp || 0;
  return 50 + 50 * (2 / (1 + Math.exp(-cp / 350)) - 1);
}

function shortEval(ev) {
  if (!ev) return "0.0";
  if (ev.tb !== undefined) return ev.tb >= 2 ? "1-0" : ev.tb <= -2 ? "0-1" : "½";
  if (ev.mate !== undefined) return "M" + Math.abs(ev.mate);
  return Math.abs(ev.cp / 100).toFixed(1);
}

// ---------------------------------------------------------------- render

function renderBoard() {
  const board = $("board");
  board.innerHTML = "";
  const pieces = parseFen(app.pos.fen);
  const last = app.pos.last_move;
  const targets = new Map();
  if (app.selected) {
    for (const uci of app.pos.legal) {
      if (uci.startsWith(app.selected)) targets.set(uci.slice(2, 4), true);
    }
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
      if (app.pos.check === sq) el.classList.add("check");
      if (targets.has(sq)) {
        el.classList.add("target");
        if (pieces[sq] || (pieces[app.selected] || "").toLowerCase() === "p" && sq[0] !== app.selected[0]) {
          el.classList.add("capture");
        }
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
  for (const a of app.arrows) {
    const from = squareXY(a.uci.slice(0, 2));
    const to = squareXY(a.uci.slice(2, 4));
    const dx = to.x - from.x, dy = to.y - from.y;
    const len = Math.hypot(dx, dy);
    const shorten = 0.32 / len;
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
  if (st.over) {
    let msg;
    if (st.reason === "checkmate") {
      const winner = st.result === "1-0" ? "white" : "black";
      msg = app.analysis ? `Checkmate — ${winner} wins`
        : winner === app.player ? "Checkmate — you win!" : "Checkmate — Gambit wins";
    } else {
      msg = `Draw by ${st.reason}`;
    }
    s.textContent = `${msg} (${st.result})`;
  } else if (app.thinking) {
    s.textContent = "Gambit is thinking";
  } else if (app.analysis) {
    s.textContent = `Analysis — ${turnOf()} to move`;
  } else {
    s.textContent = app.pos.check ? "Check! Your move" : "Your move";
  }
  $("opening").textContent = app.pos.opening || "";
}

function renderMoves() {
  const ol = $("moves");
  ol.innerHTML = "";
  const blackFirst = app.startFen.split(" ")[1] === "b";
  const startNo = Number(app.startFen.split(" ")[5] || 1);
  const sans = blackFirst ? ["…", ...app.pos.san] : app.pos.san;
  for (let i = 0; i < sans.length; i += 2) {
    const li = document.createElement("li");
    const isLast = (k) => k === sans.length - 1;
    li.innerHTML =
      `<span class="num">${startNo + i / 2}.</span>` +
      `<span class="mv ${isLast(i) ? "current" : ""}">${sans[i]}</span>` +
      `<span class="mv ${isLast(i + 1) ? "current" : ""}">${sans[i + 1] || ""}</span>`;
    ol.appendChild(li);
  }
  ol.scrollTop = ol.scrollHeight;
}

function renderEval(ev) {
  if (ev !== undefined) app.lastEval = ev;
  const bar = $("evalBar");
  bar.classList.toggle("hidden", !app.showEval);
  bar.classList.toggle("flipped", app.flipped);
  const share = evalShare(app.lastEval);
  $("evalFill").style.height = share + "%";
  const label = $("evalLabel");
  label.textContent = shortEval(app.lastEval);
  // Put the number on the side that is ahead.
  const whiteAhead = share >= 50;
  const atBottom = whiteAhead !== app.flipped;
  label.style.top = atBottom ? "auto" : "4px";
  label.style.bottom = atBottom ? "4px" : "auto";
}

function renderInfo(info) {
  app.lastInfo = info;
  if (!info) {
    for (const id of ["infoSource", "infoEval", "infoDepth", "infoNodes", "infoNps"]) $(id).textContent = "—";
    $("infoPv").textContent = "";
    return;
  }
  $("infoSource").innerHTML = `<span class="badge ${info.source}">${SOURCE_LABEL[info.source] || info.source}</span>`;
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
  $("undo").disabled = app.moves.length === 0;
  $("hint").disabled = app.thinking || app.pos.status.over;
  $("showEval").checked = app.showEval;
  $("analysisMode").checked = app.analysis;
}

function render() {
  renderBoard();
  renderStatus();
  renderMoves();
  renderEval();
  renderControls();
}

// ------------------------------------------------------------- game flow

async function refresh() {
  const token = app.token;
  const pos = await api("/api/state", payload());
  if (token !== app.token) return false;
  app.pos = pos;
  app.selected = null;
  render();
  return true;
}

async function afterPositionChange() {
  app.arrows = [];
  if (!(await refresh())) return;
  if (app.analysis) analyzeNow();
  else if (engineToMove()) engineMove();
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

async function analyzeNow(kind = "best", time = 1.5) {
  if (app.pos.status.over) return;
  const token = app.token;
  const data = await api("/api/analyze", payload({ time }));
  if (token !== app.token || !data.analysis) return;
  const a = data.analysis;
  if (a.eval) renderEval(a.eval);
  renderInfo(a);
  app.arrows = [{ uci: a.move, kind }];
  renderArrows();
  return a;
}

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
  app.token++;
  app.moves.push(uci);
  app.selected = null;
  afterPositionChange();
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
  return app.analysis || turnOf() === app.player;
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
  if (!sqEl) return;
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
  if (to && to !== from && tryMove(from, to)) return;
});

// --------------------------------------------------------------- controls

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
  afterPositionChange();
}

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
  if (!app.analysis) {
    // Go back to the last position where it was the player's move.
    const startTurn = app.startFen.split(" ")[1] === "w" ? "white" : "black";
    const turnAfter = (n) => (n % 2 === 0 ? startTurn : startTurn === "white" ? "black" : "white");
    while (app.moves.length && turnAfter(app.moves.length) !== app.player) app.moves.pop();
  }
  app.arrows = [];
  refresh().then((ok) => {
    if (!ok) return;
    if (app.analysis) analyzeNow();
    else if (engineToMove()) engineMove();
  });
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

$("analysisMode").onchange = (e) => {
  app.analysis = e.target.checked;
  app.token++;
  app.thinking = false;
  app.arrows = [];
  render();
  if (app.analysis) analyzeNow();
  else if (engineToMove()) engineMove();
};

$("showEval").onchange = (e) => {
  app.showEval = e.target.checked;
  localStorage.setItem("gambit.showEval", app.showEval ? "1" : "0");
  renderEval();
  renderInfo(app.lastInfo);
};

$("copyPgn").onclick = () => navigator.clipboard.writeText(app.pos.pgn);
$("copyFen").onclick = () => navigator.clipboard.writeText(app.pos.fen);

$("loadFen").onclick = async () => {
  const fen = $("fenInput").value.trim();
  $("fenError").textContent = "";
  if (!fen) return;
  try {
    await api("/api/state", { fen, moves: [] });
    newGame(fen);
  } catch (err) {
    $("fenError").textContent = err.message;
  }
};

// ---------------------------------------------------------------- start

newGame();
