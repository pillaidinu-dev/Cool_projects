import base64
import json
from types import SimpleNamespace

import chess
import pytest

import recognize
from recognize import RateLimiter, RecognizeError, Recognizer, board_from_ranks

START_RANKS = ["rnbqkbnr", "pppppppp", "........", "........",
               "........", "........", "PPPPPPPP", "RNBQKBNR"]
PNG = base64.b64encode(b"\x89PNG fake image bytes").decode()


class FakeMessages:
    def __init__(self, reply, stop="end_turn"):
        self.reply, self.stop, self.calls = reply, stop, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="text", text=text)])


def make(reply, stop="end_turn", **limits):
    msgs = FakeMessages(reply, stop)
    client = SimpleNamespace(beta=SimpleNamespace(messages=msgs))
    return Recognizer(client=client, limiter=RateLimiter(**{"per_hour": 50, "per_day": 100, **limits})), msgs


def board(ranks=START_RANKS, side="w", white_at_bottom=True, **extra):
    return {"label": "main", "ranks": ranks, "white_at_bottom": white_at_bottom,
            "side_to_move": side, "confidence": "high", "notes": "", **extra}


def test_ranks_to_fen_with_castling_inferred():
    fen, warnings = board_from_ranks(START_RANKS)
    assert fen == chess.STARTING_FEN
    assert warnings == []


def test_ranks_partial_castling_and_black_to_move():
    ranks = ["r...k...", "........", "........", "........",
             "........", "........", "........", "....K..R"]
    fen, warnings = board_from_ranks(ranks, "b")
    assert fen == "r3k3/8/8/8/8/8/8/4K2R b Kq - 0 1"
    assert warnings == []


def test_bad_ranks_rejected():
    with pytest.raises(ValueError):
        board_from_ranks(START_RANKS[:7])
    with pytest.raises(ValueError):
        board_from_ranks(["rnbqkbnx"] + START_RANKS[1:])


def test_illegal_position_reported_not_rejected():
    ranks = ["........"] * 7 + ["....K..."]
    fen, warnings = board_from_ranks(ranks)
    assert fen.startswith("8/8/8/8/8/8/8/4K3")
    assert "Black has no king" in warnings


def test_recognize_image_returns_boards():
    rec, msgs = make({"boards": [board(side="b", white_at_bottom=False)]})
    out = rec.recognize(PNG, "image/png", "1.2.3.4")
    assert out[0]["fen"] == chess.STARTING_FEN.replace(" w ", " b ")
    assert out[0]["side_known"] and out[0]["white_at_bottom"] is False
    call = msgs.calls[0]
    assert call["model"] == recognize.MODEL
    assert call["output_config"]["format"]["type"] == "json_schema"
    block = call["messages"][0]["content"][0]
    assert block["type"] == "image" and block["source"]["media_type"] == "image/png"


def test_recognize_pdf_sends_document_block():
    rec, msgs = make({"boards": [board()]})
    rec.recognize(base64.b64encode(b"%PDF-1.4").decode(), "application/pdf")
    assert msgs.calls[0]["messages"][0]["content"][0]["type"] == "document"


def test_unreadable_boards_skipped_and_none_found_is_an_error():
    rec, _ = make({"boards": [board(ranks=["bad"])]})
    with pytest.raises(RecognizeError) as exc:
        rec.recognize(PNG, "image/png")
    assert exc.value.status == 422


def test_unknown_side_defaults_to_white():
    rec, _ = make({"boards": [board(side="unknown")]})
    out = rec.recognize(PNG, "image/png")
    assert " w " in out[0]["fen"] and out[0]["side_known"] is False


def test_bad_inputs():
    rec, msgs = make({"boards": []})
    for data, mtype in (("", "image/png"), (PNG, "image/heic"), ("not base64!!", "image/png")):
        with pytest.raises(RecognizeError):
            rec.recognize(data, mtype)
    assert msgs.calls == []


def test_refusal_and_garbage_replies():
    rec, _ = make({"boards": []}, stop="refusal")
    with pytest.raises(RecognizeError):
        rec.recognize(PNG, "image/png")
    rec, _ = make("not json")
    with pytest.raises(RecognizeError):
        rec.recognize(PNG, "image/png")


def test_rate_limits():
    clock = [1000.0]
    limiter = RateLimiter(per_hour=2, per_day=3, clock=lambda: clock[0])
    limiter.check("a")
    limiter.check("a")
    with pytest.raises(RecognizeError) as exc:
        limiter.check("a")
    assert exc.value.status == 429
    limiter.check("b")                  # another client still gets in ...
    with pytest.raises(RecognizeError):
        limiter.check("c")              # ... until the daily total is used
    clock[0] += 90000
    limiter.check("a")


def test_disabled_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    rec = Recognizer()
    assert not rec.enabled
    with pytest.raises(RecognizeError) as exc:
        rec.recognize(PNG, "image/png")
    assert exc.value.status == 503
