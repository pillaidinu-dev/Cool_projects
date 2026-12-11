// Turns ESPN's per-game boxscore/scoring-play payloads into the flat leader
// lists and TD feed the dashboard renders.

function statFor(labels, stats, candidates) {
  for (const label of candidates) {
    const idx = labels.indexOf(label);
    if (idx !== -1 && stats?.[idx] !== undefined) return stats[idx];
  }
  return undefined;
}

function toNumber(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

function splitCompletionsAttempts(value) {
  const match = /^(\d+)\/(\d+)$/.exec(String(value ?? ''));
  return match ? { completions: Number(match[1]), attempts: Number(match[2]) } : { completions: 0, attempts: 0 };
}

// Runs `fn` over `items` with at most `concurrency` in flight at once. ESPN's
// box-score endpoint is undocumented with no published rate limit, and
// firing every game in a full season (200+ by midseason) at once holds that
// many in-flight HTTP responses and JSON parses in memory simultaneously --
// enough, in practice, to push a small instance to its memory ceiling and
// enough concurrent traffic to one host to risk ESPN throttling it. A modest
// cap bounds both; network latency, not local concurrency, dominates the
// walk's wall-clock time either way, so it costs little speed.
async function mapWithConcurrency(items, concurrency, fn) {
  let next = 0;
  async function worker() {
    while (next < items.length) {
      const i = next++;
      await fn(items[i], i);
    }
  }
  await Promise.all(Array.from({ length: Math.min(concurrency, items.length) }, worker));
}

const SEASON_FETCH_CONCURRENCY = 12;

// Merges one game's stat line into a player's running season total. `deltas`
// are summed by default; keys listed in `maxFields` (e.g. longest run) are
// maxed instead, since a season "long" is the best single play, not a sum.
function accumulatePlayer(map, key, base, deltas, maxFields = []) {
  const existing = map.get(key);
  if (!existing) {
    map.set(key, { ...base, ...deltas, games: 1 });
    return;
  }
  existing.games += 1;
  for (const [field, value] of Object.entries(deltas)) {
    existing[field] = maxFields.includes(field) ? Math.max(existing[field] ?? 0, value) : (existing[field] ?? 0) + value;
  }
}

function isTouchdownPlay(play) {
  const abbr = play?.type?.abbreviation;
  const text = play?.type?.text || '';
  return abbr === 'TD' || /touchdown/i.test(text);
}

// The player who scored, when ESPN's play data lets us name them.
function extractScorer(play) {
  const participants = play?.participants || [];
  const scorer = participants.find((p) => p.type === 'scorer') || participants[0];
  const name = scorer?.athlete?.displayName || scorer?.athlete?.shortName;
  if (name) return name;

  // Fall back to parsing the play text, e.g. "A.J. Brown 12 Yd pass from Jalen
  // Hurts" or "Saquon Barkley 4 Yd Run" — the scorer's name is the leading
  // phrase before the yardage figure.
  const match = /^([A-Za-z.'\-\s]+?)\s+\d+\s+Yd/.exec(play?.text || '');
  return match ? match[1].trim() : undefined;
}

// `games` is [{ id, name, day }] -- `day` (YYYYMMDD) is optional and, when
// given, is copied onto each touchdown-feed entry so the client can label
// which calendar day it happened on. `fetchSummary` is injectable for testing.
// `todayGameIds`, if given, restricts the touchdown feed to games in that
// Set -- the passing/rushing/receiving leaders still sum every game in
// `games` (the whole week), but the touchdown feed/scorers would otherwise
// mix in a prior day's plays (Thursday's TDs still listed once Sunday's
// games start), which reads as if they just happened. Omit it to include
// every game's touchdowns, as before.
export async function buildLeaders(games, fetchSummary, todayGameIds) {
  const passing = [];
  const rushing = [];
  const receiving = [];
  const touchdowns = [];
  const errors = [];

  await mapWithConcurrency(games, SEASON_FETCH_CONCURRENCY, async (game) => {
    let summary;
    try {
      summary = await fetchSummary(game.id);
    } catch (err) {
      errors.push({ game: game.name, error: err.message });
      return;
    }

    for (const teamBlock of summary?.boxscore?.players || []) {
      const teamAbbr = teamBlock.team?.abbreviation;
      for (const category of teamBlock.statistics || []) {
        const labels = category.labels || [];
        for (const entry of category.athletes || []) {
          const name = entry.athlete?.displayName;
          if (!name) continue;
          const position = entry.athlete?.position?.abbreviation;
          const stats = entry.stats || [];
          const base = { name, team: teamAbbr, position, game: game.name };

          if (category.name === 'passing') {
            const row = {
              ...base,
              completionsAttempts: statFor(labels, stats, ['C/ATT', 'CMP/ATT']),
              yards: toNumber(statFor(labels, stats, ['YDS'])),
              touchdowns: toNumber(statFor(labels, stats, ['TD'])),
              interceptions: toNumber(statFor(labels, stats, ['INT'])),
              rating: statFor(labels, stats, ['RTG', 'QBR']),
            };
            if (row.yards || row.touchdowns || row.completionsAttempts) passing.push(row);
          } else if (category.name === 'rushing') {
            const row = {
              ...base,
              carries: toNumber(statFor(labels, stats, ['CAR'])),
              yards: toNumber(statFor(labels, stats, ['YDS'])),
              touchdowns: toNumber(statFor(labels, stats, ['TD'])),
              long: statFor(labels, stats, ['LONG']),
            };
            if (row.yards || row.touchdowns || row.carries) rushing.push(row);
          } else if (category.name === 'receiving') {
            const row = {
              ...base,
              receptions: toNumber(statFor(labels, stats, ['REC'])),
              yards: toNumber(statFor(labels, stats, ['YDS'])),
              touchdowns: toNumber(statFor(labels, stats, ['TD'])),
              long: statFor(labels, stats, ['LONG']),
            };
            if (row.receptions || row.yards || row.touchdowns) receiving.push(row);
          }
        }
      }
    }

    for (const play of summary?.scoringPlays || []) {
      if (!isTouchdownPlay(play)) continue;
      if (todayGameIds && !todayGameIds.has(game.id)) continue;
      touchdowns.push({
        game: game.name,
        day: game.day,
        team: play.team?.abbreviation,
        period: play.period?.number,
        clock: play.clock?.displayValue,
        description: play.text,
        scorer: extractScorer(play),
      });
    }
  });

  passing.sort((a, b) => b.yards - a.yards);
  rushing.sort((a, b) => b.yards - a.yards);
  receiving.sort((a, b) => b.yards - a.yards);

  return {
    passing: passing.slice(0, 15),
    rushing: rushing.slice(0, 15),
    receiving: receiving.slice(0, 20),
    touchdowns,
    errors,
  };
}

// Same box-score walk as buildLeaders, but summed per player across every
// game passed in (typically every game played so far this season) instead
// of one row per game. `touchdowns` here is a name/team/touchdowns/games
// leaderboard -- rushing + receiving TDs actually scored by that player
// (mirrors ml/train.py's td_total = rush_td + rec_td), not passing TDs
// thrown, so a QB's TD passes don't inflate a "touchdowns scored" ranking.
export async function buildSeasonLeaders(games, fetchSummary) {
  const passing = new Map();
  const rushing = new Map();
  const receiving = new Map();
  const touchdowns = new Map();
  const errors = [];

  await mapWithConcurrency(games, SEASON_FETCH_CONCURRENCY, async (game) => {
    let summary;
    try {
      summary = await fetchSummary(game.id);
    } catch (err) {
      errors.push({ game: game.name, error: err.message });
      return;
    }

    for (const teamBlock of summary?.boxscore?.players || []) {
      const teamAbbr = teamBlock.team?.abbreviation;
      for (const category of teamBlock.statistics || []) {
        const labels = category.labels || [];
        for (const entry of category.athletes || []) {
          const name = entry.athlete?.displayName;
          if (!name) continue;
          const position = entry.athlete?.position?.abbreviation;
          const stats = entry.stats || [];
          const key = `${teamAbbr}|${name}`;
          const base = { name, team: teamAbbr, position };

          if (category.name === 'passing') {
            const { completions, attempts } = splitCompletionsAttempts(statFor(labels, stats, ['C/ATT', 'CMP/ATT']));
            const yards = toNumber(statFor(labels, stats, ['YDS']));
            const touchdownsThrown = toNumber(statFor(labels, stats, ['TD']));
            const interceptions = toNumber(statFor(labels, stats, ['INT']));
            if (!attempts && !yards && !touchdownsThrown) continue;
            accumulatePlayer(passing, key, base, { completions, attempts, yards, touchdowns: touchdownsThrown, interceptions });
          } else if (category.name === 'rushing') {
            const carries = toNumber(statFor(labels, stats, ['CAR']));
            const yards = toNumber(statFor(labels, stats, ['YDS']));
            const td = toNumber(statFor(labels, stats, ['TD']));
            const long = toNumber(statFor(labels, stats, ['LONG']));
            if (!carries && !yards && !td) continue;
            accumulatePlayer(rushing, key, base, { carries, yards, touchdowns: td, long }, ['long']);
            if (td) accumulatePlayer(touchdowns, key, base, { touchdowns: td });
          } else if (category.name === 'receiving') {
            const receptions = toNumber(statFor(labels, stats, ['REC']));
            const yards = toNumber(statFor(labels, stats, ['YDS']));
            const td = toNumber(statFor(labels, stats, ['TD']));
            const long = toNumber(statFor(labels, stats, ['LONG']));
            if (!receptions && !yards && !td) continue;
            accumulatePlayer(receiving, key, base, { receptions, yards, touchdowns: td, long }, ['long']);
            if (td) accumulatePlayer(touchdowns, key, base, { touchdowns: td });
          }
        }
      }
    }
  });

  const passingRows = [...passing.values()]
    .map((r) => ({ ...r, completionsAttempts: `${r.completions}/${r.attempts}` }))
    .sort((a, b) => b.yards - a.yards)
    .slice(0, 15);
  const rushingRows = [...rushing.values()].sort((a, b) => b.yards - a.yards).slice(0, 15);
  const receivingRows = [...receiving.values()].sort((a, b) => b.yards - a.yards).slice(0, 20);
  const touchdownRows = [...touchdowns.values()].sort((a, b) => b.touchdowns - a.touchdowns).slice(0, 20);

  return { passing: passingRows, rushing: rushingRows, receiving: receivingRows, touchdowns: touchdownRows, errors };
}

// Who's been scoring touchdowns consistently lately, not just who has the
// highest season total. `games` must be in chronological order (oldest
// first) -- callers pass getSeasonEvents()'s week-1..currentWeek walk --
// since "last `windowSize` games" is taken from the tail of each player's
// own per-game list. A "game" here means one where the player recorded a
// rushing or receiving stat line (i.e. touched the ball), not literally
// every game their team played; a healthy scratch or zero-touch game isn't
// a meaningful data point for "how often do they find the end zone when
// they play." Passing touchdowns aren't counted -- same "touchdowns
// scored" convention as buildSeasonLeaders' touchdowns leaderboard.
export async function buildTouchdownStreaks(games, fetchSummary, windowSize = 6) {
  const errors = [];
  const byPlayer = new Map(); // "team|name" -> { name, team, position, entries: [{ index, td }] }

  // Same fan-out as buildSeasonLeaders/buildFantasyLeaders: each game's
  // summary is processed and dropped as soon as it resolves, never held
  // alongside every other game's (a season's worth of full box scores --
  // every stat category, every scoring play -- sitting in memory at once
  // is enough to blow a small instance's memory limit). `index` -- each
  // game's position in the original `games` array -- rides along on every
  // entry instead, so the tail-of-history slice below can still recover
  // chronological order without needing the games to have resolved in it.
  await mapWithConcurrency(games, SEASON_FETCH_CONCURRENCY, async (game, index) => {
    let summary;
    try {
      summary = await fetchSummary(game.id);
    } catch (err) {
      errors.push({ game: game.name, error: err.message });
      return;
    }

    // A player can show up under both rushing and receiving in the same
    // game (a back with a receiving score too) -- combine them into one
    // per-game total before recording this game's entry.
    const thisGame = new Map(); // key -> { name, team, position, td }
    for (const teamBlock of summary?.boxscore?.players || []) {
      const teamAbbr = teamBlock.team?.abbreviation;
      for (const category of teamBlock.statistics || []) {
        if (category.name !== 'rushing' && category.name !== 'receiving') continue;
        const labels = category.labels || [];
        for (const entry of category.athletes || []) {
          const name = entry.athlete?.displayName;
          if (!name) continue;
          const position = entry.athlete?.position?.abbreviation;
          const td = toNumber(statFor(labels, entry.stats || [], ['TD']));
          const key = `${teamAbbr}|${name}`;
          const existing = thisGame.get(key);
          if (existing) {
            existing.td += td;
          } else {
            thisGame.set(key, { name, team: teamAbbr, position, td });
          }
        }
      }
    }

    for (const [key, { name, team, position, td }] of thisGame) {
      let player = byPlayer.get(key);
      if (!player) {
        player = { name, team, position, entries: [] };
        byPlayer.set(key, player);
      }
      player.entries.push({ index, td });
    }
  });

  const rows = [...byPlayer.values()]
    .map((p) => {
      p.entries.sort((a, b) => a.index - b.index);
      const recent = p.entries.slice(-windowSize).map((e) => e.td);
      return {
        name: p.name,
        team: p.team,
        position: p.position,
        games: recent.length,
        gamesWithTD: recent.filter((td) => td > 0).length,
        touchdowns: recent.reduce((sum, td) => sum + td, 0),
        recent,
      };
    })
    .filter((p) => p.gamesWithTD > 0)
    .sort((a, b) => b.gamesWithTD - a.gamesWithTD || b.touchdowns - a.touchdowns)
    .slice(0, 20);

  return { streaks: rows, windowSize, errors };
}

// Standard full-PPR scoring -- the default on ESPN/Yahoo/Sleeper, and the
// one most people mean by "fantasy points" without specifying a format.
const FANTASY_SCORING = {
  passYardsPerPoint: 25,
  passTouchdown: 4,
  interception: -2,
  rushYardsPerPoint: 10,
  rushTouchdown: 6,
  recYardsPerPoint: 10,
  recTouchdown: 6,
  reception: 1,
};

function round1(value) {
  return Math.round(value * 10) / 10;
}

function fantasyPointsFor(r) {
  return round1(
    (r.passYards || 0) / FANTASY_SCORING.passYardsPerPoint +
      (r.passTouchdowns || 0) * FANTASY_SCORING.passTouchdown +
      (r.interceptions || 0) * FANTASY_SCORING.interception +
      (r.rushYards || 0) / FANTASY_SCORING.rushYardsPerPoint +
      (r.rushTouchdowns || 0) * FANTASY_SCORING.rushTouchdown +
      (r.recYards || 0) / FANTASY_SCORING.recYardsPerPoint +
      (r.recTouchdowns || 0) * FANTASY_SCORING.recTouchdown +
      (r.receptions || 0) * FANTASY_SCORING.reception,
  );
}

// Merges one category's stat line into a player's running total, keyed by
// game id rather than a plain counter -- unlike accumulatePlayer above, the
// same player can be credited from more than one category (passing +
// rushing, receiving + a wildcat carry) within the same game, so a naive
// per-call increment would double-count games played.
function addFantasyStats(players, key, base, deltas, gameId) {
  const existing = players.get(key);
  if (!existing) {
    players.set(key, { ...base, ...deltas, gameIds: new Set([gameId]) });
    return;
  }
  existing.gameIds.add(gameId);
  for (const [field, value] of Object.entries(deltas)) {
    existing[field] = (existing[field] ?? 0) + value;
  }
}

// Combines every category's box score into one row per player -- a QB's
// passing line, a receiver's occasional carry, all land on the same row --
// and scores it with standard fantasy rules, so this is the one leaderboard
// that ranks every position against every other. `games` is every game to
// walk: the current week's for a weekly ranking, every week played so far
// for a season one -- same split as buildLeaders/buildSeasonLeaders.
export async function buildFantasyLeaders(games, fetchSummary, limit = 25) {
  const players = new Map();
  const errors = [];

  await mapWithConcurrency(games, SEASON_FETCH_CONCURRENCY, async (game) => {
    let summary;
    try {
      summary = await fetchSummary(game.id);
    } catch (err) {
      errors.push({ game: game.name, error: err.message });
      return;
    }

    for (const teamBlock of summary?.boxscore?.players || []) {
      const teamAbbr = teamBlock.team?.abbreviation;
      for (const category of teamBlock.statistics || []) {
        const labels = category.labels || [];
        for (const entry of category.athletes || []) {
          const name = entry.athlete?.displayName;
          if (!name) continue;
          const position = entry.athlete?.position?.abbreviation;
          const stats = entry.stats || [];
          const key = `${teamAbbr}|${name}`;
          const base = { name, team: teamAbbr, position };

          if (category.name === 'passing') {
            const passYards = toNumber(statFor(labels, stats, ['YDS']));
            const passTouchdowns = toNumber(statFor(labels, stats, ['TD']));
            const interceptions = toNumber(statFor(labels, stats, ['INT']));
            if (!passYards && !passTouchdowns && !interceptions) continue;
            addFantasyStats(players, key, base, { passYards, passTouchdowns, interceptions }, game.id);
          } else if (category.name === 'rushing') {
            const rushYards = toNumber(statFor(labels, stats, ['YDS']));
            const rushTouchdowns = toNumber(statFor(labels, stats, ['TD']));
            if (!rushYards && !rushTouchdowns) continue;
            addFantasyStats(players, key, base, { rushYards, rushTouchdowns }, game.id);
          } else if (category.name === 'receiving') {
            const receptions = toNumber(statFor(labels, stats, ['REC']));
            const recYards = toNumber(statFor(labels, stats, ['YDS']));
            const recTouchdowns = toNumber(statFor(labels, stats, ['TD']));
            if (!receptions && !recYards && !recTouchdowns) continue;
            addFantasyStats(players, key, base, { receptions, recYards, recTouchdowns }, game.id);
          }
        }
      }
    }
  });

  const rows = [...players.values()]
    .map((r) => ({ ...r, games: r.gameIds.size, fantasyPoints: fantasyPointsFor(r) }))
    .sort((a, b) => b.fantasyPoints - a.fantasyPoints)
    .slice(0, limit)
    .map(({ gameIds, ...r }) => r);

  return { fantasy: rows, errors };
}
