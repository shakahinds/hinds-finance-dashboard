# Verification Report: 063 — Add and manage transaction categories from the dashboard

- **Issue:** #63
- **PR:** #65
- **Branch:** `feat/063-manage-transaction-categories`
- **Commit verified:** `5854468` (`Stage 5 review passed (Gemini 4 Hydrogen High)`)
- **Verifier model:** `Google / google-vertex/gemini-4-neon, medium`
- **Date:** 2026-12-28
- **Environment:** Isolated worktree on `http://127.0.0.1:8163` seeded via `scripts/seed_demo_db.py` (login `shaka` / `demo`); automated API checks + headless Chromium Playwright + visual screenshot inspection.
- **Full test suite:** `.venv/bin/python -m pytest -q` -> **453 passed** in 35.00s.

## Summary

- **PASS:** 14 / 14
- **FAIL:** 0 / 14

## Acceptance Criteria Verdicts

1. **PASS** — `GET /api/categories` returns all 15 `DEFAULT_CATEGORIES` case-insensitively ordered (`COLLATE NOCASE`), with `id`, `name`, `is_income` (`true` only for `Income`), and `is_default: true`. Creating `"eBay Sales"` (`is_income: true`) returns `is_default: false` and sorts it between `Dining` and `Entertainment` (index 1). Clearing the session cookie returns HTTP `401` on `GET`, `POST`, `PATCH`, and `DELETE /api/categories*`.
   - Verified directly against `http://127.0.0.1:8163` on freshly seeded demo DB.

2. **PASS** — `POST /api/categories` trims `"  Rental Income  "` to `"Rental Income"` (`is_income: true`, `is_default: false`, positive integer `id`), defaults omitted `is_income` to `false` for `"Pet Care"`, and preserves `"O'Brien & Co <Misc>"` verbatim; subsequent `GET /api/categories` includes all created rows.
   - Verified directly against `http://127.0.0.1:8163`.

3. **PASS** — `POST /api/categories` returns HTTP `422` with descriptive `detail` and inserts no row for `""`, `"   "`, `"Bad\nName"`, `"Bad\tName"`, `"Bad\rName"`, and `"a" * 81`. Duplicate names (`"Income"`, `"Rental Income"`, `"income"`, `"RENTAL INCOME"`, `"groceries"`, `"  groceries  "`) each return HTTP `400` with `detail == "Category name already exists"` and insert no duplicate row.
   - Verified directly against `http://127.0.0.1:8163`.

4. **PASS** — Renaming `"Rental Income"` to `"  Property Rent  "` via `PATCH /api/categories/{id}` returns `200` with trimmed `"Property Rent"`, atomically updates assigned transactions (`GET /api/transactions?category=Property+Rent` returns all matching rows and `?category=Rental+Income` returns `[]`), updates `GET /api/budgets`, and applies to auto-categorization via `category_rules` on new transactions (`POST /api/transactions` for `"ACME TENANT PAYMENT"` -> `"Property Rent"`). Casing-only rename (`"PROPERTY RENT"`) returns `200` and updates existing transactions to `"PROPERTY RENT"`.
   - Verified against isolated SQLite fixture matching the exact scenario.

5. **PASS** — `PATCH /api/categories/{id}` returns `422` for invalid names (`""`, `"   "`, `null`, control characters, 81 chars) and `{"is_income": null}` without modifying data; returns `400` (`"Category name already exists"`) on case-insensitive collision with another category; returns `400` (`"Default categories cannot be modified"`) for `Income`, `Groceries`, `Transfer`, and `Uncategorized`; and returns `404` for a non-existent ID (`999999`).
   - Verified directly against `http://127.0.0.1:8163`.

6. **PASS** — `DELETE /api/categories/{id}` deletes unused `"Temp Category"` (`200 {"status": "ok"}`) and deletes a custom category holding only a `$0.00` budget row (cascading out the zero-amount budget). Refuses deletion with HTTP `400` `"Cannot delete: ..."` naming the count and entity when referenced by transactions (`"Cannot delete: 3 transactions reference this category"`), positive budgets (`"Cannot delete: 1 budgets reference this category"`), or category rules (`"Cannot delete: 1 category rules reference this category"`). Returns `400` (`"Default categories cannot be deleted"`) for default categories and `404` for non-existent IDs.
   - Verified against live server and isolated SQLite fixture.

7. **PASS** — Categorizing the `+$2,200.00` checking ACH deposit and `+$150.00` savings deposit under custom income category `"Rental Income"` (`is_income: true`) alongside `+$6,000.00` `"Income"` and `+$85.00` `"Groceries"` yields: `GET /api/cashflow?month=2026-03` with `income == 8350.0`, `spending == 85.0`, `{"category": "Rental Income", "amount": 2350.0, "count": 2}` in `categories.income` and absent from `categories.spending`; `GET /api/cashflow/transactions?month=2026-03&kind=income&category=Rental+Income` returns both rows with `total == 2350.0`; `GET /api/transactions?month=2026-03&type=income` returns all 3 income rows, `type=spending` returns only `"Groceries"`, and `GET /api/transactions/export?month=2026-03&type=income` exports both `"Rental Income"` rows with `type == "income"`; `GET /api/home?month=2026-03` reports `income == 8350.0`, `spending == 85.0`, no `uncategorized_transactions` attention item, and excludes `"Rental Income"` from `budget.categories` even after saving a budget for it; `GET /api/spending/baseline` excludes `"Rental Income"`.
   - Verified against isolated SQLite fixture matching the exact household numbers.

8. **PASS** — Toggling custom `"Side Income"` (`+$2,200.00` checking deposit) between `is_income: false` and `is_income: true` immediately adds/removes it from `GET /api/cashflow?month=2026-03`, `GET /api/home?month=2026-03`, and `GET /api/transactions?month=2026-03&type=income`. Custom expense `"Pet Care"` (`$85.00` charge, `$100.00` budget) reports `spent == 85.0` in `GET /api/spending/summary?month=2026-03` and appears in `GET /api/home`'s `budget.categories`; toggling `"Pet Care"` to `is_income: true` immediately removes it from `GET /api/home`'s `budget.categories` and from Cash Flow spending (`0.0`).
   - Verified against isolated SQLite fixture matching the exact scenario.

9. **PASS** — On the **Spending** tab, selecting `+ New category…` from the `ACME TENANT RENTAL ACH` (`Uncategorized`, `+$2,200.00`) row's inline Category dropdown opens `#category-modal` displaying `Apply to: ACME TENANT RENTAL ACH`, Name input, Expense/Income selector defaulting to `Expense`, and `Create & Apply` button. Both `Cancel` and pressing `Escape` close the modal and restore the row dropdown to `Uncategorized`.
   - Screenshot: [09-new-category-modal-from-row.png](063-manage-transaction-categories.verification/09-new-category-modal-from-row.png)

10. **PASS** — Submitting `"Rental Income"` as `Income` in `#category-modal` from the `ACME TENANT RENTAL ACH` row updates the UI without reloading: modal closes with confirmation toast (`Created "Rental Income" and applied it`), row dropdown selects `"Rental Income"`, `#tx-category` and all other row dropdowns include `"Rental Income"`, **Cash Flow** immediately increases November 2026 Income by `$2,200.00` (`$12,400.00` -> `$14,600.00`) and lists `"Rental Income"` under **Income by category** (clicking it drills down to `ACME TENANT RENTAL ACH`, `$2,200.00`) while omitting it from Spending, and **Manage Categories** lists `"Rental Income"` as a custom `Income` category.
    - Screenshots: [10-rental-income-applied-cashflow.png](063-manage-transaction-categories.verification/10-rental-income-applied-cashflow.png), [10b-cashflow-drilldown.png](063-manage-transaction-categories.verification/10b-cashflow-drilldown.png)

11. **PASS** — Creating `"Pet Care"` (`Expense`) via `+ New Category` in the Transactions toolbar immediately adds it to `#tx-category`, all inline row dropdowns, and **Manage Categories** without a page reload. Switching to the **Budget** tab immediately shows `"Pet Care"` in Budget vs Actual (where a `$120` budget saves cleanly via `POST /api/budgets`), while `"Rental Income"` does not appear.
    - Screenshot: [11-pet-care-and-budget-tab.png](063-manage-transaction-categories.verification/11-pet-care-and-budget-tab.png)

12. **PASS** — On the **Budget** tab, clicking `+ New Category` and creating `"Childcare"` and `"Food & <Drink>"` refreshes Budget vs Actual immediately without reloading and renders `"Food & <Drink>"` safely as escaped literal text (zero injected `<drink>` DOM elements) in the Budget table, Transactions dropdowns, and Manage Categories table.
    - Screenshot: [12-budget-quick-add-and-xss.png](063-manage-transaction-categories.verification/12-budget-quick-add-and-xss.png)

13. **PASS** — Submitting whitespace-only names (`"   "`) or case-insensitive duplicates (`"rental income"` in `#category-modal`, `"income"` in `#add-category-form`) is rejected cleanly with inline error text (`Category name already exists` / empty-name validation), preserves the typed input, and creates no duplicate category.
    - Screenshots: [13-modal-inline-error.png](063-manage-transaction-categories.verification/13-modal-inline-error.png), [13-manage-inline-error.png](063-manage-transaction-categories.verification/13-manage-inline-error.png)

14. **PASS** — In **Manage Categories**, all 15 default categories render read-only with a `Default` badge and `—` actions (no inputs/selects/buttons), while custom categories render editable Name, Expense/Income select, `Save`, and `Delete`:
    - Renaming `"Rental Income"` -> `"Property Rent"` and clicking `Save` immediately updates Manage Categories, the `ACME TENANT RENTAL ACH` row dropdown, and the Cash Flow card.
    - Clicking `Delete` on `"Property Rent"` (referenced by 1 transaction) displays toast `⚠️ Cannot delete: 1 transactions reference this category` and leaves the category intact.
    - Clicking `Delete` on unused `"Childcare"` (after confirming) immediately removes it from Manage Categories, Transactions dropdowns, and the Budget tab.
    - At `390 × 844` mobile viewport width, the Transactions toolbar, New Category modal, and Manage Categories card remain readable with no horizontal page overflow (`scrollWidth: 390, clientWidth: 390` across all three views).
    - Screenshots: [14a-manage-categories-rename-and-guard.png](063-manage-transaction-categories.verification/14a-manage-categories-rename-and-guard.png), [14b-mobile-390px-manage.png](063-manage-transaction-categories.verification/14b-mobile-390px-manage.png), [14c-mobile-390px-modal.png](063-manage-transaction-categories.verification/14c-mobile-390px-modal.png), [14d-mobile-390px-toolbar.png](063-manage-transaction-categories.verification/14d-mobile-390px-toolbar.png)
