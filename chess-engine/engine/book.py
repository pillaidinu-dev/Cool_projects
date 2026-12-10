"""Built-in opening book.

Named main lines in SAN. Every position along a line becomes a book position whose
continuations are weighted by how many lines pass through them, so popular moves
are played more often. Each named line also labels its final position, which lets
the UI show the opening by name.
"""

import random

import chess

# (name, moves) — names label the position after the last move.
LINES = [
    ("King's Pawn Opening", "e4"),
    ("Queen's Pawn Opening", "d4"),
    ("English Opening", "c4"),
    ("Réti Opening", "Nf3"),
    ("Open Game", "e4 e5"),
    ("King's Knight Opening", "e4 e5 Nf3"),
    ("Italian Game", "e4 e5 Nf3 Nc6 Bc4"),
    ("Giuoco Piano", "e4 e5 Nf3 Nc6 Bc4 Bc5 c3 Nf6 d3 d6 O-O O-O"),
    ("Giuoco Pianissimo", "e4 e5 Nf3 Nc6 Bc4 Bc5 d3 Nf6 O-O d6 c3 O-O"),
    ("Two Knights Defense", "e4 e5 Nf3 Nc6 Bc4 Nf6 d3 Be7 O-O O-O"),
    ("Two Knights Defense", "e4 e5 Nf3 Nc6 Bc4 Nf6 d4 exd4 O-O Nxe4 Re1 d5"),
    ("Ruy Lopez", "e4 e5 Nf3 Nc6 Bb5"),
    ("Ruy Lopez: Morphy Defense", "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Be7 Re1 b5 Bb3 d6 c3 O-O h3"),
    ("Ruy Lopez: Berlin Defense", "e4 e5 Nf3 Nc6 Bb5 Nf6 O-O Nxe4 d4 Nd6 Bxc6 dxc6 dxe5 Nf5 Qxd8+ Kxd8"),
    ("Ruy Lopez: Exchange Variation", "e4 e5 Nf3 Nc6 Bb5 a6 Bxc6 dxc6 O-O f6 d4"),
    ("Scotch Game", "e4 e5 Nf3 Nc6 d4 exd4 Nxd4 Nf6 Nxc6 bxc6 e5 Qe7 Qe2 Nd5 c4"),
    ("Scotch Game", "e4 e5 Nf3 Nc6 d4 exd4 Nxd4 Bc5 Nb3 Bb6 Nc3"),
    ("Petrov Defense", "e4 e5 Nf3 Nf6 Nxe5 d6 Nf3 Nxe4 d4 d5 Bd3"),
    ("Four Knights Game", "e4 e5 Nf3 Nc6 Nc3 Nf6 Bb5 Bb4 O-O O-O d3"),
    ("Vienna Game", "e4 e5 Nc3 Nf6 f4 d5 fxe5 Nxe4 Nf3"),
    ("Sicilian Defense", "e4 c5"),
    ("Sicilian: Open", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3"),
    ("Sicilian: Najdorf", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be3 e5 Nb3 Be6 f3 Be7"),
    ("Sicilian: Najdorf", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be2 e5 Nb3 Be7 O-O O-O"),
    ("Sicilian: Dragon", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 g6 Be3 Bg7 f3 O-O Qd2 Nc6"),
    ("Sicilian: Classical", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 Nc6 Bg5 e6 Qd2 Be7 O-O-O O-O"),
    ("Sicilian: Sveshnikov", "e4 c5 Nf3 Nc6 d4 cxd4 Nxd4 Nf6 Nc3 e5 Ndb5 d6 Bg5 a6 Na3 b5"),
    ("Sicilian: Taimanov", "e4 c5 Nf3 e6 d4 cxd4 Nxd4 Nc6 Nc3 Qc7 Be3 a6 Bd3 Nf6 O-O"),
    ("Sicilian: Kan", "e4 c5 Nf3 e6 d4 cxd4 Nxd4 a6 Bd3 Nf6 O-O Qc7"),
    ("Sicilian: Alapin", "e4 c5 c3 Nf6 e5 Nd5 d4 cxd4 Nf3 Nc6 cxd4 d6"),
    ("Sicilian: Rossolimo", "e4 c5 Nf3 Nc6 Bb5 g6 O-O Bg7 Re1 e5"),
    ("French Defense", "e4 e6 d4 d5"),
    ("French: Winawer", "e4 e6 d4 d5 Nc3 Bb4 e5 c5 a3 Bxc3+ bxc3 Ne7"),
    ("French: Classical", "e4 e6 d4 d5 Nc3 Nf6 Bg5 Be7 e5 Nfd7 Bxe7 Qxe7 f4"),
    ("French: Advance", "e4 e6 d4 d5 e5 c5 c3 Nc6 Nf3 Qb6 a3"),
    ("French: Tarrasch", "e4 e6 d4 d5 Nd2 Nf6 e5 Nfd7 Bd3 c5 c3 Nc6 Ne2"),
    ("French: Exchange", "e4 e6 d4 d5 exd5 exd5 Nf3 Nf6 Bd3 Bd6 O-O O-O"),
    ("Caro-Kann Defense", "e4 c6 d4 d5"),
    ("Caro-Kann: Classical", "e4 c6 d4 d5 Nc3 dxe4 Nxe4 Bf5 Ng3 Bg6 h4 h6 Nf3 Nd7 h5 Bh7 Bd3 Bxd3 Qxd3"),
    ("Caro-Kann: Advance", "e4 c6 d4 d5 e5 Bf5 Nf3 e6 Be2 c5 Be3"),
    ("Caro-Kann: Exchange", "e4 c6 d4 d5 exd5 cxd5 Bd3 Nc6 c3 Nf6 Bf4 Bg4"),
    ("Pirc Defense", "e4 d6 d4 Nf6 Nc3 g6 Nf3 Bg7 Be2 O-O O-O"),
    ("Scandinavian Defense", "e4 d5 exd5 Qxd5 Nc3 Qa5 d4 Nf6 Nf3 c6 Bc4 Bf5"),
    ("Alekhine Defense", "e4 Nf6 e5 Nd5 d4 d6 Nf3 Bg4 Be2 e6 O-O"),
    ("Queen's Gambit", "d4 d5 c4"),
    ("Queen's Gambit Declined", "d4 d5 c4 e6 Nc3 Nf6 Bg5 Be7 e3 O-O Nf3 h6 Bh4 b6"),
    ("Queen's Gambit Declined", "d4 d5 c4 e6 Nf3 Nf6 Nc3 Be7 Bf4 O-O e3 c5"),
    ("QGD: Exchange Variation", "d4 d5 c4 e6 Nc3 Nf6 cxd5 exd5 Bg5 c6 e3 Be7 Bd3"),
    ("Queen's Gambit Accepted", "d4 d5 c4 dxc4 Nf3 Nf6 e3 e6 Bxc4 c5 O-O a6"),
    ("Slav Defense", "d4 d5 c4 c6 Nf3 Nf6 Nc3 dxc4 a4 Bf5 e3 e6 Bxc4 Bb4 O-O"),
    ("Semi-Slav Defense", "d4 d5 c4 c6 Nf3 Nf6 Nc3 e6 e3 Nbd7 Bd3 dxc4 Bxc4 b5"),
    ("Indian Defense", "d4 Nf6"),
    ("Nimzo-Indian Defense", "d4 Nf6 c4 e6 Nc3 Bb4 e3 O-O Bd3 d5 Nf3 c5 O-O"),
    ("Nimzo-Indian: Classical", "d4 Nf6 c4 e6 Nc3 Bb4 Qc2 O-O a3 Bxc3+ Qxc3 d5"),
    ("Queen's Indian Defense", "d4 Nf6 c4 e6 Nf3 b6 g3 Ba6 b3 Bb4+ Bd2 Be7"),
    ("Catalan Opening", "d4 Nf6 c4 e6 g3 d5 Bg2 Be7 Nf3 O-O O-O dxc4 Qc2"),
    ("King's Indian Defense", "d4 Nf6 c4 g6 Nc3 Bg7 e4 d6 Nf3 O-O Be2 e5 O-O Nc6 d5 Ne7"),
    ("Grünfeld Defense", "d4 Nf6 c4 g6 Nc3 d5 cxd5 Nxd5 e4 Nxc3 bxc3 Bg7 Nf3 c5 Be2"),
    ("Benoni Defense", "d4 Nf6 c4 c5 d5 e6 Nc3 exd5 cxd5 d6 e4 g6 Nf3 Bg7"),
    ("Dutch Defense", "d4 f5 g3 Nf6 Bg2 e6 Nf3 Be7 O-O O-O c4 d6"),
    ("London System", "d4 d5 Bf4 Nf6 e3 c5 c3 Nc6 Nd2 e6 Ngf3 Bd6 Bg3"),
    ("London System", "d4 Nf6 Bf4 g6 e3 Bg7 Nf3 O-O Be2 d6 h3"),
    ("English: Reversed Sicilian", "c4 e5 Nc3 Nf6 Nf3 Nc6 g3 d5 cxd5 Nxd5 Bg2 Nb6 O-O"),
    ("English: Symmetrical", "c4 c5 Nf3 Nf6 Nc3 Nc6 g3 g6 Bg2 Bg7 O-O O-O"),
    ("English Opening", "c4 Nf6 Nc3 e6 e4 d5 e5 d4"),
    ("Réti Opening", "Nf3 d5 g3 Nf6 Bg2 c6 O-O Bg4 d3"),
    ("Réti Opening", "Nf3 Nf6 c4 g6 Nc3 Bg7 e4 d6 d4 O-O"),
]


class OpeningBook:
    def __init__(self, lines=LINES):
        self.moves = {}            # epd -> {uci: weight}
        self.names = {}            # epd -> opening name
        for name, line in lines:
            board = chess.Board()
            for san in line.split():
                epd = board.epd()
                move = board.parse_san(san)
                bucket = self.moves.setdefault(epd, {})
                bucket[move.uci()] = bucket.get(move.uci(), 0) + 1
                board.push(move)
            self.names[board.epd()] = name

    def __len__(self):
        return len(self.moves)

    def candidates(self, board):
        """[(move, weight)] for the position, best-supported first."""
        bucket = self.moves.get(board.epd())
        if not bucket:
            return []
        out = [(chess.Move.from_uci(u), w) for u, w in bucket.items()]
        out = [(m, w) for m, w in out if board.is_legal(m)]
        out.sort(key=lambda mw: mw[1], reverse=True)
        return out

    def pick(self, board, rng=random, variety=1.0):
        """Weighted random choice. variety=0 always plays the most popular move."""
        cands = self.candidates(board)
        if not cands:
            return None
        if variety <= 0:
            return cands[0][0]
        weights = [w ** (1.0 / variety) for _, w in cands]
        return rng.choices([m for m, _ in cands], weights=weights)[0]

    def name_for(self, board):
        """Name of the most recent named opening position in the game, if any."""
        b = board.copy()
        while True:
            name = self.names.get(b.epd())
            if name:
                return name
            if not b.move_stack:
                return None
            b.pop()
