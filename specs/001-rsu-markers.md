# 001: RSU vesting markers on the retirement chart

Issue: #1 · Status: Draft · Planner model: Claude Fable 5.2

## Goal

The Retirement tab's Projection chart marks each year in which unvested stock
units vest, with the amount that lands in the brokerage after tax. The
household can then see why the Taxable band steps up in those years, next to
the retirement and RMD markers the chart already draws.

## Non-goals

- No change to how RSUs are projected or taxed. `rsu_vest`, `flags`, `taxes`,
  the balances, and the top-level `rsu_vests` list keep their current values.
- No vesting schedule. The model assumes each grant's unvested units all vest
  on its one `next_vest_date`, and the chart is yearly, so there is one marker
  per projection year, not one per grant or per tranche.
- No endpoint to create or edit equity grants.
- No fix for the Retirement Accounts card line ("vesting $10K in 2025"), which
  lists the raw `rsu_vests` years and can show a year that has already passed.
- No toggle to hide the markers, no tooltip or year-table changes, and no
  changes to the retirement, RMD, or "Money runs out" markers.
- No browser test tooling.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.utcnow().year`), which is the year of
the first projection row. Projection row `i` is year `Y + i`.

### API (stage 3 writes the acceptance tests for these)

Criteria 1 to 5 use a one-person household (age 50, retires at 60) with 0%
return, 0% inflation, no spending goal, and the default
`rsu_vest_tax_rate_pct` of 40, except where a criterion says otherwise. "Test
setup" below shows how to build it.

1. **Given** one grant with $10,000 unvested and `next_vest_date` `{Y+1}-01-27`,
   **when** the plan is saved with `POST /api/retirement` and read with
   `GET /api/retirement`, **then** in both responses the projection row for
   `Y+1` has `rsu_vest == 10000.0` and `rsu_vest_after_tax == 6000.0`, and every
   other row, including the first (year `Y`), has `rsu_vest_after_tax == 0.0`.
2. **Given** one grant with $10,000 unvested and `next_vest_date` `{Y+2}-01-27`,
   **when** the plan is saved with `annual_return_pct: 12` and
   `rsu_vest_tax_rate_pct: 25`, **then** the row for `Y+2` has
   `rsu_vest == 11268.25` (one year of growth at 1% a month) and
   `rsu_vest_after_tax == 8451.19`, each within one cent.
3. **Given** two grants that vest in the same year, $5,000 on `{Y+2}-01-27` and
   $7,000 on `{Y+2}-06-27`, **when** the plan is read, **then** the row for
   `Y+2` has `rsu_vest_after_tax == 7200.0` and no other row has a non-zero
   `rsu_vest_after_tax`.
4. **Given** one grant with $10,000 unvested and `next_vest_date` `{Y-1}-01-27`
   (a stale statement) and one with $2,000 unvested and `next_vest_date` NULL,
   **when** the plan is read, **then** the row for `Y+1` has
   `rsu_vest_after_tax == 7200.0` and no other row has a non-zero
   `rsu_vest_after_tax`.
5. **Given** no equity grants, or only a grant whose `unvested_quantity` is 0,
   **when** the plan is read, **then** every projection row has the key
   `rsu_vest_after_tax` and its value is `0.0`.
6. **Given** a database filled by the demo seed (`scripts/seed_demo_db.py`),
   **when** `GET /api/retirement` is read, **then** exactly two projection rows
   have a non-zero `rsu_vest_after_tax`: `18000.0` in `Y+1` and `25480.27` in
   `Y+2` (within one cent). `GET /api/equity-grants` reports
   `summary.total_unvested_value == 70000.0`.

### Page (stage 6 verifies these on the demo data, with screenshots)

The markers are drawn on a canvas, which pytest cannot read, so these four have
no acceptance tests.

7. **Given** a fresh demo database, **when** the user logs in and opens the
   Retirement tab, **then** the Projection chart has a dashed vertical marker
   at `Y+1` labeled `RSUs vest +$18K` and one at `Y+2` labeled
   `RSUs vest +$24K`. Both use one color that no other marker uses. The note
   under the chart includes "RSU markers show the amount added to the brokerage
   after tax at vest."
8. **Given** the same page, **when** the user ticks "Show nominal dollars",
   **then** the `Y+2` label reads `RSUs vest +$25K` and the `Y+1` label still
   reads `RSUs vest +$18K`. Unticking restores `+$24K`.
9. **Given** the same page, **then** the "Alex retires", "Sam retires", and
   "Alex RMDs" markers have the same year, label, and color as on `main`, and
   no marker label is drawn on top of another.
10. **Given** the demo database with every `equity_grants` row deleted,
    **when** the Retirement tab is reloaded, **then** the chart has no RSU
    markers and the note under it has no RSU sentence.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a logged-in FastAPI `TestClient` on a
  fresh temporary database, and `db_conn`, a `sqlite3` connection to that same
  database. Use both; do not import anything from `backend.main` at module
  level.
- Create the account that holds the grants:
  `client.post("/api/accounts", json={"name": "Stock Units", "type": "investment", "owner": "Shaka"})`
  returns 200 and a body with `id`.
- No endpoint creates grants, so insert them with `db_conn` and commit:

  ```sql
  INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity,
      unvested_quantity, current_value, next_vest_date, as_of_date)
  VALUES (:account_id, 2025, 1, 0, 100, 10000.0, :next_vest_date, '2026-12-03')
  ```

  Build `next_vest_date` from `Y`, for example `f"{Y + 1}-01-27"`, or pass
  `None` for NULL. A grant's unvested value is
  `current_value * unvested_quantity / (vested_quantity + unvested_quantity)`,
  so with `vested_quantity` 0 it equals `current_value`. For the fully vested
  grant in criterion 5 use `vested_quantity` 100 and `unvested_quantity` 0.
- Save the plan (the response has the same shape as `GET /api/retirement`):

  ```python
  client.post(
      "/api/retirement",
      json={
          "annual_return_pct": 0.0,
          "inflation_pct": 0.0,
          "state_tax_rate_pct": 0.0,
          "capital_gains_tax_rate_pct": 0.0,
          "return_volatility_pct": 0.0,
          "people": [{"name": "Shaka", "birth_year": Y - 50, "retirement_age": 60}],
      },
  )
  ```

  `response.json()["projection"]` is the list of rows, each with `year`.
- For criterion 6, fill the test database with
  `from scripts.seed_demo_db import seed` and `seed(client)`, imported inside
  the test function. `seed(client)` keeps that signature.
- The field does not exist yet. Read it with `row.get("rsu_vest_after_tax")` so
  each test fails on an assertion.

## API and data changes

- `GET /api/retirement` and `POST /api/retirement`: every item of `projection`
  gains `rsu_vest_after_tax` (number, nominal dollars, rounded to cents). It is
  the part of that year's `rsu_vest` added to the taxable balance: `rsu_vest`
  minus the tax the projection withholds at vest, which is
  `rsu_vest * (1 - rsu_vest_tax_rate_pct / 100)`. It is `0.0` in a year with no
  vest. Compute it from the unrounded amounts, as the other row fields are.
- No database columns and no migration.
- `scripts/seed_demo_db.py` adds an account "Alex RSU Plan" (`investment`,
  owner Alex, `taxable`) with no balance snapshot and two fully unvested
  grants, dated relative to the seed year `S`:

  | award_year | grant_price | unvested_quantity | current_value | next_vest_date |
  |---|---|---|---|---|
  | `S-1` | 180 | 150 | 30,000 | `{S+1}-03-15` |
  | `S` | 180 | 200 | 40,000 | `{S+2}-03-15` |

  The script inserts these rows directly into the database it is creating,
  because no endpoint creates grants. Everything else in the demo data and the
  demo plan stays as it is.

## UI changes

Retirement tab, Projection chart (`retirement-line-chart`). No new controls.

- For each projection row after the first with `rsu_vest_after_tax > 0`, add a
  marker to the list the existing `retMarkers` plugin draws: a dashed vertical
  line at that row with the label `RSUs vest +` followed by the amount.
- The amount is `rsu_vest_after_tax` in the chart's current dollars: divided by
  `(1 + inflation_pct / 100) ** i` for row `i` by default, and as returned when
  "Show nominal dollars" is ticked. Format it like the chart's y-axis ticks
  (`$950`, `$18K`, `$1.25M`).
- All RSU markers share one new color, different from the retirement (blue),
  RMD (purple), and "Money runs out" (red) markers.
- When at least one RSU marker is drawn, the note under the chart
  (`ret-chart-note`) also says "RSU markers show the amount added to the
  brokerage after tax at vest."

## Risks for the reviewer

- **Which year gets the marker.** The top-level `rsu_vests` list holds the raw
  year from `next_vest_date`. The projection moves a past, current-year, or
  missing date to `Y+1`, and a vest dated after the plan's last year never
  happens. Markers must come from the projection rows, not from `rsu_vests`.
- **Money math.** `rsu_vest_after_tax` must equal what the projection adds to
  the taxable balance in that year, using the same rate and the grown value at
  vest, not the value today. Rounding the gross first and then applying the
  rate can be a cent off.
- **Today's dollars.** Rows are nominal. The default label must be deflated
  once, by the row's offset from `Y`, the same way the stacked bands are. On
  the demo data only the `Y+2` label shows the difference ($24K against $25K).
- **Year boundaries.** The backend takes `Y` from UTC, and the seed script
  takes its year from the local date. For a few hours around New Year the two
  differ, and the demo vests would shift by a year.
- **Label crowding.** Vests in consecutive years sit about 20 pixels apart, and
  a vest can share a year with a retirement marker. The plugin staggers nearby
  labels; check that it still does with four or more RSU markers.
- **Live data.** There is no migration, but the live database has real grants,
  some possibly with a `next_vest_date` that has passed. Their marker appears
  at next year, as the projection already assumes.
- **Seed safety.** The seed must insert the grants into the database it was
  asked to create (`--db`), and must keep refusing to write to an existing
  file.

## Open questions for the owner

1. The label shows the after-tax amount, because that is the step in the
   Taxable band. The year-by-year table shows the gross amount. Is after-tax
   the number you want on the chart?
2. "Tranches" is read as one marker per vest year, because the database holds
   one vest date per grant. Marking a full schedule (for example quarterly
   vests of one grant) needs schedule data and is a separate feature.
3. Criteria 7 to 10 are checked by the verifier only, because nothing in the
   test setup can read a canvas. Is that acceptable for page behavior?
4. The demo seed writes grants straight to its database. The alternative is a
   new endpoint for creating grants, which this spec leaves out.
