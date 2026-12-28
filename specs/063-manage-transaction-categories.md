# 063: Add and manage transaction categories from the dashboard

Issue: #63 · Status: Draft · Planner model: Gemini 4 Neon (google-vertex/gemini-4-neon, high)

## Goal

The household can create, edit, and delete custom transaction categories—both
income (such as `Rental Income`) and expense (such as `Pet Care`)—directly from
the dashboard without reloading the page, including inline while categorizing a
transaction. Custom income categories count as income everywhere the dashboard
calculates cash flow, spending, budgets, and transaction types, and duplicate or
invalid category names are rejected cleanly.

## Non-goals

- No new top-level navigation tab; category creation and management live in the
  **Spending** tab (with a quick `+ New Category` button on the **Budget** tab)
  and a shared modal dialog.
- No database schema changes, new tables, or migrations in
  `backend/database.py`, and no changes to `scripts/seed_demo_db.py` or
  `DEFAULT_CATEGORIES`.
- No editing or deleting of the 15 built-in default categories in
  `DEFAULT_CATEGORIES` (see "Planner's choices the owner can change").
- No category rules editor UI (covered separately by Issue #26), no category
  hierarchy/subcategories, no custom icons/colors per category, and no bulk
  re-categorization or category merge tool.
- No changes to `classify_transaction` business rules, `GET /api/spending/summary`
  response shape, `POST /api/budgets` acceptance of valid `category_id`s, or
  the Rental tab's `real_estate`-account category input.
- No browser test tooling.

## Acceptance criteria

"API and data changes" defines the exact validation rules, status codes,
response shapes, and referential-integrity behavior. All `/api/categories*`
endpoints require an authenticated session (`401` when unauthenticated).

### API (stage 3 writes the acceptance tests for these)

1. **Given** an authenticated client on a freshly initialized database, **when**
   it requests `GET /api/categories`, **then** the response is 200 with all 15
   `DEFAULT_CATEGORIES` ordered case-insensitively by `name` (`COLLATE NOCASE`,
   tie-broken by `name`), each item having `id` (int), `name` (str),
   `is_income` (bool — `true` only for `Income`), and `is_default` (`true` for
   all 15 defaults). **When** a custom category `"eBay Sales"` (`is_income:
   true`) is created via `POST /api/categories`, **then** `GET /api/categories`
   returns it with `is_default: false` sorted alphabetically between `Dining`
   and `Entertainment` (not after `Utilities`). **When** the session cookie is
   cleared, **then** `GET /api/categories`, `POST /api/categories`,
   `PATCH /api/categories/{id}`, and `DELETE /api/categories/{id}` all return
   401.
2. **Given** an authenticated client, **when** it calls `POST /api/categories`
   with `{"name": "  Rental Income  ", "is_income": true}`, **then** the
   response is 200 with `name == "Rental Income"` (trimmed), `is_income is True`,
   `is_default is False`, and a positive integer `id`, and a subsequent
   `GET /api/categories` includes it. **When** it calls `POST /api/categories`
   with `{"name": "Pet Care"}` (omitting `is_income`), **then** the response is
   200 with `name == "Pet Care"`, `is_income is False`, and `is_default is False`.
   **When** it calls `POST /api/categories` with special characters such as
   `{"name": "O'Brien & Co <Misc>", "is_income": false}`, **then** the response
   is 200 and preserves the exact trimmed name.
3. **Given** an authenticated client, **when** it calls `POST /api/categories`
   with an empty name (`""`), whitespace-only name (`"   "`), a name containing
   a control character (`"Bad\nName"`, `"Bad\tName"`, `"Bad\rName"`), or a name
   longer than 80 characters (`"a" * 81`), **then** each request returns 422
   with a descriptive `detail` message and inserts no row. **When** it calls
   `POST /api/categories` with a name that duplicates an existing category—either
   exact (`"Income"`, `"Rental Income"`), differing only in case (`"income"`,
   `"RENTAL INCOME"`, `"groceries"`), or differing only in surrounding whitespace
   (`"  groceries  "`)—**then** each request returns 400 with
   `detail == "Category name already exists"` and inserts no duplicate row.
4. **Given** an authenticated client and a custom category `"Rental Income"`
   (`is_income: true`) assigned to two checking transactions in `2026-03`,
   **when** it calls `PATCH /api/categories/{id}` with
   `{"name": "  Property Rent  "}`, **then** the response is 200 with
   `name == "Property Rent"`, `is_income is True`, and `is_default is False`;
   both existing transactions now report `category == "Property Rent"` via
   `GET /api/transactions?category=Property+Rent` (and
   `GET /api/transactions?category=Rental+Income` returns `[]`); and any
   existing `budgets` or `category_rules` rows for that `category_id` reflect
   `"Property Rent"` (via `GET /api/budgets` and auto-categorization on new
   transactions). **When** it calls `PATCH /api/categories/{id}` changing only
   casing (`{"name": "PROPERTY RENT"}`), **then** the response is 200 and
   existing transactions update to `"PROPERTY RENT"`.
5. **Given** an authenticated client, **when** it calls
   `PATCH /api/categories/{id}` on a custom category with an invalid name (`""`,
   `"   "`, `null`, control character, or 81 chars) or `{"is_income": null}`,
   **then** the response is 422 and the category and transactions are unchanged.
   **When** it renames a custom category to a name matching another category
   case-insensitively (e.g. `"income"` or another custom category's name in
   different case), **then** the response is 400 with
   `detail == "Category name already exists"`. **When** it calls
   `PATCH /api/categories/{id}` on any default category (such as `Income`,
   `Groceries`, `Transfer`, or `Uncategorized`), **then** the response is 400
   with `detail == "Default categories cannot be modified"`. **When** `id`
   does not exist, **then** `PATCH /api/categories/{id}` returns 404.
6. **Given** an authenticated client and a custom category `"Temp Category"`
   (`is_income: false`), **when** no transactions, positive budgets, or category
   rules reference it, **then** `DELETE /api/categories/{id}` returns 200
   `{"status": "ok"}` and `GET /api/categories` no longer includes it. **When**
   a custom category has only a `$0.00` budget row (via `POST /api/budgets`
   with `amount: 0`) and no transactions or category rules, **then**
   `DELETE /api/categories/{id}` still succeeds (200) and cascades out the
   zero-amount budget row. **When** a custom category is referenced by at least
   one transaction, at least one positive budget (`ROUND(amount, 2) > 0`), or at
   least one category rule, **then** `DELETE /api/categories/{id}` returns 400
   with a `detail` message starting with `"Cannot delete:"` naming the count and
   referencing entity, and the category remains intact. **When**
   `DELETE /api/categories/{id}` is called on any default category, **then** it
   returns 400 with `detail == "Default categories cannot be deleted"`. **When**
   `id` does not exist, **then** it returns 404.
7. **Given** a household with a checking account, a savings account, and a
   credit card, an initially `"Uncategorized"` checking ACH deposit of
   `+$2,200.00` on `2026-03-10`, a payroll checking deposit of `+$6,000.00`
   (`"Income"`), a savings deposit of `+$150.00`, and a credit card charge of
   `+$85.00` (`"Groceries"`), **when** the client creates `"Rental Income"`
   (`is_income: true`) via `POST /api/categories` and categorizes both the
   checking ACH deposit and the savings deposit as `"Rental Income"` via
   `PATCH /api/transactions/{id}`, **then**:
   - `GET /api/cashflow?month=2026-03` reports `months[-1].income == 8350.0`,
     `months[-1].spending == 85.0`, `categories.income` includes
     `{"category": "Rental Income", "amount": 2350.0, "count": 2}` alongside
     `Income`, and `categories.spending` does not include `"Rental Income"`.
   - `GET /api/cashflow/transactions?month=2026-03&kind=income&category=Rental+Income`
     returns both transactions with `total == 2350.0`.
   - `GET /api/transactions?month=2026-03&type=income` returns the payroll
     deposit and both `"Rental Income"` deposits;
     `GET /api/transactions?month=2026-03&type=spending` returns only the
     `"Groceries"` charge; and `GET /api/transactions/export?month=2026-03&type=income`
     exports the `"Rental Income"` rows with `type == "income"`.
   - `GET /api/home?month=2026-03` reports `cash_flow.income == 8350.0`,
     `cash_flow.spending == 85.0`, no `uncategorized_transactions` attention item,
     and excludes `"Rental Income"` from `budget.categories` even if a budget row
     is saved for it via `POST /api/budgets`.
   - `GET /api/spending/baseline` (when `2026-03` is inside the 12-month window)
     does not include `"Rental Income"` in `by_category` or monthly spending.
8. **Given** a household with a checking deposit of `+$2,200.00` in `2026-03`
   categorized under a custom category `"Side Income"` created with
   `is_income: false`, **when** the client toggles `"Side Income"` to
   `is_income: true` via `PATCH /api/categories/{id}` with `{"is_income": true}`,
   **then** `GET /api/cashflow?month=2026-03`, `GET /api/home?month=2026-03`,
   and `GET /api/transactions?month=2026-03&type=income` immediately include
   the `+$2,200.00` transaction as income under `"Side Income"` (and toggling
   back to `is_income: false` immediately removes it from income).
   Similarly, **when** a custom expense category `"Pet Care"` (`is_income: false`)
   has a `$85.00` credit card charge and a `$100.00` budget for `2026-03`,
   **then** `GET /api/spending/summary?month=2026-03` reports `spent == 85.0`
   for `"Pet Care"`, `GET /api/home?month=2026-03` includes `"Pet Care"` in
   `budget.categories`, and toggling `"Pet Care"` to `is_income: true`
   immediately removes it from `GET /api/home`'s `budget.categories` and from
   Cash Flow spending.

### UI (verified in stage 6 on the running app with demo data)

9. **Given** a signed-in user on the **Spending** tab viewing the Transactions
   table (including an `Uncategorized` positive checking ACH deposit created or
   present in the demo month), **when** the user opens that transaction row's
   inline Category `<select>` dropdown and chooses `+ New category…`, **then**
   the New Category modal (`#category-modal`) opens showing the transaction's
   description, with a Name input, an Expense/Income type selector (defaulting
   to Expense), and a `Create & Apply` button; cancelling or pressing Escape
   closes the modal and leaves the row's dropdown unchanged on its original
   category.
10. **Given** the New Category modal opened from that `Uncategorized` checking
    ACH transaction row, **when** the user enters `"Rental Income"`, selects
    `Income`, and clicks `Create & Apply`, **then** without reloading the page:
    - The modal closes and a confirmation toast appears.
    - The transaction row's inline Category dropdown immediately shows
      `"Rental Income"` selected.
    - Every other row's inline Category dropdown and the Transactions filter
      `#tx-category` dropdown immediately include `"Rental Income"`.
    - The **Cash Flow** card immediately refreshes, increasing the month's
      Income figure and listing `"Rental Income"` under **Income by category**
      (and clicking it drills down to that transaction), without listing it under
      **Spending by category**.
    - The **Manage Categories** card on the Spending tab immediately lists
      `"Rental Income"` as a custom `Income` category.
11. **Given** a signed-in user on the **Spending** tab, **when** the user clicks
    `+ New Category` in the Transactions toolbar (or uses the inline Add
    Category form in the **Manage Categories** card) to create `"Pet Care"` as
    an `Expense` category, **then** `"Pet Care"` immediately appears in the
    Transactions `#tx-category` filter dropdown, all inline row category
    dropdowns, and the **Manage Categories** table without a page reload; and
    switching to the **Budget** tab immediately shows `"Pet Care"` in the
    Budget vs Actual table (where a budget can be saved) while `"Rental Income"`
    does **not** appear in the Budget vs Actual table.
12. **Given** a signed-in user on the **Budget** tab, **when** the user clicks
    `+ New Category` and creates a new `Expense` category (e.g. `"Childcare"`),
    **then** the Budget vs Actual table refreshes immediately without reloading
    the page and displays `"Childcare"` ready for a budget amount; creating a
    category with HTML-special characters such as `"Food & <Drink>"` renders
    safely as escaped text in the Budget table, Transactions dropdowns, Cash
    Flow breakdown, and Manage Categories table.
13. **Given** a signed-in user trying to submit an empty/whitespace name or a
    duplicate name (including case-insensitive duplicates like `"income"` or
    `"rental income"`) in either the New Category modal or the Manage Categories
    Add form, **then** submission is rejected cleanly, an inline error message
    is shown next to the form without losing the typed input, and no duplicate
    category is created.
14. **Given** a signed-in user in the **Manage Categories** card on the
    **Spending** tab, **then** the 15 default categories display as read-only
    with a `Default` badge (no rename/delete buttons), while custom categories
    display editable Name and Expense/Income controls with `Save` and `Delete`
    actions:
    - Renaming a custom category (e.g. `"Rental Income"` -> `"Property Rent"`)
      and clicking `Save` updates the Manage Categories list, all Transactions
      dropdowns (including rows previously assigned to `"Rental Income"`), and
      the Cash Flow card immediately.
    - Clicking `Delete` on a category still referenced by a transaction surfaces
      the backend's `"Cannot delete: …"` error message in a toast and keeps the
      category intact.
    - Clicking `Delete` on an unused custom category (after confirming) removes
      it immediately from Manage Categories, Transactions dropdowns, and the
      Budget tab.
    - At 390 px viewport width, the Transactions toolbar, New Category modal,
      and Manage Categories card remain readable with no horizontal page
      overflow.

## API and data changes

### Database schema

None. The existing `categories`, `transactions`, `budgets`, and `category_rules`
tables in `backend/database.py` and the `_BACKUP_TABLES` list in
`backend/main.py` already store `categories(id, name, is_income)`. No migration
is required.

Define `DEFAULT_CATEGORY_NAMES: frozenset[str]` from
`backend.database.DEFAULT_CATEGORIES` (`frozenset(name for name, _ in DEFAULT_CATEGORIES)`).

### Pydantic models (`backend/main.py`)

- `CategoryIn(BaseModel)`:
  - `name: str`
  - `is_income: bool = False`
- `CategoryPatch(BaseModel)`:
  - `name: Optional[str] = None`
  - `is_income: Optional[bool] = None`
- `CategoryOut(CategoryIn)`:
  - `id: int`
  - `is_default: bool = False`

### Validation helper

`_normalize_category_name(name: str) -> str`:
1. Strip leading and trailing whitespace (`cleaned = name.strip()`).
2. If `not cleaned`: raise `HTTPException(status_code=422, detail="Category name cannot be empty")`.
3. If any character `ch` in `cleaned` has `ord(ch) < 32` or `ord(ch) == 127`:
   raise `HTTPException(status_code=422, detail="Category name cannot contain control characters")`.
4. If `len(cleaned) > 80`:
   raise `HTTPException(status_code=422, detail="Category name must be 80 characters or fewer")`.
5. Return `cleaned`.

### Endpoints (`backend/main.py`)

All four endpoints are under `/api/...` and therefore protected by the existing
`require_session` middleware (`401` when unauthenticated).

- **`GET /api/categories`** (`response_model=list[CategoryOut]`, status 200):
  - Query: `SELECT id, name, is_income FROM categories ORDER BY name COLLATE NOCASE, name`.
  - Return `CategoryOut(id=r["id"], name=r["name"], is_income=bool(r["is_income"]), is_default=r["name"] in DEFAULT_CATEGORY_NAMES)` for each row.

- **`POST /api/categories`** (`response_model=CategoryOut`, status 200):
  - Normalize `name = _normalize_category_name(category.name)` (`422` on invalid name).
  - Case-insensitive duplicate check:
    `SELECT id FROM categories WHERE LOWER(name) = LOWER(?)`. If found, raise
    `HTTPException(status_code=400, detail="Category name already exists")`.
  - Insert `(name, int(category.is_income))` inside a `try / except sqlite3.IntegrityError`
    block that also raises `400` `"Category name already exists"` if a concurrent
    write collides on the `UNIQUE` index.
  - Return the created `CategoryOut` (`is_default=False`).

- **`PATCH /api/categories/{category_id}`** (`response_model=CategoryOut`, status 200):
  - Fetch existing row by `id`; if missing, raise
    `HTTPException(status_code=404, detail="Category not found")`.
  - If `existing["name"] in DEFAULT_CATEGORY_NAMES`, raise
    `HTTPException(status_code=400, detail="Default categories cannot be modified")`.
  - Extract `updates = patch.model_dump(exclude_unset=True)`.
  - If `"name"` in `updates`:
    - If `updates["name"] is None`: raise
      `HTTPException(status_code=422, detail="Category name cannot be empty")`.
    - `new_name = _normalize_category_name(updates["name"])`.
    - Case-insensitive duplicate check excluding self:
      `SELECT id FROM categories WHERE LOWER(name) = LOWER(?) AND id != ?`.
      If found, raise `HTTPException(status_code=400, detail="Category name already exists")`.
    - Store `updates["name"] = new_name`.
  - If `"is_income"` in `updates`:
    - If `updates["is_income"] is None`: raise
      `HTTPException(status_code=422, detail="is_income cannot be null")`.
    - Store `updates["is_income"] = int(updates["is_income"])`.
  - Apply updates within the same SQLite transaction (`conn`):
    - Update `categories` (catching `sqlite3.IntegrityError` -> `400` `"Category name already exists"`).
    - If `"name"` changed (`new_name != existing["name"]`), also run
      `UPDATE transactions SET category = ? WHERE category = ?` with
      `(new_name, existing["name"])` so all assigned transactions stay linked to
      the renamed category.
  - Re-fetch and return `CategoryOut`.

- **`DELETE /api/categories/{category_id}`** (status 200, `{"status": "ok"}`):
  - Fetch existing row by `id`; if missing, raise
    `HTTPException(status_code=404, detail="Category not found")`.
  - If `existing["name"] in DEFAULT_CATEGORY_NAMES`, raise
    `HTTPException(status_code=400, detail="Default categories cannot be deleted")`.
  - Guard against orphaning transactions or wiping active budgets/rules (matching
    `delete_account`'s safety pattern):
    1. `SELECT COUNT(*) AS n FROM transactions WHERE category = ?`
       -> if `n > 0`, raise `HTTPException(status_code=400, detail=f"Cannot delete: {n} transactions reference this category")`.
    2. `SELECT COUNT(*) AS n FROM budgets WHERE category_id = ? AND ROUND(amount, 2) > 0`
       -> if `n > 0`, raise `HTTPException(status_code=400, detail=f"Cannot delete: {n} budgets reference this category")`.
    3. `SELECT COUNT(*) AS n FROM category_rules WHERE category_id = ?`
       -> if `n > 0`, raise `HTTPException(status_code=400, detail=f"Cannot delete: {n} category rules reference this category")`.
  - Execute `DELETE FROM categories WHERE id = ?` (any zero-amount budget rows
    with `ROUND(amount, 2) <= 0` are safely removed by `ON DELETE CASCADE`) and
    return `{"status": "ok"}`.

### Interaction with existing calculation endpoints

No calculation formulas need to change, and all existing endpoints already
query `categories WHERE is_income = 1` / `c.is_income = 0` dynamically per
request:
- `GET /api/cashflow` and `GET /api/cashflow/transactions`: count checking and
  savings transactions in any `is_income = 1` category (other than
  `REIMBURSEMENT_CATEGORIES`) as income under that category's name.
- `GET /api/home`: includes all custom `is_income = 1` categories in
  `cash_flow.income`, excludes them from `cash_flow.spending`, and excludes them
  from `budget.categories`.
- `GET /api/spending/baseline`: excludes all `is_income = 1` categories from
  household spending.
- `GET /api/transactions` and `GET /api/transactions/export`: classify checking
  and savings transactions in any `is_income = 1` category as `type=income`.
- `GET /api/spending/summary` and `GET/POST /api/budgets`: unchanged; custom
  expense categories appear in `by_category` when they have transactions and can
  hold budgets.

## UI changes

All changes are in `frontend/index.html`.

### 1. Shared New Category modal (`#category-modal`)

- Add an accessible modal overlay (`role="dialog"`, `aria-modal="true"`,
  `aria-labelledby="cat-modal-title"`, `hidden` by default) styled with the
  existing theme variables (`--card`, `--border`, `--text`, `--muted`, `--bad`,
  `--accent`) and responsive down to 390 px width.
- Contents:
  - Heading `#cat-modal-title` (`New Category`) and optional context subtitle
    `#cat-modal-context` (shown only when opened from a transaction row, e.g.
    `Apply to: ACME RENTAL ACH`, rendered via `textContent`).
  - Form `#cat-modal-form`:
    - Text input `#cat-modal-name` (`label: "Category name"`, `maxlength="80"`,
      `placeholder="e.g. Rental Income"`, `required`).
    - Select `#cat-modal-type` (`label: "Type"`): `<option value="expense">Expense</option>`
      and `<option value="income">Income</option>` (defaults to `expense`).
    - Inline error text `#cat-modal-error` (`role="alert"`, hidden when empty).
    - Action buttons: `Cancel` (`#cat-modal-cancel-btn`) and submit button
      `#cat-modal-submit-btn` (`Create & Apply` when opened from a transaction
      row; `Create Category` otherwise).
- Behavior:
  - `openCategoryModal({ transactionId = null, transactionDescription = '', defaultType = 'expense' })`
    clears prior input/errors, sets `defaultType`, opens the modal, and focuses
    `#cat-modal-name`.
  - Closes cleanly on `Cancel`, backdrop click, or `Escape` key.
  - On submit: trims input, validates non-empty locally (showing `"Category name cannot be empty"`
    in `#cat-modal-error`), disables submit button while in flight, and calls
    `POST /api/categories` directly via `fetch` (so 400/422 errors display
    inline in `#cat-modal-error` without closing the modal or clearing the input,
    while 401 still redirects to the login screen).
  - On 200:
    - Closes modal.
    - If `transactionId != null`, calls `PATCH /api/transactions/${transactionId}`
      with `{ category: created.name }`. (Even if the PATCH fails, still refresh
      categories so the newly created category appears in all selectors.)
    - Calls `await syncAfterCategoryChange()` and displays a success toast.

### 2. Inline transaction categorization workflow (`#transactions-card` on Spending tab)

- In `buildRowCategorySelect(txn)`:
  - Keep all existing category options (plus the transaction's stored category
    if not in `categories`).
  - Append a final `<option>` with `dataset.action = 'new-category'` and text
    `+ New category…`.
  - In the `change` handler: if `select.options[select.selectedIndex]?.dataset.action === 'new-category'`,
    immediately restore `select.value = selected` (so canceling never leaves the
    row stuck on `+ New category…`) and call
    `openCategoryModal({ transactionId: txn.id, transactionDescription: txn.description })`.
    Otherwise call `patchTransactionCategory(txn.id, select.value)` as today.
- In `#transactions-card` `.tx-toolbar .tx-actions`:
  - Add `<button type="button" class="btn secondary" id="tx-new-category-btn">+ New Category</button>`
    alongside `Clear filters` and `Export CSV`; clicking it calls
    `openCategoryModal()`.

### 3. Manage Categories card (`#manage-categories-card` on Spending tab)

- Add a card `<div class="card" id="manage-categories-card">` below
  `#transactions-card` on the **Spending** tab (matching Net Worth's
  `🛠️ Manage Accounts` pattern):
  - Heading: `<h2>🏷️ Manage Categories</h2>`.
  - Inline creation form `#add-category-form`:
    - `#new-category-name` (text input, `maxlength="80"`, placeholder `e.g. Rental Income`)
    - `#new-category-type` (`<select>`: `Expense` / `Income`)
    - `#add-category-btn` (`Add Category`)
    - `#new-category-error` (inline error message, `role="alert"`)
    - Uses the same validation & error-preservation rules as `#category-modal`
      and calls `syncAfterCategoryChange()` on success.
  - Table `#manage-categories-table` inside `.table-scroll` with columns
    `Category`, `Type`, `Actions` and `<tbody id="manage-categories-tbody">`:
    - Built-in default categories (`cat.is_default === true`): read-only name
      (`escapeHtml(cat.name)`) + `Default` pill badge, `Income` or `Expense`
      badge, and `—` in Actions.
    - Custom categories (`cat.is_default === false`): text input
      `#cat-edit-name-${cat.id}` (`value="${escapeHtml(cat.name)}"`,
      `maxlength="80"`), `<select id="cat-edit-type-${cat.id}">` (`Expense` /
      `Income`), and `Save` (`saveCategoryEdits(cat.id)`) + `Delete`
      (`deleteCategory(cat.id)`) link buttons (passing numeric `cat.id` only).
    - `saveCategoryEdits(categoryId)` validates non-empty trimmed name, sends
      `PATCH /api/categories/${categoryId}` with `{ name, is_income }`, calls
      `syncAfterCategoryChange({ renamedFrom: oldName, renamedTo: updated.name })`,
      and shows a confirmation toast.
    - `deleteCategory(categoryId)` prompts `confirm(...)`, sends
      `DELETE /api/categories/${categoryId}` (letting `apiFetch` surface any
      400 `"Cannot delete: …"` detail in a toast), and on success calls
      `syncAfterCategoryChange({ deletedName: cat.name })` and shows a toast.

### 4. Budget tab quick-add & XSS fix (`#tab-budget`)

- Add `<button type="button" class="btn secondary" id="budget-new-category-btn">+ New Category</button>`
  in the Budget vs Actual card header/controls row; clicking it opens
  `openCategoryModal({ defaultType: 'expense' })`.
- Fix existing unescaped rendering in `loadBudgetTab()`: change
  `<td>${cat.name}</td>` to `<td>${escapeHtml(cat.name)}</td>`.

### 5. Dashboard-wide refresh (`syncAfterCategoryChange`)

- `loadCategories()` fetches `GET /api/categories`, updates the global
  `categories` array, calls `renderCategoryFilterSelect()`, and calls
  `renderManageCategories()`.
- `syncAfterCategoryChange({ renamedFrom = null, renamedTo = null, deletedName = null } = {})`:
  1. Updates `#tx-category` before/after reloading `categories`: if the active
     filter equals `renamedFrom`, switches it to `renamedTo`; if it equals
     `deletedName`, clears it to `""`.
  2. Awaits `loadCategories()` (updates `categories`, `#tx-category`, and
     `#manage-categories-tbody`).
  3. Refreshes active/loaded views:
     - If `#tab-spending` is active (or `#spending-month` has a value): reloads
       `loadCashflowCard()`, `loadSpendingSummary(month)` (when `month` is set),
       and `loadTransactions()` (which re-renders every row's inline category
       `<select>`).
     - If `#tab-budget` is active: calls `loadBudgetTab()`.
     - If `#tab-home` is active: calls `loadHomeTab()`.
  4. Switching to Budget, Spending, or Home later already re-fetches using the
     updated `categories` array and server state.

## Planner's choices the owner can change

1. **All 15 `DEFAULT_CATEGORIES` are read-only (`is_default: true`) and cannot
   be renamed, type-toggled, or deleted.** `init_db()` re-seeds any missing
   `DEFAULT_CATEGORIES` row on every server startup and backup restore, and
   several defaults (`Uncategorized`, `Transfer`, `Rent/Mortgage`, `Healthcare`,
   `Income`) carry hardcoded semantics in `backend/main.py`. Keeping all 15
   protected avoids silent resurrection after restart and avoids a schema/seeding
   migration. The other choice is protecting only those 5 semantic defaults and
   adding a one-time seeding marker so the remaining 10 defaults (`Groceries`,
   `Dining`, etc.) can be renamed or deleted.
2. **Deleting a custom category is refused with 400 when transactions, positive
   budgets (`ROUND(amount, 2) > 0`), or category rules reference it (matching
   `DELETE /api/accounts/{id}`).** Zero-amount budget rows (`$0.00`) do not
   block deletion because there is no `DELETE /api/budgets` endpoint and users
   clear budgets by setting them to `0`. The other choice is automatically
   reassigning referencing transactions to `Uncategorized` and cascading away
   budgets/rules on delete.
3. **Renaming a custom category atomically updates `transactions.category` for
   all matching rows.** Because `transactions.category` stores the category name
   string (not `category_id`), updating it in the same SQLite transaction keeps
   existing transaction history, Cash Flow, and filters consistent. The other
   choice is forbidding renames once transactions use the category.
4. **Duplicate detection is case-insensitive (`LOWER(name) = LOWER(?)`) and
   returns HTTP 400 (`"Category name already exists"`), while invalid names
   (empty, control characters, >80 characters) return HTTP 422.** Keeping 400
   for duplicates preserves backwards compatibility with existing
   `POST /api/categories` callers, while 422 aligns invalid-input errors with
   the rest of the API. The other choice is returning 409 for duplicates or
   allowing case-distinct names.
5. **The New Category modal always defaults Type to `Expense`, even when opened
   from a positive transaction row.** Credit card charges are stored with
   positive `amount > 0` in this database, so auto-defaulting positive amounts
   to `Income` would mis-default credit card charges; keeping a predictable
   `Expense` default lets the user explicitly pick `Income` when creating
   categories like `Rental Income`. The other choice is defaulting to `Income`
   only when the transaction is a positive amount on a `checking` or `savings`
   account.
6. **Manage Categories lives as a card at the bottom of the Spending tab (with
   `+ New Category` entry points in the Transactions toolbar, every row's
   Category dropdown, and the Budget tab).** This mirrors Net Worth's
   `Manage Accounts` card and keeps category management next to transaction
   categorization without adding a new top-level tab. The other choice is
   putting Manage Categories inside a modal opened from a toolbar button or on
   a separate Settings/Budget card.

## Risks for the reviewer

- **SQLite `UNIQUE` is case-sensitive.** Relying only on `sqlite3.IntegrityError`
  allows `"income"` alongside `"Income"` and `"rental income"` alongside
  `"Rental Income"`. Check `SELECT id FROM categories WHERE LOWER(name) = LOWER(?)`
  (with `AND id != ?` on `PATCH`) before writing, while keeping the
  `IntegrityError` catch as a race guard.
- **Orphaning transactions on rename.** `transactions.category` is a `TEXT` name
  column, not a foreign key. A `PATCH /api/categories/{id}` that updates
  `categories.name` without running `UPDATE transactions SET category = ? WHERE category = ?`
  in the same SQLite transaction silently breaks filtering and Cash Flow for
  every transaction that had the old category name (and if the category had
  `is_income = 1`, those transactions would silently stop counting as income!).
- **Self-rename casing edge case.** Renaming `"rental income"` to
  `"Rental Income"` on the same `category_id` must NOT trip the
  case-insensitive duplicate check (`AND id != ?`) AND must still update
  `transactions.category` because SQLite `=` on `TEXT` is case-sensitive
  (`WHERE category = 'rental income'`).
- **Breaking existing tests on `POST /api/categories` or `POST /api/budgets`.**
  Existing acceptance tests assert `POST /api/categories` returns HTTP `200`
  (not `201`) and `tests/acceptance/test_014_home_overview.py` intentionally
  posts a budget on `Income` (an income category) via `POST /api/budgets` and
  expects `200` while `GET /api/home` excludes it. Do not change `POST /api/categories`
  to `201` or reject income categories in `POST /api/budgets`.
- **Silent CASCADE delete of budgets or rules, or un-deletable `$0` budgets.**
  `budgets` and `category_rules` have `ON DELETE CASCADE` on `category_id`.
  `DELETE /api/categories/{id}` must explicitly check `transactions`,
  positive `budgets` (`ROUND(amount, 2) > 0`), and `category_rules` before
  deleting—while allowing deletion when only zero-amount budget rows remain.
- **Sentinel option collision & stuck `<select>` state.** Using
  `opt.dataset.action = 'new-category'` (not matching only a magic display text)
  and resetting `select.value = selected` immediately before opening
  `#category-modal` prevents the row dropdown from getting stuck on
  `+ New category…` if the user cancels or hits Escape.
- **XSS with special characters in category names.** `loadBudgetTab()` currently
  interpolates `${cat.name}` raw into `innerHTML`. Ensure `escapeHtml(...)` or
  `textContent` is used across `loadBudgetTab()`, `renderManageCategories()`,
  `#category-modal` context, and toasts, and pass only numeric `cat.id` into
  inline `onclick` handlers.
- **Stale filter value after rename or delete.** If `#tx-category` is filtering
  by a custom category that gets renamed or deleted in Manage Categories,
  update or clear `#tx-category` before calling `loadTransactions()` so the
  Transactions table does not show a false empty state.
