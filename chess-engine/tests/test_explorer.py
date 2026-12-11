import json
import urllib.error

import chess
import pytest

from explorer import Explorer, ExplorerError

START = chess.STARTING_FEN
REPLY = {
    "white": 600, "draws": 300, "black": 100,
    "opening": None,
    "moves": [
        {"uci": "e2e4", "san": "e4", "averageRating": 2400, "white": 400, "draws": 200, "black": 0,
         "game": None, "opening": {"eco": "B00", "name": "King's Pawn"}},
        {"uci": "d2d4", "san": "d4", "averageRating": 2410, "white": 200, "draws": 100, "black": 100,
         "game": None, "opening": None},
        {"uci": "e2e5", "san": "??", "averageRating": 0, "white": 1, "draws": 0, "black": 0,
         "game": None, "opening": None},
    ],
}


def make(reply=REPLY, token="tok", **kw):
    calls = []

    def fetch(url):
        calls.append(url)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply)

    return Explorer(token=token, fetch=fetch, **kw), calls


def test_summary_percentages_and_illegal_moves_dropped():
    ex, calls = make()
    out = ex.lookup(START, "masters")
    assert out["games"] == 1000
    assert out["pct"] == {"w": 60, "d": 30, "b": 10}
    assert [m["san"] for m in out["moves"]] == ["e4", "d4"]
    e4 = out["moves"][0]
    assert e4["games"] == 600 and e4["share"] == 60 and e4["pct"] == {"w": 67, "d": 33, "b": 0}
    assert "explorer.lichess.org/masters?" in calls[0]


def test_lichess_db_params_and_cache():
    ex, calls = make()
    ex.lookup(START, "lichess")
    ex.lookup(START, "lichess")
    assert len(calls) == 1
    assert "speeds=" in calls[0] and "ratings=" in calls[0]


def test_castling_as_king_takes_rook():
    fen = "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"
    reply = {"white": 1, "draws": 0, "black": 0, "opening": None,
             "moves": [{"uci": "e1h1", "san": "O-O", "averageRating": 2000, "white": 1, "draws": 0,
                        "black": 0, "game": None, "opening": None}]}
    ex, _ = make(reply)
    out = ex.lookup(fen)
    assert out["moves"][0]["uci"] == "e1g1" and out["moves"][0]["san"] == "O-O"


def test_errors():
    with pytest.raises(ExplorerError) as exc:
        make(token="")[0].lookup(START)
    assert exc.value.status == 503
    with pytest.raises(ExplorerError) as exc:
        make()[0].lookup("not a fen")
    assert exc.value.status == 400
    with pytest.raises(ExplorerError) as exc:
        make()[0].lookup(START, "bogus")
    assert exc.value.status == 400


def test_rate_limit_backs_off():
    clock = [0.0]
    err = urllib.error.HTTPError("u", 429, "slow down", {}, None)
    ex, calls = make(err, clock=lambda: clock[0])
    with pytest.raises(ExplorerError):
        ex.lookup(START)
    with pytest.raises(ExplorerError):
        ex.lookup(START)
    assert len(calls) == 1          # second call did not hit Lichess during the back-off
