"""High-level engine: opening book -> tablebase -> search, with skill levels."""

import math
import queue
import random
import time
from dataclasses import dataclass

import chess

from .book import OpeningBook
from .search import MATE_BOUND, Searcher, SearchInfo, mate_in
from .tablebase import Tablebase


@dataclass(frozen=True)
class Skill:
    level: int
    elo: int              # rough guide only, not a measured rating
    depth: int            # depth cap (0 = no cap, time decides)
    time: float           # seconds to think
    temperature: float    # centipawn "fuzz" when picking among root moves (0 = best move)
    book_plies: int       # how deep into the book this level plays
    use_tablebase: bool


SKILLS = {
    1: Skill(1, 600, 1, 0.3, 300, 4, False),
    2: Skill(2, 800, 2, 0.4, 200, 6, False),
    3: Skill(3, 1000, 2, 0.6, 130, 8, False),
    4: Skill(4, 1200, 3, 0.8, 80, 10, False),
    5: Skill(5, 1350, 3, 1.0, 50, 12, False),
    6: Skill(6, 1500, 4, 1.2, 30, 16, True),
    7: Skill(7, 1650, 5, 1.5, 15, 20, True),
    8: Skill(8, 1800, 0, 1.5, 0, 40, True),
    9: Skill(9, 1900, 0, 3.0, 0, 40, True),
    10: Skill(10, 2000, 0, 5.0, 0, 40, True),
}
MAX_LEVEL = max(SKILLS)
TB_CP = 2000          # how a tablebase win shows on the eval bar


def white_pov_eval(score, turn):
    """Search score (side to move) -> {"cp"} or {"mate"} from White's point of view."""
    sign = 1 if turn == chess.WHITE else -1
    m = mate_in(score)
    if m is not None:
        return {"mate": m * sign}
    return {"cp": int(score) * sign}


def pv_to_san(board, pv):
    b = board.copy(stack=False)
    out = []
    for m in pv:
        if not b.is_legal(m):
            break
        out.append(b.san(m))
        b.push(m)
    return out


class Engine:
    def __init__(self, tablebase=None, book=None, workers=2, rng=None):
        self.tablebase = tablebase if tablebase is not None else Tablebase()
        self.book = book if book is not None else OpeningBook()
        self.rng = rng or random.Random()
        self._searchers = queue.Queue()
        for _ in range(workers):
            self._searchers.put(Searcher(self.tablebase))

    # ----------------------------------------------------------- helpers

    def _with_searcher(self, fn):
        searcher = self._searchers.get()
        try:
            return fn(searcher)
        finally:
            self._searchers.put(searcher)

    def _tb_result(self, board, tb):
        sign = 1 if board.turn == chess.WHITE else -1
        wdl = tb["wdl"] * sign
        cp = TB_CP * sign * (1 if tb["wdl"] >= 2 else -1 if tb["wdl"] <= -2 else 0)
        return {
            "move": tb["move"].uci(),
            "san": board.san(tb["move"]),
            "source": "tablebase",
            "tablebase": {"wdl": wdl, "dtz": tb["dtz"], "dtm": tb["dtm"], "provider": tb["source"]},
            "eval": {"tb": wdl, "cp": cp},
            "pv": [board.san(tb["move"])],
            "pv_uci": [tb["move"].uci()],
            "depth": None, "nodes": 0, "nps": 0, "time": 0.0,
        }

    def _search_result(self, board, info, move=None):
        move = move or info.pv[0]
        pv = info.pv if info.pv and info.pv[0] == move else [move]
        return {
            "move": move.uci(),
            "san": board.san(move),
            "source": "search",
            "eval": white_pov_eval(info.score, board.turn),
            "pv": pv_to_san(board, pv),
            "pv_uci": [m.uci() for m in pv],
            "depth": info.depth,
            "nodes": info.nodes,
            "nps": info.nps,
            "time": round(info.time, 3),
        }

    # --------------------------------------------------------------- API

    def play(self, board, level=MAX_LEVEL):
        """Choose a move for the side to move at the given skill level."""
        if board.is_game_over(claim_draw=False):
            return None
        skill = SKILLS[max(1, min(MAX_LEVEL, int(level)))]
        result = None

        if board.ply() < skill.book_plies:
            variety = 1.0 if skill.level >= 8 else 1.5
            move = self.book.pick(board, self.rng, variety=variety)
            if move is not None:
                result = {
                    "move": move.uci(), "san": board.san(move), "source": "book",
                    "eval": None, "pv": [board.san(move)], "pv_uci": [move.uci()],
                    "depth": None, "nodes": 0, "nps": 0, "time": 0.0,
                }

        if result is None and skill.use_tablebase:
            tb = self.tablebase.probe_root(board)
            if tb is not None:
                result = self._tb_result(board, tb)

        if result is None:
            result = self._with_searcher(lambda s: self._play_search(s, board, skill))

        result["level"] = skill.level
        b = board.copy()
        b.push_uci(result["move"])
        result["opening"] = self.book.name_for(b)
        return result

    def _play_search(self, searcher, board, skill):
        if skill.temperature <= 0:
            info = searcher.search(board, max_depth=skill.depth or 64, time_limit=skill.time)
            return self._search_result(board, info)

        # Weaker levels: score every root move, then pick with a softmax whose
        # temperature lets the engine make human-sized mistakes.
        start = time.monotonic()
        scored = searcher.score_root_moves(board, max(1, skill.depth), time_limit=skill.time)
        best_move, best_score = scored[0]
        if best_score >= MATE_BOUND and skill.level >= 4:
            choice = best_move, best_score
        else:
            weights = [math.exp(max(-50.0, (s - best_score) / skill.temperature)) for _, s in scored]
            choice = self.rng.choices(scored, weights=weights)[0]
        move, score = choice
        info = SearchInfo(max(1, skill.depth), score, searcher.nodes, time.monotonic() - start, [move])
        return self._search_result(board, info, move)

    def analyze(self, board, time_limit=2.0, on_info=None):
        """Full-strength analysis of the position: eval, best move and principal variation."""
        if board.is_game_over(claim_draw=False):
            return None
        out = None
        tb = self.tablebase.probe_root(board)
        if tb is not None:
            out = self._tb_result(board, tb)
        else:
            info = self._with_searcher(
                lambda s: s.search(board, time_limit=time_limit, on_info=on_info))
            out = self._search_result(board, info)
        out["book"] = [board.san(m) for m, _ in self.book.candidates(board)]
        out["opening"] = self.book.name_for(board)
        return out
