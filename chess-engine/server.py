"""Web server for the Gambit chess engine (Python standard library only).

The server keeps no game state: the browser sends the starting FEN plus the list of
moves played, so repetition and fifty-move draws are judged on the whole game.

    GET  /api/health
    POST /api/state    {fen?, moves[]}            -> position, legal moves, game status
    POST /api/move     {fen?, moves[], level}     -> engine move + new state
    POST /api/analyze  {fen?, moves[], time?}     -> eval, best move, principal variation
    POST /api/pgn      {pgn}                      -> the games in a PGN, ready to study
    GET  /api/lichess/broadcasts                  -> live and upcoming Lichess broadcasts
    GET  /api/lichess/tour?id=                    -> a broadcast's rounds
    GET  /api/lichess/round?id=                   -> a round's games (cached ~8 s)
    GET  /api/lichess/resolve?url=                -> a lichess.org/broadcast link's ids
    POST /api/describe {fen?, moves[], raw}       -> Stockfish (browser) lines as SAN, eval, chances
    GET  /api/explorer?fen=&db=masters|lichess    -> real game statistics from the Lichess explorer
    GET  /api/features                            -> which optional features are switched on
    GET  /api/puzzle?theme=&difficulty=&exclude=  -> a puzzle for the trainer (Lichess, or bundled)
    POST /api/recognize {data, media_type}        -> board positions read from an image or PDF
"""

import json
import mimetypes
import os
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chess
import chess.pgn

from engine import MAX_LEVEL, SKILLS, Engine
from explorer import Explorer, ExplorerError
from lichess import LichessClient, LichessError, NotFound
from pgnparse import PgnError, parse_pgn
from puzzles import PuzzleError, PuzzleSource
from recognize import Recognizer, RecognizeError

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_MOVES = 1000
MAX_BODY = 64 * 1024
MAX_PGN_BODY = 4 * 1024 * 1024
MAX_IMAGE_BODY = 21 * 1024 * 1024   # a 15 MB PDF, base64-encoded
MAX_ANALYSIS_TIME = 5.0
WORKERS = int(os.environ.get("ENGINE_WORKERS", "2"))

ENGINE = Engine(workers=WORKERS)
LICHESS = LichessClient()
RECOGNIZER = Recognizer()
EXPLORER = Explorer()
PUZZLES = PuzzleSource()
# Searches are CPU-bound; beyond the worker count, requests wait their turn.
SEARCH_SLOTS = threading.BoundedSemaphore(WORKERS)


class BadRequest(Exception):
    pass


def build_board(payload):
    fen = payload.get("fen") or chess.STARTING_FEN
    try:
        board = chess.Board(fen)
    except ValueError as exc:
        raise BadRequest(f"invalid FEN: {exc}") from None
    if not board.is_valid():
        raise BadRequest("FEN is not a legal chess position")
    moves = payload.get("moves") or []
    if not isinstance(moves, list) or len(moves) > MAX_MOVES:
        raise BadRequest("moves must be a list of UCI moves")
    for i, uci in enumerate(moves):
        try:
            move = chess.Move.from_uci(str(uci))
        except ValueError:
            raise BadRequest(f"move {i + 1} is not UCI: {uci!r}") from None
        if not board.is_legal(move):
            raise BadRequest(f"move {i + 1} ({uci}) is illegal")
        board.push(move)
    return board


def game_status(board):
    outcome = board.outcome(claim_draw=True)
    if outcome is None:
        return {"over": False, "result": None, "reason": None}
    reasons = {
        chess.Termination.CHECKMATE: "checkmate",
        chess.Termination.STALEMATE: "stalemate",
        chess.Termination.INSUFFICIENT_MATERIAL: "insufficient material",
        chess.Termination.SEVENTYFIVE_MOVES: "75-move rule",
        chess.Termination.FIVEFOLD_REPETITION: "fivefold repetition",
        chess.Termination.FIFTY_MOVES: "50-move rule",
        chess.Termination.THREEFOLD_REPETITION: "threefold repetition",
    }
    return {"over": True, "result": outcome.result(), "reason": reasons.get(outcome.termination, "game over")}


def state_of(board, start_fen):
    sans = []
    replay = chess.Board(start_fen)
    for m in board.move_stack:
        sans.append(replay.san(m))
        replay.push(m)
    game = chess.pgn.Game.from_board(board)
    game.headers["Event"] = "Gambit engine game"
    game.headers["Site"] = "Gambit"
    king = board.king(board.turn) if board.is_check() else None
    return {
        "fen": board.fen(),
        "turn": "white" if board.turn == chess.WHITE else "black",
        "legal": [m.uci() for m in board.legal_moves],
        "san": sans,
        "last_move": board.peek().uci() if board.move_stack else None,
        "check": chess.square_name(king) if king is not None else None,
        "status": game_status(board),
        "opening": ENGINE.book.name_for(board),
        "pgn": str(game),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "Gambit/1.0"

    def log_message(self, fmt, *args):  # quieter logs
        if os.environ.get("GAMBIT_LOG"):
            super().log_message(fmt, *args)

    def _send(self, status, body, content_type="application/json", cache=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache or ("no-store" if content_type == "application/json" else "public, max-age=300"))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path.startswith("/api/lichess/"):
            return self._lichess(path, urllib.parse.parse_qs(query))
        if path == "/api/health":
            return self._send(200, {"ok": True})
        if path == "/api/features":
            return self._send(200, {"recognize": RECOGNIZER.enabled, "explorer": EXPLORER.enabled})
        if path == "/api/explorer":
            qs = urllib.parse.parse_qs(query)
            try:
                return self._send(200, EXPLORER.lookup((qs.get("fen") or [""])[0], (qs.get("db") or ["masters"])[0]))
            except ExplorerError as exc:
                return self._send(exc.status, {"error": str(exc)})
        if path == "/api/puzzle":
            qs = urllib.parse.parse_qs(query)
            arg = lambda name, default: (qs.get(name) or [default])[0]
            exclude = [x for x in arg("exclude", "").split(",") if x][:200]
            try:
                return self._send(200, {"puzzle": PUZZLES.next(arg("theme", "mix"), arg("difficulty", "normal"), exclude)})
            except PuzzleError as exc:
                return self._send(exc.status, {"error": str(exc)})
        if path == "/api/levels":
            return self._send(200, {"levels": [{"level": s.level, "elo": s.elo} for s in SKILLS.values()]})
        if path == "/":
            path = "/index.html"
        target = (STATIC_DIR / path.lstrip("/")).resolve()
        if STATIC_DIR not in target.parents or not target.is_file():
            return self._send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        # Stockfish's files have the version in their names, so browsers may keep them a week.
        # The page, script and styles change with every update: browsers must check for a
        # newer copy each time, so nobody keeps running an old version after a deploy.
        if path.startswith("/stockfish/"):
            cache = "public, max-age=604800"
        elif target.suffix in (".html", ".js", ".css"):
            cache = "no-cache"
        else:
            cache = None
        return self._send(200, target.read_bytes(), ctype, cache)

    def _lichess(self, path, qs):
        arg = lambda name: (qs.get(name) or [""])[0]
        try:
            if path == "/api/lichess/broadcasts":
                return self._send(200, {"broadcasts": LICHESS.broadcasts()})
            if path == "/api/lichess/tour":
                return self._send(200, LICHESS.tour(arg("id")))
            if path == "/api/lichess/round":
                return self._send(200, LICHESS.round_games(arg("id")))
            if path == "/api/lichess/resolve":
                return self._send(200, LICHESS.resolve(arg("url")))
            return self._send(404, {"error": "not found"})
        except NotFound as exc:
            return self._send(404, {"error": str(exc)})
        except (LichessError, PgnError) as exc:
            return self._send(502, {"error": str(exc)})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length") or 0)
            limit = {"/api/pgn": MAX_PGN_BODY, "/api/recognize": MAX_IMAGE_BODY}.get(path, MAX_BODY)
            if length > limit:
                raise BadRequest("request too large")
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise BadRequest("JSON object expected")
            if path == "/api/recognize":
                return self._recognize(payload)
            if path == "/api/pgn":
                text = payload.get("pgn")
                if not isinstance(text, str) or not text.strip():
                    raise BadRequest("paste a PGN first")
                try:
                    return self._send(200, {"games": parse_pgn(text)})
                except PgnError as exc:
                    raise BadRequest(str(exc)) from None
            start_fen = payload.get("fen") or chess.STARTING_FEN
            board = build_board(payload)

            if path == "/api/state":
                return self._send(200, state_of(board, start_fen))

            if path == "/api/move":
                level = payload.get("level", MAX_LEVEL)
                try:
                    level = max(1, min(MAX_LEVEL, int(level)))
                except (TypeError, ValueError):
                    raise BadRequest("level must be 1-10") from None
                with SEARCH_SLOTS:
                    result = ENGINE.play(board, level)
                if result is None:
                    return self._send(200, {"engine": None, "state": state_of(board, start_fen)})
                board.push_uci(result["move"])
                return self._send(200, {"engine": result, "state": state_of(board, start_fen)})

            if path == "/api/describe":
                raw = payload.get("raw")
                if not isinstance(raw, dict) or not isinstance(raw.get("lines"), list) or len(raw["lines"]) > 10:
                    raise BadRequest("raw must hold the engine's lines")
                return self._send(200, {"analysis": ENGINE.describe(board, raw)})

            if path == "/api/analyze":
                try:
                    t = float(payload.get("time", 2.0))
                except (TypeError, ValueError):
                    raise BadRequest("time must be a number") from None
                t = max(0.1, min(MAX_ANALYSIS_TIME, t))
                try:
                    lines = max(1, min(5, int(payload.get("lines", 1))))
                except (TypeError, ValueError):
                    raise BadRequest("lines must be 1-5") from None
                with SEARCH_SLOTS:
                    result = ENGINE.analyze(board, time_limit=t, lines=lines)
                return self._send(200, {"analysis": result})

            return self._send(404, {"error": "not found"})
        except BadRequest as exc:
            return self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except json.JSONDecodeError:
            return self._send(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})


    def _client_id(self):
        # Render (and most hosts) put the caller's address first in X-Forwarded-For.
        fwd = self.headers.get("X-Forwarded-For", "")
        return fwd.split(",")[0].strip() or self.client_address[0]

    def _recognize(self, payload):
        try:
            boards = RECOGNIZER.recognize(payload.get("data"), payload.get("media_type"), self._client_id())
        except RecognizeError as exc:
            return self._send(exc.status, {"error": str(exc)})
        return self._send(200, {"boards": boards})


def make_server(host="0.0.0.0", port=None):
    port = int(port if port is not None else os.environ.get("PORT", "8000"))
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    srv = make_server()
    print(f"Gambit listening on http://localhost:{srv.server_address[1]}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
