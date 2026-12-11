import json
import urllib.error

import pytest

import lichess
from lichess import LichessClient, LichessError, NotFound

TOUR = {
    "tour": {"id": "Tour0001", "name": "Test Open", "slug": "test-open", "tier": 4,
             "info": {"players": "A, B", "tc": "90+30"}},
    "rounds": [
        {"id": "Round001", "name": "Round 1", "slug": "round-1", "finished": True, "startsAt": 1},
        {"id": "Round002", "name": "Round 2", "slug": "round-2", "ongoing": True, "startsAt": 2},
    ],
    "defaultRoundId": "Round001",
}
TOP = {"active": [{"tour": TOUR["tour"], "round": TOUR["rounds"][1]},
                  {"tour": {"id": "Tour0002", "name": "Later Cup", "tier": 5},
                   "round": {"id": "Round009", "name": "Round 1", "startsAt": 99}}],
       "upcoming": [], "past": {}}
ROUND_PGN = """[Event "Test Open"]
[Round "2.1"]
[White "Alpha"]
[Black "Beta"]
[Result "*"]
[GameURL "https://lichess.org/broadcast/test-open/round-2/Round002/Game0001"]

1. e4 { [%clk 1:29:50] } 1... e5 { [%clk 1:29:40] } *

[Event "Test Open"]
[Round "2.2"]
[White "Gamma"]
[Black "Delta"]
[Result "1-0"]
[GameURL "https://lichess.org/broadcast/test-open/round-2/Round002/Game0002"]

1. f3 e5 2. g4 Qh4# 1-0

[Event "Round 2: Chapter 3"]
[Result "*"]
[GameURL "https://lichess.org/broadcast/test-open/round-2/Round002/Game0003"]

 *
"""


class FakeLichess:
    def __init__(self):
        self.calls = []
        self.fail = None

    def __call__(self, url):
        self.calls.append(url)
        if self.fail:
            raise self.fail
        path = url.replace("https://lichess.org", "")
        if path == "/api/broadcast/top":
            return json.dumps(TOP)
        if path == "/api/broadcast/Tour0001":
            return json.dumps(TOUR)
        if path == "/api/broadcast/round/Round002.pgn":
            return ROUND_PGN
        if path == "/api/broadcast/test-open/round-2/Round002":
            return json.dumps({"tour": TOUR["tour"], "round": TOUR["rounds"][1]})
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)


@pytest.fixture
def client():
    fake = FakeLichess()
    return LichessClient(fetch=fake), fake


def test_broadcasts_put_live_rounds_first(client):
    c, _ = client
    out = c.broadcasts()
    assert [b["tour"]["id"] for b in out] == ["Tour0001", "Tour0002"]
    assert out[0]["round"]["ongoing"] is True and out[0]["tour"]["players"] == "A, B"


def test_tour_defaults_to_the_live_round(client):
    c, _ = client
    assert c.tour("Tour0001")["defaultRoundId"] == "Round002"


def test_round_games_parse_clocks_ids_and_drop_placeholders(client):
    c, _ = client
    r = c.round_games("Round002")
    assert [g["id"] for g in r["games"]] == ["Game0001", "Game0002"]
    live, done = r["games"]
    assert live["live"] is True and live["clocks"] == [5390, 5380]
    assert done["live"] is False and done["san"][-1] == "Qh4#"
    assert r["finished"] is False


def test_round_is_cached(client):
    c, fake = client
    c.round_games("Round002")
    c.round_games("Round002")
    assert len(fake.calls) == 1


@pytest.mark.parametrize("link,expected", [
    ("https://lichess.org/broadcast/test-open/Tour0001", ("Tour0001", None, None)),
    ("https://lichess.org/broadcast/test-open/round-2/Round002", ("Tour0001", "Round002", None)),
    ("lichess.org/broadcast/test-open/round-2/Round002/Game0002", ("Tour0001", "Round002", "Game0002")),
    ("Tour0001", ("Tour0001", None, None)),
])
def test_resolve_links(client, link, expected):
    c, _ = client
    r = c.resolve(link)
    assert (r["tourId"], r["roundId"], r["gameId"]) == expected


@pytest.mark.parametrize("link", [
    "https://evil.example/broadcast/a/Tour0001",
    "https://lichess.org/@/someone",
    "https://lichess.org/broadcast/../../api/Tour0001",
    "",
])
def test_resolve_rejects_other_links(client, link):
    c, _ = client
    with pytest.raises(NotFound):
        c.resolve(link)


def test_bad_ids_never_reach_lichess(client):
    c, fake = client
    for bad in ("../x", "short", "Round002.pgn?x=1"):
        with pytest.raises(NotFound):
            c.round_games(bad)
    assert fake.calls == []


def test_rate_limit_backs_off_and_serves_stale(client, monkeypatch):
    c, fake = client
    first = c.round_games("Round002")
    monkeypatch.setattr(lichess, "ROUND_TTL", 0)
    fake.fail = urllib.error.HTTPError("u", 429, "slow down", {}, None)
    again = c.round_games("Round002")               # stale copy, not an error
    assert again["games"][0]["id"] == first["games"][0]["id"]
    calls = len(fake.calls)
    c.round_games("Round002")                       # backing off: Lichess is not asked
    assert len(fake.calls) == calls


def test_unreachable_without_cache_is_an_error(client):
    c, fake = client
    fake.fail = OSError("network down")
    with pytest.raises(LichessError):
        c.broadcasts()
