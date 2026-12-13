# ParcelTrack in Power BI

A two-page Power BI report on the ParcelTrack data (`ParcelTrack.pbix`). It answers the same question as the web dashboard, *which hub is making parcels late?*, but on a star-schema model that anyone can slice by date, service, hub or customer.

## What's here

| File | What it is |
|---|---|
| `../db/reporting_views.sql` | The reporting layer: 6 views in a `reporting` schema, shaped as a star schema |
| `../etl/export_powerbi.py` | Creates the views and writes them to `data/*.csv` |
| `data/*.csv` | The views as files, for machines that can't reach the database |
| `measures.dax` | Every DAX measure the report uses, with comments |
| `ParcelTrack.pbix` | The finished report: open it in Power BI Desktop |

```bash
.venv/bin/python -m etl.export_powerbi
```

## The model

```
                     dim_date
              booked_date │ ┆ delivered_date (inactive)
                          ▼ ┆
dim_customer ──────► fact_shipments ──────► fact_events
                          ▲ ┆                 (one row per scan)
             origin_hub_id │ ┆ dest_hub_id (inactive)
                          dim_hub ──────► fact_hub_visits ◄── dim_date (arrived_date)
```

| Table | Grain (one row per…) | Rows |
|---|---|---|
| `fact_shipments` | parcel | 1,003 |
| `fact_hub_visits` | stop at a hub: arrival, departure, hours held | 2,563 |
| `fact_events` | scan | 8,122 |
| `dim_hub` | hub | 11 |
| `dim_customer` | customer | 63 |
| `dim_date` | calendar day (continuous) | 42 |

Design choices:
- **Views, not copies.** Power BI reads live tables, so a refresh shows new scans without another ETL run.
- **Numbers are worked out in SQL** (`transit_hours`, `hours_at_hub`, 1/0 flags like `is_late`). The flags make DAX simple: `SUM(is_late)` counts late parcels.
- **Role-playing dimensions.** `dim_hub` is both origin and destination, and `dim_date` is both booked and delivered date. Power BI allows one active relationship between two tables, so the second one is inactive. Measures switch to it with `USERELATIONSHIP`.
- **No ambiguous paths.** `fact_hub_visits` carries its own `parcel_was_late` flag instead of linking to `fact_shipments`. `fact_events` carries `hub_code` instead of linking to `dim_hub`. Otherwise a filter could reach the same table by two routes.

---

## Build it (about 2 hours the first time)

Power BI Desktop is free, but it **runs only on Windows**. On a Mac, see the last section.

### 1. Load the data
1. **Home → Get data → Text/CSV.** Load the 6 files in `powerbi/data/` one at a time. To use live data instead, choose **PostgreSQL database**, server `localhost`, database `parceltrack`, then tick the 6 tables under `reporting`.
2. Click **Transform data** to open **Power Query**. For each table, check the column types: dates as *Date*, `created_at`, `delivered_at` and `promised_by` as *Date/Time*, flags as *Whole number*, hours as *Decimal*. Then **Close & Apply**.

### 2. Build the model (Model view, left sidebar)
1. Drag to create these relationships, all **one-to-many, single direction**:

   | From (one) | To (many) | Active? |
   |---|---|---|
   | `dim_date[date]` | `fact_shipments[booked_date]` | yes |
   | `dim_date[date]` | `fact_shipments[delivered_date]` | **no** |
   | `dim_hub[hub_id]` | `fact_shipments[origin_hub_id]` | yes |
   | `dim_hub[hub_id]` | `fact_shipments[dest_hub_id]` | **no** |
   | `dim_customer[customer_id]` | `fact_shipments[customer_id]` | yes |
   | `dim_hub[hub_id]` | `fact_hub_visits[hub_id]` | yes |
   | `dim_date[date]` | `fact_hub_visits[arrived_date]` | yes |
   | `fact_shipments[shipment_id]` | `fact_events[shipment_id]` | yes |

2. Select `dim_date`, then **Table tools → Mark as date table → `date`**.
3. In `dim_date`, select `month` and choose **Sort by column → `month_no`** so months sort in calendar order, not alphabetically. Do the same for `weekday` with `weekday_no`.
4. Hide the ID columns from report view (right-click → *Hide in report view*). People shouldn't drag `hub_id` onto a chart.

### 3. Add the measures
Select a table, choose **New measure**, and paste one formula from `measures.dax`. Format the `%` measures as Percentage with 1 decimal.

### 4. Page 1: Overview
- **4 cards:** Parcels, On-time %, Avg Transit Hours, Late Deliveries
- **Line chart:** X = `dim_date[date]`, Y = Parcels, and Late Deliveries as a second line
- **Clustered bar:** Y = `service_type`, X = On-time % (EXPRESS is the late one: 93%, against 99.4% for STANDARD)
- **Slicers:** `dim_date[month]`, `fact_shipments[service_type]`

### 5. Page 2: Hub performance (the finding)
- **Bar chart:** Y = `dim_hub[hub_code]`, X = Late % Via Hub, sorted descending. NAG (8.3%) is far ahead of the next hub (AMD, 5.1%).
- **Bar chart:** Y = `hub_code`, X = Avg Hours At Hub. NAG holds parcels longest (12.6 h), and HYD, the other sorting hub, is lowest (4.0 h).
- **Table:** columns = `hub_code`, values = Hub Visits, Avg Hours At Hub, Exceptions At Hub, Late % Via Hub, Share Of All Late Parcels. Add **conditional formatting → background colour** on Late % Via Hub.
- **Scatter:** X = Avg Hours At Hub, Y = Late % Via Hub, Values = `hub_code`. NAG sits alone in the top-right corner.
- **Reading it:** Share Of All Late Parcels is 73% for NAG: 22 of the 30 late parcels went through it.

### 6. Next step, not built yet: Page 3, Parcel journey (drill-through)
- New page. Drag `fact_shipments[awb_number]` into **Drill through** on the Build pane.
- **Table:** `fact_events` event_time, status, hub_code, remarks, sorted by time.
- On page 2, add a table of late parcels (awb_number, service_type, transit_hours, filtered to `is_late = 1`). Right-click a row and choose **Drill through → Parcel journey** to see that parcel's scans.

### 7. Publish
**Home → Publish** sends the report to the Power BI Service (app.powerbi.com), where it can be shared and refreshed on a schedule. A report connected to a local PostgreSQL needs an **on-premises data gateway** to refresh from the cloud. The CSV version doesn't.

---

## On a Mac
Power BI Desktop has no Mac version. Options, in order of ease:
1. A Windows PC: a college lab, a friend's laptop or a family computer. Copy the `powerbi/` folder over and build there.
2. **Power BI Service in the browser** (app.powerbi.com, sign in with a college Microsoft account). Upload the CSVs, then use *Create a report*. You can build visuals and measures, but modelling is more limited than in Desktop.
3. A Windows virtual machine (Parallels or UTM). This takes the longest to set up.
