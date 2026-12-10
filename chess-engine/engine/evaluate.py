"""Static evaluation.

A tapered (middlegame/endgame) evaluation in centipawns, from the point of view of
the side to move. The piece-square tables are the PeSTO tables by Ronald Friederich
(public domain, published on the Chess Programming Wiki); on top of them sit pawn
structure, mobility, rook files, king shelter, a bishop pair bonus, a "mop-up" term
that drives a lone king to the edge, and scaling for drawish material.
"""

import chess

PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING = range(1, 7)

MG_VALUE = [0, 82, 337, 365, 477, 1025, 0]
EG_VALUE = [0, 94, 281, 297, 512, 936, 0]
PHASE_INC = [0, 0, 1, 1, 2, 4, 0]
MAX_PHASE = 24

# Simple values used for move ordering, SEE-style pruning and the UI.
PIECE_VALUE = [0, 100, 320, 330, 500, 950, 20000]

# Tables are written rank 8 first, as seen from White's side of the board.
# For a square in python-chess numbering (a1 = 0): White uses sq ^ 56, Black uses sq.
_MG = {
    PAWN: [
        0, 0, 0, 0, 0, 0, 0, 0,
        98, 134, 61, 95, 68, 126, 34, -11,
        -6, 7, 26, 31, 65, 56, 25, -20,
        -14, 13, 6, 21, 23, 12, 17, -23,
        -27, -2, -5, 12, 17, 6, 10, -25,
        -26, -4, -4, -10, 3, 3, 33, -12,
        -35, -1, -20, -23, -15, 24, 38, -22,
        0, 0, 0, 0, 0, 0, 0, 0,
    ],
    KNIGHT: [
        -167, -89, -34, -49, 61, -97, -15, -107,
        -73, -41, 72, 36, 23, 62, 7, -17,
        -47, 60, 37, 65, 84, 129, 73, 44,
        -9, 17, 19, 53, 37, 69, 18, 22,
        -13, 4, 16, 13, 28, 19, 21, -8,
        -23, -9, 12, 10, 19, 17, 25, -16,
        -29, -53, -12, -3, -1, 18, -14, -19,
        -105, -21, -58, -33, -17, -28, -19, -23,
    ],
    BISHOP: [
        -29, 4, -82, -37, -25, -42, 7, -8,
        -26, 16, -18, -13, 30, 59, 18, -47,
        -16, 37, 43, 40, 35, 50, 37, -2,
        -4, 5, 19, 50, 37, 37, 7, -2,
        -6, 13, 13, 26, 34, 12, 10, 4,
        0, 15, 15, 15, 14, 27, 18, 10,
        4, 15, 16, 0, 7, 21, 33, 1,
        -33, -3, -14, -21, -13, -12, -39, -21,
    ],
    ROOK: [
        32, 42, 32, 51, 63, 9, 31, 43,
        27, 32, 58, 62, 80, 67, 26, 44,
        -5, 19, 26, 36, 17, 45, 61, 16,
        -24, -11, 7, 26, 24, 35, -8, -20,
        -36, -26, -12, -1, 9, -7, 6, -23,
        -45, -25, -16, -17, 3, 0, -5, -33,
        -44, -16, -20, -9, -1, 11, -6, -71,
        -19, -13, 1, 17, 16, 7, -37, -26,
    ],
    QUEEN: [
        -28, 0, 29, 12, 59, 44, 43, 45,
        -24, -39, -5, 1, -16, 57, 28, 54,
        -13, -17, 7, 8, 29, 56, 47, 57,
        -27, -27, -16, -16, -1, 17, -2, 1,
        -9, -26, -9, -10, -2, -4, 3, -3,
        -14, 2, -11, -2, -5, 2, 14, 5,
        -35, -8, 11, 2, 8, 15, -3, 1,
        -1, -18, -9, 10, -15, -25, -31, -50,
    ],
    KING: [
        -65, 23, 16, -15, -56, -34, 2, 13,
        29, -1, -20, -7, -8, -4, -38, -29,
        -9, 24, 2, -16, -20, 6, 22, -22,
        -17, -20, -12, -27, -30, -25, -14, -36,
        -49, -1, -27, -39, -46, -44, -33, -51,
        -14, -14, -22, -46, -44, -30, -15, -27,
        1, 7, -8, -64, -43, -16, 9, 8,
        -15, 36, 12, -54, 8, -28, 24, 14,
    ],
}

_EG = {
    PAWN: [
        0, 0, 0, 0, 0, 0, 0, 0,
        178, 173, 158, 134, 147, 132, 165, 187,
        94, 100, 85, 67, 56, 53, 82, 84,
        32, 24, 13, 5, -2, 4, 17, 17,
        13, 9, -3, -7, -7, -8, 3, -1,
        4, 7, -6, 1, 0, -5, -1, -8,
        13, 8, 8, 10, 13, 0, 2, -7,
        0, 0, 0, 0, 0, 0, 0, 0,
    ],
    KNIGHT: [
        -58, -38, -13, -28, -31, -27, -63, -99,
        -25, -8, -25, -2, -9, -25, -24, -52,
        -24, -20, 10, 9, -1, -9, -19, -41,
        -17, 3, 22, 22, 22, 11, 8, -18,
        -18, -6, 16, 25, 16, 17, 4, -18,
        -23, -3, -1, 15, 10, -3, -20, -22,
        -42, -20, -10, -5, -2, -20, -23, -44,
        -29, -51, -23, -15, -22, -18, -50, -64,
    ],
    BISHOP: [
        -14, -21, -11, -8, -7, -9, -17, -24,
        -8, -4, 7, -12, -3, -13, -4, -14,
        2, -8, 0, -1, -2, 6, 0, 4,
        -3, 9, 12, 9, 14, 10, 3, 2,
        -6, 3, 13, 19, 7, 10, -3, -9,
        -12, -3, 8, 10, 13, 3, -7, -15,
        -14, -18, -7, -1, 4, -9, -15, -27,
        -23, -9, -23, -5, -9, -16, -5, -17,
    ],
    ROOK: [
        13, 10, 18, 15, 12, 12, 8, 5,
        11, 13, 13, 11, -3, 3, 8, 3,
        7, 7, 7, 5, 4, -3, -5, -3,
        4, 3, 13, 1, 2, 1, -1, 2,
        3, 5, 8, 4, -5, -6, -8, -11,
        -4, 0, -5, -1, -7, -12, -8, -16,
        -6, -6, 0, 2, -9, -9, -11, -3,
        -9, 2, 3, -1, -5, -13, 4, -20,
    ],
    QUEEN: [
        -9, 22, 22, 27, 27, 19, 10, 20,
        -17, 20, 32, 41, 58, 25, 30, 0,
        -20, 6, 9, 49, 47, 35, 19, 9,
        3, 22, 24, 45, 57, 40, 57, 36,
        -18, 28, 19, 47, 31, 34, 39, 23,
        -16, -27, 15, 6, 9, 17, 10, 5,
        -22, -23, -30, -16, -16, -23, -36, -32,
        -33, -28, -22, -43, -5, -32, -20, -41,
    ],
    KING: [
        -74, -35, -18, -18, -11, 15, 4, -17,
        -12, 17, 14, 17, 17, 38, 23, 11,
        10, 17, 23, 15, 20, 45, 44, 13,
        -8, 22, 24, 27, 26, 33, 26, 3,
        -18, -4, 21, 24, 27, 23, 9, -11,
        -19, -3, 11, 21, 23, 16, 7, -9,
        -27, -11, 4, 13, 14, 4, -5, -17,
        -53, -34, -21, -11, -28, -14, -24, -43,
    ],
}

# MG_TABLE[color][piece_type][square] = material + positional value.
MG_TABLE = [[[0] * 64 for _ in range(7)] for _ in range(2)]
EG_TABLE = [[[0] * 64 for _ in range(7)] for _ in range(2)]
for _pt in range(1, 7):
    for _sq in range(64):
        MG_TABLE[chess.WHITE][_pt][_sq] = MG_VALUE[_pt] + _MG[_pt][_sq ^ 56]
        EG_TABLE[chess.WHITE][_pt][_sq] = EG_VALUE[_pt] + _EG[_pt][_sq ^ 56]
        MG_TABLE[chess.BLACK][_pt][_sq] = MG_VALUE[_pt] + _MG[_pt][_sq]
        EG_TABLE[chess.BLACK][_pt][_sq] = EG_VALUE[_pt] + _EG[_pt][_sq]

# --- Pawn structure -------------------------------------------------------

FILE_MASKS = [chess.BB_FILES[f] for f in range(8)]
ADJACENT_FILES = [
    (FILE_MASKS[f - 1] if f > 0 else 0) | (FILE_MASKS[f + 1] if f < 7 else 0) for f in range(8)
]


def _front_span(color, sq):
    """Squares on the same and adjacent files strictly ahead of sq (for passed pawns)."""
    f, r = chess.square_file(sq), chess.square_rank(sq)
    files = FILE_MASKS[f] | ADJACENT_FILES[f]
    ahead = 0
    ranks = range(r + 1, 8) if color == chess.WHITE else range(0, r)
    for rr in ranks:
        ahead |= chess.BB_RANKS[rr]
    return files & ahead


PASSED_MASK = [[_front_span(c, sq) for sq in range(64)] for c in (chess.BLACK, chess.WHITE)]
# Index is the pawn's rank as seen from its own side (0..7).
PASSED_MG = [0, 5, 10, 15, 25, 40, 60, 0]
PASSED_EG = [0, 10, 20, 35, 60, 95, 140, 0]
DOUBLED_MG, DOUBLED_EG = -10, -20
ISOLATED_MG, ISOLATED_EG = -12, -14

_pawn_cache = {}


def _pawn_structure(white_pawns, black_pawns):
    """Returns (mg, eg, white_passed, black_passed) from White's point of view. Cached."""
    key = (white_pawns, black_pawns)
    hit = _pawn_cache.get(key)
    if hit is not None:
        return hit
    mg = eg = 0
    passed = [0, 0]
    for color, own, enemy, sign in (
        (chess.WHITE, white_pawns, black_pawns, 1),
        (chess.BLACK, black_pawns, white_pawns, -1),
    ):
        for f in range(8):
            n = chess.popcount(own & FILE_MASKS[f])
            if n > 1:
                mg += sign * DOUBLED_MG * (n - 1)
                eg += sign * DOUBLED_EG * (n - 1)
            if n and not own & ADJACENT_FILES[f]:
                mg += sign * ISOLATED_MG * n
                eg += sign * ISOLATED_EG * n
        for sq in chess.scan_forward(own):
            if not enemy & PASSED_MASK[color][sq]:
                rel = chess.square_rank(sq) if color == chess.WHITE else 7 - chess.square_rank(sq)
                mg += sign * PASSED_MG[rel]
                eg += sign * PASSED_EG[rel]
                passed[color] |= chess.BB_SQUARES[sq]
    if len(_pawn_cache) > 200_000:
        _pawn_cache.clear()
    result = (mg, eg, passed[chess.WHITE], passed[chess.BLACK])
    _pawn_cache[key] = result
    return result


# --- Other terms ----------------------------------------------------------

MOBILITY_MG = [0, 0, 4, 5, 2, 1, 0]
MOBILITY_EG = [0, 0, 4, 5, 4, 2, 0]
ROOK_OPEN_MG, ROOK_OPEN_EG = 25, 10
ROOK_SEMI_MG, ROOK_SEMI_EG = 12, 6
BISHOP_PAIR_MG, BISHOP_PAIR_EG = 30, 50
SHIELD_BONUS = 12
TEMPO = 10

CENTER_DISTANCE = [
    max(3 - min(chess.square_file(s), 7 - chess.square_file(s)),
        3 - min(chess.square_rank(s), 7 - chess.square_rank(s)))
    for s in range(64)
]


def _king_shelter(board, color, king_sq, own_pawns):
    """Middlegame bonus for pawns directly in front of a castled-looking king."""
    rank = chess.square_rank(king_sq)
    home = 0 if color == chess.WHITE else 7
    if rank != home:
        return 0
    f = chess.square_file(king_sq)
    files = FILE_MASKS[f] | ADJACENT_FILES[f]
    step = 1 if color == chess.WHITE else -1
    zone = files & (chess.BB_RANKS[home + step] | chess.BB_RANKS[home + 2 * step])
    return SHIELD_BONUS * min(3, chess.popcount(own_pawns & zone))


def evaluate(board: chess.Board) -> int:
    """Centipawn score from the side to move's point of view."""
    mg = [0, 0]
    eg = [0, 0]
    phase = 0
    occupied = board.occupied
    pawns = board.pawns
    white_pawns = pawns & board.occupied_co[chess.WHITE]
    black_pawns = pawns & board.occupied_co[chess.BLACK]
    nonpawn = [0, 0]
    bishops = [0, 0]

    for color in (chess.WHITE, chess.BLACK):
        own_occ = board.occupied_co[color]
        mgt = MG_TABLE[color]
        egt = EG_TABLE[color]
        own_pawns = white_pawns if color == chess.WHITE else black_pawns
        m = e = 0
        for pt in (PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING):
            bb = board.pieces_mask(pt, color)
            if not bb:
                continue
            mt, et = mgt[pt], egt[pt]
            for sq in chess.scan_forward(bb):
                m += mt[sq]
                e += et[sq]
                if pt != PAWN and pt != KING:
                    mob = chess.popcount(board.attacks_mask(sq) & ~own_occ)
                    m += MOBILITY_MG[pt] * mob
                    e += MOBILITY_EG[pt] * mob
                    phase += PHASE_INC[pt]
                    nonpawn[color] += PIECE_VALUE[pt]
                    if pt == ROOK:
                        fm = FILE_MASKS[chess.square_file(sq)]
                        if not pawns & fm:
                            m += ROOK_OPEN_MG
                            e += ROOK_OPEN_EG
                        elif not own_pawns & fm:
                            m += ROOK_SEMI_MG
                            e += ROOK_SEMI_EG
                    elif pt == BISHOP:
                        bishops[color] += 1
                elif pt == KING:
                    m += _king_shelter(board, color, sq, own_pawns)
        if bishops[color] >= 2:
            m += BISHOP_PAIR_MG
            e += BISHOP_PAIR_EG
        mg[color] = m
        eg[color] = e

    pmg, peg, _, _ = _pawn_structure(white_pawns, black_pawns)
    mg_score = mg[chess.WHITE] - mg[chess.BLACK] + pmg
    eg_score = eg[chess.WHITE] - eg[chess.BLACK] + peg

    phase = min(phase, MAX_PHASE)
    # int(x / n) rounds toward zero, so both colours are treated identically.
    score = int((mg_score * phase + eg_score * (MAX_PHASE - phase)) / MAX_PHASE)

    # Endgame knowledge: mop-up and drawish-material scaling.
    if phase <= 8:
        score += _mop_up(board, score, white_pawns, black_pawns)
    score = _scale_drawish(score, nonpawn, white_pawns, black_pawns)

    if board.turn == chess.BLACK:
        score = -score
    return score + TEMPO


def _mop_up(board, score, white_pawns, black_pawns):
    """When one side is far ahead, push the losing king to the edge and bring kings together."""
    if abs(score) < 400:
        return 0
    strong = chess.WHITE if score > 0 else chess.BLACK
    weak_pawns = black_pawns if strong == chess.WHITE else white_pawns
    if weak_pawns:
        return 0
    wk = board.king(strong)
    lk = board.king(not strong)
    if wk is None or lk is None:
        return 0
    dist = chess.square_distance(wk, lk)
    bonus = 10 * CENTER_DISTANCE[lk] + 4 * (7 - dist)
    return bonus if strong == chess.WHITE else -bonus


def _scale_drawish(score, nonpawn, white_pawns, black_pawns):
    """Scale down scores where the stronger side cannot realistically win."""
    if score == 0:
        return 0
    strong = chess.WHITE if score > 0 else chess.BLACK
    strong_pawns = white_pawns if strong == chess.WHITE else black_pawns
    if strong_pawns:
        return score
    # No pawns: a single minor piece more is not enough to mate.
    diff = nonpawn[strong] - nonpawn[not strong]
    if nonpawn[strong] <= PIECE_VALUE[BISHOP] or diff <= PIECE_VALUE[BISHOP]:
        return int(score / 8)
    return score
