# Gambit: a chess engine you can play in the browser

Gambit is a classical chess engine written in Python, with a web board to play against it.
The move rules come from [`python-chess`](https://python-chess.readthedocs.io/). The search,
evaluation, opening book, skill levels and tablebase logic are Gambit's own code.

## Features

- **Play in the browser.** Move by click or drag, with legal-move dots, last-move and check
  highlights, a promotion picker, take back, board flip, and play as White, Black or random.
- **10 difficulty levels.** Level 1 is roughly 600 Elo and level 10 roughly 2000 Elo. These
  numbers are rough guides, not measured ratings. Weaker levels score every move and pick one
  at random, weighted by how good it is, so they make human-sized mistakes instead of
  random blunders.
- **Analysis and hints.** An eval bar, a hint button that draws the best move as an arrow,
  the engine's principal variation (its expected line of play), depth, node count and speed.
  **Analysis mode** lets you move both sides and analyzes every position.
- **Your files.** Drag PGN files onto the page, or browse your device and pick several at once.
  Each file you upload or paste is kept in a "My files" library in your browser, so you can come
  back to it later or delete it. Nothing is stored on the server.
- **Stockfish analysis in your browser.** The analysis board, game review and hints use
  Stockfish 19 (the lite WebAssembly build, about 1.8 MB, downloaded once and cached). It runs
  on your own computer, about ten times faster than Gambit, so analysis is far stronger and
  costs the server nothing. The eval and depth update as it searches. Its win/draw/loss
  chances are Stockfish's own, for strong engine play, so they show many draws. If the
  browser cannot run it, the server's engine is used instead. Gambit is still the opponent
  in Play.
- **Games played: real results.** For each position, how often each move was played and how
  those games ended (White won / drawn / Black won), from the Lichess opening explorer: master
  games, or rated Lichess games by players rated 1800 and up. Click a move to play it. Needs
  `LICHESS_TOKEN` on the server.
- **Positions from screenshots, photos and PDFs.** Drop or browse a `.png`, `.jpeg`, `.webp`,
  `.gif` or `.pdf` (HEIC works in Safari), or paste a screenshot with ⌘V / Ctrl+V (on a Mac,
  ⌘⇧⌃4 copies a screenshot). Claude's vision reads every board diagram in the file, then the
  position opens in an editor for you to check against your image and fix: place or remove
  pieces, set the side to move and castling. Only then is it analyzed. **Set up a position**
  opens the same editor to place pieces by hand. Needs `ANTHROPIC_API_KEY` on the server.
- **Win / draw / loss chances.** For the current position, the engine shows White's chances of
  winning and drawing, and Black's of winning. It also shows its top 3 candidate moves, each
  with its own chances; click one to play it. The game review shows how each move changed the
  mover's chances, and hovering over a move in the list shows the chances after it. These come
  from a model of the engine's evaluation, tuned for strong play (an equal position is drawn
  about three times in four), not from game statistics.
- **Analysis board for studying games.** Paste a PGN or upload a `.pgn` file; tournament files
  with many games get a game picker. Step through with the buttons, the arrow keys or by
  clicking moves, with the engine's eval and best-move arrow at every position. Play your own
  moves from any position to explore a side line, then jump back to the game. **Study this
  game** opens a game you just played against Gambit on the board.
- **Live tournaments from Lichess.** Browse Lichess's official broadcasts (live rounds come first)
  or paste any `lichess.org/broadcast` link: a tournament, round or single game. Pick a round
  and a game, and the board follows it live. It checks for new moves every 15 seconds, with
  players' clocks, and if you are on the latest move it moves along with the game. If you are
  studying an earlier position or your own side line, it leaves you there and says how many new
  moves arrived. Review works on live games too; **Update review** analyzes only the new moves.
  Note that many broadcasts are shown with a delay of up to 15 minutes, set by the organizers.
- **Game review.** The engine checks every move and marks inaccuracies (?!), mistakes (?) and
  blunders (??) by how much they cut the mover's winning chances (Lichess's formula and
  thresholds). You also get an evaluation graph (click it to jump), each player's average
  centipawn loss, and for each bad move the better one, with a button to play out the better
  line. Quick reviews (0.4 s per move) can miss deeper traps, so use Normal or Deep for
  serious study.
- **Puzzle trainer.** Tactics puzzles from the Lichess puzzle database (public domain), by
  theme (hanging piece, fork, pin, skewer, mate in 1/2/3, back-rank mate, opening, endgame and
  more) and difficulty. "Auto" difficulty follows your puzzle rating. Find the moves; the
  opponent's replies are played for you, and any mate counts where the puzzle ends in mate.
  Hint highlights the piece to move; Show solution plays it out (a miss). Your puzzle rating,
  streak, recent results and per-theme success rate (weakest first; click one to train it) are
  kept in your browser. After a puzzle, Stockfish shows its view, and Analyse opens the
  position on the analysis board. If Lichess can't be reached, about 330 bundled puzzles are used.
- **Key moments.** After a game review, every mistake and blunder is listed (filter by White or
  Black). "Walk through" shows each one on the main board: a red arrow for the move played, a
  green one for the better move and a blue one for the opponent's best answer, with a sentence
  on what it lost ("It allows 4.Bxc5, taking the bishop on c5. Better was 3...Bxe3"). Step
  through what happened or through the better line (◀ ▶ keys), and jump between moments (↑ ↓).
  On phones the walkthrough sits right under the board.
- **Opening book.** About 65 named main lines (Ruy Lopez, Sicilian Najdorf, Queen's Gambit
  Declined, King's Indian and more). The engine picks among book moves weighted by
  popularity, and the UI shows the opening's name.
- **Endgame tablebases.** With 7 or fewer pieces, levels 6–10 play perfectly using local
  Syzygy files if you have them, or else the free Lichess tablebase API.

## How the engine thinks

| Part | What it does |
| --- | --- |
| Search | Negamax principal-variation search with iterative deepening and aspiration windows |
| Memory | Transposition table with mate-distance-corrected scores |
| Tactics | Quiescence search (captures and queen promotions) with delta pruning and a cheap bad-capture filter |
| Pruning | Null-move pruning, late move reductions, reverse futility and futility pruning, mate-distance pruning |
| Move ordering | Transposition-table move, then captures by MVV-LVA (most valuable victim, least valuable attacker), killer moves, then history heuristic |
| Extensions | Check extension |
| Draws | Repetition (counting the game's real history), 50-move rule, insufficient material |
| Evaluation | Tapered middlegame/endgame [PeSTO](https://www.chessprogramming.org/PeSTO%27s_Evaluation_Function) piece-square tables, plus mobility, passed/doubled/isolated pawns (cached), rooks on open files, king pawn shelter, bishop pair, a "mop-up" term that drives a lone king to the edge, and scaling for drawish material |

It searches about 30–70k positions per second. That reaches depth 7–9 in a few seconds:
enough to play solid club-level chess and to find short mates. It mates with K+Q or K+R on
its own, even without tablebases.

## Running locally

```bash
cd chess-engine
pip install -r requirements.txt
python server.py            # http://localhost:8000
```

Tests:

```bash
pip install pytest
python -m pytest tests -q
```

### Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `PORT` | `8000` | HTTP port |
| `ENGINE_WORKERS` | `2` | Searches that can run at once (each uses one CPU core) |
| `TT_SIZE` | `250000` | Transposition table entries per worker (roughly 50–100 MB each). The default fits Render's free tier (512 MB). |
| `SYZYGY_PATH` | — | Folder of Syzygy `.rtbw`/`.rtbz` files. The engine also probes these inside its search. |
| `TB_ONLINE` | `1` | Set to `0` to stop using the Lichess tablebase API |
| `LICHESS_TOKEN` | — | A Lichess API token (create one at lichess.org/account/oauth/token, no permissions needed). Turns on the "Games played" statistics from the Lichess opening explorer. |
| `ANTHROPIC_API_KEY` | — | Turns on reading boards from images and PDFs. Without it the rest of the app works and the editor still lets you set up positions by hand. |
| `RECOGNIZE_MODEL` | `claude-opus-5-5` | Claude model that reads the boards |
| `RECOGNIZE_EFFORT` | `medium` | Thinking effort for reading (`low` is cheaper, `high` more careful) |
| `RECOGNIZE_PER_HOUR` / `RECOGNIZE_PER_DAY` | `20` / `300` | Images read per visitor per hour, and in total per day, so a public site cannot run up your bill |

## API

The server keeps no game state. Each request carries the starting FEN (optional) and the
moves so far in UCI notation (for example `e2e4`).

- `POST /api/state` `{fen?, moves}` returns the position, legal moves, SAN move list, check
  square, game status, opening name and PGN.
- `POST /api/move` `{fen?, moves, level}` returns the engine's move (with source
  `book`/`tablebase`/`search`, eval, line, depth and nodes) and the new state.
- `POST /api/analyze` `{fen?, moves, time, lines?}` returns a full-strength analysis (time up
  to 5 s), with win/draw/loss chances. `lines` (1–5) adds the next best moves (multi-PV),
  each with its own eval and chances.
- `POST /api/pgn` `{pgn}` returns every game in a PGN (up to 500 games, 4 MB): headers, start
  FEN and main-line moves. Side lines and comments are skipped, and a game stops at its first
  illegal move with an `error` explaining why.
- `GET /api/lichess/broadcasts`, `GET /api/lichess/tour?id=`, `GET /api/lichess/round?id=` and
  `GET /api/lichess/resolve?url=` wrap Lichess's public broadcast API. The server caches the
  answers (rounds for 8 s), so many viewers of one round cost Lichess about one request every
  8 seconds. If Lichess rate-limits it, the server waits a minute and serves the last copy.
- `POST /api/recognize` `{data, media_type}` reads the chess boards in an image or PDF (base64;
  images up to 5 MB, PDFs up to 15 MB). Returns up to 6 boards, each with a FEN, a label,
  orientation, confidence, notes and any problems that make the position illegal.
- `POST /api/describe` `{fen?, moves, raw}` takes the lines Stockfish found in the browser (UCI
  moves, scores and WDL from the side to move) and returns them as `/api/analyze` would: SAN,
  evals from White's point of view, chances, book moves and opening. Tablebase positions get
  the exact tablebase answer.
- `GET /api/explorer?fen=&db=masters|lichess` returns real game statistics for a position from
  the Lichess opening explorer, cached (a week for masters, 6 hours for Lichess games).
- `GET /api/puzzle?theme=&difficulty=&exclude=` returns a puzzle: `{id, fen, lastMove,
  solution, rating, themes, url, source}`. `fen` is the position after the opponent's move
  `lastMove`; `solution` alternates the solver's and the opponent's moves (UCI). Puzzles are
  fetched from Lichess 20 at a time per theme and difficulty and queued; `exclude` skips ids you
  have seen. When Lichess is unreachable or rate-limits, `data/puzzles.json` is used.
- `GET /api/features` says which optional features are on (`{"recognize": true}`).
- `GET /api/health`

Evals are from White's point of view: `{"cp": 35}`, `{"mate": 3}` (White mates in 3), or
`{"tb": 2}` (tablebase win for White).

## Layout

```
engine/
  evaluate.py   static evaluation
  search.py     alpha-beta search
  book.py       opening book
  tablebase.py  Syzygy + Lichess tablebase probing
  engine.py     book -> tablebase -> search, and skill levels
server.py       HTTP server (standard library only)
pgnparse.py     PGN -> games (moves, SAN, clocks)
lichess.py      Lichess broadcast client with caching and back-off
explorer.py     game statistics from the Lichess opening explorer
puzzles.py      puzzles from Lichess (queued in batches), with a bundled fallback set
data/puzzles.json  ~330 Lichess puzzles (CC0) for when Lichess can't be reached
recognize.py    board positions from images and PDFs (Claude vision), with rate limits
static/         web board (plain HTML/CSS/JS, no build step)
static/stockfish/  Stockfish 19 lite (WebAssembly, GPLv3; see its README and COPYING)
tests/
```

## Ideas for more strength

- A faster core: bitboard move generation in Rust or C via a Python extension. Python is the
  main limit on depth.
- Texel tuning: fit the evaluation weights to a large set of game results.
- A small NNUE-style neural network evaluation.
- Static exchange evaluation (SEE) to judge captures properly, and singular extensions.
