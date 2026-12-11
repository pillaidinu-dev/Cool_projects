"""Real game statistics from the Lichess opening explorer (https://explorer.lichess.org).

For a position, how often each move was played and how those games ended: in the
masters database (over-the-board games between strong players) or in rated Lichess
games. The explorer needs a Lichess API token (any personal token; it needs no
permissions), read from LICHESS_TOKEN. Answers are cached, and a 429 backs off for
a minute, so many visitors cost Lichess few requests.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict

import chess

BASE = "https://explorer.lichess.org"
USER_AGENT = "gambit-chess-engine (analysis board)"
CACHE_SIZE = 5000
TTL = {"masters": 7 * 86400, "lichess": 6 * 3600}
LICHESS_SPEEDS = "blitz,rapid,classical"
LICHESS_RATINGS = "1800,2000,2200,2500"
MAX_MOVES = 12


class ExplorerError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


class Explorer:
    def __init__(self, token=None, fetch=None, timeout=8, clock=time.monotonic):
        self._token = token
        self._fetch = fetch or self._http_get
        self.timeout = timeout
        self.clock = clock
        self._cache = OrderedDict()
        self._lock = threading.Lock()
        self._backoff_until = 0.0

    @property
    def token(self):
        return self._token if self._token is not None else os.environ.get("LICHESS_TOKEN", "")

    @property
    def enabled(self):
        return bool(self.token)

    def _http_get(self, url):
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Authorization": f"Bearer {self.token}",
        })
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8")

    def lookup(self, fen, db="masters"):
        if db not in TTL:
            raise ExplorerError("db must be masters or lichess", 400)
        if not self.enabled:
            raise ExplorerError("Game statistics are not set up on this server "
                                "(it needs a Lichess API token).", 503)
        try:
            board = chess.Board(fen)
        except (ValueError, TypeError):
            raise ExplorerError("invalid FEN", 400) from None
        fen = board.fen()
        params = {"fen": fen, "moves": MAX_MOVES, "topGames": 0, "recentGames": 0}
        if db == "lichess":
            params.update(speeds=LICHESS_SPEEDS, ratings=LICHESS_RATINGS)
        url = f"{BASE}/{db}?{urllib.parse.urlencode(params)}"

        now = self.clock()
        with self._lock:
            hit = self._cache.get(url)
            if hit and now - hit[0] < TTL[db]:
                self._cache.move_to_end(url)
                return hit[1]
            if now < self._backoff_until:
                if hit:
                    return hit[1]
                raise ExplorerError("Lichess is busy; game statistics will be back in a minute.", 503)
        try:
            raw = json.loads(self._fetch(url))
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                self._backoff_until = self.clock() + 60
                raise ExplorerError("Lichess is busy; game statistics will be back in a minute.", 503) from None
            if exc.code in (401, 403):
                raise ExplorerError("Lichess refused the server's token.", 503) from None
            raise ExplorerError(f"Lichess answered {exc.code}") from None
        except (urllib.error.URLError, OSError, TimeoutError, json.JSONDecodeError):
            if hit:
                return hit[1]
            raise ExplorerError("could not reach the Lichess explorer") from None
        data = summarize(raw, db, board)
        with self._lock:
            self._cache[url] = (self.clock(), data)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return data


def _pct(white, draws, black):
    total = white + draws + black
    if not total:
        return {"w": 0, "d": 0, "b": 0}
    w = round(100 * white / total)
    b = round(100 * black / total)
    return {"w": w, "d": max(0, 100 - w - b), "b": b}


def summarize(raw, db, board):
    total = sum(int(raw.get(k) or 0) for k in ("white", "draws", "black"))
    moves = []
    for m in raw.get("moves") or []:
        try:
            # parse_uci also accepts castling written as king-takes-rook (e1h1), as Lichess sends it.
            move = board.parse_uci(m.get("uci", ""))
        except ValueError:
            continue
        w, d, b = (int(m.get(k) or 0) for k in ("white", "draws", "black"))
        games = w + d + b
        if not games:
            continue
        moves.append({
            "uci": move.uci(),
            "san": board.san(move),
            "games": games,
            "share": round(100 * games / total) if total else 0,
            "pct": _pct(w, d, b),
            "rating": m.get("averageRating"),
        })
    opening = raw.get("opening") or None
    return {
        "db": db,
        "games": total,
        "pct": _pct(int(raw.get("white") or 0), int(raw.get("draws") or 0), int(raw.get("black") or 0)),
        "opening": {"eco": opening.get("eco"), "name": opening.get("name")} if opening else None,
        "moves": moves,
    }
