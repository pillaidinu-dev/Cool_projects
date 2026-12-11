"""Live tournaments from Lichess broadcasts (https://lichess.org/broadcast).

Uses Lichess's public broadcast API, which needs no account or token. Responses are
cached on our server so that many viewers polling one round cost Lichess a single
request every few seconds, and a 429 (rate limited) answer backs off for a minute,
serving the last good copy meanwhile.
"""

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from pgnparse import parse_pgn

BASE = "https://lichess.org"
USER_AGENT = "gambit-chess-engine (analysis board)"

ID_RE = re.compile(r"^[A-Za-z0-9]{8}$")
SLUG_RE = re.compile(r"^[A-Za-z0-9-]{1,200}$")

TOP_TTL = 60          # seconds: the list of broadcasts
TOUR_TTL = 30         # a tournament's rounds
ROUND_TTL = 8         # a round's games (clients poll every ~15 s)


class LichessError(Exception):
    """Lichess could not be reached or refused the request."""


class NotFound(LichessError):
    pass


class LichessClient:
    def __init__(self, fetch=None, timeout=10):
        self._fetch = fetch or self._http_get
        self.timeout = timeout
        self._cache = {}                 # url -> (monotonic time, data)
        self._locks = {}
        self._lock = threading.Lock()
        self._backoff_until = 0.0

    # ------------------------------------------------------------ transport

    def _http_get(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8")

    def _get(self, path, ttl):
        url = BASE + path
        now = time.monotonic()
        cached = self._cache.get(url)
        if cached and now - cached[0] < ttl:
            return cached[1]
        with self._lock:
            url_lock = self._locks.setdefault(url, threading.Lock())
        with url_lock:                    # one fetch per URL at a time
            cached = self._cache.get(url)
            now = time.monotonic()
            if cached and now - cached[0] < ttl:
                return cached[1]
            if now < self._backoff_until:
                if cached:
                    return cached[1]
                raise LichessError("Lichess is busy; try again in a minute")
            try:
                text = self._fetch(url)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    raise NotFound("Lichess has no such broadcast") from None
                if exc.code == 429:
                    self._backoff_until = time.monotonic() + 60
                if cached:
                    return cached[1]
                raise LichessError(f"Lichess answered {exc.code}") from None
            except (urllib.error.URLError, OSError, TimeoutError):
                if cached:
                    return cached[1]
                raise LichessError("could not reach Lichess") from None
            with self._lock:
                self._cache[url] = (time.monotonic(), text)
                if len(self._cache) > 500:
                    oldest = min(self._cache, key=lambda k: self._cache[k][0])
                    self._cache.pop(oldest, None)
            return text

    def _json(self, path, ttl):
        try:
            return json.loads(self._get(path, ttl))
        except json.JSONDecodeError:
            raise LichessError("unexpected answer from Lichess") from None

    # ------------------------------------------------------------------ API

    @staticmethod
    def _round_summary(r):
        return {
            "id": r.get("id"),
            "name": r.get("name"),
            "slug": r.get("slug"),
            "ongoing": bool(r.get("ongoing")),
            "finished": bool(r.get("finished")),
            "startsAt": r.get("startsAt"),
            "url": r.get("url"),
        }

    @staticmethod
    def _tour_summary(t):
        info = t.get("info") or {}
        return {
            "id": t.get("id"),
            "name": t.get("name"),
            "slug": t.get("slug"),
            "url": t.get("url"),
            "tier": t.get("tier"),
            "players": info.get("players"),
            "location": info.get("location"),
            "tc": info.get("tc"),
            "format": info.get("format"),
        }

    def broadcasts(self):
        """Official broadcasts that are on now or soon: live rounds first."""
        data = self._json("/api/broadcast/top", TOP_TTL)
        out = []
        for entry in (data.get("active") or []) + (data.get("upcoming") or []):
            tour, rnd = entry.get("tour") or {}, entry.get("round") or {}
            if not tour.get("id"):
                continue
            out.append({"tour": self._tour_summary(tour), "round": self._round_summary(rnd)})
        out.sort(key=lambda e: (not e["round"]["ongoing"], -(e["tour"]["tier"] or 0)))
        return out

    def tour(self, tour_id):
        if not ID_RE.match(tour_id or ""):
            raise NotFound("not a Lichess broadcast id")
        data = self._json(f"/api/broadcast/{tour_id}", TOUR_TTL)
        rounds = [self._round_summary(r) for r in data.get("rounds") or []]
        default = data.get("defaultRoundId")
        live = next((r["id"] for r in rounds if r["ongoing"]), None)
        return {"tour": self._tour_summary(data.get("tour") or {}), "rounds": rounds,
                "defaultRoundId": live or default or (rounds[-1]["id"] if rounds else None)}

    def round_games(self, round_id):
        if not ID_RE.match(round_id or ""):
            raise NotFound("not a Lichess round id")
        text = self._get(f"/api/broadcast/round/{round_id}.pgn", ROUND_TTL)
        games = parse_pgn(text, broadcast=True)
        for g in games:
            g["live"] = g["headers"].get("Result", "*") == "*" and bool(g["moves"])
        finished = bool(games) and all(g["headers"].get("Result", "*") != "*" for g in games)
        return {"roundId": round_id, "games": games, "finished": finished, "fetchedAt": int(time.time())}

    def resolve(self, link):
        """A lichess.org/broadcast link -> {tourId, roundId, gameId}.

        Accepts tournament links (/broadcast/<slug>/<tourId>), round links
        (/broadcast/<tourSlug>/<roundSlug>/<roundId>) and game links (round link + /<gameId>).
        """
        link = (link or "").strip()
        if ID_RE.match(link):
            return {"tourId": link, "roundId": None, "gameId": None}
        parsed = urllib.parse.urlparse(link if "://" in link else "https://" + link)
        if parsed.hostname not in ("lichess.org", "www.lichess.org"):
            raise NotFound("paste a lichess.org/broadcast link")
        parts = [p for p in parsed.path.split("/") if p]
        if not parts or parts[0] != "broadcast" or len(parts) < 3:
            raise NotFound("paste a lichess.org/broadcast link")
        parts = parts[1:]
        if not all(SLUG_RE.match(p) for p in parts):
            raise NotFound("that does not look like a broadcast link")
        if len(parts) == 2:                      # tournament page
            if not ID_RE.match(parts[1]):
                raise NotFound("that does not look like a broadcast link")
            return {"tourId": parts[1], "roundId": None, "gameId": None}
        tour_slug, round_slug, round_id = parts[0], parts[1], parts[2]
        game = parts[3] if len(parts) > 3 and ID_RE.match(parts[3]) else None
        if not ID_RE.match(round_id):
            raise NotFound("that does not look like a broadcast link")
        data = self._json(f"/api/broadcast/{tour_slug}/{round_slug}/{round_id}", TOUR_TTL)
        tour_id = (data.get("tour") or {}).get("id")
        if not tour_id:
            raise NotFound("Lichess has no such broadcast")
        return {"tourId": tour_id, "roundId": round_id, "gameId": game}
