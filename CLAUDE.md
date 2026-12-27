# EcomMind project rules

React 19 + Vite + TypeScript in `src/`, FastAPI + SQLAlchemy in `backend/app/`, an Electron app in
`desktop/`. The site and API deploy as one Vercel project (`vercel.json`, `api/index.py`). Trust the code
over any document: `docs/EcomMind-architecture.pdf` is historical.

## Rules

- **Money is integer paise.** Never use floats to store or add money. A rate or percentage may be a float;
  round each amount to whole paise before it is stored or added to another.
- **One business at a time.** Every query is scoped to the signed-in business through `current_business`
  (`backend/app/deps.py`).
- **Actions are checked.** Any change to price, stock, spending or an outside account goes through the
  mandate, the autonomy level and the approval queue, and writes an activity entry.
- **The database only grows.** It changes only through additive, numbered migrations in
  `backend/app/migrations.py`, and must work on SQLite and Postgres.
- **Nothing is forgotten.** Every new table with a `business_id` is covered by account deletion and export
  (`backend/app/services/account.py`), with tests.
- **One fee model.** `backend/app/services/unit_economics.py` and `src/lib/unitEconomics.ts` must give
  identical results.
- **Secrets stay secret.** Never log or return secrets, tokens, passwords or customer phone numbers.
- **Be honest on screen.** Never present simulated or estimated data as real. Label it on screen.
- **Read before calling.** Before calling an outside API, read its current official documentation. Don't
  rely on memory for endpoints, versions, scopes or limits.
- **Tests stay offline.** Tests never call real outside services. Use recorded or hand-written fixtures.
- **New pages need three things:** a route in `src/App.tsx`, a title in `src/lib/routeMeta.ts` and a
  rewrite in `vercel.json`.
- **Finish properly.** Each task ends with all four checks passing and a `CHANGELOG.md` entry.

## The four checks

```bash
(cd backend && python -m pytest -q)
npm test
npm run lint
npm run build
```

Run the backend tests with the versions the live site uses: Python 3.12 (`.python-version`) and
`api/requirements.txt`. An older setup can pass while the live versions fail. See `backend/README.md`.
