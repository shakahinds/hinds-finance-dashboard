# 008: Mobile-friendly layout pass

Issue: #8 · Status: Draft · Planner model: Google / google-vertex/gemini-4-neon (high)

## Goal

Shaka and Candy can comfortably check and update household finances on a phone
(`< 640px` wide) without fighting an 8-tab top bar, cramped multi-column
tables, iOS auto-zoom, or sideways page overflow. On phones, a fixed bottom tab
bar gives one-tap access to **Home, Spending, Net Worth, Retirement**, and a
**More** sheet for the remaining four tabs; dense **Transactions, Accounts, and
Budget** tables stack into touch-friendly cards; and wide charts and projection
schedules scroll horizontally inside their own containers while desktop
(`>= 640px`) and print layouts stay unchanged.

## Non-goals

- No backend API changes, new endpoints, database columns, or migrations.
- No PWA manifest, home-screen icons, `viewport-fit=cover`, HTTPS `Secure`
  cookie rules, `Cache-Control` headers, or foreground visibility session
  recheck. Those belong to #12 (`specs/012-iphone-app.md`). Where this spec
  pads fixed bottom chrome with `env(safe-area-inset-bottom, 0px)`, it is a
  harmless CSS fallback until #12 ships `viewport-fit=cover`.
- No desktop (`>= 640px`) visual redesign, sidebar navigation, separate
  data-entry page, or unified money-format rewrite (#21).
- No redesign of the login PIN gate beyond ensuring it does not overflow
  horizontally at phone width.
- No external CSS frameworks, icon fonts, CDNs, or JavaScript libraries. The
  page remains a single offline-first `frontend/index.html` with local
  `/vendor/chart.umd.min.js` (`tests/test_page_works_offline.py` stays green).
- No card conversion for secondary/schedule tables (Cash Flow 12-month table,
  Insurance, Equity Compensation RSUs, Holdings, Rental Transactions, Retirement
  comparisons, Stress Tests, Year-by-year detail, or Backup & Report tables):
  those stay tables inside horizontal scroll containers.
- No new Python test dependencies or browser-testing framework in `pytest`.

### Overlap with other issues

| Issue | It owns | This spec's part |
|---|---|---|
| #12 iPhone app (`specs/012-iphone-app.md`) | Manifest, home-screen icons, `viewport-fit=cover`, `Cache-Control`, `Secure` cookie, visibility-based session recheck | Replaces #12's temporary horizontal top tab strip with the owner-approved fixed bottom tab bar + More sheet below `640px`, adds mobile card layouts and chart scroll containers, and includes `env(safe-area-inset-bottom, 0px)` padding so #12's safe-area work composes cleanly |
| #21 Reading layout | Desktop sidebar, separate data-entry view, unified currency formatting | Leaves `>= 640px` desktop layout and number formatting unchanged |

## Acceptance criteria

### Document & stylesheet contract (stage 3 writes the acceptance tests for these)

Every criterion in this section is verified by requesting `GET /` through the
FastAPI `TestClient` (`client` fixture) and inspecting the returned HTML,
inline CSS, and inline JS.

1. **Given** `GET /` returns 200 HTML, **when** the page is parsed, **then**
   inside `#app` there is a `<nav id="mobile-bottom-nav" class="mobile-bottom-nav" aria-label="Primary navigation">`
   containing exactly 5 `<button type="button">` elements in this order:
   - `data-mobile-tab="home"` whose text includes `Home`;
   - `data-mobile-tab="spending"` whose text includes `Spending`;
   - `data-mobile-tab="networth"` whose text includes `Net Worth`;
   - `data-mobile-tab="retirement"` whose text includes `Retirement`;
   - `id="mobile-more-btn"` whose text includes `More`, with attributes
     `aria-haspopup="dialog"`, `aria-expanded="false"`, and
     `aria-controls="mobile-more-sheet"`.
2. **Given** `GET /` returns 200 HTML, **when** the page is parsed, **then**
   it contains:
   - a backdrop element with `id="mobile-more-backdrop"`, class
     `mobile-more-backdrop`, and the `hidden` attribute;
   - a dialog element with `id="mobile-more-sheet"`, class `mobile-more-sheet`,
     `role="dialog"`, `aria-modal="true"`, `aria-labelledby="mobile-more-title"`,
     and the `hidden` attribute;
   - inside `#mobile-more-sheet`, an element with `id="mobile-more-title"`, a
     close button `<button type="button" id="mobile-more-close">` with a
     non-empty `aria-label`, and exactly 4 `<button type="button">` elements
     carrying class `mobile-sheet-item` in this order:
     - `data-mobile-tab="budget"` (text includes `Budget`),
     - `data-mobile-tab="investments"` (text includes `Investments`),
     - `data-mobile-tab="rental"` (text includes `Rental`),
     - `data-mobile-tab="backup"` (text includes `Backup & Report`).
3. **Given** `GET /` returns 200 HTML, **when** the desktop navigation and
   external links are inspected, **then** `<nav class="tabs">` still contains
   all 8 `.tab-btn` buttons (`home`, `spending`, `budget`, `networth`,
   `investments`, `rental`, `retirement`, `backup`) in their existing order,
   and no `<script>`, `<link>`, or `<img>` element references an external URL
   (`http://`, `https://`, or `//`).
4. **Given** the inline `<style>` block in `GET /`, **when** the base, mobile,
   and print CSS rules are inspected, **then**:
   - outside `@media (max-width: 639px)`, `.mobile-bottom-nav` is hidden
     (`display: none`);
   - an `@media (max-width: 639px)` block hides `.dash-header .tabs` (or
     `.tabs`), displays `.mobile-bottom-nav` with `position: fixed` and
     `bottom: 0`, adds bottom padding to `.dash-body` (referencing
     `safe-area-inset-bottom` or at least `4.5rem`), and raises `.toast` above
     the bottom bar;
   - `@media print` hides `.mobile-bottom-nav`, `.mobile-more-sheet`, and
     `.mobile-more-backdrop` (or their IDs).
5. **Given** `GET /` returns 200 HTML, **when** the Transactions, Accounts, and
   Budget tables and their rendering code are inspected, **then**:
   - all five key dense tables carry class `mobile-cards-table`:
     - `#transactions-table` (Spending → Transactions),
     - `#budget-table` (Budget → Budget vs Actual),
     - `.nw-acct-table` rendered by `nwAccountTableHtml` (Net Worth → Accounts),
     - `#manage-accounts-table` (Net Worth → Manage Accounts),
     - `#inv-accounts-table` (Investments → Investment Accounts);
   - `#transactions-card` contains a mobile sort container
     `#tx-mobile-sort-bar` (hidden outside `@media (max-width: 639px)` and
     shown inside it) with `<select id="tx-mobile-sort">` offering values
     `date`, `description`, `account`, `amount`, and `category`, plus
     `<button type="button" id="tx-mobile-sort-dir">`;
   - the rendering code for those five tables attaches `data-label` attributes
     to each data `<td>` (Transactions: `Date`, `Description`, `Account`,
     `Amount`, `Category`; Budget: `Category`, `Budget`, `Actual`, `Progress`;
     Net Worth Accounts: `Account`, `Balance`, `Updated`, `Range Change`;
     Manage Accounts: `Name`, `Type`, `Owner`, `Aliases`, `Actions`;
     Investment Accounts: `Account`, `Type`, `Owner`, `Latest Balance`,
     `As of`);
   - inside `@media (max-width: 639px)`, `.mobile-cards-table thead` is hidden
     (`display: none`) and `.mobile-cards-table tbody tr` is styled as a
     stacked card, while full-width empty/error rows (`td[colspan]`) do not
     render `data-label` prefixes.
6. **Given** `GET /` returns 200 HTML, **when** chart and wide-table wrappers
   are inspected, **then**:
   - every wide chart canvas (`#cashflow-bar-chart`, `#networth-line-chart`,
     `#rental-cashflow-chart`, `#retirement-line-chart`,
     `#retirement-income-tax-chart`, `#retirement-stress-chart`) is nested
     inside a `.chart-scroll-wrap` ancestor and a `.chart-scroll-inner`
     parent, while `#account-bar-chart` and `#rental-expense-chart` are also
     inside `.chart-scroll-wrap`;
   - `#ret-income-chart-wrap` remains the outer wrapper for
     `#retirement-income-tax-chart` (preserving its `id` and `hidden`
     visibility toggle);
   - the previously bare tables in `#csv-review`, `#hold-review`, and
     `#equity-comp-card` are each wrapped in a `.mobile-scroll-wrap` (or
     `.table-scroll`) container with `overflow-x: auto`;
   - `.chart-scroll-wrap` defines `overflow-x: auto` and `max-width: 100%`,
     inside `@media (max-width: 639px)` `.chart-scroll-inner` defines a
     `min-width` of at least `560px` (for wide charts), and `.card` sets
     `min-width: 0`.
7. **Given** the `@media (max-width: 639px)` CSS in `GET /`, **when** input
   typography and touch-target rules are inspected, **then** text, number,
   date, month, password, and file inputs plus `<select>` elements specify
   `font-size: 16px` (or `1rem`) and `min-height: 44px`, and interactive
   buttons (`.btn`, `.mobile-nav-btn`, `.mobile-sheet-item`,
   `.mobile-sheet-close`, `.nw-group-header`, `.ret-seg-btn`) specify
   `min-height: 44px`.
8. **Given** the inline `<script>` in `GET /`, **when** navigation and sheet
   lifecycle functions are inspected, **then**:
   - `openMobileMoreSheet` and `closeMobileMoreSheet` (or
     `toggleMobileMoreSheet`) exist and toggle `hidden` on
     `#mobile-more-sheet` and `#mobile-more-backdrop` alongside
     `aria-expanded` on `#mobile-more-btn`;
   - `showTab` updates `.active` and `aria-current="page"` on both desktop
     `.tab-btn` and mobile `[data-mobile-tab]` controls, marks
     `#mobile-more-btn` active whenever `name` is one of `budget`,
     `investments`, `rental`, or `backup`, and closes the More sheet;
   - `showLoginScreen` closes the More sheet so it cannot stay open over the
     login gate, and an `Escape` key handler closes the sheet when open.

### Rendered browser behavior (stage 6 verifies these on the demo data, with screenshots)

Run the app on the demo database (`scripts/seed_demo_db.py`, login `shaka` /
`demo`) on port `8108` and inspect in a real browser at phone viewports
`393 × 852` (iPhone 15) and `375 × 812` (narrow phone) and desktop viewport
`1280 × 800`.

9. **Given** a `393 × 852` viewport after signing in as `shaka` / `demo`,
   **when** the Home tab loads, **then** `.dash-header .tabs` has
   `display: none`, `.dash-header` is at most `64px` tall, and
   `#mobile-bottom-nav` is fixed at the bottom of the viewport
   (`Math.abs(rect.bottom - window.innerHeight) <= 1`, height `>= 52px`) with
   all 5 buttons (`Home`, `Spending`, `Net Worth`, `Retirement`, `More`)
   visible, each at least `44px` tall, and `Home` highlighted as active.
10. **Given** the `393 × 852` viewport, **when** the user taps `Spending`,
    `Net Worth`, and `Retirement` in `#mobile-bottom-nav`, **then** each
    matching `#tab-*` section becomes visible and its bottom-bar button is
    active while `#mobile-more-btn` is inactive. **When** the user taps
    `More`, **then** `#mobile-more-sheet` opens above `#mobile-more-backdrop`
    with `aria-expanded="true"` and lists `Budget`, `Investments`, `Rental`,
    and `Backup & Report` (each `>= 44px` tall). **When** the user selects
    `Budget`, **then** `#tab-budget` opens, `#mobile-more-sheet` closes
    (`aria-expanded="false"`), `#mobile-more-btn` is active, and reopening
    `More` shows `Budget` highlighted. Tapping `#mobile-more-backdrop`,
    tapping `#mobile-more-close`, and pressing `Escape` each dismiss the sheet.
11. **Given** the `393 × 852` viewport on Home, **when** the user taps a Home
    drill-down link to Spending or Budget (`openFromHome`), and **when** on
    Retirement the user taps `Print Plan Report` (`showTab('backup')`),
    **then** the mobile bottom bar's active indicator (primary tab button or
    `#mobile-more-btn`) updates to match the active tab and
    `#mobile-more-sheet` remains closed.
12. **Given** the `393 × 852` viewport on Spending → Transactions, **when**
    transactions load for the demo month, **then** `#transactions-table thead`
    is hidden, each transaction row renders as a stacked card showing Date,
    Description, Account, Amount, and a full-width Category `<select>`
    (`height >= 44px`, computed `font-size >= 16px`), the cards are not
    trapped inside a `420px` inner vertical scroll box, changing a category
    persists on reload, and changing `#tx-mobile-sort` / `#tx-mobile-sort-dir`
    re-orders the transaction cards.
13. **Given** the `393 × 852` viewport on Net Worth (Accounts and Manage
    Accounts) and Investments (Investment Accounts), **when** accounts load on
    the demo data, **then** `.nw-acct-table thead`,
    `#manage-accounts-table thead`, and `#inv-accounts-table thead` are hidden
    and each account row renders as a stacked card with clear labels (including
    `No balance on file` on `Alex RSU Plan`). In Manage Accounts, every inline
    input has computed `font-size >= 16px` and `height >= 44px`, and `Save`
    and `Delete` buttons are each `>= 44px` tall and work without horizontal
    scrolling.
14. **Given** the `393 × 852` viewport on Budget → Budget vs Actual for the
    demo seeded month (reached via Home's Budget link or `#budget-month`),
    **when** categories load, **then** `#budget-table thead` is hidden, each
    spending category renders as a stacked card with Category name (over-budget
    red styling preserved on `Groceries`), labeled `Budget` `<input>`
    (`height >= 44px`, computed `font-size >= 16px`), labeled `Actual` amount,
    and full-width progress bar, and editing a budget saves cleanly.
15. **Given** the `393 × 852` viewport across Spending, Net Worth,
    Investments, Rental, Retirement, and Backup & Report, **when** wide charts
    (`#cashflow-bar-chart`, `#networth-line-chart`, `#rental-cashflow-chart`,
    `#retirement-line-chart`, `#retirement-income-tax-chart`,
    `#retirement-stress-chart`) and wide tables/schedules (`.cf-table-wrap`,
    `#equity-comp-card` table wrapper, `.ret-stress-table-wrap`, expanded
    `Year-by-year detail` `.ret-table-wrap`, and Backup & Report
    `.report-table-wrap`) are rendered, **then** each scrolls horizontally
    inside its own container (`scrollWidth > clientWidth` where wider than the
    card, with computed `overflow-x` of `auto` or `scroll`) and setting
    `scrollLeft` reaches the rightmost data points/columns without expanding
    the page width.
16. **Given** both `393 × 852` and `375 × 812` viewports on the demo data,
    **when** visiting the login gate and every one of the 8 tabs (`home`,
    `spending`, `budget`, `networth`, `investments`, `rental`, `retirement`
    with `Year-by-year detail` expanded, and `backup`), **then** on every
    screen `document.documentElement.scrollWidth <= document.documentElement.clientWidth`,
    scrolling to the bottom of every tab leaves the last card's content and
    controls clear above `#mobile-bottom-nav` (not hidden behind it), and
    every visible text/number/date/month/password `<input>` and `<select>` has
    computed `font-size >= 16px`.
17. **Given** a `1280 × 800` desktop viewport on the demo data, **when**
    visiting Home, Spending, Budget, Net Worth, and Retirement, **then**
    `.dash-header .tabs` shows all 8 tabs in the top bar, `#mobile-bottom-nav`,
    `#mobile-more-sheet`, and `#tx-mobile-sort-bar` have `display: none`,
    Transactions / Accounts / Budget render as normal multi-column tables with
    visible `<thead>` headers, charts fit their cards cleanly, and
    `document.documentElement.scrollWidth <= document.documentElement.clientWidth`.
    Under print media emulation on Backup & Report, `#mobile-bottom-nav` and
    `#mobile-more-sheet` are hidden while `#plan-report-card` remains visible.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a logged-in FastAPI `TestClient` on a
  temporary database. Do not import from `backend.main` at module level.
- Fetch the single-page frontend with `resp = client.get("/")` (returns 200
  HTML containing inline `<style>` and `<script>` blocks).
- Parse HTML structure with `html.parser.HTMLParser` (not fragile raw-string
  attribute ordering) so implementers can order attributes freely.
- Inspect CSS blocks by extracting the `<style>...</style>` content and
  checking balanced `{ ... }` blocks for `@media (max-width: 639px)` and
  `@media print`, rather than relying on exact whitespace or formatting.
- Today on `main`, `frontend/index.html` has no `#mobile-bottom-nav`, no
  `#mobile-more-sheet`, no `.mobile-cards-table`, no `#tx-mobile-sort-bar`, no
  `.chart-scroll-wrap`, and no `@media (max-width: 639px)` block, so every
  acceptance test for criteria 1–8 (except the preserved desktop/offline parts
  of criterion 3) will fail cleanly on assertions before implementation.

## API and data changes

None. All changes live in `frontend/index.html`.

## UI changes

All changes are in `frontend/index.html`. Desktop layout at `>= 640px` and the
print stylesheet (`@media print`) remain visually intact.

### 1. Mobile navigation (`< 640px`)

- **Compact top header (`.dash-header`)**:
  - Below `640px`, `.dash-header .tabs` is `display: none`.
  - `.dash-header` stays sticky at the top as a single compact row
    (`padding: 0.65rem 1rem`, `h1` at `1.05rem`), keeping total header height
    `<= 64px` (down from ~250 px when 8 tabs wrapped).
- **Fixed bottom tab bar (`#mobile-bottom-nav`)**:
  - Placed inside `#app` right after `.dash-body`.
  - Hidden by default (`display: none` at `>= 640px`).
  - Inside `@media (max-width: 639px)`: `display: flex`, `position: fixed`,
    `left: 0; right: 0; bottom: 0; z-index: 40;`, background `var(--card)`, top
    border `1px solid var(--border)`, `padding: 0.25rem 0.25rem calc(0.25rem + env(safe-area-inset-bottom, 0px))`.
  - Contains 5 equal-width buttons (`class="mobile-nav-btn"`, `flex: 1`,
    `min-width: 0`, `min-height: 52px`), each displaying a small inline
    monochrome `<svg aria-hidden="true">` icon above a short label (`0.7rem`,
    `font-weight: 600`):
    1. `Home` (`data-mobile-tab="home"`, `onclick="showTab('home')"`)
    2. `Spending` (`data-mobile-tab="spending"`, `onclick="showTab('spending')"`)
    3. `Net Worth` (`data-mobile-tab="networth"`, `onclick="showTab('networth')"`)
    4. `Retirement` (`data-mobile-tab="retirement"`, `onclick="showTab('retirement')"`)
    5. `More` (`id="mobile-more-btn"`, `aria-haspopup="dialog"`,
       `aria-expanded="false"`, `aria-controls="mobile-more-sheet"`,
       `onclick="toggleMobileMoreSheet()"`)
  - Active button gets `.active` (`color: var(--accent)` plus subtle top
    indicator or tinted pill background) and `aria-current="page"` (for the 4
    tab buttons).
- **"More" bottom sheet (`#mobile-more-backdrop` + `#mobile-more-sheet`)**:
  - Placed inside `#app` after `#mobile-bottom-nav`, both starting with the
    `hidden` attribute.
  - `#mobile-more-backdrop`: fixed full-viewport dark scrim (`rgba(0,0,0,0.55)`,
    `z-index: 45`), clicking/tapping calls `closeMobileMoreSheet()`.
  - `#mobile-more-sheet`: fixed bottom sheet (`left: 0; right: 0; bottom: 0;
    z-index: 50;`), `background: var(--card)`, top rounded corners (`18px 18px 0 0`),
    top border `1px solid var(--border)`, bottom safe-area padding
    `calc(1rem + env(safe-area-inset-bottom, 0px))`.
  - Sheet header: `<h2 id="mobile-more-title">More</h2>` and
    `<button type="button" id="mobile-more-close" class="mobile-sheet-close" aria-label="Close menu" onclick="closeMobileMoreSheet()">✕</button>` (`min-width: 44px; min-height: 44px`).
  - Four full-width vertical list buttons (`class="mobile-sheet-item"`,
    `min-height: 48px`, inline `<svg aria-hidden="true">` + label):
    1. `Budget` (`data-mobile-tab="budget"`)
    2. `Investments` (`data-mobile-tab="investments"`)
    3. `Rental` (`data-mobile-tab="rental"`)
    4. `Backup & Report` (`data-mobile-tab="backup"`)
  - Clicking any sheet item calls `showTab(tabName)` (which closes the sheet
    and updates active states).
  - Keyboard and lifecycle handling:
    - `Escape` closes the sheet when open and returns focus to
      `#mobile-more-btn`.
    - `window.matchMedia('(min-width: 640px)')` change listener closes the
      sheet if the user rotates/resizes into desktop width.
    - `showLoginScreen()` calls `closeMobileMoreSheet()` so idle logout or a
      401 never leaves the sheet floating over `#pin-overlay`.
    - `showTab(name)` synchronizes `.active` and `aria-current="page"` across
      desktop `.tab-btn`, `#mobile-bottom-nav [data-mobile-tab]`,
      `#mobile-more-sheet [data-mobile-tab]`, and `#mobile-more-btn` (active
      iff `name` is in `['budget', 'investments', 'rental', 'backup']`),
      closes the More sheet, and calls `window.scrollTo(0, 0)` when
      `window.innerWidth < 640`.
- **Bottom clearance & toast placement (`< 640px`)**:
  - `.dash-body` gets `padding: 0.9rem 0.9rem calc(5.5rem + env(safe-area-inset-bottom, 0px))`.
  - `.toast` gets `bottom: calc(4.75rem + env(safe-area-inset-bottom, 0px))`,
    `max-width: calc(100vw - 2rem)`, `width: max-content`, `text-align: center`.
  - `@media print` adds `#mobile-bottom-nav, #mobile-more-sheet, #mobile-more-backdrop`
    to the `display: none !important` rule.

### 2. Stacked mobile cards for Transactions, Accounts, and Budget (`< 640px`)

A shared `.mobile-cards-table` CSS pattern keeps desktop tables (`>= 640px`)
100% standard `<table>` markup with zero duplicated DOM, while transforming
each data `<tr>` into a clean stacked card below `640px`:

- **Shared `.mobile-cards-table` rules inside `@media (max-width: 639px)`**:
  - `.mobile-cards-table thead { display: none; }`
  - `.mobile-cards-table, .mobile-cards-table tbody { display: block; width: 100%; }`
  - `.mobile-cards-table tbody tr` renders as a stacked card: `display: block`
    (or grid where tailored below), `background: var(--bg)`,
    `border: 1px solid var(--border)`, `border-radius: 12px`,
    `padding: 0.85rem`, `margin-bottom: 0.65rem`.
  - Data `<td>` cells render cleanly with their `data-label` displayed as a
    muted uppercase field label (`td[data-label]::before { content: attr(data-label); ... }`)
    except where a card puts the primary title/amount in a prominent header row
    without redundant label clutter.
  - Full-width empty/loading/error rows (`tr:has(td[colspan])` /
    `td[colspan]`, `td.empty-state`, `td.tx-error-cell`) reset card chrome and
    never display `::before` labels.
  - Wrappers around mobile-card tables (`.mobile-cards-scroll` added to the
    `.table-scroll` around Transactions, Budget, and Manage Accounts, plus
    `.nw-table-wrap` around `.nw-acct-table`) set `max-height: none;
    overflow-x: visible; overflow-y: visible;` inside `@media (max-width: 639px)`
    so stacked cards scroll smoothly with the page instead of trapping the user
    inside a 420 px inner scroll box.

- **Spending → Transactions (`#transactions-table`)**:
  - Add `class="mobile-cards-table"` on `#transactions-table` and
    `mobile-cards-scroll` on its `.table-scroll` wrapper.
  - `renderTransactionsPage()` attaches `data-label` (`Date`, `Description`,
    `Account`, `Amount`, `Category`) and semantic cell classes (`tx-cell-date`,
    `tx-cell-desc`, `tx-cell-acct`, `tx-cell-amt`, `tx-cell-cat`) on each
    row's 5 `<td>` cells.
  - On `< 640px`, each transaction card displays Description (bold,
    `overflow-wrap: anywhere`) paired with Amount (bold, green/red, right-aligned)
    at the top, Date and Account clearly labeled below, and Category with a
    full-width `<select>` (`width: 100%; min-width: 0; min-height: 44px;
    font-size: 16px`).
  - Add `#tx-mobile-sort-bar` inside `#transactions-card` right above the table
    wrapper (hidden at `>= 640px`, `display: flex; gap: 0.5rem; align-items:
    flex-end;` at `< 640px`) containing:
    - `<label for="tx-mobile-sort">Sort by</label>` + `<select id="tx-mobile-sort">`
      with options `date` (Date), `description` (Description), `account`
      (Account), `amount` (Amount), `category` (Category);
    - `<button type="button" class="btn secondary" id="tx-mobile-sort-dir">`
      showing `↓ Desc` / `↑ Asc` (toggles `txSortDir` and reloads).
    - `updateTransactionSortHeaders()` keeps `#tx-mobile-sort` and
      `#tx-mobile-sort-dir` in sync with `txSortBy` and `txSortDir`.

- **Net Worth → Accounts (`.nw-acct-table`)**:
  - `nwAccountTableHtml()` outputs `<table class="nw-acct-table mobile-cards-table">`.
  - `nwAccountRowHtml()` attaches `data-label="Account"`, `data-label="Balance"`,
    `data-label="Updated"`, and `data-label="Range Change"` to its 4 `<td>` cells.
  - On `< 640px`, each account card displays Account name + meta prominently,
    Balance (or `No balance on file` badge), Updated (with `Stale` badge when
    applicable), and Range Change with crisp right-aligned values and no text
    clipping. Collapsible `.nw-group-header` buttons stay full-width with
    `min-height: 44px`.

- **Net Worth → Manage Accounts (`#manage-accounts-table`)**:
  - Add `id="manage-accounts-table" class="mobile-cards-table"` to the Manage
    Accounts `<table>` and `mobile-cards-scroll` to its `.table-scroll`
    wrapper.
  - `renderManageAccounts()` attaches `data-label="Name"`, `data-label="Type"`,
    `data-label="Owner"`, `data-label="Aliases"`, and `data-label="Actions"` to
    each row's 5 `<td>` cells.
  - On `< 640px`, each account card stacks labeled full-width inputs (`Name`,
    optional `Beneficiary` for 529 plans, read-only `Type`, `Owner`, `Aliases`,
    each `font-size: 16px; min-height: 44px`) and renders `Save` and `Delete`
    in a two-button touch action row (`min-height: 44px`, styled as pill/button
    controls rather than tiny inline links).

- **Investments → Investment Accounts (`#inv-accounts-table`)**:
  - Add `id="inv-accounts-table" class="mobile-cards-table"` to the Investment
    Accounts `<table>`.
  - `loadInvestmentsTab()` attaches `data-label="Account"`, `data-label="Type"`,
    `data-label="Owner"`, `data-label="Latest Balance"`, and `data-label="As of"`
    to each row's 5 `<td>` cells.
  - On `< 640px`, each investment account renders as a stacked card (also
    eliminating the 448 px horizontal overflow on 393 px phones).

- **Budget → Budget vs Actual (`#budget-table`)**:
  - Add `id="budget-table" class="mobile-cards-table"` to the Budget `<table>`
    and `mobile-cards-scroll` to its `.table-scroll` wrapper.
  - `loadBudgetTab()` attaches `data-label="Category"`, `data-label="Budget"`,
    `data-label="Actual"`, and `data-label="Progress"` to each row's 4 `<td>`
    cells.
  - On `< 640px`, each category card displays the Category name prominently at
    the top (preserving `.budget-row.over` red emphasis and a subtle red border
    tint when over budget), a labeled `Budget` number input expanded to
    `width: 100%; max-width: 180px; min-height: 44px; font-size: 16px;`, a
    labeled `Actual` value, and a full-width `.progress-track` (`height: 12px`).

### 3. Horizontally scrollable charts and projection schedules

- **Chart scroll containers**:
  - Wrap every `<canvas>` in `.chart-scroll-wrap > .chart-scroll-inner`:
    - Wide multi-month / multi-decade charts use
      `.chart-scroll-wrap > .chart-scroll-inner.chart-scroll-wide`:
      `#cashflow-bar-chart`, `#networth-line-chart`, `#rental-cashflow-chart`,
      `#retirement-line-chart`, `#retirement-income-tax-chart`, and
      `#retirement-stress-chart`.
    - Compact charts (`#account-bar-chart`, `#rental-expense-chart`) use
      `.chart-scroll-wrap > .chart-scroll-inner` (fits 100% width with no
      forced min-width, while guaranteeing the canvas never expands its card).
    - For `#retirement-income-tax-chart`, keep `id="ret-income-chart-wrap"` and
      `hidden` on the outer `.chart-scroll-wrap` element, replacing
      `overflow: hidden` with `overflow-x: auto; -webkit-overflow-scrolling: touch;`.
    - For `#retirement-stress-chart`, keep class `ret-stress-chart-wrap` on the
      outer `.chart-scroll-wrap` element, replacing `overflow: hidden` with
      `overflow-x: auto; -webkit-overflow-scrolling: touch;`.
  - Base CSS (`>= 640px`):
    - `.chart-scroll-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; max-width: 100%; }`
    - `.chart-scroll-inner { position: relative; width: 100%; }`
  - Mobile CSS (`@media (max-width: 639px)`):
    - `.chart-scroll-inner.chart-scroll-wide { min-width: 600px; }` (and
      `640px` for Retirement's multi-decade charts if tagged
      `chart-scroll-wide-lg` or uniform `620px` across all wide charts).
    - Keep a subtle visible horizontal scrollbar on `.chart-scroll-wrap` and
      `.mobile-scroll-wrap` (matching `.ret-table-wrap::-webkit-scrollbar`) so
      touch users immediately see that the chart or schedule scrolls sideways.
- **Wide tables and schedules**:
  - Wrap the three currently bare tables (`#csv-review > table`,
    `#hold-review > table`, `#equity-comp-card > table`) in
    `<div class="mobile-scroll-wrap">`.
  - Ensure all horizontal-scroll table wrappers (`.mobile-scroll-wrap`,
    `.table-scroll`, `.cf-table-wrap`, `.cf-detail`, `.nw-table-wrap`,
    `.ret-stress-table-wrap`, `.ret-table-wrap`, `.report-table-wrap`) carry
    `overflow-x: auto; max-width: 100%; -webkit-overflow-scrolling: touch;`.
  - Set `min-width: 0;` on `.card`, `.grid-2 > *`, and `.form-row > *` so CSS
    Grid never stretches a card wider than the viewport to fit an inner table
    or wide chart.

### 4. Touch targets, form fields, and narrow-screen polish (`< 640px`)

- All text/number/date/month/password/file `<input>` elements, `<select>`, and
  `<textarea>` get `font-size: 16px; min-height: 44px;` inside
  `@media (max-width: 639px)` (preventing iOS Safari auto-zoom on focus).
- Standalone narrow inputs with inline `max-width` (`#budget-month`,
  `#re-value`, `#rental-year`, `.cf-picker`) expand to `max-width: 100%;
  width: 100%;` on `< 640px`.
- Interactive buttons (`.btn`, `.mobile-nav-btn`, `.mobile-sheet-item`,
  `.mobile-sheet-close`, `.nw-group-header`, `.ret-seg-btn`, `.cf-cat-row`,
  `.tx-actions .btn`, `.tx-pagination-btns .btn`) get `min-height: 44px;` on
  `< 640px`.
- `.ret-people` uses `repeat(auto-fit, minmax(min(260px, 100%), 1fr))` so it
  never overflows even on sub-360 px viewports.
- `.ret-income-controls` and `.ret-seg-group` wrap cleanly without overflowing
  on `375px` viewports.
- Existing `@media (max-width: 600px)` rules (`.dash-body`, `.card`,
  `.form-row`, `.cf-figures`, `.nw-toolbar`, `.report-metrics-grid`) align to
  `max-width: 639px` where needed so there is no awkward intermediate layout
  between `600px` and `639px`.

## Planner's choices the owner can change

1. **Mobile breakpoint (`< 640px`)**: Bottom tab bar, More sheet, stacked
   cards, and horizontal chart scrolling activate at `@media (max-width: 639px)`,
   matching the `/grill-me` `<640px` decision; tablets at `640px` and wider
   keep the desktop top bar and tables. Raising the breakpoint to `768px`
   would apply the phone layout to portrait tablets as well.
2. **Compact sticky top header kept on phones**: `.dash-header` remains visible
   as a single-line `<= 64px` title bar (`💰 Hinds Finance`) while `.tabs`
   moves to `#mobile-bottom-nav`. Hiding `.dash-header` completely on phones
   would recover ~48 px of vertical space at the cost of removing the top brand
   anchor.
3. **Accounts card scope**: Stacked mobile cards apply to all three
   account-listing tables — Net Worth Accounts (`.nw-acct-table`), Net Worth
   Manage Accounts (`#manage-accounts-table`), and Investments → Investment
   Accounts (`#inv-accounts-table`) — while Rental Transactions, Holdings, and
   RSU Grants remain horizontally scrollable tables. Narrowing card conversion
   to only Net Worth Accounts would leave Manage Accounts and Investment
   Accounts cramped on phones; expanding it to Rental Transactions and Holdings
   would add two more card layouts outside the core three tables.
4. **Mobile transaction sort controls**: Because card layout hides
   `#transactions-table thead`, a compact mobile-only sort select + direction
   button (`#tx-mobile-sort-bar`) keeps column sorting accessible on phones.
   Removing it would reduce visual controls in Transactions slightly, but phone
   users would be locked to the default date-descending sort.
5. **Unbounded card list scrolling on phones**: On `< 640px`, `.table-scroll`
   wrappers around Transactions, Budget, and Manage Accounts lift their
   `max-height: 420px` cap so stacked cards scroll naturally with the page
   (Transactions stays paginated at 100 rows per page). Keeping `max-height:
   420px` would cap card height inside each panel but create nested vertical
   scroll traps on touch screens.
6. **Chart horizontal scroll width (`600px`–`640px` min-width)**: Wide
   multi-month and multi-decade charts use a `min-width` of `600px`–`640px`
   inside `.chart-scroll-wrap` below `640px` so axis labels, legends, and RSU
   markers stay readable when swiped horizontally. Removing the min-width would
   fit charts to `375px` without horizontal scrolling, at the cost of cramped
   labels and narrow stacked bars on multi-decade retirement charts.
7. **Inline monochrome SVG icons in mobile nav**: The bottom bar and More sheet
   use small inline `<svg>` icons (zero external assets, offline-safe). Using
   emoji icons instead would shorten the HTML by a few lines at the cost of
   inconsistent cross-OS rendering.
8. **Scroll to top on mobile tab switch**: `showTab()` scrolls to `(0, 0)` on
   `< 640px` viewports so switching tabs from deep down a long page lands at
   the top of the new tab. Preserving scroll offset across tabs could leave a
   shorter destination tab scrolled halfway down or past its content.

## Risks for the reviewer

- **CSS Grid `min-width: auto` defeating `overflow-x: auto`**: A `.card` inside
  `.grid-2`, `.home-grid`, or `.dash-body` will expand horizontally to fit a
  wide table or `600px` `.chart-scroll-inner` unless `.card` and grid children
  carry `min-width: 0`. Check `document.documentElement.scrollWidth <=
  document.documentElement.clientWidth` on every tab, especially Rental (which
  puts two charts inside `.grid-2`) and Retirement (with 14-column Year-by-year
  detail expanded).
- **Chart.js sizing inside scroll wrappers**: Chart.js 4 (`responsive: true`)
  measures its immediate parent element. If `.chart-scroll-inner` lacks
  `position: relative` or if `overflow: hidden` remains on
  `#ret-income-chart-wrap` / `.ret-stress-chart-wrap`, the chart either clips
  without scrolling or resizes to `0px` when rendered while a tab is hidden.
  Verify switching tabs at `393 × 852` renders every chart cleanly with proper
  height and scrollable width.
- **Hidden `<thead>` breaking transaction sort on phones**: Verify
  `#tx-mobile-sort` and `#tx-mobile-sort-dir` update `txSortBy` / `txSortDir`,
  call `updateTransactionSortHeaders()` and `loadTransactions()`, and stay in
  sync if `clearTransactionFilters()` resets sort or if the desktop header is
  clicked before resizing.
- **Empty, loading, and error rows inside `.mobile-cards-table`**: Rows like
  `<tr><td colspan="5" class="empty-state">Loading…</td></tr>` and
  `td.tx-error-cell` must not render `data-label` prefixes or look like broken
  half-cards. Verify both populated and empty/filtered-to-zero states.
- **More sheet lingering across state transitions**: Verify `#mobile-more-sheet`
  and `#mobile-more-backdrop` close on: tab selection, backdrop tap, close
  button tap, `Escape`, programmatic `showTab()` calls (`openFromHome`,
  Retirement's `Print Plan Report`), resize from `< 640px` to `>= 640px`, and
  `showLoginScreen()` (401 / idle logout).
- **Active indicator desync on secondary tabs**: Switching to `Budget`,
  `Investments`, `Rental`, or `Backup & Report` (via More sheet OR via Home
  drill-down / Retirement's Print Plan Report button) must clear `.active` /
  `aria-current` on the 4 primary bottom-bar buttons and mark `#mobile-more-btn`
  active; switching back to any primary tab must clear `#mobile-more-btn`.
- **Fixed bottom bar obscuring content or toasts**: Without sufficient bottom
  padding on `.dash-body` and raised `bottom` on `.toast`, the last pagination
  button, Save button, or toast message sits behind `#mobile-bottom-nav`.
- **Existing HTML marker tests & print stylesheet**: `tests/test_page_works_offline.py`,
  `tests/test_backup_restore_and_plan_report.py`,
  `tests/test_retirement_income_tax_chart.py`, and
  `tests/test_retirement_stress_tests.py` assert exact IDs, order, and zero
  external URLs in `GET /`. Do not rename existing IDs (especially
  `#ret-income-chart-wrap`, `#ret-stress-card`, `#tab-backup`), do not reorder
  Retirement cards, and ensure `@media print` hides `#mobile-bottom-nav`,
  `#mobile-more-sheet`, and `#mobile-more-backdrop`.
- **Input `font-size < 16px` triggering iOS Safari zoom**: Check inline styles
  (such as `font-size: 0.85em` on the 529 beneficiary input in
  `renderManageAccounts()` or `.acct-edit-input`) so mobile `@media (max-width:
  639px)` rules override them to at least `16px`.
