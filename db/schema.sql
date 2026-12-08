-- ParcelTrack: database schema (PostgreSQL)
--
-- Four tables, each holding one kind of thing:
--   customers        who sends parcels
--   hubs             the sorting centres / stations a parcel passes through
--   shipments        one row per parcel (the "current state" of the parcel)
--   tracking_events  one row per scan (the full history of the parcel)
--
-- Run it with:  psql -d parceltrack -f db/schema.sql

SET client_min_messages = warning;   -- hide "table does not exist, skipping" notices on first run

-- Drop in reverse dependency order so the script can be re-run from scratch.
DROP TABLE IF EXISTS tracking_events;
DROP TABLE IF EXISTS shipments;
DROP TABLE IF EXISTS hubs;
DROP TABLE IF EXISTS customers;
DROP SEQUENCE IF EXISTS awb_seq;

-- A sequence is a counter the database owns. New shipments take the next AWB from it,
-- so two requests at the same moment can never get the same tracking number.
-- (Starts at 1000000101 so it never clashes with the hand-written seed AWBs.)
CREATE SEQUENCE awb_seq START 1000000101;


-- 1. CUSTOMERS -----------------------------------------------------------
CREATE TABLE customers (
    customer_id  SERIAL       PRIMARY KEY,          -- surrogate key, auto-numbered
    name         VARCHAR(100) NOT NULL,
    email        VARCHAR(150) NOT NULL UNIQUE,      -- no two customers share an email
    phone        VARCHAR(20),
    city         VARCHAR(60)  NOT NULL,
    created_at   TIMESTAMP    NOT NULL DEFAULT now()
);


-- 2. HUBS ----------------------------------------------------------------
CREATE TABLE hubs (
    hub_id    SERIAL      PRIMARY KEY,
    hub_code  CHAR(3)     NOT NULL UNIQUE,          -- short code staff use, e.g. 'IDR' for Indore
    city      VARCHAR(60) NOT NULL,
    hub_type  VARCHAR(20) NOT NULL
              CHECK (hub_type IN ('GATEWAY', 'SORTING', 'DELIVERY'))
);


-- 3. SHIPMENTS -----------------------------------------------------------
CREATE TABLE shipments (
    shipment_id      SERIAL       PRIMARY KEY,
    awb_number       VARCHAR(12)  NOT NULL UNIQUE   -- Air Waybill: the tracking number the customer sees
                     DEFAULT nextval('awb_seq')::text,
    customer_id      INT          NOT NULL REFERENCES customers (customer_id),
    origin_hub_id    INT          NOT NULL REFERENCES hubs (hub_id),
    dest_hub_id      INT          NOT NULL REFERENCES hubs (hub_id),
    weight_kg        NUMERIC(6,2) NOT NULL CHECK (weight_kg > 0),
    service_type     VARCHAR(10)  NOT NULL
                     CHECK (service_type IN ('EXPRESS', 'STANDARD')),
    status           VARCHAR(20)  NOT NULL DEFAULT 'CREATED'
                     CHECK (status IN ('CREATED', 'PICKED_UP', 'IN_TRANSIT', 'AT_HUB',
                                       'OUT_FOR_DELIVERY', 'DELIVERED', 'EXCEPTION')),
    promised_by      TIMESTAMP    NOT NULL,         -- delivery date promised to the customer
    created_at       TIMESTAMP    NOT NULL DEFAULT now(),
    delivered_at     TIMESTAMP,                     -- NULL until delivered

    CHECK (origin_hub_id <> dest_hub_id),           -- a parcel must actually go somewhere
    CHECK (delivered_at IS NULL OR delivered_at >= created_at)
);


-- 4. TRACKING EVENTS -----------------------------------------------------
CREATE TABLE tracking_events (
    event_id     BIGSERIAL   PRIMARY KEY,           -- BIGSERIAL: this table grows fastest
    shipment_id  INT         NOT NULL REFERENCES shipments (shipment_id) ON DELETE CASCADE,
    hub_id       INT         REFERENCES hubs (hub_id),  -- NULL allowed: e.g. PICKED_UP at the customer's door
    status       VARCHAR(20) NOT NULL
                 CHECK (status IN ('CREATED', 'PICKED_UP', 'IN_TRANSIT', 'AT_HUB',
                                   'OUT_FOR_DELIVERY', 'DELIVERED', 'EXCEPTION')),
    event_time   TIMESTAMP   NOT NULL,
    remarks      VARCHAR(200),

    -- The same scan can't be recorded twice: same parcel, same status, same hub, same moment.
    -- NULLS NOT DISTINCT (PostgreSQL 15+) makes two NULL hub_ids count as equal, so a
    -- repeated PICKED_UP (which has no hub) is still caught.
    UNIQUE NULLS NOT DISTINCT (shipment_id, status, hub_id, event_time)
);


-- INDEXES ----------------------------------------------------------------
-- PRIMARY KEY and UNIQUE columns get an index automatically.
-- These extra indexes match the queries the app will run most often.

-- "Show me the history of shipment X, in time order" (the tracking page)
CREATE INDEX idx_events_shipment_time ON tracking_events (shipment_id, event_time);

-- "List all shipments that are IN_TRANSIT / EXCEPTION" (ops dashboard)
CREATE INDEX idx_shipments_status ON shipments (status);

-- "All shipments for customer X" (customer's order history)
CREATE INDEX idx_shipments_customer ON shipments (customer_id);
