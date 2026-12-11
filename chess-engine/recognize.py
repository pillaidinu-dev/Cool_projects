"""Read chess positions from screenshots, photos and PDFs with Claude's vision.

The browser sends the file (an image already scaled down, or a PDF) as base64. Claude
returns each board diagram it sees as eight rank strings; we turn those into FENs and
check them with python-chess. The user always confirms or fixes the result in the
board editor, so a position that is not quite legal is still returned, with warnings.

Needs ANTHROPIC_API_KEY in the environment. Without it the feature reports itself off.
"""

import base64
import json
import os
import threading
import time
from collections import deque

import chess

MODEL = os.environ.get("RECOGNIZE_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("RECOGNIZE_EFFORT", "medium")
MAX_BOARDS = 6
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
PDF_TYPE = "application/pdf"
MAX_IMAGE_BYTES = 5 * 1024 * 1024        # the API's per-image limit
MAX_PDF_BYTES = 15 * 1024 * 1024
PIECE_CHARS = set("PNBRQKpnbrqk.")

PROMPT = """Find every chess board diagram in this file and read its position.

For each board, give the pieces as eight rank strings, rank 8 first and rank 1 last,
each running from the a-file to the h-file, always from White's point of view. Use
K Q R B N P for White pieces, k q r b n p for Black pieces and . for an empty square,
so every string is exactly 8 characters long.

Work out the orientation before reading squares: use the coordinate labels when the
diagram has them, otherwise the side the pawns start from and the h1 square being light.
If Black is shown at the bottom, set white_at_bottom to false and still write the ranks
from White's point of view (rank 8 first, a-file first).

side_to_move: "w" or "b" when the image shows it (a caption such as "Black to move",
a highlighted last move, a move list or a clock), otherwise "unknown".
label: a few words to tell the boards apart (for example "Diagram 12, page 3" or
"main board"). confidence: "high", "medium" or "low". notes: anything uncertain, such
as a square you could not read clearly; leave it empty when there is nothing to add.
Return at most 6 boards, the clearest first. If there is no chess board, return an
empty list."""

SCHEMA = {
    "type": "object",
    "properties": {
        "boards": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "ranks": {"type": "array", "items": {"type": "string"}},
                    "white_at_bottom": {"type": "boolean"},
                    "side_to_move": {"type": "string", "enum": ["w", "b", "unknown"]},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "notes": {"type": "string"},
                },
                "required": ["label", "ranks", "white_at_bottom", "side_to_move", "confidence", "notes"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["boards"],
    "additionalProperties": False,
}


class RecognizeError(Exception):
    """Something the user can act on; status is the HTTP status to answer with."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def enabled():
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def board_from_ranks(ranks, side="w"):
    """Eight rank strings (rank 8 first) -> (fen, warnings). Raises ValueError if unusable."""
    if not isinstance(ranks, list) or len(ranks) != 8:
        raise ValueError("expected 8 ranks")
    rows = []
    for r in ranks:
        r = str(r).replace(" ", "")
        if len(r) != 8 or not set(r) <= PIECE_CHARS:
            raise ValueError(f"bad rank {r!r}")
        row, empty = "", 0
        for ch in r:
            if ch == ".":
                empty += 1
                continue
            if empty:
                row += str(empty)
                empty = 0
            row += ch
        rows.append(row + (str(empty) if empty else ""))
    board = chess.Board("/".join(rows) + " w - - 0 1")
    board.turn = chess.BLACK if side == "b" else chess.WHITE
    # Castling: allow whatever the king and rook placement still permits.
    rights = ""
    for color, k_sq, rooks in ((chess.WHITE, chess.E1, "KQ"), (chess.BLACK, chess.E8, "kq")):
        if board.piece_at(k_sq) == chess.Piece(chess.KING, color):
            for flag, r_sq in zip(rooks, (chess.H1, chess.A1) if color else (chess.H8, chess.A8)):
                if board.piece_at(r_sq) == chess.Piece(chess.ROOK, color):
                    rights += flag
    board.set_castling_fen(rights or "-")
    return board.fen(), position_warnings(board)


def position_warnings(board):
    out = []
    for color, name in ((chess.WHITE, "White"), (chess.BLACK, "Black")):
        kings = len(board.pieces(chess.KING, color))
        if kings != 1:
            out.append(f"{name} has no king" if kings == 0 else f"{name} has more than one king")
        if len(board.pieces(chess.PAWN, color)) > 8:
            out.append(f"{name} has more than 8 pawns")
        if bin(board.occupied_co[color]).count("1") > 16:
            out.append(f"{name} has more than 16 pieces")
    status = board.status()
    if status & chess.STATUS_PAWNS_ON_BACKRANK:
        out.append("a pawn is on the first or last rank")
    if status & chess.STATUS_OPPOSITE_CHECK:
        out.append("the side not to move is in check")
    elif status & chess.STATUS_IMPOSSIBLE_CHECK:
        out.append("the check on the board is impossible")
    return out


class RateLimiter:
    """Per-client hourly limit plus a daily total, so a public deploy cannot run up the bill."""

    def __init__(self, per_hour=None, per_day=None, clock=time.time):
        self.per_hour = per_hour if per_hour is not None else int(os.environ.get("RECOGNIZE_PER_HOUR", "20"))
        self.per_day = per_day if per_day is not None else int(os.environ.get("RECOGNIZE_PER_DAY", "300"))
        self.clock = clock
        self.lock = threading.Lock()
        self.by_client = {}
        self.day = deque()

    def check(self, client_id):
        now = self.clock()
        with self.lock:
            while self.day and now - self.day[0] > 86400:
                self.day.popleft()
            hits = self.by_client.setdefault(client_id, deque())
            while hits and now - hits[0] > 3600:
                hits.popleft()
            if len(self.day) >= self.per_day:
                raise RecognizeError("The daily limit for reading images is used up. Try again tomorrow.", 429)
            if len(hits) >= self.per_hour:
                raise RecognizeError("Too many images this hour. Wait a while and try again.", 429)
            hits.append(now)
            self.day.append(now)
            if len(self.by_client) > 5000:   # forget idle clients
                for key in [k for k, v in self.by_client.items() if not v]:
                    del self.by_client[key]


class Recognizer:
    def __init__(self, client=None, limiter=None, slots=2):
        self._client = client
        self.limiter = limiter or RateLimiter()
        self.slots = threading.BoundedSemaphore(slots)

    @property
    def enabled(self):
        return self._client is not None or enabled()

    def client(self):
        if self._client is None:
            import anthropic   # imported lazily: the rest of the app does not need it
            self._client = anthropic.Anthropic(timeout=120.0, max_retries=2)
        return self._client

    def recognize(self, data_b64, media_type, client_id="anon"):
        if not self.enabled:
            raise RecognizeError("Reading boards from images is not set up on this server "
                                 "(it needs an Anthropic API key).", 503)
        block = self._content_block(data_b64, media_type)
        self.limiter.check(client_id)
        if not self.slots.acquire(timeout=60):
            raise RecognizeError("The server is busy reading other images. Try again in a minute.", 503)
        try:
            raw = self._ask(block)
        finally:
            self.slots.release()
        return self._boards(raw)

    @staticmethod
    def _content_block(data_b64, media_type):
        if not isinstance(data_b64, str) or not data_b64:
            raise RecognizeError("no file received")
        if media_type not in IMAGE_TYPES and media_type != PDF_TYPE:
            raise RecognizeError("Use a PNG, JPEG, WebP, GIF or PDF file.")
        try:
            size = len(base64.b64decode(data_b64, validate=True))
        except (ValueError, TypeError):
            raise RecognizeError("the file data is damaged") from None
        if media_type == PDF_TYPE:
            if size > MAX_PDF_BYTES:
                raise RecognizeError("PDF over 15 MB: export just the pages with the diagram.")
            return {"type": "document", "source": {"type": "base64", "media_type": PDF_TYPE, "data": data_b64}}
        if size > MAX_IMAGE_BYTES:
            raise RecognizeError("Image over 5 MB: crop it or save it smaller.")
        return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data_b64}}

    def _ask(self, block):
        import anthropic
        try:
            response = self.client().beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": [block, {"type": "text", "text": PROMPT}]}],
            )
        except anthropic.AuthenticationError:
            raise RecognizeError("The server's Anthropic API key was rejected.", 503) from None
        except anthropic.PermissionDeniedError:
            raise RecognizeError("The server's Anthropic API key may not use this model.", 503) from None
        except anthropic.RateLimitError:
            raise RecognizeError("The image reader is busy right now. Try again in a minute.", 503) from None
        except anthropic.BadRequestError as exc:
            raise RecognizeError(f"The image could not be read: {exc.message}", 400) from None
        except anthropic.APIStatusError as exc:
            raise RecognizeError(f"The image reader failed (error {exc.status_code}). Try again.", 502) from None
        except anthropic.APIConnectionError:
            raise RecognizeError("Could not reach the image reader. Try again.", 502) from None
        if response.stop_reason == "refusal":
            raise RecognizeError("The image reader declined this file.", 422)
        if response.stop_reason == "max_tokens":
            raise RecognizeError("The reply was cut short. Try a smaller crop around the board.", 502)
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            raise RecognizeError("The image reader gave an unreadable answer. Try again.", 502) from None

    @staticmethod
    def _boards(raw):
        out = []
        for item in (raw or {}).get("boards", [])[:MAX_BOARDS]:
            side = item.get("side_to_move", "unknown")
            try:
                fen, warnings = board_from_ranks(item.get("ranks"), "b" if side == "b" else "w")
            except ValueError:
                continue
            out.append({
                "label": str(item.get("label") or "Board")[:80],
                "fen": fen,
                "side_known": side in ("w", "b"),
                "white_at_bottom": bool(item.get("white_at_bottom", True)),
                "confidence": item.get("confidence", "medium"),
                "notes": str(item.get("notes") or "")[:300],
                "warnings": warnings,
            })
        if not out:
            raise RecognizeError("No chess board was found. Crop the screenshot to the board and try again.", 422)
        return out
