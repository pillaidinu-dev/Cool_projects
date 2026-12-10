# Cool Projects

A collection of small, independent projects, each self-contained in its own top-level directory
with its own client/server, README, and Dockerfile.

- **[PlanSync](#plansync)** (`client/`, `server/`) — an activity-based matching dating app.
- **[NFL Week Live](nfl-dashboard/README.md)** (`nfl-dashboard/`) — a live dashboard for a full
  NFL week's scores, stat leaders, and touchdown scorers.
- **[Planner Pal](planner-pal/README.md)** (`planner-pal/`) — a middle-grader-friendly digital
  weekly planner: a day/time grid for to-dos, subject colors, and reminders.
- **[Momentum Dashboard](momentum-dashboard/README.md)** (`momentum-dashboard/`) — every US stock
  up 100%+ year-to-date, screened from live Robinhood market data, with charts.
- **[NBA Props Live](nba-dashboard/README.md)** (`nba-dashboard/`) — live NBA scores and leaders,
  daily player-prop projections (points, rebounds, assists, threes, steals, blocks), and a
  season-long tracker that saves and grades every projection.
- **[PQC Lab](pqc-lab/README.md)** (`pqc-lab/`): post-quantum cryptography. A simulated Shor's
  algorithm breaking RSA, a from-scratch ML-KEM verified against liboqs and Go, production
  library examples (Go, OpenSSL 3.5, liboqs, pqcrypto), a migration plan, and a scanner that
  audits codebases for quantum-vulnerable crypto.
- **[Gambit](chess-engine/README.md)** (`chess-engine/`): a classical alpha-beta chess engine
  in Python that you play in the browser. It has 10 difficulty levels, an opening book,
  endgame tablebases, an eval bar, hints and an analysis mode.

---

## PlanSync

A dating app built around a different mechanic: no swiping on photos. You match with someone
only after you've actually met up and done something together.

1. **Host or join a plan.** Post a real activity (climbing, dinner, a trail run) with a time and
   location, or request to join someone else's.
2. **The host approves who comes.** No spam, no ghosting a stranger's inbox — just a small,
   accepted group.
3. **After the plan happens, both sides confirm attendance.** Once you *and* the other person
   both confirm you met, a match unlocks and you can chat.

It's a PWA — open it on your phone and use the browser's "Add to Home Screen" option to install
it like an app (works best on Android/Chrome; iOS/Safari supports install but not push
notifications).

## Invite-only access

For testing within a closed circle (friends, a small community) rather than the open internet,
set an `INVITE_CODE` environment variable to a passphrase you share directly with people you
invite. Once set, signup requires that code — no code set (the default) means signup is open,
which is fine for local development but not for a real closed-circle launch.

- **Locally:** add `INVITE_CODE=whatever-you-want` to your shell before `npm run dev` in `server/`.
- **On Render:** the `render.yaml` Blueprint prompts you to set `INVITE_CODE` when you deploy
  (it's marked `sync: false` so it's never committed to the repo). Set it there, then share the
  same value with the people you're inviting.

Rotate the code any time by changing the env var — anyone with the old code simply can't sign up
anymore (existing accounts are unaffected).

## Stack

- **Backend** (`server/`): Express + `node:sqlite` (Node's built-in SQLite driver — no native
  build step), JWT auth.
- **Frontend** (`client/`): React + Vite + Tailwind CSS v4, React Router.

## Running locally

Two terminals:

```bash
# Terminal 1 — API on http://localhost:4000
cd server
npm install
npm run dev

# Terminal 2 — web app on http://localhost:5173 (proxies /api to the server)
cd client
npm install
npm run dev
```

Open http://localhost:5173. The database is seeded on first run with four demo users and a few
open plans — log in as any of them with password `password123`:

- maya@example.com (hosts a bouldering plan)
- leo@example.com (hosts a dinner + jazz plan)
- priya@example.com (hosts a trail run)
- sam@example.com (hosts board game night)

## Data model

- `users` — accounts
- `plans` — a hosted activity (title, activity type, location, time, capacity)
- `plan_joins` — join requests on a plan (`pending` / `accepted` / `declined`)
- `plan_attendance` — one row per person confirming they met a specific other person at a plan
- `matches` — created once two people have confirmed attendance with each other
- `messages` — chat between two matched users

## API overview

All routes are under `/api` and (except signup/login) require `Authorization: Bearer <token>`.

| Route | Purpose |
|---|---|
| `POST /auth/signup`, `POST /auth/login` | Create an account / get a token |
| `GET/PATCH /auth/me` | Read or update your profile |
| `POST /plans` | Host a new plan |
| `GET /plans` | Browse open plans (excludes your own) |
| `GET /plans/mine` \| `/plans/joined` | Plans you host / have been accepted into |
| `POST /plans/:id/join` | Request to join a plan |
| `GET /plans/:id/joins` | (host only) List join requests |
| `POST /plans/:id/joins/:joinId/respond` | (host only) Accept or decline a request |
| `POST /plans/:id/confirm-attendance` | Confirm you met a specific participant; creates a match once reciprocal |
| `GET /matches` | List your matches |
| `GET/POST /matches/:id/messages` | Read or send chat messages in a match |

## Deploying for private testing

The server can serve the built client itself, so the whole app runs as a single Docker
service — one URL, no separate frontend host, no CORS to configure.

**Render (recommended, no CLI needed):**

1. Push this repo to GitHub (already done if you're reading this from the repo).
2. In the [Render dashboard](https://dashboard.render.com), click **New > Blueprint** and point it
   at this repo — it will pick up `render.yaml` and provision a free web service automatically,
   generating a `JWT_SECRET` for you.
3. Once deployed, Render gives you a public `https://plansync-xxxx.onrender.com` URL — share that
   with your testers.

This uses Render's **free** tier: the service spins down after 15 minutes of inactivity (cold
start on the next request), and the SQLite file is **not persisted across deploys/restarts** —
each restart reseeds the demo data. That's fine for testing the UI/UX, but real signups and
matches won't survive a redeploy. If you want data to persist, add a paid persistent disk in
Render mounted at `/app/server` (or swap SQLite for a managed Postgres instance) — ask me and
I can wire that up.

**Other platforms:** the root `Dockerfile` is platform-agnostic (`docker build -t plansync .`,
`docker run -p 4000:4000 plansync`), so this also deploys as-is to Fly.io, Railway, Google Cloud
Run, or any other Docker-based host — same persistence caveat applies unless you attach a volume.

## Notes

- `node:sqlite` is still experimental in Node — you'll see a one-line warning on server start.
  It's fine for this project; swap in `better-sqlite3` or Postgres if you want to harden it.
- Auth is a minimal JWT + bcrypt setup for demo purposes, not production-hardened (no rate
  limiting, password reset, email verification, etc).

## License

Copyright 2026 pillaidinu-dev

Licensed under the [Apache License, Version 2.0](LICENSE). You may use, modify and distribute this
code, including commercially, provided you keep the copyright and license notices. The license
also grants a patent license from contributors and is provided without warranty.
