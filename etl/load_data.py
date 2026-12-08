"""
Clean the messy CSV files and load the good rows into PostgreSQL.

This is a small ETL job:
    Extract    read data/shipments.csv and data/events.csv
    Transform  tidy what can be fixed, reject what can't (with a reason), sort, validate
    Load       insert the clean rows in ONE transaction: all of it, or none of it

Run (from the parceltrack folder):
    .venv/bin/python -m etl.load_data             # clean + load
    .venv/bin/python -m etl.load_data --dry-run   # clean + report only, write nothing

Rejected rows, each with its reason, go to:
    data/rejects/shipments_rejected.csv
    data/rejects/events_rejected.csv
"""

import argparse
from pathlib import Path

import pandas as pd
import psycopg

from app.db import DATABASE_URL
from app.status_rules import ALL_STATUSES, NEEDS_HUB, can_move

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
REJECT_DIR = DATA_DIR / "rejects"
SERVICES = {"EXPRESS", "STANDARD"}
SHIPMENT_REQUIRED = ["awb_number", "customer_name", "customer_email", "customer_city",
                     "origin_hub", "dest_hub", "weight_kg", "service_type",
                     "created_at", "promised_by"]


class RejectBin:
    """Collects rejected rows with the reason each one was rejected."""

    def __init__(self):
        self.parts: list[pd.DataFrame] = []

    def take(self, df: pd.DataFrame, bad: pd.Series, reason: str) -> pd.DataFrame:
        """Move the rows where `bad` is True into the bin; return the rows that remain."""
        rejected = df[bad].copy()
        if len(rejected):
            rejected["reason"] = reason
            self.parts.append(rejected)
        return df[~bad]

    def frame(self) -> pd.DataFrame:
        return pd.concat(self.parts) if self.parts else pd.DataFrame(columns=["reason"])


def parse_time(col: pd.Series) -> pd.Series:
    """Text -> timestamp. Accepts '2026-12-03 14:05:00' and '2026-12-03T14:05'.
    Anything unreadable ('not-a-time', '31/12/2026', '') becomes NaT (pandas' 'no time')."""
    return pd.to_datetime(col, format="ISO8601", errors="coerce")


# ---------------------------------------------------------------- shipments

def clean_shipments(path: Path, known_hubs: set[str], awbs_in_db: set[str]):
    # dtype=str: read everything as text first, so nothing is silently converted.
    # keep_default_na=False: an empty cell stays "" instead of becoming NaN.
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df.insert(0, "line", df.index + 2)  # CSV line number (line 1 is the header)
    rows_read = len(df)

    # Tidy: trim spaces everywhere, fix case where case doesn't matter.
    for col in SHIPMENT_REQUIRED:
        df[col] = df[col].str.strip()
    for col in ["origin_hub", "dest_hub", "service_type"]:
        df[col] = df[col].str.upper()
    df["customer_email"] = df["customer_email"].str.lower()

    bin_ = RejectBin()
    df = bin_.take(df, (df[SHIPMENT_REQUIRED] == "").any(axis=1), "missing required field")

    df = df.assign(weight=pd.to_numeric(df["weight_kg"], errors="coerce"),
                   created=parse_time(df["created_at"]),
                   promised=parse_time(df["promised_by"]))
    df = bin_.take(df, df[["weight", "created", "promised"]].isna().any(axis=1), "bad number or date")
    df = bin_.take(df, df["weight"] <= 0, "weight must be > 0")
    df = bin_.take(df, ~df["service_type"].isin(SERVICES), "unknown service type")
    df = bin_.take(df, ~df["origin_hub"].isin(known_hubs) | ~df["dest_hub"].isin(known_hubs), "unknown hub")
    df = bin_.take(df, df["origin_hub"] == df["dest_hub"], "origin and destination are the same")
    df = bin_.take(df, df["promised"] <= df["created"], "promised_by is not after created_at")
    df = bin_.take(df, df.duplicated("awb_number", keep="first"), "duplicate AWB in file")
    df = bin_.take(df, df["awb_number"].isin(awbs_in_db), "AWB already in database")

    return df, bin_.frame(), rows_read


# ---------------------------------------------------------------- events

def clean_events(path: Path, known_hubs: set[str], good_awbs: set[str], rejected_awbs: set[str]):
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    raw.insert(0, "line", raw.index + 2)
    rows_read = len(raw)

    # Tidy: "idr" / " IDR " / "Idr" -> "IDR", "delivered " -> "DELIVERED"
    df = raw.copy()
    for col in ["awb_number", "status", "hub_code", "event_time", "remarks"]:
        df[col] = df[col].str.strip()
    df["status"] = df["status"].str.upper()
    df["hub_code"] = df["hub_code"].str.upper()
    normalised = int(((df["status"] != raw["status"]) | (df["hub_code"] != raw["hub_code"])).sum())

    bin_ = RejectBin()
    # Row-level checks: each row judged on its own.
    df = bin_.take(df, (df["awb_number"] == "") | (df["status"] == ""), "missing required field")
    df = bin_.take(df, ~df["status"].isin(ALL_STATUSES), "unknown status")
    df = df.assign(t=parse_time(df["event_time"]))
    df = bin_.take(df, df["t"].isna(), "bad event_time")
    df = bin_.take(df, (df["hub_code"] != "") & ~df["hub_code"].isin(known_hubs), "unknown hub")
    df = bin_.take(df, df["status"].isin(NEEDS_HUB) & (df["hub_code"] == ""), "status needs a hub_code")
    # Duplicates are checked AFTER tidying and parsing, so "IDR" vs "idr" and
    # "14:05:00" vs "T14:05" are recognised as the same scan.
    df = bin_.take(df, df.duplicated(["awb_number", "status", "hub_code", "t"], keep="first"), "duplicate scan")
    df = bin_.take(df, df["awb_number"].isin(rejected_awbs) & ~df["awb_number"].isin(good_awbs),
                   "shipment was rejected")
    df = bin_.take(df, ~df["awb_number"].isin(good_awbs), "unknown AWB")

    # Parcel-level check: replay each parcel's scans in TIME order through the
    # same state machine the API uses. The file arrives shuffled, so sorting is essential.
    df = df.sort_values(["awb_number", "t"], kind="stable")
    keep, bad = [], []
    final_status, delivered_at = {}, {}
    for awb, scans in df.groupby("awb_number", sort=False):
        current = None
        for idx, status, t in zip(scans.index, scans["status"], scans["t"]):
            ok = (status == "CREATED") if current is None else can_move(current, status)
            if ok:
                keep.append(idx)
                current = status
                if status == "DELIVERED":
                    delivered_at[awb] = t
            else:
                bad.append(idx)  # reject this scan, carry on from the last good status
        final_status[awb] = current
    df = bin_.take(df, df.index.isin(bad), "invalid status transition")

    return df, bin_.frame(), rows_read, normalised, final_status, delivered_at


# ---------------------------------------------------------------- load

def load(conn, ships: pd.DataFrame, events: pd.DataFrame, final_status: dict, delivered_at: dict):
    """Insert everything in one transaction. Any error -> nothing is saved."""
    with conn.transaction(), conn.cursor() as cur:
        # 1. Customers: insert new ones; if the email already exists, keep the existing row.
        #    "INSERT ... ON CONFLICT DO NOTHING" is called an UPSERT.
        customers = ships.drop_duplicates("customer_email")
        cur.executemany(
            """INSERT INTO customers (name, email, city) VALUES (%s, %s, %s)
               ON CONFLICT (email) DO NOTHING""",
            list(zip(customers["customer_name"], customers["customer_email"], customers["customer_city"])),
        )
        cust_id = dict(conn.execute(
            "SELECT email, customer_id FROM customers WHERE email = ANY(%s)",
            (list(customers["customer_email"]),),
        ).fetchall())
        hub_id = dict(conn.execute("SELECT hub_code, hub_id FROM hubs").fetchall())

        # 2. Shipments, with status and delivered_at already worked out from the scans.
        cur.executemany(
            """INSERT INTO shipments (awb_number, customer_id, origin_hub_id, dest_hub_id, weight_kg,
                                      service_type, status, promised_by, created_at, delivered_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [(r.awb_number, cust_id[r.customer_email], hub_id[r.origin_hub], hub_id[r.dest_hub],
              float(r.weight), r.service_type, final_status.get(r.awb_number) or "CREATED",
              r.promised.to_pydatetime(), r.created.to_pydatetime(),
              delivered_at[r.awb_number].to_pydatetime() if r.awb_number in delivered_at else None)
             for r in ships.itertuples()],
        )
        ship_id = dict(conn.execute(
            "SELECT awb_number, shipment_id FROM shipments WHERE awb_number = ANY(%s)",
            (list(ships["awb_number"]),),
        ).fetchall())

        # 3. Scans.
        cur.executemany(
            """INSERT INTO tracking_events (shipment_id, hub_id, status, event_time, remarks)
               VALUES (%s, %s, %s, %s, %s)""",
            [(ship_id[r.awb_number], hub_id.get(r.hub_code), r.status,
              r.t.to_pydatetime(), r.remarks or None)
             for r in events.itertuples()],
        )
        return len(customers)


# ---------------------------------------------------------------- report

def print_report(title, read, loaded, rejects: pd.DataFrame, extra=""):
    print(f"\n{title}: read {read}, loaded {loaded}, rejected {len(rejects)}{extra}")
    if len(rejects):
        for reason, n in rejects["reason"].value_counts().items():
            print(f"    {reason:<38} {n:>5}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Clean and load ParcelTrack CSV data")
    parser.add_argument("--dry-run", action="store_true", help="clean and report, but write nothing")
    args = parser.parse_args(argv)

    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:  # writes happen only inside load()'s transaction
        known_hubs = {r[0] for r in conn.execute("SELECT hub_code FROM hubs")}
        awbs_in_db = {r[0] for r in conn.execute("SELECT awb_number FROM shipments")}

        ships, ship_rej, ship_read = clean_shipments(DATA_DIR / "shipments.csv", known_hubs, awbs_in_db)
        good_awbs = set(ships["awb_number"])
        rejected_awbs = set(ship_rej["awb_number"]) if len(ship_rej) else set()

        events, evt_rej, evt_read, normalised, final_status, delivered_at = clean_events(
            DATA_DIR / "events.csv", known_hubs, good_awbs, rejected_awbs)

        print_report("SHIPMENTS", ship_read, len(ships), ship_rej)
        print_report("SCANS", evt_read, len(events), evt_rej,
                     f"  ({normalised} rows tidied: case/spaces fixed)")

        REJECT_DIR.mkdir(exist_ok=True)
        ship_rej.drop(columns=["weight", "created", "promised"], errors="ignore") \
                .to_csv(REJECT_DIR / "shipments_rejected.csv", index=False)
        evt_rej.drop(columns=["t"], errors="ignore").to_csv(REJECT_DIR / "events_rejected.csv", index=False)
        print(f"\nRejected rows with reasons: {REJECT_DIR.relative_to(DATA_DIR.parent)}/")

        if args.dry_run:
            print("\nDry run: nothing written to the database.")
            return
        if ships.empty:
            print("\nNothing new to load.")
            return
        n_customers = load(conn, ships, events, final_status, delivered_at)
        print(f"\nLoaded into PostgreSQL: {len(ships)} shipments, {len(events)} scans, "
              f"{n_customers} customers checked (new ones added).")


if __name__ == "__main__":
    main()
