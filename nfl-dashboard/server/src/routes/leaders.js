import { Router } from 'express';
import { getWeekScoreboard, getEventSummary, getSeasonEvents, currentSlateDay } from '../espn.js';
import { buildLeaders, buildSeasonLeaders, buildTouchdownStreaks } from '../stats.js';

const router = Router();

// The Hot Scorers tab polls this on the same cadence as the season leaders
// view (see client's SEASON_REFRESH_MS), and every call walks every game
// played so far this season -- a full season's worth of box scores is
// sizeable, and a small instance can be pushed close to its memory limit by
// a burst of season-wide requests landing while the cache below is cold
// (e.g. right after a deploy). Caching the computed response here means a
// burst of near-simultaneous requests -- or back-to-back polls faster than
// a real client would send -- share one walk instead of each triggering
// their own.
const STREAKS_CACHE_MS = 55_000;
let streaksCache = { at: 0, data: null };

router.get('/', async (req, res, next) => {
  try {
    const data = await getWeekScoreboard(req.query.date);
    const games = data.days.flatMap((day) => day.events.map((e) => ({ id: e.id, name: e.shortName, day: day.date })));
    const todayDate = currentSlateDay(data.days);
    const todayGameIds = new Set((data.days.find((day) => day.date === todayDate)?.events || []).map((e) => e.id));
    const leaders = await buildLeaders(games, getEventSummary, todayGameIds);
    res.json(leaders);
  } catch (err) {
    next(err);
  }
});

router.get('/season', async (req, res, next) => {
  try {
    const { year, currentWeek, events } = await getSeasonEvents();
    const leaders = await buildSeasonLeaders(events, getEventSummary);
    res.json({ ...leaders, season: year, throughWeek: currentWeek });
  } catch (err) {
    next(err);
  }
});

router.get('/streaks', async (req, res, next) => {
  try {
    if (streaksCache.data && Date.now() - streaksCache.at < STREAKS_CACHE_MS) {
      return res.json(streaksCache.data);
    }
    const { year, currentWeek, events } = await getSeasonEvents();
    const streaks = await buildTouchdownStreaks(events, getEventSummary);
    const data = { ...streaks, season: year, throughWeek: currentWeek };
    streaksCache = { at: Date.now(), data };
    res.json(data);
  } catch (err) {
    next(err);
  }
});

export default router;
