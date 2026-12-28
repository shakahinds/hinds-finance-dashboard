# 026: Category rules editor

Issue: #26 · Status: Draft · Planner model: Google / google-vertex/gemini-4-neon (high)

## Goal

The household can view, search, add, edit, and delete auto-categorization
keyword rules directly from the Spending tab, run those rules across
uncategorized transactions in one click, and retroactively apply any manual
category change to similar transactions (with an auto-suggested, editable
merchant keyword, live match preview, overwrite-safety guardrails, and optional
one-click rule saving). Auto-categorization now prefers the longest,
most-specific matching keyword automatically so rules like `amazon prime` beat
`amazon` without manual ordering.

## Non-goals

- No new top-level navigation tab; the Category Rules editor lives inside the
  existing **Spending** tab as a modal accessible from the Transactions card.
- No manual drag-and-drop rule priority or explicit integer priority column;
  specificity order (`LENGTH(keyword) DESC, id ASC`) handles precedence
  automatically.
- No regex matching, amount/account conditions, or multi-keyword boolean rules;
  rules remain case-insensitive literal substring matches on transaction
  `description`.
- No database schema changes, new tables, or migrations in `backend/database.py`
  (in particular, no `UNIQUE` index migration on `category_rules`, which could
  fail on legacy live databases); case-insensitive uniqueness is enforced in
  the API layer.
- No changes to `scripts/seed_demo_db.py`, `scripts/seed_category_rules.py`,
  `GET /api/home`, `GET /api/cashflow`, `GET /api/spending/summary`, or the
  existing response shape of `PATCH /api/transactions/{id}`.
- No automatic re-categorization of already-categorized transactions when a
  rule is added, edited, deleted, or when "Run rules on uncategorized" runs.
- No changes to other tabs (Home, Budget, Net Worth, Investments, Rental,
  Retirement, Backup).

## Acceptance criteria

Terms used below:

- **Uncategorized** means a transaction whose stored `category` is `NULL`,
  `""` (empty string), or `"Uncategorized"`. Its **effective category** is
  `"Uncategorized"`; any other non-empty string is its own effective category.
- `L` is the most recent complete calendar month before the server's local date
  (`date.today()`), as `YYYY-MM` (the default month shown on the Spending tab
  for the seeded demo household).

"API and data changes" specifies the exact endpoints, status codes, keyword
stripping rules, overwrite-safety semantics, and response fields. "Test setup"
gives fixture guidance for Stage 3.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an empty database, **when** a signed-in client requests
   `GET /api/category-rules`, **then** the response is 200 and `[]`. **When**
   it posts to `POST /api/category-rules/run`, **then** the response is 200
   with `{"checked": 0, "updated": 0, "remaining_uncategorized": 0, "updates_by_category": []}`.
   **When** the session cookie is cleared, **then** `GET /api/category-rules`,
   `POST /api/category-rules`, `PATCH /api/category-rules/1`,
   `DELETE /api/category-rules/1`, `POST /api/category-rules/run`,
   `GET /api/transactions/similar?keyword=test`, and
   `POST /api/transactions/apply-similar` all return 401.
2. **Given** the default seeded categories, **when** a client creates rules via
   `POST /api/category-rules` for `"  starbucks  "` (`Dining`), `"50% off"`
   (`Shopping`), `"club_cafe"` (`Dining`), and `"Trader Joe's"` (`Groceries`),
   **then** each returns 200 with trimmed `keyword`, `category_id`, and
   `category_name`. **When** it requests `GET /api/category-rules`, **then**
   all 4 rules are returned ordered case-insensitively alphabetically
   (`50% off`, `club_cafe`, `starbucks`, `Trader Joe's`). **When** filtered by
   `q=STAR`, **then** only `starbucks` is returned; with `q=%`, only `50% off`;
   with `q=_`, only `club_cafe` (SQL wildcards matched literally); with
   `q=   ` (whitespace only), all 4 are returned; with `category_id=<Dining>`,
   only `club_cafe` and `starbucks`; with `q=club&category_id=<Dining>`, only
   `club_cafe`. **When** `PATCH /api/category-rules/{id}` updates `"starbucks"`
   to `{"keyword": "  Starbucks  "}` (case change on the same rule), **then**
   it returns 200 with `"Starbucks"` without self-conflict; updating
   `{"category_id": <Groceries>}` only updates the category and returns the new
   `category_name`; updating both fields updates both. **When**
   `DELETE /api/category-rules/{id}` deletes a rule, **then** it returns 200
   `{"status": "ok"}`, the rule disappears from `GET /api/category-rules`,
   existing transactions keep their stored categories, and subsequent `PATCH`
   or `DELETE` on that ID returns 404.
3. **Given** an existing rule `"starbucks"` (`Dining`) and `"amazon"`
   (`Shopping`), **when** `POST /api/category-rules` is called with:
   - `keyword: ""` or `keyword: "   "` or a 201-character keyword -> returns
     422;
   - a non-existent `category_id` -> returns 404;
   - `keyword: "STARBUCKS"` or `keyword: "  Starbucks  "` -> returns 409
     Conflict without inserting a second rule.
   **When** `PATCH /api/category-rules/{starbucks_id}` is called with:
   - `{}` (neither `keyword` nor `category_id` provided), `{"keyword": "   "}`,
     or a 201-character `keyword` -> returns 422;
   - a non-existent `category_id` -> returns 404;
   - `{"keyword": "AMAZON"}` (case-insensitive collision with another rule) ->
     returns 409 Conflict and leaves the `"starbucks"` rule unchanged.
   **When** `PATCH` or `DELETE` is called for a non-existent rule ID -> returns
   404.
4. **Given** a `Checking` account, rule `"amazon"` (`Shopping`) created first,
   and rule `"amazon prime"` (`Subscriptions`) created second, **when**
   transactions are created via `POST /api/transactions` with `category`
   omitted for `"AMAZON PRIME VIDEO 03/14"` and `"AMAZON MKTPL ORDER"`,
   **then** `"AMAZON PRIME VIDEO 03/14"` receives `"Subscriptions"` (longer
   keyword wins regardless of insertion order) and `"AMAZON MKTPL ORDER"`
   receives `"Shopping"`. **Given** two equal-length rules `"coffee"` (`Dining`)
   created before `"bakery"` (`Groceries`), **when** `"COFFEE BAKERY"` is
   created with `category` omitted, **then** it receives `"Dining"` (`id ASC`
   tie-breaker). **When** a CSV without a category column containing
   `"AMAZON PRIME RENEWAL"` and `"AMAZON BOOKS"` is imported via
   `POST /api/import/csv`, **then** the imported rows receive `"Subscriptions"`
   and `"Shopping"` respectively.
5. **Given** rules `"amazon"` (`Shopping`), `"amazon prime"` (`Subscriptions`),
   `"starbucks"` (`Dining`), and `"ignoreme"` (`Uncategorized`), plus six
   transactions:
   - `"AMAZON PRIME VIDEO"` with category `"Uncategorized"`,
   - `"AMAZON BOOKS"` with category `null` (omitted before rule existed),
   - `"STARBUCKS #12"` with category `""` (set via `PATCH`),
   - `"AMAZON PRIME GIFT"` already categorized `"Entertainment"`,
   - `"IGNOREME CHARGE"` with category `"Uncategorized"`,
   - `"MYSTERY SHOP"` with category `"Uncategorized"`,
   **when** `POST /api/category-rules/run` is called, **then** the response is
   200 with `checked: 5`, `updated: 3`, `remaining_uncategorized: 2`, and
   `updates_by_category` listing `Dining` (1), `Shopping` (1), and
   `Subscriptions` (1); the three matched uncategorized rows become
   `"Subscriptions"`, `"Shopping"`, and `"Dining"`; `"AMAZON PRIME GIFT"` stays
   `"Entertainment"`; `"IGNOREME CHARGE"` and `"MYSTERY SHOP"` stay
   uncategorized. **When** `POST /api/category-rules/run` is called again
   immediately, **then** it returns `checked: 2`, `updated: 0`,
   `remaining_uncategorized: 2`, `updates_by_category: []`.
6. **Given** transactions with noisy descriptions across accounts:
   - `"STARBUCKS STORE #12345 03/14/2026"` -> `suggested_keyword` is
     `"STARBUCKS"`,
   - `"TRADER JOE'S #142 03/14"` -> `"TRADER JOE'S"`,
   - `"TARGET T-1234 CARD ENDING 5678"` -> `"TARGET"`,
   - `"SQ *BLUE BOTTLE COFFEE 2026-03-10"` -> `"BLUE BOTTLE COFFEE"`,
   - `"AUDIBLE*Q33TP3UK3"` -> `"AUDIBLE"`,
   - `"NETFLIX.COM CARD XXXX9876"` -> `"NETFLIX.COM"`,
   - `"POS DEBIT WHOLEFDS MKT 10234 03-14"` -> `"WHOLEFDS MKT"`,
   - `"FRESH MARKET"` -> `"FRESH MARKET"`,
   - `"GAS N GO"` -> `"GAS N GO"`,
   - `"7-ELEVEN #4021 03/15"` -> `"7-ELEVEN"`,
   - `"#12345 03/14"` -> `"#12345 03/14"` (non-empty fallback),
   **when** `GET /api/transactions/similar` is requested with
   `transaction_id=<id>`, **then** each returns 200 with the expected
   `suggested_keyword` and `keyword == suggested_keyword`, excluding
   `transaction_id` itself from `matching_count` and `samples`. **When** an
   explicit `keyword` is provided (including literal `%` and `_` tests),
   **then** matching uses that keyword case-insensitively and literally,
   excludes transactions already in target `category`, caps `samples` to
   `sample_limit` (default 5) ordered by `date DESC, id DESC`, and returns
   accurate `matching_count`, `safe_count`, and `other_category_count`.
   **When** `transaction_id` does not exist -> returns 404; when `keyword` is
   whitespace-only or both `transaction_id` and `keyword` are omitted ->
   returns 422.
7. **Given** six `"STARBUCKS ..."` transactions and one `"FRESH MARKET"`
   transaction:
   - #1 `"STARBUCKS #01"` (source transaction, already patched to `"Dining"`),
   - #2 `"STARBUCKS #02"` (`"Uncategorized"`),
   - #3 `"STARBUCKS #03"` (`null`),
   - #4 `"STARBUCKS #04"` (`""`),
   - #5 `"STARBUCKS #05"` (`"Shopping"`, same as `previous_category`),
   - #6 `"STARBUCKS #06"` (`"Dining"`, already target category),
   - #7 `"STARBUCKS #07"` (`"Travel"`, a different existing category),
   - #8 `"FRESH MARKET"` (`"Uncategorized"`),
   **when** `GET /api/transactions/similar` is requested with
   `transaction_id=#1&category=Dining&previous_category=Shopping`, **then**
   `safe_count` is 4 (#2–#5), `other_category_count` is 1 (#7),
   `matching_count` is 4 (with `overwrite_other_categories=false`), and
   `matching_count` becomes 5 when `overwrite_other_categories=true`. **When**
   `POST /api/transactions/apply-similar` is called with
   `keyword="STARBUCKS"`, `category="Dining"`, `exclude_transaction_id=#1`,
   `previous_category="Shopping"`, `overwrite_other_categories=false`,
   `save_rule=false`, **then** it returns 200 with `updated: 4`,
   `skipped_other_category: 1`, `rule_status: null`, `rule: null`; #2–#5 become
   `"Dining"`, #7 stays `"Travel"`, and #8 stays `"Uncategorized"`. **When**
   called again with `overwrite_other_categories=true`, **then** it returns
   `updated: 1`, `skipped_other_category: 0`, and #7 becomes `"Dining"`.
   **When** called with blank/overlong `keyword` -> 422; unknown `category` ->
   404.
8. **Given** `POST /api/transactions/apply-similar` called with
   `save_rule: true`, **when** no rule exists for `"STARBUCKS"` (even when
   `updated == 0`), **then** the response is 200 with `rule_status: "created"`
   and `rule` containing the new rule (`Dining`), and `GET /api/category-rules`
   lists it. **When** called again for `"starbucks"` (different case) with
   `category: "Dining"`, **then** `rule_status` is `"unchanged"` and rule count
   stays 1. **When** called again for `"Starbucks"` with `category: "Groceries"`,
   **then** `rule_status` is `"updated"`, `rule.category_name` is `"Groceries"`,
   and `GET /api/category-rules` still has exactly 1 rule for that keyword.

### UI (stage 6 verifies these on the demo database)

9. **Given** the demo database in a browser, **when** the user signs in and
   opens the **Spending** tab, **then** no new top-level navigation tab exists
   and the Transactions card toolbar shows a `Category Rules` button beside
   `Clear filters` and `Export CSV`. **When** the user clicks `Category Rules`,
   **then** the Category Rules modal opens showing the longest-keyword-first
   matching note and the empty-state message (`No category rules yet...`), and
   closes cleanly via its `✕` button, backdrop click, or `Escape` key.
10. **Given** the Category Rules modal is open on the demo database, **when**
    the user adds `fresh` (`Groceries`), `fresh market` (`Dining`), and
    `corner bistro` (`Dining`), **then** all 3 appear in alphabetical order and
    the rule counter shows `3 rules`. **When** they try to add `FRESH`
    (`Shopping`), **then** an inline error message explains the keyword already
    exists and the count remains `3 rules`. **When** they type `fresh` in the
    rule search box, **then** 2 rules remain (`2 of 3 rules`); selecting
    `Dining` in the category filter narrows to `fresh market` (`1 of 3 rules`).
11. **Given** those 3 rules in the Category Rules modal, **when** the user
    clicks `Edit` on `fresh market`, changes its category to `Groceries`, and
    clicks `Save`, **then** the row returns to view mode showing `Groceries`
    and persists after closing and reopening the modal (and attempting to
    rename a rule to `CORNER BISTRO` shows an inline conflict error while
    keeping edit mode open). **When** they click `Delete` on `fresh`, **then**
    the row disappears immediately, the count updates to `2 rules`, and
    existing `FRESH MARKET` transactions remain `Groceries`.
12. **Given** saved rules `fresh market` (`Groceries`) and `corner bistro`
    (`Dining`) and three uncategorized transactions (one `FRESH MARKET`, one
    `CORNER BISTRO`, and one unmatched `UNKNOWN CAFE`), **when** the user opens
    the Category Rules modal and clicks `Run rules on uncategorized`, **then**
    the modal displays a summary banner reporting 2 of 3 uncategorized
    transactions categorized and 1 still uncategorized, and the Spending tab's
    Transactions table and Cash Flow card behind the modal update immediately.
13. **Given** the demo database on the Spending tab for month `L`, **when** the
    user changes `STREAMFLIX`'s category dropdown from `Subscriptions` to
    `Entertainment`, **then** an inline prompt banner appears directly above
    the Transactions table showing pre-filled editable keyword `STREAMFLIX`, a
    preview of `11` matching transactions with sample descriptions, an
    `Apply to 11 similar transactions` button, a `Save as keyword rule`
    checkbox, and a `Dismiss` button. **When** the user checks `Save as keyword
    rule` and clicks `Apply to 11 similar transactions`, **then** the prompt
    closes, a confirmation toast appears, all 12 `STREAMFLIX` rows across the
    demo year become `Entertainment`, `STREAMFLIX` → `Entertainment` appears in
    the Category Rules modal, and the Cash Flow card and Transactions table
    refresh.
14. **Given** two transactions with noisy merchant descriptions
    (`STARBUCKS STORE #4521 CARD ENDING 9876 03/14/2026` and
    `STARBUCKS COFFEE #0912`), **when** the user changes the first row's
    category to `Dining`, **then** the inline prompt pre-fills `STARBUCKS` (not
    the noisy store/card/date suffix) and previews `1` matching transaction
    (`STARBUCKS COFFEE #0912`). **When** the user edits the keyword input to a
    non-matching term or clears it, **then** the preview updates live to `0`
    matching transactions and disables the Apply button while `Save as keyword
    rule` is unchecked.
15. **Given** `CORNER BISTRO` transactions across the demo year where one is
    set to `Entertainment`, one is `Uncategorized`, and 10 are `Dining`,
    **when** the user changes one `Dining` `CORNER BISTRO` row to `Shopping`,
    **then** the inline prompt previews `10` matching transactions (the 9 other
    `Dining` rows + 1 `Uncategorized` row) and shows an unchecked opt-in
    checkbox `Also overwrite 1 transaction with a different category`. **When**
    the user checks that box, **then** the button updates to `Apply to 11
    similar transactions`; unchecking returns it to `Apply to 10 similar
    transactions`, and clicking Apply with it unchecked leaves the
    `Entertainment` row unchanged.
16. **Given** the demo database in a 390 px wide window, **when** the Spending
    tab, the inline Apply-to-Similar prompt, and the Category Rules modal are
    open in turn, **then** every form, toolbar, and table wraps or scrolls
    inside its own container without causing page-level horizontal scroll, and
    existing Transactions search/filter/export controls continue working with
    zero browser console errors.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a
  fresh temporary database with the 15 default categories already seeded
  (`Income`, `Groceries`, `Dining`, `Utilities`, `Rent/Mortgage`,
  `Transportation`, `Insurance`, `Entertainment`, `Healthcare`,
  `Subscriptions`, `Shopping`, `Travel`, `Transfer`, `Fees/Interest`,
  `Uncategorized`). Go through `client` for every test; do not import from
  `backend.main` at module level.
- For the 401 checks in criterion 1, call `client.cookies.clear()` and send
  each request; expect 401 on all seven endpoints.
- Look up category IDs via `GET /api/categories` (`[{"id": ..., "name": ..., "is_income": ...}]`).
- Create accounts via `POST /api/accounts` (`{"name": "Checking", "type": "checking"}`).
- Create transactions via `POST /api/transactions` (`{"account_id": id, "date": "YYYY-MM-DD", "description": "...", "amount": -10.0, "category": "..."}`; omit `category` to trigger `auto_categorize()` or store `null` when no rule matches). To set an empty-string category `""`, call `PATCH /api/transactions/{id}` with `{"category": ""}`.
- For CSV import in criterion 4, call `POST /api/import/csv?account_id=<id>&date_column=date&description_column=description&amount_column=amount` with `files={"file": ("tx.csv", b"date,description,amount\n2026-03-01,AMAZON PRIME RENEWAL,-14.99\n2026-03-02,AMAZON BOOKS,-25.00\n", "text/csv")}`.
- On `origin/main` before Stage 4: `PATCH /api/category-rules/{id}` and
  `DELETE /api/category-rules/{id}` return 405; `POST /api/category-rules/run`,
  `GET /api/transactions/similar`, and `POST /api/transactions/apply-similar`
  return 404; `POST /api/category-rules` allows duplicate and blank keywords;
  and `auto_categorize` uses insertion order instead of longest-keyword-first.
  Assert status codes and JSON fields directly so tests fail on assertions.

## API and data changes

### Schema and data

None. No new tables, columns, or migrations in `backend/database.py`.
Case-insensitive keyword uniqueness is enforced in the API layer so an existing
live database with legacy rows can never fail to boot on `init_db()`.

### Specificity matching in `auto_categorize()`

Update `auto_categorize(conn, description)` in `backend/main.py` so rules load
in specificity order:

```sql
SELECT cr.keyword AS keyword, c.name AS category_name
FROM category_rules cr
JOIN categories c ON c.id = cr.category_id
ORDER BY LENGTH(cr.keyword) DESC, cr.id ASC
```

Match `kw = rule["keyword"].strip().lower()`; skip any empty `kw` so a legacy
blank row can never act as a catch-all; return `rule["category_name"]` for the
first rule with `kw in desc_lower`, or `None` if no rule matches.

**Existing unit test update (Stage 4):** `tests/test_auto_categorize.py`
currently contains `test_auto_categorize_first_rule_wins`, which asserts the
old insertion-order behavior using `"audible"` (7 chars) before `"amzn.com"`
(8 chars). Update `tests/test_auto_categorize.py` to verify longest-keyword-first
precedence (e.g. `"amazon"` inserted before `"amazon prime"`, where
`"amazon prime"` wins on `"AMAZON PRIME VIDEO"`) plus `id ASC` tie-breaking on
equal-length keywords.

### Category rule endpoints

**Route registration order:** Register `POST /api/category-rules/run` **before**
any `/api/category-rules/{rule_id}` route so FastAPI never attempts to parse
`"run"` as an integer `rule_id`.

Shared response model `CategoryRuleOut`:

```json
{
  "id": 1,
  "keyword": "amazon prime",
  "category_id": 10,
  "category_name": "Subscriptions"
}
```

`category_name: Optional[str] = None` is populated via
`JOIN categories c ON c.id = cr.category_id`.

Shared keyword validation helper (used by `POST` and `PATCH`):

1. `cleaned = keyword.strip()`.
2. If `not cleaned`: raise `422` (`"keyword must not be blank"`).
3. If `len(cleaned) > 200`: raise `422` (`"keyword must be 200 characters or fewer"`).
4. Duplicate check: `SELECT id FROM category_rules WHERE LOWER(TRIM(keyword)) = LOWER(?)`
   (adding `AND id != ?` on `PATCH`). If a row exists, raise **`409 Conflict`**
   with detail `f"A category rule for keyword '{cleaned}' already exists"`.

#### `GET /api/category-rules` (updated)

- Optional query parameters:
  - `q: Optional[str] = Query(None)` — trimmed; whitespace-only ignored; literal
    case-insensitive substring filter on `cr.keyword` (`\` / `%` / `_` escaped
    or Python `.lower()` substring check).
  - `category_id: Optional[int] = Query(None)` — exact match on `cr.category_id`
    (non-existent ID returns 200 `[]`).
- Ordering: `ORDER BY LOWER(cr.keyword) ASC, cr.id ASC`.
- Returns `list[CategoryRuleOut]` (200).

#### `POST /api/category-rules` (updated)

- Body (`CategoryRuleIn`): `{"keyword": str, "category_id": int}`.
- Validates keyword (422 if blank or >200 chars), checks `category_id` exists
  in `categories` (404 `"category_id not found"`), checks case-insensitive
  uniqueness (409 Conflict), inserts trimmed `keyword`, returns
  `CategoryRuleOut` (200).

#### `PATCH /api/category-rules/{rule_id}` (new)

- Body (`CategoryRulePatch`):
  `{"keyword": Optional[str] = None, "category_id": Optional[int] = None}`.
- Returns 404 (`"Category rule not found"`) if `rule_id` does not exist.
- Returns 422 (`"Provide keyword and/or category_id to update"`) if both fields
  are `None`.
- If `keyword is not None`: validates trimmed keyword (422) and uniqueness
  excluding `id = rule_id` (409).
- If `category_id is not None`: verifies `categories.id` exists (404
  `"category_id not found"`).
- Updates the provided column(s) and returns the updated `CategoryRuleOut` (200).

#### `DELETE /api/category-rules/{rule_id}` (new)

- Returns 404 (`"Category rule not found"`) if `rule_id` does not exist.
- Deletes the row and returns `{"status": "ok"}` (200). Does not modify any
  transactions.

#### `POST /api/category-rules/run` (new)

- No request body required.
- Loads all category rules once in specificity order
  (`ORDER BY LENGTH(cr.keyword) DESC, cr.id ASC`), filtering out any rule with
  blank `keyword.strip()` or `category_name == "Uncategorized"`.
- Queries all uncategorized transactions:
  `SELECT id, description FROM transactions WHERE category IS NULL OR category = '' OR category = 'Uncategorized'`.
- For each uncategorized transaction, finds the first rule where
  `kw_lower in description.lower()` (identical semantics to `auto_categorize`).
- Updates matched rows' `category` inside the request's single SQLite
  transaction (`executemany` or parameterized `UPDATE`).
- Returns `200 OK`:

```json
{
  "checked": 5,
  "updated": 3,
  "remaining_uncategorized": 2,
  "updates_by_category": [
    {"category": "Dining", "count": 1},
    {"category": "Shopping", "count": 1},
    {"category": "Subscriptions", "count": 1}
  ]
}
```

`updates_by_category` is sorted by `(-count, category)` and is `[]` when
`updated == 0`.

### Auto-suggested merchant keyword helper (`suggest_merchant_keyword`)

Pure backend helper `suggest_merchant_keyword(description: str) -> str`
transforms a raw bank/card statement description into a clean merchant keyword
in these ordered steps:

1. Collapse whitespace to single spaces and strip leading/trailing whitespace.
   Keep a copy as `fallback`.
2. **Strip leading bank / processor prefixes** (case-insensitive, anchored at
   start of string, repeated once if a bank prefix wraps a processor prefix):
   - Bank entry prefixes: `POS DEBIT`, `POS PURCHASE`, `DEBIT CARD PURCHASE`,
     `CHECKCARD`, `ACH DEBIT`, `ACH CREDIT`, `RECURRING PAYMENT`,
     `ONLINE PAYMENT`, `PURCHASE AUTHORIZED ON \d{1,2}/\d{1,2}` (followed by
     whitespace).
   - Processor `*` prefixes: `(?:SQ|TST|SP|PP|PAYPAL|CKE|DD|IN)\s*\*\s*`.
3. **Strip card / account suffixes** (case-insensitive):
   - `\b(?:CARD\s+)?ENDING(?:\s+IN)?\s+#?\d+\b` (e.g. `CARD ENDING 5678`,
     `CARD ENDING IN 1234`, `ENDING IN 4321`)
   - `\b(?:CARD|CRD)\s*(?:#|X{2,}|\*{2,})?\s*\d{4}\b` (e.g. `CARD 1234`,
     `CARD #1234`, `CARD XXXX9876`, `CRD 5678`, `CARD ****5678`)
   - `(?<!\w)(?:X{2,}|\*{2,})\d{4}\b` (e.g. `XXXX9876`, `****5678`)
4. **Strip date tokens**:
   - ISO dates: `\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b` (e.g. `2026-03-10`)
   - Full US dates: `\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b` (e.g. `03/14/2026`, `3/14/26`)
   - Short month/day dates: `\b(?:0?[1-9]|1[0-2])[-/](?:0?[1-9]|[12]\d|3[01])\b`
     (e.g. `03/14`, `03-14`)
5. **Strip merchant reference codes after `*`**:
   - `(?<=\w)\*[A-Za-z0-9-]+` (e.g. `AUDIBLE*Q33TP3UK3` -> `AUDIBLE`,
     `MKTPL*VS2J28R93` -> `MKTPL`).
6. **Strip store numbers and long numeric IDs** (case-insensitive):
   - Named store tokens:
     `\b(?:STORE|STR|UNIT|LOC|BRANCH|STE|NO\.?)\s*#?\s*\d+\b` (e.g.
     `STORE #12345`, `Store 22258`)
   - Hash store codes containing a digit: `(?<!\w)#\s*(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]+`
     (e.g. `#142`, `#4021`, `#T123`)
   - Letter-hyphen numeric store codes: `\b[A-Za-z]-\d{3,}\b` (e.g. `T-1234` in
     `TARGET T-1234`; does **not** strip `7-ELEVEN`)
   - Parenthesized numeric codes: `\(\s*\d+\s*\)` (e.g. `(4380)`)
   - Standalone numbers with 3+ digits: `\b\d{3,}\b` (e.g. `10234`,
     `57442198301`)
7. Collapse runs of whitespace to single spaces, strip leading/trailing
   whitespace and leading/trailing stray separators (`-`, `*`, `#`, `/`, `,`,
   `.`, `:`).
8. If the result is empty, return `fallback`.

### Similar transactions preview & retroactive apply endpoints

**Route registration order:** Register `GET /api/transactions/similar` and
`POST /api/transactions/apply-similar` **before** `/api/transactions/{transaction_id}`
routes (right alongside `GET /api/transactions/export`).

Shared matching helper `_find_similar_transactions(conn, keyword, target_category, previous_category, exclude_transaction_id, overwrite_other_categories)`:

- `kw_lower = keyword.strip().lower()`.
- `eff_target = target_category.strip() if target_category and target_category.strip() else None`.
- `eff_prev = previous_category.strip() if previous_category and previous_category.strip() else "Uncategorized"`.
- Queries transactions joined with `accounts` ordered by `t.date DESC, t.id DESC`:
  - Matches rows where `kw_lower in (t.description or "").lower()` (exact
    literal substring matching, identical to `auto_categorize()`, so `%`, `_`,
    `\`, and Unicode characters never behave as wildcards).
  - Excludes `t.id == exclude_transaction_id` when provided.
  - Let `eff_cat = (t.category or "").strip() or "Uncategorized"`.
  - When `eff_target is not None` and `eff_cat == eff_target`: skip (already in
    the target category; applying would be a no-op).
  - Partition remaining matches:
    - **Safe**: `eff_cat == "Uncategorized" or eff_cat == eff_prev`.
    - **Other category**: all other remaining matches.
  - **Eligible**: `safe + other` if `overwrite_other_categories` else `safe`.

#### `GET /api/transactions/similar` (new)

- Query parameters:
  - `transaction_id: Optional[int] = Query(None)` — source transaction ID (404
    `"Transaction not found"` if provided and missing).
  - `keyword: Optional[str] = Query(None)` — explicit keyword override; if
    provided and blank after strip -> 422 (`"keyword must not be blank"`). If
    both `keyword` and `transaction_id` are `None` -> 422
    (`"Provide transaction_id or keyword"`).
  - `category: Optional[str] = Query(None)` — target category (rows already in
    this effective category are excluded).
  - `previous_category: Optional[str] = Query(None)` — source transaction's
    prior category (blank/`None` treated as `"Uncategorized"`).
  - `overwrite_other_categories: bool = Query(False)`.
  - `sample_limit: int = Query(5, ge=1, le=20)`.
- `suggested_keyword` is `suggest_merchant_keyword(txn["description"])` when
  `transaction_id` is given, else trimmed `keyword`. Active `keyword` is
  trimmed `keyword` if provided, else `suggested_keyword`.
- Response (`200 OK`):

```json
{
  "suggested_keyword": "STARBUCKS",
  "keyword": "STARBUCKS",
  "matching_count": 4,
  "safe_count": 4,
  "other_category_count": 1,
  "samples": [
    {
      "id": 18,
      "date": "2026-03-10",
      "description": "STARBUCKS #02",
      "amount": 6.75,
      "account_name": "Demo Credit Card",
      "category": "Uncategorized"
    }
  ]
}
```

#### `POST /api/transactions/apply-similar` (new)

- Request body (`ApplySimilarIn`):
  - `keyword: str` — trimmed; blank or >200 chars -> 422.
  - `category: str` — trimmed; blank -> 422; must exist in `categories.name`
    -> 404 (`"Category not found"`).
  - `exclude_transaction_id: Optional[int] = None`.
  - `previous_category: Optional[str] = None`.
  - `overwrite_other_categories: bool = False`.
  - `save_rule: bool = False`.
- Runs `_find_similar_transactions(...)` with `target_category=category` and
  updates every eligible row's `category` to the matched canonical category
  name inside a single SQLite transaction.
- When `save_rule` is `True`, upserts in `category_rules` by
  `LOWER(TRIM(keyword)) = LOWER(?)`:
  - No match -> `INSERT` new rule, `rule_status = "created"`.
  - Match with same `category_id` -> no-op, `rule_status = "unchanged"`.
  - Match with different `category_id` -> `UPDATE category_rules SET category_id = ? WHERE id = ?`,
    `rule_status = "updated"`.
- Response (`200 OK`):

```json
{
  "keyword": "STARBUCKS",
  "category": "Dining",
  "updated": 4,
  "skipped_other_category": 1,
  "rule_status": "created",
  "rule": {
    "id": 7,
    "keyword": "STARBUCKS",
    "category_id": 3,
    "category_name": "Dining"
  }
}
```

When `save_rule` is `False`, `rule_status` is `null` and `rule` is `null`.
When `overwrite_other_categories` is `True`, `skipped_other_category` is `0`.

## UI changes

All UI changes live in `frontend/index.html` inside the **Spending** tab's
**Transactions** card (`#transactions-card`) and a dedicated modal overlay. No
new top-level navigation tab is added.

### 1. Spending tab entry point

- In `#transactions-card` → `.tx-toolbar` → `.tx-actions`, add a
  **`Category Rules`** button (`id="tx-rules-btn"`, `class="btn secondary"`)
  beside `Clear filters` and `Export CSV`.

### 2. Category Rules modal (`#category-rules-modal`)

- Fixed full-viewport dimmed overlay (`z-index: 90`, below `#pin-overlay`'s
  `z-index: 100`) with `role="dialog"`, `aria-modal="true"`,
  `aria-labelledby="rules-modal-title"`, and centered card (max-width `760px`,
  `width: 94%`, `max-height: 85vh`, scrollable body).
- Closes on header `✕` button (`#rules-close-btn`), clicking the backdrop
  outside the modal box, or pressing `Escape`.
- **Header**: title `🏷️ Category Rules` and one-line note:
  `Case-insensitive substring match; longer, more specific keywords always win first (e.g. "amazon prime" beats "amazon").`
- **Add rule form**:
  - Keyword `<input type="text" id="rule-add-keyword" placeholder="Keyword, e.g. starbucks or amazon prime">`
  - Category `<select id="rule-add-category">` populated from `categories`
  - `Add rule` submit button (`#rule-add-btn`)
  - Inline error line (`#rule-form-error`, cleared on input/success) displaying
    API errors such as 409 duplicate-keyword conflict or 422 blank keyword.
- **Filter & run toolbar**:
  - Search input (`#rules-search`, placeholder `Filter rules by keyword…`)
  - Category filter `<select id="rules-filter-category">` (`All categories` +
    every category)
  - Rule count text (`#rules-count`: `{N} rule(s)` or `{shown} of {total} rules`
    when filtered)
  - **`Run rules on uncategorized`** button (`#rules-run-btn`): disables while
    in flight, calls `POST /api/category-rules/run`, renders an inline result
    banner (`#rules-run-result`) with checked/updated/remaining counts and
    per-category breakdown, shows a toast, and calls `loadCashflowCard()` and
    `loadTransactions()` whenever `updated > 0`.
- **Rules table** (inside scrollable container):
  - Columns: `Keyword`, `Category`, `Actions`.
  - Default view mode: escaped keyword text, category name, `Edit` and `Delete`
    buttons.
  - Inline edit mode (one row editable at a time): keyword `<input type="text">`,
    category `<select>`, `Save` (`PATCH /api/category-rules/{id}`) and `Cancel`
    buttons; validation/conflict errors show inline and keep edit mode open.
  - `Delete` button calls `DELETE /api/category-rules/{id}`, removes the row,
    updates the count, and shows a toast.
  - Empty states:
    - 0 total rules: `No category rules yet. Add a keyword rule above or save one when categorizing a transaction.`
    - 0 filtered matches: `No rules match the current filter.`
    - Fetch error: `Could not load category rules.` with a `Retry` button,
      clearing stale rows.

### 3. Inline "Apply to Similar Transactions" prompt (`#tx-similar-banner`)

- Placed inside `#transactions-card` **directly below `.tx-toolbar` and above
  `.table-scroll`** (hidden by default via `hidden` attribute) so it remains
  visible even when `loadTransactions()` refreshes or filters out the edited
  row (e.g. while working through `Category = Uncategorized`).
- Triggered whenever `patchTransactionCategory()` succeeds and
  `newCategory !== previousCategory`:
  - `buildRowCategorySelect(txn)` passes `(txn.id, select.value, selected, txn.description)`
    so `previousCategory` is captured accurately before the `PATCH`.
  - Calls `GET /api/transactions/similar` with `transaction_id`, `category`
    (the new category), `previous_category`, and `overwrite_other_categories=false`.
  - Uses a monotonic load counter (matching `transactionsLoad`) so stale preview
    responses never overwrite newer edits.
- **Contents of `#tx-similar-banner`**:
  - Header line: `Apply "{newCategory}" to similar transactions?` + `Dismiss`
    (`✕`) button.
  - Editable keyword input (`#tx-similar-keyword`) pre-filled with
    `suggested_keyword`; typing debounces (~200 ms) and re-fetches
    `GET /api/transactions/similar` (if cleared to empty, skips fetch, shows
    `Enter a keyword to match transactions.`, and disables Apply unless
    `Save as keyword rule` cannot run with blank keyword — both disabled when
    blank).
  - Live preview area (`#tx-similar-preview`):
    - Shows match count summary and up to 5 sample matching descriptions (with
      date, description, and current category badge) or `No other matching
      transactions found.` when `matching_count === 0`.
  - Overwrite safety opt-in checkbox (`#tx-similar-overwrite`, hidden when
    `other_category_count === 0`):
    - Unchecked by default.
    - Label: `Also overwrite {other_category_count} transaction{s} with a different category`.
    - Toggling re-fetches `GET /api/transactions/similar` with the updated
      `overwrite_other_categories` value so `matching_count`, button label, and
      sample rows update immediately.
  - Optional rule checkbox (`#tx-similar-save-rule`, unchecked by default;
    hidden when `newCategory === 'Uncategorized'`):
    - Label: `Save as keyword rule`.
  - Primary action button (`#tx-similar-apply-btn`):
    - Label: `Apply to {matching_count} similar transaction{s}` when
      `matching_count > 0`, or `Save rule` when `matching_count === 0` and
      `#tx-similar-save-rule` is checked, or `Apply to 0 similar transactions`
      (disabled) when `matching_count === 0` and unchecked.
    - Clicking calls `POST /api/transactions/apply-similar`, hides the banner,
      shows a toast reporting updated count and whether a rule was saved, and
      refreshes `loadCashflowCard()` and `loadTransactions()`.

### 4. Responsive CSS (390 px mobile)

- Add media-query rules so `.rules-modal-box`, the add-rule row, the filter/run
  toolbar, and `#tx-similar-banner` wrap cleanly at `<= 760px` and `<= 420px`
  with zero horizontal overflow on the page.

## Planner's choices the owner can change

1. **HTTP status code for duplicate keywords (`409 Conflict` vs `400 Bad Request`):**
   `POST /api/category-rules` and `PATCH /api/category-rules/{id}` return
   `409 Conflict` for case-insensitive duplicate keywords. Changing to `400`
   (matching `POST /api/categories`) would only alter the status code checked by
   API callers and tests.
2. **Default sort order in `GET /api/category-rules` (alphabetical vs specificity):**
   The rules editor lists rules alphabetically (`LOWER(keyword) ASC, id ASC`)
   for fast lookup while matching runs longest-first (`LENGTH(keyword) DESC, id ASC`).
   Switching the display order to `LENGTH(keyword) DESC, id ASC` would show
   exact matching precedence top-to-bottom at the cost of harder visual lookup.
3. **Upserting an existing rule on `apply-similar` when `save_rule: true`:**
   If a rule for that keyword already exists under a different category,
   `POST /api/transactions/apply-similar` updates that rule's category
   (`rule_status: "updated"`) instead of failing the bulk recategorize with 409.
   Rejecting with 409 instead would require the user to open the Category Rules
   modal and edit the old rule manually first.
4. **Scope of "Run rules on uncategorized" (all dates vs selected month):**
   `POST /api/category-rules/run` processes every uncategorized transaction
   across all months in the database. Scoping it to the Spending tab's selected
   month would avoid touching older months at once, but require clicking it once
   per month after multi-month imports.
5. **Direct delete without a confirmation dialog:**
   Clicking `Delete` on a rule removes it immediately (with a toast) because
   rules are lightweight and deleting one never alters existing transactions.
   Adding a confirmation prompt would guard against misclicks at the cost of an
   extra click per rule.
6. **Placement of the inline "Apply to similar transactions" prompt:**
   Placed as a banner directly above `#transactions-table` inside
   `#transactions-card` rather than inside `<tbody>`, so it stays visible even
   when the edited transaction disappears from a filtered view such as
   `Category = Uncategorized`. Placing it inside `<tbody>` would visually attach
   it to the row, but lose it whenever active filters hide the updated row.
7. **Legacy rule pairs under longest-keyword-first matching:**
   In `tests/test_auto_categorize.py`, `"audible"` (7 chars) previously beat
   `"amzn.com"` (8 chars) by insertion order; under `LENGTH(keyword) DESC`,
   `"amzn.com"` is longer and wins unless the Audible keyword is longer (e.g.
   `"audible*"` or a more specific Amazon keyword). Stage 4 updates
   `tests/test_auto_categorize.py` to test the new specificity contract; any
   similar pair in the household's live rules can be edited directly in the new
   Category Rules modal once shipped.

## Risks for the reviewer

- **Live database boot safety:** Confirm no `UNIQUE` index migration was added
  to `category_rules` in `backend/database.py` (legacy duplicate rows in live
  `data/finance.db` would crash `init_db()` on startup).
- **Route shadowing in FastAPI:** Verify `POST /api/category-rules/run` is
  registered before `PATCH/DELETE /api/category-rules/{rule_id}`, and
  `GET /api/transactions/similar` and `POST /api/transactions/apply-similar`
  are registered before `/api/transactions/{transaction_id}`.
- **SQL `LIKE` wildcard & Unicode traps:** Ensure `GET /api/category-rules?q=...`,
  `GET /api/transactions/similar`, `POST /api/transactions/apply-similar`, and
  `POST /api/category-rules/run` all treat `%`, `_`, and `\` literally (never
  unescaped `LIKE`) and match case-insensitively identically to
  `auto_categorize()`.
- **Self-conflict on `PATCH /api/category-rules/{id}`:** Editing a rule's
  category without changing its keyword, or changing only the keyword's casing
  (`"starbucks"` -> `"Starbucks"`), must exclude `id != rule_id` from the
  duplicate check so it never returns 409 against itself.
- **Overwrite-safety edge cases:** Verify `NULL`, `""`, and `"Uncategorized"`
  are all treated equivalently as uncategorized in both `POST /api/category-rules/run`
  and `_find_similar_transactions`; verify rows already in the target category
  are excluded from `matching_count` and `updated` so preview count and applied
  count match exactly; verify rows with another existing category are never
  overwritten unless `overwrite_other_categories` is explicitly `true`.
- **Regex boundary bugs in `suggest_merchant_keyword()`:** Watch for `\b`
  before non-word characters (`#`, `*`, `(`) — `\b#142` and `\b****5678` never
  match in Python regex (`(?<!\w)` must be used instead); watch that short
  merchant names like `GAS N GO` and `7-ELEVEN` are not over-stripped, and that
  all-noise descriptions like `"#12345 03/14"` fall back to a non-empty string.
- **No-op rule runs & N+1 queries:** Verify `POST /api/category-rules/run`
  loads rules once (not once per transaction), skips rules targeting
  `"Uncategorized"` or with empty keywords, and commits all updates in a single
  transaction.
- **UI XSS & race conditions:** Verify rule keywords, category names, and
  sample transaction descriptions rendered in the modal and inline prompt are
  escaped (`escapeHtml` / `textContent`), and verify `#tx-similar-banner` uses
  a monotonic load counter so fast typing in the keyword box cannot display a
  stale preview count.
- **Spec 019 regression:** Verify `PATCH /api/transactions/{id}` response shape
  is unchanged and Spec 019 criterion 19 (`Category = Subscriptions` -> change
  `STREAMFLIX` to `Uncategorized` -> table shows `No transactions match the
  current filters.`) still passes cleanly.
