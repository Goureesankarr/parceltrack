-- ParcelTrack: reporting layer for Power BI (star schema)
--
-- The app tables are normalised for writing (one fact in one place).
-- A dashboard wants the opposite: a few wide, simple tables it can slice.
-- These views reshape the same data into a STAR SCHEMA:
--
--                 dim_date
--                    |
--   dim_customer - fact_shipments - dim_hub (origin, and again as destination)
--                    |
--               fact_hub_visits - dim_hub
--
--   fact_*  = one row per thing that happened (a parcel, a stop at a hub); holds numbers
--   dim_*   = descriptions you filter and group by (which hub, which city, which month)
--
-- They are views, not copies: Power BI always sees the live tables, so a refresh
-- picks up new scans with no extra ETL step.
--
-- Run it with:  .venv/bin/python -m etl.export_powerbi   (creates the views, then writes CSVs)

CREATE SCHEMA IF NOT EXISTS reporting;


-- DIMENSIONS ---------------------------------------------------------------

CREATE OR REPLACE VIEW reporting.dim_hub AS
SELECT hub_id, hub_code, city, hub_type,
       hub_code || ' - ' || city AS hub_label
FROM hubs;


CREATE OR REPLACE VIEW reporting.dim_customer AS
SELECT customer_id, name AS customer_name, city AS customer_city
FROM customers;                         -- email and phone left out: a dashboard doesn't need them


-- One row per calendar day across the whole data range. Power BI needs an unbroken
-- date table for time intelligence (month-to-date, week-over-week, and so on).
CREATE OR REPLACE VIEW reporting.dim_date AS
SELECT d::date                         AS date,
       EXTRACT(YEAR FROM d)::int       AS year,
       EXTRACT(MONTH FROM d)::int      AS month_no,
       TO_CHAR(d, 'Mon YYYY')          AS month,
       EXTRACT(ISODOW FROM d)::int     AS weekday_no,      -- 1 = Monday
       TO_CHAR(d, 'Dy')                AS weekday,
       DATE_TRUNC('week', d)::date     AS week_start
FROM generate_series(
        (SELECT MIN(created_at)::date FROM shipments),
        (SELECT GREATEST(MAX(created_at), MAX(delivered_at), MAX(promised_by))::date FROM shipments),
        interval '1 day') AS d;


-- FACTS --------------------------------------------------------------------

-- One row per parcel, with the numbers already worked out.
CREATE OR REPLACE VIEW reporting.fact_shipments AS
SELECT s.shipment_id,
       s.awb_number,
       s.customer_id,
       s.origin_hub_id,
       s.dest_hub_id,
       s.service_type,
       s.status,
       s.weight_kg,
       s.created_at,
       s.created_at::date                               AS booked_date,   -- joins to dim_date
       s.promised_by,
       s.delivered_at,
       s.delivered_at::date                             AS delivered_date,
       (s.delivered_at IS NOT NULL)::int                AS is_delivered,  -- 1/0 so Power BI can SUM it
       (s.delivered_at > s.promised_by)::int            AS is_late,       -- NULL while in progress
       (s.delivered_at IS NULL AND s.promised_by < now())::int AS is_overdue,
       ROUND((EXTRACT(EPOCH FROM s.delivered_at - s.created_at) / 3600)::numeric, 1) AS transit_hours,
       EXISTS (SELECT 1 FROM tracking_events e
               WHERE e.shipment_id = s.shipment_id AND e.status = 'EXCEPTION')::int AS had_exception
FROM shipments s;


-- One row per stop at a hub: when the parcel arrived, when it left, how long it sat there.
-- This is what finds the Nagpur problem: hours at hub, and whether that parcel ended up late.
CREATE OR REPLACE VIEW reporting.fact_hub_visits AS
SELECT a.event_id                                        AS visit_id,
       a.shipment_id,
       a.hub_id,
       a.event_time                                      AS arrived_at,
       a.event_time::date                                AS arrived_date,
       d.left_at,
       ROUND((EXTRACT(EPOCH FROM d.left_at - a.event_time) / 3600)::numeric, 1) AS hours_at_hub,
       EXISTS (SELECT 1 FROM tracking_events x
               WHERE x.shipment_id = a.shipment_id AND x.hub_id = a.hub_id
                 AND x.status = 'EXCEPTION')::int        AS had_exception_here,
       (s.delivered_at > s.promised_by)::int             AS parcel_was_late
FROM tracking_events a
JOIN shipments s ON s.shipment_id = a.shipment_id
CROSS JOIN LATERAL (
    SELECT MIN(n.event_time) AS left_at                  -- next time the parcel moved on
    FROM tracking_events n
    WHERE n.shipment_id = a.shipment_id
      AND n.event_time > a.event_time
      AND n.status IN ('IN_TRANSIT', 'OUT_FOR_DELIVERY')
) d
WHERE a.status = 'AT_HUB';


-- One row per scan, for drill-down to a single parcel's journey.
-- hub_code is copied in rather than linked to dim_hub: fact_events is reached through
-- fact_shipments, and a second path from dim_hub would make the model ambiguous.
CREATE OR REPLACE VIEW reporting.fact_events AS
SELECT e.event_id, e.shipment_id, h.hub_code, e.status,
       e.event_time, e.event_time::date AS event_date, e.remarks
FROM tracking_events e
LEFT JOIN hubs h ON h.hub_id = e.hub_id;
