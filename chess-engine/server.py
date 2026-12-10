"""Web server for the Gambit chess engine (Python standard library only).

The server keeps no game state: the browser sends the starting FEN plus the list of
moves played, so repetition and fifty-move draws are judged on the whole game.

    GET  /api/health
    POST /api/state    {fen?, moves[]}            -> position, legal moves, game status
    POST /api/move     {fen?, moves[], level}     -> engine move + new state
    POST /api/analyze  {fen?, moves[], time?}     -> eval, best move, principal variation
    POST /api/pgn      {pgn}                      -> the games in a PGN, ready to study
"""

import io
import json
import logging
import mimetypes
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chess
import chess.pgn

from engine import MAX_LEVEL, SKILLS, Engine

# python-chess logs every PGN error; we report them to the user instead.
logging.getLogger("chess.pgn").setLevel(logging.CRITICAL)

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_MOVES = 1000
MAX_BODY = 64 * 1024
MAX_PGN_BODY = 4 * 1024 * 1024
MAX_PGN_GAMES = 500
PGN_HEADERS = ("Event", "Site", "Date", "Round", "White", "Black", "Result",
               "WhiteElo", "BlackElo", "ECO", "Opening", "TimeControl")
MAX_ANALYSIS_TIME = 5.0
WORKERS = int(os.environ.get("ENGINE_WORKERS", "2"))

ENGINE = Engine(workers=WORKERS)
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


def parse_pgn(text):
    """Every game in a PGN text: headers, start FEN and mainline moves (UCI and SAN)."""
    games = []
    first_error = None
    stream = io.StringIO(text)
    while len(games) < MAX_PGN_GAMES:
        try:
            game = chess.pgn.read_game(stream)
        except (ValueError, KeyError) as exc:
            raise BadRequest(f"could not read PGN: {exc}") from None
        if game is None:
            break
        headers = {k: game.headers.get(k) for k in PGN_HEADERS if game.headers.get(k) not in (None, "", "?", "????.??.??")}
        variant = game.headers.get("Variant", "Standard").lower()
        if variant not in ("standard", "chess", "from position"):
            games.append({"headers": headers, "error": f"unsupported variant: {game.headers.get('Variant')}",
                          "fen": chess.STARTING_FEN, "moves": [], "san": []})
            continue
        try:
            board = game.board()
        except ValueError as exc:
            games.append({"headers": headers, "error": f"bad FEN header: {exc}",
                          "fen": chess.STARTING_FEN, "moves": [], "san": []})
            continue
        start_fen = board.fen()
        moves, sans = [], []
        for move in game.mainline_moves():
            if not board.is_legal(move):
                break
            sans.append(board.san(move))
            moves.append(move.uci())
            board.push(move)
        error = "; ".join(str(e).split(" while parsing")[0] for e in game.errors[:3]) or None
        if not moves and not any(k != "Result" for k in headers):
            first_error = first_error or error
            continue                      # not a game: stray text, or a bare error
        games.append({"headers": headers, "fen": start_fen, "moves": moves, "san": sans, "error": error})
    if not games:
        detail = f" ({first_error})" if first_error else ""
        raise BadRequest(f"no games found in that PGN{detail}")
    return games


class Handler(BaseHTTPRequestHandler):
    server_version = "Gambit/1.0"

    def log_message(self, fmt, *args):  # quieter logs
        if os.environ.get("GAMBIT_LOG"):
            super().log_message(fmt, *args)

    def _send(self, status, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store" if content_type == "application/json" else "public, max-age=300")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/health":
            return self._send(200, {"ok": True})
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
        return self._send(200, target.read_bytes(), ctype)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length") or 0)
            limit = MAX_PGN_BODY if path == "/api/pgn" else MAX_BODY
            if length > limit:
                raise BadRequest("request too large")
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise BadRequest("JSON object expected")
            if path == "/api/pgn":
                text = payload.get("pgn")
                if not isinstance(text, str) or not text.strip():
                    raise BadRequest("paste a PGN first")
                return self._send(200, {"games": parse_pgn(text)})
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

            if path == "/api/analyze":
                try:
                    t = float(payload.get("time", 2.0))
                except (TypeError, ValueError):
                    raise BadRequest("time must be a number") from None
                t = max(0.1, min(MAX_ANALYSIS_TIME, t))
                with SEARCH_SLOTS:
                    result = ENGINE.analyze(board, time_limit=t)
                return self._send(200, {"analysis": result})

            return self._send(404, {"error": "not found"})
        except BadRequest as exc:
            return self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except json.JSONDecodeError:
            return self._send(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})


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
