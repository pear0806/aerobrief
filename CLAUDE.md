# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

AeroBrief: enter an airport ICAO code and get one page with METAR/TAF weather, runway wind components (with a recommended runway), NOTAMs, and a live VATSIM radar. It is for flight-sim / VATSIM users. The UI text and most code comments are in Traditional Chinese; keep that style when adding user-facing strings or comments.

- `backend/`: FastAPI on Python 3.12 in CI (≥3.9 works)
- `frontend/`: React 18 + Vite + react-leaflet, deployed as a PWA on Vercel

## Commands

Backend (run from `backend/`; needs `AVWX_TOKEN` in `backend/.env`, see `.env.example`):

```bash
pip install -r requirements-dev.txt
uvicorn main:app --reload                                   # http://127.0.0.1:8000
python -m pytest --cov=. --cov-fail-under=90                # CI gate: 90% coverage
python -m pytest tests/test_notam_parser.py -k closure      # single file / test
```

Frontend (run from `frontend/`; `VITE_API_URL` defaults to `http://127.0.0.1:8000`):

```bash
npm run dev                     # http://localhost:5173
npm run lint                    # ESLint (includes simple-import-sort)
npm test                        # vitest run
npx vitest run src/__tests__/utils.test.js -t "name"        # single test
npm run test:coverage           # thresholds in vitest.config.js (92/82/90/92)
npm run build
npx playwright install chromium && npm run e2e              # desktop + Pixel 7 projects
```

CI (`.github/workflows/ci.yml`) runs three jobs: backend pytest with coverage, frontend lint → coverage → build, then e2e.

## Architecture

### Single gateway endpoint
The frontend talks to the backend through one endpoint, `POST /api/gateway`, with a body of `{action, payload}`:
- `GET_FULL_BRIEFING`: weather, TAF, runways, NOTAMs, `closures` and `warnings`, plus VATSIM. Built with `asyncio.gather` in `main.py`.
- `GET_VATSIM`: the radar data only. It is used for polling.

Every response has the shape `{success, data, error:{message}}`. `GET /api/status` is the health check; its details are returned only when the request carries `X-Status-Token`.

### Backend (`backend/main.py` holds most of the logic)
- **In-memory cache with stale-if-error.** `cache_set(key, value, ttl, stale_ttl)` and `fetch_json` / `fetch_json_ex`.
  - Concurrent requests for the same key share one upstream call through `_inflight`.
  - When the upstream times out or returns 5xx/429, the backend serves stale data and adds a note in `warnings`.
  - Upstream 4xx responses are remembered briefly and are never masked with stale data.
- **The VATSIM feed** is fetched by a background loop (`fetch_vatsim_data_loop`, started in `lifespan`) and indexed in `_vatsim_index`. Controller callsigns that do not start with the ICAO code are mapped through `vatspy.py` and `data/vatspy_prefixes.json`. That JSON is a snapshot, refreshed with `scripts/update_vatspy_prefixes.py`.
- **`notam_parser.py`** classifies NOTAMs and decides whether a runway or the whole aerodrome is closed (`classify_notam`, `process_notams`, `summarize_closures`).
  - The rules are deliberately conservative: `CLSD EXC …` counts as closed, while `PAPI/ILS NOT AVBL` does not close a runway.
  - NOTAMs come from an unofficial FAA NOTAM Search interface, which needs full browser headers.
- **`ratelimit.py`** limits requests per IP inside a single process. `TRUST_PROXY` and `TRUST_PROXY_HOPS` control how the client IP is read from `X-Forwarded-For`, counting from the right.
- **Responses are returned as `JSONResponse` directly** to skip `jsonable_encoder`, for performance. Follow this pattern in new routes.
- **Test fixture.** `tests/conftest.py` clears `_cache`, `_inflight`, the rate limiter, and the shared HTTP client before each test. Add any new module-level state to that fixture.

### Frontend data flow
- `App.jsx` → `hooks/useBriefing.js` → `hooks/useGateway.js` (fetch).
  - `useGateway` handles foreground and background timeouts and the "server is slow" hint.
  - It retries only on network errors or proxy 502/503/504 responses. It never retries the backend's own error envelope.
- `useBriefing` polls `GET_VATSIM` every 15 s and periodically refreshes the full briefing in the background. It refreshes immediately when the tab becomes visible again. Background failures are silent and keep the old data.
- `components/Dashboard.jsx` → `hooks/useRunwayAnalysis.js` computes head and crosswind components from `utils/calcRWYwind.js` and `utils/physics.js`. It uses the gust value, treats VRB wind as a worst case, excludes runways closed by NOTAM (including the reciprocal end), and checks aircraft limits from `data/aircrafts.js`.
- **Demo mode (`?demo`)**: `useGateway` checks `demo/demoMode.js` and, instead of fetching, lazy-imports `demo/demoGateway.js`, which answers both actions in the browser from `demo/demoBriefing.js` (RCTP only; other ICAOs get a readable error). The warm-up ping is skipped, `App` auto-loads RCTP and shows `DemoBanner`. It is for the portfolio link: instant, no cold start, no AVWX quota. `demoBriefing.js` is also the e2e fixture data (`e2e/fixtures.js` re-exports it), so keep it shaped like the real API.
- `hooks/useSettings.js` saves the settings and the last-searched airport. `?icao=XXXX` in the URL preloads an airport.
- Map tiles are configured in `config/mapTiles.js`. CARTO is used when `VITE_CARTO_KEY` is set; otherwise it falls back to Esri.

### Security headers come from one file
`frontend/vercel.json` is the only definition of CSP, HSTS and the other headers. `vite.config.js` (for `vite preview`, used by e2e) and `src/__tests__/securityHeaders.test.js` both read it. Change headers only there.

### Tests
- `vitest.config.js` is separate from `vite.config.js` so that tests do not load the PWA plugin.
- E2E builds the app and serves it with `vite preview`, using a fake API host (`https://api.aerobrief.test`). Every API and tile request is intercepted (`e2e/fixtures.js`), so e2e needs no network access and no keys. Service workers are blocked during e2e.

## Domain notes
- METAR wind and the AVWX runway `bearing` are both relative to true north, so the wind-component maths is consistent. Tower and ATIS winds are magnetic.
- All NOTAM times are UTC. The `EST` suffix means "estimated", not US Eastern time.
