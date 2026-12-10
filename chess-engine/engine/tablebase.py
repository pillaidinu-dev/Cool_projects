"""Endgame tablebases.

Two sources, used in this order:

1. Local Syzygy files (set SYZYGY_PATH to a folder of .rtbw/.rtbz files). These
   are probed at the root and also inside the search tree.
2. The free online Lichess tablebase API (up to 7 pieces), at the root only. It
   is on by default; set TB_ONLINE=0 to turn it off. Failures back off quietly,
   and the engine falls back to its own search.
"""

import json
import os
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict

import chess
import chess.syzygy

ONLINE_URL = "https://tablebase.lichess.ovh/standard"

# Lichess categories, from the side to move's point of view.
CATEGORY_WDL = {
    "win": 2, "syzygy-win": 2, "maybe-win": 1, "cursed-win": 1,
    "draw": 0, "unknown": None,
    "blessed-loss": -1, "maybe-loss": -1, "syzygy-loss": -2, "loss": -2,
}


class Tablebase:
    def __init__(self, path=None, online=None, timeout=2.5):
        self.local = None
        self.max_pieces = 0
        path = path if path is not None else os.environ.get("SYZYGY_PATH", "")
        if path:
            try:
                tb = chess.syzygy.open_tablebase(path)
                # Largest piece count with at least one table loaded.
                n = max((len(name) - 1 for name in getattr(tb, "_wdl", {})), default=0)
                if n:
                    self.local = tb
                    self.max_pieces = min(n, 7)
            except Exception:
                self.local = None
        if online is None:
            online = os.environ.get("TB_ONLINE", "1") != "0"
        self.online = online
        self.timeout = timeout
        self._cache = OrderedDict()
        self._lock = threading.Lock()
        self._backoff_until = 0.0
        self._fetch = self._http_get   # replaceable in tests

    @property
    def has_local(self):
        return self.local is not None

    def applicable(self, board):
        n = chess.popcount(board.occupied)
        if board.castling_rights:
            return False
        if self.local is not None and n <= self.max_pieces:
            return True
        return self.online and n <= 7

    # -------------------------------------------------------------- local

    def probe_wdl_local(self, board):
        try:
            return self.local.probe_wdl(board)
        except (KeyError, IndexError, ValueError, chess.syzygy.MissingTableError):
            return None

    def _best_local(self, board):
        best = None
        for move in board.legal_moves:
            board.push(move)
            try:
                if board.is_checkmate():
                    key = (3, 0)
                    wdl, dtz = 2, 0
                else:
                    opp_wdl = self.local.probe_wdl(board)
                    opp_dtz = self.local.probe_dtz(board)
                    wdl = -opp_wdl
                    # Winning: reach a zeroing move fastest. Losing: drag it out.
                    tie = -abs(opp_dtz) if wdl > 0 else abs(opp_dtz)
                    key = (wdl, tie)
                    dtz = opp_dtz
            except (KeyError, IndexError, ValueError, chess.syzygy.MissingTableError):
                return None
            finally:
                board.pop()
            if best is None or key > best[0]:
                best = (key, move, wdl, dtz)
        if best is None:
            return None
        _, move, wdl, dtz = best
        return {"move": move, "wdl": wdl, "dtz": abs(dtz) if dtz else None,
                "dtm": None, "source": "syzygy"}

    # ------------------------------------------------------------- online

    def _http_get(self, fen):
        url = ONLINE_URL + "?" + urllib.parse.urlencode({"fen": fen})
        req = urllib.request.Request(url, headers={"User-Agent": "gambit-chess-engine"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _best_online(self, board):
        if time.monotonic() < self._backoff_until:
            return None
        fen = board.fen()
        with self._lock:
            data = self._cache.get(fen)
        if data is None:
            try:
                data = self._fetch(fen)
            except Exception:
                self._backoff_until = time.monotonic() + 60
                return None
            with self._lock:
                self._cache[fen] = data
                while len(self._cache) > 5000:
                    self._cache.popitem(last=False)
        moves = data.get("moves") or []
        wdl = CATEGORY_WDL.get(data.get("category"))
        if not moves or wdl is None:
            return None
        top = moves[0]
        move = chess.Move.from_uci(top["uci"])
        if not board.is_legal(move):
            return None
        return {"move": move, "wdl": wdl,
                "dtz": abs(data["dtz"]) if data.get("dtz") is not None else None,
                "dtm": abs(data["dtm"]) if data.get("dtm") is not None else None,
                "source": "lichess"}

    # --------------------------------------------------------------- root

    def probe_root(self, board):
        """Best move and result for the side to move, or None if unavailable.

        Returns {"move", "wdl" (-2..2, side to move), "dtz", "dtm", "source"}.
        """
        if not self.applicable(board) or board.is_game_over():
            return None
        n = chess.popcount(board.occupied)
        if self.local is not None and n <= self.max_pieces:
            res = self._best_local(board)
            if res is not None:
                return res
        if self.online and n <= 7:
            return self._best_online(board)
        return None
