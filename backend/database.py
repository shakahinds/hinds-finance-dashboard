"""SQLite database schema and initialization for the Hinds Finance Dashboard."""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional

# Database file lives in the top-level /data directory (kept out of backend/ so it's
# easy to gitignore / back up independently of the code).
DB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DB_PATH = os.path.join(DB_DIR, "finance.db")


def get_connection() -> sqlite3.Connection:
    """Return a new SQLite connection with foreign keys enabled and Row factory.

    check_same_thread=False: each request gets its own connection (opened and
    closed within that request), but adding the auth middleware changed how
    Starlette dispatches sync route handlers to the threadpool, so the
    connection and the code using it are no longer guaranteed to run on the
    same OS thread. A single connection is still only ever touched by one
    request at a time, so this is safe here — it just stops relying on
    thread-affinity that middleware can silently break.
    """
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def get_db():
    """Context manager / FastAPI dependency yielding a connection, committing on success."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('checking', 'savings', 'credit', 'investment', 'retirement', 'loan', 'real_estate', 'insurance', '529')),
    owner TEXT,
    aliases TEXT DEFAULT NULL,
    tax_treatment TEXT DEFAULT NULL,
    beneficiary TEXT DEFAULT NULL,
    currency TEXT NOT NULL DEFAULT 'USD'
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    is_income INTEGER NOT NULL DEFAULT 0,
    rollover_enabled INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS budget_rollover_resets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL,
    month TEXT NOT NULL,
    reset_at TEXT NOT NULL,
    FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE CASCADE,
    UNIQUE (category_id, month)
);
CREATE INDEX IF NOT EXISTS idx_budget_rollover_resets_cat_month
    ON budget_rollover_resets (category_id, month);

CREATE TABLE IF NOT EXISTS category_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword TEXT NOT NULL,
    category_id INTEGER NOT NULL,
    FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    description TEXT NOT NULL,
    amount REAL NOT NULL,
    category TEXT,
    import_batch_id TEXT,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL,
    month TEXT NOT NULL,
    amount REAL NOT NULL,
    FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE CASCADE,
    UNIQUE (category_id, month)
);

CREATE TABLE IF NOT EXISTS net_worth_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    month TEXT NOT NULL,
    account_id INTEGER NOT NULL,
    balance REAL NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE,
    UNIQUE (month, account_id)
);

CREATE TABLE IF NOT EXISTS holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    description TEXT,
    shares REAL,
    price REAL,
    value REAL,
    as_of_date TEXT NOT NULL,
    import_batch_id TEXT,
    asset_class TEXT DEFAULT NULL,
    expense_ratio REAL DEFAULT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS portfolio_target_allocation (
    asset_class TEXT PRIMARY KEY,
    target_pct REAL NOT NULL CHECK (target_pct >= 0 AND target_pct <= 100),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rental_config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL UNIQUE,
    monthly_rent REAL,
    purchase_price REAL,
    notes TEXT,
    cash_invested REAL DEFAULT NULL,
    auto_link_transactions INTEGER NOT NULL DEFAULT 1,
    property_address TEXT DEFAULT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS rental_transaction_assignments (
    transaction_id INTEGER PRIMARY KEY,
    property_account_id INTEGER NOT NULL,
    FOREIGN KEY (transaction_id) REFERENCES transactions (id) ON DELETE CASCADE,
    FOREIGN KEY (property_account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_rental_tx_assign_property
    ON rental_transaction_assignments (property_account_id);

CREATE TABLE IF NOT EXISTS rental_fixed_costs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    schedule_e_line TEXT NOT NULL,
    amount REAL NOT NULL CHECK (amount > 0),
    frequency TEXT NOT NULL CHECK (frequency IN ('monthly', 'quarterly', 'semi_annual', 'annual')),
    is_mortgage INTEGER NOT NULL DEFAULT 0,
    interest_portion REAL DEFAULT NULL,
    effective_start TEXT DEFAULT NULL,
    effective_end TEXT DEFAULT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT DEFAULT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_rental_fixed_costs_account
    ON rental_fixed_costs (account_id);

CREATE TABLE IF NOT EXISTS rental_pm_statements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    month TEXT NOT NULL,
    manager_name TEXT DEFAULT NULL,
    source_filename TEXT DEFAULT NULL,
    accounting_mode TEXT NOT NULL DEFAULT 'gross_statement'
        CHECK (accounting_mode IN ('gross_statement', 'net_bank')),
    owner_draw REAL DEFAULT NULL,
    reconciled_transaction_id INTEGER DEFAULT NULL,
    notes TEXT DEFAULT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE,
    FOREIGN KEY (reconciled_transaction_id) REFERENCES transactions (id) ON DELETE SET NULL,
    UNIQUE (account_id, month)
);

CREATE INDEX IF NOT EXISTS idx_rental_pm_statements_account_month
    ON rental_pm_statements (account_id, month);

CREATE TABLE IF NOT EXISTS rental_pm_statement_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    statement_id INTEGER NOT NULL,
    line_type TEXT NOT NULL CHECK (line_type IN ('income', 'expense')),
    date TEXT DEFAULT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    schedule_e_line TEXT DEFAULT NULL,
    amount REAL NOT NULL CHECK (amount >= 0),
    FOREIGN KEY (statement_id) REFERENCES rental_pm_statements (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_rental_pm_lines_statement
    ON rental_pm_statement_lines (statement_id);

CREATE TABLE IF NOT EXISTS retirement_assumptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    current_balance REAL NOT NULL,
    monthly_contribution REAL NOT NULL,
    annual_return_pct REAL NOT NULL,
    current_age INTEGER NOT NULL,
    retirement_age INTEGER NOT NULL,
    effective_tax_rate_pct REAL NOT NULL DEFAULT 22,
    updated_at TEXT NOT NULL,
    inflation_pct REAL NOT NULL DEFAULT 2.5,
    retirement_spending_monthly REAL,
    other_income_monthly REAL NOT NULL DEFAULT 0,
    return_volatility_pct REAL NOT NULL DEFAULT 12,
    healthcare_inflation_pct REAL NOT NULL DEFAULT 5,
    capital_gains_tax_rate_pct REAL NOT NULL DEFAULT 20,
    taxable_cost_basis_pct REAL NOT NULL DEFAULT 50,
    state_tax_rate_pct REAL NOT NULL DEFAULT 5.5,
    heir_tax_rate_pct REAL NOT NULL DEFAULT 24,
    roth_conversion_strategy TEXT NOT NULL DEFAULT 'none',
    roth_conversion_bracket_pct REAL NOT NULL DEFAULT 22,
    roth_conversion_annual REAL NOT NULL DEFAULT 0,
    roth_conversion_stop_age INTEGER,
    withdrawal_order TEXT NOT NULL DEFAULT 'pretax_first',
    spending_pattern TEXT NOT NULL DEFAULT 'constant',
    rsu_vest_tax_rate_pct REAL NOT NULL DEFAULT 40,
    guardrail_trigger_pct REAL NOT NULL DEFAULT 20,
    guardrail_cut_pct REAL NOT NULL DEFAULT 0,
    include_rental_income INTEGER DEFAULT NULL,
    rental_income_source TEXT NOT NULL DEFAULT 'configured_run_rate',
    rental_income_growth_pct REAL DEFAULT NULL,
    rental_taxable_pct REAL NOT NULL DEFAULT 100.0,
    rental_income_end_age INTEGER DEFAULT NULL,
    ltc_enabled INTEGER NOT NULL DEFAULT 0,
    ltc_annual_cost REAL NOT NULL DEFAULT 85000,
    ltc_duration_years INTEGER NOT NULL DEFAULT 2,
    taxable_dividend_yield_pct REAL NOT NULL DEFAULT 1.5,
    senior_bonus_deduction_enabled INTEGER NOT NULL DEFAULT 0,
    bond_tent_enabled INTEGER NOT NULL DEFAULT 0,
    bond_tent_sleeve_type TEXT NOT NULL DEFAULT 'treasury_ladder',
    bond_tent_years_before INTEGER NOT NULL DEFAULT 5,
    bond_tent_years_after INTEGER NOT NULL DEFAULT 10,
    bond_tent_peak_shift_pct REAL NOT NULL DEFAULT 40.0,
    bond_tent_bond_return_pct REAL NOT NULL DEFAULT 4.0,
    bond_tent_tips_real_yield_pct REAL NOT NULL DEFAULT 2.0,
    bond_tent_bond_volatility_pct REAL NOT NULL DEFAULT 2.0,
    bond_tent_state_tax_exempt INTEGER NOT NULL DEFAULT 1
);

-- One row per person in the household plan; name matches accounts.owner.
-- (DESIGN_retirement_drawdown_and_household.md)
CREATE TABLE IF NOT EXISTS retirement_people (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    birth_year INTEGER NOT NULL,
    retirement_age INTEGER NOT NULL,
    life_expectancy INTEGER NOT NULL DEFAULT 95,
    contrib_pretax_monthly REAL NOT NULL DEFAULT 0,
    contrib_roth_monthly REAL NOT NULL DEFAULT 0,
    contrib_taxable_monthly REAL NOT NULL DEFAULT 0,
    ss_claim_age INTEGER,
    ss_monthly_benefit REAL,
    pre_medicare_health_monthly REAL NOT NULL DEFAULT 0,
    medicare_monthly REAL NOT NULL DEFAULT 0,
    reviewed INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS retirement_contribution_sources (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    month TEXT NOT NULL,
    source_name TEXT NOT NULL,
    tax_bucket TEXT NOT NULL CHECK (tax_bucket IN ('pretax', 'roth')),
    balance REAL NOT NULL,
    UNIQUE(account_id, month, source_name)
);

CREATE TABLE IF NOT EXISTS retirement_scenarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    notes TEXT NOT NULL DEFAULT '',
    annual_return_pct REAL NOT NULL,
    inflation_pct REAL NOT NULL,
    retirement_spending_monthly REAL,
    roth_conversion_strategy TEXT NOT NULL DEFAULT 'none',
    roth_conversion_bracket_pct REAL NOT NULL DEFAULT 22,
    roth_conversion_annual REAL NOT NULL DEFAULT 0,
    roth_conversion_stop_age INTEGER,
    people_overrides_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS insurance_policies (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    policy_number TEXT NOT NULL,
    insured_name TEXT NOT NULL,
    policy_type TEXT NOT NULL CHECK (policy_type IN ('term', 'whole_life', 'disability')),
    -- face_amount is nullable at the DB layer: disability policies have no
    -- lump-sum death benefit. NOT NULL for term/whole_life is enforced at the
    -- application layer, not with a CHECK.
    face_amount REAL,
    -- Disability (LTD) income-replacement benefit per month; NULL for
    -- term/whole_life policies.
    monthly_benefit REAL,
    beneficiary TEXT,
    annual_premium REAL,
    effective_date TEXT,
    status TEXT,
    as_of_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS equity_grants (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    award_year INTEGER NOT NULL,
    grant_price REAL NOT NULL,
    vested_quantity REAL NOT NULL DEFAULT 0,
    unvested_quantity REAL NOT NULL DEFAULT 0,
    current_value REAL NOT NULL,
    next_vest_date TEXT,
    as_of_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_active_at TEXT,
    FOREIGN KEY (username) REFERENCES users (username) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tracker_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    monthly_spending_override REAL DEFAULT NULL,
    include_credit_cards INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS emergency_fund_exclusions (
    account_id INTEGER PRIMARY KEY,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS debt_paydown_config (
    account_id INTEGER PRIMARY KEY,
    apr_pct REAL DEFAULT NULL,
    monthly_payment REAL DEFAULT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fx_rates (
    currency TEXT PRIMARY KEY,
    rate_to_usd REAL NOT NULL CHECK (rate_to_usd > 0),
    source TEXT NOT NULL DEFAULT 'default',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recurring_dismissed_merchants (
    merchant_key TEXT PRIMARY KEY,
    merchant_name TEXT NOT NULL,
    dismissed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checkin_skips (
    account_id INTEGER PRIMARY KEY,
    skipped_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS checkin_dismissals (
    month TEXT PRIMARY KEY,
    dismissed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plan_coach_rule_states (
    rule_key TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('dismissed', 'snoozed')),
    snoozed_until TEXT DEFAULT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS retirement_life_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    preset TEXT DEFAULT NULL
        CHECK (preset IS NULL OR preset IN (
            'college', 'home_sale', 'inheritance', 'part_time_work', 'pension', 'major_expense'
        )),
    direction TEXT NOT NULL CHECK (direction IN ('inflow', 'outflow')),
    amount REAL NOT NULL CHECK (amount > 0),
    start_year INTEGER NOT NULL,
    end_year INTEGER NOT NULL,
    inflation_adjusted INTEGER NOT NULL DEFAULT 1,
    tax_mode TEXT NOT NULL DEFAULT 'tax_free'
        CHECK (tax_mode IN ('tax_free', 'ordinary_income', 'capital_gains')),
    tax_rate_override_pct REAL DEFAULT NULL,
    use_529_first INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (end_year >= start_year)
);

CREATE INDEX IF NOT EXISTS idx_transactions_account_id ON transactions (account_id);
CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions (date);
CREATE INDEX IF NOT EXISTS idx_transactions_category ON transactions (category);
CREATE INDEX IF NOT EXISTS idx_category_rules_category_id ON category_rules (category_id);
CREATE INDEX IF NOT EXISTS idx_budgets_month ON budgets (month);
CREATE INDEX IF NOT EXISTS idx_net_worth_snapshots_month ON net_worth_snapshots (month);
CREATE INDEX IF NOT EXISTS idx_holdings_account_id ON holdings (account_id);
CREATE INDEX IF NOT EXISTS idx_holdings_as_of_date ON holdings (as_of_date);
CREATE INDEX IF NOT EXISTS idx_retirement_contribution_sources_account_id ON retirement_contribution_sources (account_id);
CREATE INDEX IF NOT EXISTS idx_equity_grants_account_id ON equity_grants (account_id);
CREATE INDEX IF NOT EXISTS idx_insurance_policies_account_id ON insurance_policies (account_id);
CREATE INDEX IF NOT EXISTS idx_retirement_life_events_years ON retirement_life_events (start_year, end_year);
"""


DEFAULT_CATEGORIES = [
    ("Income", 1),
    ("Groceries", 0),
    ("Dining", 0),
    ("Utilities", 0),
    ("Rent/Mortgage", 0),
    ("Transportation", 0),
    ("Insurance", 0),
    ("Entertainment", 0),
    ("Healthcare", 0),
    ("Subscriptions", 0),
    ("Shopping", 0),
    ("Travel", 0),
    ("Transfer", 0),
    ("Fees/Interest", 0),
    ("Uncategorized", 0),
]

BUILTIN_CURRENCIES: tuple[str, ...] = (
    "USD",
    "HKD",
    "EUR",
    "GBP",
    "CAD",
    "AUD",
    "JPY",
    "SGD",
    "CHF",
)
DEFAULT_FX_RATES: list[tuple[str, float]] = [
    ("USD", 1.0),
    ("HKD", 0.128205),
    ("EUR", 1.08),
    ("GBP", 1.27),
    ("CAD", 0.73),
    ("AUD", 0.65),
    ("JPY", 0.0067),
    ("SGD", 0.74),
    ("CHF", 1.13),
]


def _migrate_accounts_type_check(conn: sqlite3.Connection) -> None:
    """Rebuild the accounts table if its CHECK constraint predates 'real_estate'.

    SQLite cannot ALTER a CHECK constraint in place, so existing databases need
    the standard rebuild-and-rename dance. No-op for fresh databases (SCHEMA
    already includes real_estate) and for databases already migrated.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'accounts'"
    ).fetchone()
    if row is None or "real_estate" in (row["sql"] or ""):
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(
            """
            BEGIN;
            CREATE TABLE accounts_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                type TEXT NOT NULL CHECK (type IN ('checking', 'savings', 'credit', 'investment', 'retirement', 'loan', 'real_estate')),
                owner TEXT
            );
            INSERT INTO accounts_new (id, name, type, owner)
                SELECT id, name, type, owner FROM accounts;
            DROP TABLE accounts;
            ALTER TABLE accounts_new RENAME TO accounts;
            COMMIT;
            """
        )
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _migrate_accounts_type_check_insurance(conn: sqlite3.Connection) -> None:
    """Rebuild the accounts table if its CHECK constraint predates 'insurance'.

    Same rebuild-and-rename dance as _migrate_accounts_type_check (SQLite
    cannot ALTER a CHECK in place). Runs AFTER the aliases/tax_treatment
    column migrations so every copied column is guaranteed to exist. No-op for
    fresh databases (SCHEMA already includes insurance) and for databases
    already migrated.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'accounts'"
    ).fetchone()
    if row is None or "insurance" in (row["sql"] or ""):
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(
            """
            BEGIN;
            CREATE TABLE accounts_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                type TEXT NOT NULL CHECK (type IN ('checking', 'savings', 'credit', 'investment', 'retirement', 'loan', 'real_estate', 'insurance')),
                owner TEXT,
                aliases TEXT DEFAULT NULL,
                tax_treatment TEXT DEFAULT NULL
            );
            INSERT INTO accounts_new (id, name, type, owner, aliases, tax_treatment)
                SELECT id, name, type, owner, aliases, tax_treatment FROM accounts;
            DROP TABLE accounts;
            ALTER TABLE accounts_new RENAME TO accounts;
            COMMIT;
            """
        )
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _migrate_accounts_type_check_529(conn: sqlite3.Connection) -> None:
    """Rebuild the accounts table if its CHECK constraint predates '529'.

    Same rebuild-and-rename dance as _migrate_accounts_type_check_insurance
    (SQLite cannot ALTER a CHECK in place). Runs AFTER the aliases/
    tax_treatment/beneficiary column migrations so every copied column is
    guaranteed to exist. No-op for fresh databases (SCHEMA already includes
    '529') and for databases already migrated. The probe checks for the quoted
    '529' literal so an account merely named "529" can never defeat it.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'accounts'"
    ).fetchone()
    if row is None or "'529'" in (row["sql"] or ""):
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(
            """
            BEGIN;
            CREATE TABLE accounts_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                type TEXT NOT NULL CHECK (type IN ('checking', 'savings', 'credit', 'investment', 'retirement', 'loan', 'real_estate', 'insurance', '529')),
                owner TEXT,
                aliases TEXT DEFAULT NULL,
                tax_treatment TEXT DEFAULT NULL,
                beneficiary TEXT DEFAULT NULL
            );
            INSERT INTO accounts_new (id, name, type, owner, aliases, tax_treatment, beneficiary)
                SELECT id, name, type, owner, aliases, tax_treatment, beneficiary FROM accounts;
            DROP TABLE accounts;
            ALTER TABLE accounts_new RENAME TO accounts;
            COMMIT;
            """
        )
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _migrate_accounts_aliases(conn: sqlite3.Connection) -> None:
    """Add the accounts.aliases column to databases created before it existed.

    SQLite's ALTER TABLE ... ADD COLUMN errors if the column is already there,
    so check PRAGMA table_info first. No-op for fresh databases (SCHEMA already
    includes aliases) and for databases already migrated.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)")}
    if "aliases" not in columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN aliases TEXT DEFAULT NULL")


def _migrate_accounts_tax_treatment(conn: sqlite3.Connection) -> None:
    """Add the accounts.tax_treatment column to databases created before it existed.

    Nullable TEXT; valid values ('pretax', 'roth', 'taxable', 'n/a') are
    enforced at the API layer, not with a CHECK, so adding a value later never
    requires another table rebuild. Same PRAGMA-check pattern as
    _migrate_accounts_aliases: no-op for fresh databases (SCHEMA already
    includes the column) and for databases already migrated.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)")}
    if "tax_treatment" not in columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN tax_treatment TEXT DEFAULT NULL")


def _migrate_accounts_beneficiary(conn: sqlite3.Connection) -> None:
    """Add the accounts.beneficiary column to databases created before it existed.

    Nullable TEXT, used by 529 plans to name the child the account is FOR.
    Distinct from accounts.owner (the adult who legally owns the account) and
    from insurance_policies.beneficiary (the payout recipient on death). Any
    account may carry it, but in practice only 529 accounts use it. Same
    PRAGMA-check pattern as _migrate_accounts_aliases: no-op for fresh
    databases (SCHEMA already includes the column) and for databases already
    migrated.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)")}
    if "beneficiary" not in columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN beneficiary TEXT DEFAULT NULL")


def _migrate_accounts_currency(conn: sqlite3.Connection) -> None:
    """Add the accounts.currency column to databases created before Spec 007.

    Must run AFTER _migrate_accounts_type_check_529 so legacy table rebuilds
    cannot drop the column. Backfills any null/blank value to 'USD'.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)")}
    if "currency" not in columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD'")
    conn.execute(
        "UPDATE accounts SET currency = 'USD' WHERE currency IS NULL OR TRIM(currency) = ''"
    )


def _migrate_insurance_policies_disability(conn: sqlite3.Connection) -> None:
    """Rebuild insurance_policies if its CHECK constraint predates 'disability'.

    Same rebuild-and-rename dance as the accounts.type CHECK migrations
    (SQLite cannot ALTER a CHECK in place). One rebuild covers all three
    changes for disability support: the widened policy_type CHECK, dropping
    NOT NULL from face_amount (disability policies have no death benefit;
    NOT NULL for term/whole_life stays an application-layer rule), and the
    new nullable monthly_benefit column. No-op for fresh databases (SCHEMA
    already includes all three) and for databases already migrated.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'insurance_policies'"
    ).fetchone()
    if row is None or "disability" in (row["sql"] or ""):
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(
            """
            BEGIN;
            CREATE TABLE insurance_policies_new (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL REFERENCES accounts(id),
                policy_number TEXT NOT NULL,
                insured_name TEXT NOT NULL,
                policy_type TEXT NOT NULL CHECK (policy_type IN ('term', 'whole_life', 'disability')),
                face_amount REAL,
                monthly_benefit REAL,
                beneficiary TEXT,
                annual_premium REAL,
                effective_date TEXT,
                status TEXT,
                as_of_date TEXT NOT NULL
            );
            INSERT INTO insurance_policies_new
                (id, account_id, policy_number, insured_name, policy_type,
                 face_amount, beneficiary, annual_premium, effective_date,
                 status, as_of_date)
                SELECT id, account_id, policy_number, insured_name, policy_type,
                       face_amount, beneficiary, annual_premium, effective_date,
                       status, as_of_date
                FROM insurance_policies;
            DROP TABLE insurance_policies;
            ALTER TABLE insurance_policies_new RENAME TO insurance_policies;
            CREATE INDEX IF NOT EXISTS idx_insurance_policies_account_id ON insurance_policies (account_id);
            COMMIT;
            """
        )
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _migrate_retirement_effective_tax_rate(conn: sqlite3.Connection) -> None:
    """Add retirement_assumptions.effective_tax_rate_pct to older databases.

    Default 22 matches Empower's "edit assumptions" effective tax rate. Used
    only for the supplementary after-tax pretax display figure, never for the
    nominal projection math. Same PRAGMA-check pattern as the accounts
    migrations: no-op for fresh databases and for databases already migrated.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(retirement_assumptions)")}
    if "effective_tax_rate_pct" not in columns:
        conn.execute(
            "ALTER TABLE retirement_assumptions "
            "ADD COLUMN effective_tax_rate_pct REAL NOT NULL DEFAULT 22"
        )


def _migrate_retirement_drawdown_columns(conn: sqlite3.Connection) -> None:
    """Add the household drawdown, Monte Carlo, healthcare, and capital gains
    assumption columns (and the per-person pre-Medicare cost) to older
    databases. Same PRAGMA-check pattern as the other column migrations."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(retirement_assumptions)")}
    for name, ddl in [
        ("inflation_pct", "REAL NOT NULL DEFAULT 2.5"),
        ("retirement_spending_monthly", "REAL"),
        ("other_income_monthly", "REAL NOT NULL DEFAULT 0"),
        ("return_volatility_pct", "REAL NOT NULL DEFAULT 12"),
        ("healthcare_inflation_pct", "REAL NOT NULL DEFAULT 5"),
        ("capital_gains_tax_rate_pct", "REAL NOT NULL DEFAULT 20"),
        ("taxable_cost_basis_pct", "REAL NOT NULL DEFAULT 50"),
        ("state_tax_rate_pct", "REAL NOT NULL DEFAULT 5.5"),
        ("heir_tax_rate_pct", "REAL NOT NULL DEFAULT 24"),
        ("roth_conversion_strategy", "TEXT NOT NULL DEFAULT 'none'"),
        ("roth_conversion_bracket_pct", "REAL NOT NULL DEFAULT 22"),
        ("roth_conversion_annual", "REAL NOT NULL DEFAULT 0"),
        ("roth_conversion_stop_age", "INTEGER"),
        ("withdrawal_order", "TEXT NOT NULL DEFAULT 'pretax_first'"),
        ("spending_pattern", "TEXT NOT NULL DEFAULT 'constant'"),
        ("rsu_vest_tax_rate_pct", "REAL NOT NULL DEFAULT 40"),
        ("guardrail_trigger_pct", "REAL NOT NULL DEFAULT 20"),
        ("guardrail_cut_pct", "REAL NOT NULL DEFAULT 0"),
    ]:
        if name not in columns:
            conn.execute(f"ALTER TABLE retirement_assumptions ADD COLUMN {name} {ddl}")
    people_columns = {row["name"] for row in conn.execute("PRAGMA table_info(retirement_people)")}
    if "pre_medicare_health_monthly" not in people_columns:
        conn.execute(
            "ALTER TABLE retirement_people "
            "ADD COLUMN pre_medicare_health_monthly REAL NOT NULL DEFAULT 0"
        )


def _migrate_retirement_healthcare_columns(conn: sqlite3.Connection) -> None:
    """Add post-65 Medicare and long-term care columns to older databases."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(retirement_assumptions)")}
    for name, ddl in [
        ("ltc_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ("ltc_annual_cost", "REAL NOT NULL DEFAULT 85000"),
        ("ltc_duration_years", "INTEGER NOT NULL DEFAULT 2"),
    ]:
        if name not in columns:
            conn.execute(f"ALTER TABLE retirement_assumptions ADD COLUMN {name} {ddl}")
    people_columns = {row["name"] for row in conn.execute("PRAGMA table_info(retirement_people)")}
    if "medicare_monthly" not in people_columns:
        conn.execute(
            "ALTER TABLE retirement_people ADD COLUMN medicare_monthly REAL NOT NULL DEFAULT 0"
        )


def _migrate_retirement_tax_detail_columns(conn: sqlite3.Connection) -> None:
    """Add dividend yield and senior bonus deduction columns to older databases."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(retirement_assumptions)")}
    for name, ddl in [
        ("taxable_dividend_yield_pct", "REAL NOT NULL DEFAULT 1.5"),
        ("senior_bonus_deduction_enabled", "INTEGER NOT NULL DEFAULT 0"),
    ]:
        if name not in columns:
            conn.execute(f"ALTER TABLE retirement_assumptions ADD COLUMN {name} {ddl}")


def _migrate_retirement_people(conn: sqlite3.Connection) -> None:
    """Seed retirement_people from the legacy single-person assumptions row.

    The old row's current_age / retirement_age / monthly_contribution become
    Shaka's (all contributions pretax, as the old model assumed). Candy gets
    the same ages and no contributions, marked reviewed=0 so the UI asks for
    her real numbers. No-op once any person exists or with no legacy row.
    """
    if conn.execute("SELECT 1 FROM retirement_people LIMIT 1").fetchone():
        return
    row = conn.execute("SELECT * FROM retirement_assumptions ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return
    birth_year = datetime.now().year - row["current_age"]
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    for name, contrib, reviewed in [
        ("Shaka", row["monthly_contribution"], 1),
        ("Candy", 0.0, 0),
    ]:
        conn.execute(
            "INSERT INTO retirement_people (name, birth_year, retirement_age, "
            "contrib_pretax_monthly, reviewed, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (name, birth_year, row["retirement_age"], contrib, reviewed, now),
        )


def _migrate_sessions_last_active_at(conn: sqlite3.Connection) -> None:
    """Add sessions.last_active_at (sliding idle-timeout clock) to older databases.

    Backfills existing rows with created_at so pre-migration sessions get a
    sane idle baseline instead of being instantly idle-expired as NULL/epoch.
    Same PRAGMA-check pattern as _migrate_accounts_aliases: no-op for fresh
    databases (SCHEMA already includes the column) and for databases already
    migrated.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}
    if "last_active_at" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN last_active_at TEXT")
        conn.execute("UPDATE sessions SET last_active_at = created_at WHERE last_active_at IS NULL")


def _migrate_rental_config_columns(conn: sqlite3.Connection) -> None:
    """Add cash_invested, auto_link_transactions, and property_address to rental_config."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(rental_config)")}
    if "cash_invested" not in columns:
        conn.execute("ALTER TABLE rental_config ADD COLUMN cash_invested REAL DEFAULT NULL")
    if "auto_link_transactions" not in columns:
        conn.execute(
            "ALTER TABLE rental_config ADD COLUMN auto_link_transactions INTEGER NOT NULL DEFAULT 1"
        )
    if "property_address" not in columns:
        conn.execute("ALTER TABLE rental_config ADD COLUMN property_address TEXT DEFAULT NULL")


ASSET_CLASS_ORDER: tuple[str, ...] = (
    "us_stocks",
    "intl_stocks",
    "bonds",
    "cash",
    "real_estate",
    "single_stock",
    "other",
)

ASSET_CLASS_LABELS: dict[str, str] = {
    "us_stocks": "US Stocks",
    "intl_stocks": "International Stocks",
    "bonds": "Bonds",
    "cash": "Cash & Money Market",
    "real_estate": "Real Estate / REITs",
    "single_stock": "Single Stock",
    "other": "Other",
}

UNCLASSIFIED_ASSET_CLASS = "unclassified"
UNCLASSIFIED_LABEL = "Unclassified"

BUILTIN_FUND_METADATA: dict[str, dict[str, object]] = {
    # us_stocks (35)
    "VOO": {"name": "Vanguard S&P 500 ETF", "asset_class": "us_stocks", "expense_ratio": 0.03},
    "VTI": {
        "name": "Vanguard Total Stock Market ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.03,
    },
    "VUG": {"name": "Vanguard Growth ETF", "asset_class": "us_stocks", "expense_ratio": 0.04},
    "VTV": {"name": "Vanguard Value ETF", "asset_class": "us_stocks", "expense_ratio": 0.04},
    "VIG": {
        "name": "Vanguard Dividend Appreciation ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.06,
    },
    "VYM": {
        "name": "Vanguard High Dividend Yield ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.06,
    },
    "VB": {"name": "Vanguard Small-Cap ETF", "asset_class": "us_stocks", "expense_ratio": 0.05},
    "VO": {"name": "Vanguard Mid-Cap ETF", "asset_class": "us_stocks", "expense_ratio": 0.04},
    "VXF": {
        "name": "Vanguard Extended Market ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.06,
    },
    "VBR": {
        "name": "Vanguard Small-Cap Value ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.07,
    },
    "VFIAX": {
        "name": "Vanguard 500 Index Fund Admiral",
        "asset_class": "us_stocks",
        "expense_ratio": 0.04,
    },
    "VTSAX": {
        "name": "Vanguard Total Stock Market Index Admiral",
        "asset_class": "us_stocks",
        "expense_ratio": 0.04,
    },
    "VIGAX": {
        "name": "Vanguard Growth Index Fund Admiral",
        "asset_class": "us_stocks",
        "expense_ratio": 0.05,
    },
    "VVIAX": {
        "name": "Vanguard Value Index Fund Admiral",
        "asset_class": "us_stocks",
        "expense_ratio": 0.05,
    },
    "SPY": {"name": "SPDR S&P 500 ETF Trust", "asset_class": "us_stocks", "expense_ratio": 0.09},
    "SPLG": {
        "name": "SPDR Portfolio S&P 500 ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.02,
    },
    "IVV": {
        "name": "iShares Core S&P 500 ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.03,
    },
    "ITOT": {
        "name": "iShares Core S&P Total U.S. Stock Market ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.03,
    },
    "QQQ": {"name": "Invesco QQQ Trust", "asset_class": "us_stocks", "expense_ratio": 0.20},
    "QQQM": {
        "name": "Invesco NASDAQ 100 ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.15,
    },
    "SCHD": {
        "name": "Schwab U.S. Dividend Equity ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.06,
    },
    "SCHB": {
        "name": "Schwab U.S. Broad Market ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.03,
    },
    "SCHX": {
        "name": "Schwab U.S. Large-Cap ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.03,
    },
    "SCHG": {
        "name": "Schwab U.S. Large-Cap Growth ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.04,
    },
    "IWM": {
        "name": "iShares Russell 2000 ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.19,
    },
    "IWF": {
        "name": "iShares Russell 1000 Growth ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.19,
    },
    "IWD": {
        "name": "iShares Russell 1000 Value ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.19,
    },
    "DIA": {
        "name": "SPDR Dow Jones Industrial Average ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.16,
    },
    "AVUV": {
        "name": "Avantis U.S. Small Cap Value ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.25,
    },
    "FXAIX": {
        "name": "Fidelity 500 Index Fund",
        "asset_class": "us_stocks",
        "expense_ratio": 0.015,
    },
    "FSKAX": {
        "name": "Fidelity Total Market Index Fund",
        "asset_class": "us_stocks",
        "expense_ratio": 0.015,
    },
    "FZROX": {
        "name": "Fidelity ZERO Total Market Index Fund",
        "asset_class": "us_stocks",
        "expense_ratio": 0.00,
    },
    "FNILX": {
        "name": "Fidelity ZERO Large Cap Index Fund",
        "asset_class": "us_stocks",
        "expense_ratio": 0.00,
    },
    "SWPPX": {
        "name": "Schwab S&P 500 Index Fund",
        "asset_class": "us_stocks",
        "expense_ratio": 0.02,
    },
    "SWTSX": {
        "name": "Schwab Total Stock Market Index Fund",
        "asset_class": "us_stocks",
        "expense_ratio": 0.03,
    },
    # intl_stocks (17)
    "VXUS": {
        "name": "Vanguard Total International Stock ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.07,
    },
    "VTIAX": {
        "name": "Vanguard Total International Stock Index Admiral",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.11,
    },
    "VEA": {
        "name": "Vanguard FTSE Developed Markets ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.06,
    },
    "VWO": {
        "name": "Vanguard FTSE Emerging Markets ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.08,
    },
    "VEU": {
        "name": "Vanguard FTSE All-World ex-US ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.07,
    },
    "IXUS": {
        "name": "iShares Core MSCI Total International Stock ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.07,
    },
    "IEFA": {
        "name": "iShares Core MSCI EAFE ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.07,
    },
    "IEMG": {
        "name": "iShares Core MSCI Emerging Markets ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.09,
    },
    "EFA": {
        "name": "iShares MSCI EAFE ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.32,
    },
    "EEM": {
        "name": "iShares MSCI Emerging Markets ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.70,
    },
    "SCHF": {
        "name": "Schwab International Equity ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.06,
    },
    "SCHE": {
        "name": "Schwab Emerging Markets Equity ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.11,
    },
    "FSPSX": {
        "name": "Fidelity International Index Fund",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.035,
    },
    "FTIHX": {
        "name": "Fidelity Total International Index Fund",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.06,
    },
    "FZILX": {
        "name": "Fidelity ZERO International Index Fund",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.00,
    },
    "SWISX": {
        "name": "Schwab International Index Fund",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.06,
    },
    "VWCE": {
        "name": "Vanguard FTSE All-World UCITS ETF",
        "asset_class": "intl_stocks",
        "expense_ratio": 0.22,
    },
    # bonds (23)
    "BND": {
        "name": "Vanguard Total Bond Market ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.03,
    },
    "VBTLX": {
        "name": "Vanguard Total Bond Market Index Admiral",
        "asset_class": "bonds",
        "expense_ratio": 0.05,
    },
    "BNDX": {
        "name": "Vanguard Total International Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.07,
    },
    "BSV": {
        "name": "Vanguard Short-Term Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    "BIV": {
        "name": "Vanguard Intermediate-Term Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    "BLV": {
        "name": "Vanguard Long-Term Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    "VGSH": {
        "name": "Vanguard Short-Term Treasury ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    "VGIT": {
        "name": "Vanguard Intermediate-Term Treasury ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    "VGLT": {
        "name": "Vanguard Long-Term Treasury ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    "VTIP": {
        "name": "Vanguard Short-Term Inflation-Protected Securities ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    "VCIT": {
        "name": "Vanguard Intermediate-Term Corporate Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    "VTEB": {
        "name": "Vanguard Tax-Exempt Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.05,
    },
    "AGG": {
        "name": "iShares Core U.S. Aggregate Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.03,
    },
    "TLT": {
        "name": "iShares 20+ Year Treasury Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.15,
    },
    "IEF": {
        "name": "iShares 7-10 Year Treasury Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.15,
    },
    "SHY": {
        "name": "iShares 1-3 Year Treasury Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.15,
    },
    "TIP": {
        "name": "iShares TIPS Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.19,
    },
    "LQD": {
        "name": "iShares iBoxx $ Investment Grade Corporate Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.14,
    },
    "HYG": {
        "name": "iShares iBoxx $ High Yield Corporate Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.49,
    },
    "MUB": {
        "name": "iShares National Muni Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.07,
    },
    "SCHZ": {
        "name": "Schwab U.S. Aggregate Bond ETF",
        "asset_class": "bonds",
        "expense_ratio": 0.03,
    },
    "FXNAX": {
        "name": "Fidelity U.S. Bond Index Fund",
        "asset_class": "bonds",
        "expense_ratio": 0.025,
    },
    "SWAGX": {
        "name": "Schwab U.S. Aggregate Bond Index Fund",
        "asset_class": "bonds",
        "expense_ratio": 0.04,
    },
    # cash (11)
    "SGOV": {
        "name": "iShares 0-3 Month Treasury Bond ETF",
        "asset_class": "cash",
        "expense_ratio": 0.09,
    },
    "BIL": {
        "name": "SPDR Bloomberg 1-3 Month T-Bill ETF",
        "asset_class": "cash",
        "expense_ratio": 0.14,
    },
    "SHV": {
        "name": "iShares Short Treasury Bond ETF",
        "asset_class": "cash",
        "expense_ratio": 0.15,
    },
    "USFR": {
        "name": "WisdomTree Floating Rate Treasury Fund",
        "asset_class": "cash",
        "expense_ratio": 0.15,
    },
    "VMFXX": {
        "name": "Vanguard Federal Money Market Fund",
        "asset_class": "cash",
        "expense_ratio": 0.11,
    },
    "VUSXX": {
        "name": "Vanguard Treasury Money Market Fund",
        "asset_class": "cash",
        "expense_ratio": 0.09,
    },
    "SPAXX": {
        "name": "Fidelity Government Money Market Fund",
        "asset_class": "cash",
        "expense_ratio": 0.42,
    },
    "FDLXX": {
        "name": "Fidelity Treasury Only Money Market Fund",
        "asset_class": "cash",
        "expense_ratio": 0.42,
    },
    "SWVXX": {
        "name": "Schwab Value Advantage Money Fund",
        "asset_class": "cash",
        "expense_ratio": 0.34,
    },
    "SNSXX": {
        "name": "Schwab U.S. Treasury Money Fund",
        "asset_class": "cash",
        "expense_ratio": 0.34,
    },
    "SPRXX": {
        "name": "Fidelity Money Market Fund",
        "asset_class": "cash",
        "expense_ratio": 0.42,
    },
    # real_estate (6)
    "VNQ": {
        "name": "Vanguard Real Estate ETF",
        "asset_class": "real_estate",
        "expense_ratio": 0.13,
    },
    "VGSLX": {
        "name": "Vanguard Real Estate Index Fund Admiral",
        "asset_class": "real_estate",
        "expense_ratio": 0.13,
    },
    "VNQI": {
        "name": "Vanguard Global ex-U.S. Real Estate ETF",
        "asset_class": "real_estate",
        "expense_ratio": 0.12,
    },
    "SCHH": {
        "name": "Schwab U.S. REIT ETF",
        "asset_class": "real_estate",
        "expense_ratio": 0.07,
    },
    "IYR": {
        "name": "iShares U.S. Real Estate ETF",
        "asset_class": "real_estate",
        "expense_ratio": 0.39,
    },
    "XLRE": {
        "name": "Real Estate Select Sector SPDR Fund",
        "asset_class": "real_estate",
        "expense_ratio": 0.09,
    },
}


def lookup_fund_metadata(symbol: str) -> Optional[dict[str, object]]:
    """Return built-in offline metadata for a ticker symbol, or None."""
    key = (symbol or "").strip().upper()
    if not key:
        return None
    meta = BUILTIN_FUND_METADATA.get(key)
    return dict(meta) if meta is not None else None


def _migrate_holdings_metadata(conn: sqlite3.Connection) -> None:
    """Add asset_class and expense_ratio columns to holdings with a one-time backfill."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(holdings)")}
    added_asset_class = False
    added_expense_ratio = False
    if "asset_class" not in columns:
        conn.execute("ALTER TABLE holdings ADD COLUMN asset_class TEXT DEFAULT NULL")
        added_asset_class = True
    if "expense_ratio" not in columns:
        conn.execute("ALTER TABLE holdings ADD COLUMN expense_ratio REAL DEFAULT NULL")
        added_expense_ratio = True
    if added_asset_class or added_expense_ratio:
        rows = conn.execute(
            "SELECT id, symbol, asset_class, expense_ratio FROM holdings"
        ).fetchall()
        for row in rows:
            meta = lookup_fund_metadata(row["symbol"])
            if not meta:
                continue
            new_cls = row["asset_class"] if row["asset_class"] is not None else meta["asset_class"]
            new_er = (
                row["expense_ratio"] if row["expense_ratio"] is not None else meta["expense_ratio"]
            )
            if new_cls != row["asset_class"] or new_er != row["expense_ratio"]:
                conn.execute(
                    "UPDATE holdings SET asset_class = ?, expense_ratio = ? WHERE id = ?",
                    (new_cls, new_er, row["id"]),
                )


def _migrate_retirement_rental_columns(conn: sqlite3.Connection) -> None:
    """Add net rental income retirement assumption columns to older databases.

    Same PRAGMA-check pattern as _migrate_retirement_drawdown_columns:
    idempotent no-op for fresh and already-migrated databases. Existing rows
    keep include_rental_income as NULL so the app auto-enables when net rental
    cash flow is positive.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(retirement_assumptions)")}
    for name, ddl in [
        ("include_rental_income", "INTEGER DEFAULT NULL"),
        ("rental_income_source", "TEXT NOT NULL DEFAULT 'configured_run_rate'"),
        ("rental_income_growth_pct", "REAL DEFAULT NULL"),
        ("rental_taxable_pct", "REAL NOT NULL DEFAULT 100.0"),
        ("rental_income_end_age", "INTEGER DEFAULT NULL"),
    ]:
        if name not in columns:
            conn.execute(f"ALTER TABLE retirement_assumptions ADD COLUMN {name} {ddl}")


def _migrate_retirement_bond_tent_columns(conn: sqlite3.Connection) -> None:
    """Add optional bond-tent retirement assumption columns to older databases.

    Same PRAGMA-check pattern as _migrate_retirement_rental_columns:
    idempotent no-op for fresh and already-migrated databases.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(retirement_assumptions)")}
    for name, ddl in [
        ("bond_tent_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ("bond_tent_sleeve_type", "TEXT NOT NULL DEFAULT 'treasury_ladder'"),
        ("bond_tent_years_before", "INTEGER NOT NULL DEFAULT 5"),
        ("bond_tent_years_after", "INTEGER NOT NULL DEFAULT 10"),
        ("bond_tent_peak_shift_pct", "REAL NOT NULL DEFAULT 40.0"),
        ("bond_tent_bond_return_pct", "REAL NOT NULL DEFAULT 4.0"),
        ("bond_tent_tips_real_yield_pct", "REAL NOT NULL DEFAULT 2.0"),
        ("bond_tent_bond_volatility_pct", "REAL NOT NULL DEFAULT 2.0"),
        ("bond_tent_state_tax_exempt", "INTEGER NOT NULL DEFAULT 1"),
    ]:
        if name not in columns:
            conn.execute(f"ALTER TABLE retirement_assumptions ADD COLUMN {name} {ddl}")


def _migrate_categories_rollover(conn: sqlite3.Connection) -> None:
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(categories)")}
    if "rollover_enabled" not in columns:
        conn.execute(
            "ALTER TABLE categories ADD COLUMN rollover_enabled INTEGER NOT NULL DEFAULT 0"
        )


def init_db(seed_users: bool = True) -> None:
    """Create all tables (if they do not already exist), run migrations, and seed default categories.

    When ``seed_users=False`` (used when migrating a freshly restored database),
    forward schema migrations and default category seeding still run, while the
    ``users`` table is never written to.
    """
    with get_db() as conn:
        conn.executescript(SCHEMA)
        _migrate_categories_rollover(conn)
        _migrate_accounts_type_check(conn)
        _migrate_accounts_aliases(conn)
        _migrate_accounts_tax_treatment(conn)
        _migrate_accounts_type_check_insurance(conn)
        # beneficiary must be added AFTER the insurance rebuild (whose
        # accounts_new predates the column and would drop it) and BEFORE the
        # 529 rebuild (whose accounts_new copies it).
        _migrate_accounts_beneficiary(conn)
        _migrate_accounts_type_check_529(conn)
        _migrate_accounts_currency(conn)
        _migrate_insurance_policies_disability(conn)
        _migrate_retirement_effective_tax_rate(conn)
        _migrate_retirement_drawdown_columns(conn)
        _migrate_retirement_healthcare_columns(conn)
        _migrate_retirement_tax_detail_columns(conn)
        _migrate_retirement_rental_columns(conn)
        _migrate_retirement_bond_tent_columns(conn)
        _migrate_retirement_people(conn)
        _migrate_sessions_last_active_at(conn)
        _migrate_rental_config_columns(conn)
        _migrate_holdings_metadata(conn)
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for currency, rate_to_usd in DEFAULT_FX_RATES:
            conn.execute(
                "INSERT OR IGNORE INTO fx_rates (currency, rate_to_usd, source, updated_at) "
                "VALUES (?, ?, 'default', ?)",
                (currency, rate_to_usd, now_utc),
            )
        existing = {row["name"] for row in conn.execute("SELECT name FROM categories")}
        for name, is_income in DEFAULT_CATEGORIES:
            if name not in existing:
                conn.execute(
                    "INSERT INTO categories (name, is_income) VALUES (?, ?)",
                    (name, is_income),
                )
        if seed_users:
            _seed_users(conn)


def _seed_users(conn: sqlite3.Connection) -> None:
    """Seed shaka/candy user accounts on first run only.

    Initial passwords come from env vars (FINANCE_PIN_SHAKA / FINANCE_PIN_CANDY),
    set once in a local, gitignored .env file — never hardcoded, never committed.
    If a user already exists, this is a no-op for them (does not reset passwords).
    """
    from backend.auth import hash_password  # local import avoids a circular import at module load

    seeds = [
        ("shaka", "Shaka", os.environ.get("FINANCE_PIN_SHAKA")),
        ("candy", "Candy", os.environ.get("FINANCE_PIN_CANDY")),
    ]
    for username, display_name, password in seeds:
        exists = conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone()
        if exists or not password:
            continue
        password_hash, salt = hash_password(password)
        conn.execute(
            "INSERT INTO users (username, display_name, password_hash, salt, created_at) "
            "VALUES (?, ?, ?, ?, datetime('now'))",
            (username, display_name, password_hash, salt),
        )
