"""
ParcelTrack API.

Start it (from the parceltrack folder):
    .venv/bin/uvicorn app.main:app --reload
Then open http://127.0.0.1:8000/docs to try every endpoint in the browser.

Endpoints
    GET  /                            the dashboard page (app/static/index.html)
    GET  /health                      is the API and database up?
    POST /shipments                   book a new parcel
    GET  /shipments?status=...        list parcels, optionally by status
    GET  /shipments/delayed           parcels past their promised date, not delivered
    GET  /shipments/{awb}             tracking page: parcel + full scan history
    POST /shipments/{awb}/events      record a new scan (the status rules live here)
"""

from datetime import datetime, timedelta
from pathlib import Path

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import FileResponse

from app.analytics import router as analytics_router
from app.db import get_conn
from app.models import EventCreate, EventOut, ShipmentCreate, ShipmentOut, Status, TrackingOut
from app.status_rules import NEEDS_HUB, can_move

app = FastAPI(title="ParcelTrack", description="Shipment tracking and delivery analytics")
app.include_router(analytics_router)  # the /analytics/... endpoints live in analytics.py

# How many days each service promises. A business rule, kept in one place.
PROMISE_DAYS = {"EXPRESS": 2, "STANDARD": 5}

# The SELECT used by every endpoint that returns shipments.
# It joins customers and hubs (twice) so the client sees names and codes, not raw ids.
SHIPMENT_SELECT = """
    SELECT s.awb_number, c.name AS customer_name,
           o.hub_code AS origin, d.hub_code AS destination,
           s.weight_kg, s.service_type, s.status,
           s.promised_by, s.created_at, s.delivered_at
    FROM shipments s
    JOIN customers c ON c.customer_id = s.customer_id
    JOIN hubs o      ON o.hub_id = s.origin_hub_id
    JOIN hubs d      ON d.hub_id = s.dest_hub_id
"""


# ---------- helpers ----------

def hub_id_for(conn: psycopg.Connection, code: str) -> int:
    """Turn a hub code like 'BOM' into its hub_id, or fail with 400."""
    row = conn.execute("SELECT hub_id FROM hubs WHERE hub_code = %s", (code,)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown hub code '{code}'")
    return row["hub_id"]


def fetch_shipment(conn: psycopg.Connection, awb: str) -> dict:
    row = conn.execute(SHIPMENT_SELECT + " WHERE s.awb_number = %s", (awb,)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No shipment with AWB {awb}")
    return row


# ---------- endpoints ----------

INDEX_HTML = Path(__file__).parent / "static" / "index.html"


@app.get("/", include_in_schema=False)
def dashboard():
    """The dashboard page. It's plain HTML + JavaScript that calls the endpoints below."""
    return FileResponse(INDEX_HTML)


@app.get("/health")
def health(conn: psycopg.Connection = Depends(get_conn)):
    conn.execute("SELECT 1")
    return {"status": "ok"}


@app.post("/shipments", response_model=ShipmentOut, status_code=status.HTTP_201_CREATED)
def create_shipment(body: ShipmentCreate, conn: psycopg.Connection = Depends(get_conn)):
    if body.origin_hub == body.dest_hub:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Origin and destination must differ")

    customer = conn.execute("SELECT 1 FROM customers WHERE customer_id = %s",
                            (body.customer_id,)).fetchone()
    if customer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No customer with id {body.customer_id}")

    origin_id = hub_id_for(conn, body.origin_hub)
    dest_id = hub_id_for(conn, body.dest_hub)
    now = datetime.now().replace(microsecond=0)
    promised_by = now + timedelta(days=PROMISE_DAYS[body.service_type])

    # Shipment row + its first CREATED scan: both saved, or neither.
    with conn.transaction():
        new = conn.execute(
            """INSERT INTO shipments (customer_id, origin_hub_id, dest_hub_id, weight_kg,
                                      service_type, promised_by, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               RETURNING shipment_id, awb_number""",
            (body.customer_id, origin_id, dest_id, body.weight_kg,
             body.service_type, promised_by, now),
        ).fetchone()
        conn.execute(
            """INSERT INTO tracking_events (shipment_id, status, event_time, remarks)
               VALUES (%s, 'CREATED', %s, 'Shipment booked')""",
            (new["shipment_id"], now),
        )

    return fetch_shipment(conn, new["awb_number"])


@app.get("/shipments", response_model=list[ShipmentOut])
def list_shipments(status_filter: Status | None = Query(default=None, alias="status"),
                   limit: int = 50,
                   conn: psycopg.Connection = Depends(get_conn)):
    limit = max(1, min(limit, 200))  # never return an unbounded list
    if status_filter:
        sql = SHIPMENT_SELECT + " WHERE s.status = %s ORDER BY s.created_at DESC LIMIT %s"
        return conn.execute(sql, (status_filter, limit)).fetchall()
    sql = SHIPMENT_SELECT + " ORDER BY s.created_at DESC LIMIT %s"
    return conn.execute(sql, (limit,)).fetchall()


# NOTE: this route must be declared BEFORE /shipments/{awb}.
# FastAPI checks routes in order, and "/shipments/delayed" would otherwise match {awb}="delayed".
@app.get("/shipments/delayed", response_model=list[ShipmentOut])
def delayed_shipments(conn: psycopg.Connection = Depends(get_conn)):
    sql = SHIPMENT_SELECT + """
        WHERE s.delivered_at IS NULL AND s.promised_by < now()
        ORDER BY s.promised_by"""
    return conn.execute(sql).fetchall()


@app.get("/shipments/{awb}", response_model=TrackingOut)
def track(awb: str, conn: psycopg.Connection = Depends(get_conn)):
    shipment = fetch_shipment(conn, awb)
    events = conn.execute(
        """SELECT e.status, h.hub_code, e.event_time, e.remarks
           FROM tracking_events e
           JOIN shipments s ON s.shipment_id = e.shipment_id
           LEFT JOIN hubs h ON h.hub_id = e.hub_id
           WHERE s.awb_number = %s
           ORDER BY e.event_time""",
        (awb,),
    ).fetchall()
    return {"shipment": shipment, "events": events}


@app.post("/shipments/{awb}/events", response_model=EventOut, status_code=status.HTTP_201_CREATED)
def add_event(awb: str, body: EventCreate, conn: psycopg.Connection = Depends(get_conn)):
    # Rule 1: some scans happen inside a hub, so they must say which hub.
    if body.status in NEEDS_HUB and body.hub_code is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{body.status} needs a hub_code")
    hub_id = hub_id_for(conn, body.hub_code) if body.hub_code else None

    event_time = body.event_time or datetime.now()  # keep microseconds: real scans are rarely in the same second, but they can be
    if event_time.tzinfo is not None:  # "2026-12-07T09:00+05:30" -> local time, no zone
        event_time = event_time.astimezone().replace(tzinfo=None)

    with conn.transaction():
        # FOR UPDATE locks this shipment row until the transaction ends. If two scanners
        # send a scan for the same parcel at the same moment, the second one waits here,
        # then sees the status the first one wrote. Without the lock, both could pass
        # the checks below against the same old status.
        ship = conn.execute(
            "SELECT shipment_id, status FROM shipments WHERE awb_number = %s FOR UPDATE",
            (awb,),
        ).fetchone()
        if ship is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No shipment with AWB {awb}")

        # Rule 2: the move must be allowed by the state machine.
        if not can_move(ship["status"], body.status):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Cannot move from {ship['status']} to {body.status}",
            )

        # Rule 3: a scan can't be earlier than the parcel's last scan.
        last = conn.execute(
            "SELECT max(event_time) AS t FROM tracking_events WHERE shipment_id = %s",
            (ship["shipment_id"],),
        ).fetchone()
        if last["t"] is not None and event_time < last["t"]:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Scan time {event_time} is earlier than the last scan at {last['t']}",
            )

        # All checks passed: write the scan AND the new status together.
        try:
            conn.execute(
                """INSERT INTO tracking_events (shipment_id, hub_id, status, event_time, remarks)
                   VALUES (%s, %s, %s, %s, %s)""",
                (ship["shipment_id"], hub_id, body.status, event_time, body.remarks),
            )
        except psycopg.errors.UniqueViolation:
            # The UNIQUE (shipment_id, status, hub_id, event_time) rule caught a repeat scan.
            raise HTTPException(status.HTTP_409_CONFLICT, "This exact scan is already recorded")
        conn.execute(
            """UPDATE shipments
               SET status = %s,
                   delivered_at = CASE WHEN %s = 'DELIVERED' THEN %s ELSE delivered_at END
               WHERE shipment_id = %s""",
            (body.status, body.status, event_time, ship["shipment_id"]),
        )

    return {"status": body.status, "hub_code": body.hub_code,
            "event_time": event_time, "remarks": body.remarks}
