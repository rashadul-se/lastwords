# Elder Care Centre (1000 residents)

Layers: `domain` (data, zones) -> `infrastructure` (Postgres, Redis, SQLite outbox) -> `services` (CareService facade, InsightEngine, ImageProcessor) -> `ui` (Streamlit). Wiring in `app/container.py`.

## Run locally
    docker compose up --build        # http://localhost:8501 (auto-seeds 1000 residents)
Fresh demo data after upgrading: `docker compose down -v` first.

## Deploy on Render
Push to GitHub, then Render > New > Blueprint (uses `render.yaml`). Render runs the Docker image natively with HTTPS; `k8s/` is for your own cluster.

## Features
- **Offline-first:** writes go to a local SQLite outbox, then sync to Postgres in ordered, idempotent batches.
- **Admissions:** register, check-in/out with date+time (`CARE_TZ`). Registering needs the database (new ID).
- **Finance:** income/expense ledger, receipts (`RC-YYYYMMDD-XXXXXX`), statements, monthly summary.
- **Points:** +50 welcome, +10/night on check-out, +1 per 100 paid. Tiers: Member, Silver 500, Gold 1500, Platinum 3000.
- **Location:** zones in `app/domain/zones.py` (set `CENTRE_LAT`/`CENTRE_LON`). Sources: beacon feed, staff zone pick, browser GPS (HTTPS + permission). Alerts: restricted zone / off-site / not seen for `STALE_MINUTES`.
- **Photos:** camera or upload, tagged with zone + GPS, compressed, EXIF stripped, stored in Postgres. Needs stored photo consent per resident; offline uses last known consent.
- **Insights:** per-resident baseline vs today, risk levels, hypothesis testing. AI suggests; clinicians decide.

## Env vars
DATABASE_URL, REDIS_URL, CARE_TZ, CENTRE_NAME, CURRENCY, CENTRE_LAT, CENTRE_LON, STALE_MINUTES, MAX_PHOTO_MB, AUTO_SEED, DB_POOL_MAX.
