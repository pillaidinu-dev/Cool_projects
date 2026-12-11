import random

import chess
import pytest

from engine import Engine, OpeningBook, Searcher, Tablebase, evaluate
from engine.book import LINES
from engine.search import mate_in


def offline_engine(**kw):
    return Engine(tablebase=Tablebase(path="", online=False), rng=random.Random(1), **kw)


# ------------------------------------------------------------- evaluation

@pytest.mark.parametrize("fen", [
    chess.STARTING_FEN,
    "r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4",
    "r3k2r/pp1n1ppp/2p1pn2/q7/1bPP4/2N1PN2/PP1B1PPP/R2QKB1R w KQkq - 0 9",
    "8/5pk1/6p1/3P4/2P5/8/5PPP/6K1 w - - 0 1",
])
def test_evaluation_is_colour_symmetric(fen):
    board = chess.Board(fen)
    assert evaluate(board) == evaluate(board.mirror())


def test_material_matters():
    up_a_queen = chess.Board("rnb1kbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1")
    assert evaluate(up_a_queen) > 800


def test_lone_minor_piece_is_drawish():
    assert abs(evaluate(chess.Board("8/8/4k3/8/8/3NK3/8/8 w - - 0 1"))) < 60


# ----------------------------------------------------------------- search

@pytest.mark.parametrize("fen,best", [
    ("r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5Q2/PPPP1PPP/RNB1K1NR w KQkq - 2 3", "f3f7"),  # mate in 1
    ("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "d1d8"),                               # back rank
    ("r2qkb1r/pp2nppp/3p4/2pNN1B1/2BnP3/3P4/PPP2PPP/R2bK2R w KQkq - 1 1", "d5f6"),     # mate in 2
])
def test_finds_mates(fen, best):
    info = Searcher().search(chess.Board(fen), time_limit=5)
    assert info.pv[0].uci() == best
    assert mate_in(info.score) is not None and mate_in(info.score) > 0


def test_wins_hanging_queen():
    board = chess.Board("rnb1kbnr/pppp1ppp/8/4p1q1/4P3/3P4/PPP2PPP/RNBQKBNR w KQkq - 1 3")
    info = Searcher().search(board, time_limit=2)
    assert info.pv[0] == chess.Move.from_uci("c1g5")


def test_avoids_stalemating_when_winning():
    # Qb6?? would be stalemate; any sensible engine keeps the win.
    board = chess.Board("k7/8/2K5/8/8/8/8/1Q6 w - - 0 1")
    info = Searcher().search(board, time_limit=2)
    board.push(info.pv[0])
    assert not board.is_stalemate()


def test_repetition_detection_uses_game_history():
    board = chess.Board()
    for san in "Nf3 Nf6 Ng1 Ng8 Nf3 Nf6 Ng1".split():
        board.push_san(san)
    s = Searcher()
    s._prepare(board, None, None)
    s.stack.append(s._key(board))
    board.push_san("Ng8")                 # back to a position seen before
    assert s._is_repetition(board)


def test_respects_node_limit():
    info = Searcher().search(chess.Board(), node_limit=5000)
    assert info is not None and info.nodes < 20000


def test_no_legal_moves_returns_none():
    mated = chess.Board("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3")
    assert Searcher().search(mated, time_limit=1) is None


# ------------------------------------------------------------------- book

def test_every_book_line_is_legal():
    for name, line in LINES:
        board = chess.Board()
        for san in line.split():
            board.push_san(san)          # raises on an illegal or ambiguous move


def test_book_names_and_picks():
    book = OpeningBook()
    board = chess.Board()
    for san in "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6".split():
        board.push_san(san)
    assert book.name_for(board) == "Sicilian: Open"
    assert book.pick(board, random.Random(0)) in board.legal_moves
    assert book.pick(chess.Board("8/8/8/4k3/8/8/8/4K2Q w - - 0 1")) is None


# ------------------------------------------------------------ skill levels

@pytest.mark.parametrize("level", [1, 4, 7, 10])
def test_every_level_plays_legal_moves(level):
    eng = offline_engine()
    board = chess.Board("r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/3P1N2/PPP2PPP/RNBQK2R w KQkq - 1 5")
    board = chess.Board(board.fen())
    res = eng.play(board, level)
    assert chess.Move.from_uci(res["move"]) in board.legal_moves
    assert res["level"] == level


def test_engine_uses_the_book_in_the_opening():
    res = offline_engine().play(chess.Board(), 10)
    assert res["source"] == "book"


def test_engine_mates_with_king_and_queen():
    eng = offline_engine()
    board = chess.Board("8/8/8/4k3/8/8/8/4K2Q w - - 0 1")
    while not board.is_game_over() and board.ply() < 60:
        board.push_uci(eng.play(board, 8)["move"])
    assert board.is_checkmate()


# --------------------------------------------------------------- tablebase

def test_online_tablebase_result_is_used():
    tb = Tablebase(path="", online=True)
    calls = []

    def fake_fetch(fen):
        calls.append(fen)
        return {"category": "win", "dtz": 3, "dtm": 13,
                "moves": [{"uci": "h1h5", "san": "Qh5+", "category": "loss"}]}

    tb._fetch = fake_fetch
    eng = Engine(tablebase=tb, rng=random.Random(0))
    board = chess.Board("8/8/8/4k3/8/8/8/4K2Q w - - 0 1")
    res = eng.play(board, 10)
    assert res["source"] == "tablebase"
    assert res["move"] == "h1h5"
    assert res["eval"]["tb"] == 2
    # Cached: a second probe of the same position does not refetch.
    eng.play(board, 10)
    assert len(calls) == 1


def test_tablebase_failure_falls_back_to_search():
    tb = Tablebase(path="", online=True)

    def broken(fen):
        raise OSError("offline")

    tb._fetch = broken
    res = Engine(tablebase=tb).play(chess.Board("8/8/8/4k3/8/8/8/4K2Q w - - 0 1"), 8)
    assert res["source"] == "search"


def test_low_levels_skip_the_tablebase():
    tb = Tablebase(path="", online=True)
    tb._fetch = lambda fen: pytest.fail("level 3 should not probe")
    res = Engine(tablebase=tb).play(chess.Board("8/8/8/4k3/8/8/8/4K2Q w - - 0 1"), 3)
    assert res["source"] == "search"


def test_analyze_reports_eval_and_pv():
    out = offline_engine().analyze(chess.Board("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"), time_limit=1)
    assert out["san"] == "Rd8#"
    assert out["eval"] == {"mate": 1}


# --------------------------------------------------- win/draw/loss, multi-PV

from engine.engine import wdl_of_eval  # noqa: E402


@pytest.mark.parametrize("ev", [{"cp": c} for c in (-900, -150, -20, 0, 35, 120, 400)] +
                         [{"mate": 3}, {"mate": -2}, {"tb": 2}, {"tb": 0}, {"tb": -1}])
def test_wdl_adds_up_to_100(ev):
    w = wdl_of_eval(ev)
    assert w["w"] + w["d"] + w["l"] == 100 and min(w.values()) >= 0


def test_wdl_is_symmetric_and_monotonic():
    assert wdl_of_eval({"cp": 0})["w"] == wdl_of_eval({"cp": 0})["l"]
    a, b = wdl_of_eval({"cp": 80}), wdl_of_eval({"cp": -80})
    assert (a["w"], a["l"]) == (b["l"], b["w"])
    wins = [wdl_of_eval({"cp": c})["w"] for c in range(-500, 501, 50)]
    assert wins == sorted(wins)
    assert wdl_of_eval({"mate": 2}) == {"w": 100, "d": 0, "l": 0}
    assert wdl_of_eval({"mate": -1}) == {"w": 0, "d": 0, "l": 100}


def test_search_can_exclude_root_moves():
    board = chess.Board("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1")
    info = Searcher().search(board, time_limit=1, exclude=[chess.Move.from_uci("d1d8")])
    assert info.pv[0].uci() != "d1d8"


def test_analyze_returns_distinct_top_lines_with_wdl():
    out = offline_engine().analyze(chess.Board("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"),
                                   time_limit=1.5, lines=3)
    moves = [ln["move"] for ln in out["lines"]]
    assert moves[0] == "d1d8" and len(set(moves)) == 3
    assert out["lines"][0]["wdl"] == {"w": 100, "d": 0, "l": 0}
    assert out["wdl"]["w"] == 100
    for ln in out["lines"]:
        assert sum(ln["wdl"].values()) == 100 and ln["pv"][0] == ln["san"]


def test_analyze_lines_capped_by_legal_moves():
    board = chess.Board("7k/8/8/8/8/8/8/K6R b - - 0 1")     # Black king: only Kg7/Kg8
    out = offline_engine().analyze(board, time_limit=0.5, lines=5)
    assert len(out["lines"]) == board.legal_moves.count()


def test_describe_stockfish_lines():
    eng = offline_engine(workers=1)
    board = chess.Board()
    board.push_uci("e2e4")              # Black to move: scores are from Black's side
    raw = {"lines": [
        {"pv": ["e7e5", "g1f3", "b8c6"], "cp": -30, "mate": None, "wdl": [50, 800, 150], "depth": 20},
        {"pv": ["c7c5", "zzzz"], "cp": -40, "mate": None, "wdl": None, "depth": 20},
        {"pv": ["e7e5"], "cp": 0, "mate": None, "wdl": None, "depth": 3},     # duplicate move
        {"pv": ["e2e4"], "cp": 0, "mate": None, "wdl": None, "depth": 3},     # illegal
    ], "nodes": 1000, "nps": 500, "time": 2.0}
    out = eng.describe(board, raw)
    assert out["source"] == "stockfish" and out["san"] == "e5"
    assert out["eval"] == {"cp": 30}                  # White's point of view
    assert out["wdl"] == {"w": 15, "d": 80, "l": 5}   # Stockfish's own WDL, flipped to White
    assert out["pv"] == ["e5", "Nf3", "Nc6"]
    assert [ln["san"] for ln in out["lines"]] == ["e5", "c5"]
    assert out["lines"][1]["pv"] == ["c5"]
    assert out["lines"][1]["wdl"]["w"] > 0          # model chances when Stockfish gave none


def test_describe_mate_and_empty():
    eng = offline_engine(workers=1)
    board = chess.Board("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1")
    out = eng.describe(board, {"lines": [{"pv": ["a1a8"], "mate": 1, "cp": None, "depth": 5}]})
    assert out["eval"] == {"mate": 1} and out["wdl"] == {"w": 100, "d": 0, "l": 0}
    assert eng.describe(board, {"lines": []}) is None
