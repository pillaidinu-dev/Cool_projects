import json
import urllib.error

import chess
import pytest

from puzzles import THEMES, PuzzleError, PuzzleSource, normalize

# Scholar's mate set-up: White to play Qxf7#, after Black's ...Nf6.
WITH_FEN = {"game": {"pgn": "e4 e5"}, "puzzle": {
    "id": "aaaa1", "rating": 900, "themes": ["mateIn1", "opening"],
    "fen": "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",
    "lastMove": "g8f6", "solution": ["h5f7"]}}
# The same puzzle in the older shape: the game up to the puzzle, no FEN.
WITH_PGN = {"game": {"pgn": "e4 e5 Bc4 Nc6 Qh5 Nf6"}, "puzzle": {
    "id": "aaaa2", "rating": 950, "themes": ["mateIn1"], "solution": ["h5f7"]}}


def make(replies, bundle=None, now=None):
    calls = []
    clock = now or [0.0]

    def fetch(url):
        calls.append(url)
        r = replies.pop(0) if replies else {"puzzles": []}
        if isinstance(r, Exception):
            raise r
        return json.dumps(r)

    src = PuzzleSource(fetch=fetch, clock=lambda: clock[0], bundle=bundle)
    return src, calls, clock


def test_normalize_fen_and_pgn_shapes_agree():
    a, b = normalize(WITH_FEN), normalize(WITH_PGN)
    assert a["fen"].split()[:4] == b["fen"].split()[:4]
    assert b["lastMove"] == "g8f6"
    assert a["url"].endswith("/training/aaaa1")
    board = chess.Board(a["fen"])
    board.push_uci(a["solution"][0])
    assert board.is_checkmate()


def test_normalize_rejects_illegal_solution():
    bad = json.loads(json.dumps(WITH_FEN))
    bad["puzzle"]["solution"] = ["e1e8"]
    assert normalize(bad) is None
    assert normalize({"puzzle": {"id": "x", "solution": ["e2e4"]}}) is None


def test_batch_is_queued_and_excludes_seen():
    src, calls, _ = make([{"puzzles": [WITH_FEN, WITH_PGN]}])
    first = src.next("fork", "easiest")
    assert first["id"] == "aaaa1" and first["source"] == "lichess"
    assert calls == ["https://lichess.org/api/puzzle/batch/fork?nb=20&difficulty=easiest"]
    assert src.next("fork", "easiest")["id"] == "aaaa2"
    assert len(calls) == 1


def test_unknown_theme_or_difficulty_rejected_before_any_request():
    src, calls, _ = make([])
    with pytest.raises(PuzzleError) as e:
        src.next("../../api/account", "easiest")
    assert e.value.status == 400
    with pytest.raises(PuzzleError):
        src.next("fork", "impossible")
    assert calls == []


def test_falls_back_to_bundle_and_backs_off():
    bundle = [normalize(WITH_FEN), normalize(WITH_PGN)]
    err = urllib.error.HTTPError("u", 429, "busy", {}, None)
    src, calls, clock = make([err], bundle=bundle)
    p = src.next("mateIn1", "easiest", exclude=["aaaa1"])
    assert p["source"] == "offline" and p["id"] == "aaaa2"
    src.next("mateIn1", "easiest")
    assert len(calls) == 1          # backing off: no second request
    clock[0] = 61
    src.next("mateIn1", "easiest")
    assert len(calls) == 2


def test_bundle_exhausted_is_503():
    src, _, _ = make([OSError("down")], bundle=[normalize(WITH_FEN)])
    with pytest.raises(PuzzleError) as e:
        src.next("mix", "normal", exclude=["aaaa1"])
    assert e.value.status == 503


def test_shipped_bundle_is_valid_and_covers_themes():
    src = PuzzleSource(fetch=lambda url: (_ for _ in ()).throw(OSError("offline")))
    assert len(src.bundle) >= 300
    for theme in ("hangingPiece", "fork", "mateIn1", "mateIn2", "pin", "endgame"):
        assert any(theme in p["themes"] for p in src.bundle), theme
    for diff in ("easiest", "normal", "hardest"):
        assert src.next("mix", diff)["source"] == "offline"
    assert set(THEMES) >= {"mix", "fork", "hangingPiece"}
