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


# Win/draw/loss model: the chance that strong players convert an evaluation.
# P(win) = 1 / (1 + exp((A - cp) / B)): +110 cp is a coin flip between a win and a
# draw, and an equal position is drawn about three times in four. This is a model of
# the engine's evaluation, not statistics from real games.
WDL_A, WDL_B = 110.0, 55.0


def _logistic(x):
    return 1.0 / (1.0 + math.exp(max(-60.0, min(60.0, x))))


def wdl_of_eval(ev):
    """White's chances in whole percent: {"w", "d", "l"} that add up to 100."""
    if ev is None:
        return None
    if "mate" in ev:
        return {"w": 100, "d": 0, "l": 0} if ev["mate"] > 0 else {"w": 0, "d": 0, "l": 100}
    if "tb" in ev:
        if ev["tb"] >= 2:
            return {"w": 100, "d": 0, "l": 0}
        if ev["tb"] <= -2:
            return {"w": 0, "d": 0, "l": 100}
        return {"w": 0, "d": 100, "l": 0}
    cp = ev.get("cp", 0)
    w = round(100 * _logistic((WDL_A - cp) / WDL_B))
    l = round(100 * _logistic((WDL_A + cp) / WDL_B))
    return {"w": w, "d": 100 - w - l, "l": l}


def _wdl_from_permille(wdl, sign):
    """UCI "wdl W D L" (per mille, side to move) -> White's chances in whole percent."""
    try:
        w, d, l = (max(0, int(x)) for x in wdl)
    except (TypeError, ValueError):
        return None
    total = w + d + l
    if not total:
        return None
    if sign < 0:
        w, l = l, w
    pw, pl = round(100 * w / total), round(100 * l / total)
    return {"w": pw, "d": max(0, 100 - pw - pl), "l": pl}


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
            "wdl": wdl_of_eval({"tb": wdl}),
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
            "wdl": wdl_of_eval(white_pov_eval(info.score, board.turn)),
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

    @staticmethod
    def _line(board, info):
        ev = white_pov_eval(info.score, board.turn)
        return {"move": info.pv[0].uci(), "san": board.san(info.pv[0]), "eval": ev,
                "wdl": wdl_of_eval(ev), "pv": pv_to_san(board, info.pv[:10]),
                "depth": info.depth, "_score": info.score}

    def describe(self, board, raw):
        """Shape an outside engine's lines (Stockfish in the browser) like analyze() does.

        raw = {"lines": [{"pv": [uci, ...], "cp": int | None, "mate": int | None,
                          "wdl": [win, draw, loss] per mille | None, "depth": int}],
               "nodes": int, "nps": int, "time": seconds}
        Scores and WDL are from the side to move, as UCI engines report them. A position
        in the tablebase gets the exact tablebase answer instead.
        """
        if board.is_game_over(claim_draw=False):
            return None
        tb = self.tablebase.probe_root(board)
        if tb is not None:
            out = self._tb_result(board, tb)
            out["lines"] = [{k: out[k] for k in ("move", "san", "eval", "wdl", "pv")}]
        else:
            sign = 1 if board.turn == chess.WHITE else -1
            found = []
            for ln in (raw or {}).get("lines") or []:
                pv = []
                b = board.copy(stack=False)
                for u in (ln.get("pv") or [])[:30]:
                    try:
                        m = chess.Move.from_uci(str(u))
                    except ValueError:
                        break
                    if not b.is_legal(m):
                        break
                    pv.append(m)
                    b.push(m)
                if not pv or any(f["move"] == pv[0].uci() for f in found):
                    continue
                if ln.get("mate") is not None:
                    ev = {"mate": int(ln["mate"]) * sign}
                else:
                    ev = {"cp": int(ln.get("cp") or 0) * sign}
                wdl = _wdl_from_permille(ln.get("wdl"), sign) or wdl_of_eval(ev)
                found.append({"move": pv[0].uci(), "san": board.san(pv[0]), "eval": ev, "wdl": wdl,
                              "pv": pv_to_san(board, pv[:12]), "pv_uci": [m.uci() for m in pv],
                              "depth": int(ln.get("depth") or 0)})
            if not found:
                return None
            best = found[0]
            out = {
                "move": best["move"], "san": best["san"], "source": "stockfish",
                "eval": best["eval"], "wdl": best["wdl"], "pv": best["pv"], "pv_uci": best["pv_uci"],
                "depth": best["depth"], "nodes": int(raw.get("nodes") or 0),
                "nps": int(raw.get("nps") or 0), "time": float(raw.get("time") or 0),
                "lines": [{k: ln[k] for k in ("move", "san", "eval", "wdl", "pv", "depth")} for ln in found],
            }
        out["book"] = [board.san(m) for m, _ in self.book.candidates(board)]
        out["opening"] = self.book.name_for(board)
        return out

    def analyze(self, board, time_limit=2.0, on_info=None, lines=1):
        """Full-strength analysis: eval, win/draw/loss, best move and principal variation.

        With lines > 1 it also finds the next best moves (multi-PV), each with its own
        eval and win/draw/loss, in out["lines"] (best first).
        """
        if board.is_game_over(claim_draw=False):
            return None
        out = None
        tb = self.tablebase.probe_root(board)
        if tb is not None:
            out = self._tb_result(board, tb)
            out["lines"] = [{k: out[k] for k in ("move", "san", "eval", "wdl", "pv")}]
        else:
            lines = max(1, min(int(lines), board.legal_moves.count()))

            def run(s):
                main_time = time_limit if lines == 1 else time_limit * 0.55
                info = s.search(board, time_limit=main_time, on_info=on_info)
                found = [self._line(board, info)]
                excluded = [info.pv[0]]
                for _ in range(1, lines):
                    # Other moves, searched no deeper than the best one so scores compare.
                    alt = s.search(board, max_depth=info.depth, exclude=excluded,
                                   time_limit=time_limit * 0.45 / (lines - 1))
                    if alt is None:
                        break
                    found.append(self._line(board, alt))
                    excluded.append(alt.pv[0])
                return info, found

            info, found = self._with_searcher(run)
            out = self._search_result(board, info)
            found[1:] = sorted(found[1:], key=lambda ln: ln["_score"], reverse=True)
            for ln in found:
                del ln["_score"]
            out["lines"] = found
        out["book"] = [board.san(m) for m, _ in self.book.candidates(board)]
        out["opening"] = self.book.name_for(board)
        return out
