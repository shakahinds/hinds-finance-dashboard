"""FastAPI application for the Hinds Family Finance Dashboard backend."""

import csv
import io
import re
import sqlite3
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import openpyxl
import pdfplumber

from fastapi import Cookie, Depends, FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from backend.auth import authenticate, create_session, delete_session, get_session_user
from backend.database import get_connection, init_db

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%d/%m/%Y",
    "%m-%d-%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%b %d, %Y",
    "%B %d, %Y",
)


def normalize_date(raw: str) -> str:
    """Parse a bank-export date string into ISO YYYY-MM-DD.

    Bank/credit-card CSV exports use wildly inconsistent date formats
    (MM/DD/YYYY is most common in the US, but not universal). All month
    filters in this API compare against ISO-formatted dates, so every
    imported date must be normalized at import time, not left as the
    raw string from the file.
    """
    raw = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {raw!r}")


# ---------------------------------------------------------------------------
# Lifespan / app setup
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Hinds Family Finance Dashboard API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def serve_dashboard():
    """Serve the single-page frontend."""
    return FileResponse(FRONTEND_DIR / "index.html")


# Paths reachable without a valid session: the page shell itself, the login
# endpoint, and FastAPI's own docs/openapi (handy for local debugging).
_AUTH_EXEMPT_PATHS = {"/", "/api/auth/login", "/docs", "/openapi.json", "/redoc"}


@app.middleware("http")
async def require_session(request: Request, call_next):
    if request.url.path not in _AUTH_EXEMPT_PATHS and request.url.path.startswith("/api/"):
        token = request.cookies.get("session_token")
        conn = get_connection()
        try:
            username = get_session_user(conn, token)
            conn.commit()  # persists a lazily-expired session cleanup, if any
        finally:
            conn.close()
        if username is None:
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})
        request.state.username = username
    return await call_next(request)


def get_db():
    """FastAPI dependency: yields a sqlite3 connection, commits on success, always closes."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class AccountIn(BaseModel):
    name: str
    type: str = Field(
        description="checking | savings | credit | investment | retirement | loan | real_estate | insurance | 529"
    )
    owner: Optional[str] = None
    aliases: Optional[str] = Field(
        None,
        description="Comma-separated identifying strings used by import account "
        'detection, e.g. "Metro,...1111,Checking"',
    )
    tax_treatment: Optional[str] = Field(
        None, description="pretax | roth | taxable | n/a (null = not yet classified)"
    )
    beneficiary: Optional[str] = Field(
        None,
        description="Named beneficiary the account is FOR (529 plans: the "
        "child), distinct from owner (the adult who legally owns it) and from "
        "insurance_policies.beneficiary (payout recipient on death)",
    )


class AccountOut(AccountIn):
    id: int


class AccountPatch(BaseModel):
    """Partial update for an account; only provided fields are changed."""

    name: Optional[str] = None
    type: Optional[str] = None
    owner: Optional[str] = None
    aliases: Optional[str] = None
    tax_treatment: Optional[str] = None
    beneficiary: Optional[str] = None


class CategoryIn(BaseModel):
    name: str
    is_income: bool = False


class CategoryOut(CategoryIn):
    id: int


class CategoryRuleIn(BaseModel):
    keyword: str
    category_id: int


class CategoryRuleOut(CategoryRuleIn):
    id: int


class TransactionOut(BaseModel):
    id: int
    account_id: int
    date: str
    description: str
    amount: float
    category: Optional[str] = None
    import_batch_id: Optional[str] = None


class TransactionPatch(BaseModel):
    category: str


class TransactionIn(BaseModel):
    account_id: int
    date: str = Field(description="YYYY-MM-DD")
    description: str
    amount: float = Field(description="Positive = income/rent received, negative = expense")
    category: Optional[str] = None


class RentalConfigIn(BaseModel):
    account_id: int
    monthly_rent: Optional[float] = None
    purchase_price: Optional[float] = None
    notes: Optional[str] = None


class RentalConfigOut(RentalConfigIn):
    id: int


class ImportResult(BaseModel):
    import_batch_id: str
    rows_imported: int
    rows_skipped: int
    account_id: int


class PdfImportResult(ImportResult):
    warnings: list[str] = []


class HoldingOut(BaseModel):
    id: int
    account_id: int
    symbol: str
    description: Optional[str] = None
    shares: Optional[float] = None
    price: Optional[float] = None
    value: Optional[float] = None
    as_of_date: str
    import_batch_id: Optional[str] = None


class BudgetIn(BaseModel):
    category_id: int
    month: str = Field(description="YYYY-MM")
    amount: float


class BudgetOut(BudgetIn):
    id: int
    category_name: Optional[str] = None


class NetWorthSnapshotIn(BaseModel):
    month: str = Field(description="YYYY-MM")
    account_id: int
    balance: float


class NetWorthSnapshotOut(NetWorthSnapshotIn):
    id: int
    account_name: Optional[str] = None
    account_type: Optional[str] = None


class RetirementAssumptionsIn(BaseModel):
    current_balance: Optional[float] = Field(
        None,
        description="Manual fallback only — ignored (derived from linked account "
        "buckets) whenever any retirement/investment account exists.",
    )
    monthly_contribution: float
    annual_return_pct: float
    current_age: int
    retirement_age: int
    effective_tax_rate_pct: float = Field(
        22.0,
        description="Effective tax rate applied ONLY to the supplementary "
        "after-tax pretax display figure, never the nominal projection.",
    )


class RetirementProjectionYear(BaseModel):
    year: int
    age: int
    balance: float
    pretax_balance: float
    roth_balance: float
    pretax_balance_after_tax: float


class RetirementAssumptionsOut(RetirementAssumptionsIn):
    id: int
    updated_at: str
    current_balance: float
    balance_derived: bool
    pretax_total: float
    roth_total: float
    taxable_investable_total: float
    rmd_age: int
    years_until_rmd: int
    projection: list[RetirementProjectionYear] = []


class ContributionSourceEntry(BaseModel):
    source_name: str
    balance: float
    tax_bucket: str  # 'pretax' | 'roth'


class RetirementAccountEntry(BaseModel):
    id: int
    name: str
    tax_treatment: Optional[str] = None
    owner: Optional[str] = None
    balance: Optional[float] = None
    needs_snapshot: bool
    # Tax-bucket split for this account. For plain accounts this is just the
    # whole balance assigned by tax_treatment; for accounts with contribution
    # source rows it is the sum of the latest month's pretax/roth source rows.
    pretax_balance: float = 0.0
    roth_balance: float = 0.0
    has_source_breakdown: bool = False
    sources: list[ContributionSourceEntry] = []


class RetirementAccountsOut(BaseModel):
    accounts: list[RetirementAccountEntry]
    pretax_total: float
    roth_total: float
    taxable_investable_total: float
    has_linked_accounts: bool


class EquityGrantEntry(BaseModel):
    id: int
    award_year: int
    grant_price: float
    vested_quantity: float
    unvested_quantity: float
    current_value: float
    vested_value: float
    unvested_value: float
    next_vest_date: Optional[str] = None
    as_of_date: str


class EquityGrantAccount(BaseModel):
    account_id: int
    account_name: str
    grants: list[EquityGrantEntry]


class EquityGrantsSummary(BaseModel):
    total_vested_value: float
    total_unvested_value: float
    next_vest_date: Optional[str] = None


class EquityGrantsOut(BaseModel):
    accounts: list[EquityGrantAccount]
    summary: EquityGrantsSummary


class InsurancePolicyEntry(BaseModel):
    id: int
    policy_number: str
    insured_name: str
    policy_type: str  # 'term' | 'whole_life' | 'disability'
    # Death benefit / coverage — NEVER a net-worth asset. Null for disability
    # policies (no lump sum); required for term/whole_life at the application
    # layer, not via DB CHECK.
    face_amount: Optional[float] = None
    # Disability (LTD) income-replacement benefit per month; null otherwise.
    monthly_benefit: Optional[float] = None
    beneficiary: Optional[str] = None
    annual_premium: Optional[float] = None
    effective_date: Optional[str] = None
    status: Optional[str] = None
    as_of_date: str


class InsurancePolicyAccount(BaseModel):
    account_id: int
    account_name: str
    # Latest net_worth_snapshot balance on this insurance account. This is the
    # ONLY insurance figure that is a real net-worth asset (whole-life cash
    # value); 0.0 for term-only accounts that have no snapshots.
    cash_value: float
    policies: list[InsurancePolicyEntry]


class InsurancePoliciesSummary(BaseModel):
    total_term_coverage: float
    total_whole_life_coverage: float
    total_whole_life_cash_value: float
    # Disability is monthly income replacement, not lump-sum coverage, so it
    # gets its own figure and never mixes into the coverage totals above.
    total_disability_monthly_benefit: float


class InsurancePoliciesOut(BaseModel):
    accounts: list[InsurancePolicyAccount]
    summary: InsurancePoliciesSummary


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def row_to_dict(row: sqlite3.Row) -> dict:
    return dict(row) if row is not None else {}


def auto_categorize(conn: sqlite3.Connection, description: str) -> Optional[str]:
    """Return the category name matched by the first category_rule keyword found
    (case-insensitive) in the transaction description, or None if no rule matches."""
    desc_lower = description.lower()
    rules = conn.execute(
        """
        SELECT cr.keyword AS keyword, c.name AS category_name
        FROM category_rules cr
        JOIN categories c ON c.id = cr.category_id
        ORDER BY cr.id
        """
    ).fetchall()
    for rule in rules:
        if rule["keyword"].lower() in desc_lower:
            return rule["category_name"]
    return None


# IRS Required Minimum Distribution age for pre-tax accounts (SECURE 2.0;
# moving to 75 for younger cohorts, but 73 is correct for this household).
RMD_AGE = 73


def compute_projection(
    pretax_total: float,
    roth_total: float,
    taxable_total: float,
    monthly_contribution: float,
    annual_return_pct: float,
    current_age: int,
    retirement_age: int,
    effective_tax_rate_pct: float = 22.0,
) -> list[dict]:
    """Deterministic year-by-year compound growth projection, tax-aware at a
    basic level: pretax/roth/taxable grow as three separate buckets at the SAME
    annual_return_pct (deliberately no per-bucket return rates).

    Each year: 12 monthly contributions are added (to the pretax bucket, where
    this family's ongoing 401k contributions actually go), and growth is
    compounded monthly using annual_return_pct / 12.

    pretax_balance_after_tax is a supplementary DISPLAY figure only
    (pretax * (1 - effective_tax_rate_pct/100)); it never feeds back into the
    nominal balance math.
    """
    projection: list[dict] = []
    pretax, roth, taxable = pretax_total, roth_total, taxable_total
    monthly_rate = (annual_return_pct / 100.0) / 12.0
    after_tax_factor = 1 - effective_tax_rate_pct / 100.0
    this_year = datetime.utcnow().year

    def year_entry(i: int) -> dict:
        return {
            "year": this_year + i,
            "age": current_age + i,
            "balance": round(pretax + roth + taxable, 2),
            "pretax_balance": round(pretax, 2),
            "roth_balance": round(roth, 2),
            "pretax_balance_after_tax": round(pretax * after_tax_factor, 2),
        }

    years_to_project = max(retirement_age - current_age, 0)
    projection.append(year_entry(0))

    for i in range(1, years_to_project + 1):
        for _ in range(12):
            pretax = pretax * (1 + monthly_rate) + monthly_contribution
            roth = roth * (1 + monthly_rate)
            taxable = taxable * (1 + monthly_rate)
        projection.append(year_entry(i))

    return projection


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

class LoginIn(BaseModel):
    username: str
    password: str


class LoginOut(BaseModel):
    username: str
    display_name: str


@app.post("/api/auth/login", response_model=LoginOut)
def login(credentials: LoginIn, response: Response, conn: sqlite3.Connection = Depends(get_db)):
    if not authenticate(conn, credentials.username, credentials.password):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token = create_session(conn, credentials.username)
    user = conn.execute(
        "SELECT display_name FROM users WHERE username = ?", (credentials.username,)
    ).fetchone()
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 14,  # 2 weeks, matches backend.auth.SESSION_TTL_HOURS
    )
    return LoginOut(username=credentials.username, display_name=user["display_name"])


@app.post("/api/auth/logout")
def logout(
    response: Response,
    session_token: Optional[str] = Cookie(None),
    conn: sqlite3.Connection = Depends(get_db),
):
    delete_session(conn, session_token)
    response.delete_cookie("session_token")
    return {"status": "ok"}


@app.get("/api/auth/me")
def whoami(request: Request):
    return {"username": getattr(request.state, "username", None)}


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

@app.get("/api/accounts", response_model=list[AccountOut])
def list_accounts(conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute("SELECT * FROM accounts ORDER BY name").fetchall()
    return [AccountOut(**row_to_dict(r)) for r in rows]


_VALID_ACCOUNT_TYPES = {
    "checking", "savings", "credit", "investment", "retirement", "loan", "real_estate",
    "insurance", "529",
}

# Tax treatment buckets (see DESIGN_retirement_and_tax_treatment.md):
#   pretax  — Traditional 401(k)/IRA/Rollover IRA: RMDs at 73, withdrawals
#             taxed as ordinary income.
#   roth    — Roth IRA/401(k): no RMDs, qualified withdrawals tax-free.
#   taxable — brokerage/checking/savings: gains/dividends taxed as realized.
#   n/a     — real estate/credit/loan: not a withdrawable retirement asset.
_VALID_TAX_TREATMENTS = {"pretax", "roth", "taxable", "n/a"}


def _validate_tax_treatment(value: Optional[str]) -> None:
    if value is not None and value not in _VALID_TAX_TREATMENTS:
        raise HTTPException(
            status_code=400,
            detail=f"tax_treatment must be one of {sorted(_VALID_TAX_TREATMENTS)} or null",
        )


@app.post("/api/accounts", response_model=AccountOut)
def create_account(account: AccountIn, conn: sqlite3.Connection = Depends(get_db)):
    if account.type not in _VALID_ACCOUNT_TYPES:
        raise HTTPException(
            status_code=400, detail=f"type must be one of {sorted(_VALID_ACCOUNT_TYPES)}"
        )
    _validate_tax_treatment(account.tax_treatment)
    cur = conn.execute(
        "INSERT INTO accounts (name, type, owner, aliases, tax_treatment, beneficiary)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            account.name,
            account.type,
            account.owner,
            account.aliases,
            account.tax_treatment,
            account.beneficiary,
        ),
    )
    row = conn.execute("SELECT * FROM accounts WHERE id = ?", (cur.lastrowid,)).fetchone()
    return AccountOut(**row_to_dict(row))


@app.get("/api/accounts/missing-snapshot", response_model=list[AccountOut])
def list_accounts_missing_snapshot(conn: sqlite3.Connection = Depends(get_db)):
    """Accounts with ZERO net worth snapshots on file.

    Drives the frontend's "complete your net worth" nudge banner: any account
    listed here is invisible to historical net-worth math until a snapshot is
    logged for it.
    """
    rows = conn.execute(
        """
        SELECT a.* FROM accounts a
        WHERE NOT EXISTS (
            SELECT 1 FROM net_worth_snapshots n WHERE n.account_id = a.id
        )
        ORDER BY a.name
        """
    ).fetchall()
    return [AccountOut(**row_to_dict(r)) for r in rows]


@app.patch("/api/accounts/{account_id}", response_model=AccountOut)
def update_account(
    account_id: int, patch: AccountPatch, conn: sqlite3.Connection = Depends(get_db)
):
    """Update name/type/owner/aliases on an existing account.

    Only fields present in the request body are changed; sending an explicit
    null clears that field (owner/aliases/tax_treatment/beneficiary only —
    name/type stay NOT NULL).
    """
    existing = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Account not found")

    updates = patch.model_dump(exclude_unset=True)
    if updates.get("name") is None and "name" in updates:
        raise HTTPException(status_code=400, detail="name cannot be null")
    if "type" in updates:
        if updates["type"] not in _VALID_ACCOUNT_TYPES:
            raise HTTPException(
                status_code=400, detail=f"type must be one of {sorted(_VALID_ACCOUNT_TYPES)}"
            )
    if "tax_treatment" in updates:
        _validate_tax_treatment(updates["tax_treatment"])
    if updates:
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        conn.execute(
            f"UPDATE accounts SET {set_clause} WHERE id = ?",
            (*updates.values(), account_id),
        )
    row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return AccountOut(**row_to_dict(row))


@app.delete("/api/accounts/{account_id}")
def delete_account(account_id: int, conn: sqlite3.Connection = Depends(get_db)):
    """Delete an account, but only if no financial data references it.

    The accounts table has ON DELETE CASCADE foreign keys, so an unguarded
    delete would silently wipe transactions/snapshots/holdings. Safety first:
    refuse with a 400 if anything still references the account.
    """
    existing = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Account not found")

    for table, label in (
        ("transactions", "transactions"),
        ("net_worth_snapshots", "net worth snapshots"),
        ("holdings", "holdings"),
    ):
        count = conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} WHERE account_id = ?", (account_id,)
        ).fetchone()["n"]
        if count:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot delete: {count} {label} reference this account",
            )

    conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

@app.get("/api/categories", response_model=list[CategoryOut])
def list_categories(conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute("SELECT * FROM categories ORDER BY name").fetchall()
    return [CategoryOut(id=r["id"], name=r["name"], is_income=bool(r["is_income"])) for r in rows]


@app.post("/api/categories", response_model=CategoryOut)
def create_category(category: CategoryIn, conn: sqlite3.Connection = Depends(get_db)):
    try:
        cur = conn.execute(
            "INSERT INTO categories (name, is_income) VALUES (?, ?)",
            (category.name, int(category.is_income)),
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="Category name already exists")
    row = conn.execute("SELECT * FROM categories WHERE id = ?", (cur.lastrowid,)).fetchone()
    return CategoryOut(id=row["id"], name=row["name"], is_income=bool(row["is_income"]))


# ---------------------------------------------------------------------------
# Category rules (used by auto-categorization on import)
# ---------------------------------------------------------------------------

@app.get("/api/category-rules", response_model=list[CategoryRuleOut])
def list_category_rules(conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute("SELECT * FROM category_rules ORDER BY keyword").fetchall()
    return [CategoryRuleOut(**row_to_dict(r)) for r in rows]


@app.post("/api/category-rules", response_model=CategoryRuleOut)
def create_category_rule(rule: CategoryRuleIn, conn: sqlite3.Connection = Depends(get_db)):
    category = conn.execute("SELECT id FROM categories WHERE id = ?", (rule.category_id,)).fetchone()
    if category is None:
        raise HTTPException(status_code=404, detail="category_id not found")
    cur = conn.execute(
        "INSERT INTO category_rules (keyword, category_id) VALUES (?, ?)",
        (rule.keyword, rule.category_id),
    )
    row = conn.execute("SELECT * FROM category_rules WHERE id = ?", (cur.lastrowid,)).fetchone()
    return CategoryRuleOut(**row_to_dict(row))


# ---------------------------------------------------------------------------
# Transaction imports (CSV / XLSX / PDF)
# ---------------------------------------------------------------------------

def _insert_transaction_rows(
    conn: sqlite3.Connection,
    account_id: int,
    batch_id: str,
    rows: list[dict],
) -> tuple[int, int]:
    """Insert transaction rows with validation + auto-categorization.

    Shared core of the CSV/XLSX/PDF importers. Each row is a dict with keys:
      - "date": raw date string (any format normalize_date accepts) or datetime/date
      - "description": raw description string
      - "amount": raw string (may contain $ and thousands commas) or numeric
      - "category": optional pre-assigned category name

    Rows failing validation (blank fields, unparseable date/amount) are skipped
    individually, never failing the whole import. Returns (imported, skipped).
    """
    imported = 0
    skipped = 0

    for row in rows:
        try:
            date_raw = row.get("date")
            if isinstance(date_raw, datetime):
                date_raw = date_raw.strftime("%Y-%m-%d")
            elif isinstance(date_raw, date):
                date_raw = date_raw.isoformat()
            tx_date_raw = str(date_raw).strip() if date_raw is not None else ""

            desc_raw = row.get("description")
            description = str(desc_raw).strip() if desc_raw is not None else ""

            amount_raw = row.get("amount")
            if isinstance(amount_raw, str):
                amount_str = amount_raw.strip().replace(",", "").replace("$", "")
            elif amount_raw is None:
                amount_str = ""
            else:
                amount_str = str(amount_raw)

            if not tx_date_raw or not description or not amount_str:
                skipped += 1
                continue
            tx_date = normalize_date(tx_date_raw)
            amount = float(amount_str)
        except (KeyError, ValueError, TypeError):
            skipped += 1
            continue

        category = row.get("category")
        if isinstance(category, str):
            category = category.strip() or None
        if not category:
            category = auto_categorize(conn, description)
        if not category:
            category = "Uncategorized"

        conn.execute(
            """
            INSERT INTO transactions (account_id, date, description, amount, category, import_batch_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (account_id, tx_date, description, amount, category, batch_id),
        )
        imported += 1

    return imported, skipped


@app.post("/api/import/csv", response_model=ImportResult)
def import_csv(
    file: UploadFile,
    account_id: int = Query(..., description="Account to attach imported transactions to"),
    date_column: str = Query("date", description="CSV header name for the transaction date"),
    description_column: str = Query("description", description="CSV header name for the description"),
    amount_column: str = Query("amount", description="CSV header name for the amount"),
    category_column: Optional[str] = Query(
        None, description="Optional CSV header name for an existing category column"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    # Sync `def` is still correct here (FastAPI runs it in a threadpool), but
    # thread-affinity is no longer load-bearing: get_connection() now opens
    # with check_same_thread=False, so this works regardless of which thread
    # Starlette's middleware stack happens to schedule it on.
    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")

    raw_bytes = file.file.read()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise HTTPException(status_code=400, detail="CSV file has no header row")

    missing = [
        col
        for col in (date_column, description_column, amount_column)
        if col not in reader.fieldnames
    ]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"CSV is missing expected column(s) {missing}. Found columns: {reader.fieldnames}",
        )

    batch_id = str(uuid.uuid4())
    rows = [
        {
            "date": raw_row.get(date_column),
            "description": raw_row.get(description_column),
            "amount": raw_row.get(amount_column),
            "category": raw_row.get(category_column) if category_column else None,
        }
        for raw_row in reader
    ]
    imported, skipped = _insert_transaction_rows(conn, account_id, batch_id, rows)

    return ImportResult(
        import_batch_id=batch_id,
        rows_imported=imported,
        rows_skipped=skipped,
        account_id=account_id,
    )


@app.post("/api/import/xlsx", response_model=ImportResult)
def import_xlsx(
    file: UploadFile,
    account_id: int = Query(..., description="Account to attach imported transactions to"),
    date_column: str = Query("date", description="Header name for the transaction date"),
    description_column: str = Query("description", description="Header name for the description"),
    amount_column: str = Query("amount", description="Header name for the amount"),
    category_column: Optional[str] = Query(
        None, description="Optional header name for an existing category column"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Import transactions from an .xlsx workbook (first sheet, first row = headers)."""
    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")

    raw_bytes = file.file.read()
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="File is not a valid .xlsx workbook")

    try:
        sheet = workbook.active
        row_iter = sheet.iter_rows(values_only=True)
        header_row = next(row_iter, None)
        if header_row is None:
            raise HTTPException(status_code=400, detail="XLSX file has no header row")
        headers = [str(h).strip() if h is not None else "" for h in header_row]

        missing = [
            col
            for col in (date_column, description_column, amount_column)
            if col not in headers
        ]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"XLSX is missing expected column(s) {missing}. Found columns: {headers}",
            )

        col_index = {name: i for i, name in enumerate(headers)}

        def cell(row: tuple, column: Optional[str]):
            if not column:
                return None
            idx = col_index.get(column)
            if idx is None or idx >= len(row):
                return None
            return row[idx]

        rows = [
            {
                "date": cell(raw_row, date_column),
                "description": cell(raw_row, description_column),
                "amount": cell(raw_row, amount_column),
                "category": cell(raw_row, category_column),
            }
            for raw_row in row_iter
        ]
    finally:
        workbook.close()

    batch_id = str(uuid.uuid4())
    imported, skipped = _insert_transaction_rows(conn, account_id, batch_id, rows)

    return ImportResult(
        import_batch_id=batch_id,
        rows_imported=imported,
        rows_skipped=skipped,
        account_id=account_id,
    )


# Matches a statement line: leading date token, description, trailing amount.
# Date: MM/DD[/YY[YY]], MM-DD[-YY[YY]], YYYY-MM-DD, or "Jan 15[, 2025]" style.
# Amount: optional $ sign, comma thousands separators, negative as leading
# minus or parentheses. Examples:
#   01/15/2025 STARBUCKS #1234 -$5.75
#   Jan 15 ACME PAYROLL $2,500.00
#   03/02 AMAZON.COM (129.99)
_PDF_LINE_RE = re.compile(
    r"""^\s*
    (?P<date>
        \d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?        # 01/15, 1-5-25, 01/15/2025
        | \d{4}-\d{1,2}-\d{1,2}                   # 2025-01-15
        | [A-Za-z]{3,9}\.?\s+\d{1,2}(?:,?\s+\d{4})?  # Jan 15 / January 15, 2025
    )
    \s+
    (?P<description>.+?)
    \s+
    (?P<neg_paren>\()?                            # ( for parenthesized negatives
    (?P<neg_minus>-)?\$?\s?(?P<amount>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)
    (?(neg_paren)\))                              # closing paren required if opened
    \s*$
    """,
    re.VERBOSE,
)


# Month-name lookup for statement-period parsing: full names, 3-letter
# abbreviations, and the odd 4-letter "Sept".
_MONTHS = {
    name.lower(): i
    for i, name in enumerate(
        ["January", "February", "March", "April", "May", "June", "July",
         "August", "September", "October", "November", "December"],
        start=1,
    )
}
_MONTHS.update({name[:3]: i for name, i in list(_MONTHS.items())})
_MONTHS["sept"] = 9

# Statement period headers, e.g.:
#   "January 1, 2024 to January 31, 2024"
#   "Dec 5, 2024 through Jan 4, 2025"
#   "12/05/2024 - 01/04/2025"
_PDF_PERIOD_NAMED_RE = re.compile(
    r"([A-Za-z]{3,9})\.?\s+\d{1,2},?\s+(\d{4})\s*(?:to|through|-|–)\s*"
    r"([A-Za-z]{3,9})\.?\s+\d{1,2},?\s+(\d{4})",
    re.IGNORECASE,
)
_PDF_PERIOD_NUMERIC_RE = re.compile(
    r"(\d{1,2})/\d{1,2}/(\d{4})\s*(?:to|through|-|–)\s*(\d{1,2})/\d{1,2}/(\d{4})",
    re.IGNORECASE,
)


def _extract_pdf_statement_period(text: str) -> Optional[tuple[int, int, int, int]]:
    """Find the statement's covered date range in extracted PDF text.

    Returns (start_month, start_year, end_month, end_year), or None if no
    recognizable range is present. Only the first match is used — statement
    period headers appear early in the document, before any transaction lines.
    """
    named = _PDF_PERIOD_NAMED_RE.search(text)
    if named:
        start_month = _MONTHS.get(named.group(1).lower())
        end_month = _MONTHS.get(named.group(3).lower())
        if start_month and end_month:
            return (start_month, int(named.group(2)), end_month, int(named.group(4)))
    numeric = _PDF_PERIOD_NUMERIC_RE.search(text)
    if numeric:
        start_month, end_month = int(numeric.group(1)), int(numeric.group(3))
        if 1 <= start_month <= 12 and 1 <= end_month <= 12:
            return (start_month, int(numeric.group(2)), end_month, int(numeric.group(4)))
    return None


def _year_for_line_month(
    line_month: int,
    statement_period: Optional[tuple[int, int, int, int]],
    default_year: int,
) -> int:
    """Pick the year for a year-less transaction line month.

    Statements spanning a year boundary (Dec 5, 2024 – Jan 4, 2025) contain
    December lines belonging to the START year and January lines belonging to
    the END year. Rule: a line whose month is >= the statement's start month
    belongs to the start year; otherwise (it wrapped past December) the end
    year. For single-year statements both branches give the same answer. With
    no period found, fall back to default_year (current year at import time).
    """
    if statement_period is None:
        return default_year
    start_month, start_year, _end_month, end_year = statement_period
    if start_year == end_year:
        return start_year
    return start_year if line_month >= start_month else end_year


def _parse_pdf_statement_line(
    line: str,
    default_year: int,
    statement_period: Optional[tuple[int, int, int, int]] = None,
) -> Optional[dict]:
    """Parse one statement text line into a {date, description, amount} dict.

    Returns None if the line doesn't look like a transaction. Dates without a
    year (e.g. "01/15" or "Jan 15") get a year appended so normalize_date can
    parse them: chosen from the statement's own covered period when one was
    found (per-line, handling Dec->Jan rollover), else default_year. Dates
    that already carry a year are never altered.
    """
    match = _PDF_LINE_RE.match(line)
    if match is None:
        return None

    date_token = match.group("date").strip().replace(".", "")
    # Add a year to year-less date tokens, and normalize "Jan 15 2025"
    # to "Jan 15, 2025" (the comma form normalize_date accepts).
    if re.fullmatch(r"\d{1,2}[/-]\d{1,2}", date_token):
        sep = "/" if "/" in date_token else "-"
        line_month = int(re.split(r"[/-]", date_token)[0])
        year = _year_for_line_month(line_month, statement_period, default_year)
        date_token = f"{date_token}{sep}{year}"
    elif re.fullmatch(r"[A-Za-z]{3,9}\s+\d{1,2}", date_token):
        month_name = date_token.split()[0].lower()
        line_month = _MONTHS.get(month_name)
        year = (
            _year_for_line_month(line_month, statement_period, default_year)
            if line_month
            else default_year
        )
        date_token = f"{date_token}, {year}"
    else:
        month_day_year = re.fullmatch(r"([A-Za-z]{3,9}\s+\d{1,2}),?\s+(\d{4})", date_token)
        two_digit_year = re.fullmatch(r"(\d{1,2}[/-]\d{1,2}[/-])(\d{2})", date_token)
        if month_day_year:
            date_token = f"{month_day_year.group(1)}, {month_day_year.group(2)}"
        elif two_digit_year:
            # Expand MM/DD/YY to MM/DD/20YY: normalize_date tries %Y before %y,
            # and Python's %Y would mis-parse "25" as the year 0025.
            date_token = f"{two_digit_year.group(1)}20{two_digit_year.group(2)}"

    amount = match.group("amount")
    if match.group("neg_paren") or match.group("neg_minus"):
        amount = f"-{amount}"

    return {
        "date": date_token,
        "description": match.group("description").strip(),
        "amount": amount,
    }


@app.post("/api/import/pdf", response_model=PdfImportResult)
def import_pdf(
    file: UploadFile,
    account_id: int = Query(..., description="Account to attach imported transactions to"),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Import transactions from a bank/credit-card statement PDF.

    Extracts text per page with pdfplumber, then applies a generic
    date-description-amount regex per line (bank statement layouts vary, so
    this is heuristic by design). Lines that don't match the pattern are
    counted in rows_skipped and sampled (max 5) into `warnings` for debugging.
    """
    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")

    raw_bytes = file.file.read()
    default_year = datetime.now().year

    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            page_texts = [page.extract_text() or "" for page in pdf.pages]
    except Exception:
        raise HTTPException(status_code=400, detail="File is not a valid PDF or could not be read")

    # The covered period (e.g. "Dec 5, 2024 through Jan 4, 2025" in the
    # header) determines the year for year-less transaction lines, so Dec/Jan
    # lines land in the statement's own years rather than the import-time year.
    full_text = "\n".join(page_texts)
    statement_period = _extract_pdf_statement_period(full_text)

    rows: list[dict] = []
    unparsed = 0
    warnings: list[str] = []
    for text in page_texts:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            parsed = _parse_pdf_statement_line(
                line, default_year, statement_period=statement_period
            )
            if parsed is None:
                unparsed += 1
                if len(warnings) < 5:
                    warnings.append(f"Unparsed line: {line!r}")
                continue
            rows.append(parsed)

    batch_id = str(uuid.uuid4())
    imported, skipped = _insert_transaction_rows(conn, account_id, batch_id, rows)

    return PdfImportResult(
        import_batch_id=batch_id,
        rows_imported=imported,
        rows_skipped=skipped + unparsed,
        account_id=account_id,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Import account detection
# ---------------------------------------------------------------------------

class DetectCandidate(BaseModel):
    account_id: int
    account_name: str
    score: int


class DetectResult(BaseModel):
    snippet: str
    candidates: list[DetectCandidate]


def _extract_detection_snippet(filename: str, raw_bytes: bytes) -> str:
    """Pull a representative text snippet from an uploaded statement file.

    Mirrors how the real importers read each format: pdfplumber extract_text
    for PDFs (first ~1500 chars), header row + first 3 data rows for CSV/XLSX.
    """
    ext = Path(filename or "").suffix.lower()

    if ext == ".pdf":
        try:
            with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
                chunks: list[str] = []
                total = 0
                for page in pdf.pages:
                    text = page.extract_text() or ""
                    chunks.append(text)
                    total += len(text)
                    if total >= 1500:
                        break
                return "\n".join(chunks)[:1500]
        except Exception:
            raise HTTPException(status_code=400, detail="File is not a valid PDF or could not be read")

    if ext == ".xlsx":
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        except Exception:
            raise HTTPException(status_code=400, detail="File is not a valid .xlsx workbook")
        try:
            sheet = workbook.active
            lines = []
            for i, row in enumerate(sheet.iter_rows(values_only=True)):
                if i >= 4:  # header + first 3 data rows
                    break
                lines.append(" ".join(str(c) for c in row if c is not None))
            return "\n".join(lines)
        finally:
            workbook.close()

    if ext == ".csv":
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_bytes.decode("latin-1")
        lines = text.splitlines()
        return "\n".join(lines[:4])  # header + first 3 data rows

    raise HTTPException(
        status_code=400,
        detail=f"Unsupported file extension {ext or '(none)'!r}; expected .csv, .xlsx, or .pdf",
    )


def _tokenize_account_identity(name: str, aliases: Optional[str]) -> set[str]:
    """Split an account's name + aliases on whitespace/commas into lowercase tokens.

    Tokens shorter than 3 characters are dropped: substring matching with
    tokens like "s" or "rd" (common in address-style account names) matches
    almost any statement text and produces false-positive candidates — the
    very wrong-account problem this detection exists to prevent.
    """
    combined = f"{name or ''},{aliases or ''}"
    return {tok for tok in re.split(r"[\s,]+", combined.lower()) if len(tok) >= 3}


@app.post("/api/import/detect", response_model=DetectResult)
def detect_import_account(file: UploadFile, conn: sqlite3.Connection = Depends(get_db)):
    """Suggest which account an uploaded statement file belongs to.

    No account_id required — this exists so batch uploads of statements from
    DIFFERENT accounts can get a per-file suggestion instead of one global
    dropdown choice applied to every file. Scores each account by how many of
    its name/alias tokens appear in the file's text snippet; zero-score
    accounts are omitted (an empty candidates list is a valid answer — the
    frontend asks the user to pick manually in that case).
    """
    raw_bytes = file.file.read()
    snippet = _extract_detection_snippet(file.filename or "", raw_bytes)
    snippet_lower = snippet.lower()

    candidates: list[DetectCandidate] = []
    for row in conn.execute("SELECT id, name, aliases FROM accounts").fetchall():
        tokens = _tokenize_account_identity(row["name"], row["aliases"])
        score = sum(1 for tok in tokens if tok in snippet_lower)
        if score >= 1:
            candidates.append(
                DetectCandidate(account_id=row["id"], account_name=row["name"], score=score)
            )
    candidates.sort(key=lambda c: c.score, reverse=True)

    return DetectResult(snippet=snippet[:300], candidates=candidates)


# ---------------------------------------------------------------------------
# Holdings (brokerage/IRA positions, imported per account + as-of date)
# ---------------------------------------------------------------------------

def _parse_number(raw) -> Optional[float]:
    """Parse a brokerage-export numeric cell ('1,234.56', '$98.20', or an
    already-numeric XLSX cell) to float, None if blank."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    cleaned = str(raw).strip().replace(",", "").replace("$", "")
    if not cleaned:
        return None
    return float(cleaned)


def _insert_holding_rows(
    conn: sqlite3.Connection,
    account_id: int,
    batch_id: str,
    as_of_date: str,
    rows: list[dict],
) -> tuple[int, int]:
    """Insert holding rows with validation; shared core of the CSV/XLSX/PDF paths.

    Each row is a dict with keys symbol / description / shares / price / value
    (raw strings or numerics). Rows with a blank symbol or unparseable numbers
    are skipped individually, mirroring _insert_transaction_rows. Returns
    (imported, skipped).
    """
    imported = 0
    skipped = 0

    for row in rows:
        try:
            symbol = str(row.get("symbol") or "").strip()
            if not symbol:
                skipped += 1
                continue
            desc_raw = row.get("description")
            description = (str(desc_raw).strip() or None) if desc_raw is not None else None
            shares = _parse_number(row.get("shares"))
            price = _parse_number(row.get("price"))
            value = _parse_number(row.get("value"))
        except ValueError:
            skipped += 1
            continue

        if value is None and shares is not None and price is not None:
            value = round(shares * price, 2)

        conn.execute(
            """
            INSERT INTO holdings
                (account_id, symbol, description, shares, price, value, as_of_date, import_batch_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (account_id, symbol, description, shares, price, value, as_of_date, batch_id),
        )
        imported += 1

    return imported, skipped


# Matches a brokerage-statement holdings line: ticker symbol, optional
# description, decimal share count, dollar price, optional market value.
# Same heuristic spirit as _PDF_LINE_RE for transactions. Examples:
#   AAPL 10.5 $182.50
#   BRK.B BERKSHIRE HATHAWAY CL B 4 412.00 $1,648.00
#   VOO S&P 500 INDEX 12.25 $415.10 5,085.00
_PDF_HOLDING_LINE_RE = re.compile(
    r"""^\s*
    (?P<symbol>[A-Z]{1,5}(?:\.[A-Z]{1,2})?)       # AAPL, VOO, BRK.B
    (?:\s+(?P<description>\D.*?))?                # optional description (starts non-digit)
    \s+
    (?P<shares>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)
    \s+
    \$?\s?(?P<price>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)
    (?:\s+\$?\s?(?P<value>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?))?
    \s*$
    """,
    re.VERBOSE,
)


def _parse_pdf_holding_line(line: str) -> Optional[dict]:
    """Parse one statement text line into a holdings row dict, None if no match."""
    match = _PDF_HOLDING_LINE_RE.match(line)
    if match is None:
        return None
    return {
        "symbol": match.group("symbol"),
        "description": match.group("description"),
        "shares": match.group("shares"),
        "price": match.group("price"),
        "value": match.group("value"),
    }


@app.post("/api/import/holdings", response_model=ImportResult)
def import_holdings(
    file: UploadFile,
    account_id: int = Query(..., description="Account to attach imported holdings to"),
    as_of_date: Optional[str] = Query(
        None, description="As-of date for these holdings (YYYY-MM-DD); defaults to today"
    ),
    symbol_column: str = Query(
        "symbol", description="CSV/XLSX header name for the ticker symbol (ignored for PDF)"
    ),
    description_column: Optional[str] = Query(
        None, description="Optional CSV/XLSX header name for the security description"
    ),
    shares_column: Optional[str] = Query(
        None, description="Optional CSV/XLSX header name for the share count"
    ),
    price_column: Optional[str] = Query(
        None, description="Optional CSV/XLSX header name for the per-share price"
    ),
    value_column: Optional[str] = Query(
        None, description="Optional CSV/XLSX header name for the market value"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Import holdings from a .csv, .xlsx, or .pdf export (detected by extension).

    One endpoint branching internally (rather than three near-identical routes
    like the transaction importers) because the account/date validation and row
    insertion are shared verbatim across formats.

    Sync `def` for the same reason as import_csv: FastAPI runs it in a
    threadpool, and get_connection() opens with check_same_thread=False so
    it works regardless of which thread the middleware stack schedules it on.
    """
    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")

    if as_of_date is None:
        as_of_date = datetime.now().strftime("%Y-%m-%d")
    else:
        try:
            as_of_date = normalize_date(as_of_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="as_of_date must be YYYY-MM-DD")

    ext = Path(file.filename or "").suffix.lower()
    raw_bytes = file.file.read()

    if ext == ".csv":
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_bytes.decode("latin-1")

        reader = csv.DictReader(io.StringIO(text))
        if reader.fieldnames is None:
            raise HTTPException(status_code=400, detail="CSV file has no header row")

        required = [symbol_column]
        optional = [c for c in (description_column, shares_column, price_column, value_column) if c]
        missing = [col for col in required + optional if col not in reader.fieldnames]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"CSV is missing expected column(s) {missing}. Found columns: {reader.fieldnames}",
            )

        rows = [
            {
                "symbol": raw_row.get(symbol_column),
                "description": raw_row.get(description_column) if description_column else None,
                "shares": raw_row.get(shares_column) if shares_column else None,
                "price": raw_row.get(price_column) if price_column else None,
                "value": raw_row.get(value_column) if value_column else None,
            }
            for raw_row in reader
        ]

    elif ext == ".xlsx":
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        except Exception:
            raise HTTPException(status_code=400, detail="File is not a valid .xlsx workbook")

        try:
            sheet = workbook.active
            row_iter = sheet.iter_rows(values_only=True)
            header_row = next(row_iter, None)
            if header_row is None:
                raise HTTPException(status_code=400, detail="XLSX file has no header row")
            headers = [str(h).strip() if h is not None else "" for h in header_row]

            required = [symbol_column]
            optional = [c for c in (description_column, shares_column, price_column, value_column) if c]
            missing = [col for col in required + optional if col not in headers]
            if missing:
                raise HTTPException(
                    status_code=400,
                    detail=f"XLSX is missing expected column(s) {missing}. Found columns: {headers}",
                )

            col_index = {name: i for i, name in enumerate(headers)}

            def cell(row: tuple, column: Optional[str]):
                if not column:
                    return None
                idx = col_index.get(column)
                if idx is None or idx >= len(row):
                    return None
                return row[idx]

            rows = [
                {
                    "symbol": cell(raw_row, symbol_column),
                    "description": cell(raw_row, description_column),
                    "shares": cell(raw_row, shares_column),
                    "price": cell(raw_row, price_column),
                    "value": cell(raw_row, value_column),
                }
                for raw_row in row_iter
            ]
        finally:
            workbook.close()

    elif ext == ".pdf":
        rows = []
        try:
            with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
                for page in pdf.pages:
                    text = page.extract_text() or ""
                    for line in text.splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        parsed = _parse_pdf_holding_line(line)
                        if parsed is not None:
                            rows.append(parsed)
        except Exception:
            raise HTTPException(status_code=400, detail="File is not a valid PDF or could not be read")

    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file extension {ext or '(none)'!r}; expected .csv, .xlsx, or .pdf",
        )

    batch_id = str(uuid.uuid4())
    imported, skipped = _insert_holding_rows(conn, account_id, batch_id, as_of_date, rows)

    return ImportResult(
        import_batch_id=batch_id,
        rows_imported=imported,
        rows_skipped=skipped,
        account_id=account_id,
    )


@app.get("/api/holdings", response_model=list[HoldingOut])
def list_holdings(
    account_id: int = Query(..., description="Account whose holdings to list"),
    conn: sqlite3.Connection = Depends(get_db),
):
    rows = conn.execute(
        """
        SELECT * FROM holdings
        WHERE account_id = ?
        ORDER BY as_of_date DESC, symbol, id
        """,
        (account_id,),
    ).fetchall()
    return [HoldingOut(**row_to_dict(r)) for r in rows]


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------

@app.get("/api/transactions", response_model=list[TransactionOut])
def list_transactions(
    month: Optional[str] = Query(None, description="Filter by YYYY-MM"),
    category: Optional[str] = Query(None),
    account_id: Optional[int] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
):
    query = "SELECT * FROM transactions WHERE 1=1"
    params: list = []
    if month:
        query += " AND date LIKE ?"
        params.append(f"{month}%")
    if category:
        query += " AND category = ?"
        params.append(category)
    if account_id is not None:
        query += " AND account_id = ?"
        params.append(account_id)
    query += " ORDER BY date DESC, id DESC"

    rows = conn.execute(query, params).fetchall()
    return [TransactionOut(**row_to_dict(r)) for r in rows]


@app.patch("/api/transactions/{transaction_id}", response_model=TransactionOut)
def update_transaction_category(
    transaction_id: int, patch: TransactionPatch, conn: sqlite3.Connection = Depends(get_db)
):
    existing = conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    conn.execute(
        "UPDATE transactions SET category = ? WHERE id = ?",
        (patch.category, transaction_id),
    )
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    return TransactionOut(**row_to_dict(row))


@app.post("/api/transactions", response_model=TransactionOut)
def create_transaction(txn: TransactionIn, conn: sqlite3.Connection = Depends(get_db)):
    """Manually log a single transaction (used by the Rental tab for rent/expense entries)."""
    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (txn.account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")
    category = txn.category or auto_categorize(conn, txn.description)
    cur = conn.execute(
        "INSERT INTO transactions (account_id, date, description, amount, category) "
        "VALUES (?, ?, ?, ?, ?)",
        (txn.account_id, txn.date, txn.description, txn.amount, category),
    )
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (cur.lastrowid,)).fetchone()
    return TransactionOut(**row_to_dict(row))


@app.delete("/api/transactions/{transaction_id}")
def delete_transaction(transaction_id: int, conn: sqlite3.Connection = Depends(get_db)):
    existing = conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    conn.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Spending summary
# ---------------------------------------------------------------------------

@app.get("/api/spending/summary")
def spending_summary(
    month: str = Query(..., description="YYYY-MM"),
    conn: sqlite3.Connection = Depends(get_db),
):
    by_category_rows = conn.execute(
        """
        SELECT category, SUM(amount) AS total, COUNT(*) AS count
        FROM transactions
        WHERE date LIKE ?
        GROUP BY category
        ORDER BY total ASC
        """,
        (f"{month}%",),
    ).fetchall()

    by_account_rows = conn.execute(
        """
        SELECT a.id AS account_id, a.name AS account_name, a.type AS account_type,
               SUM(t.amount) AS total, COUNT(*) AS count
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.date LIKE ?
        GROUP BY a.id
        ORDER BY total ASC
        """,
        (f"{month}%",),
    ).fetchall()

    return {
        "month": month,
        "by_category": [row_to_dict(r) for r in by_category_rows],
        "by_account": [row_to_dict(r) for r in by_account_rows],
    }


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------

@app.get("/api/budgets", response_model=list[BudgetOut])
def list_budgets(
    month: Optional[str] = Query(None, description="Filter by YYYY-MM"),
    conn: sqlite3.Connection = Depends(get_db),
):
    query = """
        SELECT b.*, c.name AS category_name
        FROM budgets b
        JOIN categories c ON c.id = b.category_id
        WHERE 1=1
    """
    params: list = []
    if month:
        query += " AND b.month = ?"
        params.append(month)
    query += " ORDER BY b.month DESC, c.name"
    rows = conn.execute(query, params).fetchall()
    return [BudgetOut(**row_to_dict(r)) for r in rows]


@app.post("/api/budgets", response_model=BudgetOut)
def create_or_update_budget(budget: BudgetIn, conn: sqlite3.Connection = Depends(get_db)):
    category = conn.execute("SELECT id FROM categories WHERE id = ?", (budget.category_id,)).fetchone()
    if category is None:
        raise HTTPException(status_code=404, detail="category_id not found")

    conn.execute(
        """
        INSERT INTO budgets (category_id, month, amount)
        VALUES (?, ?, ?)
        ON CONFLICT (category_id, month) DO UPDATE SET amount = excluded.amount
        """,
        (budget.category_id, budget.month, budget.amount),
    )
    row = conn.execute(
        """
        SELECT b.*, c.name AS category_name
        FROM budgets b
        JOIN categories c ON c.id = b.category_id
        WHERE b.category_id = ? AND b.month = ?
        """,
        (budget.category_id, budget.month),
    ).fetchone()
    return BudgetOut(**row_to_dict(row))


# ---------------------------------------------------------------------------
# Net worth
# ---------------------------------------------------------------------------

@app.get("/api/networth")
def list_networth(
    month: Optional[str] = Query(None, description="Filter by a single YYYY-MM"),
    start_month: Optional[str] = Query(None, description="Range start, YYYY-MM inclusive"),
    end_month: Optional[str] = Query(None, description="Range end, YYYY-MM inclusive"),
    conn: sqlite3.Connection = Depends(get_db),
):
    query = """
        SELECT n.*, a.name AS account_name, a.type AS account_type
        FROM net_worth_snapshots n
        JOIN accounts a ON a.id = n.account_id
        WHERE 1=1
    """
    params: list = []
    if month:
        query += " AND n.month = ?"
        params.append(month)
    # YYYY-MM strings sort lexicographically in date order, so plain string
    # comparison implements the inclusive range filter correctly.
    if start_month:
        query += " AND n.month >= ?"
        params.append(start_month)
    if end_month:
        query += " AND n.month <= ?"
        params.append(end_month)
    query += " ORDER BY n.month, a.name"
    rows = conn.execute(query, params).fetchall()
    snapshots = [row_to_dict(r) for r in rows]

    liability_types = {"credit", "loan"}
    totals_by_month: dict[str, float] = {}
    for s in snapshots:
        sign = -1 if s["account_type"] in liability_types else 1
        totals_by_month[s["month"]] = totals_by_month.get(s["month"], 0.0) + sign * s["balance"]

    net_worth_by_month = [
        {"month": m, "net_worth": round(v, 2)} for m, v in sorted(totals_by_month.items())
    ]

    # Latest snapshot PER ACCOUNT within the queried range. Snapshots are
    # ordered by month ASC, so later months overwrite earlier ones.
    latest_by_account: dict[int, dict] = {}
    for s in snapshots:
        latest_by_account[s["account_id"]] = s

    # Totals and per-type breakdown from each account's OWN most recent
    # snapshot in the filtered result set. Previously this only summed
    # snapshots matching one global latest month across all accounts, which
    # silently dropped any account whose last snapshot was from an earlier
    # month (e.g. a 401(k) last updated in 2026-11 vanished from totals
    # because other accounts had 2026-12 snapshots).
    assets_total = 0.0
    liabilities_total = 0.0
    asset_totals_by_type: dict[str, float] = {}
    for s in latest_by_account.values():
        if s["account_type"] in liability_types:
            liabilities_total += s["balance"]
        else:
            assets_total += s["balance"]
            asset_totals_by_type[s["account_type"]] = (
                asset_totals_by_type.get(s["account_type"], 0.0) + s["balance"]
            )

    by_type = [
        {"type": t, "total": round(v, 2)} for t, v in sorted(asset_totals_by_type.items())
    ]
    if liabilities_total:
        by_type.append({"type": "liabilities", "total": round(-liabilities_total, 2)})

    # Per-account view covering EVERY account — including ones with zero
    # snapshots in the queried range. Previously those were silently invisible
    # on the Net Worth tab (the actual bug this fixes: checking, both credit
    # cards, mortgage, brokerage, and all Harbor accounts had no snapshots and
    # just vanished). Accounts without a snapshot get balance=null and
    # needs_snapshot=true so the UI can show a "no balance on file" warning.
    account_rows = conn.execute(
        "SELECT id, name, type, owner, tax_treatment FROM accounts ORDER BY name"
    ).fetchall()
    accounts_view = []
    for a in account_rows:
        snap = latest_by_account.get(a["id"])
        accounts_view.append(
            {
                "account_id": a["id"],
                "account_name": a["name"],
                "account_type": a["type"],
                "owner": a["owner"],
                "tax_treatment": a["tax_treatment"],
                "balance": snap["balance"] if snap else None,
                "month": snap["month"] if snap else None,
                "needs_snapshot": snap is None,
            }
        )

    # Unvested equity comp (RSUs not yet vested) is real future wealth but NOT
    # owned/sellable yet, so it is deliberately EXCLUDED from totals/by_type/
    # net_worth and surfaced as its own figure. Vested shares count in net
    # worth only via a normal net_worth_snapshot on the equity account, same
    # as every other investment account.
    unvested_equity_value = _total_unvested_equity_value(conn)

    return {
        "snapshots": snapshots,
        "accounts": accounts_view,
        "net_worth_by_month": net_worth_by_month,
        "totals": {
            "assets": round(assets_total, 2),
            "liabilities": round(liabilities_total, 2),
            "net_worth": round(assets_total - liabilities_total, 2),
        },
        "by_type": by_type,
        "unvested_equity_value": unvested_equity_value,
    }


# ---------------------------------------------------------------------------
# Equity compensation (RSU grants: vested vs unvested)
# ---------------------------------------------------------------------------

def _grant_split_values(row: sqlite3.Row) -> tuple[float, float]:
    """Split a grant's current_value into (vested_value, unvested_value).

    current_value covers the whole grant (vested + unvested quantity), so the
    split is proportional to quantity. Guards the zero-quantity edge case
    rather than assuming grants are always fully unvested."""
    total_qty = row["vested_quantity"] + row["unvested_quantity"]
    if total_qty <= 0:
        return 0.0, 0.0
    per_share = row["current_value"] / total_qty
    return (
        round(row["vested_quantity"] * per_share, 2),
        round(row["unvested_quantity"] * per_share, 2),
    )


def _total_unvested_equity_value(conn: sqlite3.Connection) -> float:
    rows = conn.execute(
        "SELECT vested_quantity, unvested_quantity, current_value FROM equity_grants"
    ).fetchall()
    return round(sum(_grant_split_values(r)[1] for r in rows), 2)


@app.get("/api/equity-grants", response_model=EquityGrantsOut)
def list_equity_grants(conn: sqlite3.Connection = Depends(get_db)):
    """All equity grants grouped by account, with per-grant vested/unvested
    values and an overall summary (totals + earliest next_vest_date)."""
    rows = conn.execute(
        """
        SELECT g.*, a.name AS account_name
        FROM equity_grants g
        JOIN accounts a ON a.id = g.account_id
        ORDER BY a.name, g.award_year, g.id
        """
    ).fetchall()

    accounts: dict[int, EquityGrantAccount] = {}
    total_vested = total_unvested = 0.0
    next_vest_dates: list[str] = []
    for r in rows:
        vested_value, unvested_value = _grant_split_values(r)
        total_vested += vested_value
        total_unvested += unvested_value
        if r["next_vest_date"]:
            next_vest_dates.append(r["next_vest_date"])
        entry = EquityGrantEntry(
            id=r["id"],
            award_year=r["award_year"],
            grant_price=r["grant_price"],
            vested_quantity=r["vested_quantity"],
            unvested_quantity=r["unvested_quantity"],
            current_value=r["current_value"],
            vested_value=vested_value,
            unvested_value=unvested_value,
            next_vest_date=r["next_vest_date"],
            as_of_date=r["as_of_date"],
        )
        acct = accounts.get(r["account_id"])
        if acct is None:
            acct = EquityGrantAccount(
                account_id=r["account_id"], account_name=r["account_name"], grants=[]
            )
            accounts[r["account_id"]] = acct
        acct.grants.append(entry)

    return EquityGrantsOut(
        accounts=list(accounts.values()),
        summary=EquityGrantsSummary(
            total_vested_value=round(total_vested, 2),
            total_unvested_value=round(total_unvested, 2),
            # 'YYYY-MM-DD' strings sort lexicographically in date order.
            next_vest_date=min(next_vest_dates) if next_vest_dates else None,
        ),
    )


# ---------------------------------------------------------------------------
# Life insurance policies (term = pure coverage; whole life = coverage + cash
# value, where ONLY the cash value — via normal net_worth_snapshots on the
# insurance account — is a net-worth asset. face_amount never counts.)
# ---------------------------------------------------------------------------

@app.get("/api/insurance-policies", response_model=InsurancePoliciesOut)
def list_insurance_policies(conn: sqlite3.Connection = Depends(get_db)):
    """All insurance policies grouped by account.

    Each account carries its current cash value (latest net_worth_snapshot
    balance, 0.0 when none — i.e. term-only accounts) as a field clearly
    separate from each policy's face_amount, so the UI never conflates
    coverage with assets. Summary totals: term coverage, whole-life coverage,
    and whole-life cash value.
    """
    rows = conn.execute(
        """
        SELECT p.*, a.name AS account_name
        FROM insurance_policies p
        JOIN accounts a ON a.id = p.account_id
        ORDER BY a.name, p.insured_name, p.id
        """
    ).fetchall()

    # Latest snapshot balance per account ('YYYY-MM' strings sort in date
    # order, so MAX(month) picks each account's most recent snapshot).
    cash_value_rows = conn.execute(
        """
        SELECT n.account_id, n.balance
        FROM net_worth_snapshots n
        JOIN (
            SELECT account_id, MAX(month) AS month
            FROM net_worth_snapshots
            GROUP BY account_id
        ) latest ON latest.account_id = n.account_id AND latest.month = n.month
        """
    ).fetchall()
    cash_value_by_account = {r["account_id"]: r["balance"] for r in cash_value_rows}

    accounts: dict[int, InsurancePolicyAccount] = {}
    total_term_coverage = 0.0
    total_whole_life_coverage = 0.0
    total_disability_monthly_benefit = 0.0
    whole_life_account_ids: set[int] = set()
    for r in rows:
        if r["policy_type"] == "term":
            total_term_coverage += r["face_amount"] or 0.0
        elif r["policy_type"] == "whole_life":
            total_whole_life_coverage += r["face_amount"] or 0.0
            whole_life_account_ids.add(r["account_id"])
        else:  # disability: monthly income replacement, never lump-sum coverage
            total_disability_monthly_benefit += r["monthly_benefit"] or 0.0
        entry = InsurancePolicyEntry(
            id=r["id"],
            policy_number=r["policy_number"],
            insured_name=r["insured_name"],
            policy_type=r["policy_type"],
            face_amount=r["face_amount"],
            monthly_benefit=r["monthly_benefit"],
            beneficiary=r["beneficiary"],
            annual_premium=r["annual_premium"],
            effective_date=r["effective_date"],
            status=r["status"],
            as_of_date=r["as_of_date"],
        )
        acct = accounts.get(r["account_id"])
        if acct is None:
            acct = InsurancePolicyAccount(
                account_id=r["account_id"],
                account_name=r["account_name"],
                cash_value=round(cash_value_by_account.get(r["account_id"], 0.0), 2),
                policies=[],
            )
            accounts[r["account_id"]] = acct
        acct.policies.append(entry)

    total_whole_life_cash_value = sum(
        accounts[aid].cash_value for aid in whole_life_account_ids
    )

    return InsurancePoliciesOut(
        accounts=list(accounts.values()),
        summary=InsurancePoliciesSummary(
            total_term_coverage=round(total_term_coverage, 2),
            total_whole_life_coverage=round(total_whole_life_coverage, 2),
            total_whole_life_cash_value=round(total_whole_life_cash_value, 2),
            total_disability_monthly_benefit=round(total_disability_monthly_benefit, 2),
        ),
    )


# ---------------------------------------------------------------------------
# Rental property management (income/expenses/yield for a real_estate account)
# ---------------------------------------------------------------------------

@app.get("/api/rental/config", response_model=RentalConfigOut)
def get_rental_config(account_id: int = Query(...), conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute(
        "SELECT * FROM rental_config WHERE account_id = ?", (account_id,)
    ).fetchone()
    if row is None:
        # Not configured yet — return zeroed defaults rather than a 404 so the
        # frontend can render an empty form on first visit.
        return RentalConfigOut(id=0, account_id=account_id, monthly_rent=None, purchase_price=None, notes=None)
    return RentalConfigOut(**row_to_dict(row))


@app.post("/api/rental/config", response_model=RentalConfigOut)
def set_rental_config(config: RentalConfigIn, conn: sqlite3.Connection = Depends(get_db)):
    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (config.account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")
    conn.execute(
        """
        INSERT INTO rental_config (account_id, monthly_rent, purchase_price, notes)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (account_id) DO UPDATE SET
            monthly_rent = excluded.monthly_rent,
            purchase_price = excluded.purchase_price,
            notes = excluded.notes
        """,
        (config.account_id, config.monthly_rent, config.purchase_price, config.notes),
    )
    row = conn.execute(
        "SELECT * FROM rental_config WHERE account_id = ?", (config.account_id,)
    ).fetchone()
    return RentalConfigOut(**row_to_dict(row))


@app.get("/api/rental/summary")
def rental_summary(
    account_id: int = Query(...),
    year: Optional[str] = Query(None, description="YYYY; defaults to current year"),
    conn: sqlite3.Connection = Depends(get_db),
):
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")

    year = year or date.today().strftime("%Y")

    txn_rows = conn.execute(
        "SELECT * FROM transactions WHERE account_id = ? AND date LIKE ? ORDER BY date",
        (account_id, f"{year}%"),
    ).fetchall()
    transactions = [row_to_dict(r) for r in txn_rows]

    income_total = round(sum(t["amount"] for t in transactions if t["amount"] > 0), 2)
    expense_total = round(sum(-t["amount"] for t in transactions if t["amount"] < 0), 2)
    net_profit = round(income_total - expense_total, 2)

    expense_by_category: dict[str, float] = {}
    for t in transactions:
        if t["amount"] < 0:
            key = t["category"] or "Uncategorized"
            expense_by_category[key] = round(expense_by_category.get(key, 0.0) + (-t["amount"]), 2)

    monthly: dict[str, dict] = {}
    for t in transactions:
        m = t["date"][:7]
        bucket = monthly.setdefault(m, {"month": m, "income": 0.0, "expenses": 0.0})
        if t["amount"] > 0:
            bucket["income"] = round(bucket["income"] + t["amount"], 2)
        else:
            bucket["expenses"] = round(bucket["expenses"] + (-t["amount"]), 2)
    monthly_cashflow = [
        {**v, "net": round(v["income"] - v["expenses"], 2)} for _, v in sorted(monthly.items())
    ]

    config_row = conn.execute(
        "SELECT * FROM rental_config WHERE account_id = ?", (account_id,)
    ).fetchone()
    monthly_rent_target = config_row["monthly_rent"] if config_row else None
    purchase_price = config_row["purchase_price"] if config_row else None

    latest_snapshot = conn.execute(
        "SELECT balance, month FROM net_worth_snapshots WHERE account_id = ? ORDER BY month DESC LIMIT 1",
        (account_id,),
    ).fetchone()
    property_value = latest_snapshot["balance"] if latest_snapshot else purchase_price

    # Annualize actual income/expenses using months-with-activity so a partial
    # year (e.g. you just started logging in October) doesn't understate yield.
    months_with_txns = len(monthly) or 1
    annualized_income = round(income_total / months_with_txns * 12, 2) if transactions else (
        round((monthly_rent_target or 0) * 12, 2)
    )
    annualized_expenses = round(expense_total / months_with_txns * 12, 2) if transactions else 0.0
    annualized_profit = round(annualized_income - annualized_expenses, 2)

    gross_yield_pct = round(annualized_income / property_value * 100, 2) if property_value else None
    net_yield_pct = round(annualized_profit / property_value * 100, 2) if property_value else None

    return {
        "account": {"id": account["id"], "name": account["name"], "owner": account["owner"]},
        "year": year,
        "property_value": property_value,
        "purchase_price": purchase_price,
        "monthly_rent_target": monthly_rent_target,
        "ytd_income": income_total,
        "ytd_expenses": expense_total,
        "ytd_net_profit": net_profit,
        "annualized_income": annualized_income,
        "annualized_expenses": annualized_expenses,
        "annualized_net_profit": annualized_profit,
        "gross_rental_yield_pct": gross_yield_pct,
        "net_rental_yield_pct": net_yield_pct,
        "expense_by_category": [
            {"category": k, "total": v} for k, v in sorted(expense_by_category.items(), key=lambda kv: -kv[1])
        ],
        "monthly_cashflow": monthly_cashflow,
        "transactions": transactions,
    }


@app.post("/api/networth", response_model=NetWorthSnapshotOut)
def create_or_update_networth(snapshot: NetWorthSnapshotIn, conn: sqlite3.Connection = Depends(get_db)):
    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (snapshot.account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")

    conn.execute(
        """
        INSERT INTO net_worth_snapshots (month, account_id, balance)
        VALUES (?, ?, ?)
        ON CONFLICT (month, account_id) DO UPDATE SET balance = excluded.balance
        """,
        (snapshot.month, snapshot.account_id, snapshot.balance),
    )
    row = conn.execute(
        """
        SELECT n.*, a.name AS account_name, a.type AS account_type
        FROM net_worth_snapshots n
        JOIN accounts a ON a.id = n.account_id
        WHERE n.month = ? AND n.account_id = ?
        """,
        (snapshot.month, snapshot.account_id),
    ).fetchone()
    return NetWorthSnapshotOut(**row_to_dict(row))


# ---------------------------------------------------------------------------
# Retirement accounts, assumptions + tax-aware projection
# (DESIGN_retirement_and_tax_treatment.md §3)
# ---------------------------------------------------------------------------

def _contribution_source_breakdowns(
    conn: sqlite3.Connection,
) -> dict[int, list[sqlite3.Row]]:
    """Latest-month contribution-source rows per account.

    For each account with rows in retirement_contribution_sources, return only
    the rows from that account's most recent month (each account's breakdown
    is a point-in-time split, so mixing months would double-count)."""
    rows = conn.execute(
        """
        SELECT s.account_id, s.source_name, s.tax_bucket, s.balance
        FROM retirement_contribution_sources s
        WHERE s.month = (
            SELECT MAX(s2.month) FROM retirement_contribution_sources s2
            WHERE s2.account_id = s.account_id
        )
        ORDER BY s.account_id, s.id
        """
    ).fetchall()
    by_account: dict[int, list[sqlite3.Row]] = {}
    for r in rows:
        by_account.setdefault(r["account_id"], []).append(r)
    return by_account


def _retirement_buckets(conn: sqlite3.Connection) -> RetirementAccountsOut:
    """Build the retirement account list + tax-treatment bucket totals.

    Lists every type='retirement' account with its LATEST net worth snapshot
    balance — accounts with zero snapshots are included with balance=null and
    needs_snapshot=true (same never-silently-drop rule as /api/networth).

    Accounts with retirement_contribution_sources rows (e.g. a 401(k) holding
    Before-tax + Roth 401(k) + Company Match money in one account) get their
    pretax/roth split from the latest month's source rows instead of lumping
    the whole balance under their single tax_treatment. Accounts without
    breakdown rows keep the original whole-balance behavior.

    taxable_investable_total sums type='investment' accounts (the Northstar
    brokerage): retirement-relevant money even though it isn't tax-advantaged.
    Those accounts contribute to the total but aren't listed individually.
    """
    rows = conn.execute(
        """
        SELECT a.id, a.name, a.type, a.tax_treatment, a.owner,
               (SELECT n.balance FROM net_worth_snapshots n
                WHERE n.account_id = a.id ORDER BY n.month DESC LIMIT 1) AS balance
        FROM accounts a
        WHERE a.type IN ('retirement', 'investment')
        ORDER BY a.name
        """
    ).fetchall()
    breakdowns = _contribution_source_breakdowns(conn)

    accounts: list[RetirementAccountEntry] = []
    pretax_total = roth_total = taxable_total = 0.0
    for r in rows:
        balance = r["balance"]
        if r["type"] == "retirement":
            source_rows = breakdowns.get(r["id"], [])
            if source_rows:
                pretax_balance = round(
                    sum(s["balance"] for s in source_rows if s["tax_bucket"] == "pretax"), 2
                )
                roth_balance = round(
                    sum(s["balance"] for s in source_rows if s["tax_bucket"] == "roth"), 2
                )
                # The source rows ARE the balance; a lump snapshot (if any)
                # would double-count against them, so the account's effective
                # balance is the sum of its sources.
                balance = round(pretax_balance + roth_balance, 2)
            elif balance is not None and r["tax_treatment"] == "roth":
                pretax_balance, roth_balance = 0.0, balance
            elif balance is not None:
                # Default unclassified retirement money to pretax — that's
                # what this household actually holds (401k + Trad IRAs).
                pretax_balance, roth_balance = balance, 0.0
            else:
                pretax_balance = roth_balance = 0.0
            accounts.append(
                RetirementAccountEntry(
                    id=r["id"],
                    name=r["name"],
                    tax_treatment=r["tax_treatment"],
                    owner=r["owner"],
                    balance=balance,
                    needs_snapshot=balance is None,
                    pretax_balance=pretax_balance,
                    roth_balance=roth_balance,
                    has_source_breakdown=bool(source_rows),
                    sources=[
                        ContributionSourceEntry(
                            source_name=s["source_name"],
                            balance=s["balance"],
                            tax_bucket=s["tax_bucket"],
                        )
                        for s in source_rows
                    ],
                )
            )
            pretax_total += pretax_balance
            roth_total += roth_balance
        elif balance is not None:  # type == 'investment'
            taxable_total += balance

    return RetirementAccountsOut(
        accounts=accounts,
        pretax_total=round(pretax_total, 2),
        roth_total=round(roth_total, 2),
        taxable_investable_total=round(taxable_total, 2),
        has_linked_accounts=len(rows) > 0,
    )


@app.get("/api/retirement/accounts", response_model=RetirementAccountsOut)
def get_retirement_accounts(conn: sqlite3.Connection = Depends(get_db)):
    return _retirement_buckets(conn)


def _build_retirement_out(data: dict, conn: sqlite3.Connection) -> RetirementAssumptionsOut:
    """Assemble the response: derive current_balance from the account buckets
    unless NO retirement/investment accounts exist (manual fallback), then run
    the tax-aware three-bucket projection."""
    buckets = _retirement_buckets(conn)
    if buckets.has_linked_accounts:
        pretax = buckets.pretax_total
        roth = buckets.roth_total
        taxable = buckets.taxable_investable_total
        current_balance = round(pretax + roth + taxable, 2)
        balance_derived = True
    else:
        # Zero linked accounts: fall back to the manually entered lump sum,
        # treated as pretax (conservative: shows the after-tax haircut).
        current_balance = data["current_balance"] or 0.0
        pretax, roth, taxable = current_balance, 0.0, 0.0
        balance_derived = False

    effective_tax_rate_pct = data.get("effective_tax_rate_pct", 22.0)
    projection = compute_projection(
        pretax_total=pretax,
        roth_total=roth,
        taxable_total=taxable,
        monthly_contribution=data["monthly_contribution"],
        annual_return_pct=data["annual_return_pct"],
        current_age=data["current_age"],
        retirement_age=data["retirement_age"],
        effective_tax_rate_pct=effective_tax_rate_pct,
    )
    return RetirementAssumptionsOut(
        id=data["id"],
        updated_at=data["updated_at"],
        current_balance=current_balance,
        balance_derived=balance_derived,
        monthly_contribution=data["monthly_contribution"],
        annual_return_pct=data["annual_return_pct"],
        current_age=data["current_age"],
        retirement_age=data["retirement_age"],
        effective_tax_rate_pct=effective_tax_rate_pct,
        pretax_total=buckets.pretax_total,
        roth_total=buckets.roth_total,
        taxable_investable_total=buckets.taxable_investable_total,
        rmd_age=RMD_AGE,
        years_until_rmd=RMD_AGE - data["current_age"],
        projection=projection,
    )


@app.get("/api/retirement", response_model=Optional[RetirementAssumptionsOut])
def get_retirement(conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute(
        "SELECT * FROM retirement_assumptions ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    return _build_retirement_out(row_to_dict(row), conn)


@app.post("/api/retirement", response_model=RetirementAssumptionsOut)
def create_retirement(assumptions: RetirementAssumptionsIn, conn: sqlite3.Connection = Depends(get_db)):
    if assumptions.retirement_age < assumptions.current_age:
        raise HTTPException(status_code=400, detail="retirement_age must be >= current_age")

    updated_at = datetime.utcnow().isoformat()
    cur = conn.execute(
        """
        INSERT INTO retirement_assumptions
            (current_balance, monthly_contribution, annual_return_pct, current_age,
             retirement_age, effective_tax_rate_pct, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            assumptions.current_balance or 0.0,
            assumptions.monthly_contribution,
            assumptions.annual_return_pct,
            assumptions.current_age,
            assumptions.retirement_age,
            assumptions.effective_tax_rate_pct,
            updated_at,
        ),
    )
    row = conn.execute(
        "SELECT * FROM retirement_assumptions WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return _build_retirement_out(row_to_dict(row), conn)
