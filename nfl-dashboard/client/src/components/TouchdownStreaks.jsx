// A player is "hot" once they've scored in at least this many of their
// last `windowSize` games -- 4-of-6 (or fewer early in the season, where
// a shorter history is all there is) reads as a real pattern rather than
// one big game skewing the list.
const HOT_THRESHOLD = 4;

function Pips({ recent, windowSize }) {
  // Right-pad to `windowSize` with empty slots so every row's dot row is
  // the same length even before a player has `windowSize` games of history.
  const slots = Array.from({ length: windowSize }, (_, i) => recent[i] ?? null);
  return (
    <div className="flex items-center gap-1" title={`Last ${recent.length} games played`}>
      {slots.map((td, i) => (
        <span
          key={i}
          className={`h-2.5 w-2.5 rounded-full ${
            td == null
              ? 'bg-slate-700/40'
              : td > 0
                ? 'bg-emerald-400'
                : 'bg-slate-600'
          }`}
          title={td == null ? undefined : td > 0 ? `TD (${td})` : 'No TD'}
        />
      ))}
    </div>
  );
}

export default function TouchdownStreaks({ streaks, windowSize, meta }) {
  return (
    <div className="rounded-xl bg-slate-800/60 border border-slate-700/60 overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-700/60 flex items-center justify-between flex-wrap gap-2">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
          Hot Scorers — Last {windowSize} Games
        </h2>
        {meta && <span className="text-xs text-slate-500">Through week {meta.throughWeek}, {meta.season}</span>}
      </div>
      {streaks.length === 0 ? (
        <p className="px-4 py-6 text-sm text-slate-500">No touchdowns scored yet this season.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-slate-500 text-xs uppercase">
                <th className="text-left font-medium px-4 py-2">Player</th>
                <th className="text-left font-medium px-3 py-2">Last {windowSize}</th>
                <th className="text-right font-medium px-3 py-2 whitespace-nowrap">TD Games</th>
                <th className="text-right font-medium px-3 py-2 whitespace-nowrap">TDs</th>
              </tr>
            </thead>
            <tbody>
              {streaks.map((row, i) => {
                const hot = row.gamesWithTD >= HOT_THRESHOLD;
                return (
                  <tr
                    key={`${row.name}-${row.team}-${i}`}
                    className={`border-t border-slate-700/40 ${hot ? 'bg-emerald-500/10' : 'hover:bg-slate-700/30'}`}
                  >
                    <td className="px-4 py-2.5 text-slate-200">
                      <span className="font-medium">{row.name}</span>{' '}
                      <span className="text-slate-500 text-xs">
                        {row.position ? `${row.position} · ` : ''}
                        {row.team}
                      </span>
                      {hot && (
                        <span className="ml-2 inline-block rounded-full bg-emerald-500/20 text-emerald-300 text-[10px] font-semibold uppercase tracking-wide px-2 py-0.5 align-middle">
                          Hot
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      <Pips recent={row.recent} windowSize={windowSize} />
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums font-semibold text-slate-100">
                      {row.gamesWithTD}/{row.games}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-300">{row.touchdowns}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
