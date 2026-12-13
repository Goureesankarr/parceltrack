# ParcelTrack

**Shipment tracking and delivery analytics for a parcel network.**
Tracks parcels scan by scan, enforces valid status changes, cleans messy bulk scan feeds, and finds which hub is causing late deliveries.

**Live demo:** http://13.207.120.252 · **API docs:** http://13.207.120.252/docs · Deployed on AWS EC2 with Docker ([how](deploy/README.md))

![ParcelTrack dashboard](docs/dashboard.jpg)

Built with **Python, FastAPI, PostgreSQL and pandas**. The data is generated for demonstration and is not real carrier data.

---

## What it does

| Part | What it shows |
|---|---|
| **Database design** | 4 normalised tables (customers, hubs, shipments, tracking events) with foreign keys, CHECK and UNIQUE constraints, and indexes matched to real queries. |
| **REST API** | Book a parcel, record scans, track by AWB number, list delayed parcels. Status changes go through a **state machine**, so a parcel can't jump from `PICKED_UP` to `DELIVERED`. Each scan and its status update are saved in **one transaction**, with **row locking** for simultaneous scans. |
| **Data cleaning (ETL)** | Loads a messy feed of 8,347 scans: fixes what has one obvious meaning (`idr` → `IDR`), rejects the rest with a reason and line number, replays each parcel's scans through the same state machine, and loads in a single transaction. Tested against an answer key: it catches all 276 planted errors. |
| **Analytics** | On-time %, transit time by service and route, exceptions and hours at each hub. The dashboard identifies the problem hub from the data. |
| **Power BI report** | A star-schema reporting layer (SQL views) feeding a 2-page Power BI report: an overview with KPIs and trends, and a hub performance page that pins the late parcels on Nagpur. DAX measures include on-time %, late % per hub and share of all late parcels. See [powerbi/](powerbi/README.md). |

### The finding
> Parcels through the **Nagpur** sorting hub arrive late **8.3%** of the time, against a **3%** median at other hubs. Nagpur had 56 exceptions (Hyderabad, the other sorting hub, had 13) and holds parcels for 12.6 hours, against 4.0. **22 of the 30 late parcels** went through it.

---

## Architecture

```
  scanners / bulk CSV feed                 browser
            │                                 │
            ▼                                 ▼
   etl/load_data.py  ──┐            app/static/index.html  (dashboard)
   (clean, validate)   │                      │  fetch()
                       │                      ▼
                       │            app/main.py       FastAPI: tracking + scans
                       │            app/analytics.py  FastAPI: KPIs
                       │                      │
                       │   app/status_rules.py  ◄── one state machine, used by both
                       ▼                      ▼
                    PostgreSQL  (customers · hubs · shipments · tracking_events)
```

## Project layout

```
app/
  main.py           tracking and scan endpoints, serves the dashboard
  analytics.py      KPI endpoints (one SQL query each)
  status_rules.py   allowed status transitions (pure Python)
  models.py         request/response validation (Pydantic)
  db.py             database connection
  static/index.html dashboard (plain HTML + SVG charts, no framework)
db/
  schema.sql        tables, constraints, indexes
  seed.sql          hubs and 3 hand-written sample parcels
  example_queries.sql     23 example queries: joins, aggregates, window functions
  reporting_views.sql     star-schema views for Power BI
powerbi/            Power BI build guide, DAX measures, exported CSVs
etl/
  generate_data.py  builds a realistic messy feed + answer key
  load_data.py      cleans and loads it
  setup_db.py       rebuilds the whole database in one command
  export_powerbi.py creates the reporting views and exports them for Power BI
data/               the generated CSV feed
docs/               screenshot
```

---

## Run it locally

Needs Python 3.12+ and PostgreSQL.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
createdb parceltrack
.venv/bin/python -m etl.setup_db          # schema + sample data + 1,000 parcels
.venv/bin/uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 for the dashboard and http://127.0.0.1:8000/docs for the API.

To use another database, set `DATABASE_URL`, e.g. `DATABASE_URL="postgresql://user:pass@host:5432/parceltrack"`.

Or with Docker:
```bash
docker build -t parceltrack .
docker run -p 8000:8000 -e DATABASE_URL="postgresql://..." parceltrack
```

---

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Dashboard |
| GET | `/health` | API and database check |
| POST | `/shipments` | Book a parcel (server assigns AWB and promised date) |
| GET | `/shipments?status=IN_TRANSIT` | List parcels |
| GET | `/shipments/delayed` | Past promised date, not delivered |
| GET | `/shipments/{awb}` | Tracking: parcel + full scan history |
| POST | `/shipments/{awb}/events` | Record a scan (validated by the state machine) |
| GET | `/analytics/summary` | Headline KPIs |
| GET | `/analytics/hubs` | Per-hub parcels, exceptions, hours at hub, late % |
| GET | `/analytics/routes` | Per-route volume, transit time, on-time % |
| GET | `/analytics/daily` | Parcels booked per day |

Error codes: `400` bad request, `404` not found, `409` conflicts with the parcel's current state (e.g. a scan after delivery), `422` invalid JSON.

---

## Design notes

- **Status is stored twice on purpose.** `shipments.status` copies the latest scan's status so dashboards don't recompute it from history. Both are written in one transaction so they can't disagree.
- **The database is the last line of defence.** The API validates, but constraints still reject bad data from any other path (bulk loads, manual SQL).
- **One set of rules.** The API and the bulk loader both use `status_rules.py`, so they can never disagree about what a valid journey is.
- **Fix vs reject.** The loader fixes data only when there's exactly one possible meaning; everything else is rejected with a reason, never silently dropped.
- **Known limitation.** 25 parcels in the feed have a scanner clock error on their DELIVERED scan. The loader rejects that scan rather than guess, so they show as out for delivery. A production system would route them to an operator queue.
