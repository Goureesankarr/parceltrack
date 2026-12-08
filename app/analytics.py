"""
Analytics endpoints: the numbers an operations manager looks at every morning.

Every endpoint is one SQL query. The database does the counting and averaging,
because it's built for it and only the small result travels to Python.

    GET /analytics/summary   headline KPIs: volume, on-time %, transit time
    GET /analytics/hubs      per hub: parcels, exceptions, hours at hub, late rate
    GET /analytics/routes    per origin -> destination: volume, transit time, on-time %
    GET /analytics/daily     parcels booked per day, and how many were late
"""

import psycopg
from fastapi import APIRouter, Depends

from app.db import get_conn

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/summary")
def summary(conn: psycopg.Connection = Depends(get_conn)):
    totals = conn.execute("""
        SELECT COUNT(*)                                            AS parcels,
               COUNT(*) FILTER (WHERE delivered_at IS NOT NULL)   AS delivered,
               COUNT(*) FILTER (WHERE delivered_at IS NULL)       AS in_progress,
               COUNT(*) FILTER (WHERE delivered_at > promised_by) AS delivered_late,
               COUNT(*) FILTER (WHERE delivered_at IS NULL AND promised_by < now()) AS overdue_now,
               ROUND(100.0 * COUNT(*) FILTER (WHERE delivered_at <= promised_by)
                     / NULLIF(COUNT(*) FILTER (WHERE delivered_at IS NOT NULL), 0), 1) AS on_time_pct
        FROM shipments
    """).fetchone()

    by_service = conn.execute("""
        SELECT service_type,
               COUNT(*) AS delivered,
               ROUND(AVG(EXTRACT(EPOCH FROM delivered_at - created_at) / 3600)::numeric, 1) AS avg_transit_hours,
               ROUND(100.0 * COUNT(*) FILTER (WHERE delivered_at <= promised_by) / COUNT(*), 1) AS on_time_pct
        FROM shipments
        WHERE delivered_at IS NOT NULL
        GROUP BY service_type
        ORDER BY service_type
    """).fetchall()

    return {**totals, "by_service": by_service}


@router.get("/hubs")
def hubs(conn: psycopg.Connection = Depends(get_conn)):
    # Three CTEs, each answering one question, joined at the end:
    #   passed   which parcels were scanned at which hub
    #   dwell    for each arrival at a hub, hours until the parcel LEFT that hub
    #            (next IN_TRANSIT or OUT_FOR_DELIVERY scan); exceptions in between count
    #   late     which delivered parcels missed their promise
    return conn.execute("""
        WITH passed AS (
            SELECT DISTINCT shipment_id, hub_id FROM tracking_events WHERE hub_id IS NOT NULL
        ),
        dwell AS (
            SELECT a.hub_id,
                   EXTRACT(EPOCH FROM d.event_time - a.event_time) / 3600 AS hours
            FROM tracking_events a
            CROSS JOIN LATERAL (
                SELECT MIN(n.event_time) AS event_time
                FROM tracking_events n
                WHERE n.shipment_id = a.shipment_id
                  AND n.event_time > a.event_time
                  AND n.status IN ('IN_TRANSIT', 'OUT_FOR_DELIVERY')
            ) d
            WHERE a.status = 'AT_HUB' AND d.event_time IS NOT NULL
        ),
        late AS (
            SELECT shipment_id, delivered_at > promised_by AS is_late
            FROM shipments WHERE delivered_at IS NOT NULL
        )
        SELECT h.hub_code, h.city, h.hub_type,
               COUNT(DISTINCT p.shipment_id) AS parcels,
               (SELECT COUNT(*) FROM tracking_events e
                 WHERE e.hub_id = h.hub_id AND e.status = 'EXCEPTION') AS exceptions,
               (SELECT ROUND(AVG(hours)::numeric, 1) FROM dwell WHERE dwell.hub_id = h.hub_id) AS avg_hours_at_hub,
               ROUND(100.0 * COUNT(*) FILTER (WHERE l.is_late) / NULLIF(COUNT(l.shipment_id), 0), 1) AS late_pct
        FROM hubs h
        LEFT JOIN passed p ON p.hub_id = h.hub_id
        LEFT JOIN late l   ON l.shipment_id = p.shipment_id
        GROUP BY h.hub_id, h.hub_code, h.city, h.hub_type
        ORDER BY late_pct DESC NULLS LAST, parcels DESC
    """).fetchall()


@router.get("/routes")
def routes(limit: int = 10, conn: psycopg.Connection = Depends(get_conn)):
    limit = max(1, min(limit, 50))
    return conn.execute("""
        SELECT o.hub_code AS origin, d.hub_code AS destination,
               COUNT(*) AS delivered,
               ROUND(AVG(EXTRACT(EPOCH FROM s.delivered_at - s.created_at) / 3600)::numeric, 1) AS avg_transit_hours,
               ROUND(100.0 * COUNT(*) FILTER (WHERE s.delivered_at <= s.promised_by) / COUNT(*), 1) AS on_time_pct
        FROM shipments s
        JOIN hubs o ON o.hub_id = s.origin_hub_id
        JOIN hubs d ON d.hub_id = s.dest_hub_id
        WHERE s.delivered_at IS NOT NULL
        GROUP BY o.hub_code, d.hub_code
        ORDER BY delivered DESC, on_time_pct
        LIMIT %s
    """, (limit,)).fetchall()


@router.get("/daily")
def daily(conn: psycopg.Connection = Depends(get_conn)):
    return conn.execute("""
        SELECT created_at::date AS day,
               COUNT(*) AS booked,
               COUNT(*) FILTER (WHERE delivered_at > promised_by) AS late
        FROM shipments
        GROUP BY created_at::date
        ORDER BY day
    """).fetchall()
