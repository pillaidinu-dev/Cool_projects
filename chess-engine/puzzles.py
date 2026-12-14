"""Chess puzzles for the trainer, from the Lichess puzzle database.

Puzzles come from Lichess's public puzzle API (https://lichess.org/api#tag/Puzzles),
which needs no account. One request fetches a batch of puzzles for a theme and a
difficulty, kept in a queue here, so many visitors cost Lichess few requests. When
Lichess cannot be reached (or rate-limits us) puzzles come from a small set bundled
with Gambit (data/puzzles.json). Lichess puzzles are in the public domain (CC0).

A puzzle, as sent to the browser:
    {id, fen, lastMove, solution[uci...], rating, themes[], url, source}
fen is the position the solver faces: the opponent's last move (lastMove) has been
played, and the solver moves first. solution alternates solver and opponent moves.
"""

import json
import random
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

import chess

BASE = "https://lichess.org"
USER_AGENT = "gambit-chess-engine (puzzle trainer)"
BUNDLE = Path(__file__).resolve().parent / "data" / "puzzles.json"
BATCH = 20

# Lichess theme keys offered by the trainer (also the only ones passed on to Lichess).
THEMES = {
    "mix": "Mixed",
    "hangingPiece": "Hanging piece",
    "fork": "Fork",
    "pin": "Pin",
    "skewer": "Skewer",
    "discoveredAttack": "Discovered attack",
    "doubleAttack": "Double attack",
    "trappedPiece": "Trapped piece",
    "mateIn1": "Mate in 1",
    "mateIn2": "Mate in 2",
    "mateIn3": "Mate in 3",
    "backRankMate": "Back-rank mate",
    "sacrifice": "Sacrifice",
    "defensiveMove": "Defensive move",
    "opening": "Opening",
    "middlegame": "Middlegame",
    "endgame": "Endgame",
}
# Lichess's difficulty is relative to 1500 for anonymous requests.
DIFFICULTIES = ("easiest", "easier", "normal", "harder", "hardest")
# The rating band each difficulty covers, used to pick from the bundled set.
BUNDLE_BANDS = {"easiest": (0, 1150), "easier": (900, 1400), "normal": (1250, 1750),
                "harder": (1550, 2050), "hardest": (1850, 4000)}


class PuzzleError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def normalize(raw):
    """A puzzle from Lichess (or the bundle) in the trainer's shape; None if unusable."""
    pz = raw.get("puzzle", raw)
    game = raw.get("game") or {}
    try:
        solution = [str(m) for m in pz["solution"]]
        fen = pz.get("fen")
        last = pz.get("lastMove")
        if fen:
            board = chess.Board(fen)
        else:
            # Older answers carry the game up to the puzzle instead: its last move is
            # the opponent's, and the position after it is the puzzle.
            board = chess.Board()
            pgn = (pz.get("pgn") or game.get("pgn") or "").split()
            if not pgn:
                return None
            for san in pgn:
                board.push_san(san)
            last = board.peek().uci()
            fen = board.fen()
        if not solution or not board.is_valid():
            return None
        check = board.copy()
        for uci in solution:
            move = chess.Move.from_uci(uci)
            if not check.is_legal(move):
                return None
            check.push(move)
    except (KeyError, ValueError, TypeError, AssertionError):
        return None
    pid = str(pz["id"])
    return {
        "id": pid,
        "fen": fen,
        "lastMove": last,
        "solution": solution,
        "rating": int(pz.get("rating") or 1500),
        "themes": [str(t) for t in pz.get("themes") or []],
        "url": f"{BASE}/training/{pid}",
    }


class PuzzleSource:
    def __init__(self, fetch=None, timeout=8, clock=time.monotonic, bundle=None, rng=None):
        self._fetch = fetch or self._http_get
        self.timeout = timeout
        self.clock = clock
        self._queues = {}                 # (theme, difficulty) -> deque of puzzles
        self._lock = threading.Lock()
        self._fetch_lock = threading.Lock()
        self._backoff_until = 0.0
        self._bundle = bundle
        self._rng = rng or random.Random()

    def _http_get(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8")

    @property
    def bundle(self):
        if self._bundle is None:
            try:
                raw = json.loads(BUNDLE.read_text())
            except (OSError, ValueError):
                raw = []
            self._bundle = [p for p in (normalize(r) for r in raw) if p]
        return self._bundle

    def next(self, theme="mix", difficulty="normal", exclude=()):
        if theme not in THEMES:
            raise PuzzleError("unknown puzzle theme", 400)
        if difficulty not in DIFFICULTIES:
            raise PuzzleError("unknown difficulty", 400)
        exclude = set(exclude)
        key = (theme, difficulty)
        for _ in range(2):
            with self._lock:
                queue = self._queues.setdefault(key, deque())
                while queue:
                    puzzle = queue.popleft()
                    if puzzle["id"] not in exclude:
                        return dict(puzzle, source="lichess")
            if not self._refill(key):
                break
        return self._from_bundle(theme, difficulty, exclude)

    def _refill(self, key):
        theme, difficulty = key
        with self._fetch_lock:              # one request to Lichess at a time
            with self._lock:
                if self._queues.get(key):
                    return True
            if self.clock() < self._backoff_until:
                return False
            url = f"{BASE}/api/puzzle/batch/{theme}?nb={BATCH}&difficulty={difficulty}"
            try:
                data = json.loads(self._fetch(url))
            except urllib.error.HTTPError as exc:
                self._backoff_until = self.clock() + (60 if exc.code == 429 else 20)
                return False
            except (OSError, ValueError):
                self._backoff_until = self.clock() + 20
                return False
            puzzles = [p for p in (normalize(r) for r in (data.get("puzzles") or [])) if p]
            if not puzzles:
                self._backoff_until = self.clock() + 20
                return False
            with self._lock:
                self._queues.setdefault(key, deque()).extend(puzzles)
            return True

    def _from_bundle(self, theme, difficulty, exclude):
        pool = [p for p in self.bundle if p["id"] not in exclude]
        if not pool:
            raise PuzzleError("no puzzles available right now; try again in a minute", 503)
        if theme != "mix":
            pool = [p for p in pool if theme in p["themes"]] or pool
        lo, hi = BUNDLE_BANDS[difficulty]
        banded = [p for p in pool if lo <= p["rating"] < hi]
        if not banded:   # nothing in the band: the closest ratings instead
            mid = (lo + min(hi, 2500)) / 2
            banded = sorted(pool, key=lambda p: abs(p["rating"] - mid))[:10]
        return dict(self._rng.choice(banded), source="offline")
