"""
Prepare ParcelTrack for Power BI.

1. Creates (or refreshes) the reporting views in db/reporting_views.sql.
2. Writes each view to powerbi/data/<view>.csv.

Power BI can use the data either way:
  - Live:   Get data -> PostgreSQL database, pick the tables in the `reporting` schema.
            Refresh in Power BI and new scans appear.
  - Files:  Get data -> Text/CSV, pick the files in powerbi/data/.
            For a machine that can't reach the database.

    .venv/bin/python -m etl.export_powerbi
"""

from pathlib import Path

import pandas as pd
import psycopg

from app.db import DATABASE_URL

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "powerbi" / "data"
VIEWS = ["dim_date", "dim_hub", "dim_customer", "fact_shipments", "fact_hub_visits", "fact_events"]


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute((ROOT / "db" / "reporting_views.sql").read_text())
        print("created reporting views")
        for view in VIEWS:
            cur = conn.execute(f"SELECT * FROM reporting.{view}")
            df = pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description]).convert_dtypes()
            df.to_csv(OUT_DIR / f"{view}.csv", index=False)
            print(f"  {view:<16} {len(df):>6} rows -> powerbi/data/{view}.csv")


if __name__ == "__main__":
    main()
