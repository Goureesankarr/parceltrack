-- ParcelTrack: small hand-written sample data, so every table has something in it.
-- (etl/load_data.py adds 1,000 more parcels from a CSV; this is just enough to look at.)
--
-- Run after schema.sql:  psql -d parceltrack -f db/seed.sql

INSERT INTO customers (name, email, phone, city) VALUES
    ('Anita Rao',     'anita.rao@example.com',  '9800000001', 'Indore'),
    ('Rahul Mehta',   'rahul.mehta@example.com', '9800000002', 'Mumbai'),
    ('Fatima Sheikh', 'fatima.s@example.com',    NULL,         'Bengaluru');

INSERT INTO hubs (hub_code, city, hub_type) VALUES
    ('BOM', 'Mumbai',    'GATEWAY'),   -- hub_id 1
    ('DEL', 'Delhi',     'GATEWAY'),   -- hub_id 2
    ('NAG', 'Nagpur',    'SORTING'),   -- hub_id 3
    ('IDR', 'Indore',    'DELIVERY'),  -- hub_id 4
    ('BLR', 'Bengaluru', 'DELIVERY'),  -- hub_id 5
    -- More hubs, so the bulk data has a real network to move through:
    ('MAA', 'Chennai',   'GATEWAY'),   -- hub_id 6
    ('CCU', 'Kolkata',   'GATEWAY'),   -- hub_id 7
    ('HYD', 'Hyderabad', 'SORTING'),   -- hub_id 8
    ('AMD', 'Ahmedabad', 'DELIVERY'),  -- hub_id 9
    ('PNQ', 'Pune',      'DELIVERY'),  -- hub_id 10
    ('GOI', 'Goa',       'DELIVERY');  -- hub_id 11 (newly opened: no parcels yet)

-- Three parcels, three different stories:
--   1. Mumbai -> Indore, delivered ON TIME
--   2. Delhi  -> Bengaluru, delivered LATE
--   3. Mumbai -> Bengaluru, still IN TRANSIT
INSERT INTO shipments (awb_number, customer_id, origin_hub_id, dest_hub_id, weight_kg,
                       service_type, status, promised_by, created_at, delivered_at) VALUES
    ('1000000001', 2, 1, 4, 1.20, 'EXPRESS',  'DELIVERED',
        '2026-12-03 18:00', '2026-12-01 10:00', '2026-12-02 16:30'),
    ('1000000002', 1, 2, 5, 4.75, 'STANDARD', 'DELIVERED',
        '2026-12-04 18:00', '2026-12-01 09:00', '2026-12-05 12:10'),
    ('1000000003', 3, 1, 5, 0.50, 'EXPRESS',  'IN_TRANSIT',
        '2026-12-08 18:00', '2026-12-06 11:00', NULL);

INSERT INTO tracking_events (shipment_id, hub_id, status, event_time, remarks) VALUES
    -- Parcel 1: on time
    (1, NULL, 'CREATED',          '2026-12-01 10:00', 'Booked online'),
    (1, NULL, 'PICKED_UP',        '2026-12-01 13:00', 'Picked up from sender'),
    (1, 1,    'AT_HUB',           '2026-12-01 18:00', 'Arrived at Mumbai gateway'),
    (1, 1,    'IN_TRANSIT',       '2026-12-01 22:00', 'Departed Mumbai'),
    (1, 4,    'AT_HUB',           '2026-12-02 08:00', 'Arrived at Indore'),
    (1, 4,    'OUT_FOR_DELIVERY', '2026-12-02 10:00', NULL),
    (1, 4,    'DELIVERED',        '2026-12-02 16:30', 'Signed by receiver'),

    -- Parcel 2: late, with an exception on the way
    (2, NULL, 'CREATED',          '2026-12-01 09:00', NULL),
    (2, NULL, 'PICKED_UP',        '2026-12-01 15:00', NULL),
    (2, 2,    'AT_HUB',           '2026-12-01 20:00', 'Arrived at Delhi gateway'),
    (2, 2,    'IN_TRANSIT',       '2026-12-02 02:00', NULL),
    (2, 3,    'AT_HUB',           '2026-12-02 14:00', 'Arrived at Nagpur sorting'),
    (2, 3,    'EXCEPTION',        '2026-12-02 15:00', 'Missed connection, held at hub'),
    (2, 3,    'IN_TRANSIT',       '2026-12-03 23:00', 'Departed Nagpur'),
    (2, 5,    'AT_HUB',           '2026-12-04 21:00', 'Arrived at Bengaluru'),
    (2, 5,    'OUT_FOR_DELIVERY', '2026-12-05 09:00', NULL),
    (2, 5,    'DELIVERED',        '2026-12-05 12:10', NULL),

    -- Parcel 3: still moving
    (3, NULL, 'CREATED',          '2026-12-06 11:00', NULL),
    (3, NULL, 'PICKED_UP',        '2026-12-06 14:00', NULL),
    (3, 1,    'AT_HUB',           '2026-12-06 19:00', 'Arrived at Mumbai gateway'),
    (3, 1,    'IN_TRANSIT',       '2026-12-06 23:30', 'Departed Mumbai');
