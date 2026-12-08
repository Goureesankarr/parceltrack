-- ParcelTrack: example queries, from basic filters to window functions.
-- Run all:  psql -d parceltrack -e -f db/example_queries.sql
-- (-e echoes each query before its result)

-- ===== LEVEL 1: basics ===================================================

-- Q1. Filter + sort: all EXPRESS parcels, heaviest first
SELECT awb_number, weight_kg, status
FROM shipments
WHERE service_type = 'EXPRESS'
ORDER BY weight_kg DESC;

-- Q2. NULL check: parcels not yet delivered  (= NULL never works, use IS NULL)
SELECT awb_number, status
FROM shipments
WHERE delivered_at IS NULL;

-- Q3. Pattern match: customers whose email ends in example.com
SELECT name, email
FROM customers
WHERE email LIKE '%@example.com';

-- Q4. Customers with no phone number  -> COALESCE replaces NULL for display
SELECT name, COALESCE(phone, 'not given') AS phone
FROM customers;


-- ===== LEVEL 2: joins ====================================================

-- Q5. INNER JOIN: each parcel with customer name and route
SELECT s.awb_number, c.name AS customer, o.hub_code AS origin, d.hub_code AS destination
FROM shipments s
JOIN customers c ON c.customer_id = s.customer_id
JOIN hubs o      ON o.hub_id = s.origin_hub_id      -- same table joined twice,
JOIN hubs d      ON d.hub_id = s.dest_hub_id;       -- so it needs two aliases

-- Q6. LEFT JOIN: tracking page for one AWB (LEFT keeps scans with no hub)
SELECT e.event_time, e.status, h.hub_code, e.remarks
FROM tracking_events e
JOIN shipments s  ON s.shipment_id = e.shipment_id
LEFT JOIN hubs h  ON h.hub_id = e.hub_id
WHERE s.awb_number = '1000000002'
ORDER BY e.event_time;

-- Q7. LEFT JOIN + IS NULL: hubs that have never scanned a parcel
SELECT h.hub_code, h.city
FROM hubs h
LEFT JOIN tracking_events e ON e.hub_id = h.hub_id
WHERE e.event_id IS NULL;


-- ===== LEVEL 3: GROUP BY, aggregates, HAVING =============================

-- Q8. Count parcels per status
SELECT status, COUNT(*) AS parcels
FROM shipments
GROUP BY status;

-- Q9. Scans per hub, busiest first (COUNT(e.event_id) so empty hubs show 0)
SELECT h.hub_code, COUNT(e.event_id) AS scans
FROM hubs h
LEFT JOIN tracking_events e ON e.hub_id = h.hub_id
GROUP BY h.hub_code
ORDER BY scans DESC;

-- Q10. HAVING: shipments with more than 7 scans
--      WHERE filters rows BEFORE grouping, HAVING filters groups AFTER
SELECT s.awb_number, COUNT(*) AS scans
FROM shipments s
JOIN tracking_events e ON e.shipment_id = s.shipment_id
GROUP BY s.awb_number
HAVING COUNT(*) > 7;

-- Q11. CASE: label each parcel on time / late / pending
SELECT awb_number,
       CASE
           WHEN delivered_at IS NULL        THEN 'PENDING'
           WHEN delivered_at <= promised_by THEN 'ON TIME'
           ELSE 'LATE'
       END AS delivery_result
FROM shipments;

-- Q12. The KPI: on-time delivery % (only delivered parcels count)
SELECT ROUND(100.0 * COUNT(*) FILTER (WHERE delivered_at <= promised_by)
             / COUNT(*), 1) AS on_time_pct
FROM shipments
WHERE delivered_at IS NOT NULL;

-- Q13. Average transit time in hours per service type
SELECT service_type,
       ROUND(AVG(EXTRACT(EPOCH FROM (delivered_at - created_at)) / 3600), 1) AS avg_hours
FROM shipments
WHERE delivered_at IS NOT NULL
GROUP BY service_type;


-- ===== LEVEL 4: subqueries and CTEs ======================================

-- Q14. Subquery: parcels heavier than the average parcel
SELECT awb_number, weight_kg
FROM shipments
WHERE weight_kg > (SELECT AVG(weight_kg) FROM shipments);

-- Q15. Classic "second highest": second heaviest parcel (two ways)
SELECT MAX(weight_kg) AS second_heaviest
FROM shipments
WHERE weight_kg < (SELECT MAX(weight_kg) FROM shipments);

SELECT DISTINCT weight_kg AS second_heaviest
FROM shipments
ORDER BY weight_kg DESC
OFFSET 1 LIMIT 1;

-- Q16. EXISTS: parcels that had at least one EXCEPTION
SELECT awb_number
FROM shipments s
WHERE EXISTS (SELECT 1 FROM tracking_events e
              WHERE e.shipment_id = s.shipment_id AND e.status = 'EXCEPTION');

-- Q17. CTE (WITH): customers whose parcels were late, step by step
WITH late AS (
    SELECT customer_id, awb_number
    FROM shipments
    WHERE delivered_at > promised_by
)
SELECT c.name, late.awb_number
FROM late
JOIN customers c ON c.customer_id = late.customer_id;


-- ===== LEVEL 5: window functions =========================================

-- Q18. ROW_NUMBER: latest scan of every parcel
--      (checks shipments.status agrees with the scan history it was copied from)
WITH ranked AS (
    SELECT shipment_id, status, event_time,
           ROW_NUMBER() OVER (PARTITION BY shipment_id ORDER BY event_time DESC) AS rn
    FROM tracking_events
)
SELECT s.awb_number, s.status AS stored_status, r.status AS latest_scan, r.event_time
FROM ranked r
JOIN shipments s ON s.shipment_id = r.shipment_id
WHERE r.rn = 1;

-- Q19. LAG: hours between consecutive scans of one parcel (where was it stuck?)
SELECT e.status, h.hub_code, e.event_time,
       ROUND(EXTRACT(EPOCH FROM e.event_time
             - LAG(e.event_time) OVER (ORDER BY e.event_time)) / 3600, 1) AS hours_since_prev
FROM tracking_events e
LEFT JOIN hubs h ON h.hub_id = e.hub_id
WHERE e.shipment_id = 2
ORDER BY e.event_time;

-- Q20. RANK: customers ranked by total weight shipped
SELECT c.name, SUM(s.weight_kg) AS total_kg,
       RANK() OVER (ORDER BY SUM(s.weight_kg) DESC) AS rnk
FROM customers c
JOIN shipments s ON s.customer_id = c.customer_id
GROUP BY c.name;


-- ===== LEVEL 6: data quality =============================================

-- Q21. Find duplicates: same parcel + status + hub + time recorded twice
--      (returns nothing here because the UNIQUE constraint prevents it)
SELECT shipment_id, status, hub_id, event_time, COUNT(*)
FROM tracking_events
GROUP BY shipment_id, status, hub_id, event_time
HAVING COUNT(*) > 1;

-- Q22. Self-join: scans that are out of order
--      (a DELIVERED scan earlier than an OUT_FOR_DELIVERY scan of the same parcel)
SELECT a.shipment_id, a.event_time AS delivered_at, b.event_time AS out_for_delivery_at
FROM tracking_events a
JOIN tracking_events b ON b.shipment_id = a.shipment_id
WHERE a.status = 'DELIVERED'
  AND b.status = 'OUT_FOR_DELIVERY'
  AND a.event_time < b.event_time;


-- ===== LEVEL 7: changing data safely =====================================

-- Q23. Transaction: record a scan AND update the parcel's status together.
--      ROLLBACK at the end so this demo doesn't change your data; in the app it's COMMIT.
BEGIN;
INSERT INTO tracking_events (shipment_id, hub_id, status, event_time, remarks)
VALUES (3, 5, 'AT_HUB', '2026-12-07 09:00', 'Arrived at Bengaluru');
UPDATE shipments SET status = 'AT_HUB' WHERE shipment_id = 3;
SELECT awb_number, status FROM shipments WHERE shipment_id = 3;
ROLLBACK;

SELECT awb_number, status FROM shipments WHERE shipment_id = 3;   -- back to IN_TRANSIT
