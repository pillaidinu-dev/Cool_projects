import json
import os
import threading
import urllib.error
import urllib.request

import pytest

os.environ["TB_ONLINE"] = "0"     # keep tests off the network

import server  # noqa: E402


@pytest.fixture(scope="module")
def base_url():
    srv = server.make_server("127.0.0.1", 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def post(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def get(base, path):
    try:
        with urllib.request.urlopen(base + path, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_health_and_index(base_url):
    assert get(base_url, "/api/health") == (200, b'{"ok": true}')
    status, body = get(base_url, "/")
    assert status == 200 and b"Gambit" in body


def test_static_path_traversal_is_blocked(base_url):
    assert get(base_url, "/../server.py")[0] == 404
    assert get(base_url, "/%2e%2e/server.py")[0] == 404


def test_state(base_url):
    status, s = post(base_url, "/api/state", {"moves": ["e2e4", "e7e5", "g1f3"]})
    assert status == 200
    assert s["turn"] == "black"
    assert s["san"] == ["e4", "e5", "Nf3"]
    assert s["opening"] == "King's Knight Opening"
    assert "b8c6" in s["legal"]


def test_checkmate_status(base_url):
    _, s = post(base_url, "/api/state", {"moves": ["f2f3", "e7e5", "g2g4", "d8h4"]})
    assert s["status"] == {"over": True, "result": "0-1", "reason": "checkmate"}
    assert s["check"] == "e1"


def test_illegal_input_is_rejected(base_url):
    assert post(base_url, "/api/state", {"moves": ["e2e5"]})[0] == 400
    assert post(base_url, "/api/state", {"fen": "not a fen"})[0] == 400
    assert post(base_url, "/api/move", {"moves": [], "level": "hard"})[0] == 400


def test_engine_move(base_url):
    status, d = post(base_url, "/api/move", {"moves": ["e2e4"], "level": 2})
    assert status == 200
    assert d["engine"]["move"] in post(base_url, "/api/state", {"moves": ["e2e4"]})[1]["legal"]
    assert len(d["state"]["san"]) == 2


def test_analyze(base_url):
    status, d = post(base_url, "/api/analyze",
                     {"fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "time": 0.5})
    assert status == 200
    assert d["analysis"]["move"] == "d1d8"


SAMPLE_PGN = """[Event "Club Championship"]
[Round "3"]
[White "Alice"]
[Black "Bob"]
[Result "1-0"]

1. e4 {a comment} e5 2. Nf3 (2. f4 exf4) Nc6 3. Bc4 Nd4 4. Nxe5 Qg5 5. Nxf7 Qxg2 6. Rf1 Qxe4+ 7. Be2 Nf3# 0-1

[Event "Endgame study"]
[FEN "8/8/8/4k3/8/8/8/4K2Q w - - 0 1"]
[SetUp "1"]
[Result "*"]

1. Qh5+ Kd6 *

[Event "Broken"]
[Result "*"]

1. e4 e5 2. Ke3 Nf6 *
"""


def test_pgn_import(base_url):
    status, d = post(base_url, "/api/pgn", {"pgn": SAMPLE_PGN})
    assert status == 200
    games = d["games"]
    assert len(games) == 3
    first = games[0]
    assert first["headers"]["White"] == "Alice" and first["headers"]["Round"] == "3"
    assert first["san"][:3] == ["e4", "e5", "Nf3"]      # variations and comments ignored
    assert first["san"][-1] == "Nf3#"
    assert games[1]["fen"].startswith("8/8/8/4k3")
    assert games[1]["moves"] == ["h1h5", "e5d6"]
    assert games[2]["moves"] == ["e2e4", "e7e5"]         # stops at the illegal move
    assert "Ke3" in games[2]["error"]


def test_pgn_import_rejects_garbage(base_url):
    assert post(base_url, "/api/pgn", {"pgn": ""})[0] == 400
    assert post(base_url, "/api/pgn", {"pgn": "hello world"})[0] == 400


def test_analyze_finished_game_returns_null(base_url):
    moves = ["f2f3", "e7e5", "g2g4", "d8h4"]
    status, d = post(base_url, "/api/analyze", {"moves": moves, "time": 0.2})
    assert status == 200 and d["analysis"] is None


def test_analyze_lines_param(base_url):
    status, d = post(base_url, "/api/analyze", {"moves": ["e2e4"], "time": 0.6, "lines": 3})
    assert status == 200
    a = d["analysis"]
    assert len(a["lines"]) == 3 and "wdl" in a
    assert post(base_url, "/api/analyze", {"moves": [], "lines": "lots"})[0] == 400


def test_features_and_recognize_endpoint(base_url, monkeypatch):
    import recognize
    status, body = get(base_url, "/api/features")
    assert status == 200 and "recognize" in json.loads(body)

    class FakeRec:
        enabled = True

        def recognize(self, data, media_type, client_id):
            if media_type != "image/png":
                raise recognize.RecognizeError("Use a PNG, JPEG, WebP, GIF or PDF file.")
            return [{"label": "main", "fen": "8/8/8/8/8/8/8/K6k w - - 0 1"}]

    monkeypatch.setattr(server, "RECOGNIZER", FakeRec())
    assert json.loads(get(base_url, "/api/features")[1])["recognize"] is True
    status, body = post(base_url, "/api/recognize", {"data": "eA==", "media_type": "image/png"})
    assert status == 200 and body["boards"][0]["fen"].startswith("8/8")
    status, body = post(base_url, "/api/recognize", {"data": "eA==", "media_type": "text/plain"})
    assert status == 400 and "PNG" in body["error"]


def test_describe_endpoint(base_url):
    raw = {"lines": [{"pv": ["e2e4", "e7e5"], "cp": 25, "mate": None, "wdl": None, "depth": 18}],
           "nodes": 5, "nps": 5, "time": 1.0}
    status, body = post(base_url, "/api/describe", {"moves": [], "raw": raw})
    assert status == 200
    a = body["analysis"]
    assert a["source"] == "stockfish" and a["san"] == "e4" and a["pv"] == ["e4", "e5"]
    assert post(base_url, "/api/describe", {"moves": [], "raw": {}})[0] == 400


def test_explorer_endpoint(base_url, monkeypatch):
    from explorer import Explorer
    reply = {"white": 2, "draws": 1, "black": 1, "opening": {"eco": "A00", "name": "Start"},
             "moves": [{"uci": "e2e4", "san": "e4", "averageRating": 2500, "white": 2, "draws": 1,
                        "black": 1, "game": None, "opening": None}]}
    monkeypatch.setattr(server, "EXPLORER", Explorer(token="t", fetch=lambda url: json.dumps(reply)))
    status, body = get(base_url, "/api/explorer?db=masters&fen=" + urllib.request.quote(
        "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"))
    data = json.loads(body)
    assert status == 200 and data["games"] == 4 and data["moves"][0]["san"] == "e4"
    monkeypatch.setattr(server, "EXPLORER", Explorer(token=""))
    status, body = get(base_url, "/api/explorer?fen=x")
    assert status == 503


def test_puzzle_endpoint_offline(base_url, monkeypatch):
    import puzzles
    src = puzzles.PuzzleSource(fetch=lambda url: (_ for _ in ()).throw(OSError("offline")))
    monkeypatch.setattr(server, "PUZZLES", src)
    status, body = get(base_url, "/api/puzzle?theme=fork&difficulty=easiest&exclude=a,b")
    p = json.loads(body)["puzzle"]
    assert status == 200 and p["source"] == "offline" and p["solution"] and p["fen"]
    status, body = get(base_url, "/api/puzzle?theme=nope")
    assert status == 400


def test_page_and_script_are_revalidated(base_url):
    for path in ("/", "/app.js", "/style.css"):
        with urllib.request.urlopen(base_url + path, timeout=10) as r:
            assert r.headers["Cache-Control"] == "no-cache", path
