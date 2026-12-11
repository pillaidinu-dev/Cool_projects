"""PGN text -> games ready for the analysis board."""

import io
import logging

import chess
import chess.pgn

# python-chess logs every PGN error; we report them to the user instead.
logging.getLogger("chess.pgn").setLevel(logging.CRITICAL)

MAX_PGN_GAMES = 500
PGN_HEADERS = ("Event", "Site", "Date", "Round", "White", "Black", "Result",
               "WhiteElo", "BlackElo", "WhiteTitle", "BlackTitle", "ECO", "Opening", "TimeControl")


class PgnError(ValueError):
    pass


def game_id(game, index):
    """A stable id: the Lichess chapter id from GameURL when there is one."""
    url = game.headers.get("GameURL") or game.headers.get("ChapterURL") or ""
    tail = url.rstrip("/").rsplit("/", 1)[-1] if url else ""
    return tail or f"g{index}"


def parse_pgn(text, broadcast=False):
    """Every game in a PGN text: headers, start FEN, main-line moves (UCI and SAN) and clocks.

    Side lines and comments are skipped; a game stops at its first illegal move and
    reports why in "error". Raises PgnError when there are no games at all.

    With broadcast=True (a Lichess round), placeholder games without players are
    dropped and an empty round is fine: its games may not have started yet.
    """
    games = []
    first_error = None
    stream = io.StringIO(text)
    index = 0
    while len(games) < MAX_PGN_GAMES:
        try:
            game = chess.pgn.read_game(stream)
        except (ValueError, KeyError) as exc:
            raise PgnError(f"could not read PGN: {exc}") from None
        if game is None:
            break
        index += 1
        headers = {k: game.headers.get(k) for k in PGN_HEADERS
                   if game.headers.get(k) not in (None, "", "?", "????.??.??")}
        base = {"id": game_id(game, index), "headers": headers, "fen": chess.STARTING_FEN,
                "moves": [], "san": [], "clocks": []}
        variant = game.headers.get("Variant", "Standard").lower()
        if variant not in ("standard", "chess", "from position"):
            games.append({**base, "error": f"unsupported variant: {game.headers.get('Variant')}"})
            continue
        try:
            board = game.board()
        except ValueError as exc:
            games.append({**base, "error": f"bad FEN header: {exc}"})
            continue
        start_fen = board.fen()
        moves, sans, clocks = [], [], []
        for node in game.mainline():
            move = node.move
            if not board.is_legal(move):
                break
            sans.append(board.san(move))
            moves.append(move.uci())
            clock = node.clock()
            clocks.append(round(clock) if clock is not None else None)
            board.push(move)
        error = "; ".join(str(e).split(" while parsing")[0] for e in game.errors[:3]) or None
        has_players = "White" in headers or "Black" in headers
        if not moves and not has_players and not (len(headers) > 1 and not broadcast):
            # Stray text, a bare error, or a broadcast placeholder with no players yet.
            first_error = first_error or error
            continue
        games.append({**base, "fen": start_fen, "moves": moves, "san": sans,
                      "clocks": clocks if any(c is not None for c in clocks) else [],
                      "error": error})
    if not games and not broadcast:
        detail = f" ({first_error})" if first_error else ""
        raise PgnError(f"no games found in that PGN{detail}")
    return games
