"""
Make a realistic, MESSY dataset to practise cleaning on.

Real scan feeds are never clean: scanners resend the same scan, staff type hub codes
in lowercase, rows arrive out of order, a faulty device sends garbage. This script
builds ~1,000 parcel journeys, then deliberately plants known problems in them.

Because we plant the problems ourselves, we know exactly how many of each there are.
They are written to data/expected.json, so we can PROVE the loader catches every one.

Run (from the parceltrack folder):
    .venv/bin/python -m etl.generate_data

Writes:
    data/shipments.csv   one row per parcel (the booking "manifest")
    data/events.csv      one row per scan, shuffled into random order
    data/expected.json   how many of each problem were planted
"""

import csv
import json
import random
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

random.seed(42)  # same "random" data every run, so results are repeatable

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
NOW = datetime(2026, 12, 8, 9, 0)  # scans after this moment "haven't happened yet"
N_SHIPMENTS = 1000

GATEWAYS = ["BOM", "DEL", "MAA", "CCU"]
SORTING = ["NAG", "HYD"]
DELIVERY = ["IDR", "BLR", "AMD", "PNQ"]
# Nagpur is the problem hub: more exceptions and slower sorting. The analytics
# should be able to discover this from the data alone.
EXCEPTION_RATE = {"NAG": 0.20, "HYD": 0.04}
DWELL_HOURS = {"NAG": (6, 14), "HYD": (2, 5)}
PROMISE_DAYS = {"EXPRESS": 2, "STANDARD": 5}

FIRST = ["Aarav", "Diya", "Kabir", "Meera", "Rohan", "Sara", "Vikram", "Ananya", "Arjun",
         "Isha", "Karan", "Neha", "Pranav", "Riya", "Siddharth", "Tara", "Yash", "Zoya"]
LAST = ["Sharma", "Iyer", "Khan", "Nair", "Patel", "Reddy", "Das", "Joshi", "Menon", "Singh"]
CITIES = ["Indore", "Mumbai", "Delhi", "Bengaluru", "Pune", "Chennai", "Ahmedabad", "Kolkata"]


def ts(t: datetime) -> str:
    """Most scanners send '2026-12-03 14:05:00'; about 1 in 10 send ISO '2026-12-03T14:05'."""
    return t.strftime("%Y-%m-%dT%H:%M") if random.random() < 0.10 else t.strftime("%Y-%m-%d %H:%M:%S")


def make_customers(n=60):
    people = []
    for i in range(n):
        first, last = random.choice(FIRST), random.choice(LAST)
        people.append({"name": f"{first} {last}",
                       "email": f"{first.lower()}.{last.lower()}{i}@example.com",
                       "city": random.choice(CITIES)})
    return people


def journey(awb: str, service: str, created: datetime) -> list[dict]:
    """All scans for one parcel, in time order, stopping at NOW."""
    speed = 0.6 if service == "EXPRESS" else 1.0
    origin = random.choice(GATEWAYS)
    dest = random.choice([h for h in DELIVERY + GATEWAYS if h != origin])
    via = random.choice(SORTING) if random.random() < 0.6 else None

    events, t = [], created

    def scan(status, hub, hours=0.0, remarks="", sped_up=True):
        nonlocal t
        t += timedelta(hours=hours * (speed if sped_up else 1.0))
        t = t.replace(second=0, microsecond=0)
        events.append({"awb_number": awb, "status": status, "hub_code": hub or "",
                       "event_time": t, "remarks": remarks})

    scan("CREATED", None, remarks="Booked online")
    scan("PICKED_UP", None, random.uniform(2, 8))
    scan("AT_HUB", origin, random.uniform(3, 6), f"Arrived at {origin}")
    if service == "STANDARD":  # standard parcels wait for the next cheap linehaul
        scan("IN_TRANSIT", origin, random.uniform(2, 6) + random.uniform(0, 30), sped_up=False)
    else:
        scan("IN_TRANSIT", origin, random.uniform(2, 6))
    if via:
        scan("AT_HUB", via, random.uniform(8, 16), f"Arrived at {via}")
        if random.random() < EXCEPTION_RATE[via]:
            reason = random.choice(["Missed connection", "Sort delay", "Damaged label, relabelled"])
            scan("EXCEPTION", via, random.uniform(1, 2), reason)
            scan("IN_TRANSIT", via, random.uniform(24, 40))
        else:
            scan("IN_TRANSIT", via, random.uniform(*DWELL_HOURS[via]))
    scan("AT_HUB", dest, random.uniform(8, 16), f"Arrived at {dest}")
    if random.random() < 0.03:
        scan("EXCEPTION", dest, 1, "Address query")
        scan("OUT_FOR_DELIVERY", dest, random.uniform(20, 30))
    else:
        scan("OUT_FOR_DELIVERY", dest, random.uniform(8, 14))
    if random.random() < 0.04:  # nobody home: back to the hub, retry next day
        scan("AT_HUB", dest, random.uniform(3, 6), "Receiver not available")
        scan("OUT_FOR_DELIVERY", dest, random.uniform(16, 22))
    scan("DELIVERED", dest, random.uniform(1, 6), "Delivered")

    return [e for e in events if e["event_time"] <= NOW], origin, dest


def main():
    DATA_DIR.mkdir(exist_ok=True)
    customers = make_customers()
    shipments, events = [], []

    # ---------- 1. clean data ----------
    start = datetime(2026, 11, 1, 8, 0)
    span_minutes = int((datetime(2026, 12, 7, 18, 0) - start).total_seconds() // 60)
    for i in range(N_SHIPMENTS):
        awb = str(2000000001 + i)
        service = "EXPRESS" if random.random() < 0.4 else "STANDARD"
        created = start + timedelta(minutes=random.randrange(span_minutes))
        evs, origin, dest = journey(awb, service, created)
        cust = random.choice(customers)
        weight = round(random.uniform(0.2, 8) if service == "EXPRESS" else random.uniform(0.5, 30), 2)
        shipments.append({
            "awb_number": awb, "customer_name": cust["name"], "customer_email": cust["email"],
            "customer_city": cust["city"], "origin_hub": origin, "dest_hub": dest,
            "weight_kg": f"{weight}", "service_type": service,
            "created_at": created.strftime("%Y-%m-%d %H:%M:%S"),
            "promised_by": (created + timedelta(days=PROMISE_DAYS[service])).strftime("%Y-%m-%d %H:%M:%S"),
        })
        events.extend(evs)

    expected_ship = Counter()
    expected_evt = Counter()

    # ---------- 2. harmless mess: should be FIXED, not rejected ----------
    for e in events:
        if e["hub_code"] and random.random() < 0.03:
            e["hub_code"] = random.choice([e["hub_code"].lower(), f" {e['hub_code']} ", e["hub_code"].title()])
        elif random.random() < 0.02:
            e["status"] = e["status"].lower() + " "

    # ---------- 3. real timestamp errors on real rows ----------
    # The DELIVERED scan is recorded BEFORE the out-for-delivery scan (scanner clock wrong).
    # After sorting by time, the parcel appears to jump to DELIVERED too early.
    by_awb = {}
    for e in events:
        by_awb.setdefault(e["awb_number"], []).append(e)
    delivered_awbs = [a for a, evs in by_awb.items() if evs[-1]["status"].strip().upper() == "DELIVERED"]
    clock_error_rows = []
    for awb in random.sample(delivered_awbs, 25):
        evs = by_awb[awb]
        last_ofd = [e for e in evs if e["status"].strip().upper() == "OUT_FOR_DELIVERY"][-1]
        evs[-1]["event_time"] = last_ofd["event_time"] - timedelta(minutes=random.randint(60, 180))
        clock_error_rows.append(id(evs[-1]))
    expected_evt["invalid status transition"] += 25

    # ---------- 4. junk rows added to the feed ----------
    real_awbs = [s["awb_number"] for s in shipments]
    extra = []

    def junk(n, reason, **row):
        for _ in range(n):
            r = {"awb_number": random.choice(real_awbs), "status": "AT_HUB", "hub_code": "BOM",
                 "event_time": NOW - timedelta(days=random.randint(1, 20)), "remarks": "device glitch"}
            r.update({k: (v() if callable(v) else v) for k, v in row.items()})
            extra.append(r)
        expected_evt[reason] += n

    # Scanner resent a scan: an exact copy of a real row (never of a clock-error row).
    for src in random.sample([e for e in events if id(e) not in clock_error_rows], 80):
        extra.append(dict(src))
    expected_evt["duplicate scan"] += 80

    junk(15, "missing required field", awb_number="")
    junk(10, "missing required field", status="")
    junk(15, "unknown status", status=lambda: random.choice(["DELIVERD", "INTRANSIT", "PICKEDUP", "LOST"]))
    junk(15, "bad event_time", event_time=lambda: random.choice(["", "not-a-time", "2026-13-45 10:00", "31/12/2026"]))
    junk(12, "unknown hub", hub_code=lambda: random.choice(["ZZZ", "XXX", "B0M"]))
    junk(10, "status needs a hub_code", hub_code="")
    junk(20, "unknown AWB", awb_number=lambda: str(random.randint(9000000000, 9099999999)))

    # ---------- 5. bad shipment rows ----------
    def bad_shipment(reason, **changes):
        base = dict(random.choice(shipments[:N_SHIPMENTS]))  # always start from a clean row
        base["awb_number"] = str(random.randint(3000000000, 3099999999))
        base.update(changes)
        shipments.append(base)
        expected_ship[reason] += 1
        # each bad shipment also has two scans, which must be rejected with it
        for status in ("CREATED", "PICKED_UP"):
            extra.append({"awb_number": base["awb_number"], "status": status, "hub_code": "",
                          "event_time": datetime(2026, 12, 1, 10) + timedelta(hours=len(extra) % 5),
                          "remarks": ""})
            expected_evt["shipment was rejected"] += 1

    for _ in range(6):
        bad_shipment("weight must be > 0", weight_kg=random.choice(["0", "-2.5", "-1"]))
    for _ in range(5):
        hub = random.choice(GATEWAYS)
        bad_shipment("origin and destination are the same", origin_hub=hub, dest_hub=hub)
    for _ in range(4):
        bad_shipment("unknown service type", service_type="OVERNIGHT")
    for _ in range(4):
        bad_shipment("missing required field", customer_email="")
    for _ in range(3):
        bad_shipment("bad number or date", created_at="32/13/2026")
    # Same AWB booked twice with different weights: keep the first, reject the second.
    for src in random.sample(shipments[:N_SHIPMENTS], 8):
        dup = dict(src)
        dup["weight_kg"] = f"{float(src['weight_kg']) + 1:.2f}"
        shipments.append(dup)
        expected_ship["duplicate AWB in file"] += 1

    # ---------- 6. write files ----------
    all_events = events + extra
    random.shuffle(all_events)  # feeds arrive out of order
    random.shuffle(shipments)

    with open(DATA_DIR / "shipments.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(shipments[0]))
        w.writeheader()
        w.writerows(shipments)

    with open(DATA_DIR / "events.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["awb_number", "status", "hub_code", "event_time", "remarks"])
        w.writeheader()
        for e in all_events:
            row = dict(e)
            if isinstance(row["event_time"], datetime):
                row["event_time"] = ts(row["event_time"])
            w.writerow(row)

    # Rows the loader should tidy up (case / spaces) rather than reject.
    normalised = sum(1 for e in all_events
                     if e["hub_code"] != e["hub_code"].strip().upper()
                     or e["status"] != e["status"].strip().upper())

    expected = {
        "shipments": {"rows": len(shipments), "rejected": dict(expected_ship),
                      "loaded": len(shipments) - sum(expected_ship.values())},
        "events": {"rows": len(all_events), "normalised": normalised, "rejected": dict(expected_evt),
                   "loaded": len(all_events) - sum(expected_evt.values())},
    }
    (DATA_DIR / "expected.json").write_text(json.dumps(expected, indent=2))
    print(f"Wrote {len(shipments)} shipments and {len(all_events)} scans to {DATA_DIR}")
    print(json.dumps(expected, indent=2))


if __name__ == "__main__":
    main()
