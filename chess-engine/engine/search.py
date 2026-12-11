"""Alpha-beta search.

Negamax principal-variation search with iterative deepening and aspiration windows,
a transposition table, quiescence search, null-move pruning, late move reductions,
reverse futility and futility pruning, check extensions, killer and history move
ordering, mate-distance pruning, repetition and fifty-move detection, and optional
endgame tablebase probes at interior nodes.
"""

import os
import time
from dataclasses import dataclass, field

import chess

from .evaluate import PIECE_VALUE, evaluate

INF = 1_000_000
MATE = 100_000
MATE_BOUND = MATE - 1_000          # scores beyond this are "mate in N"
TB_WIN = 90_000                    # tablebase wins rank just below real mates
MAX_PLY = 96

EXACT, LOWER, UPPER = 0, 1, 2

PAWN = chess.PAWN


class SearchStopped(Exception):
    """Raised inside the tree when the time or node budget runs out."""


@dataclass
class SearchInfo:
    depth: int
    score: int                     # side to move's point of view, centipawns or mate score
    nodes: int
    time: float
    pv: list = field(default_factory=list)

    @property
    def nps(self):
        return int(self.nodes / self.time) if self.time > 0 else 0


def score_to_tt(score, ply):
    if score >= MATE_BOUND:
        return score + ply
    if score <= -MATE_BOUND:
        return score - ply
    return score


def score_from_tt(score, ply):
    if score >= MATE_BOUND:
        return score - ply
    if score <= -MATE_BOUND:
        return score + ply
    return score


def mate_in(score):
    """Moves to mate (positive: side to move mates; negative: gets mated), or None."""
    if score >= MATE_BOUND:
        return (MATE - score + 1) // 2
    if score <= -MATE_BOUND:
        return -((MATE + score) // 2)
    return None


def _has_non_pawn_material(board, color):
    own = board.occupied_co[color]
    return bool(own & (board.knights | board.bishops | board.rooks | board.queens))


class Searcher:
    def __init__(self, tablebase=None, tt_size=None):
        self.tt = {}
        # ~200-400 bytes per entry; the default keeps two workers well inside 512 MB.
        self.tt_size = tt_size or int(os.environ.get("TT_SIZE", "250000"))
        self.tablebase = tablebase if tablebase is not None and tablebase.has_local else None
        self.history = [[0] * 4096 for _ in range(2)]
        self.killers = [[None, None] for _ in range(MAX_PLY + 2)]
        self.pv_table = {}
        self.stack = []
        self.nodes = 0
        self.deadline = None
        self.node_limit = None
        self.can_stop = False
        self.seldepth = 0
        self.root_exclude = set()

    # ------------------------------------------------------------------ API

    def search(self, board, max_depth=64, time_limit=None, node_limit=None, on_info=None, exclude=()):
        """Iteratively deepen until a limit is hit. Returns the last completed SearchInfo.

        Root moves in `exclude` are skipped, which finds the best *other* move: run it
        repeatedly for the top N lines ("multi-PV").
        """
        board = board.copy()
        self.root_exclude = set(exclude)
        root_moves = [m for m in board.legal_moves if m not in self.root_exclude]
        if not root_moves:
            return None

        self._prepare(board, time_limit, node_limit)
        start = time.monotonic()
        base_stack = list(self.stack)
        best = None
        score = 0

        for depth in range(1, max_depth + 1):
            self.stack = list(base_stack)
            try:
                score = self._aspiration(board, depth, score)
            except SearchStopped:
                break
            pv = self._clean_pv(board, self.pv_table.get(0, []))
            if not pv:
                pv = [best.pv[0]] if best and best.pv else [root_moves[0]]
            best = SearchInfo(depth, score, self.nodes, time.monotonic() - start, pv)
            self.can_stop = True
            if on_info:
                on_info(best)

            if len(root_moves) == 1 and depth >= 4:
                break
            m = mate_in(score)
            if m is not None and depth >= 2 * abs(m) + 2:
                break
            if self.deadline is not None:
                elapsed = time.monotonic() - start
                # Another iteration usually costs several times the previous one.
                if elapsed > (self.deadline - start) * 0.45:
                    break
        return best

    def score_root_moves(self, board, depth, time_limit=None):
        """Full-window score for every legal move (used for weaker skill levels).

        Returns a list of (move, score) sorted best first, scores from the side to
        move's point of view.
        """
        board = board.copy()
        self._prepare(board, time_limit, None)
        self.can_stop = False
        moves = self._order_moves(board, None, 0)
        key = self._key(board)
        results = []
        for i, move in enumerate(moves):
            # Always score a handful of moves; after that respect the clock.
            self.can_stop = i >= 4
            board.push(move)
            self.stack.append(key)
            try:
                s = -self._negamax(board, depth - 1, -INF, INF, 1)
            except SearchStopped:
                break
            finally:
                self.stack.pop()
                board.pop()
            results.append((move, s))
        results.sort(key=lambda ms: ms[1], reverse=True)
        return results

    # ------------------------------------------------------------ internals

    @staticmethod
    def _key(board):
        return hash(board._transposition_key())

    def _prepare(self, board, time_limit, node_limit):
        self.nodes = 0
        self.seldepth = 0
        self.node_limit = node_limit
        self.deadline = time.monotonic() + time_limit if time_limit else None
        self.can_stop = False
        self.pv_table = {}
        self.killers = [[None, None] for _ in range(MAX_PLY + 2)]
        for side in self.history:
            for i in range(4096):
                side[i] >>= 2
        if len(self.tt) > self.tt_size:
            self.tt.clear()
        # Positions since the last irreversible move, for repetition detection.
        hist = []
        b = board.copy()
        while b.move_stack and len(hist) < board.halfmove_clock:
            b.pop()
            hist.append(self._key(b))
        hist.reverse()
        self.stack = hist

    def _check_limits(self):
        if not self.can_stop:
            return
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise SearchStopped
        if self.node_limit is not None and self.nodes >= self.node_limit:
            raise SearchStopped

    def _aspiration(self, board, depth, prev):
        if depth < 4 or abs(prev) >= MATE_BOUND:
            return self._negamax(board, depth, -INF, INF, 0)
        delta = 40
        alpha, beta = prev - delta, prev + delta
        while True:
            score = self._negamax(board, depth, alpha, beta, 0)
            if score <= alpha:
                alpha = max(-INF, alpha - delta)
            elif score >= beta:
                beta = min(INF, beta + delta)
            else:
                return score
            delta *= 3
            if delta > 1500:
                alpha, beta = -INF, INF

    def _is_repetition(self, board):
        hm = board.halfmove_clock
        if hm < 4:
            return False
        key = self._key(board)
        stack = self.stack
        n = len(stack)
        i = 2
        while i <= hm and i <= n:
            if stack[n - i] == key:
                return True
            i += 2
        return False

    def _clean_pv(self, board, pv):
        """Keep only the legal prefix of a PV (defensive against stale entries)."""
        b = board.copy(stack=False)
        out = []
        for m in pv:
            if m is None or not b.is_legal(m):
                break
            out.append(m)
            b.push(m)
        return out

    def _order_moves(self, board, tt_move, ply):
        killers = self.killers[ply] if ply < len(self.killers) else (None, None)
        hist = self.history[board.turn]
        enemy = board.occupied_co[not board.turn]
        piece_type_at = board.piece_type_at
        scored = []
        for m in board.legal_moves:
            to = m.to_square
            if m == tt_move:
                s = 100_000_000
            elif enemy & chess.BB_SQUARES[to]:
                s = 10_000_000 + 100 * piece_type_at(to) - piece_type_at(m.from_square)
                if m.promotion:
                    s += 1000 * m.promotion
            elif m.promotion:
                s = 9_000_000 + m.promotion if m.promotion == chess.QUEEN else -1
            elif board.is_en_passant(m):
                s = 10_000_000 + 100 * PAWN - PAWN
            elif m == killers[0]:
                s = 8_000_000
            elif m == killers[1]:
                s = 7_000_000
            else:
                s = hist[m.from_square * 64 + to]
            scored.append((s, m))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [m for _, m in scored]

    def _store(self, key, depth, flag, score, move, ply):
        self.tt[key] = (depth, flag, score_to_tt(score, ply), move)

    def _negamax(self, board, depth, alpha, beta, ply):
        self.nodes += 1
        if not self.nodes & 1023:
            self._check_limits()
        self.pv_table[ply] = []
        if ply > self.seldepth:
            self.seldepth = ply

        pv_node = beta - alpha > 1
        in_check = board.is_check()

        if ply > 0:
            if board.halfmove_clock >= 100 or self._is_repetition(board):
                return 0
            if board.is_insufficient_material():
                return 0
            # Mate distance pruning.
            alpha = max(alpha, -MATE + ply)
            beta = min(beta, MATE - ply - 1)
            if alpha >= beta:
                return alpha
            if ply >= MAX_PLY:
                return evaluate(board)

        if in_check:
            depth += 1
        if depth <= 0:
            return self._qsearch(board, alpha, beta, ply)

        key = self._key(board)
        tt_move = None
        entry = self.tt.get(key)
        if entry is not None:
            e_depth, e_flag, e_score, tt_move = entry
            if ply > 0 and not pv_node and e_depth >= depth:
                s = score_from_tt(e_score, ply)
                if e_flag == EXACT:
                    return s
                if e_flag == LOWER and s >= beta:
                    return s
                if e_flag == UPPER and s <= alpha:
                    return s

        # Endgame tablebase (local Syzygy files only; probing is fast).
        tb = self.tablebase
        if (tb is not None and ply > 0 and not board.castling_rights
                and chess.popcount(board.occupied) <= tb.max_pieces):
            wdl = tb.probe_wdl_local(board)
            if wdl is not None:
                if wdl >= 2:
                    s = TB_WIN - ply
                elif wdl <= -2:
                    s = -TB_WIN + ply
                else:
                    s = 0                  # draws and 50-move-rule ("cursed") results
                self._store(key, MAX_PLY, EXACT, s, None, ply)
                return s

        static = -INF if in_check else evaluate(board)

        if not pv_node and not in_check:
            # Reverse futility: far above beta at low depth, assume it holds.
            if depth <= 3 and abs(beta) < MATE_BOUND and static - 110 * depth >= beta:
                return static
            # Null move: give the opponent a free move; if we are still above beta, cut.
            if (depth >= 3 and static >= beta and _has_non_pawn_material(board, board.turn)
                    and board.move_stack and board.peek() != chess.Move.null()):
                r = 2 + depth // 4
                board.push(chess.Move.null())
                self.stack.append(key)
                try:
                    score = -self._negamax(board, depth - 1 - r, -beta, -beta + 1, ply + 1)
                finally:
                    self.stack.pop()
                    board.pop()
                if score >= beta:
                    return beta if score >= MATE_BOUND else score

        moves = self._order_moves(board, tt_move, ply)
        if not moves:
            return -MATE + ply if in_check else 0
        if ply == 0 and self.root_exclude:
            moves = [m for m in moves if m not in self.root_exclude]

        futile = (not pv_node and not in_check and depth <= 2
                  and abs(alpha) < MATE_BOUND and static + (0, 150, 320)[depth] <= alpha)

        best = -INF
        best_move = None
        orig_alpha = alpha
        searched = 0
        killers = self.killers[ply]
        enemy = board.occupied_co[not board.turn]

        self.stack.append(key)
        try:
            for move in moves:
                capture = bool(enemy & chess.BB_SQUARES[move.to_square]) or board.is_en_passant(move)
                quiet = not capture and not move.promotion
                board.push(move)
                gives_check = board.is_check()

                if futile and quiet and searched and not gives_check:
                    board.pop()
                    continue

                new_depth = depth - 1
                try:
                    if searched == 0:
                        score = -self._negamax(board, new_depth, -beta, -alpha, ply + 1)
                    else:
                        r = 0
                        if (depth >= 3 and searched >= 3 and quiet and not in_check
                                and not gives_check and move != killers[0] and move != killers[1]):
                            r = 1 + (searched >= 8) + (depth >= 6) - pv_node
                            r = max(0, min(r, new_depth - 1))
                        score = -self._negamax(board, new_depth - r, -alpha - 1, -alpha, ply + 1)
                        if r and score > alpha:
                            score = -self._negamax(board, new_depth, -alpha - 1, -alpha, ply + 1)
                        if alpha < score < beta:
                            score = -self._negamax(board, new_depth, -beta, -alpha, ply + 1)
                finally:
                    board.pop()
                searched += 1

                if score > best:
                    best = score
                    best_move = move
                    if score > alpha:
                        alpha = score
                        self.pv_table[ply] = [move] + self.pv_table.get(ply + 1, [])
                        if score >= beta:
                            if quiet:
                                if killers[0] != move:
                                    killers[1] = killers[0]
                                    killers[0] = move
                                idx = move.from_square * 64 + move.to_square
                                h = self.history[board.turn]
                                h[idx] = min(h[idx] + depth * depth, 1_000_000)
                            break
        finally:
            self.stack.pop()

        if best >= beta:
            flag = LOWER
        elif best > orig_alpha:
            flag = EXACT
        else:
            flag = UPPER
        self._store(key, depth, flag, best, best_move, ply)
        return best

    def _qsearch(self, board, alpha, beta, ply):
        self.nodes += 1
        if not self.nodes & 1023:
            self._check_limits()
        self.pv_table[ply] = []
        if ply > self.seldepth:
            self.seldepth = ply

        in_check = board.is_check()
        if ply >= MAX_PLY:
            return evaluate(board)

        if in_check:
            stand = -INF
            moves = self._order_moves(board, None, min(ply, MAX_PLY))
            if not moves:
                return -MATE + ply
        else:
            stand = evaluate(board)
            if stand >= beta:
                return stand
            if stand > alpha:
                alpha = stand
            moves = self._capture_moves(board)

        best = stand
        them = not board.turn
        for move in moves:
            if not in_check:
                victim = PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square)
                gain = PIECE_VALUE[victim] if victim else 0
                if move.promotion:
                    gain += PIECE_VALUE[move.promotion] - PIECE_VALUE[PAWN]
                # Delta pruning: even winning this material cannot raise alpha.
                if stand + gain + 200 < alpha:
                    continue
                # Cheap SEE stand-in: don't take a defended cheaper piece with a dearer one.
                attacker = board.piece_type_at(move.from_square)
                if (not move.promotion and victim
                        and PIECE_VALUE[attacker] > PIECE_VALUE[victim] + 50
                        and board.is_attacked_by(them, move.to_square)):
                    continue
            board.push(move)
            try:
                score = -self._qsearch(board, -beta, -alpha, ply + 1)
            finally:
                board.pop()
            if score > best:
                best = score
                if score > alpha:
                    alpha = score
                    self.pv_table[ply] = [move] + self.pv_table.get(ply + 1, [])
                    if score >= beta:
                        break
        return best

    def _capture_moves(self, board):
        scored = []
        for m in board.generate_legal_captures():
            victim = PAWN if board.is_en_passant(m) else board.piece_type_at(m.to_square)
            s = 100 * victim - board.piece_type_at(m.from_square) + (1000 if m.promotion else 0)
            scored.append((s, m))
        # Quiet queen promotions are tactical too.
        promo_from = board.pawns & board.occupied_co[board.turn] & (
            chess.BB_RANK_7 if board.turn == chess.WHITE else chess.BB_RANK_2)
        if promo_from:
            for m in board.generate_legal_moves(from_mask=promo_from):
                if m.promotion == chess.QUEEN and not board.is_capture(m):
                    scored.append((900, m))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [m for _, m in scored]
