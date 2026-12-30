"""FastAPI application for the Hinds Family Finance Dashboard backend."""

import calendar
import csv
import http.client
import io
import json
import math
import os
import random
import re
import sqlite3
import statistics
import tempfile
import threading
import urllib.error
import urllib.request
import uuid
from contextlib import asynccontextmanager, closing
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, NamedTuple, Optional

import openpyxl
import pdfplumber
from fastapi import Cookie, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.datastructures import UploadFile as StarletteUploadFile

import backend.database as database
from backend.auth import authenticate, create_session, delete_session, get_session_user
from backend.database import (
    ASSET_CLASS_LABELS,
    ASSET_CLASS_ORDER,
    BUILTIN_FUND_METADATA,
    UNCLASSIFIED_ASSET_CLASS,
    UNCLASSIFIED_LABEL,
    init_db,
    lookup_fund_metadata,
)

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


# The page's libraries (Chart.js) are stored in the repository and served from
# here, so the dashboard works with no internet connection.
app.mount("/vendor", StaticFiles(directory=FRONTEND_DIR / "vendor"), name="vendor")


# Paths reachable without a valid session: the page shell itself, the login
# endpoint, and FastAPI's own docs/openapi (handy for local debugging).
_AUTH_EXEMPT_PATHS = {"/", "/api/auth/login", "/docs", "/openapi.json", "/redoc"}


def _sanitize_json_value(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, Exception):
        return str(value)
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_value(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": _sanitize_json_value(exc.errors())})


@app.middleware("http")
async def require_session(request: Request, call_next):
    if request.url.path not in _AUTH_EXEMPT_PATHS and request.url.path.startswith("/api/"):
        token = request.cookies.get("session_token")
        conn = database.get_connection()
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
    conn = database.get_connection()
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
    currency: str = Field(
        "USD",
        description="3-letter ISO currency code (must exist in fx_rates)",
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
    currency: Optional[str] = None


DEFAULT_CATEGORY_NAMES: frozenset[str] = frozenset(name for name, _ in database.DEFAULT_CATEGORIES)


class CategoryIn(BaseModel):
    name: str
    is_income: bool = False


class CategoryPatch(BaseModel):
    name: Optional[str] = None
    is_income: Optional[bool] = None


class CategoryOut(CategoryIn):
    id: int
    is_default: bool = False


class CategoryRuleIn(BaseModel):
    keyword: str
    category_id: int


class CategoryRulePatch(BaseModel):
    keyword: Optional[str] = None
    category_id: Optional[int] = None


class CategoryRuleOut(CategoryRuleIn):
    id: int
    category_name: Optional[str] = None


class CategoryRuleUpdateCount(BaseModel):
    category: str
    count: int


class CategoryRuleRunOut(BaseModel):
    checked: int
    updated: int
    remaining_uncategorized: int
    updates_by_category: list[CategoryRuleUpdateCount]


class SimilarTransactionSample(BaseModel):
    id: int
    date: str
    description: str
    amount: float
    account_name: str
    category: str


class SimilarTransactionsOut(BaseModel):
    suggested_keyword: str
    keyword: str
    matching_count: int
    safe_count: int
    other_category_count: int
    samples: list[SimilarTransactionSample]


class ApplySimilarIn(BaseModel):
    keyword: str
    category: str
    exclude_transaction_id: Optional[int] = None
    previous_category: Optional[str] = None
    overwrite_other_categories: bool = False
    save_rule: bool = False


class ApplySimilarOut(BaseModel):
    keyword: str
    category: str
    updated: int
    skipped_other_category: int
    rule_status: Optional[str] = None
    rule: Optional[CategoryRuleOut] = None


class TransactionOut(BaseModel):
    id: int
    account_id: int
    account_name: Optional[str] = None
    date: str
    description: str
    amount: float
    category: Optional[str] = None
    import_batch_id: Optional[str] = None
    currency: str = "USD"
    amount_usd: float = 0.0
    fx_rate_to_usd: float = 1.0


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
    cash_invested: Optional[float] = Field(None, ge=0)
    auto_link_transactions: bool = True
    property_address: Optional[str] = None

    @field_validator("property_address")
    @classmethod
    def _validate_property_address(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        trimmed = v.strip()
        if len(trimmed) > 200:
            raise ValueError("property_address must be 200 characters or fewer")
        return trimmed or None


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
    asset_class: Optional[str] = None
    expense_ratio: Optional[float] = None
    currency: str = "USD"
    fx_rate_to_usd: float = 1.0
    price_usd: Optional[float] = None
    value_usd: Optional[float] = None


def _validate_asset_class(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip()
    if cleaned not in ASSET_CLASS_LABELS:
        raise ValueError(
            f"Invalid asset_class {value!r}; expected one of {', '.join(ASSET_CLASS_ORDER)}"
        )
    return cleaned


class HoldingIn(BaseModel):
    account_id: int
    symbol: str
    description: Optional[str] = None
    shares: Optional[float] = Field(default=None, ge=0.0, allow_inf_nan=False)
    price: Optional[float] = Field(default=None, ge=0.0, allow_inf_nan=False)
    value: Optional[float] = Field(default=None, ge=0.0, allow_inf_nan=False)
    as_of_date: Optional[str] = None
    asset_class: Optional[str] = None
    expense_ratio: Optional[float] = Field(default=None, ge=0.0, le=10.0, allow_inf_nan=False)

    @field_validator("symbol")
    @classmethod
    def _clean_symbol(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if not cleaned:
            raise ValueError("symbol must not be blank")
        return cleaned

    @field_validator("asset_class")
    @classmethod
    def _check_asset_class(cls, v: Optional[str]) -> Optional[str]:
        return _validate_asset_class(v)


class HoldingPatch(BaseModel):
    description: Optional[str] = None
    shares: Optional[float] = Field(default=None, ge=0.0, allow_inf_nan=False)
    price: Optional[float] = Field(default=None, ge=0.0, allow_inf_nan=False)
    value: Optional[float] = Field(default=None, ge=0.0, allow_inf_nan=False)
    as_of_date: Optional[str] = None
    asset_class: Optional[str] = None
    expense_ratio: Optional[float] = Field(default=None, ge=0.0, le=10.0, allow_inf_nan=False)

    @field_validator("asset_class")
    @classmethod
    def _check_asset_class(cls, v: Optional[str]) -> Optional[str]:
        return _validate_asset_class(v)


class PortfolioTargetsIn(BaseModel):
    targets: dict[str, float]

    @field_validator("targets")
    @classmethod
    def _validate_targets(cls, v: dict[str, float]) -> dict[str, float]:
        cleaned: dict[str, float] = {}
        for key, pct in v.items():
            if key not in ASSET_CLASS_LABELS:
                raise ValueError(
                    f"Invalid asset_class {key!r}; expected one of {', '.join(ASSET_CLASS_ORDER)}"
                )
            if not math.isfinite(pct) or pct < 0.0 or pct > 100.0:
                raise ValueError(f"Target percentage for {key!r} must be between 0 and 100")
            cleaned[key] = float(pct)
        if cleaned and any(val > 0.0 for val in cleaned.values()):
            total = sum(cleaned.values())
            if abs(total - 100.0) > 0.01:
                raise ValueError(f"Target allocation must sum to 100% (got {round(total, 4)}%)")
        return cleaned


class BudgetIn(BaseModel):
    category_id: int
    month: str = Field(description="YYYY-MM")
    amount: float = Field(..., ge=0, allow_inf_nan=False)


class BudgetOut(BudgetIn):
    id: int
    category_name: Optional[str] = None


class BudgetRolloverPatch(BaseModel):
    rollover_enabled: bool


class BudgetRolloverOut(BaseModel):
    category_id: int
    category_name: str
    rollover_enabled: bool


_BUDGET_MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"


class BudgetRolloverResetIn(BaseModel):
    category_id: int
    month: str = Field(..., pattern=_BUDGET_MONTH_PATTERN, description="YYYY-MM")


class BudgetRolloverResetOut(BaseModel):
    category_id: int
    category_name: str
    month: str
    rollover_reset: bool


class BudgetCopyPreviousIn(BaseModel):
    month: str = Field(..., pattern=_BUDGET_MONTH_PATTERN, description="YYYY-MM")
    overwrite: bool = True


class BudgetCopyPreviousOut(BaseModel):
    month: str
    source_month: str
    copied_count: int
    overwrite: bool


class BudgetEnvelopeCategoryOut(BaseModel):
    category_id: int
    category_name: str
    rollover_enabled: bool
    budgeted: float
    is_inherited: bool
    inherited_from_month: Optional[str] = None
    rollover: float
    rollover_reset: bool
    available: float
    actual: float
    remaining: float
    over: bool
    progress_pct: float


class BudgetEnvelopeTotalsOut(BaseModel):
    budgeted: float
    rollover: float
    available: float
    actual: float
    remaining: float
    over: bool
    progress_pct: float


class BudgetSummaryOut(BaseModel):
    month: str
    previous_month: str
    has_saved_budgets: bool
    inherited_from_month: Optional[str] = None
    can_copy_from_previous: bool
    copy_source_month: Optional[str] = None
    categories: list[BudgetEnvelopeCategoryOut]
    totals: BudgetEnvelopeTotalsOut


class NetWorthSnapshotIn(BaseModel):
    month: str = Field(description="YYYY-MM")
    account_id: int
    balance: float


class NetWorthSnapshotOut(NetWorthSnapshotIn):
    id: int
    account_name: Optional[str] = None
    account_type: Optional[str] = None
    currency: str = "USD"
    balance_usd: Optional[float] = None


class BulkNetWorthEntryIn(BaseModel):
    account_id: int
    balance: float = Field(..., allow_inf_nan=False)


class BulkNetWorthIn(BaseModel):
    month: str = Field(..., pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")
    entries: list[BulkNetWorthEntryIn] = Field(..., min_length=1)


class BulkNetWorthOut(BaseModel):
    month: str
    saved_count: int
    snapshots: list[NetWorthSnapshotOut]


class FxRateIn(BaseModel):
    rate_to_usd: float = Field(..., gt=0, allow_inf_nan=False)


class FxRateOut(BaseModel):
    currency: str
    rate_to_usd: float
    source: str
    updated_at: str
    is_builtin: bool
    account_count: int


class FxRatesListOut(BaseModel):
    base_currency: str = "USD"
    builtin_currencies: list[str]
    rates: list[FxRateOut]


class FxRatesFetchOut(BaseModel):
    base_currency: str = "USD"
    updated: list[str]
    skipped: list[str]
    fetched_at: str
    rates: list[FxRateOut]


class RetirementPersonIn(BaseModel):
    """One person in the household plan; name must match accounts.owner."""

    name: str
    birth_year: int
    retirement_age: int = Field(
        ..., description="Last working year is the calendar year this age is reached."
    )
    life_expectancy: int = 95
    contrib_pretax_monthly: float = Field(0.0, description="Incl. employer match / profit sharing")
    contrib_roth_monthly: float = 0.0
    contrib_taxable_monthly: float = 0.0
    ss_claim_age: Optional[int] = None
    ss_monthly_benefit: Optional[float] = Field(
        None, description="Today's dollars, at ss_claim_age, from the ssa.gov statement"
    )
    pre_medicare_health_monthly: float = Field(
        0.0, description="Today's dollars: health insurance from retirement until Medicare at 65"
    )
    medicare_monthly: float = Field(
        0.0, description="Today's dollars: post-65 Medicare premiums + out-of-pocket per month"
    )


class RetirementPersonOut(RetirementPersonIn):
    current_age: int
    rmd_age: int
    years_until_rmd: int
    needs_review: bool
    pretax_total: float = 0.0
    roth_total: float = 0.0


class RetirementAssumptionsIn(BaseModel):
    current_balance: Optional[float] = Field(
        None,
        description="Manual fallback only — ignored (derived from linked account "
        "buckets) whenever any retirement/investment account exists.",
    )
    annual_return_pct: float
    state_tax_rate_pct: float = Field(
        5.5, description="Flat state rate on pretax withdrawals, RMDs, conversions, other income."
    )
    heir_tax_rate_pct: float = Field(
        24.0, description="Tax rate on pretax money left at the end (after-tax values)."
    )
    inflation_pct: float = 2.5
    retirement_spending_monthly: Optional[float] = Field(
        None, description="Today's dollars. Null = no drawdown modeled."
    )
    other_income_monthly: float = Field(
        0.0, description="Today's dollars (e.g. net rental income), drawdown years only."
    )
    return_volatility_pct: float = Field(
        12.0, description="Std. dev. of annual returns for the Monte Carlo run."
    )
    healthcare_inflation_pct: float = 5.0
    capital_gains_tax_rate_pct: float = Field(
        20.0, description="Tax on the gain share of brokerage withdrawals."
    )
    taxable_cost_basis_pct: float = Field(
        50.0, description="Share of today's brokerage balance that is cost basis."
    )
    roth_conversion_strategy: str = Field("none", description="'none', 'fill_bracket', or 'fixed'")
    roth_conversion_bracket_pct: float = Field(
        22.0, description="fill_bracket: federal bracket to fill each year"
    )
    roth_conversion_annual: float = Field(
        0.0, description="fixed: household amount per year, today's dollars"
    )
    roth_conversion_stop_age: Optional[int] = Field(
        None, description="Last conversions the year before this age; default: RMD age"
    )
    withdrawal_order: str = Field(
        "pretax_first", description="After taxable runs out: 'pretax_first' or 'roth_first'"
    )
    spending_pattern: str = Field(
        "constant", description="'constant' (rises with inflation) or 'smile' (Blanchett 2014)"
    )
    guardrail_trigger_pct: float = Field(
        20.0, description="Cut spending while the portfolio is this % below its value at retirement"
    )
    guardrail_cut_pct: float = Field(0.0, description="How much to cut spending then; 0 = off")
    rsu_vest_tax_rate_pct: float = Field(
        40.0, description="Tax withheld when unvested stock units vest (sell-to-cover)."
    )
    include_rental_income: Optional[bool] = Field(
        None,
        description="None = auto-enable when selected clamped net rental > 0.",
    )
    rental_income_source: str = Field(
        "configured_run_rate",
        description="'configured_run_rate' or 'trailing_12m_actual'.",
    )
    rental_income_growth_pct: Optional[float] = Field(
        None,
        description="Annual growth % for net rental income; None tracks plan inflation.",
    )
    rental_taxable_pct: float = Field(
        100.0,
        description="0–100%: share of net rental cash flow taxed as ordinary income.",
    )
    rental_income_end_age: Optional[int] = Field(
        None,
        description="Stop net rental income starting the year people[0] reaches this age.",
    )
    ltc_enabled: bool = Field(
        False,
        description="Include late-life long-term care costs in the Base Plan.",
    )
    ltc_annual_cost: float = Field(
        85000.0,
        description="Today's dollars: annual LTC cost per person.",
    )
    ltc_duration_years: int = Field(
        2,
        description="Number of final years of each person's life expectancy with LTC costs (1–10).",
    )
    taxable_dividend_yield_pct: float = Field(
        1.5,
        description="Annual qualified dividend yield (%) on the taxable brokerage bucket (0–20; 0 = off).",
    )
    senior_bonus_deduction_enabled: bool = Field(
        False,
        description="Include the temporary 2025–2028 $6,000 senior bonus deduction per spouse age 65+.",
    )
    bond_tent_enabled: bool = Field(
        False,
        description="Temporarily shift toward bonds around retirement, then glide back.",
    )
    bond_tent_sleeve_type: str = Field(
        "treasury_ladder",
        description="Fixed-income sleeve: 'treasury_ladder', 'tips_ladder', 'intermediate_bond', 'cd_money_market', or 'custom'.",
    )
    bond_tent_years_before: int = Field(
        5,
        description="Ramp-in years before Year 1 of household retirement (0–20).",
    )
    bond_tent_years_after: int = Field(
        10,
        description="Glide-back years after Year 1 of household retirement (0–30).",
    )
    bond_tent_peak_shift_pct: float = Field(
        40.0,
        description="Peak % of portfolio shifted into bonds at Year 1 of retirement (0–100).",
    )
    bond_tent_bond_return_pct: float = Field(
        4.0,
        description="Expected nominal annual return (%) of non-TIPS bond sleeves (-10 to 20).",
    )
    bond_tent_tips_real_yield_pct: float = Field(
        2.0,
        description="Real yield (%) above inflation for 'tips_ladder' (-5 to 15).",
    )
    bond_tent_bond_volatility_pct: float = Field(
        2.0,
        description="Annual return std. dev. (%) of the bond sleeve (0–30).",
    )
    bond_tent_state_tax_exempt: bool = Field(
        False,
        description="Exempt taxable-bucket bond interest from state income tax (used for 'custom'; presets enforce statutory treatment).",
    )
    people: list[RetirementPersonIn] = Field(..., min_length=1)


class RentalIncomeSourceSummaryOut(BaseModel):
    annual_gross_rent_usd: float = 0.0
    annual_operating_expenses_usd: float = 0.0
    annual_mortgage_usd: float = 0.0
    annual_expenses_usd: float = 0.0
    raw_annual_net_usd: float = 0.0
    raw_monthly_net_usd: float = 0.0
    annual_net_cash_flow_usd: float = 0.0
    monthly_net_cash_flow_usd: float = 0.0
    is_clamped: bool = False
    months_with_activity: Optional[int] = None


class RetirementRentalPropertyOut(BaseModel):
    account_id: int
    name: str
    currency: str
    auto_link_transactions: bool
    has_configured_rental: bool
    has_trailing_12m_activity: bool
    configured_annual_gross_rent_usd: float = 0.0
    configured_annual_operating_expenses_usd: float = 0.0
    configured_annual_mortgage_usd: float = 0.0
    configured_annual_net_usd: float = 0.0
    configured_monthly_net_usd: float = 0.0
    configured_is_negative: bool = False
    trailing_12m_months_with_activity: int = 0
    trailing_12m_annual_gross_rent_usd: float = 0.0
    trailing_12m_annual_operating_expenses_usd: float = 0.0
    trailing_12m_annual_mortgage_usd: float = 0.0
    trailing_12m_annual_net_usd: float = 0.0
    trailing_12m_monthly_net_usd: float = 0.0
    trailing_12m_is_negative: bool = False


class RetirementRentalSummaryOut(BaseModel):
    window_start_month: str
    window_end_month: str
    property_count: int
    properties: list[RetirementRentalPropertyOut] = []
    configured_run_rate: RentalIncomeSourceSummaryOut
    trailing_12m_actual: RentalIncomeSourceSummaryOut
    negative_properties_configured: list[str] = []
    negative_properties_trailing_12m: list[str] = []
    warnings: list[str] = []


class RetirementProjectionLifeEvent(BaseModel):
    id: int
    name: str
    preset: Optional[str] = None
    direction: Literal["inflow", "outflow"]
    gross_amount: float
    net_amount: float
    tax: float = 0.0
    withdrawal_529: float = 0.0


class RetirementProjectionYear(BaseModel):
    year: int
    age: int  # first person's age (kept for single-age chart labels)
    ages: dict[str, int]
    phase: str  # 'accumulation' | 'drawdown'
    balance: float
    balance_real: float
    pretax_balance: float
    roth_balance: float
    taxable_balance: float
    taxable_basis: float
    pretax_by_person: dict[str, float]
    roth_by_person: dict[str, float]
    pretax_balance_after_tax: float
    contributions: float = 0.0
    need: float = 0.0
    healthcare: float = 0.0
    healthcare_pre_medicare: float = 0.0
    healthcare_medicare: float = 0.0
    healthcare_ltc: float = 0.0
    healthcare_real: float = 0.0
    ss_income: float = 0.0
    other_income: float = 0.0
    rental_income: float = 0.0
    rmd: float = 0.0
    rsu_vest: float = 0.0
    rsu_vest_after_tax: float = 0.0  # the part of rsu_vest added to taxable
    roth_conversion: float = 0.0
    ordinary_income: float = 0.0
    federal_marginal_rate: float = 0.0
    withdrawal_taxable: float = 0.0
    withdrawal_pretax: float = 0.0
    withdrawal_roth: float = 0.0
    taxes: float = 0.0
    capital_gains_tax: float = 0.0
    dividend_income: float = 0.0
    dividend_tax: float = 0.0
    bond_tent_shift_pct: float = 0.0
    expected_return_pct: float = 0.0
    bond_interest_income: float = 0.0
    bond_interest_state_tax_saved: float = 0.0
    niit_tax: float = 0.0
    irmaa_surcharge: float = 0.0
    magi: float = 0.0
    senior_deduction: float = 0.0
    penalties: float = 0.0
    shortfall: float = 0.0
    living_spending: float = 0.0
    total_spendable_income: float = 0.0
    total_outflow: float = 0.0
    total_spendable_income_real: float = 0.0
    total_outflow_real: float = 0.0
    life_event_inflow: float = 0.0
    life_event_outflow: float = 0.0
    withdrawal_529: float = 0.0
    education_529_balance: float = 0.0
    life_events: list[RetirementProjectionLifeEvent] = []
    flags: list[str] = []


class RetirementSummary(BaseModel):
    drawdown_configured: bool
    first_retirement_year: Optional[int] = None
    balance_at_first_retirement: Optional[float] = None
    balance_at_first_retirement_real: Optional[float] = None
    depletion_year: Optional[int] = None
    depletion_ages: Optional[dict[str, int]] = None
    plan_end_year: int
    balance_at_plan_end: float
    balance_at_plan_end_real: float
    first_penalty_year: Optional[int] = None
    income_coverage_pct: Optional[float] = None
    lifetime_taxes_real: float
    lifetime_niit_real: float = 0.0
    lifetime_irmaa_real: float = 0.0
    lifetime_dividend_tax_real: float = 0.0
    lifetime_bond_interest_state_tax_saved_real: float = 0.0
    irmaa_cliff_years: int = 0
    lifetime_healthcare_real: float
    lifetime_pre_medicare_real: float
    lifetime_medicare_real: float
    lifetime_ltc_real: float
    total_rmds_real: float
    peak_rmd_real: float
    total_roth_conversions_real: float
    guardrail_years: int = 0
    after_tax_wealth_at_plan_end_real: float


class MonteCarloYear(BaseModel):
    year: int
    p10: float
    p50: float
    p90: float


class MonteCarloResult(BaseModel):
    runs: int
    success_pct: float
    volatility_pct: float
    bands_real: list[MonteCarloYear]  # today's dollars


class RsuVest(BaseModel):
    year: int
    value: float


class SpendingPatternResult(BaseModel):
    spending_pattern: str
    summary: RetirementSummary
    success_pct: float


LIFE_EVENT_PRESETS = {
    "college",
    "home_sale",
    "inheritance",
    "part_time_work",
    "pension",
    "major_expense",
}
LIFE_EVENT_DIRECTIONS = {"inflow", "outflow"}
LIFE_EVENT_TAX_MODES = {"tax_free", "ordinary_income", "capital_gains"}

LifeEventPreset = Literal[
    "college", "home_sale", "inheritance", "part_time_work", "pension", "major_expense"
]
LifeEventDirection = Literal["inflow", "outflow"]
LifeEventTaxMode = Literal["tax_free", "ordinary_income", "capital_gains"]


class RetirementLifeEventIn(BaseModel):
    name: str
    preset: Optional[LifeEventPreset] = None
    direction: LifeEventDirection
    amount: float
    start_year: int
    end_year: Optional[int] = None
    inflation_adjusted: bool = True
    tax_mode: LifeEventTaxMode = "tax_free"
    tax_rate_override_pct: Optional[float] = None
    use_529_first: bool = False
    enabled: bool = True
    notes: str = ""


class RetirementLifeEventPatch(BaseModel):
    name: Optional[str] = None
    preset: Optional[LifeEventPreset] = None
    direction: Optional[LifeEventDirection] = None
    amount: Optional[float] = None
    start_year: Optional[int] = None
    end_year: Optional[int] = None
    inflation_adjusted: Optional[bool] = None
    tax_mode: Optional[LifeEventTaxMode] = None
    tax_rate_override_pct: Optional[float] = None
    use_529_first: Optional[bool] = None
    enabled: Optional[bool] = None
    notes: Optional[str] = None


class RetirementLifeEventOut(BaseModel):
    id: int
    name: str
    preset: Optional[str] = None
    direction: LifeEventDirection
    amount: float
    start_year: int
    end_year: int
    inflation_adjusted: bool
    tax_mode: LifeEventTaxMode
    tax_rate_override_pct: Optional[float] = None
    use_529_first: bool
    enabled: bool
    notes: str
    created_at: str
    updated_at: str


class BondTentComparisonOut(BaseModel):
    sleeve_type: str
    state_tax_exempt: bool
    inflation_linked: bool
    effective_bond_return_pct: float
    peak_year: int
    ramp_start_year: int
    ramp_end_year: int
    peak_expected_return_pct: float
    peak_volatility_pct: float
    lifetime_state_tax_saved_real: float
    without_bond_tent_summary: RetirementSummary
    without_bond_tent_success_pct: Optional[float] = None
    without_bond_tent_p10_end_real: Optional[float] = None
    without_bond_tent_p50_end_real: Optional[float] = None
    with_bond_tent_success_pct: Optional[float] = None
    with_bond_tent_p10_end_real: Optional[float] = None
    with_bond_tent_p50_end_real: Optional[float] = None
    mc_success_delta_pct: Optional[float] = None
    p10_end_delta_real: Optional[float] = None
    p50_end_delta_real: Optional[float] = None
    ending_balance_delta_real: float
    after_tax_wealth_delta_real: float
    lifetime_taxes_delta_real: float


class RetirementAssumptionsOut(RetirementAssumptionsIn):
    id: int
    updated_at: str
    current_balance: float
    balance_derived: bool
    pretax_total: float
    roth_total: float
    taxable_investable_total: float
    education_529_total: float = 0.0
    life_events: list[RetirementLifeEventOut] = []
    people: list[RetirementPersonOut]
    summary: RetirementSummary
    projection: list[RetirementProjectionYear] = []
    monte_carlo: Optional[MonteCarloResult] = None
    # The same plan with roth_conversion_strategy='none', when conversions are on.
    without_conversions: Optional[RetirementSummary] = None
    bond_tent_comparison: Optional[BondTentComparisonOut] = None
    without_conversions_success_pct: Optional[float] = None
    # Unvested equity grants fed into the projection: (vest year, value today).
    rsu_vests: list["RsuVest"] = []
    # The same plan under the other spending_pattern, when spending is set.
    other_spending_pattern: Optional["SpendingPatternResult"] = None
    include_rental_income: bool = False
    effective_rental_income_annual_usd: float = 0.0
    effective_rental_income_monthly_usd: float = 0.0
    rental_income_summary: Optional[RetirementRentalSummaryOut] = None


class ContributionSourceEntry(BaseModel):
    source_name: str
    balance: float
    tax_bucket: str  # 'pretax' | 'roth'
    native_balance: Optional[float] = None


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
    # True when people are configured but this account's owner matches none of
    # them; the projection then assigns it to the first person.
    needs_owner: bool = False
    currency: str = "USD"
    fx_rate_to_usd: float = 1.0
    native_balance: Optional[float] = None


class RetirementAccountsOut(BaseModel):
    accounts: list[RetirementAccountEntry]
    pretax_total: float
    roth_total: float
    taxable_investable_total: float
    current_balance: float = 0.0
    education_529_total: float = 0.0
    has_linked_accounts: bool


class StressTestTrajectoryPoint(BaseModel):
    year: int
    ages: dict[str, int]
    balance_real: float
    balance: float
    shortfall: float
    guardrail_triggered: bool


class StressTestBaseOut(BaseModel):
    ending_balance_real: float
    ending_balance: float
    plan_end_year: int
    first_drawdown_year: Optional[int] = None
    depletion_year: Optional[int] = None
    depletion_ages: Optional[dict[str, int]] = None
    guardrail_years: int
    mc_success_pct: Optional[float] = None
    mc_runs: Optional[int] = None
    trajectory: list[StressTestTrajectoryPoint]


class StressTestScenarioOut(BaseModel):
    id: str
    name: str
    description: str
    status: str
    plan_end_year: int
    depletion_year: Optional[int] = None
    depletion_ages: Optional[dict[str, int]] = None
    ending_balance_real: float
    ending_balance: float
    ending_balance_delta_real: float
    guardrail_years: int
    mc_success_pct: Optional[float] = None
    mc_success_delta_pct: Optional[float] = None
    trajectory: list[StressTestTrajectoryPoint]


class RetirementStressTestsOut(BaseModel):
    drawdown_configured: bool
    guardrail_configured: bool
    guardrail_cut_pct: float
    guardrail_trigger_pct: float
    inflation_pct: float
    annual_return_pct: float
    people_names: list[str]
    base: StressTestBaseOut
    scenarios: list[StressTestScenarioOut]
    ltc_in_base_plan: bool = False
    ltc_annual_cost_tested: float = 85000.0
    ltc_duration_years_tested: int = 2
    ltc_scenario: Optional[StressTestScenarioOut] = None


class SolverCurrentPersonOut(BaseModel):
    name: str
    current_age: int
    planned_retirement_age: int
    planned_retirement_year: int
    life_expectancy: int
    pre_medicare_health_monthly: float


class SolverCurrentPlanOut(BaseModel):
    retirement_spending_monthly: Optional[float] = None
    success_pct: Optional[float] = None
    base_success_pct: Optional[float] = None
    ending_balance_real: float
    household_retirement_year: int
    people: list[SolverCurrentPersonOut]


class SolverSafeSpendingOut(BaseModel):
    target_success_pct: int
    status: str
    monthly_amount: Optional[float] = None
    annual_amount: Optional[float] = None
    achieved_success_pct: Optional[float] = None
    delta_vs_current: Optional[float] = None


class SolverSensitivityPointOut(BaseModel):
    target_success_pct: int
    status: str
    monthly_amount: Optional[float] = None
    annual_amount: Optional[float] = None
    achieved_success_pct: Optional[float] = None
    delta_vs_current: Optional[float] = None
    is_selected_target: bool


class SolverIndividualEarliestOut(BaseModel):
    name: str
    current_age: int
    planned_age: int
    life_expectancy: int
    status: str
    earliest_age: Optional[int] = None
    earliest_year: Optional[int] = None
    delta_years: Optional[int] = None
    achieved_success_pct: Optional[float] = None


class SolverJointPersonOut(BaseModel):
    name: str
    current_age: int
    planned_age: int
    earliest_age: int
    delta_years: int


class SolverJointEarliestOut(BaseModel):
    status: str
    earliest_year: Optional[int] = None
    current_household_retirement_year: int
    delta_years: Optional[int] = None
    achieved_success_pct: Optional[float] = None
    people: list[SolverJointPersonOut]


class SolverEarliestRetirementOut(BaseModel):
    individual_note: str
    individual: list[SolverIndividualEarliestOut]
    joint: Optional[SolverJointEarliestOut] = None


class RetirementSolverOut(BaseModel):
    target_success_pct: int
    allowed_targets: list[int]
    min_legacy_real: float
    spending_step: int
    mc_runs: int
    drawdown_configured: bool
    has_drawdown_years: bool
    rsu_vests_preserved: bool
    pre_medicare_health_active: bool
    current_plan: SolverCurrentPlanOut
    safe_spending: SolverSafeSpendingOut
    sensitivity_curve: list[SolverSensitivityPointOut]
    earliest_retirement: SolverEarliestRetirementOut


class ScenarioPersonLeverIn(BaseModel):
    name: str
    retirement_age: int
    ss_claim_age: Optional[int] = None
    ss_monthly_benefit: Optional[float] = None


class ScenarioPersonLeverOut(BaseModel):
    name: str
    retirement_age: int
    ss_claim_age: Optional[int] = None
    ss_monthly_benefit: Optional[float] = None
    effective_ss_monthly_benefit: Optional[float] = None
    ss_benefit_auto_scaled: bool


class ScenarioTrajectoryPoint(BaseModel):
    year: int
    ages: dict[str, int]
    balance_real: float
    balance: float
    shortfall: float


class ScenarioCompareItemOut(BaseModel):
    id: str
    custom_id: Optional[int] = None
    kind: str
    is_base_plan: bool
    name: str
    notes: str
    annual_return_pct: float
    inflation_pct: float
    retirement_spending_monthly: Optional[float] = None
    retirement_spending_annual: Optional[float] = None
    roth_conversion_strategy: str
    roth_conversion_bracket_pct: float
    roth_conversion_annual: float
    roth_conversion_stop_age: Optional[int] = None
    people: list[ScenarioPersonLeverOut]
    drawdown_configured: bool
    retirement_ages: dict[str, int]
    ss_claim_ages: dict[str, Optional[int]]
    first_retirement_year: Optional[int] = None
    plan_end_year: int
    status: str
    depletion_year: Optional[int] = None
    depletion_ages: Optional[dict[str, int]] = None
    mc_success_pct: Optional[float] = None
    mc_runs: Optional[int] = None
    balance_at_age_90_real: Optional[float] = None
    balance_at_age_90: Optional[float] = None
    ending_balance_real: float
    ending_balance: float
    after_tax_ending_balance_real: float
    lifetime_taxes_real: float
    total_roth_conversions_real: float
    ending_balance_delta_real: float
    lifetime_taxes_delta_real: float
    mc_success_delta_pct: Optional[float] = None
    trajectory: list[ScenarioTrajectoryPoint]
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class RetirementScenariosOut(BaseModel):
    people_names: list[str]
    primary_person: str
    base_drawdown_configured: bool
    base_annual_return_pct: float
    base_inflation_pct: float
    scenarios: list[ScenarioCompareItemOut]


class RetirementScenarioCreateIn(BaseModel):
    name: str
    notes: str = ""
    annual_return_pct: Optional[float] = None
    inflation_pct: Optional[float] = None
    retirement_spending_monthly: Optional[float] = None
    roth_conversion_strategy: Optional[str] = None
    roth_conversion_bracket_pct: Optional[float] = None
    roth_conversion_annual: Optional[float] = None
    roth_conversion_stop_age: Optional[int] = None
    people: Optional[list[ScenarioPersonLeverIn]] = None


class RetirementScenarioUpdateIn(BaseModel):
    name: Optional[str] = None
    notes: Optional[str] = None
    annual_return_pct: Optional[float] = None
    inflation_pct: Optional[float] = None
    retirement_spending_monthly: Optional[float] = None
    roth_conversion_strategy: Optional[str] = None
    roth_conversion_bracket_pct: Optional[float] = None
    roth_conversion_annual: Optional[float] = None
    roth_conversion_stop_age: Optional[int] = None
    people: Optional[list[ScenarioPersonLeverIn]] = None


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
    current_value_usd: Optional[float] = None
    vested_value_usd: Optional[float] = None
    unvested_value_usd: Optional[float] = None


class EquityGrantAccount(BaseModel):
    account_id: int
    account_name: str
    grants: list[EquityGrantEntry]
    currency: str = "USD"
    fx_rate_to_usd: float = 1.0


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
    face_amount_usd: Optional[float] = None
    monthly_benefit_usd: Optional[float] = None
    annual_premium_usd: Optional[float] = None


class InsurancePolicyAccount(BaseModel):
    account_id: int
    account_name: str
    # Latest net_worth_snapshot balance on this insurance account. This is the
    # ONLY insurance figure that is a real net-worth asset (whole-life cash
    # value); 0.0 for term-only accounts that have no snapshots.
    cash_value: float
    policies: list[InsurancePolicyEntry]
    currency: str = "USD"
    fx_rate_to_usd: float = 1.0
    native_cash_value: Optional[float] = None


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
    """Return the category name matched by the most specific (longest)
    category_rule keyword found (case-insensitive) in the transaction
    description, breaking equal-length ties by lowest rule id."""
    desc_lower = description.lower()
    rules = conn.execute(
        """
        SELECT cr.keyword AS keyword, c.name AS category_name
        FROM category_rules cr
        JOIN categories c ON c.id = cr.category_id
        ORDER BY LENGTH(cr.keyword) DESC, cr.id ASC
        """
    ).fetchall()
    for rule in rules:
        kw = rule["keyword"].strip().lower()
        if not kw:
            continue
        if kw in desc_lower:
            return rule["category_name"]
    return None


_BANK_PREFIX_RE = re.compile(
    r"^(?:"
    r"POS\s+DEBIT|"
    r"POS\s+PURCHASE|"
    r"DEBIT\s+CARD\s+PURCHASE|"
    r"CHECKCARD|"
    r"ACH\s+DEBIT|"
    r"ACH\s+CREDIT|"
    r"RECURRING\s+PAYMENT|"
    r"ONLINE\s+PAYMENT|"
    r"PURCHASE\s+AUTHORIZED\s+ON\s+\d{1,2}/\d{1,2}"
    r")\s+",
    re.IGNORECASE,
)
_PROCESSOR_PREFIX_RE = re.compile(
    r"^(?:SQ|TST|SP|PP|PAYPAL|CKE|DD|IN)\s*\*\s*",
    re.IGNORECASE,
)
_CARD_ENDING_RE = re.compile(
    r"\b(?:CARD\s+)?ENDING(?:\s+IN)?\s+#?\d+\b",
    re.IGNORECASE,
)
_CARD_NUMBER_RE = re.compile(
    r"\b(?:CARD|CRD)\s*(?:#|X{2,}|\*{2,})?\s*\d{4}\b",
    re.IGNORECASE,
)
_MASKED_DIGITS_RE = re.compile(r"(?<!\w)(?:X{2,}|\*{2,})\d{4}\b", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b")
_FULL_US_DATE_RE = re.compile(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b")
_SHORT_DATE_RE = re.compile(r"\b(?:0?[1-9]|1[0-2])[-/](?:0?[1-9]|[12]\d|3[01])\b")
_MERCHANT_REF_RE = re.compile(r"(?<=\w)\*[A-Za-z0-9-]+")
_NAMED_STORE_RE = re.compile(
    r"\b(?:STORE|STR|UNIT|LOC|BRANCH|STE|NO\.?)\s*#?\s*\d+\b",
    re.IGNORECASE,
)
_HASH_STORE_RE = re.compile(r"(?<!\w)#\s*(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]+")
_LETTER_STORE_RE = re.compile(r"\b[A-Za-z]-\d{3,}\b")
_PAREN_NUM_RE = re.compile(r"\(\s*\d+\s*\)")
_LONG_NUM_RE = re.compile(r"\b\d{3,}\b")


def suggest_merchant_keyword(description: str) -> str:
    """Strip common bank/card noise from a statement description to suggest a
    reusable merchant keyword, falling back to the normalized description."""
    fallback = re.sub(r"\s+", " ", description or "").strip()
    if not fallback:
        return ""
    s = fallback
    for _ in range(2):
        s = _BANK_PREFIX_RE.sub("", s)
        s = _PROCESSOR_PREFIX_RE.sub("", s)
    s = _CARD_ENDING_RE.sub(" ", s)
    s = _CARD_NUMBER_RE.sub(" ", s)
    s = _MASKED_DIGITS_RE.sub(" ", s)
    s = _ISO_DATE_RE.sub(" ", s)
    s = _FULL_US_DATE_RE.sub(" ", s)
    s = _SHORT_DATE_RE.sub(" ", s)
    s = _MERCHANT_REF_RE.sub("", s)
    s = _NAMED_STORE_RE.sub(" ", s)
    s = _HASH_STORE_RE.sub(" ", s)
    s = _LETTER_STORE_RE.sub(" ", s)
    s = _PAREN_NUM_RE.sub(" ", s)
    s = _LONG_NUM_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip("-*#/,.:").strip()
    return s if s else fallback


# ---------------------------------------------------------------------------
# Retirement projection (DESIGN_retirement_drawdown_and_household.md)
#
# Ages are calendar-year ages: in projection year Y a person is
# Y - birth_year. "Retire at R" means the last working (contributing) year is
# the year they turn R; drawdown starts the next year.
# ---------------------------------------------------------------------------

# IRS Uniform Lifetime Table (Pub 590-B, Appendix B, Table III), 2022+.
RMD_UNIFORM_LIFETIME = {
    72: 27.4,
    73: 26.5,
    74: 25.5,
    75: 24.6,
    76: 23.7,
    77: 22.9,
    78: 22.0,
    79: 21.1,
    80: 20.2,
    81: 19.4,
    82: 18.5,
    83: 17.7,
    84: 16.8,
    85: 16.0,
    86: 15.2,
    87: 14.4,
    88: 13.7,
    89: 12.9,
    90: 12.2,
    91: 11.5,
    92: 10.8,
    93: 10.1,
    94: 9.5,
    95: 8.9,
    96: 8.4,
    97: 7.8,
    98: 7.3,
    99: 6.8,
    100: 6.4,
    101: 6.0,
    102: 5.6,
    103: 5.2,
    104: 4.9,
    105: 4.6,
    106: 4.3,
    107: 4.1,
    108: 3.9,
    109: 3.7,
    110: 3.5,
    111: 3.4,
    112: 3.3,
    113: 3.1,
    114: 3.0,
    115: 2.9,
    116: 2.8,
    117: 2.7,
    118: 2.5,
    119: 2.3,
    120: 2.0,
}

EARLY_WITHDRAWAL_PENALTY = 0.10
# 59½ is always reached by the end of the year you turn 60, so pretax
# withdrawals in any earlier calendar year are treated as penalized
# (conservative; no Rule of 55 / 72(t) exceptions).
PENALTY_FREE_AGE = 60
# Pre-Medicare health insurance is paid in retired years before the calendar
# year a person turns 65.
MEDICARE_AGE = 65
DEFAULT_MEDICARE_MONTHLY = 500.0
DEFAULT_LTC_ANNUAL_COST = 85000.0
DEFAULT_LTC_DURATION_YEARS = 2


def rmd_age_for(birth_year: int) -> int:
    """RMD starting age under SECURE 2.0 (born 1960+ → 75)."""
    if birth_year <= 1950:
        return 72
    if birth_year <= 1959:
        return 73
    return 75


def _draw(
    balances: list[float], net_factors: list[float], needed_net: float
) -> tuple[list[float], float]:
    """Withdraw from several balances so that sum(gross * net_factor) covers
    needed_net: first in proportion to balance, then sequentially for whatever
    is left once a balance runs dry. Returns (gross per balance, net obtained)."""
    gross = [0.0] * len(balances)
    total = sum(balances)
    if needed_net <= 0 or total <= 0:
        return gross, 0.0
    got = 0.0
    for k, bal in enumerate(balances):
        gross[k] = min(bal, needed_net * bal / total / net_factors[k])
        got += gross[k] * net_factors[k]
    for k, bal in enumerate(balances):
        left = needed_net - got
        if left <= 1e-9:
            break
        extra = min(bal - gross[k], left / net_factors[k])
        gross[k] += extra
        got += extra * net_factors[k]
    return gross, got


# Federal income tax, 2026 (IRS Rev. Proc. 2025-32, after the OBBBA). Brackets
# are (top of bracket in taxable income, rate); thresholds and the standard
# deduction are indexed to the plan's inflation rate after 2026. Not modeled:
# the 65+ extra standard deduction and senior deduction, NIIT, AMT, IRMAA.
TAX_BASE_YEAR = 2026
FEDERAL_BRACKETS = {
    "mfj": [
        (24800, 0.10),
        (100800, 0.12),
        (211400, 0.22),
        (403550, 0.24),
        (512450, 0.32),
        (768700, 0.35),
        (float("inf"), 0.37),
    ],
    "single": [
        (12400, 0.10),
        (50400, 0.12),
        (105700, 0.22),
        (201775, 0.24),
        (256225, 0.32),
        (640600, 0.35),
        (float("inf"), 0.37),
    ],
}
STANDARD_DEDUCTION = {"mfj": 32200, "single": 16100}
DEFAULT_TAXABLE_DIVIDEND_YIELD_PCT = 1.5

BOND_TENT_SLEEVE_TYPES = {
    "treasury_ladder",
    "tips_ladder",
    "intermediate_bond",
    "cd_money_market",
    "custom",
}
DEFAULT_BOND_TENT_SLEEVE_TYPE = "treasury_ladder"
DEFAULT_BOND_TENT_YEARS_BEFORE = 5
DEFAULT_BOND_TENT_YEARS_AFTER = 10
DEFAULT_BOND_TENT_PEAK_SHIFT_PCT = 40.0
DEFAULT_BOND_TENT_BOND_RETURN_PCT = 4.0
DEFAULT_BOND_TENT_TIPS_REAL_YIELD_PCT = 2.0
DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT = 2.0


def _bond_tent_is_state_tax_exempt(sleeve_type: str, custom_exempt: bool) -> bool:
    if sleeve_type in ("treasury_ladder", "tips_ladder"):
        return True
    if sleeve_type in ("intermediate_bond", "cd_money_market"):
        return False
    return bool(custom_exempt)


def bond_tent_peak_year(people: list[dict]) -> int:
    return max(p["birth_year"] + p["retirement_age"] for p in people) + 1


def bond_tent_schedule(
    people: list[dict],
    this_year: int,
    years: int,
    *,
    enabled: bool,
    sleeve_type: str = DEFAULT_BOND_TENT_SLEEVE_TYPE,
    years_before: int,
    years_after: int,
    peak_shift_pct: float,
    base_return_pct: float,
    base_volatility_pct: float,
    bond_return_pct: float,
    tips_real_yield_pct: float = DEFAULT_BOND_TENT_TIPS_REAL_YIELD_PCT,
    bond_volatility_pct: float = DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT,
    inflation_pct: float = 2.5,
    annual_inflations: Optional[list[float]] = None,
) -> tuple[int, list[float], list[float], list[float], list[float]]:
    peak_year = bond_tent_peak_year(people)
    shifts_pct: list[float] = []
    annual_means: list[float] = []
    annual_volatilities: list[float] = []
    effective_bond_returns: list[float] = []
    for j in range(years):
        year = this_year + j + 1
        year_infl = (
            annual_inflations[j]
            if (annual_inflations is not None and j < len(annual_inflations))
            else inflation_pct
        )
        eff_bond_ret = (
            (year_infl + tips_real_yield_pct) if sleeve_type == "tips_ladder" else bond_return_pct
        )
        if not enabled:
            shift_pct = 0.0
            mu = base_return_pct
            sigma = base_volatility_pct
        else:
            d = year - peak_year
            if d == 0:
                frac = 1.0
            elif d < 0:
                frac = (
                    0.0
                    if (years_before <= 0 or d <= -years_before)
                    else (years_before + d) / years_before
                )
            else:
                frac = (
                    0.0
                    if (years_after <= 0 or d >= years_after)
                    else (years_after - d) / years_after
                )
            w = frac * (peak_shift_pct / 100.0)
            shift_pct = round(w * 100.0, 2)
            mu = (1.0 - w) * base_return_pct + w * eff_bond_ret
            sigma = (
                0.0
                if base_volatility_pct == 0.0
                else math.hypot((1.0 - w) * base_volatility_pct, w * bond_volatility_pct)
            )
        shifts_pct.append(shift_pct)
        annual_means.append(mu)
        annual_volatilities.append(sigma)
        effective_bond_returns.append(eff_bond_ret)
    return peak_year, shifts_pct, annual_means, annual_volatilities, effective_bond_returns


# Permanent IRS 65+ additional standard deduction (2026, indexed to inflation).
SENIOR_STD_DEDUCTION = {"mfj": 1650.0, "single": 2050.0}

# Temporary 2025–2028 OBBBA senior bonus deduction (unindexed, sunsets after 2028).
SENIOR_BONUS_DEDUCTION_PER_PERSON = 6000.0
SENIOR_BONUS_PHASEOUT_START = {"mfj": 150000.0, "single": 75000.0}
SENIOR_BONUS_PHASEOUT_RATE = 0.06
SENIOR_BONUS_FIRST_YEAR = 2025
SENIOR_BONUS_LAST_YEAR = 2028

# Net Investment Income Tax (IRC § 1411, statutory unindexed thresholds).
NIIT_RATE = 0.038
NIIT_THRESHOLD = {"mfj": 250000.0, "single": 200000.0}

# 2026 CMS Medicare Part B + Part D IRMAA surcharges per person per year
# (above standard Part B $202.90/mo). Each tuple is:
#   (upper_magi_limit_2026, strict_upper, annual_surcharge_per_person_2026)
# Monthly Part B + Part D surcharges:
#   Tier 0: $0.00 + $0.00  = $0.00/mo   ($0.00/yr)
#   Tier 1: $81.20 + $14.50 = $95.70/mo  ($1,148.40/yr)
#   Tier 2: $202.90 + $37.50 = $240.40/mo ($2,884.80/yr)
#   Tier 3: $324.60 + $60.40 = $385.00/mo ($4,620.00/yr)
#   Tier 4: $446.30 + $83.30 = $529.60/mo ($6,355.20/yr)
#   Tier 5: $487.00 + $91.00 = $578.00/mo ($6,936.00/yr)
IRMAA_TIERS = {
    "mfj": (
        (218000.0, False, 0.0),
        (274000.0, False, 1148.40),
        (342000.0, False, 2884.80),
        (410000.0, False, 4620.00),
        (750000.0, True, 6355.20),
        (float("inf"), False, 6936.00),
    ),
    "single": (
        (109000.0, False, 0.0),
        (137000.0, False, 1148.40),
        (171000.0, False, 2884.80),
        (205000.0, False, 4620.00),
        (500000.0, True, 6355.20),
        (float("inf"), False, 6936.00),
    ),
}
# Social Security counted as federal ordinary income (the maximum share; this
# household's other retirement income puts it there). States like NJ don't tax it.
SS_TAXABLE_SHARE = 0.85
ROTH_CONVERSION_STRATEGIES = {"none", "fill_bracket", "fixed"}
WITHDRAWAL_ORDERS = {"pretax_first", "roth_first"}
SPENDING_PATTERNS = {"constant", "smile"}


def spending_smile_change(age: float, annual_spending: float) -> float:
    """Blanchett (2014) "retirement spending smile": the real (after-inflation)
    change in spending from one year to the next, by household age and annual
    spending in today's dollars, capped at ±1% a year as planners using it do.
    The research covers ages 60–90; below 60 spending is held flat rather than
    extrapolating the curve (which would have it rise)."""
    if age < 60:
        return 0.0
    change = 0.00008 * age**2 - 0.0125 * age - 0.0066 * math.log(max(annual_spending, 1.0)) + 0.546
    return max(-0.01, min(0.01, change))


@lru_cache(maxsize=512)
def _ordinary_segments(
    status: str, scale: float, extra_deduction: float = 0.0
) -> tuple[tuple[float, float], ...]:
    """(top of segment in ordinary income, federal marginal rate): 0% up to
    the standard deduction (+ any 65+ additional/bonus deduction), then each
    bracket, all scaled for inflation."""
    deduction = STANDARD_DEDUCTION[status] * scale + extra_deduction
    return ((deduction, 0.0),) + tuple(
        (deduction + top * scale, rate) for top, rate in FEDERAL_BRACKETS[status]
    )


def _federal_tax_from_segs(ordinary_income: float, segs: tuple[tuple[float, float], ...]) -> float:
    if ordinary_income <= 0.0:
        return 0.0
    tax, floor = 0.0, 0.0
    for top, rate in segs:
        if ordinary_income <= floor:
            break
        capped = ordinary_income if ordinary_income < top else top
        tax += (capped - floor) * rate
        floor = top
    return tax


def federal_tax(
    ordinary_income: float, status: str, scale: float, extra_deduction: float = 0.0
) -> float:
    if ordinary_income <= 0.0:
        return 0.0
    return _federal_tax_from_segs(
        ordinary_income, _ordinary_segments(status, scale, extra_deduction)
    )


def federal_marginal_rate(
    ordinary_income: float, status: str, scale: float, extra_deduction: float = 0.0
) -> float:
    """Rate on the last dollar of ordinary_income (0 within the deduction)."""
    return next(
        rate
        for top, rate in _ordinary_segments(status, scale, extra_deduction)
        if ordinary_income <= top
    )


def bracket_room(
    ordinary_income: float,
    bracket_rate: float,
    status: str,
    scale: float,
    extra_deduction: float = 0.0,
) -> float:
    """Ordinary income that can be added before leaving the bracket_rate bracket."""
    top = next(
        t
        for t, rate in _ordinary_segments(status, scale, extra_deduction)
        if abs(rate - bracket_rate) < 1e-9
    )
    return top - ordinary_income if top > ordinary_income else 0.0


def _gross_for_net_from_segs(
    needed_net: float,
    base_income: float,
    segs: tuple[tuple[float, float], ...],
    other_rate: float,
    cap: float,
) -> float:
    """Same as _gross_for_net, reusing precomputed federal bracket segments."""
    withdrawn, income, left = 0.0, base_income, needed_net
    for top, rate in segs:
        if left <= 1e-9 or withdrawn >= cap:
            break
        if income >= top:
            continue
        per_dollar = 1 - rate - other_rate
        if per_dollar <= 0:
            break
        take = top - income
        needed_take = left / per_dollar
        if needed_take < take:
            take = needed_take
        rem_cap = cap - withdrawn
        if rem_cap < take:
            take = rem_cap
        withdrawn += take
        income += take
        left -= take * per_dollar
    return withdrawn


def _gross_for_net(
    needed_net: float,
    base_income: float,
    status: str,
    scale: float,
    other_rate: float,
    cap: float,
    extra_deduction: float = 0.0,
) -> float:
    """Smallest pretax withdrawal W (≤ cap) whose after-tax amount
    W − (federal tax increase) − other_rate·W covers needed_net, walking the
    federal brackets up from base_income. other_rate = state tax + penalty."""
    return _gross_for_net_from_segs(
        needed_net,
        base_income,
        _ordinary_segments(status, scale, extra_deduction),
        other_rate,
        cap,
    )


def senior_bonus_deduction(
    year: int, status: str, seniors_65_plus: int, magi: float, enabled: bool
) -> float:
    """Temporary 2025–2028 OBBBA $6,000 senior bonus deduction (unindexed)."""
    if (
        not enabled
        or seniors_65_plus <= 0
        or not (SENIOR_BONUS_FIRST_YEAR <= year <= SENIOR_BONUS_LAST_YEAR)
    ):
        return 0.0
    excess = magi - SENIOR_BONUS_PHASEOUT_START[status]
    if excess <= 0.0:
        return SENIOR_BONUS_DEDUCTION_PER_PERSON * seniors_65_plus
    per_person = SENIOR_BONUS_DEDUCTION_PER_PERSON - SENIOR_BONUS_PHASEOUT_RATE * excess
    return per_person * seniors_65_plus if per_person > 0.0 else 0.0


def compute_niit(net_investment_income: float, magi: float, status: str) -> float:
    """3.8% Net Investment Income Tax above unindexed statutory thresholds."""
    if net_investment_income <= 0.0:
        return 0.0
    excess = magi - NIIT_THRESHOLD[status]
    if excess <= 0.0:
        return 0.0
    return NIIT_RATE * (net_investment_income if net_investment_income < excess else excess)


def irmaa_tier_and_surcharge(magi: float, status: str, scale: float) -> tuple[int, float]:
    """Return (tier_index, annual_surcharge_per_person) for 2026 CMS IRMAA tiers."""
    tiers = IRMAA_TIERS[status]
    for idx, (limit, strict_upper, base_annual) in enumerate(tiers):
        threshold = limit * scale
        if (magi < threshold) if strict_upper else (magi <= threshold):
            return idx, base_annual * scale
    return len(tiers) - 1, tiers[-1][2] * scale


_FLOW_KEYS = (
    "contributions",
    "need",
    "healthcare",
    "healthcare_pre_medicare",
    "healthcare_medicare",
    "healthcare_ltc",
    "healthcare_real",
    "ss_income",
    "other_income",
    "rental_income",
    "rmd",
    "rsu_vest",
    "rsu_vest_after_tax",
    "roth_conversion",
    "ordinary_income",
    "withdrawal_taxable",
    "withdrawal_pretax",
    "withdrawal_roth",
    "taxes",
    "capital_gains_tax",
    "dividend_income",
    "dividend_tax",
    "bond_interest_income",
    "bond_interest_state_tax_saved",
    "niit_tax",
    "irmaa_surcharge",
    "magi",
    "senior_deduction",
    "penalties",
    "shortfall",
    "living_spending",
    "total_spendable_income",
    "total_outflow",
    "total_spendable_income_real",
    "total_outflow_real",
    "life_event_inflow",
    "life_event_outflow",
    "withdrawal_529",
)


def _cumulative_inflation(
    years: int,
    inflation_pct: float,
    annual_inflations: Optional[list[float]] = None,
) -> list[float]:
    infl = 1 + inflation_pct / 100.0
    if annual_inflations is None:
        return [infl**i for i in range(years + 1)]
    cum = [1.0]
    for idx in range(years):
        rate = annual_inflations[idx] if idx < len(annual_inflations) else inflation_pct
        cum.append(cum[-1] * (1 + rate / 100.0))
    return cum


def compute_projection(
    people: list[dict],
    pretax_by_person: dict[str, float],
    roth_by_person: dict[str, float],
    taxable_total: float,
    annual_return_pct: float,
    state_tax_rate_pct: float = 0.0,
    inflation_pct: float = 2.5,
    retirement_spending_monthly: Optional[float] = None,
    other_income_monthly: float = 0.0,
    healthcare_inflation_pct: float = 5.0,
    capital_gains_tax_rate_pct: float = 0.0,
    taxable_cost_basis_pct: float = 100.0,
    roth_conversion_strategy: str = "none",
    roth_conversion_bracket_pct: float = 22.0,
    roth_conversion_annual: float = 0.0,
    roth_conversion_stop_age: Optional[int] = None,
    withdrawal_order: str = "pretax_first",
    spending_pattern: str = "constant",
    guardrail_trigger_pct: float = 20.0,
    guardrail_cut_pct: float = 0.0,
    heir_tax_rate_pct: float = 22.0,
    rsu_vests: Optional[list[tuple[int, float]]] = None,
    rsu_vest_tax_rate_pct: float = 40.0,
    annual_returns: Optional[list[float]] = None,
    this_year: Optional[int] = None,
    mc_only: bool = False,
    annual_inflations: Optional[list[float]] = None,
    ss_cut_pct: float = 0.0,
    ss_cut_start_year: Optional[int] = None,
    rental_income_annual: float = 0.0,
    rental_income_growth_pct: Optional[float] = None,
    rental_taxable_pct: float = 100.0,
    rental_income_end_age: Optional[int] = None,
    life_events: Optional[list[dict]] = None,
    education_529_total: float = 0.0,
    ltc_enabled: bool = False,
    ltc_annual_cost: float = DEFAULT_LTC_ANNUAL_COST,
    ltc_duration_years: int = DEFAULT_LTC_DURATION_YEARS,
    taxable_dividend_yield_pct: float = DEFAULT_TAXABLE_DIVIDEND_YIELD_PCT,
    senior_bonus_deduction_enabled: bool = False,
    bond_tent_enabled: bool = False,
    bond_tent_sleeve_type: str = DEFAULT_BOND_TENT_SLEEVE_TYPE,
    bond_tent_years_before: int = DEFAULT_BOND_TENT_YEARS_BEFORE,
    bond_tent_years_after: int = DEFAULT_BOND_TENT_YEARS_AFTER,
    bond_tent_peak_shift_pct: float = DEFAULT_BOND_TENT_PEAK_SHIFT_PCT,
    bond_tent_bond_return_pct: float = DEFAULT_BOND_TENT_BOND_RETURN_PCT,
    bond_tent_tips_real_yield_pct: float = DEFAULT_BOND_TENT_TIPS_REAL_YIELD_PCT,
    bond_tent_state_tax_exempt: bool = True,
    mc_outcome_only: bool = False,
) -> list:
    """Deterministic year-by-year household projection from today until the
    last person reaches their life expectancy.

    Row 0 is today's balances. Each later row is one calendar year:
      1. A person past their life expectancy rolls their pretax/Roth money
         into the first surviving person's (spousal rollover). Two people
         alive file jointly, one files single.
      2. Start of year:
         - RMDs (pretax ÷ Uniform Lifetime divisor, from the RMD age).
         - Taxes on base income: federal brackets on RMDs, other income, and
           85% of SS, plus state_tax_rate_pct on all but SS.
         - In drawdown years the need is retirement_spending_monthly × 12
           (inflated; with spending_pattern="smile" also scaled each year by
           spending_smile_change at the living people's average age) plus
           each retired person's pre_medicare_health_monthly before
           MEDICARE_AGE (inflated at healthcare_inflation_pct). With a
           guardrail_cut_pct, the spending goal (not health insurance) is cut
           by that much in any drawdown year that starts with the portfolio,
           after inflation, more than guardrail_trigger_pct below its value at
           the start of the first drawdown year. The
           need plus base taxes, less SS, other income, and RMDs, is
           withdrawn taxable (grossed up for capital gains tax on the gain
           share) → pretax (grossed up through the federal brackets, state
           tax, and the 10% penalty before PENALTY_FREE_AGE) → Roth, or with
           withdrawal_order="roth_first", taxable → Roth → pretax. A
           surplus is reinvested in taxable; an uncovered gap is a shortfall.
         - Then Roth conversions, in retired years before each person's RMD
           age (or roth_conversion_stop_age): "fill_bracket" converts up to
           the top of the roth_conversion_bracket_pct federal bracket on top
           of everything above, including that year's pretax spending
           withdrawals; "fixed" converts roth_conversion_annual (today's
           dollars). Both split by pretax balance. The conversion's tax is
           paid from taxable, then withheld from the converted Roth money,
           then from pretax.
      3. Growth compounds monthly at return/12, and each working person's
         monthly contributions go into their pretax/Roth buckets and the
         household taxable bucket.

    Drawdown starts in the first year everyone still alive is retired: while
    one person works, their salary is assumed to cover living costs and their
    employer plan the family's health insurance, and conversions would stack
    on top of that salary. Without a
    retirement_spending_monthly, only RMDs, conversions, and their taxes move
    money. Salaries aren't modeled, so working-year taxes are not either.

    The taxable bucket tracks cost basis with the average-cost method: it
    starts at taxable_cost_basis_pct of today's balance, contributions and
    reinvested money add basis dollar for dollar, growth adds none, and each
    withdrawal removes basis in proportion. Dividends taxed along the way and
    the step-up in basis at death are not modeled.

    rsu_vests are unvested stock grants as (vest year, value today). Each grows
    at the year's return until its vest year; at the start of that year it is
    taxed at rsu_vest_tax_rate_pct (sell-to-cover, on top of salary) and the
    rest goes into the taxable bucket with that amount as its basis.

    pretax_balance_after_tax values leftover pretax money at heir_tax_rate_pct.
    annual_returns (one % per projected year) lets Monte Carlo reuse this
    function; by default every year earns annual_return_pct.
    """
    this_year = this_year or datetime.now(timezone.utc).year
    names = [p["name"] for p in people]
    n = len(people)
    cur_age = [this_year - p["birth_year"] for p in people]
    rmd_ages = [rmd_age_for(p["birth_year"]) for p in people]
    stop_ages = [
        min(rmd_ages[k], roth_conversion_stop_age) if roth_conversion_stop_age else rmd_ages[k]
        for k in range(n)
    ]
    pretax = [float(pretax_by_person.get(nm, 0.0)) for nm in names]
    roth = [float(roth_by_person.get(nm, 0.0)) for nm in names]
    taxable = float(taxable_total)
    basis = taxable * taxable_cost_basis_pct / 100.0
    education_529 = max(0.0, float(education_529_total))
    enabled_events = sorted(
        (ev for ev in (life_events or []) if ev.get("enabled", True)),
        key=lambda ev: (ev["start_year"], ev["end_year"], ev.get("id", 0)),
    )
    state = state_tax_rate_pct / 100.0
    cg_tax_rate = capital_gains_tax_rate_pct / 100.0
    heir_rate = heir_tax_rate_pct / 100.0
    infl = 1 + inflation_pct / 100.0
    health_infl = 1 + healthcare_inflation_pct / 100.0
    years = max(max(p["life_expectancy"] - a for p, a in zip(people, cur_age)), 0)
    is_state_exempt = _bond_tent_is_state_tax_exempt(
        bond_tent_sleeve_type, bond_tent_state_tax_exempt
    )
    if bond_tent_enabled:
        _, shifts_pct, tent_means, _, eff_bond_rets = bond_tent_schedule(
            people,
            this_year,
            years,
            enabled=True,
            sleeve_type=bond_tent_sleeve_type,
            years_before=bond_tent_years_before,
            years_after=bond_tent_years_after,
            peak_shift_pct=bond_tent_peak_shift_pct,
            base_return_pct=annual_return_pct,
            base_volatility_pct=0.0,
            bond_return_pct=bond_tent_bond_return_pct,
            tips_real_yield_pct=bond_tent_tips_real_yield_pct,
            bond_volatility_pct=0.0,
            inflation_pct=inflation_pct,
            annual_inflations=annual_inflations,
        )
    else:
        shifts_pct = []
        tent_means = []
        eff_bond_rets = []
    if annual_returns is not None:
        returns = annual_returns
    else:
        returns = tent_means if bond_tent_enabled else [annual_return_pct] * years
    cum_infl = _cumulative_inflation(years, inflation_pct, annual_inflations)
    base_tax_scale = infl ** max(this_year - TAX_BASE_YEAR, 0)

    def row(i: int, ages: list[int], phase: str, flows: dict) -> dict:
        total = sum(pretax) + sum(roth) + taxable
        out = {
            "year": this_year + i,
            "age": ages[0],
            "ages": dict(zip(names, ages)),
            "phase": phase,
            "balance": round(total, 2),
            "balance_real": round(total / cum_infl[i], 2),
            "pretax_balance": round(sum(pretax), 2),
            "roth_balance": round(sum(roth), 2),
            "taxable_balance": round(taxable, 2),
            "taxable_basis": round(basis, 2),
            "pretax_by_person": {nm: round(v, 2) for nm, v in zip(names, pretax)},
            "roth_by_person": {nm: round(v, 2) for nm, v in zip(names, roth)},
            "pretax_balance_after_tax": round(sum(pretax) * (1 - heir_rate), 2),
            "education_529_balance": round(education_529, 2),
            "bond_tent_shift_pct": flows.pop("bond_tent_shift_pct", 0.0),
            "expected_return_pct": flows.pop("expected_return_pct", 0.0),
            "federal_marginal_rate": flows.pop("federal_marginal_rate", 0.0),
            "life_events": flows.pop("life_events", []),
            "flags": flows.pop("flags", []),
        }
        out.update({k: round(flows.get(k, 0.0), 2) for k in _FLOW_KEYS})
        return out

    pending_rsus = [[max(year, this_year + 1), float(value)] for year, value in (rsu_vests or [])]
    # Pre-extract per-person scalars to avoid repeated dict lookups in Monte Carlo loops.
    life_exps = [p["life_expectancy"] for p in people]
    ret_ages = [p["retirement_age"] for p in people]
    pre_med_annual = [p.get("pre_medicare_health_monthly", 0.0) * 12 for p in people]
    med_annual = [p.get("medicare_monthly", 0.0) * 12 for p in people]
    ss_claim_ages = [p.get("ss_claim_age") for p in people]
    ss_annual = [
        float(p["ss_monthly_benefit"]) * 12 if p.get("ss_monthly_benefit") else 0.0 for p in people
    ]
    c_pre_list = [p["contrib_pretax_monthly"] for p in people]
    c_roth_list = [p["contrib_roth_monthly"] for p in people]
    c_tax_list = [p["contrib_taxable_monthly"] for p in people]
    div_yield = taxable_dividend_yield_pct / 100.0
    if mc_only and mc_outcome_only:
        if years == 0:
            _pt_init = pretax[0] + pretax[1] if n == 2 else sum(pretax)
            _rt_init = roth[0] + roth[1] if n == 2 else sum(roth)
            return [(this_year, round(_pt_init + _rt_init + taxable, 2), False)]
        rows: list = []
    elif mc_only:
        _pt_init = pretax[0] + pretax[1] if n == 2 else sum(pretax)
        _rt_init = roth[0] + roth[1] if n == 2 else sum(roth)
        rows = [(this_year, round(_pt_init + _rt_init + taxable, 2), False)]
    else:
        rows = [row(0, cur_age, "accumulation", {})]
    smile = 1.0  # real spending multiplier, starting at the first drawdown year
    guardrail_start: Optional[float] = None  # real portfolio at household retirement
    magi_history: dict[int, float] = {}
    has_events = bool(enabled_events)
    has_rsus = bool(pending_rsus)
    for i in range(1, years + 1):
        yr = this_year + i
        ages = [a + i for a in cur_age]
        alive = [ages[k] <= life_exps[k] for k in range(n)]
        survivors: list[int] = []
        for k in range(n):
            if alive[k]:
                survivors.append(k)
        n_survivors = len(survivors)
        if n_survivors < n and n_survivors:
            s = survivors[0]
            for k in range(n):
                if not alive[k]:
                    pretax[s] += pretax[k]
                    roth[s] += roth[k]
                    pretax[k] = roth[k] = 0.0
        status = "mfj" if n_survivors >= 2 else "single"
        if annual_inflations is None:
            scale = infl ** (yr - TAX_BASE_YEAR if yr > TAX_BASE_YEAR else 0)
        elif yr <= TAX_BASE_YEAR:
            scale = 1.0
        elif this_year >= TAX_BASE_YEAR:
            scale = base_tax_scale * cum_infl[i]
        else:
            scale = cum_infl[i] / cum_infl[TAX_BASE_YEAR - this_year]
        working = [alive[k] and ages[k] <= ret_ages[k] for k in range(n)]
        retired = [alive[k] and not working[k] for k in range(n)]
        retired_year = bool(n_survivors)
        if retired_year:
            for k in survivors:
                if not retired[k]:
                    retired_year = False
                    break
        in_drawdown = retired_year and retirement_spending_monthly is not None
        t = cum_infl[i - 1]  # flows happen at the start of the year
        flags: list[str] = []

        health_factor = health_infl ** (i - 1)
        healthcare_pre_medicare = 0.0
        healthcare_medicare = 0.0
        ltc_count = 0
        ltc_people: list[str] = []
        if in_drawdown:
            check_ltc = ltc_enabled and ltc_annual_cost > 0
            for k in range(n):
                if retired[k]:
                    ak = ages[k]
                    if ak < MEDICARE_AGE:
                        healthcare_pre_medicare += pre_med_annual[k] * health_factor
                    else:
                        healthcare_medicare += med_annual[k] * health_factor
                    if check_ltc and ak > life_exps[k] - ltc_duration_years:
                        ltc_count += 1
                        if not mc_only:
                            ltc_people.append(names[k])
        healthcare_ltc = ltc_count * ltc_annual_cost * health_factor
        if ltc_people:
            flags.append(f"LTC: {', '.join(ltc_people)}")
        healthcare = healthcare_pre_medicare + healthcare_medicare + healthcare_ltc
        guardrail = False
        if in_drawdown and guardrail_cut_pct > 0:
            _pt_sum = pretax[0] + pretax[1] if n == 2 else sum(pretax)
            _rt_sum = roth[0] + roth[1] if n == 2 else sum(roth)
            start_real = (_pt_sum + _rt_sum + taxable) / t
            if guardrail_start is None:
                guardrail_start = start_real
            guardrail = start_real < guardrail_start * (1 - guardrail_trigger_pct / 100.0)
            if guardrail and not mc_only:
                flags.append(f"Guardrail: spending cut {guardrail_cut_pct:g}%")
        cut = 1 - guardrail_cut_pct / 100.0 if guardrail else 1.0
        living_spending = retirement_spending_monthly * 12 * t * smile * cut if in_drawdown else 0.0
        need = living_spending + healthcare
        if in_drawdown and spending_pattern == "smile":
            age_sum = 0
            for k in survivors:
                age_sum += ages[k]
            household_age = age_sum / n_survivors
            smile *= 1 + spending_smile_change(household_age, retirement_spending_monthly * 12)
        other = other_income_monthly * 12 * t if in_drawdown else 0.0
        rental_active = in_drawdown and (
            rental_income_end_age is None or ages[0] < rental_income_end_age
        )
        if rental_active and rental_income_annual > 0.0:
            rental_scale = (
                t
                if rental_income_growth_pct is None
                else (1 + rental_income_growth_pct / 100.0) ** (i - 1)
            )
            rental = rental_income_annual * rental_scale
            taxable_rental = rental * (rental_taxable_pct / 100.0)
        else:
            rental = 0.0
            taxable_rental = 0.0
        ss = 0.0
        for k in range(n):
            claim_age = ss_claim_ages[k]
            if alive[k] and claim_age is not None and ss_annual[k] and ages[k] >= claim_age:
                ss += ss_annual[k] * t
        if ss_cut_pct > 0 and (ss_cut_start_year is None or yr >= ss_cut_start_year):
            ss *= 1.0 - ss_cut_pct / 100.0

        rmd_total = 0.0
        for k in range(n):
            if alive[k] and ages[k] >= rmd_ages[k] and pretax[k] > 0:
                age_k = ages[k]
                amount = pretax[k] / RMD_UNIFORM_LIFETIME[age_k if age_k < 120 else 120]
                pretax[k] -= amount
                rmd_total += amount

        # Senior deduction & Medicare counts for this year.
        seniors_raw = 0
        irmaa_eligible = 0
        for k in range(n):
            if ages[k] >= MEDICARE_AGE:
                if alive[k]:
                    seniors_raw += 1
                if retired[k]:
                    irmaa_eligible += 1
        max_seniors = 2 if status == "mfj" else 1
        seniors_65_plus = seniors_raw if seniors_raw < max_seniors else max_seniors
        perm_senior_ded = SENIOR_STD_DEDUCTION[status] * seniors_65_plus * scale

        # Yearly taxable bond interest & dividends computed on start-of-year balance BEFORE rsu_vest lands.
        # Interest and dividends are part of total return paid out as cash; cost basis is unchanged.
        if bond_tent_enabled:
            w_shift = shifts_pct[i - 1] / 100.0
            bond_yield_rate = eff_bond_rets[i - 1] / 100.0
            if bond_yield_rate < 0.0:
                bond_yield_rate = 0.0
            elif bond_yield_rate > 1.0:
                bond_yield_rate = 1.0
            bond_interest_income = taxable * w_shift * bond_yield_rate
        else:
            w_shift = 0.0
            bond_interest_income = 0.0
        dividend_income = taxable * (1.0 - w_shift) * div_yield
        taxable -= dividend_income + bond_interest_income
        dividend_tax = dividend_income * cg_tax_rate
        state_taxable_bond_interest = 0.0 if is_state_exempt else bond_interest_income
        bond_interest_state_tax_saved = state * bond_interest_income if is_state_exempt else 0.0

        # Start-of-year 2-year-lookback IRMAA (i in (1, 2) resolves from current-year MAGI).
        if i >= 3 and irmaa_eligible > 0:
            _m_prev = magi_history[i - 2]
            _lim0, _strict0, _amt0 = IRMAA_TIERS[status][0]
            _thr0 = _lim0 * scale
            if (_m_prev < _thr0) if _strict0 else (_m_prev <= _thr0):
                irmaa_surcharge = irmaa_eligible * _amt0 * scale
            else:
                irmaa_surcharge = (
                    irmaa_eligible * irmaa_tier_and_surcharge(_m_prev, status, scale)[1]
                )
        else:
            irmaa_surcharge = 0.0

        active_events = (
            [ev for ev in enabled_events if ev["start_year"] <= yr <= ev["end_year"]]
            if has_events
            else []
        )
        life_event_inflow = 0.0
        life_event_outflow = 0.0
        life_event_ordinary_income = 0.0
        life_event_flat_ordinary_income = 0.0
        life_event_cg_income = 0.0
        life_event_flat_tax = 0.0
        life_event_cg_tax = 0.0
        life_event_529_eligible = 0.0
        active_event_calcs: list[tuple[dict, float, float, bool]] = []
        for ev in active_events:
            gross = float(ev["amount"]) * (t if ev.get("inflation_adjusted", True) else 1.0)
            ev_tax = 0.0
            is_prog_ord = False
            if ev["direction"] == "inflow":
                life_event_inflow += gross
                tax_mode = ev.get("tax_mode", "tax_free")
                override = ev.get("tax_rate_override_pct")
                if tax_mode == "ordinary_income":
                    if override is None:
                        life_event_ordinary_income += gross
                        is_prog_ord = True
                    else:
                        life_event_flat_ordinary_income += gross
                        ev_tax = gross * (float(override) / 100.0)
                        life_event_flat_tax += ev_tax
                elif tax_mode == "capital_gains":
                    life_event_cg_income += gross
                    rate = (float(override) / 100.0) if override is not None else cg_tax_rate
                    ev_tax = gross * rate
                    life_event_cg_tax += ev_tax
            else:
                life_event_outflow += gross
                if ev.get("use_529_first"):
                    life_event_529_eligible += gross
            if not mc_only:
                active_event_calcs.append((ev, gross, ev_tax, is_prog_ord))

        base_non_event_income = (
            rmd_total + other + taxable_rental + SS_TAXABLE_SHARE * ss + bond_interest_income
        )
        income = base_non_event_income + life_event_ordinary_income
        base_magi = (
            income + life_event_flat_ordinary_income + life_event_cg_income + dividend_income
        )
        bonus_ded = (
            senior_bonus_deduction(
                yr, status, seniors_65_plus, base_magi, senior_bonus_deduction_enabled
            )
            if (
                senior_bonus_deduction_enabled
                and seniors_65_plus > 0
                and SENIOR_BONUS_FIRST_YEAR <= yr <= SENIOR_BONUS_LAST_YEAR
            )
            else 0.0
        )
        extra_ded = perm_senior_ded + bonus_ded
        segs = _ordinary_segments(status, scale, extra_ded)
        fed_tax_charged = _federal_tax_from_segs(income, segs)
        taxes = (
            fed_tax_charged
            + state
            * (
                rmd_total
                + other
                + taxable_rental
                + life_event_ordinary_income
                + state_taxable_bond_interest
            )
            + life_event_flat_tax
            + life_event_cg_tax
            + dividend_tax
            + irmaa_surcharge
        )
        penalties = wd_taxable = wd_pretax = wd_roth = 0.0
        realized_gains = 0.0
        cg_tax = life_event_cg_tax
        niit_tax = 0.0
        wd_529 = (
            (education_529 if education_529 < life_event_529_eligible else life_event_529_eligible)
            if life_event_529_eligible > 0 and education_529 > 0
            else 0.0
        )
        education_529 -= wd_529
        penalized: set[str] = set()

        def draw_taxable(gap: float) -> float:
            nonlocal taxable, basis, taxes, cg_tax, wd_taxable, realized_gains
            if gap <= 0 or taxable <= 0:
                return gap
            gain_share = 1.0 - basis / taxable
            if gain_share < 0.0:
                gain_share = 0.0
            net_factor = 1.0 - gain_share * cg_tax_rate
            w = gap / net_factor
            if taxable < w:
                w = taxable
            basis -= w * basis / taxable
            taxable -= w
            gain = w * gain_share
            realized_gains += gain
            gain_tax = gain * cg_tax_rate
            taxes += gain_tax
            cg_tax += gain_tax
            wd_taxable += w
            return gap - w * net_factor

        def draw_pretax(gap: float) -> float:
            nonlocal income, taxes, penalties, wd_pretax, fed_tax_charged
            if gap <= 0:
                return gap
            total_pretax = pretax[0] + pretax[1] if n == 2 else sum(pretax)
            if total_pretax <= 0:
                return gap
            shares = [pretax[k] / total_pretax for k in range(n)]
            pen_rate = 0.0
            for k in range(n):
                if ages[k] < PENALTY_FREE_AGE:
                    pen_rate += shares[k] * EARLY_WITHDRAWAL_PENALTY
            w = _gross_for_net_from_segs(
                gap,
                income,
                segs,
                state + pen_rate,
                total_pretax,
            )
            fed_new = _federal_tax_from_segs(income + w, segs)
            fed_extra = fed_new - fed_tax_charged
            extra = fed_extra + state * w
            for k in range(n):
                pretax[k] -= w * shares[k]
                if not mc_only and w > 0 and ages[k] < PENALTY_FREE_AGE and shares[k] > 0:
                    penalized.add(names[k])
            income += w
            fed_tax_charged = fed_new
            taxes += extra
            penalties += w * pen_rate
            wd_pretax += w
            return gap - (w - extra - w * pen_rate)

        def draw_roth(gap: float) -> float:
            nonlocal wd_roth
            if gap <= 0:
                return gap
            total_roth = roth[0] + roth[1] if n == 2 else sum(roth)
            if total_roth <= 0:
                return gap
            w = gap if gap < total_roth else total_roth
            inv_total = w / total_roth
            for k in range(n):
                roth[k] -= roth[k] * inv_total
            wd_roth += w
            return gap - w

        # RSUs vesting this year land in the brokerage after sell-to-cover tax.
        if has_rsus:
            rsu_vest = sum(v for year, v in pending_rsus if year == yr)
            if rsu_vest:
                pending_rsus = [[year, v] for year, v in pending_rsus if year != yr]
                has_rsus = bool(pending_rsus)
        else:
            rsu_vest = 0.0
        rsu_tax = rsu_vest * rsu_vest_tax_rate_pct / 100.0  # withheld from the shares
        if rsu_vest:
            taxable += rsu_vest - rsu_tax
            basis += rsu_vest - rsu_tax
            if not mc_only:
                flags.append(f"RSUs vest: {round(rsu_vest):,} before tax")

        # 1. Spending (plus tax on RMDs, dividends, and other income): taxable first,
        #    then pretax and Roth in withdrawal_order. Hold surplus cash until after
        #    Roth conversions and tax reconciliation so it pays taxes before selling shares.
        gap = (
            need
            + life_event_outflow
            - wd_529
            + taxes
            - ss
            - other
            - rental
            - rmd_total
            - life_event_inflow
            - dividend_income
            - bond_interest_income
        )
        taxes += rsu_tax
        surplus = 0.0
        if gap < 0:
            surplus = -gap
            gap = 0.0
        if gap > 0.0:
            gap = draw_taxable(gap)
            if gap > 0.0:
                if withdrawal_order == "roth_first":
                    gap = draw_pretax(draw_roth(gap))
                else:
                    gap = draw_roth(draw_pretax(gap))

        # 2. Roth conversion sized on top of the spending withdrawals, so
        #    "fill the bracket" means total ordinary income tops out there.
        eligible: list[int] = []
        eligible_pretax = 0.0
        if retired_year and roth_conversion_strategy != "none":
            for k in range(n):
                if retired[k] and ages[k] < stop_ages[k] and pretax[k] > 0:
                    eligible.append(k)
                    eligible_pretax += pretax[k]
        conversion = 0.0
        if eligible and roth_conversion_strategy == "fill_bracket":
            target_rate = roth_conversion_bracket_pct / 100.0
            for seg_top, seg_rate in segs:
                if -1e-9 < seg_rate - target_rate < 1e-9:
                    conversion = seg_top - income if seg_top > income else 0.0
                    break
        elif eligible and roth_conversion_strategy == "fixed":
            conversion = roth_conversion_annual * t
        if eligible_pretax < conversion:
            conversion = eligible_pretax
        if conversion > 0:
            for k in eligible:
                moved = conversion * pretax[k] / eligible_pretax
                pretax[k] -= moved
                roth[k] += moved
            fed_new_conv = _federal_tax_from_segs(income + conversion, segs)
            fed_conv = fed_new_conv - fed_tax_charged
            conversion_tax = fed_conv + state * conversion
            income += conversion
            fed_tax_charged = fed_new_conv
            taxes += conversion_tax
            # Pay from surplus cash first, then taxable, else withhold from the
            # converted Roth money; pretax last.
            used_surplus = surplus if surplus < conversion_tax else conversion_tax
            surplus -= used_surplus
            rem_conv = conversion_tax - used_surplus
            if rem_conv > 0:
                gap += draw_pretax(draw_roth(draw_taxable(rem_conv)))

        # 3. Post-conversion tax reconciliation for senior bonus phaseout, NIIT,
        #    and years 1–2 fallback IRMAA.
        final_bonus_ded = bonus_ded
        final_extra_ded = extra_ded
        check_senior_bonus = (
            senior_bonus_deduction_enabled
            and seniors_65_plus > 0
            and SENIOR_BONUS_FIRST_YEAR <= yr <= SENIOR_BONUS_LAST_YEAR
        )
        niit_thresh = NIIT_THRESHOLD[status]
        check_irmaa_fallback = (i == 1 or i == 2) and irmaa_eligible > 0
        irmaa_first_lim, irmaa_first_strict, irmaa_first_amt = IRMAA_TIERS[status][0]
        irmaa_first_thresh = irmaa_first_lim * scale
        for _ in range(5):
            magi = (
                income
                + life_event_flat_ordinary_income
                + life_event_cg_income
                + realized_gains
                + dividend_income
            )
            nii = (
                realized_gains
                + life_event_cg_income
                + dividend_income
                + taxable_rental
                + bond_interest_income
            )
            if check_senior_bonus:
                final_bonus_ded = senior_bonus_deduction(yr, status, seniors_65_plus, magi, True)
            else:
                final_bonus_ded = 0.0
            final_extra_ded = perm_senior_ded + final_bonus_ded
            if final_extra_ded == extra_ded:
                target_fed_tax = fed_tax_charged
                final_segs = segs
            else:
                final_segs = _ordinary_segments(status, scale, final_extra_ded)
                target_fed_tax = _federal_tax_from_segs(income, final_segs)
            if nii > 0.0 and magi > niit_thresh:
                excess = magi - niit_thresh
                target_niit = NIIT_RATE * (nii if nii < excess else excess)
            else:
                target_niit = 0.0
            if check_irmaa_fallback:
                if (
                    (magi < irmaa_first_thresh)
                    if irmaa_first_strict
                    else (magi <= irmaa_first_thresh)
                ):
                    target_irmaa = irmaa_eligible * irmaa_first_amt * scale
                else:
                    target_irmaa = irmaa_eligible * irmaa_tier_and_surcharge(magi, status, scale)[1]
            else:
                target_irmaa = irmaa_surcharge
            delta_due = (
                (target_fed_tax - fed_tax_charged)
                + (target_niit - niit_tax)
                + (target_irmaa - irmaa_surcharge)
            )
            if -0.005 < delta_due < 0.005:
                break
            fed_tax_charged = target_fed_tax
            niit_tax = target_niit
            irmaa_surcharge = target_irmaa
            taxes += delta_due
            extra_ded = final_extra_ded
            segs = final_segs
            if delta_due > 0:
                used = surplus if surplus < delta_due else delta_due
                surplus -= used
                rem = delta_due - used
                if rem > 0:
                    rem = draw_taxable(rem)
                    if rem > 0:
                        if withdrawal_order == "roth_first":
                            rem = draw_pretax(draw_roth(rem))
                        else:
                            rem = draw_roth(draw_pretax(rem))
                        gap += rem
            else:
                surplus += -delta_due

        # 4. Reinvest any remaining cash surplus (increases taxable balance & cost basis).
        if surplus > 0:
            taxable += surplus
            basis += surplus

        magi = (
            income
            + life_event_flat_ordinary_income
            + life_event_cg_income
            + realized_gains
            + dividend_income
        )
        magi_history[i] = magi
        senior_deduction = perm_senior_ded + final_bonus_ded
        ordinary_income = income

        if not mc_only:
            for name in names:
                if name in penalized:
                    flags.append(f"{name}: 10% early-withdrawal penalty")

            # IRMAA cliff warning flag when any living person is age >= 63.
            if (retired_year or rmd_total > 0) and any(
                alive[k] and ages[k] >= MEDICARE_AGE - 2 for k in range(n)
            ):
                tier_full = irmaa_tier_and_surcharge(magi, status, scale)[0]
                if tier_full > 0:
                    causes: list[str] = []
                    if (
                        conversion > 0
                        and tier_full
                        > irmaa_tier_and_surcharge(magi - conversion, status, scale)[0]
                    ):
                        causes.append("Roth conversion")
                    if (
                        rmd_total > 0
                        and tier_full > irmaa_tier_and_surcharge(magi - rmd_total, status, scale)[0]
                    ):
                        causes.append("RMD")
                    if (
                        not causes
                        and conversion > 0
                        and rmd_total > 0
                        and tier_full
                        > irmaa_tier_and_surcharge(magi - conversion - rmd_total, status, scale)[0]
                    ):
                        causes = ["Roth conversion", "RMD"]
                    if causes:
                        flags.append(f"IRMAA cliff (Tier {tier_full}): {' + '.join(causes)}")

        shortfall = gap if gap > 0.005 else 0.0
        if shortfall and not mc_only:
            flags.append("shortfall")

        ret_i = returns[i - 1]
        g = 1 + (ret_i if ret_i > -99.0 else -99.0) / 100.0 / 12.0
        growth = g**12
        annuity = (growth - 1) / (g - 1) if g != 1 else 12.0
        contributions = 0.0
        taxable_contrib = 0.0
        for k in range(n):
            if working[k]:
                c_pre = c_pre_list[k]
                c_roth = c_roth_list[k]
                c_tax = c_tax_list[k]
                pretax[k] = pretax[k] * growth + c_pre * annuity
                roth[k] = roth[k] * growth + c_roth * annuity
                taxable_contrib += c_tax
                contributions += 12 * (c_pre + c_roth + c_tax)
            else:
                pretax[k] *= growth
                roth[k] *= growth
        taxable = taxable * growth + taxable_contrib * annuity
        basis += taxable_contrib * 12
        education_529 *= growth
        if has_rsus:
            for pending in pending_rsus:
                pending[1] *= growth

        if mc_only:
            has_sf = shortfall > 0.0 and round(shortfall, 2) > 0
            if mc_outcome_only:
                if has_sf:
                    return [(yr, 0.0, True)]
                if i == years:
                    _pt_end = pretax[0] + pretax[1] if n == 2 else sum(pretax)
                    _rt_end = roth[0] + roth[1] if n == 2 else sum(roth)
                    return [(yr, round((_pt_end + _rt_end + taxable) / cum_infl[i], 2), False)]
                continue
            _pt_end = pretax[0] + pretax[1] if n == 2 else sum(pretax)
            _rt_end = roth[0] + roth[1] if n == 2 else sum(roth)
            rows.append((yr, round((_pt_end + _rt_end + taxable) / cum_infl[i], 2), has_sf))
            continue

        prog_event_tax = (
            (
                (
                    federal_tax(
                        base_non_event_income + life_event_ordinary_income,
                        status,
                        scale,
                        extra_deduction=final_extra_ded,
                    )
                    - federal_tax(
                        base_non_event_income,
                        status,
                        scale,
                        extra_deduction=final_extra_ded,
                    )
                )
                + state * life_event_ordinary_income
            )
            if life_event_ordinary_income > 0
            else 0.0
        )

        row_life_events: list[dict] = []
        wd_529_left = wd_529
        for ev, gross, ev_tax, is_prog_ord in active_event_calcs:
            if ev["direction"] == "inflow":
                if is_prog_ord and life_event_ordinary_income > 0:
                    ev_tax = prog_event_tax * (gross / life_event_ordinary_income)
                row_life_events.append(
                    {
                        "id": ev["id"],
                        "name": ev["name"],
                        "preset": ev.get("preset"),
                        "direction": "inflow",
                        "gross_amount": round(gross, 2),
                        "net_amount": round(gross - ev_tax, 2),
                        "tax": round(ev_tax, 2),
                        "withdrawal_529": 0.0,
                    }
                )
            else:
                ev_wd_529 = 0.0
                if ev.get("use_529_first") and wd_529_left > 0:
                    ev_wd_529 = min(wd_529_left, gross)
                    wd_529_left -= ev_wd_529
                row_life_events.append(
                    {
                        "id": ev["id"],
                        "name": ev["name"],
                        "preset": ev.get("preset"),
                        "direction": "outflow",
                        "gross_amount": round(gross, 2),
                        "net_amount": round(gross, 2),
                        "tax": 0.0,
                        "withdrawal_529": round(ev_wd_529, 2),
                    }
                )

        total_spendable_income = (
            ss
            + other
            + rental
            + rmd_total
            + (rsu_vest - rsu_tax)
            + life_event_inflow
            + wd_529
            + dividend_income
            + bond_interest_income
            + wd_taxable
            + wd_pretax
            + wd_roth
        )
        total_outflow = need + life_event_outflow + taxes + penalties

        rows.append(
            row(
                i,
                ages,
                "drawdown" if retired_year else "accumulation",
                {
                    "contributions": contributions,
                    "need": need,
                    "living_spending": living_spending,
                    "healthcare": healthcare,
                    "healthcare_pre_medicare": healthcare_pre_medicare,
                    "healthcare_medicare": healthcare_medicare,
                    "healthcare_ltc": healthcare_ltc,
                    "healthcare_real": healthcare / t,
                    "ss_income": ss,
                    "other_income": other,
                    "rental_income": rental,
                    "rmd": rmd_total,
                    "rsu_vest": rsu_vest,
                    "rsu_vest_after_tax": rsu_vest - rsu_tax,
                    "roth_conversion": conversion,
                    "ordinary_income": ordinary_income,
                    "withdrawal_taxable": wd_taxable,
                    "withdrawal_pretax": wd_pretax,
                    "withdrawal_roth": wd_roth,
                    "taxes": taxes,
                    "capital_gains_tax": cg_tax,
                    "dividend_income": dividend_income,
                    "dividend_tax": dividend_tax,
                    "bond_interest_income": bond_interest_income,
                    "bond_interest_state_tax_saved": bond_interest_state_tax_saved,
                    "bond_tent_shift_pct": shifts_pct[i - 1] if bond_tent_enabled else 0.0,
                    "expected_return_pct": round(returns[i - 1], 2),
                    "niit_tax": niit_tax,
                    "irmaa_surcharge": irmaa_surcharge,
                    "magi": magi,
                    "senior_deduction": senior_deduction,
                    "penalties": penalties,
                    "shortfall": shortfall,
                    "total_spendable_income": total_spendable_income,
                    "total_outflow": total_outflow,
                    "total_spendable_income_real": total_spendable_income / t,
                    "total_outflow_real": total_outflow / t,
                    "life_event_inflow": life_event_inflow,
                    "life_event_outflow": life_event_outflow,
                    "withdrawal_529": wd_529,
                    "life_events": row_life_events,
                    "federal_marginal_rate": round(
                        100
                        * federal_marginal_rate(
                            ordinary_income, status, scale, extra_deduction=final_extra_ded
                        ),
                        1,
                    )
                    if retired_year
                    else 0.0,
                    "flags": flags,
                },
            )
        )
    return rows


def after_tax_wealth(
    row: dict, capital_gains_tax_rate_pct: float, heir_tax_rate_pct: float
) -> float:
    """What a row's balances are worth after tax: pretax at the heirs' rate,
    taxable less capital gains tax on its unrealized gain, Roth in full."""
    gain = max(row["taxable_balance"] - row["taxable_basis"], 0.0)
    return (
        row["pretax_balance"] * (1 - heir_tax_rate_pct / 100.0)
        + row["taxable_balance"]
        - gain * capital_gains_tax_rate_pct / 100.0
        + row["roth_balance"]
    )


def summarize_projection(
    rows: list[dict],
    drawdown_configured: bool,
    inflation_pct: float,
    capital_gains_tax_rate_pct: float,
    heir_tax_rate_pct: float,
    annual_inflations: Optional[list[float]] = None,
) -> dict:
    """Headline results; totals are in today's dollars (row i ÷ cum_infl[i])."""
    cum_infl = _cumulative_inflation(max(len(rows) - 1, 0), inflation_pct, annual_inflations)
    real = lambda key: [r[key] / cum_infl[i] for i, r in enumerate(rows)]
    first_dd = next((i for i, r in enumerate(rows) if r["phase"] == "drawdown"), None)
    at_retirement = rows[first_dd - 1] if first_dd else None
    depleted = next((r for r in rows if r["shortfall"] > 0), None)
    penalty = next((r for r in rows if r["penalties"] > 0), None)
    # SS and other income inflate with spending, so the highest ratio is the
    # one once every person's SS has started.
    coverage = [
        (r["ss_income"] + r["other_income"] + r["rental_income"]) / r["need"]
        for r in rows
        if r["need"] > 0
    ]
    end = rows[-1]
    return {
        "drawdown_configured": drawdown_configured,
        "first_retirement_year": at_retirement["year"] if at_retirement else None,
        "balance_at_first_retirement": at_retirement["balance"] if at_retirement else None,
        "balance_at_first_retirement_real": at_retirement["balance_real"]
        if at_retirement
        else None,
        "depletion_year": depleted["year"] if depleted else None,
        "depletion_ages": depleted["ages"] if depleted else None,
        "plan_end_year": end["year"],
        "balance_at_plan_end": end["balance"],
        "balance_at_plan_end_real": end["balance_real"],
        "first_penalty_year": penalty["year"] if penalty else None,
        "income_coverage_pct": round(min(max(coverage), 1.0) * 100, 1) if coverage else None,
        "lifetime_taxes_real": round(sum(real("taxes")) + sum(real("penalties")), 2),
        "lifetime_niit_real": round(sum(real("niit_tax")), 2),
        "lifetime_irmaa_real": round(sum(real("irmaa_surcharge")), 2),
        "lifetime_dividend_tax_real": round(sum(real("dividend_tax")), 2),
        "lifetime_bond_interest_state_tax_saved_real": round(
            sum(real("bond_interest_state_tax_saved")), 2
        ),
        "irmaa_cliff_years": sum(
            any(f.startswith("IRMAA cliff") for f in r["flags"]) for r in rows
        ),
        "lifetime_pre_medicare_real": round(
            sum(
                r["healthcare_pre_medicare"] / cum_infl[i - 1] for i, r in enumerate(rows) if i >= 1
            ),
            2,
        ),
        "lifetime_medicare_real": round(
            sum(r["healthcare_medicare"] / cum_infl[i - 1] for i, r in enumerate(rows) if i >= 1),
            2,
        ),
        "lifetime_ltc_real": round(
            sum(r["healthcare_ltc"] / cum_infl[i - 1] for i, r in enumerate(rows) if i >= 1),
            2,
        ),
        "lifetime_healthcare_real": round(
            sum(r["healthcare"] / cum_infl[i - 1] for i, r in enumerate(rows) if i >= 1),
            2,
        ),
        "total_rmds_real": round(sum(real("rmd")), 2),
        "peak_rmd_real": round(max(real("rmd")), 2),
        "total_roth_conversions_real": round(sum(real("roth_conversion")), 2),
        "guardrail_years": sum(any(f.startswith("Guardrail") for f in r["flags"]) for r in rows),
        "after_tax_wealth_at_plan_end_real": round(
            after_tax_wealth(end, capital_gains_tax_rate_pct, heir_tax_rate_pct)
            / cum_infl[len(rows) - 1],
            2,
        ),
    }


MONTE_CARLO_RUNS = 1000
# Fixed seed: the same inputs always give the same odds, so the number only
# moves when an assumption or balance changes.
MONTE_CARLO_SEED = 20261206


def _freeze_projection_value(val):
    if isinstance(val, dict):
        return tuple(sorted((k, _freeze_projection_value(v)) for k, v in val.items()))
    if isinstance(val, (list, tuple)):
        return tuple(_freeze_projection_value(v) for v in val)
    return val


def _mc_schedule_for_kwargs(
    kwargs: dict,
    years: int,
    mean_return_pct: float,
    volatility_pct: float,
    bond_volatility_pct: float,
) -> tuple[Optional[tuple[float, ...]], Optional[tuple[float, ...]]]:
    if not kwargs.get("bond_tent_enabled"):
        return None, None
    _, _, mus, sigs, _ = bond_tent_schedule(
        kwargs["people"],
        kwargs["this_year"],
        years,
        enabled=True,
        sleeve_type=kwargs.get("bond_tent_sleeve_type", DEFAULT_BOND_TENT_SLEEVE_TYPE),
        years_before=kwargs.get("bond_tent_years_before", DEFAULT_BOND_TENT_YEARS_BEFORE),
        years_after=kwargs.get("bond_tent_years_after", DEFAULT_BOND_TENT_YEARS_AFTER),
        peak_shift_pct=kwargs.get("bond_tent_peak_shift_pct", DEFAULT_BOND_TENT_PEAK_SHIFT_PCT),
        base_return_pct=mean_return_pct,
        base_volatility_pct=volatility_pct,
        bond_return_pct=kwargs.get("bond_tent_bond_return_pct", DEFAULT_BOND_TENT_BOND_RETURN_PCT),
        tips_real_yield_pct=kwargs.get(
            "bond_tent_tips_real_yield_pct", DEFAULT_BOND_TENT_TIPS_REAL_YIELD_PCT
        ),
        bond_volatility_pct=bond_volatility_pct,
        inflation_pct=kwargs.get("inflation_pct", 2.5),
        annual_inflations=kwargs.get("annual_inflations"),
    )
    return tuple(mus), tuple(sigs)


@lru_cache(maxsize=256)
def _run_monte_carlo_cached(
    frozen_kwargs: tuple,
    years: int,
    mean_return_pct: float,
    volatility_pct: float,
    runs: int,
    return_overrides: Optional[tuple[tuple[int, float], ...]] = None,
    base_years: Optional[int] = None,
    annual_means: Optional[tuple[float, ...]] = None,
    annual_volatilities: Optional[tuple[float, ...]] = None,
) -> tuple[float, tuple[tuple[int, float, float, float], ...]]:
    kwargs: dict = {}
    for k, v in frozen_kwargs:
        if k == "people":
            kwargs[k] = [dict(person) for person in v]
        elif k in ("pretax_by_person", "roth_by_person"):
            kwargs[k] = dict(v)
        elif k == "rsu_vests" and v is not None:
            kwargs[k] = [tuple(item) for item in v]
        elif k == "life_events" and v is not None:
            kwargs[k] = [dict(ev) for ev in v]
        elif k == "annual_inflations" and v is not None:
            kwargs[k] = list(v)
        else:
            kwargs[k] = v

    overrides = dict(return_overrides) if return_overrides else {}

    def _mu(j: int) -> float:
        return (
            annual_means[j]
            if (annual_means is not None and j < len(annual_means))
            else mean_return_pct
        )

    def _sig(j: int) -> float:
        return (
            annual_volatilities[j]
            if (annual_volatilities is not None and j < len(annual_volatilities))
            else volatility_pct
        )

    # With 0% volatility, every Gaussian draw equals mean_return_pct (or annual_means[j]) identically.
    if volatility_pct == 0.0:
        returns = [_mu(j) for j in range(years)]
        for idx, val in overrides.items():
            if 0 <= idx < years:
                returns[idx] = val
        mc_rows = compute_projection(**kwargs, annual_returns=returns, mc_only=True)
        success_pct = 0.0 if any(sf for _, _, sf in mc_rows) else 100.0
        bands = tuple((year, bal, bal, bal) for year, bal, _ in mc_rows)
        return success_pct, bands

    rng = random.Random(MONTE_CARLO_SEED)
    draw_base = years if base_years is None else min(base_years, years)
    paths = [[rng.gauss(_mu(j), _sig(j)) for j in range(draw_base)] for _ in range(runs)]
    if years > draw_base:
        for path in paths:
            path.extend(rng.gauss(_mu(j), _sig(j)) for j in range(draw_base, years))
    if overrides:
        for path in paths:
            for idx, val in overrides.items():
                if 0 <= idx < years:
                    path[idx] = val
    successes = 0
    by_year: list[list[float]] = []
    years_out: list[int] = []
    for returns in paths:
        mc_rows = compute_projection(**kwargs, annual_returns=returns, mc_only=True)
        if not any(sf for _, _, sf in mc_rows):
            successes += 1
        if not by_year:
            by_year = [[] for _ in mc_rows]
            years_out = [y for y, _, _ in mc_rows]
        for col, (_, bal, _) in zip(by_year, mc_rows):
            col.append(bal)

    def pct(sorted_col: list[float], q: float) -> float:
        return round(sorted_col[int(q * (len(sorted_col) - 1))], 2)

    bands_list = []
    for year, col in zip(years_out, by_year):
        col.sort()
        bands_list.append((year, pct(col, 0.1), pct(col, 0.5), pct(col, 0.9)))
    return round(100.0 * successes / runs, 1), tuple(bands_list)


def run_monte_carlo(
    projection_kwargs: dict,
    years: int,
    mean_return_pct: float,
    volatility_pct: float,
    runs: int = MONTE_CARLO_RUNS,
    return_overrides: Optional[tuple[tuple[int, float], ...]] = None,
    base_years: Optional[int] = None,
    annual_means: Optional[tuple[float, ...]] = None,
    annual_volatilities: Optional[tuple[float, ...]] = None,
) -> dict:
    """Run compute_projection over `runs` random return sequences (normal
    annual returns, mean_return_pct ± volatility_pct). A run succeeds when it
    never has a shortfall. Returns the success rate and 10th/50th/90th
    percentile balances per year in today's dollars."""
    frozen = _freeze_projection_value(projection_kwargs)
    norm_overrides = tuple(sorted(return_overrides)) if return_overrides else None
    norm_base_years = None if (base_years is None or base_years == years) else base_years
    norm_means = tuple(annual_means) if annual_means is not None else None
    norm_vols = tuple(annual_volatilities) if annual_volatilities is not None else None
    success_pct, bands = _run_monte_carlo_cached(
        frozen,
        years,
        mean_return_pct,
        volatility_pct,
        runs,
        norm_overrides,
        norm_base_years,
        norm_means,
        norm_vols,
    )
    return {
        "runs": runs,
        "success_pct": success_pct,
        "volatility_pct": volatility_pct,
        "bands_real": [
            {"year": year, "p10": p10, "p50": p50, "p90": p90} for year, p10, p50, p90 in bands
        ],
    }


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


_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_FX_REMOTE_URL = "https://open.er-api.com/v6/latest/USD"


def _normalize_currency(raw: str) -> str:
    code = raw.strip().upper()
    if not _CURRENCY_RE.match(code):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid currency code '{raw}'. Must be 3 ASCII letters (e.g., USD, HKD).",
        )
    return code


def _ensure_currency_configured(conn: sqlite3.Connection, currency: str) -> None:
    row = conn.execute("SELECT 1 FROM fx_rates WHERE currency = ?", (currency,)).fetchone()
    if row is None:
        raise HTTPException(
            status_code=400,
            detail=f"No FX rate configured for currency '{currency}'. Add an FX rate first.",
        )


def _fx_rate_map(conn: sqlite3.Connection) -> dict[str, float]:
    rows = conn.execute("SELECT currency, rate_to_usd FROM fx_rates").fetchall()
    rates = {r["currency"]: float(r["rate_to_usd"]) for r in rows}
    rates["USD"] = 1.0
    return rates


def _convert_usd(value: float, currency: str, rates: dict[str, float]) -> float:
    if currency == "USD":
        return value
    return _cents(value * rates.get(currency, 1.0))


def _fetch_remote_fx_rates(timeout: float = 10.0) -> dict[str, float]:
    req = urllib.request.Request(
        _FX_REMOTE_URL,
        headers={"Accept": "application/json", "User-Agent": "HindsFinanceDashboard/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("result") != "success" or not isinstance(payload.get("rates"), dict):
        raise ValueError("Unexpected FX rate payload from remote provider")
    result: dict[str, float] = {"USD": 1.0}
    for raw_code, raw_per_usd in payload["rates"].items():
        code = str(raw_code).strip().upper()
        if not _CURRENCY_RE.match(code) or code == "USD":
            continue
        if isinstance(raw_per_usd, bool) or not isinstance(raw_per_usd, (int, float)):
            continue
        per_usd = float(raw_per_usd)
        if not math.isfinite(per_usd) or per_usd <= 0:
            continue
        result[code] = round(1.0 / per_usd, 8)
    return result


def _list_fx_rate_entries(conn: sqlite3.Connection) -> list[FxRateOut]:
    rows = conn.execute(
        """
        SELECT f.currency, f.rate_to_usd, f.source, f.updated_at,
               COUNT(a.id) AS account_count
        FROM fx_rates f
        LEFT JOIN accounts a ON a.currency = f.currency
        GROUP BY f.currency
        """
    ).fetchall()
    builtin_order = {code: idx for idx, code in enumerate(database.BUILTIN_CURRENCIES)}
    sorted_rows = sorted(
        rows,
        key=lambda r: (
            0 if r["currency"] in builtin_order else 1,
            builtin_order.get(r["currency"], 0),
            r["currency"],
        ),
    )
    return [
        FxRateOut(
            currency=r["currency"],
            rate_to_usd=float(r["rate_to_usd"]),
            source=r["source"],
            updated_at=r["updated_at"],
            is_builtin=r["currency"] in builtin_order,
            account_count=int(r["account_count"]),
        )
        for r in sorted_rows
    ]


@app.get("/api/fx-rates", response_model=FxRatesListOut)
def list_fx_rates(conn: sqlite3.Connection = Depends(get_db)):
    return FxRatesListOut(
        base_currency="USD",
        builtin_currencies=list(database.BUILTIN_CURRENCIES),
        rates=_list_fx_rate_entries(conn),
    )


@app.put("/api/fx-rates/{currency}", response_model=FxRateOut)
def upsert_fx_rate(currency: str, body: FxRateIn, conn: sqlite3.Connection = Depends(get_db)):
    code = _normalize_currency(currency)
    if code == "USD":
        raise HTTPException(status_code=400, detail="USD is the base currency and is fixed at 1.0")
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        """
        INSERT INTO fx_rates (currency, rate_to_usd, source, updated_at)
        VALUES (?, ?, 'manual', ?)
        ON CONFLICT (currency) DO UPDATE SET
            rate_to_usd = excluded.rate_to_usd,
            source = 'manual',
            updated_at = excluded.updated_at
        """,
        (code, float(body.rate_to_usd), now_utc),
    )
    entries = {e.currency: e for e in _list_fx_rate_entries(conn)}
    return entries[code]


@app.delete("/api/fx-rates/{currency}")
def delete_fx_rate(currency: str, conn: sqlite3.Connection = Depends(get_db)):
    code = _normalize_currency(currency)
    if code in database.BUILTIN_CURRENCIES:
        raise HTTPException(status_code=400, detail=f"Built-in currency '{code}' cannot be deleted")
    exists = conn.execute("SELECT 1 FROM fx_rates WHERE currency = ?", (code,)).fetchone()
    if exists is None:
        raise HTTPException(status_code=404, detail=f"Currency '{code}' not found")
    in_use = conn.execute(
        "SELECT COUNT(*) AS n FROM accounts WHERE currency = ?", (code,)
    ).fetchone()["n"]
    if in_use:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete '{code}': {in_use} account(s) still use this currency",
        )
    conn.execute("DELETE FROM fx_rates WHERE currency = ?", (code,))
    return {"status": "ok", "currency": code}


@app.post("/api/fx-rates/fetch", response_model=FxRatesFetchOut)
def fetch_fx_rates(conn: sqlite3.Connection = Depends(get_db)):
    try:
        remote = _fetch_remote_fx_rates()
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        ValueError,
    ) as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Could not fetch latest FX rates while offline or provider unreachable: {exc}",
        ) from exc

    tracked_rows = conn.execute("SELECT currency FROM fx_rates WHERE currency != 'USD'").fetchall()
    tracked = [r["currency"] for r in tracked_rows]
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    updated: list[str] = []
    skipped: list[str] = []
    for code in tracked:
        raw_rate = remote.get(code)
        if raw_rate is None or not isinstance(raw_rate, (int, float)):
            skipped.append(code)
            continue
        rate = float(raw_rate)
        if not math.isfinite(rate) or rate <= 0:
            skipped.append(code)
            continue
        conn.execute(
            "UPDATE fx_rates SET rate_to_usd = ?, source = 'fetched', updated_at = ? "
            "WHERE currency = ?",
            (rate, fetched_at, code),
        )
        updated.append(code)

    return FxRatesFetchOut(
        base_currency="USD",
        updated=updated,
        skipped=skipped,
        fetched_at=fetched_at,
        rates=_list_fx_rate_entries(conn),
    )


@app.get("/api/accounts", response_model=list[AccountOut])
def list_accounts(conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute("SELECT * FROM accounts ORDER BY name").fetchall()
    return [AccountOut(**row_to_dict(r)) for r in rows]


_VALID_ACCOUNT_TYPES = {
    "checking",
    "savings",
    "credit",
    "investment",
    "retirement",
    "loan",
    "real_estate",
    "insurance",
    "529",
}

# Tax treatment buckets (see DESIGN_retirement_and_tax_treatment.md):
#   pretax  — Traditional 401(k)/IRA/Rollover IRA: RMDs at 73/75, withdrawals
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
    currency = _normalize_currency(account.currency)
    _ensure_currency_configured(conn, currency)
    cur = conn.execute(
        "INSERT INTO accounts (name, type, owner, aliases, tax_treatment, beneficiary, currency)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            account.name,
            account.type,
            account.owner,
            account.aliases,
            account.tax_treatment,
            account.beneficiary,
            currency,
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
    if "currency" in updates:
        if updates["currency"] is None:
            raise HTTPException(status_code=400, detail="currency cannot be null")
        norm_currency = _normalize_currency(updates["currency"])
        _ensure_currency_configured(conn, norm_currency)
        updates["currency"] = norm_currency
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


def _normalize_category_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="Category name cannot be empty")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise HTTPException(
            status_code=422, detail="Category name cannot contain control characters"
        )
    if len(cleaned) > 80:
        raise HTTPException(status_code=422, detail="Category name must be 80 characters or fewer")
    return cleaned


def _category_out(row: sqlite3.Row) -> CategoryOut:
    return CategoryOut(
        id=row["id"],
        name=row["name"],
        is_income=bool(row["is_income"]),
        is_default=row["name"] in DEFAULT_CATEGORY_NAMES,
    )


@app.get("/api/categories", response_model=list[CategoryOut])
def list_categories(conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute(
        "SELECT id, name, is_income FROM categories ORDER BY name COLLATE NOCASE, name"
    ).fetchall()
    return [_category_out(r) for r in rows]


@app.post("/api/categories", response_model=CategoryOut)
def create_category(category: CategoryIn, conn: sqlite3.Connection = Depends(get_db)):
    name = _normalize_category_name(category.name)
    dup = conn.execute("SELECT id FROM categories WHERE LOWER(name) = LOWER(?)", (name,)).fetchone()
    if dup is not None:
        raise HTTPException(status_code=400, detail="Category name already exists")
    try:
        cur = conn.execute(
            "INSERT INTO categories (name, is_income) VALUES (?, ?)",
            (name, int(category.is_income)),
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="Category name already exists")
    row = conn.execute(
        "SELECT id, name, is_income FROM categories WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return _category_out(row)


@app.patch("/api/categories/{category_id}", response_model=CategoryOut)
def update_category(
    category_id: int,
    patch: CategoryPatch,
    conn: sqlite3.Connection = Depends(get_db),
):
    existing = conn.execute(
        "SELECT id, name, is_income FROM categories WHERE id = ?", (category_id,)
    ).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Category not found")
    if existing["name"] in DEFAULT_CATEGORY_NAMES:
        raise HTTPException(status_code=400, detail="Default categories cannot be modified")

    updates = patch.model_dump(exclude_unset=True)
    if "name" in updates:
        if updates["name"] is None:
            raise HTTPException(status_code=422, detail="Category name cannot be empty")
        new_name = _normalize_category_name(updates["name"])
        dup = conn.execute(
            "SELECT id FROM categories WHERE LOWER(name) = LOWER(?) AND id != ?",
            (new_name, category_id),
        ).fetchone()
        if dup is not None:
            raise HTTPException(status_code=400, detail="Category name already exists")
        updates["name"] = new_name
    if "is_income" in updates:
        if updates["is_income"] is None:
            raise HTTPException(status_code=422, detail="is_income cannot be null")
        updates["is_income"] = int(updates["is_income"])

    if updates:
        assignments = ", ".join(f"{col} = ?" for col in updates)
        try:
            conn.execute(
                f"UPDATE categories SET {assignments} WHERE id = ?",
                (*updates.values(), category_id),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=400, detail="Category name already exists")
        if "name" in updates and updates["name"] != existing["name"]:
            conn.execute(
                "UPDATE transactions SET category = ? WHERE category = ?",
                (updates["name"], existing["name"]),
            )

    row = conn.execute(
        "SELECT id, name, is_income FROM categories WHERE id = ?", (category_id,)
    ).fetchone()
    return _category_out(row)


@app.delete("/api/categories/{category_id}")
def delete_category(category_id: int, conn: sqlite3.Connection = Depends(get_db)):
    existing = conn.execute(
        "SELECT id, name, is_income FROM categories WHERE id = ?", (category_id,)
    ).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Category not found")
    if existing["name"] in DEFAULT_CATEGORY_NAMES:
        raise HTTPException(status_code=400, detail="Default categories cannot be deleted")

    tx_count = conn.execute(
        "SELECT COUNT(*) AS n FROM transactions WHERE category = ?", (existing["name"],)
    ).fetchone()["n"]
    if tx_count > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete: {tx_count} transactions reference this category",
        )
    budget_count = conn.execute(
        "SELECT COUNT(*) AS n FROM budgets WHERE category_id = ? AND ROUND(amount, 2) > 0",
        (category_id,),
    ).fetchone()["n"]
    if budget_count > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete: {budget_count} budgets reference this category",
        )
    rule_count = conn.execute(
        "SELECT COUNT(*) AS n FROM category_rules WHERE category_id = ?", (category_id,)
    ).fetchone()["n"]
    if rule_count > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete: {rule_count} category rules reference this category",
        )

    conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Category rules (used by auto-categorization on import)
# ---------------------------------------------------------------------------


def _clean_rule_keyword(keyword: str) -> str:
    cleaned = keyword.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="keyword must not be blank")
    if len(cleaned) > 200:
        raise HTTPException(status_code=422, detail="keyword must be 200 characters or fewer")
    return cleaned


def _ensure_unique_rule_keyword(
    conn: sqlite3.Connection, cleaned: str, exclude_id: Optional[int] = None
) -> None:
    if exclude_id is None:
        dup = conn.execute(
            "SELECT id FROM category_rules WHERE LOWER(TRIM(keyword)) = LOWER(?)",
            (cleaned,),
        ).fetchone()
    else:
        dup = conn.execute(
            "SELECT id FROM category_rules WHERE LOWER(TRIM(keyword)) = LOWER(?) AND id != ?",
            (cleaned, exclude_id),
        ).fetchone()
    if dup is not None:
        raise HTTPException(
            status_code=409,
            detail=f"A category rule for keyword '{cleaned}' already exists",
        )


def _fetch_category_rule_out(conn: sqlite3.Connection, rule_id: int) -> CategoryRuleOut:
    row = conn.execute(
        """
        SELECT cr.id, cr.keyword, cr.category_id, c.name AS category_name
        FROM category_rules cr
        JOIN categories c ON c.id = cr.category_id
        WHERE cr.id = ?
        """,
        (rule_id,),
    ).fetchone()
    return CategoryRuleOut(**row_to_dict(row))


@app.get("/api/category-rules", response_model=list[CategoryRuleOut])
def list_category_rules(
    q: Optional[str] = Query(None),
    category_id: Optional[int] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
):
    sql = """
        SELECT cr.id, cr.keyword, cr.category_id, c.name AS category_name
        FROM category_rules cr
        JOIN categories c ON c.id = cr.category_id
    """
    params: list = []
    if category_id is not None:
        sql += " WHERE cr.category_id = ?"
        params.append(category_id)
    sql += " ORDER BY LOWER(cr.keyword) ASC, cr.id ASC"
    rows = conn.execute(sql, params).fetchall()
    q_clean = q.strip().lower() if q is not None else ""
    result: list[CategoryRuleOut] = []
    for r in rows:
        if q_clean and q_clean not in (r["keyword"] or "").lower():
            continue
        result.append(CategoryRuleOut(**row_to_dict(r)))
    return result


@app.post("/api/category-rules", response_model=CategoryRuleOut)
def create_category_rule(rule: CategoryRuleIn, conn: sqlite3.Connection = Depends(get_db)):
    cleaned = _clean_rule_keyword(rule.keyword)
    category = conn.execute(
        "SELECT id FROM categories WHERE id = ?", (rule.category_id,)
    ).fetchone()
    if category is None:
        raise HTTPException(status_code=404, detail="category_id not found")
    _ensure_unique_rule_keyword(conn, cleaned)
    cur = conn.execute(
        "INSERT INTO category_rules (keyword, category_id) VALUES (?, ?)",
        (cleaned, rule.category_id),
    )
    return _fetch_category_rule_out(conn, cur.lastrowid)


@app.post("/api/category-rules/run", response_model=CategoryRuleRunOut)
def run_category_rules(conn: sqlite3.Connection = Depends(get_db)):
    raw_rules = conn.execute(
        """
        SELECT cr.keyword AS keyword, c.name AS category_name
        FROM category_rules cr
        JOIN categories c ON c.id = cr.category_id
        ORDER BY LENGTH(cr.keyword) DESC, cr.id ASC
        """
    ).fetchall()
    active_rules: list[tuple[str, str]] = []
    for r in raw_rules:
        kw = (r["keyword"] or "").strip().lower()
        cat_name = r["category_name"]
        if not kw or cat_name == "Uncategorized":
            continue
        active_rules.append((kw, cat_name))

    uncat_rows = conn.execute(
        """
        SELECT id, description
        FROM transactions
        WHERE category IS NULL OR category = '' OR category = 'Uncategorized'
        """
    ).fetchall()

    updates: list[tuple[str, int]] = []
    counts: dict[str, int] = {}
    for tx in uncat_rows:
        desc_lower = (tx["description"] or "").lower()
        matched_cat: Optional[str] = None
        for kw, cat_name in active_rules:
            if kw in desc_lower:
                matched_cat = cat_name
                break
        if matched_cat is not None:
            updates.append((matched_cat, tx["id"]))
            counts[matched_cat] = counts.get(matched_cat, 0) + 1

    if updates:
        conn.executemany("UPDATE transactions SET category = ? WHERE id = ?", updates)

    updates_by_category = [
        CategoryRuleUpdateCount(category=cat, count=cnt)
        for cat, cnt in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    checked = len(uncat_rows)
    updated = len(updates)
    return CategoryRuleRunOut(
        checked=checked,
        updated=updated,
        remaining_uncategorized=checked - updated,
        updates_by_category=updates_by_category,
    )


@app.patch("/api/category-rules/{rule_id}", response_model=CategoryRuleOut)
def update_category_rule(
    rule_id: int, patch: CategoryRulePatch, conn: sqlite3.Connection = Depends(get_db)
):
    existing = conn.execute("SELECT id FROM category_rules WHERE id = ?", (rule_id,)).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Category rule not found")
    if patch.keyword is None and patch.category_id is None:
        raise HTTPException(status_code=422, detail="Provide keyword and/or category_id to update")

    updates: list[str] = []
    params: list = []
    if patch.keyword is not None:
        cleaned = _clean_rule_keyword(patch.keyword)
        _ensure_unique_rule_keyword(conn, cleaned, exclude_id=rule_id)
        updates.append("keyword = ?")
        params.append(cleaned)
    if patch.category_id is not None:
        category = conn.execute(
            "SELECT id FROM categories WHERE id = ?", (patch.category_id,)
        ).fetchone()
        if category is None:
            raise HTTPException(status_code=404, detail="category_id not found")
        updates.append("category_id = ?")
        params.append(patch.category_id)

    params.append(rule_id)
    conn.execute(f"UPDATE category_rules SET {', '.join(updates)} WHERE id = ?", params)
    return _fetch_category_rule_out(conn, rule_id)


@app.delete("/api/category-rules/{rule_id}")
def delete_category_rule(rule_id: int, conn: sqlite3.Connection = Depends(get_db)):
    existing = conn.execute("SELECT id FROM category_rules WHERE id = ?", (rule_id,)).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Category rule not found")
    conn.execute("DELETE FROM category_rules WHERE id = ?", (rule_id,))
    return {"status": "ok"}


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
    description_column: str = Query(
        "description", description="CSV header name for the description"
    ),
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
            col for col in (date_column, description_column, amount_column) if col not in headers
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
        [
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ],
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
            raise HTTPException(
                status_code=400, detail="File is not a valid PDF or could not be read"
            )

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

        meta = lookup_fund_metadata(symbol)
        asset_class: Optional[str] = None
        expense_ratio: Optional[float] = None
        if meta is not None:
            asset_class = str(meta["asset_class"])
            expense_ratio = float(meta["expense_ratio"])  # type: ignore[arg-type]
            if description is None:
                description = str(meta["name"])

        conn.execute(
            """
            INSERT INTO holdings
                (account_id, symbol, description, shares, price, value, as_of_date,
                 import_batch_id, asset_class, expense_ratio)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                account_id,
                symbol,
                description,
                shares,
                price,
                value,
                as_of_date,
                batch_id,
                asset_class,
                expense_ratio,
            ),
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
            optional = [
                c for c in (description_column, shares_column, price_column, value_column) if c
            ]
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
            raise HTTPException(
                status_code=400, detail="File is not a valid PDF or could not be read"
            )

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


def _holding_row_to_out(r: sqlite3.Row, rates: dict[str, float]) -> HoldingOut:
    d = row_to_dict(r)
    cur = d.get("currency") or "USD"
    d["currency"] = cur
    d["fx_rate_to_usd"] = rates.get(cur, 1.0)
    d["price_usd"] = _convert_usd(d["price"], cur, rates) if d["price"] is not None else None
    d["value_usd"] = _convert_usd(d["value"], cur, rates) if d["value"] is not None else None
    return HoldingOut(**d)


def _fetch_holding_out(
    conn: sqlite3.Connection, holding_id: int, rates: Optional[dict[str, float]] = None
) -> HoldingOut:
    row = conn.execute(
        """
        SELECT h.*, a.currency AS currency
        FROM holdings h
        JOIN accounts a ON a.id = h.account_id
        WHERE h.id = ?
        """,
        (holding_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Holding not found")
    return _holding_row_to_out(row, rates if rates is not None else _fx_rate_map(conn))


@app.get("/api/holdings/lookup")
def lookup_holding(symbol: Optional[str] = Query(None)):
    if symbol is not None and symbol.strip():
        normalized = symbol.strip().upper()
        meta = lookup_fund_metadata(normalized)
        if meta is None:
            return {
                "symbol": normalized,
                "found": False,
                "name": None,
                "asset_class": None,
                "expense_ratio": None,
            }
        return {
            "symbol": normalized,
            "found": True,
            "name": meta["name"],
            "asset_class": meta["asset_class"],
            "expense_ratio": meta["expense_ratio"],
        }
    funds = [
        {
            "symbol": sym,
            "name": meta["name"],
            "asset_class": meta["asset_class"],
            "expense_ratio": meta["expense_ratio"],
        }
        for sym, meta in sorted(BUILTIN_FUND_METADATA.items(), key=lambda kv: kv[0])
    ]
    return {"funds": funds}


@app.get("/api/holdings", response_model=list[HoldingOut])
def list_holdings(
    account_id: Optional[int] = Query(None, description="Account whose holdings to list"),
    conn: sqlite3.Connection = Depends(get_db),
):
    rates = _fx_rate_map(conn)
    if account_id is not None:
        rows = conn.execute(
            """
            SELECT h.*, a.currency AS currency
            FROM holdings h
            JOIN accounts a ON a.id = h.account_id
            WHERE h.account_id = ?
            ORDER BY h.as_of_date DESC, h.symbol, h.id
            """,
            (account_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT h.*, a.currency AS currency
            FROM holdings h
            JOIN accounts a ON a.id = h.account_id
            ORDER BY h.account_id, h.as_of_date DESC, h.symbol, h.id
            """
        ).fetchall()
    return [_holding_row_to_out(r, rates) for r in rows]


@app.post("/api/holdings", response_model=HoldingOut)
def create_holding(body: HoldingIn, conn: sqlite3.Connection = Depends(get_db)):
    acct = conn.execute("SELECT id FROM accounts WHERE id = ?", (body.account_id,)).fetchone()
    if acct is None:
        raise HTTPException(status_code=404, detail="Account not found")

    as_of_date = date.today().isoformat()
    if body.as_of_date is not None and body.as_of_date.strip():
        try:
            as_of_date = normalize_date(body.as_of_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    meta = lookup_fund_metadata(body.symbol)
    asset_class = body.asset_class
    if "asset_class" not in body.model_fields_set and meta is not None:
        asset_class = str(meta["asset_class"])

    expense_ratio = body.expense_ratio
    if "expense_ratio" not in body.model_fields_set and meta is not None:
        expense_ratio = float(meta["expense_ratio"])  # type: ignore[arg-type]

    desc_val = body.description.strip() or None if body.description is not None else None
    if ("description" not in body.model_fields_set or desc_val is None) and meta is not None:
        desc_val = str(meta["name"])

    value = body.value
    if value is None and body.shares is not None and body.price is not None:
        value = round(body.shares * body.price, 2)

    cur = conn.execute(
        """
        INSERT INTO holdings
            (account_id, symbol, description, shares, price, value, as_of_date,
             import_batch_id, asset_class, expense_ratio)
        VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
        """,
        (
            body.account_id,
            body.symbol,
            desc_val,
            body.shares,
            body.price,
            value,
            as_of_date,
            asset_class,
            expense_ratio,
        ),
    )
    holding_id = int(cur.lastrowid)  # type: ignore[arg-type]
    return _fetch_holding_out(conn, holding_id)


@app.patch("/api/holdings/{holding_id}", response_model=HoldingOut)
def update_holding(holding_id: int, body: HoldingPatch, conn: sqlite3.Connection = Depends(get_db)):
    existing = conn.execute("SELECT * FROM holdings WHERE id = ?", (holding_id,)).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Holding not found")

    fields_set = body.model_fields_set
    updates: dict[str, Any] = {}

    if "description" in fields_set:
        updates["description"] = (
            body.description.strip() or None if body.description is not None else None
        )
    if "shares" in fields_set:
        updates["shares"] = body.shares
    if "price" in fields_set:
        updates["price"] = body.price
    if "value" in fields_set:
        updates["value"] = body.value
    if "as_of_date" in fields_set:
        if body.as_of_date is None or not body.as_of_date.strip():
            raise HTTPException(status_code=422, detail="as_of_date must not be blank")
        try:
            updates["as_of_date"] = normalize_date(body.as_of_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if "asset_class" in fields_set:
        updates["asset_class"] = body.asset_class
    if "expense_ratio" in fields_set:
        updates["expense_ratio"] = body.expense_ratio

    if (
        "value" not in fields_set
        and ("shares" in fields_set or "price" in fields_set)
        and existing["value"] is None
    ):
        new_shares = updates.get("shares", existing["shares"])
        new_price = updates.get("price", existing["price"])
        if new_shares is not None and new_price is not None:
            updates["value"] = round(float(new_shares) * float(new_price), 2)

    if updates:
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        conn.execute(
            f"UPDATE holdings SET {set_clause} WHERE id = ?",
            [*updates.values(), holding_id],
        )

    return _fetch_holding_out(conn, holding_id)


@app.delete("/api/holdings/{holding_id}")
def delete_holding(holding_id: int, conn: sqlite3.Connection = Depends(get_db)):
    cur = conn.execute("DELETE FROM holdings WHERE id = ?", (holding_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Holding not found")
    return {"deleted": True, "id": holding_id}


# ---------------------------------------------------------------------------
# Portfolio Analysis & Target Allocation Mix
# ---------------------------------------------------------------------------


@app.put("/api/portfolio/targets")
def put_portfolio_targets(body: PortfolioTargetsIn, conn: sqlite3.Connection = Depends(get_db)):
    filtered = {k: round(v, 2) for k, v in body.targets.items() if v > 0.0}
    conn.execute("DELETE FROM portfolio_target_allocation")
    if not filtered:
        return {"has_targets": False, "targets": {}, "updated_at": None}
    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for asset_class, target_pct in filtered.items():
        conn.execute(
            "INSERT INTO portfolio_target_allocation (asset_class, target_pct, updated_at) "
            "VALUES (?, ?, ?)",
            (asset_class, target_pct, updated_at),
        )
    return {"has_targets": True, "targets": filtered, "updated_at": updated_at}


def _tax_bucket_shares(
    account_id: int,
    account_type: str,
    tax_treatment: Optional[str],
    breakdowns: dict[int, list[sqlite3.Row]],
) -> tuple[float, float, float]:
    """Return (taxable_share, tax_deferred_share, roth_share) summing to 1.0."""
    src_rows = breakdowns.get(account_id)
    if src_rows:
        pretax_sum = sum(float(s["balance"]) for s in src_rows if s["tax_bucket"] == "pretax")
        roth_sum = sum(float(s["balance"]) for s in src_rows if s["tax_bucket"] == "roth")
        total = pretax_sum + roth_sum
        if total > 0:
            return (0.0, pretax_sum / total, roth_sum / total)
    if tax_treatment == "taxable":
        return (1.0, 0.0, 0.0)
    if tax_treatment == "pretax":
        return (0.0, 1.0, 0.0)
    if tax_treatment == "roth":
        return (0.0, 0.0, 1.0)
    if account_type == "retirement":
        return (0.0, 1.0, 0.0)
    if account_type == "529":
        return (0.0, 0.0, 1.0)
    return (1.0, 0.0, 0.0)


@app.get("/api/portfolio/analysis")
def get_portfolio_analysis(
    include_unvested_rsu: bool = Query(False),
    conn: sqlite3.Connection = Depends(get_db),
):
    rates = _fx_rate_map(conn)
    holding_rows = conn.execute(
        """
        SELECT h.*, a.name AS account_name, a.type AS account_type,
               a.tax_treatment AS tax_treatment, a.currency AS currency
        FROM holdings h
        JOIN accounts a ON a.id = h.account_id
        WHERE h.as_of_date = (
            SELECT MAX(h2.as_of_date) FROM holdings h2 WHERE h2.account_id = h.account_id
        )
        ORDER BY a.name, h.symbol, h.id
        """
    ).fetchall()

    active_holdings: list[dict[str, Any]] = []
    for r in holding_rows:
        if r["value"] is not None:
            effective_native = float(r["value"])
        elif r["shares"] is not None and r["price"] is not None:
            effective_native = round(float(r["shares"]) * float(r["price"]), 2)
        else:
            effective_native = 0.0
        cur = r["currency"] or "USD"
        value_usd = _convert_usd(effective_native, cur, rates)
        if value_usd <= 0:
            continue
        active_holdings.append(
            {
                "id": int(r["id"]),
                "account_id": int(r["account_id"]),
                "account_name": r["account_name"],
                "account_type": r["account_type"],
                "tax_treatment": r["tax_treatment"],
                "symbol": str(r["symbol"]).strip().upper(),
                "description": r["description"],
                "asset_class": r["asset_class"],
                "expense_ratio": r["expense_ratio"],
                "value_usd": value_usd,
            }
        )

    total_holdings_value_usd = _cents(sum(h["value_usd"] for h in active_holdings))
    accounts_with_holdings = len({h["account_id"] for h in active_holdings})

    missing_rows = conn.execute(
        """
        SELECT name FROM accounts
        WHERE type IN ('investment', 'retirement', '529')
          AND id NOT IN (SELECT DISTINCT account_id FROM holdings)
        ORDER BY name
        """
    ).fetchall()
    accounts_without_holdings = [r["name"] for r in missing_rows]

    target_rows = conn.execute(
        "SELECT asset_class, target_pct FROM portfolio_target_allocation"
    ).fetchall()
    saved_targets = {r["asset_class"]: round(float(r["target_pct"]), 2) for r in target_rows}
    has_targets = bool(saved_targets)

    # 1. Asset Allocation
    alloc_values: dict[str, float] = {}
    alloc_counts: dict[str, int] = {}
    for h in active_holdings:
        cls_key = h["asset_class"] or UNCLASSIFIED_ASSET_CLASS
        alloc_values[cls_key] = alloc_values.get(cls_key, 0.0) + h["value_usd"]
        alloc_counts[cls_key] = alloc_counts.get(cls_key, 0) + 1

    all_labels = {**ASSET_CLASS_LABELS, UNCLASSIFIED_ASSET_CLASS: UNCLASSIFIED_LABEL}
    allocation: list[dict[str, Any]] = []
    for cls_key in (*ASSET_CLASS_ORDER, UNCLASSIFIED_ASSET_CLASS):
        val = _cents(alloc_values.get(cls_key, 0.0))
        tgt = round(saved_targets.get(cls_key, 0.0), 2) if has_targets else None
        if val <= 0 and not (has_targets and tgt is not None and tgt > 0):
            continue
        actual_pct = (
            round(val / total_holdings_value_usd * 100.0, 2)
            if total_holdings_value_usd > 0
            else 0.0
        )
        if has_targets and tgt is not None:
            drift_pct: Optional[float] = round(actual_pct - tgt, 2)
            drift_usd: Optional[float] = _cents(val - total_holdings_value_usd * tgt / 100.0)
        else:
            drift_pct = None
            drift_usd = None
        allocation.append(
            {
                "asset_class": cls_key,
                "label": all_labels[cls_key],
                "actual_value_usd": val,
                "actual_pct": actual_pct,
                "target_pct": tgt,
                "drift_pct": drift_pct,
                "drift_usd": drift_usd,
                "holdings_count": alloc_counts.get(cls_key, 0),
            }
        )

    # 2. Fund Fees & 10-Year Fee Drag
    ra_row = conn.execute(
        "SELECT annual_return_pct FROM retirement_assumptions ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assumed_return_pct = (
        float(ra_row["annual_return_pct"])
        if ra_row is not None and ra_row["annual_return_pct"] is not None
        else 7.0
    )

    rated_holdings = [h for h in active_holdings if h["expense_ratio"] is not None]
    unrated_count = len(active_holdings) - len(rated_holdings)
    rated_value_usd = _cents(sum(h["value_usd"] for h in rated_holdings))
    unrated_value_usd = _cents(total_holdings_value_usd - rated_value_usd)
    exact_annual_fee = sum(
        h["value_usd"] * (float(h["expense_ratio"]) / 100.0) for h in rated_holdings
    )
    annual_fee_cost_usd = _cents(exact_annual_fee)

    if rated_value_usd > 0:
        f = exact_annual_fee / rated_value_usd
        weighted_er_pct: Optional[float] = round(f * 100.0, 4)
        r_rate = assumed_return_pct / 100.0
        net_factor = max(0.0, 1.0 + r_rate - f)
        fee_drag_10yr_usd = _cents(rated_value_usd * ((1.0 + r_rate) ** 10 - net_factor**10))
    else:
        weighted_er_pct = None
        fee_drag_10yr_usd = 0.0

    coverage_pct = (
        round(rated_value_usd / total_holdings_value_usd * 100.0, 2)
        if total_holdings_value_usd > 0
        else 0.0
    )

    fee_holdings_list = [
        {
            "holding_id": h["id"],
            "account_id": h["account_id"],
            "account_name": h["account_name"],
            "symbol": h["symbol"],
            "description": h["description"],
            "value_usd": h["value_usd"],
            "expense_ratio": float(h["expense_ratio"]),
            "annual_fee_usd": _cents(h["value_usd"] * (float(h["expense_ratio"]) / 100.0)),
        }
        for h in rated_holdings
    ]
    fee_holdings_list.sort(key=lambda x: (-x["annual_fee_usd"], x["symbol"], x["holding_id"]))

    # 3. Single-Stock Concentration (with optional unvested RSU merge)
    positions_by_sym: dict[str, dict[str, Any]] = {}
    single_stock_syms_by_acct: dict[int, set[str]] = {}
    for h in active_holdings:
        if h["asset_class"] != "single_stock":
            continue
        sym = h["symbol"]
        single_stock_syms_by_acct.setdefault(h["account_id"], set()).add(sym)
        if sym not in positions_by_sym:
            label = f"{sym} — {h['description']}" if h["description"] else sym
            positions_by_sym[sym] = {
                "symbol": sym,
                "label": label,
                "value_usd": 0.0,
                "source": "holdings",
                "account_names": set(),
            }
        positions_by_sym[sym]["value_usd"] += h["value_usd"]
        positions_by_sym[sym]["account_names"].add(h["account_name"])

    rsu_rows = conn.execute(
        """
        SELECT g.account_id, g.vested_quantity, g.unvested_quantity, g.current_value,
               a.name AS account_name, a.currency AS currency
        FROM equity_grants g
        JOIN accounts a ON a.id = g.account_id
        """
    ).fetchall()
    unvested_by_acct: dict[int, dict[str, Any]] = {}
    for gr in rsu_rows:
        _, unvested_native = _grant_split_values(gr)
        unvested_usd = _convert_usd(unvested_native, gr["currency"] or "USD", rates)
        if unvested_usd <= 0:
            continue
        aid = int(gr["account_id"])
        entry = unvested_by_acct.setdefault(
            aid, {"account_name": gr["account_name"], "value_usd": 0.0}
        )
        entry["value_usd"] += unvested_usd

    unvested_rsu_value_usd = _cents(sum(v["value_usd"] for v in unvested_by_acct.values()))

    conc_positions: list[dict[str, Any]] = []
    if include_unvested_rsu:
        denominator_usd = _cents(total_holdings_value_usd + unvested_rsu_value_usd)
        for aid, rsu_info in unvested_by_acct.items():
            acct_rsu_usd = _cents(rsu_info["value_usd"])
            acct_single_syms = single_stock_syms_by_acct.get(aid, set())
            if len(acct_single_syms) == 1:
                only_sym = next(iter(acct_single_syms))
                positions_by_sym[only_sym]["value_usd"] += acct_rsu_usd
                positions_by_sym[only_sym]["source"] = "holdings_and_rsu"
                positions_by_sym[only_sym]["account_names"].add(rsu_info["account_name"])
            else:
                conc_positions.append(
                    {
                        "symbol": "RSU",
                        "label": f"{rsu_info['account_name']} (Unvested RSUs)",
                        "value_usd": acct_rsu_usd,
                        "source": "unvested_rsu",
                        "account_names": [rsu_info["account_name"]],
                    }
                )
    else:
        denominator_usd = total_holdings_value_usd

    for pos in positions_by_sym.values():
        conc_positions.append(
            {
                "symbol": pos["symbol"],
                "label": pos["label"],
                "value_usd": _cents(pos["value_usd"]),
                "source": pos["source"],
                "account_names": sorted(pos["account_names"]),
            }
        )

    warning_count = 0
    high_alert_count = 0
    for pos in conc_positions:
        if denominator_usd > 0:
            raw_pct = (pos["value_usd"] / denominator_usd) * 100.0
        else:
            raw_pct = 0.0
        pos["pct_of_portfolio"] = round(raw_pct, 2)
        if raw_pct > 20.0:
            pos["severity"] = "high"
            high_alert_count += 1
        elif raw_pct > 10.0:
            pos["severity"] = "warning"
            warning_count += 1
        else:
            pos["severity"] = "ok"

    conc_positions.sort(key=lambda x: (-x["value_usd"], x["symbol"], x["label"]))

    # 4. Asset Location Matrix
    breakdowns = _contribution_source_breakdowns(conn)
    loc_buckets: dict[str, dict[str, float]] = {}
    for h in active_holdings:
        cls_key = h["asset_class"] or UNCLASSIFIED_ASSET_CLASS
        t_share, d_share, r_share = _tax_bucket_shares(
            h["account_id"], h["account_type"], h["tax_treatment"], breakdowns
        )
        val = h["value_usd"]
        t_usd = _cents(val * t_share)
        d_usd = _cents(val * d_share)
        r_usd = _cents(val * r_share)
        # Assign any 1-cent rounding remainder to the largest bucket.
        diff = _cents(val - (t_usd + d_usd + r_usd))
        if diff != 0.0:
            if d_usd >= t_usd and d_usd >= r_usd:
                d_usd = _cents(d_usd + diff)
            elif r_usd >= t_usd and r_usd >= d_usd:
                r_usd = _cents(r_usd + diff)
            else:
                t_usd = _cents(t_usd + diff)
        entry = loc_buckets.setdefault(
            cls_key, {"taxable_usd": 0.0, "tax_deferred_usd": 0.0, "roth_usd": 0.0}
        )
        entry["taxable_usd"] = _cents(entry["taxable_usd"] + t_usd)
        entry["tax_deferred_usd"] = _cents(entry["tax_deferred_usd"] + d_usd)
        entry["roth_usd"] = _cents(entry["roth_usd"] + r_usd)

    loc_rows: list[dict[str, Any]] = []
    tot_taxable = 0.0
    tot_deferred = 0.0
    tot_roth = 0.0
    for cls_key in (*ASSET_CLASS_ORDER, UNCLASSIFIED_ASSET_CLASS):
        if cls_key not in loc_buckets:
            continue
        b = loc_buckets[cls_key]
        row_total = _cents(b["taxable_usd"] + b["tax_deferred_usd"] + b["roth_usd"])
        if row_total <= 0:
            continue
        tot_taxable = _cents(tot_taxable + b["taxable_usd"])
        tot_deferred = _cents(tot_deferred + b["tax_deferred_usd"])
        tot_roth = _cents(tot_roth + b["roth_usd"])
        loc_rows.append(
            {
                "asset_class": cls_key,
                "label": all_labels[cls_key],
                "taxable_usd": b["taxable_usd"],
                "tax_deferred_usd": b["tax_deferred_usd"],
                "roth_usd": b["roth_usd"],
                "total_usd": row_total,
                "taxable_pct": round(b["taxable_usd"] / row_total * 100.0, 2),
                "tax_deferred_pct": round(b["tax_deferred_usd"] / row_total * 100.0, 2),
                "roth_pct": round(b["roth_usd"] / row_total * 100.0, 2),
            }
        )

    loc_total = _cents(tot_taxable + tot_deferred + tot_roth)
    bucket_totals = {
        "taxable_usd": tot_taxable,
        "tax_deferred_usd": tot_deferred,
        "roth_usd": tot_roth,
        "total_usd": loc_total,
        "taxable_pct": round(tot_taxable / loc_total * 100.0, 2) if loc_total > 0 else 0.0,
        "tax_deferred_pct": round(tot_deferred / loc_total * 100.0, 2) if loc_total > 0 else 0.0,
        "roth_pct": round(tot_roth / loc_total * 100.0, 2) if loc_total > 0 else 0.0,
    }

    return {
        "total_holdings_value_usd": total_holdings_value_usd,
        "holdings_count": len(active_holdings),
        "accounts_with_holdings": accounts_with_holdings,
        "accounts_without_holdings": accounts_without_holdings,
        "has_targets": has_targets,
        "targets": saved_targets,
        "allocation": allocation,
        "fees": {
            "weighted_expense_ratio_pct": weighted_er_pct,
            "annual_fee_cost_usd": annual_fee_cost_usd,
            "fee_drag_10yr_usd": fee_drag_10yr_usd,
            "assumed_return_pct": assumed_return_pct,
            "rated_value_usd": rated_value_usd,
            "unrated_value_usd": unrated_value_usd,
            "rated_holdings_count": len(rated_holdings),
            "unrated_holdings_count": unrated_count,
            "coverage_pct": coverage_pct,
            "holdings": fee_holdings_list,
        },
        "concentration": {
            "include_unvested_rsu": include_unvested_rsu,
            "warning_threshold_pct": 10.0,
            "high_alert_threshold_pct": 20.0,
            "denominator_usd": denominator_usd,
            "unvested_rsu_value_usd": unvested_rsu_value_usd,
            "alerts_count": warning_count + high_alert_count,
            "warning_count": warning_count,
            "high_alert_count": high_alert_count,
            "positions": conc_positions,
        },
        "asset_location": {
            "buckets": ["taxable", "tax_deferred", "roth"],
            "bucket_totals": bucket_totals,
            "rows": loc_rows,
        },
    }


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------

_MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"
_ISO_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_TRANSACTION_SORT_COLUMNS = {
    "date": "date",
    "description": "description COLLATE NOCASE",
    "account": "account_name COLLATE NOCASE",
    "category": "COALESCE(NULLIF(category, ''), 'Uncategorized') COLLATE NOCASE",
    "amount": "amount_usd",
}
_TRANSACTION_SORT_DIRS = {"asc": "ASC", "desc": "DESC"}
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@")
_CSV_LEADING_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


class _TransactionQueryParams(NamedTuple):
    month: Optional[str]
    start_date: Optional[str]
    end_date: Optional[str]
    account_id: Optional[int]
    category: Optional[str]
    q: Optional[str]
    tx_type: Literal["all", "spending", "income", "transfer"]
    min_amount: Optional[float]
    max_amount: Optional[float]
    sort_by: Literal["date", "description", "account", "category", "amount"]
    sort_dir: Literal["asc", "desc"]


def _transaction_query_params(
    month: Optional[str] = Query(None, pattern=_MONTH_PATTERN, description="Filter by YYYY-MM"),
    start_date: Optional[str] = Query(None, description="Inclusive start date YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="Inclusive end date YYYY-MM-DD"),
    account_id: Optional[int] = Query(None),
    category: Optional[str] = Query(None),
    q: Optional[str] = Query(None, description="Case-insensitive substring search on description"),
    tx_type: Literal["all", "spending", "income", "transfer"] = Query("all", alias="type"),
    min_amount: Optional[float] = Query(None),
    max_amount: Optional[float] = Query(None),
    sort_by: Literal["date", "description", "account", "category", "amount"] = Query("date"),
    sort_dir: Literal["asc", "desc"] = Query("desc"),
) -> _TransactionQueryParams:
    return _TransactionQueryParams(
        month=month,
        start_date=start_date,
        end_date=end_date,
        account_id=account_id,
        category=category,
        q=q,
        tx_type=tx_type,
        min_amount=min_amount,
        max_amount=max_amount,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


def _validate_iso_date(value: str, field: str) -> str:
    if len(value) != 10 or _ISO_DATE_RE.fullmatch(value) is None:
        raise HTTPException(status_code=422, detail=f"Invalid {field}; expected YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=f"Invalid {field}; expected YYYY-MM-DD"
        ) from exc
    return value


def _derived_type_sql() -> tuple[str, list[str]]:
    """Build a parameterized SQL CASE expression matching classify_transaction
    (with count_rental_costs=True) plus the category == 'Transfer' fallback
    for receiving transfer legs."""
    reimb_keys = tuple(REIMBURSEMENT_CATEGORIES)
    reimb_placeholders = ", ".join("?" for _ in reimb_keys)
    card_pred = " OR ".join(
        "INSTR(LOWER(COALESCE(t.description, '')), ?) > 0" for _ in _CARD_PAYMENT_TERMS
    )
    person_pred = " OR ".join(
        "INSTR(LOWER(COALESCE(t.description, '')), ?) > 0" for _ in _PERSON_PAYMENT_TERMS
    )
    eff_cat = f"COALESCE(NULLIF(t.category, ''), '{UNCATEGORIZED}')"
    sql = f"""CASE
        WHEN a.type IN ('checking', 'savings')
             AND t.category IN (SELECT name FROM categories WHERE is_income = 1)
             AND COALESCE(t.category, '') NOT IN ({reimb_placeholders})
          THEN '{INCOME}'
        WHEN a.type NOT IN ('checking', 'credit')
          THEN CASE WHEN t.category = 'Transfer' THEN '{TRANSFER}' ELSE NULL END
        WHEN {eff_cat} IN ({reimb_placeholders})
          THEN '{SPENDING}'
        WHEN {eff_cat} IN (SELECT name FROM categories WHERE is_income = 1)
          THEN CASE WHEN t.category = 'Transfer' THEN '{TRANSFER}' ELSE NULL END
        WHEN a.type = 'checking' AND t.amount > 0
          THEN CASE WHEN t.category = 'Transfer' THEN '{TRANSFER}' ELSE NULL END
        WHEN ({card_pred}) OR (t.category = 'Transfer' AND NOT ({person_pred}))
          THEN '{TRANSFER}'
        ELSE '{SPENDING}'
    END"""
    params = [
        *reimb_keys,
        *reimb_keys,
        *_CARD_PAYMENT_TERMS,
        *_PERSON_PAYMENT_TERMS,
    ]
    return sql, params


def _query_transactions(
    conn: sqlite3.Connection, params: _TransactionQueryParams
) -> list[sqlite3.Row]:
    start_date = (
        _validate_iso_date(params.start_date, "start_date")
        if params.start_date is not None
        else None
    )
    end_date = (
        _validate_iso_date(params.end_date, "end_date") if params.end_date is not None else None
    )
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(status_code=422, detail="start_date must be on or before end_date")

    if params.min_amount is not None and (
        not math.isfinite(params.min_amount) or params.min_amount < 0
    ):
        raise HTTPException(status_code=422, detail="min_amount must be a non-negative number")
    if params.max_amount is not None and (
        not math.isfinite(params.max_amount) or params.max_amount < 0
    ):
        raise HTTPException(status_code=422, detail="max_amount must be a non-negative number")
    if (
        params.min_amount is not None
        and params.max_amount is not None
        and params.min_amount > params.max_amount
    ):
        raise HTTPException(
            status_code=422, detail="min_amount must be less than or equal to max_amount"
        )

    where_clauses: list[str] = []
    where_params: list = []

    if params.month is not None:
        m_start, m_end = _month_range(params.month)
        where_clauses.append("t.date >= ? AND t.date < ?")
        where_params.extend([m_start, m_end])
    if start_date is not None:
        where_clauses.append("t.date >= ?")
        where_params.append(start_date)
    if end_date is not None:
        where_clauses.append("t.date <= ?")
        where_params.append(end_date)
    if params.account_id is not None:
        where_clauses.append("t.account_id = ?")
        where_params.append(params.account_id)
    if params.category:
        if params.category == UNCATEGORIZED:
            where_clauses.append("(t.category = ? OR t.category IS NULL OR t.category = '')")
            where_params.append(UNCATEGORIZED)
        else:
            where_clauses.append("t.category = ?")
            where_params.append(params.category)
    q_clean = params.q.strip() if params.q is not None else ""
    if q_clean:
        escaped = q_clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where_clauses.append("LOWER(t.description) LIKE LOWER(?) ESCAPE '\\'")
        where_params.append(f"%{escaped}%")
    if params.min_amount is not None:
        where_clauses.append(
            "ABS(CASE WHEN a.currency = 'USD' THEN t.amount "
            "ELSE ROUND(t.amount * COALESCE(fx.rate_to_usd, 1.0), 2) + 0.0 END) >= ?"
        )
        where_params.append(params.min_amount)
    if params.max_amount is not None:
        where_clauses.append(
            "ABS(CASE WHEN a.currency = 'USD' THEN t.amount "
            "ELSE ROUND(t.amount * COALESCE(fx.rate_to_usd, 1.0), 2) + 0.0 END) <= ?"
        )
        where_params.append(params.max_amount)

    derived_sql, derived_params = _derived_type_sql()
    where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    outer_where = ""
    outer_params: list = []
    if params.tx_type != "all":
        outer_where = " WHERE derived_type = ?"
        outer_params.append(params.tx_type)
    sort_expr = _TRANSACTION_SORT_COLUMNS[params.sort_by]
    sort_dir_sql = _TRANSACTION_SORT_DIRS[params.sort_dir]
    query = (
        "WITH classified AS ("
        "SELECT t.id, t.account_id, a.name AS account_name, a.type AS account_type, "
        "a.currency AS currency, COALESCE(fx.rate_to_usd, 1.0) AS fx_rate_to_usd, "
        "t.date, t.description, t.amount, "
        "CASE WHEN a.currency = 'USD' THEN t.amount "
        "ELSE ROUND(t.amount * COALESCE(fx.rate_to_usd, 1.0), 2) + 0.0 END AS amount_usd, "
        "t.category, t.import_batch_id, "
        f"{derived_sql} AS derived_type "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN fx_rates fx ON fx.currency = a.currency"
        f"{where_sql}"
        ") "
        "SELECT id, account_id, account_name, account_type, currency, fx_rate_to_usd, "
        "date, description, amount, amount_usd, category, import_batch_id, derived_type "
        "FROM classified"
        f"{outer_where} "
        f"ORDER BY {sort_expr} {sort_dir_sql}, id {sort_dir_sql}"
    )
    sql_params = [*derived_params, *where_params, *outer_params]
    return conn.execute(query, sql_params).fetchall()


def _sanitize_csv_cell(value: Optional[str]) -> str:
    if not value:
        return ""
    stripped = value.lstrip(" \t\r\n")
    if value[0] in _CSV_LEADING_DANGEROUS or (stripped and stripped[0] in _CSV_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def _export_filename(
    month: Optional[str], start_date: Optional[str], end_date: Optional[str]
) -> str:
    """Return the Spec 019 CSV export filename.

    Uses ``month`` when present, ``start_date`` and ``end_date`` when both are
    provided without ``month``, and falls back to ``transactions.csv`` for
    unbounded or partial date ranges (only one of ``start_date`` / ``end_date``).
    """
    if month:
        return f"transactions-{month}.csv"
    if start_date and end_date:
        return f"transactions-{start_date}-to-{end_date}.csv"
    return "transactions.csv"


def _fetch_transaction_out(conn: sqlite3.Connection, transaction_id: int) -> TransactionOut:
    rates = _fx_rate_map(conn)
    row = conn.execute(
        "SELECT t.id, t.account_id, a.name AS account_name, a.currency AS currency, "
        "t.date, t.description, t.amount, t.category, t.import_batch_id "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        "WHERE t.id = ?",
        (transaction_id,),
    ).fetchone()
    d = row_to_dict(row)
    cur = d.get("currency") or "USD"
    d["currency"] = cur
    d["fx_rate_to_usd"] = rates.get(cur, 1.0)
    d["amount_usd"] = _convert_usd(d["amount"], cur, rates)
    return TransactionOut(**d)


@app.get("/api/transactions", response_model=list[TransactionOut])
def list_transactions(
    params: _TransactionQueryParams = Depends(_transaction_query_params),
    conn: sqlite3.Connection = Depends(get_db),
):
    rates = _fx_rate_map(conn)
    rows = _query_transactions(conn, params)
    return [
        TransactionOut(
            id=r["id"],
            account_id=r["account_id"],
            account_name=r["account_name"],
            date=r["date"],
            description=r["description"],
            amount=r["amount"],
            category=r["category"],
            import_batch_id=r["import_batch_id"],
            currency=r["currency"] or "USD",
            amount_usd=_convert_usd(r["amount"], r["currency"] or "USD", rates),
            fx_rate_to_usd=rates.get(r["currency"] or "USD", 1.0),
        )
        for r in rows
    ]


@app.get("/api/transactions/export")
def export_transactions(
    params: _TransactionQueryParams = Depends(_transaction_query_params),
    conn: sqlite3.Connection = Depends(get_db),
):
    rows = _query_transactions(conn, params)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(
        ["date", "description", "account_name", "account_type", "category", "type", "amount"]
    )
    for r in rows:
        writer.writerow(
            [
                _sanitize_csv_cell(r["date"]),
                _sanitize_csv_cell(r["description"]),
                _sanitize_csv_cell(r["account_name"]),
                _sanitize_csv_cell(r["account_type"]),
                _sanitize_csv_cell(r["category"]),
                _sanitize_csv_cell(r["derived_type"]),
                f"{_cents(r['amount']):.2f}",
            ]
        )
    filename = _export_filename(params.month, params.start_date, params.end_date)
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _find_similar_transactions(
    conn: sqlite3.Connection,
    keyword: str,
    target_category: Optional[str],
    previous_category: Optional[str],
    exclude_transaction_id: Optional[int],
    overwrite_other_categories: bool,
) -> tuple[list[sqlite3.Row], list[sqlite3.Row], list[sqlite3.Row]]:
    """Return (eligible_rows, safe_rows, other_rows) matching keyword literally
    and case-insensitively, ordered by date DESC, id DESC."""
    kw_lower = keyword.strip().lower()
    eff_target = target_category.strip() if target_category and target_category.strip() else None
    eff_prev = (
        previous_category.strip()
        if previous_category and previous_category.strip()
        else "Uncategorized"
    )
    rows = conn.execute(
        """
        SELECT t.id, t.date, t.description, t.amount, t.category, a.name AS account_name
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        ORDER BY t.date DESC, t.id DESC
        """
    ).fetchall()
    safe_rows: list[sqlite3.Row] = []
    other_rows: list[sqlite3.Row] = []
    for r in rows:
        if exclude_transaction_id is not None and r["id"] == exclude_transaction_id:
            continue
        if kw_lower not in (r["description"] or "").lower():
            continue
        eff_cat = (r["category"] or "").strip() or "Uncategorized"
        if eff_target is not None and eff_cat == eff_target:
            continue
        if eff_cat == "Uncategorized" or eff_cat == eff_prev:
            safe_rows.append(r)
        else:
            other_rows.append(r)
    if overwrite_other_categories:
        other_ids = {r["id"] for r in other_rows}
        eligible_rows = [r for r in rows if r["id"] in other_ids or r in safe_rows]
    else:
        eligible_rows = safe_rows
    return eligible_rows, safe_rows, other_rows


@app.get("/api/transactions/similar", response_model=SimilarTransactionsOut)
def preview_similar_transactions(
    transaction_id: Optional[int] = Query(None),
    keyword: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    previous_category: Optional[str] = Query(None),
    overwrite_other_categories: bool = Query(False),
    sample_limit: int = Query(5, ge=1, le=20),
    conn: sqlite3.Connection = Depends(get_db),
):
    if keyword is None and transaction_id is None:
        raise HTTPException(status_code=422, detail="Provide transaction_id or keyword")

    source_desc: Optional[str] = None
    if transaction_id is not None:
        tx = conn.execute(
            "SELECT id, description FROM transactions WHERE id = ?",
            (transaction_id,),
        ).fetchone()
        if tx is None:
            raise HTTPException(status_code=404, detail="Transaction not found")
        source_desc = tx["description"] or ""

    explicit_kw: Optional[str] = None
    if keyword is not None:
        explicit_kw = keyword.strip()
        if not explicit_kw:
            raise HTTPException(status_code=422, detail="keyword must not be blank")

    suggested_kw = (
        suggest_merchant_keyword(source_desc) if source_desc is not None else (explicit_kw or "")
    )
    active_kw = explicit_kw if explicit_kw is not None else suggested_kw

    eligible_rows, safe_rows, other_rows = _find_similar_transactions(
        conn,
        active_kw,
        category,
        previous_category,
        transaction_id,
        overwrite_other_categories,
    )
    samples = [
        SimilarTransactionSample(
            id=r["id"],
            date=r["date"],
            description=r["description"],
            amount=r["amount"],
            account_name=r["account_name"],
            category=(r["category"] or "").strip() or "Uncategorized",
        )
        for r in eligible_rows[:sample_limit]
    ]
    return SimilarTransactionsOut(
        suggested_keyword=suggested_kw,
        keyword=active_kw,
        matching_count=len(eligible_rows),
        safe_count=len(safe_rows),
        other_category_count=len(other_rows),
        samples=samples,
    )


@app.post("/api/transactions/apply-similar", response_model=ApplySimilarOut)
def apply_similar_transactions(
    body: ApplySimilarIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    cleaned_kw = _clean_rule_keyword(body.keyword)
    cleaned_cat = body.category.strip()
    if not cleaned_cat:
        raise HTTPException(status_code=422, detail="category must not be blank")

    cat_row = conn.execute(
        "SELECT id, name FROM categories WHERE name = ?",
        (cleaned_cat,),
    ).fetchone()
    if cat_row is None:
        raise HTTPException(status_code=404, detail="Category not found")
    canonical_cat = cat_row["name"]
    cat_id = cat_row["id"]

    eligible_rows, _, other_rows = _find_similar_transactions(
        conn,
        cleaned_kw,
        canonical_cat,
        body.previous_category,
        body.exclude_transaction_id,
        body.overwrite_other_categories,
    )
    if eligible_rows:
        conn.executemany(
            "UPDATE transactions SET category = ? WHERE id = ?",
            [(canonical_cat, r["id"]) for r in eligible_rows],
        )

    skipped_other = 0 if body.overwrite_other_categories else len(other_rows)
    rule_status: Optional[str] = None
    rule_out: Optional[CategoryRuleOut] = None

    if body.save_rule:
        existing_rule = conn.execute(
            "SELECT id, category_id FROM category_rules WHERE LOWER(TRIM(keyword)) = LOWER(?)",
            (cleaned_kw,),
        ).fetchone()
        if existing_rule is None:
            cur = conn.execute(
                "INSERT INTO category_rules (keyword, category_id) VALUES (?, ?)",
                (cleaned_kw, cat_id),
            )
            rule_status = "created"
            rule_out = _fetch_category_rule_out(conn, cur.lastrowid)
        elif existing_rule["category_id"] == cat_id:
            rule_status = "unchanged"
            rule_out = _fetch_category_rule_out(conn, existing_rule["id"])
        else:
            conn.execute(
                "UPDATE category_rules SET category_id = ? WHERE id = ?",
                (cat_id, existing_rule["id"]),
            )
            rule_status = "updated"
            rule_out = _fetch_category_rule_out(conn, existing_rule["id"])

    return ApplySimilarOut(
        keyword=cleaned_kw,
        category=canonical_cat,
        updated=len(eligible_rows),
        skipped_other_category=skipped_other,
        rule_status=rule_status,
        rule=rule_out,
    )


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
    return _fetch_transaction_out(conn, transaction_id)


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
    return _fetch_transaction_out(conn, cur.lastrowid)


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
    # `total` adds the USD-converted amounts as stored. `spent` reads each one
    # by its account: a credit card stores a charge as a positive amount and
    # every other account stores money going out as a negative one, so a
    # category bought both ways adds up instead of cancelling, and a refund
    # lowers it.
    rates = _fx_rate_map(conn)
    rows = conn.execute(
        """
        SELECT t.category, t.amount, a.id AS account_id, a.name AS account_name,
               a.type AS account_type, a.currency AS currency
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.date LIKE ?
        """,
        (f"{month}%",),
    ).fetchall()

    cat_buckets: dict[Optional[str], dict] = {}
    acct_buckets: dict[int, dict] = {}
    for r in rows:
        cur = r["currency"] or "USD"
        amt_usd = _convert_usd(r["amount"], cur, rates)
        spent_usd = amt_usd if r["account_type"] == "credit" else -amt_usd
        cat_b = cat_buckets.setdefault(
            r["category"], {"category": r["category"], "total": 0.0, "spent": 0.0, "count": 0}
        )
        cat_b["total"] += amt_usd
        cat_b["spent"] += spent_usd
        cat_b["count"] += 1

        acct_b = acct_buckets.setdefault(
            r["account_id"],
            {
                "account_id": r["account_id"],
                "account_name": r["account_name"],
                "account_type": r["account_type"],
                "currency": cur,
                "total": 0.0,
                "native_total": 0.0,
                "count": 0,
            },
        )
        acct_b["total"] += amt_usd
        acct_b["native_total"] += r["amount"]
        acct_b["count"] += 1

    by_category = [
        {
            "category": b["category"],
            "total": _cents(b["total"]),
            "spent": _cents(b["spent"]),
            "count": b["count"],
        }
        for b in sorted(cat_buckets.values(), key=lambda x: x["total"])
    ]
    by_account = [
        {
            "account_id": b["account_id"],
            "account_name": b["account_name"],
            "account_type": b["account_type"],
            "currency": b["currency"],
            "total": _cents(b["total"]),
            "native_total": _cents(b["native_total"]),
            "count": b["count"],
        }
        for b in sorted(acct_buckets.values(), key=lambda x: x["total"])
    ]

    return {
        "month": month,
        "by_category": by_category,
        "by_account": by_account,
    }


# Household spending baseline (feeds the Retirement tab's spending goal).
# Card payments and moves between the household's own accounts are not
# spending; person-to-person payments (Zelle "Payment To …", Apple Cash,
# Cash App, Venmo) are, even when categorized Transfer.
_CARD_PAYMENT_TERMS = (
    "payment to metro card",
    "card ending",
    "payment thank you",
    "autopay",
    "automatic payment",
)
_PERSON_PAYMENT_TERMS = (
    "payment to ",
    "zelle",
    "apple cash sent",
    "cash app",
    "venmo",
)
_CARD_PAYMENT_RE = re.compile("|".join(re.escape(t) for t in _CARD_PAYMENT_TERMS), re.I)
_PERSON_PAYMENT_RE = re.compile("|".join(re.escape(t) for t in _PERSON_PAYMENT_TERMS), re.I)
# Accounts whose transactions are the household's own money in and out.
_BANK_TYPES_SQL = "('checking', 'savings', 'credit')"
MORTGAGE_CATEGORY = "Rent/Mortgage"
# Income-flagged reimbursement categories, netted against the spending
# category they pay back.
REIMBURSEMENT_CATEGORIES = {"Medical Claim Reimbursement": "Healthcare"}
# Costs of the rental property: paid for by its rent. The baseline leaves them
# out of household spending; Home counts them.
RENTAL_COST_CATEGORY = "Rental Property Expenses"


UNCATEGORIZED = "Uncategorized"
# What a transaction counts toward under `classify_transaction`. A transfer is
# a card payment or a move between the household's own accounts: it counts
# toward neither, but the baseline reports how much was left out that way.
INCOME, SPENDING, TRANSFER = "income", "spending", "transfer"


class Counted(NamedTuple):
    """How one transaction counts: toward `kind`, under `category`, adding
    `amount` to that category's figure."""

    kind: str
    category: str
    amount: float


def _income_categories(conn: sqlite3.Connection) -> set[str]:
    return {r["name"] for r in conn.execute("SELECT name FROM categories WHERE is_income = 1")}


def classify_transaction(
    account_type: str,
    amount: float,
    category: Optional[str],
    description: Optional[str],
    income_categories: set[str],
    count_rental_costs: bool = True,
) -> Optional[Counted]:
    """The one place that decides whether a transaction is income, spending,
    or a transfer, under which category, and the amount it counts.
    `income_categories` holds every income-flagged category, reimbursements
    included. Returns None for a transaction that counts toward nothing.

    Income is money landing in checking or savings under an income category
    that is not a reimbursement. Spending counts checking outflows and credit
    card charges, net of card refunds and of reimbursements such as medical
    claims, which reduce the category they pay back. It leaves out other
    income categories, checking deposits, card payments, and Transfer-category
    moves that aren't payments to people. Savings, brokerage, loan, and
    property accounts count toward neither: their flows are transfers,
    interest, and principal. The rental property's costs count only with
    `count_rental_costs`: Home counts them, the baseline does not."""
    if (
        account_type in ("checking", "savings")
        and category in income_categories
        and category not in REIMBURSEMENT_CATEGORIES
    ):
        return Counted(INCOME, category, amount)
    if account_type not in ("checking", "credit"):
        return None
    category = category or UNCATEGORIZED
    # A purchase is negative on checking and positive on a card.
    spent = -amount if account_type == "checking" else amount
    if category in REIMBURSEMENT_CATEGORIES:
        return Counted(SPENDING, REIMBURSEMENT_CATEGORIES[category], spent)
    if category in income_categories:
        return None
    if not count_rental_costs and category == RENTAL_COST_CATEGORY:
        return None
    if account_type == "checking" and amount > 0:
        return None
    description = description or ""
    if _CARD_PAYMENT_RE.search(description) or (
        category == "Transfer" and not _PERSON_PAYMENT_RE.search(description)
    ):
        return Counted(TRANSFER, category, spent)
    return Counted(SPENDING, category, spent)


def counted_transactions(
    conn: sqlite3.Connection, start: str, end: str, count_rental_costs: bool = True
) -> list[tuple[sqlite3.Row, Optional[Counted]]]:
    """Every transaction on a checking, savings, or credit account dated from
    `start` up to `end` (ISO dates, end exclusive), oldest id first, each with
    how `classify_transaction` counts it."""
    income_categories = _income_categories(conn)
    rates = _fx_rate_map(conn)
    rows = conn.execute(
        f"""
        SELECT t.id, t.date, t.description, t.amount, t.category,
               a.type AS account_type, a.name AS account_name, a.currency AS currency
        FROM transactions t JOIN accounts a ON a.id = t.account_id
        WHERE a.type IN {_BANK_TYPES_SQL} AND t.date >= ? AND t.date < ?
        ORDER BY t.id
        """,
        (start, end),
    ).fetchall()
    return [
        (
            r,
            classify_transaction(
                r["account_type"],
                _convert_usd(r["amount"], r["currency"] or "USD", rates),
                r["category"],
                r["description"],
                income_categories,
                count_rental_costs,
            ),
        )
        for r in rows
    ]


def spending_by_month(
    conn: sqlite3.Connection, start: str, end: str, count_rental_costs: bool
) -> tuple[dict[str, dict[str, float]], float]:
    """Spending per month and category for transactions dated from `start` up
    to `end` (ISO dates, end exclusive), by the rules in
    `classify_transaction`, and the total left out as card payments and
    transfers."""
    by_month: dict[str, dict[str, float]] = {}
    excluded_transfers = 0.0
    for r, counted in counted_transactions(conn, start, end, count_rental_costs):
        if counted is None or counted.kind == INCOME:
            continue
        if counted.kind == TRANSFER:
            excluded_transfers += abs(counted.amount)
            continue
        month = by_month.setdefault(r["date"][:7], {})
        month[counted.category] = month.get(counted.category, 0.0) + counted.amount
    return by_month, excluded_transfers


@app.get("/api/spending/baseline")
def spending_baseline(conn: sqlite3.Connection = Depends(get_db)):
    """Monthly household spending over the last 12 complete calendar months,
    by the rules in `spending_by_month`, leaving out rental property costs.

    Also reports the emergency fund (savings accounts with "emergency" in the
    name, latest snapshot) as months of the median spending it covers.
    """
    today = date.today()
    end = date(today.year, today.month, 1)  # current month is excluded
    start = date(end.year - 1, end.month, 1)
    by_month, excluded_transfers = spending_by_month(
        conn, start.isoformat(), end.isoformat(), count_rental_costs=False
    )

    months = [
        {
            "month": m,
            "total": round(sum(cats.values()), 2),
            "mortgage": round(cats.get(MORTGAGE_CATEGORY, 0.0), 2),
        }
        for m, cats in sorted(by_month.items())
    ]
    n = len(months)

    def median_of(values: list[float]) -> Optional[float]:
        v = sorted(values)
        return (v[(len(v) - 1) // 2] + v[len(v) // 2]) / 2 if v else None

    median = median_of([m["total"] for m in months])
    median_ex_mortgage = median_of([m["total"] - m["mortgage"] for m in months])
    average = sum(m["total"] for m in months) / n if n else None
    by_category: dict[str, float] = {}
    for cats in by_month.values():
        for category, amount in cats.items():
            by_category[category] = by_category.get(category, 0.0) + amount / n

    rates = _fx_rate_map(conn)
    emergency = conn.execute(
        """
        SELECT a.name, a.currency,
               (SELECT n.balance FROM net_worth_snapshots n
                WHERE n.account_id = a.id ORDER BY n.month DESC LIMIT 1) AS balance
        FROM accounts a
        WHERE a.type = 'savings' AND LOWER(a.name) LIKE '%emergency%'
        ORDER BY a.name
        """
    ).fetchall()
    emergency_balance = sum(
        _convert_usd(r["balance"] or 0.0, r["currency"] or "USD", rates) for r in emergency
    )

    return {
        "window_start": start.strftime("%Y-%m"),
        "window_end": (end - timedelta(days=1)).strftime("%Y-%m"),
        "months_used": n,
        "months": months,
        "average_monthly": round(average, 2) if n else None,
        "median_monthly": round(median, 2) if n else None,
        "median_monthly_ex_mortgage": round(median_ex_mortgage, 2) if n else None,
        "excluded_transfers_monthly": round(excluded_transfers / n, 2) if n else None,
        "by_category": [
            {"category": k, "average_monthly": round(v, 2)}
            for k, v in sorted(by_category.items(), key=lambda kv: -kv[1])
        ],
        "emergency_fund": {
            "accounts": [r["name"] for r in emergency],
            "balance": round(emergency_balance, 2),
            "months_covered": round(emergency_balance / median, 1) if median else None,
        }
        if emergency
        else None,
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
    category = conn.execute(
        "SELECT id FROM categories WHERE id = ?", (budget.category_id,)
    ).fetchone()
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


def _month_index(month: str) -> int:
    return int(month[:4]) * 12 + int(month[5:7]) - 1


def _effective_budget(
    saved_by_cat: dict[int, list[tuple[str, float]]], cat_id: int, month: str
) -> tuple[float, bool, Optional[str]]:
    """Return (amount, is_inherited, inherited_from_month) for (cat_id, month)."""
    latest_prior: Optional[tuple[str, float]] = None
    for saved_month, amount in saved_by_cat.get(cat_id, ()):
        if saved_month == month:
            return amount, False, None
        if saved_month < month:
            latest_prior = (saved_month, amount)
        else:
            break
    if latest_prior is not None and latest_prior[1] > 0:
        return latest_prior[1], True, latest_prior[0]
    return 0.0, False, None


def _envelope_over_and_progress(
    available: float, actual: float, remaining: float, has_envelope: bool
) -> tuple[bool, float]:
    if not has_envelope:
        return False, 0.0
    over = remaining < 0
    if available <= 0:
        return over, 100.0 if over else 0.0
    return over, round(max(0.0, min((actual / available) * 100.0, 100.0)), 1) + 0.0


def _load_non_income_categories_and_budgets(
    conn: sqlite3.Connection, max_month: str
) -> tuple[list[sqlite3.Row], dict[int, list[tuple[str, float]]]]:
    categories = conn.execute(
        """
        SELECT id, name, rollover_enabled
        FROM categories
        WHERE is_income = 0
        ORDER BY name COLLATE NOCASE, name
        """
    ).fetchall()
    saved_by_cat: dict[int, list[tuple[str, float]]] = {}
    if categories:
        rows = conn.execute(
            """
            SELECT b.category_id, b.month, b.amount
            FROM budgets b
            JOIN categories c ON c.id = b.category_id
            WHERE c.is_income = 0 AND b.month <= ?
            ORDER BY b.category_id, b.month
            """,
            (max_month,),
        ).fetchall()
        for r in rows:
            saved_by_cat.setdefault(r["category_id"], []).append((r["month"], _cents(r["amount"])))
    return categories, saved_by_cat


def _previous_month_copy_targets(
    categories: list[sqlite3.Row],
    saved_by_cat: dict[int, list[tuple[str, float]]],
    prev_month: str,
) -> tuple[list[tuple[int, float]], Optional[str]]:
    targets: list[tuple[int, float]] = []
    source_months: list[str] = []
    for cat in categories:
        cat_id = cat["id"]
        amount, is_inherited, src = _effective_budget(saved_by_cat, cat_id, prev_month)
        if amount > 0:
            targets.append((cat_id, amount))
            source_months.append(src if is_inherited and src is not None else prev_month)
    return targets, (max(source_months) if source_months else None)


@app.get("/api/budgets/summary", response_model=BudgetSummaryOut)
def get_budget_summary(
    month: str = Query(..., pattern=_MONTH_PATTERN, description="YYYY-MM"),
    conn: sqlite3.Connection = Depends(get_db),
):
    prev_month = _shift_month(month, -1)
    categories, saved_by_cat = _load_non_income_categories_and_budgets(conn, month)

    resets_by_cat: dict[int, list[str]] = {}
    if categories:
        reset_rows = conn.execute(
            """
            SELECT r.category_id, r.month
            FROM budget_rollover_resets r
            JOIN categories c ON c.id = r.category_id
            WHERE c.is_income = 0 AND r.month <= ?
            ORDER BY r.category_id, r.month
            """,
            (month,),
        ).fetchall()
        for r in reset_rows:
            resets_by_cat.setdefault(r["category_id"], []).append(r["month"])

    # Determine start month per rollover-enabled category and earliest DB query bound.
    start_month_by_cat: dict[int, str] = {}
    earliest_needed = month
    for cat in categories:
        cat_id = cat["id"]
        if not cat["rollover_enabled"]:
            continue
        reset_months = resets_by_cat.get(cat_id, [])
        if month in reset_months:
            continue
        first_pos = next((m for m, amt in saved_by_cat.get(cat_id, ()) if amt > 0), None)
        if first_pos is None or first_pos >= month:
            continue
        latest_reset = reset_months[-1] if reset_months else None
        start_month = (
            max(first_pos, latest_reset)
            if latest_reset is not None and latest_reset < month
            else first_pos
        )
        start_month_by_cat[cat_id] = start_month
        if start_month < earliest_needed:
            earliest_needed = start_month

    rates = _fx_rate_map(conn)
    tx_rows = conn.execute(
        """
        SELECT t.date, t.category, t.amount, a.type AS account_type, a.currency
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.date >= ? AND t.date < ?
        """,
        (f"{earliest_needed}-01", f"{month}-32"),
    ).fetchall()
    raw_spent: dict[tuple[str, str], float] = {}
    latest_tx_month_by_cat_name: dict[str, str] = {}
    for r in tx_rows:
        cat_name = r["category"]
        if not cat_name:
            continue
        tx_month = r["date"][:7]
        cur = r["currency"] or "USD"
        amt_usd = _convert_usd(r["amount"], cur, rates)
        spent_usd = amt_usd if r["account_type"] == "credit" else -amt_usd
        key = (tx_month, cat_name)
        raw_spent[key] = raw_spent.get(key, 0.0) + spent_usd
        if tx_month <= prev_month:
            prev_latest = latest_tx_month_by_cat_name.get(cat_name)
            if prev_latest is None or tx_month > prev_latest:
                latest_tx_month_by_cat_name[cat_name] = tx_month
    spent_by_month_cat = {k: _cents(v) for k, v in raw_spent.items()}

    has_saved_budgets = False
    inherited_sources: list[str] = []
    rows_out: list[BudgetEnvelopeCategoryOut] = []

    tot_budgeted = 0.0
    tot_rollover = 0.0
    tot_actual = 0.0

    for cat in categories:
        cat_id = cat["id"]
        cat_name = cat["name"]
        rollover_enabled = bool(cat["rollover_enabled"])
        reset_months = resets_by_cat.get(cat_id, [])
        rollover_reset = month in reset_months

        if any(m == month for m, _ in saved_by_cat.get(cat_id, ())):
            has_saved_budgets = True

        budgeted, is_inherited, inherited_from = _effective_budget(saved_by_cat, cat_id, month)
        if is_inherited and inherited_from is not None:
            inherited_sources.append(inherited_from)

        rollover = 0.0
        if rollover_enabled and not rollover_reset and cat_id in start_month_by_cat:
            start_month = start_month_by_cat[cat_id]
            last_budget_month = max(
                (m for m, _ in saved_by_cat.get(cat_id, ()) if m <= prev_month),
                default=start_month,
            )
            last_tx_month = latest_tx_month_by_cat_name.get(cat_name, start_month)
            last_active_month = min(prev_month, max(start_month, last_budget_month, last_tx_month))

            carry = 0.0
            k = start_month
            while k <= last_active_month:
                b_k, _, _ = _effective_budget(saved_by_cat, cat_id, k)
                s_k = spent_by_month_cat.get((k, cat_name), 0.0)
                carry = _cents(b_k + carry - s_k)
                k = _shift_month(k, 1)

            if last_active_month < prev_month:
                tail_months = _month_index(prev_month) - _month_index(last_active_month)
                b_tail, _, _ = _effective_budget(saved_by_cat, cat_id, prev_month)
                carry = _cents(carry + tail_months * b_tail)
            rollover = carry

        available = _cents(budgeted + rollover)
        actual = spent_by_month_cat.get((month, cat_name), 0.0)
        remaining = _cents(available - actual)
        has_envelope = (budgeted > 0) or (rollover != 0)
        over, progress_pct = _envelope_over_and_progress(available, actual, remaining, has_envelope)

        tot_budgeted += budgeted
        tot_rollover += rollover
        tot_actual += actual

        rows_out.append(
            BudgetEnvelopeCategoryOut(
                category_id=cat_id,
                category_name=cat_name,
                rollover_enabled=rollover_enabled,
                budgeted=budgeted,
                is_inherited=is_inherited,
                inherited_from_month=inherited_from,
                rollover=rollover,
                rollover_reset=rollover_reset,
                available=available,
                actual=actual,
                remaining=remaining,
                over=over,
                progress_pct=progress_pct,
            )
        )

    tot_budgeted = _cents(tot_budgeted)
    tot_rollover = _cents(tot_rollover)
    tot_available = _cents(tot_budgeted + tot_rollover)
    tot_actual = _cents(tot_actual)
    tot_remaining = _cents(tot_available - tot_actual)
    tot_has_envelope = (tot_budgeted > 0) or (tot_rollover != 0)
    tot_over, tot_progress_pct = _envelope_over_and_progress(
        tot_available, tot_actual, tot_remaining, tot_has_envelope
    )

    copy_targets, copy_source_month = _previous_month_copy_targets(
        categories, saved_by_cat, prev_month
    )

    return BudgetSummaryOut(
        month=month,
        previous_month=prev_month,
        has_saved_budgets=has_saved_budgets,
        inherited_from_month=max(inherited_sources) if inherited_sources else None,
        can_copy_from_previous=bool(copy_targets),
        copy_source_month=copy_source_month,
        categories=rows_out,
        totals=BudgetEnvelopeTotalsOut(
            budgeted=tot_budgeted,
            rollover=tot_rollover,
            available=tot_available,
            actual=tot_actual,
            remaining=tot_remaining,
            over=tot_over,
            progress_pct=tot_progress_pct,
        ),
    )


@app.patch("/api/budgets/rollover/{category_id}", response_model=BudgetRolloverOut)
def update_budget_rollover(
    category_id: int,
    body: BudgetRolloverPatch,
    conn: sqlite3.Connection = Depends(get_db),
):
    category = conn.execute(
        "SELECT id, name, is_income FROM categories WHERE id = ?",
        (category_id,),
    ).fetchone()
    if category is None:
        raise HTTPException(status_code=404, detail="Category not found")
    if category["is_income"]:
        raise HTTPException(status_code=400, detail="Income categories cannot use budget rollover")
    conn.execute(
        "UPDATE categories SET rollover_enabled = ? WHERE id = ?",
        (int(body.rollover_enabled), category_id),
    )
    return BudgetRolloverOut(
        category_id=category["id"],
        category_name=category["name"],
        rollover_enabled=body.rollover_enabled,
    )


@app.post("/api/budgets/rollover/reset", response_model=BudgetRolloverResetOut)
def reset_budget_rollover(
    body: BudgetRolloverResetIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    category = conn.execute(
        "SELECT id, name, is_income FROM categories WHERE id = ?",
        (body.category_id,),
    ).fetchone()
    if category is None:
        raise HTTPException(status_code=404, detail="Category not found")
    if category["is_income"]:
        raise HTTPException(status_code=400, detail="Income categories cannot use budget rollover")
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        """
        INSERT INTO budget_rollover_resets (category_id, month, reset_at)
        VALUES (?, ?, ?)
        ON CONFLICT (category_id, month) DO UPDATE SET reset_at = excluded.reset_at
        """,
        (body.category_id, body.month, now_utc),
    )
    return BudgetRolloverResetOut(
        category_id=category["id"],
        category_name=category["name"],
        month=body.month,
        rollover_reset=True,
    )


@app.post("/api/budgets/copy-previous", response_model=BudgetCopyPreviousOut)
def copy_previous_month_budgets(
    body: BudgetCopyPreviousIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    prev_month = _shift_month(body.month, -1)
    categories, saved_by_cat = _load_non_income_categories_and_budgets(conn, prev_month)
    targets, source_month = _previous_month_copy_targets(categories, saved_by_cat, prev_month)
    if not targets or source_month is None:
        raise HTTPException(status_code=400, detail="No previous month budgets found to copy")

    copied_count = 0
    if body.overwrite:
        sql = """
            INSERT INTO budgets (category_id, month, amount)
            VALUES (?, ?, ?)
            ON CONFLICT (category_id, month) DO UPDATE SET amount = excluded.amount
        """
    else:
        sql = """
            INSERT INTO budgets (category_id, month, amount)
            VALUES (?, ?, ?)
            ON CONFLICT (category_id, month) DO NOTHING
        """
    for cat_id, amount in targets:
        cursor = conn.execute(sql, (cat_id, body.month, amount))
        if cursor.rowcount > 0:
            copied_count += cursor.rowcount

    return BudgetCopyPreviousOut(
        month=body.month,
        source_month=source_month,
        copied_count=copied_count,
        overwrite=body.overwrite,
    )


# ---------------------------------------------------------------------------
# Net worth
# ---------------------------------------------------------------------------


LIABILITY_TYPES = {"credit", "loan"}
_MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"
ASSET_GROUP_ORDER: tuple[tuple[str, str], ...] = (
    ("cash", "Cash"),
    ("investments", "Investments / Brokerage"),
    ("retirement", "Retirement"),
    ("property", "Property / Real Estate"),
    ("other", "Other"),
)
ASSET_GROUP_BY_TYPE: dict[str, str] = {
    "checking": "cash",
    "savings": "cash",
    "investment": "investments",
    "retirement": "retirement",
    "real_estate": "property",
    "529": "other",
    "insurance": "other",
}


def _month_end(month: str) -> date:
    """Last calendar day of a YYYY-MM month."""
    year = int(month[:4])
    month_num = int(month[5:7])
    return date(year, month_num, calendar.monthrange(year, month_num)[1])


def _pct_change(delta: float, start: float) -> Optional[float]:
    """Percent change using abs(start) so negative-to-less-negative is positive."""
    if start == 0:
        return None
    return round((delta / abs(start)) * 100.0, 1) + 0.0


def _display_balance(snap: Optional[dict], is_liability: bool) -> Optional[float]:
    """Display USD balance rounded to cents; liabilities as positive amount owed."""
    if snap is None:
        return None
    val = snap["balance_usd"] if "balance_usd" in snap else snap["balance"]
    return _cents(abs(val)) if is_liability else _cents(val)


def _display_native_balance(snap: Optional[dict], is_liability: bool) -> Optional[float]:
    """Display native balance rounded to cents; liabilities as positive amount owed."""
    if snap is None:
        return None
    return _cents(abs(snap["balance"])) if is_liability else _cents(snap["balance"])


def _snapshots_up_to(snapshots: list[dict], end_month: str) -> list[dict]:
    """Filter snapshots to month <= end_month in (month, account_name) order."""
    return sorted(
        (s for s in snapshots if s["month"] <= end_month),
        key=lambda s: (s["month"], s["account_name"]),
    )


def net_worth_value(s) -> float:
    """What one balance adds to net worth in USD. `s` has `account_type` and
    `balance_usd` (falling back to `balance`).

    A debt lowers net worth by the amount owed whichever sign it was saved
    with: statements and exports show a card or loan balance either as 1,800
    or as -1,800. (A card in credit is not told apart.)"""
    bal = s["balance_usd"] if "balance_usd" in s else s["balance"]
    if s["account_type"] in LIABILITY_TYPES:
        return -abs(bal)
    return bal


def net_worth_totals(latest: list) -> tuple[float, float, dict[str, float]]:
    """Assets, liabilities (as a positive amount owed), and assets per account
    type, from each account's latest USD balance. Home and the Net Worth tab
    both add up this way, in the same order, so their totals agree to the cent."""
    assets_total = 0.0
    liabilities_total = 0.0
    asset_totals_by_type: dict[str, float] = {}
    for s in latest:
        if s["account_type"] in LIABILITY_TYPES:
            liabilities_total -= net_worth_value(s)
        else:
            bal = s["balance_usd"] if "balance_usd" in s else s["balance"]
            assets_total += bal
            asset_totals_by_type[s["account_type"]] = (
                asset_totals_by_type.get(s["account_type"], 0.0) + bal
            )
    return assets_total, liabilities_total, asset_totals_by_type


def _attach_fx_to_snapshot(snap: dict, rates: dict[str, float]) -> dict:
    cur = snap.get("currency") or "USD"
    snap["currency"] = cur
    snap["fx_rate_to_usd"] = rates.get(cur, 1.0)
    snap["balance_usd"] = _convert_usd(snap["balance"], cur, rates)
    return snap


@app.get("/api/networth")
def list_networth(
    month: Optional[str] = Query(
        None, pattern=_MONTH_PATTERN, description="Filter by a single YYYY-MM"
    ),
    start_month: Optional[str] = Query(
        None, pattern=_MONTH_PATTERN, description="Range start, YYYY-MM inclusive"
    ),
    end_month: Optional[str] = Query(
        None, pattern=_MONTH_PATTERN, description="Range end, YYYY-MM inclusive"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    if month is not None and (start_month is not None or end_month is not None):
        raise HTTPException(
            status_code=422,
            detail="month cannot be combined with start_month or end_month",
        )
    if start_month is not None and end_month is not None and start_month > end_month:
        raise HTTPException(
            status_code=422,
            detail="start_month must be on or before end_month",
        )

    today = date.today()
    rates = _fx_rate_map(conn)
    latest_at_end: dict[int, dict] = {}
    latest_at_start: dict[int, dict] = {}
    eff_start: Optional[str]
    eff_end: Optional[str]
    has_range = False
    net_worth_by_month: list[dict] = []

    if month is not None:
        # Legacy exact-month filter: no carry-forward and no change deltas.
        rows = conn.execute(
            """
            SELECT n.*, a.name AS account_name, a.type AS account_type, a.currency AS currency
            FROM net_worth_snapshots n
            JOIN accounts a ON a.id = n.account_id
            WHERE n.month = ?
            ORDER BY n.month, a.name
            """,
            (month,),
        ).fetchall()
        snapshots = [_attach_fx_to_snapshot(row_to_dict(r), rates) for r in rows]
        for s in snapshots:
            latest_at_end[s["account_id"]] = s
        eff_start = month
        eff_end = month
        ref_date = min(today, _month_end(month))
        if latest_at_end:
            a_m, l_m, _ = net_worth_totals(list(latest_at_end.values()))
            net_worth_by_month.append({"month": month, "net_worth": _cents(a_m - l_m)})
    else:
        # Carry-forward mode: load all snapshots ordered by n.month, a.name so
        # sums agree with _home_net_worth to the cent and skipped months never
        # create artificial cliffs.
        all_rows = conn.execute(
            """
            SELECT n.*, a.name AS account_name, a.type AS account_type, a.currency AS currency
            FROM net_worth_snapshots n
            JOIN accounts a ON a.id = n.account_id
            ORDER BY n.month, a.name
            """
        ).fetchall()
        all_snapshots = [_attach_fx_to_snapshot(row_to_dict(r), rates) for r in all_rows]
        snapshots = [
            s
            for s in all_snapshots
            if (start_month is None or s["month"] >= start_month)
            and (end_month is None or s["month"] <= end_month)
        ]

        snapshots_up_to_end: list[dict] = []
        if not all_snapshots:
            eff_start = start_month
            eff_end = end_month
        else:
            latest_db_month = max(s["month"] for s in all_snapshots)
            if end_month is not None:
                eff_end = end_month
            elif start_month is not None and start_month > latest_db_month:
                eff_end = start_month
            else:
                eff_end = latest_db_month

            snapshots_up_to_end = _snapshots_up_to(all_snapshots, eff_end)
            if start_month is not None:
                eff_start = start_month
            elif snapshots_up_to_end:
                eff_start = snapshots_up_to_end[0]["month"]
            else:
                eff_start = None

        for s in snapshots_up_to_end:
            latest_at_end[s["account_id"]] = s

        has_range = eff_start is not None and eff_end is not None and eff_start < eff_end
        if has_range and eff_start is not None:
            for s in snapshots_up_to_end:
                if s["month"] <= eff_start:
                    latest_at_start[s["account_id"]] = s

        series_months = {
            s["month"] for s in snapshots_up_to_end if eff_start is None or s["month"] >= eff_start
        }
        if start_month is not None and any(s["month"] <= start_month for s in snapshots_up_to_end):
            series_months.add(start_month)

        running_latest: dict[int, dict] = {}
        snap_idx = 0
        total_snaps = len(snapshots_up_to_end)
        for m in sorted(series_months):
            while snap_idx < total_snaps and snapshots_up_to_end[snap_idx]["month"] <= m:
                snap = snapshots_up_to_end[snap_idx]
                running_latest[snap["account_id"]] = snap
                snap_idx += 1
            a_m, l_m, _ = net_worth_totals(list(running_latest.values()))
            net_worth_by_month.append({"month": m, "net_worth": _cents(a_m - l_m)})

        ref_date = today if end_month is None else min(today, _month_end(end_month))

    # Totals and per-type breakdown from each account's carried-forward balance
    # (or exact month in legacy `month=` mode).
    assets_total, liabilities_total, asset_totals_by_type = net_worth_totals(
        list(latest_at_end.values())
    )
    end_assets = _cents(assets_total)
    end_liabilities = _cents(liabilities_total)
    end_net_worth = _cents(assets_total - liabilities_total)
    as_of_month = max(s["month"] for s in latest_at_end.values()) if latest_at_end else None

    change: dict[str, Optional[object]]
    if has_range and latest_at_start:
        sa, sl, _ = net_worth_totals(list(latest_at_start.values()))
        start_assets = _cents(sa)
        start_liabilities = _cents(sl)
        start_net_worth = _cents(sa - sl)
        assets_change = _cents(end_assets - start_assets)
        liabilities_change = _cents(end_liabilities - start_liabilities)
        net_worth_change = _cents(end_net_worth - start_net_worth)
        change = {
            "start_month": eff_start,
            "end_month": eff_end,
            "as_of_month": as_of_month,
            "start_assets": start_assets,
            "start_liabilities": start_liabilities,
            "start_net_worth": start_net_worth,
            "assets_change": assets_change,
            "assets_change_pct": _pct_change(assets_change, start_assets),
            "liabilities_change": liabilities_change,
            "liabilities_change_pct": _pct_change(liabilities_change, start_liabilities),
            "net_worth_change": net_worth_change,
            "net_worth_change_pct": _pct_change(net_worth_change, start_net_worth),
        }
    else:
        change = {
            "start_month": eff_start,
            "end_month": eff_end,
            "as_of_month": as_of_month,
            "start_assets": None,
            "start_liabilities": None,
            "start_net_worth": None,
            "assets_change": None,
            "assets_change_pct": None,
            "liabilities_change": None,
            "liabilities_change_pct": None,
            "net_worth_change": None,
            "net_worth_change_pct": None,
        }

    by_type = [{"type": t, "total": _cents(v)} for t, v in sorted(asset_totals_by_type.items())]
    if liabilities_total:
        by_type.append({"type": "liabilities", "total": _cents(-liabilities_total)})

    group_end_totals = {key: 0.0 for key, _ in ASSET_GROUP_ORDER}
    group_start_totals = {key: 0.0 for key, _ in ASSET_GROUP_ORDER}
    group_has_start = {key: False for key, _ in ASSET_GROUP_ORDER}
    group_counts = {key: 0 for key, _ in ASSET_GROUP_ORDER}

    # Per-account view covering EVERY account — including ones with zero
    # snapshots in the queried range.
    account_rows = conn.execute(
        "SELECT id, name, type, owner, beneficiary, tax_treatment, currency"
        " FROM accounts ORDER BY name"
    ).fetchall()
    accounts_view = []
    for a in account_rows:
        is_liability = a["type"] in LIABILITY_TYPES
        asset_group = None if is_liability else ASSET_GROUP_BY_TYPE[a["type"]]
        cur = a["currency"] or "USD"
        rate = rates.get(cur, 1.0)
        end_snap = latest_at_end.get(a["id"])
        balance = _display_balance(end_snap, is_liability)
        native_balance = _display_native_balance(end_snap, is_liability)
        needs_snapshot = end_snap is None
        if end_snap is None:
            snap_month = None
            is_stale = False
        else:
            snap_month = end_snap["month"]
            is_stale = (ref_date - _month_end(end_snap["month"])).days > 60

        start_snap = latest_at_start.get(a["id"]) if has_range else None
        start_balance = _display_balance(start_snap, is_liability)
        native_start_balance = _display_native_balance(start_snap, is_liability)
        snap_start_month = start_snap["month"] if start_snap is not None else None

        if balance is not None and start_balance is not None:
            change_amount: Optional[float] = _cents(balance - start_balance)
            change_pct: Optional[float] = _pct_change(change_amount, start_balance)
        else:
            change_amount = None
            change_pct = None

        if native_balance is not None and native_start_balance is not None:
            native_change_amount: Optional[float] = _cents(native_balance - native_start_balance)
        else:
            native_change_amount = None

        if asset_group is not None:
            group_counts[asset_group] += 1
            if balance is not None:
                group_end_totals[asset_group] += balance
            if has_range and start_balance is not None:
                group_has_start[asset_group] = True
                group_start_totals[asset_group] += start_balance

        accounts_view.append(
            {
                "account_id": a["id"],
                "account_name": a["name"],
                "account_type": a["type"],
                "owner": a["owner"],
                "beneficiary": a["beneficiary"],
                "tax_treatment": a["tax_treatment"],
                "currency": cur,
                "fx_rate_to_usd": rate,
                "is_liability": is_liability,
                "asset_group": asset_group,
                "balance": balance,
                "native_balance": native_balance,
                "month": snap_month,
                "needs_snapshot": needs_snapshot,
                "is_stale": is_stale,
                "start_balance": start_balance,
                "native_start_balance": native_start_balance,
                "start_month": snap_start_month,
                "change_amount": change_amount,
                "native_change_amount": native_change_amount,
                "change_pct": change_pct,
            }
        )

    asset_groups = []
    for key, label in ASSET_GROUP_ORDER:
        if group_counts[key] == 0:
            continue
        group_total = _cents(group_end_totals[key])
        if has_range and group_has_start[key]:
            group_start: Optional[float] = _cents(group_start_totals[key])
            group_delta: Optional[float] = _cents(group_total - group_start)
            group_pct: Optional[float] = _pct_change(group_delta, group_start)
        else:
            group_start = None
            group_delta = None
            group_pct = None
        asset_groups.append(
            {
                "key": key,
                "label": label,
                "total": group_total,
                "start_total": group_start,
                "change_amount": group_delta,
                "change_pct": group_pct,
                "account_count": group_counts[key],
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
        "asset_groups": asset_groups,
        "net_worth_by_month": net_worth_by_month,
        "totals": {
            "assets": end_assets,
            "liabilities": end_liabilities,
            "net_worth": end_net_worth,
        },
        "change": change,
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
    rates = _fx_rate_map(conn)
    rows = conn.execute(
        """
        SELECT g.vested_quantity, g.unvested_quantity, g.current_value, a.currency AS currency
        FROM equity_grants g
        JOIN accounts a ON a.id = g.account_id
        """
    ).fetchall()
    return _cents(
        sum(_convert_usd(_grant_split_values(r)[1], r["currency"] or "USD", rates) for r in rows)
    )


@app.get("/api/equity-grants", response_model=EquityGrantsOut)
def list_equity_grants(conn: sqlite3.Connection = Depends(get_db)):
    """All equity grants grouped by account, with per-grant vested/unvested
    values (native + USD) and an overall USD summary."""
    rates = _fx_rate_map(conn)
    rows = conn.execute(
        """
        SELECT g.*, a.name AS account_name, a.currency AS currency
        FROM equity_grants g
        JOIN accounts a ON a.id = g.account_id
        ORDER BY a.name, g.award_year, g.id
        """
    ).fetchall()

    accounts: dict[int, EquityGrantAccount] = {}
    total_vested = total_unvested = 0.0
    next_vest_dates: list[str] = []
    for r in rows:
        cur = r["currency"] or "USD"
        rate = rates.get(cur, 1.0)
        vested_value, unvested_value = _grant_split_values(r)
        current_value_usd = _convert_usd(r["current_value"], cur, rates)
        vested_value_usd = _convert_usd(vested_value, cur, rates)
        unvested_value_usd = _convert_usd(unvested_value, cur, rates)
        total_vested += vested_value_usd
        total_unvested += unvested_value_usd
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
            current_value_usd=current_value_usd,
            vested_value_usd=vested_value_usd,
            unvested_value_usd=unvested_value_usd,
        )
        acct = accounts.get(r["account_id"])
        if acct is None:
            acct = EquityGrantAccount(
                account_id=r["account_id"],
                account_name=r["account_name"],
                currency=cur,
                fx_rate_to_usd=rate,
                grants=[],
            )
            accounts[r["account_id"]] = acct
        acct.grants.append(entry)

    return EquityGrantsOut(
        accounts=list(accounts.values()),
        summary=EquityGrantsSummary(
            total_vested_value=_cents(total_vested),
            total_unvested_value=_cents(total_unvested),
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
    rates = _fx_rate_map(conn)
    rows = conn.execute(
        """
        SELECT p.*, a.name AS account_name, a.currency AS currency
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
        cur = r["currency"] or "USD"
        rate = rates.get(cur, 1.0)
        face_usd = (
            _convert_usd(r["face_amount"], cur, rates) if r["face_amount"] is not None else None
        )
        monthly_usd = (
            _convert_usd(r["monthly_benefit"], cur, rates)
            if r["monthly_benefit"] is not None
            else None
        )
        premium_usd = (
            _convert_usd(r["annual_premium"], cur, rates)
            if r["annual_premium"] is not None
            else None
        )
        if r["policy_type"] == "term":
            total_term_coverage += face_usd or 0.0
        elif r["policy_type"] == "whole_life":
            total_whole_life_coverage += face_usd or 0.0
            whole_life_account_ids.add(r["account_id"])
        else:  # disability: monthly income replacement, never lump-sum coverage
            total_disability_monthly_benefit += monthly_usd or 0.0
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
            face_amount_usd=face_usd,
            monthly_benefit_usd=monthly_usd,
            annual_premium_usd=premium_usd,
        )
        acct = accounts.get(r["account_id"])
        if acct is None:
            native_cv = _cents(cash_value_by_account.get(r["account_id"], 0.0))
            acct = InsurancePolicyAccount(
                account_id=r["account_id"],
                account_name=r["account_name"],
                currency=cur,
                fx_rate_to_usd=rate,
                native_cash_value=native_cv,
                cash_value=_convert_usd(native_cv, cur, rates),
                policies=[],
            )
            accounts[r["account_id"]] = acct
        acct.policies.append(entry)

    total_whole_life_cash_value = sum(accounts[aid].cash_value for aid in whole_life_account_ids)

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

SCHEDULE_E_LINES: list[dict[str, str]] = [
    {"key": "advertising", "irs_line": "Line 5", "label": "Advertising"},
    {"key": "auto_travel", "irs_line": "Line 6", "label": "Auto and travel"},
    {"key": "cleaning_maintenance", "irs_line": "Line 7", "label": "Cleaning and maintenance"},
    {"key": "commissions", "irs_line": "Line 8", "label": "Commissions"},
    {"key": "insurance", "irs_line": "Line 9", "label": "Insurance"},
    {
        "key": "legal_professional",
        "irs_line": "Line 10",
        "label": "Legal and other professional fees",
    },
    {"key": "management_fees", "irs_line": "Line 11", "label": "Management fees"},
    {
        "key": "mortgage_interest",
        "irs_line": "Line 12",
        "label": "Mortgage interest paid to banks, etc.",
    },
    {"key": "repairs", "irs_line": "Line 14", "label": "Repairs"},
    {"key": "supplies", "irs_line": "Line 15", "label": "Supplies"},
    {"key": "taxes", "irs_line": "Line 16", "label": "Taxes"},
    {"key": "utilities", "irs_line": "Line 17", "label": "Utilities"},
    {"key": "other", "irs_line": "Line 19", "label": "Other"},
]
SCHEDULE_E_KEYS: set[str] = {entry["key"] for entry in SCHEDULE_E_LINES}
SCHEDULE_E_BY_KEY: dict[str, dict[str, str]] = {entry["key"]: entry for entry in SCHEDULE_E_LINES}

RENTAL_INCOME_CATEGORIES: set[str] = {"rental income", "rent income", "property rent"}

# Mapping: normalized lowercase category -> (schedule_e_line, group, is_mortgage, interest_only)
RENTAL_EXPENSE_CATEGORY_MAP: dict[str, tuple[str, str, bool, bool]] = {
    "rental property": ("other", "rental_other", False, False),
    "rental property expenses": ("other", "rental_other", False, False),
    "rental expense": ("other", "rental_other", False, False),
    "rental expenses": ("other", "rental_other", False, False),
    "property tax": ("taxes", "property_tax", False, False),
    "property taxes": ("taxes", "property_tax", False, False),
    "rental property tax": ("taxes", "property_tax", False, False),
    "property insurance": ("insurance", "property_insurance", False, False),
    "rental insurance": ("insurance", "property_insurance", False, False),
    "landlord insurance": ("insurance", "property_insurance", False, False),
    "hoa": ("other", "hoa", False, False),
    "hoa dues": ("other", "hoa", False, False),
    "hoa fees": ("other", "hoa", False, False),
    "rental hoa": ("other", "hoa", False, False),
    "repairs & maintenance": ("repairs", "repairs", False, False),
    "repairs and maintenance": ("repairs", "repairs", False, False),
    "rental repairs": ("repairs", "repairs", False, False),
    "cleaning & maintenance": ("cleaning_maintenance", "cleaning", False, False),
    "cleaning and maintenance": ("cleaning_maintenance", "cleaning", False, False),
    "rental cleaning": ("cleaning_maintenance", "cleaning", False, False),
    "property management fee": ("management_fees", "management_fee", False, False),
    "property management": ("management_fees", "management_fee", False, False),
    "management fee": ("management_fees", "management_fee", False, False),
    "management fees": ("management_fees", "management_fee", False, False),
    "pm fee": ("management_fees", "management_fee", False, False),
    "rental advertising": ("advertising", "advertising", False, False),
    "rental auto & travel": ("auto_travel", "auto_travel", False, False),
    "rental auto/travel": ("auto_travel", "auto_travel", False, False),
    "rental commissions": ("commissions", "commissions", False, False),
    "leasing commission": ("commissions", "commissions", False, False),
    "rental legal & professional": ("legal_professional", "legal", False, False),
    "rental legal": ("legal_professional", "legal", False, False),
    "rental supplies": ("supplies", "supplies", False, False),
    "rental utilities": ("utilities", "utilities", False, False),
    "rental mortgage": ("mortgage_interest", "mortgage", True, False),
    "rental mortgage interest": ("mortgage_interest", "mortgage", True, True),
}

RENTAL_DIRECT_EXPENSE_ALIASES: dict[str, tuple[str, str, bool, bool]] = {
    **RENTAL_EXPENSE_CATEGORY_MAP,
    "insurance": ("insurance", "property_insurance", False, False),
    "taxes": ("taxes", "property_tax", False, False),
    "tax": ("taxes", "property_tax", False, False),
    "utilities": ("utilities", "utilities", False, False),
    "repairs": ("repairs", "repairs", False, False),
    "maintenance": ("repairs", "repairs", False, False),
    "cleaning": ("cleaning_maintenance", "cleaning", False, False),
    "advertising": ("advertising", "advertising", False, False),
    "auto/travel": ("auto_travel", "auto_travel", False, False),
    "auto & travel": ("auto_travel", "auto_travel", False, False),
    "commissions": ("commissions", "commissions", False, False),
    "legal": ("legal_professional", "legal", False, False),
    "legal/professional": ("legal_professional", "legal", False, False),
    "legal & professional": ("legal_professional", "legal", False, False),
    "supplies": ("supplies", "supplies", False, False),
    "mortgage": ("mortgage_interest", "mortgage", True, False),
    "rent/mortgage": ("mortgage_interest", "mortgage", True, False),
    "mortgage interest": ("mortgage_interest", "mortgage", True, True),
}

FIXED_COST_FREQUENCY_CYCLES: dict[str, int] = {
    "monthly": 12,
    "quarterly": 4,
    "semi_annual": 2,
    "annual": 1,
}

_RENTAL_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_RENTAL_YEAR_RE = re.compile(r"^\d{4}$")

_MONTH_NAME_MAP = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_OWNER_DRAW_RE = re.compile(
    r"\b(owner\s+draw|owner\s+distribution|net\s+payout|ach\s+distribution|"
    r"net\s+distribution|owner\s+payout|distribution\s+to\s+owner)\b",
    re.IGNORECASE,
)
_SKIP_PM_LINE_RE = re.compile(
    r"^(total|subtotal|sub-total|beginning\s+balance|ending\s+balance|"
    r"opening\s+balance|closing\s+balance|previous\s+balance|current\s+balance|"
    r"net\s+income|net\s+operating|balance\s+forward|summary|page\s+\d+)\b",
    re.IGNORECASE,
)
_PM_AMOUNT_RE = re.compile(
    r"(?P<neg1>[-−])?\s*\$?\s*(?P<paren>\()?\s*\$?\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+\.\d{2})\s*(?P<cparen>\))?"
)
_PM_DATE_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_PM_DATE_US_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")
_PM_MONTH_TEXT_RE = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{4})\b",
    re.IGNORECASE,
)
_PM_MONTH_ISO_RE = re.compile(r"\b(\d{4})-(0[1-9]|1[0-2])\b")


def _normalize_rental_category(category: Optional[str]) -> str:
    return (category or "").strip().lower()


def _classify_rental_expense(
    category: Optional[str], *, direct: bool = False
) -> tuple[str, str, bool, bool]:
    norm = _normalize_rental_category(category)
    table = RENTAL_DIRECT_EXPENSE_ALIASES if direct else RENTAL_EXPENSE_CATEGORY_MAP
    return table.get(norm, ("other", "rental_other", False, False))


def _fixed_cost_group(category: str, schedule_e_line: str, is_mortgage: bool) -> str:
    if is_mortgage:
        return "mortgage"
    norm = _normalize_rental_category(category)
    if norm in RENTAL_DIRECT_EXPENSE_ALIASES:
        return RENTAL_DIRECT_EXPENSE_ALIASES[norm][1]
    line_to_group = {
        "taxes": "property_tax",
        "insurance": "property_insurance",
        "repairs": "repairs",
        "cleaning_maintenance": "cleaning",
        "management_fees": "management_fee",
        "advertising": "advertising",
        "auto_travel": "auto_travel",
        "commissions": "commissions",
        "legal_professional": "legal",
        "supplies": "supplies",
        "utilities": "utilities",
        "mortgage_interest": "mortgage",
    }
    return line_to_group.get(schedule_e_line, "rental_other")


def _classify_pm_line_text(
    description: str, category_hint: str = "", line_type_hint: str = ""
) -> tuple[str, str, Optional[str]]:
    """Return (line_type, category, schedule_e_line) for a parsed PM statement row."""
    desc_low = description.strip().lower()
    cat_low = category_hint.strip().lower()
    combined = f"{cat_low} {desc_low}".strip()

    explicit_type = line_type_hint.strip().lower()
    if explicit_type in ("income", "credit", "rent"):
        return ("income", category_hint.strip() or "Rental Income", None)

    is_expense_hint = explicit_type in ("expense", "debit", "fee", "cost")

    # Income heuristics when not explicitly marked expense
    if not is_expense_hint and (
        cat_low in RENTAL_INCOME_CATEGORIES
        or re.search(
            r"\b(rent\s+received|rental\s+income|monthly\s+rent|tenant\s+rent|pet\s+rent|"
            r"parking\s+income|laundry\s+income|late\s+fee\s+income)\b",
            combined,
        )
        or (desc_low.startswith("rent ") and "management" not in desc_low and "tax" not in desc_low)
        or desc_low == "rent"
    ):
        return ("income", category_hint.strip() or "Rental Income", None)

    # Expense mapping by category hint first, then keyword match
    if cat_low in RENTAL_DIRECT_EXPENSE_ALIASES:
        se_line, _, _, _ = RENTAL_DIRECT_EXPENSE_ALIASES[cat_low]
        return ("expense", category_hint.strip(), se_line)

    keyword_rules = [
        (
            r"management\s+fee|pm\s+fee|leasing\s+fee|admin\s+fee|property\s+management",
            "Property Management Fee",
            "management_fees",
        ),
        (r"commission", "Rental Commissions", "commissions"),
        (
            r"repair|plumb|hvac|electric|roof|handyman|appliance|locksmith|maintenance",
            "Repairs & Maintenance",
            "repairs",
        ),
        (
            r"clean|turnover|janitor|carpet|maid|landscap|lawn|snow",
            "Cleaning & Maintenance",
            "cleaning_maintenance",
        ),
        (r"property\s+tax|school\s+tax|county\s+tax|tax\b", "Property Tax", "taxes"),
        (r"insurance|landlord\s+policy", "Property Insurance", "insurance"),
        (r"hoa\b|homeowner", "HOA", "other"),
        (
            r"utilit|water|sewer|trash|gas\b|electric|power|internet",
            "Rental Utilities",
            "utilities",
        ),
        (r"advertis|marketing|listing\s+fee|zillow|mls", "Rental Advertising", "advertising"),
        (
            r"legal|attorney|evict|accounting|cpa|professional",
            "Rental Legal & Professional",
            "legal_professional",
        ),
        (r"suppl|filter|bulb|hardware|paint", "Rental Supplies", "supplies"),
        (r"mileage|travel|auto\b|fuel", "Rental Auto & Travel", "auto_travel"),
        (r"mortgage\s+interest", "Rental Mortgage Interest", "mortgage_interest"),
        (r"mortgage", "Rental Mortgage", "mortgage_interest"),
    ]
    for pattern, default_cat, se_line in keyword_rules:
        if re.search(pattern, combined):
            return ("expense", category_hint.strip() or default_cat, se_line)

    return ("expense", category_hint.strip() or "Rental Expenses", "other")


def _month_window_dates(month: str) -> tuple[str, str]:
    """Return (start_date, end_date) ISO strings covering ±7 days around YYYY-MM."""
    yr = int(month[:4])
    mo = int(month[5:7])
    last_day = calendar.monthrange(yr, mo)[1]
    start = date(yr, mo, 1) - timedelta(days=7)
    end = date(yr, mo, last_day) + timedelta(days=7)
    return start.isoformat(), end.isoformat()


def _detect_month_from_text(text: str) -> Optional[str]:
    m = _PM_MONTH_TEXT_RE.search(text)
    if m:
        mo = _MONTH_NAME_MAP.get(m.group(1).lower())
        if mo:
            return f"{m.group(2)}-{mo:02d}"
    m = _PM_DATE_ISO_RE.search(text)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m = _PM_DATE_US_RE.search(text)
    if m:
        mo = int(m.group(1))
        yr_str = m.group(3)
        yr = int(yr_str) if len(yr_str) == 4 else 2000 + int(yr_str)
        if 1 <= mo <= 12:
            return f"{yr:04d}-{mo:02d}"
    m = _PM_MONTH_ISO_RE.search(text)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    return None


def _extract_iso_date_from_text(text: str) -> Optional[str]:
    m = _PM_DATE_ISO_RE.search(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    m = _PM_DATE_US_RE.search(text)
    if m:
        yr_str = m.group(3)
        yr = int(yr_str) if len(yr_str) == 4 else 2000 + int(yr_str)
        try:
            return date(yr, int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            pass
    return None


def _parse_money_token(raw: str) -> Optional[float]:
    s = raw.strip()
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    if s.startswith("-") or s.startswith("−"):
        neg = True
        s = s[1:].strip()
    s = s.replace("$", "").replace(",", "").strip()
    if not s:
        return None
    if s.startswith("-") or s.startswith("−"):
        neg = True
        s = s[1:].strip()
    try:
        val = float(s)
    except ValueError:
        return None
    return round(-val if neg else val, 2)


def _pm_candidate_bank_transactions(
    conn: sqlite3.Connection,
    account_id: int,
    month: Optional[str],
    owner_draw: Optional[float],
    year: Optional[str] = None,
    exclude_statement_id: Optional[int] = None,
) -> list[dict]:
    """Return unreconciled Checking/Savings rental income deposits near `month`."""
    account = conn.execute("SELECT currency FROM accounts WHERE id = ?", (account_id,)).fetchone()
    prop_cur = (account["currency"] if account else "USD") or "USD"
    rates = _fx_rate_map(conn)
    prop_rate = rates.get(prop_cur, 1.0) or 1.0

    params: list = [account_id]
    date_clause = ""
    if month and _RENTAL_MONTH_RE.match(month):
        start_d, end_d = _month_window_dates(month)
        date_clause = "AND t.date >= ? AND t.date <= ?"
        params.extend([start_d, end_d])
    else:
        yr = year or date.today().strftime("%Y")
        date_clause = "AND t.date LIKE ?"
        params.append(f"{yr}%")

    recon_clause = ""
    if exclude_statement_id is not None:
        recon_clause = (
            "AND t.id NOT IN ("
            "  SELECT reconciled_transaction_id FROM rental_pm_statements "
            "  WHERE reconciled_transaction_id IS NOT NULL AND id != ?"
            ")"
        )
        params.append(exclude_statement_id)
    else:
        recon_clause = (
            "AND t.id NOT IN ("
            "  SELECT reconciled_transaction_id FROM rental_pm_statements "
            "  WHERE reconciled_transaction_id IS NOT NULL"
            ")"
        )

    rows = conn.execute(
        f"""
        SELECT t.id, t.date, t.description, t.amount, t.category,
               a.name AS account_name, a.currency AS account_currency
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        LEFT JOIN rental_transaction_assignments rta ON rta.transaction_id = t.id
        WHERE a.type IN ('checking', 'savings')
          AND t.amount > 0
          AND (rta.property_account_id IS NULL OR rta.property_account_id = ?)
          {date_clause}
          {recon_clause}
        ORDER BY t.date DESC, t.id DESC
        """,
        params,
    ).fetchall()

    candidates: list[dict] = []
    for r in rows:
        if _normalize_rental_category(r["category"]) not in RENTAL_INCOME_CATEGORIES:
            continue
        src_cur = r["account_currency"] or "USD"
        raw_usd = _convert_usd(r["amount"], src_cur, rates)
        amt_prop = r["amount"] if src_cur == prop_cur else _cents(raw_usd / prop_rate)
        exact_match = owner_draw is not None and abs(amt_prop - owner_draw) <= 0.05
        candidates.append(
            {
                "id": r["id"],
                "date": r["date"],
                "description": r["description"],
                "account_name": r["account_name"],
                "amount": round(r["amount"], 2),
                "amount_in_property_currency": round(amt_prop, 2),
                "currency": src_cur,
                "category": r["category"],
                "exact_amount_match": exact_match,
            }
        )
    return candidates


def _parse_pm_pdf(raw_bytes: bytes, month_hint: Optional[str]) -> dict:
    """Parse a Property Manager statement PDF using pdfplumber."""
    warnings: list[str] = []
    lines_out: list[dict] = []
    manager_name: Optional[str] = None
    owner_draw: Optional[float] = None
    detected_month: Optional[str] = (
        month_hint if (month_hint and _RENTAL_MONTH_RE.match(month_hint)) else None
    )

    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            page_texts = [(page.extract_text() or "") for page in pdf.pages]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not read PDF file: {exc}") from exc

    full_text = "\n".join(page_texts)
    if not detected_month:
        detected_month = _detect_month_from_text(full_text)

    for raw_line in full_text.splitlines():
        line = " ".join(raw_line.split()).strip()
        if not line:
            continue
        if (
            manager_name is None
            and not _PM_AMOUNT_RE.search(line)
            and re.search(
                r"\b(property\s+management|realty|properties|management\s+llc|management\s+inc)\b",
                line,
                re.IGNORECASE,
            )
        ):
            manager_name = line[:120]
            continue

        matches = list(_PM_AMOUNT_RE.finditer(line))
        if not matches:
            continue
        last_match = matches[-1]
        num_str = last_match.group("num")
        is_neg = bool(last_match.group("neg1")) or (
            bool(last_match.group("paren")) and bool(last_match.group("cparen"))
        )
        try:
            signed_amt = float(num_str.replace(",", ""))
        except ValueError:
            continue
        if is_neg:
            signed_amt = -signed_amt

        # Guard against matching a lone year/date integer without decimal cents
        if "." not in num_str and "$" not in last_match.group(0):
            continue

        prefix = line[: last_match.start()].strip(" -–—:|\t")
        if not prefix:
            continue

        if _OWNER_DRAW_RE.search(prefix):
            owner_draw = round(abs(signed_amt), 2)
            continue

        if _SKIP_PM_LINE_RE.match(prefix):
            continue

        row_date = _extract_iso_date_from_text(prefix)
        if row_date and not detected_month:
            detected_month = row_date[:7]
        desc = _PM_DATE_ISO_RE.sub("", _PM_DATE_US_RE.sub("", prefix)).strip(" -–—:|\t")
        if not desc:
            continue

        line_type_hint = "expense" if signed_amt < 0 else ""
        line_type, category, se_line = _classify_pm_line_text(desc, line_type_hint=line_type_hint)
        lines_out.append(
            {
                "line_type": line_type,
                "date": row_date,
                "description": desc[:160],
                "category": category,
                "schedule_e_line": se_line if line_type == "expense" else None,
                "amount": round(abs(signed_amt), 2),
            }
        )

    if not lines_out:
        warnings.append(
            "No line items were automatically extracted from this PDF. "
            "Use Manual PM Entry to add income and expense lines."
        )

    return {
        "month": detected_month,
        "manager_name": manager_name,
        "owner_draw": owner_draw,
        "lines": lines_out,
        "warnings": warnings,
    }


def _parse_pm_csv(raw_bytes: bytes, month_hint: Optional[str]) -> dict:
    """Parse a Property Manager statement CSV."""
    warnings: list[str] = []
    lines_out: list[dict] = []
    owner_draw: Optional[float] = None
    detected_month: Optional[str] = (
        month_hint if (month_hint and _RENTAL_MONTH_RE.match(month_hint)) else None
    )

    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1", errors="replace")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV file has no header row")

    norm_fields = {f.strip().lower(): f for f in reader.fieldnames if f}

    def _pick(*names: str) -> Optional[str]:
        for name in names:
            if name in norm_fields:
                return norm_fields[name]
        return None

    date_col = _pick("date", "transaction date", "txn date", "posting date")
    desc_col = _pick("description", "memo", "item", "line item", "payee", "details")
    type_col = _pick("type", "line_type", "line type", "kind")
    cat_col = _pick("category", "account", "expense category")
    amt_col = _pick("amount", "total", "value")
    inc_col = _pick("income", "credit", "credits", "deposits")
    exp_col = _pick("expense", "debit", "debits", "withdrawals")

    if not desc_col or (not amt_col and not inc_col and not exp_col):
        raise HTTPException(
            status_code=400,
            detail="CSV must include a description column and an amount (or income/expense) column",
        )

    for row in reader:
        desc = (row.get(desc_col) or "").strip()
        if not desc:
            continue
        raw_date = (row.get(date_col) or "").strip() if date_col else ""
        row_date = _extract_iso_date_from_text(raw_date)
        if row_date and not detected_month:
            detected_month = row_date[:7]
        cat_hint = (row.get(cat_col) or "").strip() if cat_col else ""
        type_hint = (row.get(type_col) or "").strip() if type_col else ""

        signed_amt: Optional[float] = None
        if amt_col and (row.get(amt_col) or "").strip():
            signed_amt = _parse_money_token(row.get(amt_col) or "")
        else:
            inc_val = _parse_money_token(row.get(inc_col) or "") if inc_col else None
            exp_val = _parse_money_token(row.get(exp_col) or "") if exp_col else None
            if inc_val:
                signed_amt = abs(inc_val)
                if not type_hint:
                    type_hint = "income"
            elif exp_val:
                signed_amt = -abs(exp_val)
                if not type_hint:
                    type_hint = "expense"

        if signed_amt is None:
            continue

        if _OWNER_DRAW_RE.search(desc) or _OWNER_DRAW_RE.search(cat_hint):
            owner_draw = round(abs(signed_amt), 2)
            continue
        if _SKIP_PM_LINE_RE.match(desc):
            continue

        effective_type_hint = type_hint or ("expense" if signed_amt < 0 else "")
        line_type, category, se_line = _classify_pm_line_text(
            desc, category_hint=cat_hint, line_type_hint=effective_type_hint
        )
        lines_out.append(
            {
                "line_type": line_type,
                "date": row_date,
                "description": desc[:160],
                "category": category,
                "schedule_e_line": se_line if line_type == "expense" else None,
                "amount": round(abs(signed_amt), 2),
            }
        )

    if not lines_out:
        warnings.append("No income or expense lines were found in this CSV.")

    return {
        "month": detected_month,
        "manager_name": None,
        "owner_draw": owner_draw,
        "lines": lines_out,
        "warnings": warnings,
    }


class RentalTransactionAssignmentIn(BaseModel):
    property_account_id: Optional[int] = None


class RentalFixedCostIn(BaseModel):
    account_id: int
    name: str
    category: str
    schedule_e_line: str
    amount: float = Field(..., gt=0)
    frequency: Literal["monthly", "quarterly", "semi_annual", "annual"]
    is_mortgage: bool = False
    interest_portion: Optional[float] = Field(None, ge=0)
    effective_start: Optional[str] = None
    effective_end: Optional[str] = None
    active: bool = True
    notes: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        s = v.strip()
        if not s or len(s) > 120:
            raise ValueError("name must be 1 to 120 characters")
        return s

    @field_validator("category")
    @classmethod
    def _validate_category(cls, v: str) -> str:
        s = v.strip()
        if not s or len(s) > 80:
            raise ValueError("category must be 1 to 80 characters")
        return s

    @field_validator("schedule_e_line")
    @classmethod
    def _validate_se_line(cls, v: str) -> str:
        if v not in SCHEDULE_E_KEYS:
            raise ValueError(f"schedule_e_line must be one of {sorted(SCHEDULE_E_KEYS)}")
        return v

    @field_validator("effective_start", "effective_end")
    @classmethod
    def _validate_eff_month(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v.strip() == "":
            return None
        s = v.strip()
        if not _RENTAL_MONTH_RE.match(s):
            raise ValueError("effective month must be YYYY-MM")
        return s

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> "RentalFixedCostIn":
        if self.interest_portion is not None and self.interest_portion > self.amount:
            raise ValueError("interest_portion cannot exceed amount")
        if (
            self.effective_start is not None
            and self.effective_end is not None
            and self.effective_end < self.effective_start
        ):
            raise ValueError("effective_end must be on or after effective_start")
        return self


class RentalFixedCostPatch(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    schedule_e_line: Optional[str] = None
    amount: Optional[float] = Field(None, gt=0)
    frequency: Optional[Literal["monthly", "quarterly", "semi_annual", "annual"]] = None
    is_mortgage: Optional[bool] = None
    interest_portion: Optional[float] = Field(None, ge=0)
    effective_start: Optional[str] = None
    effective_end: Optional[str] = None
    active: Optional[bool] = None
    notes: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s or len(s) > 120:
            raise ValueError("name must be 1 to 120 characters")
        return s

    @field_validator("category")
    @classmethod
    def _validate_category(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s or len(s) > 80:
            raise ValueError("category must be 1 to 80 characters")
        return s

    @field_validator("schedule_e_line")
    @classmethod
    def _validate_se_line(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if v not in SCHEDULE_E_KEYS:
            raise ValueError(f"schedule_e_line must be one of {sorted(SCHEDULE_E_KEYS)}")
        return v

    @field_validator("effective_start", "effective_end")
    @classmethod
    def _validate_eff_month(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v.strip() == "":
            return None
        s = v.strip()
        if not _RENTAL_MONTH_RE.match(s):
            raise ValueError("effective month must be YYYY-MM")
        return s


class RentalFixedCostOut(BaseModel):
    id: int
    account_id: int
    name: str
    category: str
    schedule_e_line: str
    amount: float
    frequency: str
    is_mortgage: bool
    interest_portion: Optional[float] = None
    effective_start: Optional[str] = None
    effective_end: Optional[str] = None
    active: bool
    notes: Optional[str] = None
    monthly_equivalent: float
    annual_amount: float
    created_at: str


class PmStatementLineIn(BaseModel):
    line_type: Literal["income", "expense"]
    date: Optional[str] = None
    description: str
    category: str
    schedule_e_line: Optional[str] = None
    amount: float = Field(..., ge=0)

    @field_validator("description")
    @classmethod
    def _validate_desc(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("description must not be empty")
        return s

    @field_validator("category")
    @classmethod
    def _validate_cat(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("category must not be empty")
        return s

    @model_validator(mode="after")
    def _validate_line(self) -> "PmStatementLineIn":
        if self.line_type == "expense":
            if self.schedule_e_line is None or self.schedule_e_line == "":
                self.schedule_e_line = _classify_rental_expense(self.category, direct=True)[0]
            elif self.schedule_e_line not in SCHEDULE_E_KEYS:
                raise ValueError(f"schedule_e_line must be one of {sorted(SCHEDULE_E_KEYS)}")
        else:
            self.schedule_e_line = None
        return self


class PmStatementLineOut(PmStatementLineIn):
    id: int


class PmStatementIn(BaseModel):
    account_id: int
    month: str
    manager_name: Optional[str] = None
    source_filename: Optional[str] = None
    accounting_mode: Literal["gross_statement", "net_bank"] = "gross_statement"
    owner_draw: Optional[float] = None
    reconciled_transaction_id: Optional[int] = None
    auto_reconcile: bool = True
    replace: bool = False
    notes: Optional[str] = None
    lines: list[PmStatementLineIn] = Field(..., min_length=1)

    @field_validator("month")
    @classmethod
    def _validate_month(cls, v: str) -> str:
        s = v.strip()
        if not _RENTAL_MONTH_RE.match(s):
            raise ValueError("month must be YYYY-MM")
        return s


class PmStatementPatch(BaseModel):
    manager_name: Optional[str] = None
    accounting_mode: Optional[Literal["gross_statement", "net_bank"]] = None
    owner_draw: Optional[float] = None
    reconciled_transaction_id: Optional[int] = None
    notes: Optional[str] = None
    lines: Optional[list[PmStatementLineIn]] = None

    @field_validator("lines")
    @classmethod
    def _validate_lines_non_empty(
        cls, v: Optional[list[PmStatementLineIn]]
    ) -> Optional[list[PmStatementLineIn]]:
        if v is not None and len(v) == 0:
            raise ValueError("lines must be non-empty when provided")
        return v


class PmStatementOut(BaseModel):
    id: int
    account_id: int
    month: str
    manager_name: Optional[str] = None
    source_filename: Optional[str] = None
    accounting_mode: str
    gross_rent: float
    total_expenses: float
    owner_draw: float
    net_owner_draw: float
    reconciled_transaction_id: Optional[int] = None
    reconciled_transaction: Optional[dict] = None
    notes: Optional[str] = None
    created_at: str
    lines: list[PmStatementLineOut]


class PmStatementParseOut(BaseModel):
    account_id: int
    month: Optional[str] = None
    manager_name: Optional[str] = None
    source_filename: Optional[str] = None
    lines: list[dict]
    gross_rent: float
    total_expenses: float
    owner_draw: Optional[float] = None
    candidate_bank_transactions: list[dict]
    warnings: list[str]


class ScheduleELineOut(BaseModel):
    key: str
    irs_line: str
    label: str
    actual: float
    actual_usd: float
    scheduled_annual: float
    scheduled_annual_usd: float
    effective: float
    effective_usd: float
    item_count: int


class ScheduleEOut(BaseModel):
    account_id: int
    property_name: str
    property_address: Optional[str] = None
    year: str
    currency: str
    fx_rate_to_usd: float
    include_scheduled_fallback: bool
    rents_received: float
    rents_received_usd: float
    lines: list[ScheduleELineOut]
    total_actual_expenses: float
    total_actual_expenses_usd: float
    total_expenses: float
    total_expenses_usd: float
    net_rental_income: float
    net_rental_income_usd: float
    warnings: list[str]


def _serialize_fixed_cost(row: sqlite3.Row) -> RentalFixedCostOut:
    d = row_to_dict(row)
    cycles = FIXED_COST_FREQUENCY_CYCLES[d["frequency"]]
    annual_amt = round(d["amount"] * cycles, 2)
    monthly_eq = round(d["amount"] * cycles / 12, 2)
    return RentalFixedCostOut(
        id=d["id"],
        account_id=d["account_id"],
        name=d["name"],
        category=d["category"],
        schedule_e_line=d["schedule_e_line"],
        amount=round(d["amount"], 2),
        frequency=d["frequency"],
        is_mortgage=bool(d["is_mortgage"]),
        interest_portion=round(d["interest_portion"], 2)
        if d["interest_portion"] is not None
        else None,
        effective_start=d["effective_start"],
        effective_end=d["effective_end"],
        active=bool(d["active"]),
        notes=d["notes"],
        monthly_equivalent=monthly_eq,
        annual_amount=annual_amt,
        created_at=d["created_at"],
    )


def _serialize_pm_statement(conn: sqlite3.Connection, row: sqlite3.Row) -> PmStatementOut:
    d = row_to_dict(row)
    line_rows = conn.execute(
        "SELECT * FROM rental_pm_statement_lines WHERE statement_id = ? ORDER BY id ASC",
        (d["id"],),
    ).fetchall()
    lines = [
        PmStatementLineOut(
            id=lr["id"],
            line_type=lr["line_type"],
            date=lr["date"],
            description=lr["description"],
            category=lr["category"],
            schedule_e_line=lr["schedule_e_line"],
            amount=round(lr["amount"], 2),
        )
        for lr in line_rows
    ]
    gross_rent = round(sum(ln.amount for ln in lines if ln.line_type == "income"), 2)
    total_expenses = round(sum(ln.amount for ln in lines if ln.line_type == "expense"), 2)
    net_owner_draw = round(gross_rent - total_expenses, 2)
    owner_draw = round(d["owner_draw"], 2) if d["owner_draw"] is not None else net_owner_draw

    reconciled_tx = None
    if d["reconciled_transaction_id"] is not None:
        tx_row = conn.execute(
            """
            SELECT t.id, t.date, t.description, t.amount, a.name AS account_name, a.currency
            FROM transactions t
            JOIN accounts a ON a.id = t.account_id
            WHERE t.id = ?
            """,
            (d["reconciled_transaction_id"],),
        ).fetchone()
        if tx_row is not None:
            reconciled_tx = {
                "id": tx_row["id"],
                "date": tx_row["date"],
                "description": tx_row["description"],
                "account_name": tx_row["account_name"],
                "amount": round(tx_row["amount"], 2),
                "currency": tx_row["currency"] or "USD",
            }

    return PmStatementOut(
        id=d["id"],
        account_id=d["account_id"],
        month=d["month"],
        manager_name=d["manager_name"],
        source_filename=d["source_filename"],
        accounting_mode=d["accounting_mode"],
        gross_rent=gross_rent,
        total_expenses=total_expenses,
        owner_draw=owner_draw,
        net_owner_draw=net_owner_draw,
        reconciled_transaction_id=d["reconciled_transaction_id"],
        reconciled_transaction=reconciled_tx,
        notes=d["notes"],
        created_at=d["created_at"],
        lines=lines,
    )


def _rental_config_dict(row: Optional[sqlite3.Row], account_id: int) -> dict:
    if row is None:
        return {
            "id": 0,
            "account_id": account_id,
            "monthly_rent": None,
            "purchase_price": None,
            "notes": None,
            "cash_invested": None,
            "auto_link_transactions": True,
            "property_address": None,
        }
    d = row_to_dict(row)
    return {
        "id": d["id"],
        "account_id": d["account_id"],
        "monthly_rent": d["monthly_rent"],
        "purchase_price": d["purchase_price"],
        "notes": d["notes"],
        "cash_invested": d.get("cash_invested"),
        "auto_link_transactions": bool(d.get("auto_link_transactions", 1))
        if d.get("auto_link_transactions") is not None
        else True,
        "property_address": d.get("property_address"),
    }


def _fixed_cost_active_in_year(fc: RentalFixedCostOut, year: str) -> bool:
    if not fc.active:
        return False
    if fc.effective_start and fc.effective_start > f"{year}-12":
        return False
    if fc.effective_end and fc.effective_end < f"{year}-01":
        return False
    return True


def _fixed_cost_active_in_month(fc: RentalFixedCostOut, month: str) -> bool:
    if not fc.active:
        return False
    if fc.effective_start and fc.effective_start > month:
        return False
    if fc.effective_end and fc.effective_end < month:
        return False
    return True


@app.get("/api/rental/config", response_model=RentalConfigOut)
def get_rental_config(account_id: int = Query(...), conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM rental_config WHERE account_id = ?", (account_id,)).fetchone()
    return RentalConfigOut(**_rental_config_dict(row, account_id))


@app.post("/api/rental/config", response_model=RentalConfigOut)
def set_rental_config(config: RentalConfigIn, conn: sqlite3.Connection = Depends(get_db)):
    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (config.account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")
    conn.execute(
        """
        INSERT INTO rental_config (
            account_id, monthly_rent, purchase_price, notes,
            cash_invested, auto_link_transactions, property_address
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (account_id) DO UPDATE SET
            monthly_rent = excluded.monthly_rent,
            purchase_price = excluded.purchase_price,
            notes = excluded.notes,
            cash_invested = excluded.cash_invested,
            auto_link_transactions = excluded.auto_link_transactions,
            property_address = excluded.property_address
        """,
        (
            config.account_id,
            config.monthly_rent,
            config.purchase_price,
            config.notes,
            config.cash_invested,
            1 if config.auto_link_transactions else 0,
            config.property_address,
        ),
    )
    row = conn.execute(
        "SELECT * FROM rental_config WHERE account_id = ?", (config.account_id,)
    ).fetchone()
    return RentalConfigOut(**_rental_config_dict(row, config.account_id))


@app.put("/api/rental/transactions/{transaction_id}/property")
def assign_rental_transaction_property(
    transaction_id: int,
    body: RentalTransactionAssignmentIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    tx = conn.execute("SELECT id FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    if tx is None:
        raise HTTPException(status_code=404, detail="transaction_id not found")

    if body.property_account_id is None:
        conn.execute(
            "DELETE FROM rental_transaction_assignments WHERE transaction_id = ?",
            (transaction_id,),
        )
    else:
        acct = conn.execute(
            "SELECT id, type FROM accounts WHERE id = ?", (body.property_account_id,)
        ).fetchone()
        if acct is None:
            raise HTTPException(status_code=404, detail="property_account_id not found")
        if acct["type"] != "real_estate":
            raise HTTPException(
                status_code=400, detail="Target account must be a real_estate account"
            )
        conn.execute(
            """
            INSERT INTO rental_transaction_assignments (transaction_id, property_account_id)
            VALUES (?, ?)
            ON CONFLICT (transaction_id) DO UPDATE SET
                property_account_id = excluded.property_account_id
            """,
            (transaction_id, body.property_account_id),
        )
    return {
        "transaction_id": transaction_id,
        "property_account_id": body.property_account_id,
    }


@app.get("/api/rental/fixed-costs", response_model=list[RentalFixedCostOut])
def list_rental_fixed_costs(
    account_id: int = Query(...), conn: sqlite3.Connection = Depends(get_db)
):
    acct = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if acct is None:
        raise HTTPException(status_code=404, detail="account_id not found")
    rows = conn.execute(
        """
        SELECT * FROM rental_fixed_costs
        WHERE account_id = ?
        ORDER BY is_mortgage ASC, name COLLATE NOCASE ASC, id ASC
        """,
        (account_id,),
    ).fetchall()
    return [_serialize_fixed_cost(r) for r in rows]


@app.post("/api/rental/fixed-costs", response_model=RentalFixedCostOut)
def create_rental_fixed_cost(body: RentalFixedCostIn, conn: sqlite3.Connection = Depends(get_db)):
    acct = conn.execute("SELECT id FROM accounts WHERE id = ?", (body.account_id,)).fetchone()
    if acct is None:
        raise HTTPException(status_code=404, detail="account_id not found")
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur = conn.execute(
        """
        INSERT INTO rental_fixed_costs (
            account_id, name, category, schedule_e_line, amount, frequency,
            is_mortgage, interest_portion, effective_start, effective_end,
            active, notes, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            body.account_id,
            body.name,
            body.category,
            body.schedule_e_line,
            round(body.amount, 2),
            body.frequency,
            1 if body.is_mortgage else 0,
            round(body.interest_portion, 2) if body.interest_portion is not None else None,
            body.effective_start,
            body.effective_end,
            1 if body.active else 0,
            body.notes,
            created_at,
        ),
    )
    row = conn.execute("SELECT * FROM rental_fixed_costs WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _serialize_fixed_cost(row)


@app.patch("/api/rental/fixed-costs/{cost_id}", response_model=RentalFixedCostOut)
def update_rental_fixed_cost(
    cost_id: int,
    body: RentalFixedCostPatch,
    conn: sqlite3.Connection = Depends(get_db),
):
    row = conn.execute("SELECT * FROM rental_fixed_costs WHERE id = ?", (cost_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="fixed cost not found")
    cur_data = row_to_dict(row)
    updates = body.model_dump(exclude_unset=True)
    merged = {**cur_data, **updates}

    if merged["interest_portion"] is not None and merged["interest_portion"] > merged["amount"]:
        raise HTTPException(status_code=422, detail="interest_portion cannot exceed amount")
    if (
        merged["effective_start"] is not None
        and merged["effective_end"] is not None
        and merged["effective_end"] < merged["effective_start"]
    ):
        raise HTTPException(
            status_code=422, detail="effective_end must be on or after effective_start"
        )

    conn.execute(
        """
        UPDATE rental_fixed_costs
        SET name = ?, category = ?, schedule_e_line = ?, amount = ?, frequency = ?,
            is_mortgage = ?, interest_portion = ?, effective_start = ?, effective_end = ?,
            active = ?, notes = ?
        WHERE id = ?
        """,
        (
            merged["name"],
            merged["category"],
            merged["schedule_e_line"],
            round(float(merged["amount"]), 2),
            merged["frequency"],
            1 if merged["is_mortgage"] else 0,
            round(float(merged["interest_portion"]), 2)
            if merged["interest_portion"] is not None
            else None,
            merged["effective_start"],
            merged["effective_end"],
            1 if merged["active"] else 0,
            merged["notes"],
            cost_id,
        ),
    )
    updated = conn.execute("SELECT * FROM rental_fixed_costs WHERE id = ?", (cost_id,)).fetchone()
    return _serialize_fixed_cost(updated)


@app.delete("/api/rental/fixed-costs/{cost_id}")
def delete_rental_fixed_cost(cost_id: int, conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT id FROM rental_fixed_costs WHERE id = ?", (cost_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="fixed cost not found")
    conn.execute("DELETE FROM rental_fixed_costs WHERE id = ?", (cost_id,))
    return {"status": "ok"}


@app.post("/api/rental/pm-statements/parse", response_model=PmStatementParseOut)
async def parse_pm_statement(
    account_id: int = Query(...),
    month: Optional[str] = Query(None),
    file: UploadFile = File(...),
    conn: sqlite3.Connection = Depends(get_db),
):
    acct = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if acct is None:
        raise HTTPException(status_code=404, detail="account_id not found")
    filename = file.filename or ""
    ext = Path(filename).suffix.lower()
    if ext not in (".pdf", ".csv"):
        raise HTTPException(
            status_code=400, detail="Unsupported file type. Upload a .pdf or .csv PM statement."
        )
    raw_bytes = await file.read()
    parsed = _parse_pm_pdf(raw_bytes, month) if ext == ".pdf" else _parse_pm_csv(raw_bytes, month)
    gross_rent = round(
        sum(ln["amount"] for ln in parsed["lines"] if ln["line_type"] == "income"), 2
    )
    total_expenses = round(
        sum(ln["amount"] for ln in parsed["lines"] if ln["line_type"] == "expense"), 2
    )
    owner_draw = parsed["owner_draw"]
    if owner_draw is None and parsed["lines"]:
        owner_draw = round(gross_rent - total_expenses, 2)
    candidates = _pm_candidate_bank_transactions(
        conn,
        account_id,
        parsed["month"],
        owner_draw,
        year=(parsed["month"][:4] if parsed["month"] else None),
    )
    return PmStatementParseOut(
        account_id=account_id,
        month=parsed["month"],
        manager_name=parsed["manager_name"],
        source_filename=filename or None,
        lines=parsed["lines"],
        gross_rent=gross_rent,
        total_expenses=total_expenses,
        owner_draw=owner_draw,
        candidate_bank_transactions=candidates,
        warnings=parsed["warnings"],
    )


@app.get("/api/rental/pm-statements", response_model=list[PmStatementOut])
def list_pm_statements(
    account_id: int = Query(...),
    year: Optional[str] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
):
    acct = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if acct is None:
        raise HTTPException(status_code=404, detail="account_id not found")
    if year:
        if not _RENTAL_YEAR_RE.match(year):
            raise HTTPException(status_code=422, detail="year must be YYYY")
        rows = conn.execute(
            """
            SELECT * FROM rental_pm_statements
            WHERE account_id = ? AND month LIKE ?
            ORDER BY month ASC
            """,
            (account_id, f"{year}-%"),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM rental_pm_statements
            WHERE account_id = ?
            ORDER BY month ASC
            """,
            (account_id,),
        ).fetchall()
    return [_serialize_pm_statement(conn, r) for r in rows]


@app.post("/api/rental/pm-statements", response_model=PmStatementOut)
def create_pm_statement(body: PmStatementIn, conn: sqlite3.Connection = Depends(get_db)):
    acct = conn.execute("SELECT id FROM accounts WHERE id = ?", (body.account_id,)).fetchone()
    if acct is None:
        raise HTTPException(status_code=404, detail="account_id not found")

    if body.reconciled_transaction_id is not None:
        tx = conn.execute(
            "SELECT id FROM transactions WHERE id = ?", (body.reconciled_transaction_id,)
        ).fetchone()
        if tx is None:
            raise HTTPException(status_code=404, detail="reconciled_transaction_id not found")

    existing = conn.execute(
        "SELECT id FROM rental_pm_statements WHERE account_id = ? AND month = ?",
        (body.account_id, body.month),
    ).fetchone()
    if existing is not None and not body.replace:
        raise HTTPException(status_code=409, detail="A PM statement already exists for this month")

    gross_rent = round(sum(ln.amount for ln in body.lines if ln.line_type == "income"), 2)
    total_expenses = round(sum(ln.amount for ln in body.lines if ln.line_type == "expense"), 2)
    net_owner_draw = round(gross_rent - total_expenses, 2)
    owner_draw_for_match = (
        round(body.owner_draw, 2) if body.owner_draw is not None else net_owner_draw
    )

    reconciled_tx_id = body.reconciled_transaction_id
    if reconciled_tx_id is None and body.auto_reconcile:
        candidates = _pm_candidate_bank_transactions(
            conn,
            body.account_id,
            body.month,
            owner_draw_for_match,
            exclude_statement_id=(existing["id"] if existing is not None else None),
        )
        exact = [c for c in candidates if c["exact_amount_match"]]
        if len(exact) == 1:
            reconciled_tx_id = exact[0]["id"]

    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if existing is not None:
        stmt_id = existing["id"]
        conn.execute(
            """
            UPDATE rental_pm_statements
            SET manager_name = ?, source_filename = ?, accounting_mode = ?,
                owner_draw = ?, reconciled_transaction_id = ?, notes = ?, created_at = ?
            WHERE id = ?
            """,
            (
                body.manager_name,
                body.source_filename,
                body.accounting_mode,
                round(body.owner_draw, 2) if body.owner_draw is not None else None,
                reconciled_tx_id,
                body.notes,
                created_at,
                stmt_id,
            ),
        )
        conn.execute("DELETE FROM rental_pm_statement_lines WHERE statement_id = ?", (stmt_id,))
    else:
        cur = conn.execute(
            """
            INSERT INTO rental_pm_statements (
                account_id, month, manager_name, source_filename, accounting_mode,
                owner_draw, reconciled_transaction_id, notes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                body.account_id,
                body.month,
                body.manager_name,
                body.source_filename,
                body.accounting_mode,
                round(body.owner_draw, 2) if body.owner_draw is not None else None,
                reconciled_tx_id,
                body.notes,
                created_at,
            ),
        )
        stmt_id = int(cur.lastrowid)

    for ln in body.lines:
        conn.execute(
            """
            INSERT INTO rental_pm_statement_lines (
                statement_id, line_type, date, description, category, schedule_e_line, amount
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                stmt_id,
                ln.line_type,
                ln.date,
                ln.description,
                ln.category,
                ln.schedule_e_line,
                round(ln.amount, 2),
            ),
        )

    saved_row = conn.execute(
        "SELECT * FROM rental_pm_statements WHERE id = ?", (stmt_id,)
    ).fetchone()
    return _serialize_pm_statement(conn, saved_row)


@app.patch("/api/rental/pm-statements/{statement_id}", response_model=PmStatementOut)
def update_pm_statement(
    statement_id: int,
    body: PmStatementPatch,
    conn: sqlite3.Connection = Depends(get_db),
):
    row = conn.execute(
        "SELECT * FROM rental_pm_statements WHERE id = ?", (statement_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="PM statement not found")
    cur_data = row_to_dict(row)
    updates = body.model_dump(exclude_unset=True)
    if "reconciled_transaction_id" in updates and updates["reconciled_transaction_id"] is not None:
        tx = conn.execute(
            "SELECT id FROM transactions WHERE id = ?",
            (updates["reconciled_transaction_id"],),
        ).fetchone()
        if tx is None:
            raise HTTPException(status_code=404, detail="reconciled_transaction_id not found")

    conn.execute(
        """
        UPDATE rental_pm_statements
        SET manager_name = ?, accounting_mode = ?, owner_draw = ?,
            reconciled_transaction_id = ?, notes = ?
        WHERE id = ?
        """,
        (
            updates.get("manager_name", cur_data["manager_name"]),
            updates.get("accounting_mode", cur_data["accounting_mode"]),
            round(float(updates["owner_draw"]), 2)
            if "owner_draw" in updates and updates["owner_draw"] is not None
            else (None if "owner_draw" in updates else cur_data["owner_draw"]),
            updates.get("reconciled_transaction_id", cur_data["reconciled_transaction_id"]),
            updates.get("notes", cur_data["notes"]),
            statement_id,
        ),
    )

    if body.lines is not None:
        conn.execute(
            "DELETE FROM rental_pm_statement_lines WHERE statement_id = ?", (statement_id,)
        )
        for ln in body.lines:
            conn.execute(
                """
                INSERT INTO rental_pm_statement_lines (
                    statement_id, line_type, date, description, category, schedule_e_line, amount
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    statement_id,
                    ln.line_type,
                    ln.date,
                    ln.description,
                    ln.category,
                    ln.schedule_e_line,
                    round(ln.amount, 2),
                ),
            )

    updated = conn.execute(
        "SELECT * FROM rental_pm_statements WHERE id = ?", (statement_id,)
    ).fetchone()
    return _serialize_pm_statement(conn, updated)


@app.delete("/api/rental/pm-statements/{statement_id}")
def delete_pm_statement(statement_id: int, conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute(
        "SELECT id FROM rental_pm_statements WHERE id = ?", (statement_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="PM statement not found")
    conn.execute("DELETE FROM rental_pm_statements WHERE id = ?", (statement_id,))
    return {"status": "ok"}


def _compute_rental_summary(
    conn: sqlite3.Connection, account_id: int, year: Optional[str] = None
) -> dict:
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account is None:
        raise HTTPException(status_code=404, detail="account_id not found")

    year = year or date.today().strftime("%Y")
    if not _RENTAL_YEAR_RE.match(year):
        raise HTTPException(status_code=422, detail="year must be YYYY")

    rates = _fx_rate_map(conn)
    prop_cur = account["currency"] or "USD"
    prop_rate = rates.get(prop_cur, 1.0) or 1.0

    def _to_usd(val_prop: float) -> float:
        return _convert_usd(val_prop, prop_cur, rates)

    config_row = conn.execute(
        "SELECT * FROM rental_config WHERE account_id = ?", (account_id,)
    ).fetchone()
    cfg = _rental_config_dict(config_row, account_id)
    monthly_rent_target = cfg["monthly_rent"]
    purchase_price = cfg["purchase_price"]
    cash_invested = cfg["cash_invested"]
    auto_link_enabled = bool(cfg["auto_link_transactions"])
    property_address = cfg["property_address"]

    latest_snapshot = conn.execute(
        "SELECT balance, month FROM net_worth_snapshots WHERE account_id = ? ORDER BY month DESC LIMIT 1",
        (account_id,),
    ).fetchone()
    property_value = latest_snapshot["balance"] if latest_snapshot else purchase_price

    # Cross-year reconciliation map for gross_statement PM statements
    recon_rows = conn.execute(
        """
        SELECT id, reconciled_transaction_id FROM rental_pm_statements
        WHERE account_id = ? AND accounting_mode = 'gross_statement'
          AND reconciled_transaction_id IS NOT NULL
        """,
        (account_id,),
    ).fetchall()
    reconciled_tx_map = {r["reconciled_transaction_id"]: r["id"] for r in recon_rows}

    pm_rows = conn.execute(
        """
        SELECT * FROM rental_pm_statements
        WHERE account_id = ? AND month LIKE ?
        ORDER BY month ASC
        """,
        (account_id, f"{year}-%"),
    ).fetchall()
    pm_statements = [_serialize_pm_statement(conn, r) for r in pm_rows]
    gross_statement_months = {
        s.month: s.id for s in pm_statements if s.accounting_mode == "gross_statement"
    }

    # Fetch direct transactions + explicitly assigned + auto-link candidates
    tx_rows = conn.execute(
        """
        SELECT t.*, a.name AS source_account_name, a.type AS source_account_type,
               a.currency AS source_account_currency,
               rta.property_account_id AS assigned_property_id
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        LEFT JOIN rental_transaction_assignments rta ON rta.transaction_id = t.id
        WHERE t.date LIKE ?
          AND (
              t.account_id = ?
              OR rta.property_account_id = ?
              OR (rta.property_account_id IS NULL AND a.type IN ('checking', 'savings', 'credit'))
          )
        ORDER BY t.date ASC, t.id ASC
        """,
        (f"{year}%", account_id, account_id),
    ).fetchall()

    # Load fixed costs
    fc_rows = conn.execute(
        """
        SELECT * FROM rental_fixed_costs
        WHERE account_id = ?
        ORDER BY is_mortgage ASC, name COLLATE NOCASE ASC, id ASC
        """,
        (account_id,),
    ).fetchall()
    all_fixed_costs = [_serialize_fixed_cost(r) for r in fc_rows]
    active_fixed_costs = [fc for fc in all_fixed_costs if _fixed_cost_active_in_year(fc, year)]
    covered_operating_groups = {
        _fixed_cost_group(fc.category, fc.schedule_e_line, False)
        for fc in active_fixed_costs
        if not fc.is_mortgage
    }
    has_mortgage_fixed_cost = any(fc.is_mortgage for fc in active_fixed_costs)

    transactions: list[dict] = []
    income_total = 0.0
    actual_operating_expenses = 0.0
    actual_mortgage_payments = 0.0
    variable_actual_operating = 0.0
    expense_by_category: dict[str, float] = {}
    monthly_buckets: dict[str, dict] = {}
    active_months: set[str] = set()

    def _ensure_month(m: str) -> dict:
        return monthly_buckets.setdefault(
            m,
            {
                "month": m,
                "income": 0.0,
                "operating_expenses": 0.0,
                "mortgage": 0.0,
                "expenses": 0.0,
                "covered_actual_operating": 0.0,
            },
        )

    for r in tx_rows:
        src_type = r["source_account_type"]
        src_cur = r["source_account_currency"] or "USD"
        is_direct = r["account_id"] == account_id
        is_assigned = r["assigned_property_id"] == account_id
        cat_norm = _normalize_rental_category(r["category"])

        is_income_cat = cat_norm in RENTAL_INCOME_CATEGORIES
        is_expense_cat = cat_norm in RENTAL_EXPENSE_CATEGORY_MAP

        if not is_direct and not is_assigned:
            if not auto_link_enabled:
                continue
            if src_type == "credit":
                if not is_expense_cat:
                    continue
            else:
                if not (is_income_cat or is_expense_cat):
                    continue

        raw_usd = _convert_usd(r["amount"], src_cur, rates)
        raw_prop = r["amount"] if src_cur == prop_cur else _cents(raw_usd / prop_rate)

        if is_direct:
            rental_impact = round(raw_prop, 2)
            rental_impact_usd = _cents(raw_usd)
            is_income_entry = rental_impact > 0
            se_line, group, is_mortgage, interest_only = (
                (None, "income", False, False)
                if is_income_entry
                else _classify_rental_expense(r["category"], direct=True)
            )
            source_kind = "direct"
        elif src_type == "credit":
            rental_impact = round(-raw_prop, 2)
            rental_impact_usd = _cents(-raw_usd)
            is_income_entry = False
            se_line, group, is_mortgage, interest_only = _classify_rental_expense(
                r["category"], direct=True if is_assigned else False
            )
            source_kind = "assigned" if is_assigned else "auto_linked"
        else:
            # checking / savings
            rental_impact = round(raw_prop, 2)
            rental_impact_usd = _cents(raw_usd)
            is_income_entry = is_income_cat
            if is_income_entry:
                se_line, group, is_mortgage, interest_only = (None, "income", False, False)
            else:
                se_line, group, is_mortgage, interest_only = _classify_rental_expense(
                    r["category"], direct=True if is_assigned else False
                )
            source_kind = "assigned" if is_assigned else "auto_linked"

        excluded = False
        exclusion_reason = None
        reconciled_by_stmt_id = None
        tx_month = r["date"][:7]

        if not is_direct and src_type in ("checking", "savings") and is_income_entry:
            if r["id"] in reconciled_tx_map:
                excluded = True
                exclusion_reason = "reconciled_to_pm_statement"
                reconciled_by_stmt_id = reconciled_tx_map[r["id"]]
            elif tx_month in gross_statement_months:
                excluded = True
                exclusion_reason = "superseded_by_pm_statement"
                reconciled_by_stmt_id = gross_statement_months[tx_month]

        tx_dict = {
            "id": r["id"],
            "account_id": r["account_id"],
            "date": r["date"],
            "description": r["description"],
            "amount": round(r["amount"], 2),
            "amount_usd": _cents(raw_usd),
            "category": r["category"],
            "source": source_kind,
            "source_kind": source_kind,
            "account_name": r["source_account_name"],
            "account_type": src_type,
            "source_account_name": r["source_account_name"],
            "source_account_type": src_type,
            "source_currency": src_cur,
            "rental_impact": rental_impact,
            "rental_impact_usd": rental_impact_usd,
            "schedule_e_line": se_line,
            "category_group": group,
            "is_mortgage": is_mortgage,
            "interest_only": interest_only,
            "excluded_from_totals": excluded,
            "exclusion_reason": exclusion_reason,
            "reconciled_by_pm_statement_id": reconciled_by_stmt_id,
            "assigned_property_id": r["assigned_property_id"],
        }
        transactions.append(tx_dict)

        if excluded:
            continue

        active_months.add(tx_month)
        mb = _ensure_month(tx_month)
        if is_income_entry:
            income_total = round(income_total + rental_impact, 2)
            mb["income"] = round(mb["income"] + rental_impact, 2)
        else:
            exp_mag = round(-rental_impact, 2)
            cat_label = r["category"] or "Uncategorized"
            expense_by_category[cat_label] = round(
                expense_by_category.get(cat_label, 0.0) + exp_mag, 2
            )
            mb["expenses"] = round(mb["expenses"] + exp_mag, 2)
            if is_mortgage:
                actual_mortgage_payments = round(actual_mortgage_payments + exp_mag, 2)
                mb["mortgage"] = round(mb["mortgage"] + exp_mag, 2)
            else:
                actual_operating_expenses = round(actual_operating_expenses + exp_mag, 2)
                mb["operating_expenses"] = round(mb["operating_expenses"] + exp_mag, 2)
                if group in covered_operating_groups:
                    mb["covered_actual_operating"] = round(
                        mb["covered_actual_operating"] + exp_mag, 2
                    )
                else:
                    variable_actual_operating = round(variable_actual_operating + exp_mag, 2)

    # Fold in gross_statement PM statements
    for stmt in pm_statements:
        if stmt.accounting_mode != "gross_statement":
            continue
        active_months.add(stmt.month)
        mb = _ensure_month(stmt.month)
        for ln in stmt.lines:
            if ln.line_type == "income":
                income_total = round(income_total + ln.amount, 2)
                mb["income"] = round(mb["income"] + ln.amount, 2)
            else:
                se_line, group, is_mortgage, _ = _classify_rental_expense(ln.category, direct=True)
                eff_se_line = ln.schedule_e_line or se_line
                if eff_se_line == "mortgage_interest" and not is_mortgage:
                    is_mortgage = True
                    group = "mortgage"
                exp_mag = round(ln.amount, 2)
                cat_label = ln.category or "Rental Expenses"
                expense_by_category[cat_label] = round(
                    expense_by_category.get(cat_label, 0.0) + exp_mag, 2
                )
                mb["expenses"] = round(mb["expenses"] + exp_mag, 2)
                if is_mortgage:
                    actual_mortgage_payments = round(actual_mortgage_payments + exp_mag, 2)
                    mb["mortgage"] = round(mb["mortgage"] + exp_mag, 2)
                else:
                    actual_operating_expenses = round(actual_operating_expenses + exp_mag, 2)
                    mb["operating_expenses"] = round(mb["operating_expenses"] + exp_mag, 2)
                    if group in covered_operating_groups:
                        mb["covered_actual_operating"] = round(
                            mb["covered_actual_operating"] + exp_mag, 2
                        )
                    else:
                        variable_actual_operating = round(variable_actual_operating + exp_mag, 2)

    ytd_expenses = round(actual_operating_expenses + actual_mortgage_payments, 2)
    ytd_noi = round(income_total - actual_operating_expenses, 2)
    ytd_net_profit = round(income_total - ytd_expenses, 2)
    months_with_activity = len(active_months)

    annualized_gross_rent = (
        round(income_total / months_with_activity * 12, 2)
        if months_with_activity > 0
        else round((monthly_rent_target or 0.0) * 12, 2)
    )
    annualized_variable_operating = (
        round(variable_actual_operating / months_with_activity * 12, 2)
        if months_with_activity > 0
        else 0.0
    )
    annualized_scheduled_operating = round(
        sum(fc.annual_amount for fc in active_fixed_costs if not fc.is_mortgage), 2
    )
    annualized_operating_expenses = round(
        annualized_variable_operating + annualized_scheduled_operating, 2
    )
    annualized_mortgage = (
        round(sum(fc.annual_amount for fc in active_fixed_costs if fc.is_mortgage), 2)
        if has_mortgage_fixed_cost
        else (
            round(actual_mortgage_payments / months_with_activity * 12, 2)
            if months_with_activity > 0
            else 0.0
        )
    )
    annualized_expenses = round(annualized_operating_expenses + annualized_mortgage, 2)
    annualized_noi = round(annualized_gross_rent - annualized_operating_expenses, 2)
    annualized_net_cash_flow = round(annualized_noi - annualized_mortgage, 2)
    monthly_noi = round(annualized_noi / 12, 2)
    monthly_net_cash_flow = round(annualized_net_cash_flow / 12, 2)

    cap_rate_pct = (
        round(annualized_noi / property_value * 100, 2)
        if property_value and property_value > 0
        else None
    )
    cash_on_cash_return_pct = (
        round(annualized_net_cash_flow / cash_invested * 100, 2)
        if cash_invested and cash_invested > 0
        else None
    )
    gross_yield_pct = (
        round(annualized_gross_rent / property_value * 100, 2)
        if property_value and property_value > 0
        else None
    )
    net_yield_pct = (
        round(annualized_net_cash_flow / property_value * 100, 2)
        if property_value and property_value > 0
        else None
    )

    monthly_cashflow = []
    for m_key in sorted(monthly_buckets.keys()):
        b = monthly_buckets[m_key]
        sched_op = round(
            sum(
                fc.monthly_equivalent
                for fc in active_fixed_costs
                if not fc.is_mortgage and _fixed_cost_active_in_month(fc, m_key)
            ),
            2,
        )
        sched_mtg = round(
            sum(
                fc.monthly_equivalent
                for fc in active_fixed_costs
                if fc.is_mortgage and _fixed_cost_active_in_month(fc, m_key)
            ),
            2,
        )
        norm_op = round((b["operating_expenses"] - b["covered_actual_operating"]) + sched_op, 2)
        norm_mtg = sched_mtg if has_mortgage_fixed_cost else b["mortgage"]
        norm_exp = round(norm_op + norm_mtg, 2)
        monthly_cashflow.append(
            {
                "month": m_key,
                "income": b["income"],
                "operating_expenses": b["operating_expenses"],
                "mortgage": b["mortgage"],
                "expenses": b["expenses"],
                "noi": round(b["income"] - b["operating_expenses"], 2),
                "net": round(b["income"] - b["expenses"], 2),
                "scheduled_operating": sched_op,
                "scheduled_mortgage": sched_mtg,
                "normalized_expenses": norm_exp,
                "normalized_net": round(b["income"] - norm_exp, 2),
            }
        )

    fixed_costs_monthly_operating = round(
        sum(fc.monthly_equivalent for fc in active_fixed_costs if not fc.is_mortgage), 2
    )
    fixed_costs_monthly_mortgage = round(
        sum(fc.monthly_equivalent for fc in active_fixed_costs if fc.is_mortgage), 2
    )

    property_value_usd = _to_usd(property_value) if property_value is not None else None
    cash_invested_usd = _to_usd(cash_invested) if cash_invested is not None else None

    return {
        "currency": prop_cur,
        "fx_rate_to_usd": prop_rate,
        "account": {
            "id": account["id"],
            "name": account["name"],
            "owner": account["owner"],
            "currency": prop_cur,
            "fx_rate_to_usd": prop_rate,
        },
        "year": year,
        "property_value": property_value,
        "property_value_usd": property_value_usd,
        "purchase_price": purchase_price,
        "cash_invested": cash_invested,
        "cash_invested_usd": cash_invested_usd,
        "auto_link_transactions": auto_link_enabled,
        "property_address": property_address,
        "monthly_rent_target": monthly_rent_target,
        "months_with_activity": months_with_activity,
        "ytd_income": income_total,
        "ytd_income_usd": _to_usd(income_total),
        "actual_operating_expenses": actual_operating_expenses,
        "actual_operating_expenses_usd": _to_usd(actual_operating_expenses),
        "actual_mortgage_payments": actual_mortgage_payments,
        "actual_mortgage_payments_usd": _to_usd(actual_mortgage_payments),
        "ytd_expenses": ytd_expenses,
        "ytd_expenses_usd": _to_usd(ytd_expenses),
        "ytd_noi": ytd_noi,
        "ytd_noi_usd": _to_usd(ytd_noi),
        "ytd_net_profit": ytd_net_profit,
        "ytd_net_profit_usd": _to_usd(ytd_net_profit),
        "annualized_gross_rent": annualized_gross_rent,
        "annualized_gross_rent_usd": _to_usd(annualized_gross_rent),
        "annualized_income": annualized_gross_rent,
        "annualized_income_usd": _to_usd(annualized_gross_rent),
        "annualized_operating_expenses": annualized_operating_expenses,
        "annualized_operating_expenses_usd": _to_usd(annualized_operating_expenses),
        "annualized_mortgage": annualized_mortgage,
        "annualized_mortgage_usd": _to_usd(annualized_mortgage),
        "annualized_expenses": annualized_expenses,
        "annualized_expenses_usd": _to_usd(annualized_expenses),
        "annualized_noi": annualized_noi,
        "annualized_noi_usd": _to_usd(annualized_noi),
        "annualized_net_cash_flow": annualized_net_cash_flow,
        "annualized_net_cash_flow_usd": _to_usd(annualized_net_cash_flow),
        "annualized_net_profit": annualized_net_cash_flow,
        "annualized_net_profit_usd": _to_usd(annualized_net_cash_flow),
        "monthly_noi": monthly_noi,
        "monthly_noi_usd": _to_usd(monthly_noi),
        "monthly_net_cash_flow": monthly_net_cash_flow,
        "monthly_net_cash_flow_usd": _to_usd(monthly_net_cash_flow),
        "cap_rate_pct": cap_rate_pct,
        "cash_on_cash_return_pct": cash_on_cash_return_pct,
        "gross_rental_yield_pct": gross_yield_pct,
        "net_rental_yield_pct": net_yield_pct,
        "fixed_costs_monthly_operating": fixed_costs_monthly_operating,
        "fixed_costs_monthly_mortgage": fixed_costs_monthly_mortgage,
        "has_fixed_costs": bool(active_fixed_costs),
        "pm_statements": [s.model_dump() for s in pm_statements],
        "expense_by_category": [
            {"category": k, "total": v}
            for k, v in sorted(expense_by_category.items(), key=lambda kv: -kv[1])
        ],
        "monthly_cashflow": monthly_cashflow,
        "transactions": transactions,
    }


@app.get("/api/rental/summary")
def rental_summary(
    account_id: int = Query(...),
    year: Optional[str] = Query(None, description="YYYY; defaults to current year"),
    conn: sqlite3.Connection = Depends(get_db),
):
    return _compute_rental_summary(conn, account_id, year)


def _compute_schedule_e(
    conn: sqlite3.Connection,
    account_id: int,
    year: Optional[str],
    include_scheduled_fallback: bool,
) -> ScheduleEOut:
    summary = _compute_rental_summary(conn, account_id, year)
    rates = _fx_rate_map(conn)
    cur = summary["currency"]
    fx_rate = summary["fx_rate_to_usd"]

    def _to_usd(val: float) -> float:
        return _convert_usd(val, cur, rates)

    fc_rows = conn.execute(
        "SELECT * FROM rental_fixed_costs WHERE account_id = ?", (account_id,)
    ).fetchall()
    active_fcs = [
        fc
        for fc in (_serialize_fixed_cost(r) for r in fc_rows)
        if _fixed_cost_active_in_year(fc, summary["year"])
    ]

    # Weighted average interest ratio across active mortgage fixed costs with interest_portion set
    mtg_with_interest = [
        fc for fc in active_fcs if fc.is_mortgage and fc.interest_portion is not None
    ]
    total_mtg_amt = sum(fc.amount for fc in mtg_with_interest)
    interest_ratio: Optional[float] = (
        (sum(fc.interest_portion or 0.0 for fc in mtg_with_interest) / total_mtg_amt)
        if total_mtg_amt > 0
        else None
    )

    actual_by_line: dict[str, float] = {e["key"]: 0.0 for e in SCHEDULE_E_LINES}
    count_by_line: dict[str, int] = {e["key"]: 0 for e in SCHEDULE_E_LINES}
    scheduled_by_line: dict[str, float] = {e["key"]: 0.0 for e in SCHEDULE_E_LINES}

    has_unprorated_pi = False

    for tx in summary["transactions"]:
        if tx["excluded_from_totals"] or tx["schedule_e_line"] is None:
            continue
        key = tx["schedule_e_line"]
        if key not in actual_by_line:
            key = "other"
        amt = -tx["rental_impact"]
        if tx["is_mortgage"] and not tx["interest_only"]:
            if interest_ratio is not None:
                amt = round(amt * interest_ratio, 2)
            else:
                has_unprorated_pi = True
        actual_by_line[key] = round(actual_by_line[key] + amt, 2)
        count_by_line[key] += 1

    for stmt in summary["pm_statements"]:
        if stmt["accounting_mode"] != "gross_statement":
            continue
        for ln in stmt["lines"]:
            if ln["line_type"] != "expense":
                continue
            key = (
                ln.get("schedule_e_line")
                or _classify_rental_expense(ln["category"], direct=True)[0]
            )
            if key not in actual_by_line:
                key = "other"
            amt = ln["amount"]
            if key == "mortgage_interest" and "interest" not in ln["category"].lower():
                if interest_ratio is not None:
                    amt = round(amt * interest_ratio, 2)
                else:
                    has_unprorated_pi = True
            actual_by_line[key] = round(actual_by_line[key] + amt, 2)
            count_by_line[key] += 1

    for fc in active_fcs:
        key = fc.schedule_e_line if fc.schedule_e_line in scheduled_by_line else "other"
        if fc.is_mortgage and fc.interest_portion is not None:
            cycles = FIXED_COST_FREQUENCY_CYCLES[fc.frequency]
            sched_amt = round(fc.interest_portion * cycles, 2)
        else:
            sched_amt = fc.annual_amount
        scheduled_by_line[key] = round(scheduled_by_line[key] + sched_amt, 2)

    lines: list[ScheduleELineOut] = []
    total_actual = 0.0
    total_effective = 0.0
    for entry in SCHEDULE_E_LINES:
        key = entry["key"]
        act = round(actual_by_line[key], 2)
        sched = round(scheduled_by_line[key], 2)
        eff = sched if (include_scheduled_fallback and act == 0.0 and sched > 0.0) else act
        total_actual = round(total_actual + act, 2)
        total_effective = round(total_effective + eff, 2)
        lines.append(
            ScheduleELineOut(
                key=key,
                irs_line=entry["irs_line"],
                label=entry["label"],
                actual=act,
                actual_usd=_to_usd(act),
                scheduled_annual=sched,
                scheduled_annual_usd=_to_usd(sched),
                effective=eff,
                effective_usd=_to_usd(eff),
                item_count=count_by_line[key],
            )
        )

    warnings: list[str] = []
    if has_unprorated_pi:
        warnings.append(
            "Mortgage P&I payments are included at 100% on Line 12. Verify deductible interest "
            "against IRS Form 1098 or set interest_portion on your mortgage fixed cost."
        )
    warnings.append(
        "IRS Schedule E Line 18 (Depreciation) is non-cash and calculated separately by your CPA."
    )

    rents_received = round(summary["ytd_income"], 2)
    net_rental_income = round(rents_received - total_effective, 2)

    return ScheduleEOut(
        account_id=account_id,
        property_name=summary["account"]["name"],
        property_address=summary["property_address"],
        year=summary["year"],
        currency=cur,
        fx_rate_to_usd=fx_rate,
        include_scheduled_fallback=include_scheduled_fallback,
        rents_received=rents_received,
        rents_received_usd=_to_usd(rents_received),
        lines=lines,
        total_actual_expenses=total_actual,
        total_actual_expenses_usd=_to_usd(total_actual),
        total_expenses=total_effective,
        total_expenses_usd=_to_usd(total_effective),
        net_rental_income=net_rental_income,
        net_rental_income_usd=_to_usd(net_rental_income),
        warnings=warnings,
    )


@app.get("/api/rental/schedule-e", response_model=ScheduleEOut)
def get_rental_schedule_e(
    account_id: int = Query(...),
    year: Optional[str] = Query(None),
    include_scheduled_fallback: bool = Query(False),
    conn: sqlite3.Connection = Depends(get_db),
):
    return _compute_schedule_e(conn, account_id, year, include_scheduled_fallback)


@app.get("/api/rental/schedule-e/export")
def export_rental_schedule_e(
    account_id: int = Query(...),
    year: Optional[str] = Query(None),
    include_scheduled_fallback: bool = Query(False),
    conn: sqlite3.Connection = Depends(get_db),
):
    report = _compute_schedule_e(conn, account_id, year, include_scheduled_fallback)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["property", _sanitize_csv_cell(report.property_name)])
    if report.property_address:
        writer.writerow(["property_address", _sanitize_csv_cell(report.property_address)])
    writer.writerow(["year", _sanitize_csv_cell(report.year)])
    writer.writerow([])
    writer.writerow(
        [
            "irs_line",
            "category",
            "actual_amount",
            "scheduled_annual",
            "report_amount",
            "currency",
            "report_amount_usd",
            "item_count",
        ]
    )
    writer.writerow(
        [
            _sanitize_csv_cell("Line 3"),
            _sanitize_csv_cell("Rents received"),
            f"{report.rents_received:.2f}",
            "",
            f"{report.rents_received:.2f}",
            _sanitize_csv_cell(report.currency),
            f"{report.rents_received_usd:.2f}",
            "",
        ]
    )
    for ln in report.lines:
        writer.writerow(
            [
                _sanitize_csv_cell(ln.irs_line),
                _sanitize_csv_cell(ln.label),
                f"{ln.actual:.2f}",
                f"{ln.scheduled_annual:.2f}",
                f"{ln.effective:.2f}",
                _sanitize_csv_cell(report.currency),
                f"{ln.effective_usd:.2f}",
                ln.item_count,
            ]
        )
    writer.writerow(
        [
            _sanitize_csv_cell("Line 20"),
            _sanitize_csv_cell("Total expenses"),
            f"{report.total_actual_expenses:.2f}",
            "",
            f"{report.total_expenses:.2f}",
            _sanitize_csv_cell(report.currency),
            f"{report.total_expenses_usd:.2f}",
            "",
        ]
    )
    writer.writerow(
        [
            _sanitize_csv_cell("Line 21"),
            _sanitize_csv_cell("Net rental income / (loss)"),
            "",
            "",
            f"{report.net_rental_income:.2f}",
            _sanitize_csv_cell(report.currency),
            f"{report.net_rental_income_usd:.2f}",
            "",
        ]
    )
    slug = re.sub(r"[^a-z0-9]+", "-", report.property_name.lower()).strip("-") or "property"
    filename = f"schedule-e-{slug}-{report.year}.csv"
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/networth", response_model=NetWorthSnapshotOut)
def create_or_update_networth(
    snapshot: NetWorthSnapshotIn, conn: sqlite3.Connection = Depends(get_db)
):
    account = conn.execute(
        "SELECT id FROM accounts WHERE id = ?", (snapshot.account_id,)
    ).fetchone()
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
    rates = _fx_rate_map(conn)
    row = conn.execute(
        """
        SELECT n.*, a.name AS account_name, a.type AS account_type, a.currency AS currency
        FROM net_worth_snapshots n
        JOIN accounts a ON a.id = n.account_id
        WHERE n.month = ? AND n.account_id = ?
        """,
        (snapshot.month, snapshot.account_id),
    ).fetchone()
    d = row_to_dict(row)
    cur = d.get("currency") or "USD"
    d["currency"] = cur
    d["balance_usd"] = _convert_usd(d["balance"], cur, rates)
    return NetWorthSnapshotOut(**d)


@app.post("/api/networth/bulk", response_model=BulkNetWorthOut)
def bulk_upsert_networth(payload: BulkNetWorthIn, conn: sqlite3.Connection = Depends(get_db)):
    seen_ids: set[int] = set()
    duplicates: list[int] = []
    for entry in payload.entries:
        if entry.account_id in seen_ids and entry.account_id not in duplicates:
            duplicates.append(entry.account_id)
        seen_ids.add(entry.account_id)
    if duplicates:
        dup_str = ", ".join(str(i) for i in duplicates)
        raise HTTPException(
            status_code=422,
            detail=f"Duplicate account_id in entries: {dup_str}",
        )

    ordered_ids = [entry.account_id for entry in payload.entries]
    placeholders = ",".join("?" for _ in ordered_ids)
    existing_rows = conn.execute(
        f"SELECT id FROM accounts WHERE id IN ({placeholders})",
        ordered_ids,
    ).fetchall()
    existing_ids = {int(r["id"]) for r in existing_rows}
    missing = [aid for aid in ordered_ids if aid not in existing_ids]
    if missing:
        miss_str = ", ".join(str(i) for i in missing)
        raise HTTPException(
            status_code=404,
            detail=f"account_id not found: {miss_str}",
        )

    with conn:
        for entry in payload.entries:
            conn.execute(
                """
                INSERT INTO net_worth_snapshots (month, account_id, balance)
                VALUES (?, ?, ?)
                ON CONFLICT (month, account_id) DO UPDATE SET balance = excluded.balance
                """,
                (payload.month, entry.account_id, entry.balance),
            )

    rates = _fx_rate_map(conn)
    saved_rows = conn.execute(
        f"""
        SELECT n.*, a.name AS account_name, a.type AS account_type, a.currency AS currency
        FROM net_worth_snapshots n
        JOIN accounts a ON a.id = n.account_id
        WHERE n.month = ? AND n.account_id IN ({placeholders})
        """,
        [payload.month, *ordered_ids],
    ).fetchall()
    by_account_id: dict[int, NetWorthSnapshotOut] = {}
    for row in saved_rows:
        d = row_to_dict(row)
        cur = d.get("currency") or "USD"
        d["currency"] = cur
        d["balance_usd"] = _convert_usd(d["balance"], cur, rates)
        by_account_id[int(d["account_id"])] = NetWorthSnapshotOut(**d)

    snapshots = [by_account_id[aid] for aid in ordered_ids]
    return BulkNetWorthOut(
        month=payload.month,
        saved_count=len(snapshots),
        snapshots=snapshots,
    )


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


def _retirement_529_total(conn: sqlite3.Connection) -> float:
    """Sum latest USD-converted balances of all type='529' accounts (clamped at >= 0)."""
    rates = _fx_rate_map(conn)
    rows = conn.execute(
        """
        SELECT a.currency,
               (SELECT n.balance FROM net_worth_snapshots n
                WHERE n.account_id = a.id ORDER BY n.month DESC LIMIT 1) AS balance
        FROM accounts a
        WHERE a.type = '529'
        """
    ).fetchall()
    total = 0.0
    for r in rows:
        raw_balance = r["balance"]
        if raw_balance is not None:
            total += _convert_usd(raw_balance, r["currency"] or "USD", rates)
    return _cents(max(0.0, total))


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
    rates = _fx_rate_map(conn)
    rows = conn.execute(
        """
        SELECT a.id, a.name, a.type, a.tax_treatment, a.owner, a.currency,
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
        cur = r["currency"] or "USD"
        rate = rates.get(cur, 1.0)
        raw_balance = r["balance"]
        usd_balance = _convert_usd(raw_balance, cur, rates) if raw_balance is not None else None
        if r["type"] == "retirement":
            source_rows = breakdowns.get(r["id"], [])
            sources_out: list[ContributionSourceEntry] = []
            if source_rows:
                pretax_balance = 0.0
                roth_balance = 0.0
                native_source_total = 0.0
                for s in source_rows:
                    src_native = s["balance"]
                    src_usd = _convert_usd(src_native, cur, rates)
                    native_source_total += src_native
                    if s["tax_bucket"] == "pretax":
                        pretax_balance += src_usd
                    else:
                        roth_balance += src_usd
                    sources_out.append(
                        ContributionSourceEntry(
                            source_name=s["source_name"],
                            balance=src_usd,
                            native_balance=src_native,
                            tax_bucket=s["tax_bucket"],
                        )
                    )
                pretax_balance = _cents(pretax_balance)
                roth_balance = _cents(roth_balance)
                # The source rows ARE the balance; a lump snapshot (if any)
                # would double-count against them, so the account's effective
                # balance is the sum of its sources.
                usd_balance = _cents(pretax_balance + roth_balance)
                native_balance: Optional[float] = _cents(native_source_total)
            elif usd_balance is not None and r["tax_treatment"] == "roth":
                pretax_balance, roth_balance = 0.0, usd_balance
                native_balance = raw_balance
            elif usd_balance is not None:
                # Default unclassified retirement money to pretax — that's
                # what this household actually holds (401k + Trad IRAs).
                pretax_balance, roth_balance = usd_balance, 0.0
                native_balance = raw_balance
            else:
                pretax_balance = roth_balance = 0.0
                native_balance = None
            accounts.append(
                RetirementAccountEntry(
                    id=r["id"],
                    name=r["name"],
                    tax_treatment=r["tax_treatment"],
                    owner=r["owner"],
                    balance=usd_balance,
                    needs_snapshot=usd_balance is None,
                    pretax_balance=pretax_balance,
                    roth_balance=roth_balance,
                    has_source_breakdown=bool(source_rows),
                    sources=sources_out,
                    currency=cur,
                    fx_rate_to_usd=rate,
                    native_balance=native_balance,
                )
            )
            pretax_total += pretax_balance
            roth_total += roth_balance
        elif usd_balance is not None:  # type == 'investment'
            taxable_total += usd_balance

    return RetirementAccountsOut(
        accounts=accounts,
        pretax_total=_cents(pretax_total),
        roth_total=_cents(roth_total),
        taxable_investable_total=_cents(taxable_total),
        current_balance=_cents(pretax_total + roth_total + taxable_total),
        education_529_total=_retirement_529_total(conn),
        has_linked_accounts=len(rows) > 0,
    )


def _row_to_life_event(row: sqlite3.Row) -> dict:
    d = row_to_dict(row)
    d["inflation_adjusted"] = bool(d["inflation_adjusted"])
    d["use_529_first"] = bool(d["use_529_first"])
    d["enabled"] = bool(d["enabled"])
    return d


def _load_life_events(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM retirement_life_events ORDER BY start_year ASC, end_year ASC, id ASC"
    ).fetchall()
    return [_row_to_life_event(r) for r in rows]


def _validate_life_event(data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not (1 <= len(name) <= 80):
        raise HTTPException(status_code=422, detail="Name must be 1 to 80 characters.")
    notes = (data.get("notes") or "").strip()
    if len(notes) > 300:
        raise HTTPException(status_code=422, detail="Notes must be 300 characters or fewer.")
    amount = float(data["amount"])
    if not math.isfinite(amount) or amount <= 0 or amount > 1_000_000_000.0:
        raise HTTPException(
            status_code=422, detail="Amount must be a finite number between 0 and 1,000,000,000."
        )
    amount = round(amount, 2)
    start_year = int(data["start_year"])
    if not (1900 <= start_year <= 2200):
        raise HTTPException(status_code=422, detail="start_year must be between 1900 and 2200.")
    raw_end = data.get("end_year")
    end_year = start_year if raw_end is None else int(raw_end)
    if not (start_year <= end_year <= 2200):
        raise HTTPException(status_code=422, detail="end_year must be between start_year and 2200.")
    direction = data["direction"]
    tax_mode = data.get("tax_mode") or "tax_free"
    override = data.get("tax_rate_override_pct")
    if override is not None:
        override = float(override)
        if not math.isfinite(override) or override < 0.0 or override > 100.0:
            raise HTTPException(
                status_code=422, detail="tax_rate_override_pct must be between 0 and 100."
            )
        override = round(override, 2)
    use_529_first = bool(data.get("use_529_first", False))
    if direction == "outflow":
        if tax_mode != "tax_free":
            raise HTTPException(status_code=422, detail="Outflow events must use tax_free.")
        if override is not None:
            raise HTTPException(
                status_code=422, detail="Outflow events cannot have tax_rate_override_pct."
            )
    else:
        if use_529_first:
            raise HTTPException(status_code=422, detail="Inflow events cannot use 529 accounts.")
        if tax_mode == "tax_free" and override is not None:
            raise HTTPException(
                status_code=422, detail="tax_free events cannot have tax_rate_override_pct."
            )
    return {
        "name": name,
        "preset": data.get("preset"),
        "direction": direction,
        "amount": amount,
        "start_year": start_year,
        "end_year": end_year,
        "inflation_adjusted": bool(data.get("inflation_adjusted", True)),
        "tax_mode": tax_mode,
        "tax_rate_override_pct": override,
        "use_529_first": use_529_first,
        "enabled": bool(data.get("enabled", True)),
        "notes": notes,
    }


def _load_people(conn: sqlite3.Connection) -> list[dict]:
    return [
        row_to_dict(r)
        for r in conn.execute("SELECT * FROM retirement_people ORDER BY id").fetchall()
    ]


def _match_person(owner: Optional[str], names: list[str]) -> Optional[str]:
    key = (owner or "").strip().lower()
    return next((nm for nm in names if nm.strip().lower() == key), None)


def _assign_owners(
    buckets: RetirementAccountsOut, names: list[str]
) -> tuple[dict[str, float], dict[str, float]]:
    """Split pretax/Roth balances by account owner. Accounts whose owner
    matches no person still count, under the first person, and are flagged
    needs_owner (never silently dropped)."""
    pretax_by = {nm: 0.0 for nm in names}
    roth_by = {nm: 0.0 for nm in names}
    for a in buckets.accounts:
        owner = _match_person(a.owner, names)
        a.needs_owner = bool(names) and owner is None
        owner = owner or (names[0] if names else None)
        if owner is not None:
            pretax_by[owner] += a.pretax_balance
            roth_by[owner] += a.roth_balance
    return pretax_by, roth_by


def _compute_retirement_rental_summary(
    conn: sqlite3.Connection,
) -> RetirementRentalSummaryOut:
    """Compute household-level Configured Run-Rate and Trailing 12-Month Actual
    net rental cash flow in USD across all real_estate accounts without
    double-counting unassigned bank/card transactions or reconciled PM deposits.
    """
    current_ym = datetime.now(timezone.utc).strftime("%Y-%m")
    window_start_month = _shift_month(current_ym, -11)
    window_end_month = current_ym

    prop_rows = conn.execute(
        "SELECT id, name, currency FROM accounts WHERE type = 'real_estate' ORDER BY name ASC, id ASC"
    ).fetchall()
    if not prop_rows:
        empty_cfg = RentalIncomeSourceSummaryOut(months_with_activity=None)
        empty_ttm = RentalIncomeSourceSummaryOut(months_with_activity=0)
        return RetirementRentalSummaryOut(
            window_start_month=window_start_month,
            window_end_month=window_end_month,
            property_count=0,
            properties=[],
            configured_run_rate=empty_cfg,
            trailing_12m_actual=empty_ttm,
            negative_properties_configured=[],
            negative_properties_trailing_12m=[],
            warnings=[],
        )

    rates = _fx_rate_map(conn)
    prop_ids = [r["id"] for r in prop_rows]
    prop_meta: dict[int, dict] = {}
    for r in prop_rows:
        pid = r["id"]
        prop_cur = r["currency"] or "USD"
        config_row = conn.execute(
            "SELECT * FROM rental_config WHERE account_id = ?", (pid,)
        ).fetchone()
        cfg = _rental_config_dict(config_row, pid)
        monthly_rent = cfg["monthly_rent"]
        auto_link = bool(cfg["auto_link_transactions"])

        fc_rows = conn.execute(
            "SELECT * FROM rental_fixed_costs WHERE account_id = ? ORDER BY id ASC",
            (pid,),
        ).fetchall()
        active_fcs = [
            fc
            for fc in (_serialize_fixed_cost(fr) for fr in fc_rows)
            if _fixed_cost_active_in_month(fc, current_ym)
        ]
        has_configured = (monthly_rent is not None and monthly_rent > 0) or len(active_fcs) > 0
        if has_configured:
            cfg_gross_prop = round((monthly_rent or 0.0) * 12.0, 2)
            cfg_op_prop = round(sum(fc.annual_amount for fc in active_fcs if not fc.is_mortgage), 2)
            cfg_mtg_prop = round(sum(fc.annual_amount for fc in active_fcs if fc.is_mortgage), 2)
            cfg_net_prop = round(cfg_gross_prop - cfg_op_prop - cfg_mtg_prop, 2)
            cfg_gross_usd = _cents(_convert_usd(cfg_gross_prop, prop_cur, rates))
            cfg_op_usd = _cents(_convert_usd(cfg_op_prop, prop_cur, rates))
            cfg_mtg_usd = _cents(_convert_usd(cfg_mtg_prop, prop_cur, rates))
            cfg_net_usd = _cents(_convert_usd(cfg_net_prop, prop_cur, rates))
            cfg_monthly_net_usd = _cents(cfg_net_usd / 12.0)
            cfg_is_neg = cfg_net_usd < 0
        else:
            cfg_gross_usd = cfg_op_usd = cfg_mtg_usd = cfg_net_usd = cfg_monthly_net_usd = 0.0
            cfg_is_neg = False

        pm_rows = conn.execute(
            """
            SELECT * FROM rental_pm_statements
            WHERE account_id = ? AND month >= ? AND month <= ?
            ORDER BY month ASC, id ASC
            """,
            (pid, window_start_month, window_end_month),
        ).fetchall()
        pm_statements = [_serialize_pm_statement(conn, pr) for pr in pm_rows]
        gross_months = {
            s.month: s.id for s in pm_statements if s.accounting_mode == "gross_statement"
        }

        prop_meta[pid] = {
            "account_id": pid,
            "name": r["name"],
            "currency": prop_cur,
            "auto_link_transactions": auto_link,
            "has_configured_rental": has_configured,
            "cfg_gross_usd": cfg_gross_usd,
            "cfg_op_usd": cfg_op_usd,
            "cfg_mtg_usd": cfg_mtg_usd,
            "cfg_net_usd": cfg_net_usd,
            "cfg_monthly_net_usd": cfg_monthly_net_usd,
            "cfg_is_neg": cfg_is_neg,
            "pm_statements": pm_statements,
            "gross_months": gross_months,
            "has_presence": has_configured or len(pm_statements) > 0,
            "ttm_gross_usd": 0.0,
            "ttm_op_usd": 0.0,
            "ttm_mtg_usd": 0.0,
            "ttm_months": set(),
        }

    # Cross-window reconciliation map across ALL years for gross_statement PM statements
    recon_rows = conn.execute(
        """
        SELECT id, reconciled_transaction_id FROM rental_pm_statements
        WHERE accounting_mode = 'gross_statement'
          AND reconciled_transaction_id IS NOT NULL
        """
    ).fetchall()
    reconciled_tx_map = {r["reconciled_transaction_id"]: r["id"] for r in recon_rows}

    placeholders = ",".join("?" for _ in prop_ids)
    tx_rows = conn.execute(
        f"""
        SELECT t.*, a.type AS source_account_type, a.currency AS source_account_currency,
               rta.property_account_id AS assigned_property_id
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        LEFT JOIN rental_transaction_assignments rta ON rta.transaction_id = t.id
        WHERE t.date >= ? AND t.date < ?
          AND (
              t.account_id IN ({placeholders})
              OR rta.property_account_id IN ({placeholders})
              OR (rta.property_account_id IS NULL AND a.type IN ('checking', 'savings', 'credit'))
          )
        ORDER BY t.date ASC, t.id ASC
        """,
        [f"{window_start_month}-01", f"{window_end_month}-32", *prop_ids, *prop_ids],
    ).fetchall()

    direct_or_assigned: list[sqlite3.Row] = []
    unassigned_candidates: list[sqlite3.Row] = []
    for r in tx_rows:
        if r["account_id"] in prop_meta:
            prop_meta[r["account_id"]]["has_presence"] = True
            direct_or_assigned.append(r)
        elif r["assigned_property_id"] in prop_meta:
            prop_meta[r["assigned_property_id"]]["has_presence"] = True
            direct_or_assigned.append(r)
        else:
            cat_norm = _normalize_rental_category(r["category"])
            is_inc = cat_norm in RENTAL_INCOME_CATEGORIES
            is_exp = cat_norm in RENTAL_EXPENSE_CATEGORY_MAP
            if r["source_account_type"] == "credit":
                if is_exp:
                    unassigned_candidates.append(r)
            elif is_inc or is_exp:
                unassigned_candidates.append(r)

    warnings: list[str] = []
    eligible_targets = sorted(
        (m for m in prop_meta.values() if m["auto_link_transactions"]),
        key=lambda m: m["account_id"],
    )
    active_eligible = [m for m in eligible_targets if m["has_presence"]]
    primary_target_id: Optional[int] = None
    if active_eligible:
        primary_target_id = active_eligible[0]["account_id"]
        if len(active_eligible) >= 2 and unassigned_candidates:
            warnings.append(
                "Multiple rental properties have auto-link enabled; unassigned bank/card rental "
                "transactions were attributed once to "
                f"{active_eligible[0]['name']}. Assign transactions explicitly in Data & Settings "
                "or disable auto-link on other properties."
            )
    elif eligible_targets:
        primary_target_id = eligible_targets[0]["account_id"]

    def _apply_tx(target_id: int, r: sqlite3.Row, is_direct: bool, is_assigned: bool) -> None:
        meta = prop_meta[target_id]
        src_type = r["source_account_type"]
        src_cur = r["source_account_currency"] or "USD"
        cat_norm = _normalize_rental_category(r["category"])
        is_income_cat = cat_norm in RENTAL_INCOME_CATEGORIES
        raw_usd = _convert_usd(r["amount"], src_cur, rates)

        if is_direct:
            impact_usd = _cents(raw_usd)
            is_income_entry = impact_usd > 0
            _, _, is_mortgage, _ = (
                (None, "income", False, False)
                if is_income_entry
                else _classify_rental_expense(r["category"], direct=True)
            )
        elif src_type == "credit":
            impact_usd = _cents(-raw_usd)
            is_income_entry = False
            _, _, is_mortgage, _ = _classify_rental_expense(r["category"], direct=is_assigned)
        else:
            impact_usd = _cents(raw_usd)
            is_income_entry = is_income_cat
            if is_income_entry:
                is_mortgage = False
            else:
                _, _, is_mortgage, _ = _classify_rental_expense(r["category"], direct=is_assigned)

        tx_month = r["date"][:7]
        if not is_direct and src_type in ("checking", "savings") and is_income_entry:
            if r["id"] in reconciled_tx_map or tx_month in meta["gross_months"]:
                return

        meta["ttm_months"].add(tx_month)
        if is_income_entry:
            meta["ttm_gross_usd"] = _cents(meta["ttm_gross_usd"] + impact_usd)
        else:
            exp_mag = _cents(-impact_usd)
            if is_mortgage:
                meta["ttm_mtg_usd"] = _cents(meta["ttm_mtg_usd"] + exp_mag)
            else:
                meta["ttm_op_usd"] = _cents(meta["ttm_op_usd"] + exp_mag)

    for r in direct_or_assigned:
        if r["account_id"] in prop_meta:
            _apply_tx(r["account_id"], r, is_direct=True, is_assigned=False)
        else:
            _apply_tx(r["assigned_property_id"], r, is_direct=False, is_assigned=True)

    if primary_target_id is not None:
        for r in unassigned_candidates:
            _apply_tx(primary_target_id, r, is_direct=False, is_assigned=False)

    # Fold in gross_statement PM statements for each property
    for meta in prop_meta.values():
        prop_cur = meta["currency"]
        for stmt in meta["pm_statements"]:
            if stmt.accounting_mode != "gross_statement":
                continue
            meta["ttm_months"].add(stmt.month)
            for ln in stmt.lines:
                amt_usd = _cents(_convert_usd(ln.amount, prop_cur, rates))
                if ln.line_type == "income":
                    meta["ttm_gross_usd"] = _cents(meta["ttm_gross_usd"] + amt_usd)
                else:
                    se_line, _, is_mortgage, _ = _classify_rental_expense(ln.category, direct=True)
                    eff_se_line = ln.schedule_e_line or se_line
                    if eff_se_line == "mortgage_interest" and not is_mortgage:
                        is_mortgage = True
                    if is_mortgage:
                        meta["ttm_mtg_usd"] = _cents(meta["ttm_mtg_usd"] + amt_usd)
                    else:
                        meta["ttm_op_usd"] = _cents(meta["ttm_op_usd"] + amt_usd)

    properties_out: list[RetirementRentalPropertyOut] = []
    all_ttm_months: set[str] = set()
    neg_cfg: list[str] = []
    neg_ttm: list[str] = []

    cfg_gross_total = cfg_op_total = cfg_mtg_total = cfg_raw_net_total = 0.0
    ttm_gross_total = ttm_op_total = ttm_mtg_total = ttm_raw_net_total = 0.0

    for meta in prop_meta.values():
        ttm_month_count = len(meta["ttm_months"])
        has_ttm = ttm_month_count > 0
        if not meta["has_configured_rental"] and not has_ttm:
            continue

        ttm_net = _cents(meta["ttm_gross_usd"] - meta["ttm_op_usd"] - meta["ttm_mtg_usd"])
        ttm_monthly_net = _cents(ttm_net / 12.0)
        ttm_is_neg = has_ttm and ttm_net < 0

        properties_out.append(
            RetirementRentalPropertyOut(
                account_id=meta["account_id"],
                name=meta["name"],
                currency=meta["currency"],
                auto_link_transactions=meta["auto_link_transactions"],
                has_configured_rental=meta["has_configured_rental"],
                has_trailing_12m_activity=has_ttm,
                configured_annual_gross_rent_usd=meta["cfg_gross_usd"],
                configured_annual_operating_expenses_usd=meta["cfg_op_usd"],
                configured_annual_mortgage_usd=meta["cfg_mtg_usd"],
                configured_annual_net_usd=meta["cfg_net_usd"],
                configured_monthly_net_usd=meta["cfg_monthly_net_usd"],
                configured_is_negative=meta["cfg_is_neg"],
                trailing_12m_months_with_activity=ttm_month_count,
                trailing_12m_annual_gross_rent_usd=meta["ttm_gross_usd"],
                trailing_12m_annual_operating_expenses_usd=meta["ttm_op_usd"],
                trailing_12m_annual_mortgage_usd=meta["ttm_mtg_usd"],
                trailing_12m_annual_net_usd=ttm_net,
                trailing_12m_monthly_net_usd=ttm_monthly_net,
                trailing_12m_is_negative=ttm_is_neg,
            )
        )
        all_ttm_months.update(meta["ttm_months"])
        if meta["cfg_is_neg"]:
            neg_cfg.append(meta["name"])
        if ttm_is_neg:
            neg_ttm.append(meta["name"])

        cfg_gross_total = _cents(cfg_gross_total + meta["cfg_gross_usd"])
        cfg_op_total = _cents(cfg_op_total + meta["cfg_op_usd"])
        cfg_mtg_total = _cents(cfg_mtg_total + meta["cfg_mtg_usd"])
        cfg_raw_net_total = _cents(cfg_raw_net_total + meta["cfg_net_usd"])

        ttm_gross_total = _cents(ttm_gross_total + meta["ttm_gross_usd"])
        ttm_op_total = _cents(ttm_op_total + meta["ttm_op_usd"])
        ttm_mtg_total = _cents(ttm_mtg_total + meta["ttm_mtg_usd"])
        ttm_raw_net_total = _cents(ttm_raw_net_total + ttm_net)

    cfg_clamped_annual = max(0.0, cfg_raw_net_total)
    ttm_clamped_annual = max(0.0, ttm_raw_net_total)

    return RetirementRentalSummaryOut(
        window_start_month=window_start_month,
        window_end_month=window_end_month,
        property_count=len(properties_out),
        properties=properties_out,
        configured_run_rate=RentalIncomeSourceSummaryOut(
            annual_gross_rent_usd=cfg_gross_total,
            annual_operating_expenses_usd=cfg_op_total,
            annual_mortgage_usd=cfg_mtg_total,
            annual_expenses_usd=_cents(cfg_op_total + cfg_mtg_total),
            raw_annual_net_usd=cfg_raw_net_total,
            raw_monthly_net_usd=_cents(cfg_raw_net_total / 12.0),
            annual_net_cash_flow_usd=cfg_clamped_annual,
            monthly_net_cash_flow_usd=_cents(cfg_clamped_annual / 12.0),
            is_clamped=cfg_raw_net_total < 0,
            months_with_activity=None,
        ),
        trailing_12m_actual=RentalIncomeSourceSummaryOut(
            annual_gross_rent_usd=ttm_gross_total,
            annual_operating_expenses_usd=ttm_op_total,
            annual_mortgage_usd=ttm_mtg_total,
            annual_expenses_usd=_cents(ttm_op_total + ttm_mtg_total),
            raw_annual_net_usd=ttm_raw_net_total,
            raw_monthly_net_usd=_cents(ttm_raw_net_total / 12.0),
            annual_net_cash_flow_usd=ttm_clamped_annual,
            monthly_net_cash_flow_usd=_cents(ttm_clamped_annual / 12.0),
            is_clamped=ttm_raw_net_total < 0,
            months_with_activity=len(all_ttm_months),
        ),
        negative_properties_configured=neg_cfg,
        negative_properties_trailing_12m=neg_ttm,
        warnings=warnings,
    )


@app.get("/api/retirement/rental-summary", response_model=RetirementRentalSummaryOut)
def get_retirement_rental_summary(conn: sqlite3.Connection = Depends(get_db)):
    return _compute_retirement_rental_summary(conn)


@app.get("/api/retirement/accounts", response_model=RetirementAccountsOut)
def get_retirement_accounts(conn: sqlite3.Connection = Depends(get_db)):
    buckets = _retirement_buckets(conn)
    _assign_owners(buckets, [p["name"] for p in _load_people(conn)])
    return buckets


_PERSON_FIELDS = list(RetirementPersonIn.model_fields)
# Household assumptions stored on retirement_assumptions; all but
# return_volatility_pct are compute_projection keyword arguments.
_HOUSEHOLD_FIELDS = [
    f for f in RetirementAssumptionsIn.model_fields if f not in ("current_balance", "people")
]


def _prepare_retirement_projection_inputs(
    data: dict, people: list[dict], conn: sqlite3.Connection
) -> dict:
    this_year = datetime.now(timezone.utc).year
    names = [p["name"] for p in people]
    buckets = _retirement_buckets(conn)
    pretax_by, roth_by = _assign_owners(buckets, names)
    if buckets.has_linked_accounts:
        taxable = buckets.taxable_investable_total
        current_balance = round(buckets.pretax_total + buckets.roth_total + taxable, 2)
        balance_derived = True
    else:
        current_balance = data["current_balance"] or 0.0
        pretax_by[names[0]] = current_balance
        taxable = 0.0
        balance_derived = False

    household = {f: data[f] for f in _HOUSEHOLD_FIELDS}
    household["ltc_enabled"] = bool(household["ltc_enabled"])
    household["senior_bonus_deduction_enabled"] = bool(household["senior_bonus_deduction_enabled"])
    household["bond_tent_enabled"] = bool(household["bond_tent_enabled"])
    household["bond_tent_state_tax_exempt"] = _bond_tent_is_state_tax_exempt(
        household["bond_tent_sleeve_type"], bool(household["bond_tent_state_tax_exempt"])
    )
    rental_summary = _compute_retirement_rental_summary(conn)
    selected_source = (
        rental_summary.trailing_12m_actual
        if household.get("rental_income_source") == "trailing_12m_actual"
        else rental_summary.configured_run_rate
    )
    raw_include_rental = household.get("include_rental_income")
    include_rental_resolved = (
        bool(raw_include_rental)
        if raw_include_rental is not None
        else selected_source.annual_net_cash_flow_usd > 0
    )
    effective_rental_annual = (
        selected_source.annual_net_cash_flow_usd if include_rental_resolved else 0.0
    )
    effective_rental_monthly = (
        selected_source.monthly_net_cash_flow_usd if include_rental_resolved else 0.0
    )
    spending = household["retirement_spending_monthly"]
    # Each grant's unvested units are assumed to vest in full on its next
    # vest date (the statements list one date per award).
    rates = _fx_rate_map(conn)
    rsu_by_year: dict[int, float] = {}
    for g in conn.execute(
        """
        SELECT g.*, a.currency AS currency
        FROM equity_grants g
        JOIN accounts a ON a.id = g.account_id
        WHERE g.unvested_quantity > 0
        """
    ).fetchall():
        year = int((g["next_vest_date"] or str(this_year + 1))[:4])
        unvested_usd = _convert_usd(_grant_split_values(g)[1], g["currency"] or "USD", rates)
        rsu_by_year[year] = _cents(rsu_by_year.get(year, 0.0) + unvested_usd)
    rsu_vests = sorted(rsu_by_year.items())
    all_life_events = _load_life_events(conn)
    education_529_total = buckets.education_529_total
    projection_kwargs = dict(
        people=[{f: p[f] for f in _PERSON_FIELDS} for p in people],
        pretax_by_person=pretax_by,
        roth_by_person=roth_by,
        taxable_total=taxable,
        this_year=this_year,
        rsu_vests=rsu_vests,
        rental_income_annual=effective_rental_annual,
        life_events=[ev for ev in all_life_events if ev["enabled"]],
        education_529_total=education_529_total,
        **{
            f: v
            for f, v in household.items()
            if f
            not in (
                "return_volatility_pct",
                "bond_tent_bond_volatility_pct",
                "include_rental_income",
                "rental_income_source",
            )
        },
    )
    return {
        "this_year": this_year,
        "buckets": buckets,
        "pretax_by": pretax_by,
        "roth_by": roth_by,
        "taxable": taxable,
        "current_balance": current_balance,
        "balance_derived": balance_derived,
        "household": household,
        "spending": spending,
        "rsu_vests": rsu_vests,
        "life_events": all_life_events,
        "education_529_total": education_529_total,
        "projection_kwargs": projection_kwargs,
        "rental_summary": rental_summary,
        "include_rental_resolved": include_rental_resolved,
        "effective_rental_annual": effective_rental_annual,
        "effective_rental_monthly": effective_rental_monthly,
    }


def _build_retirement_out(
    data: dict, people: list[dict], conn: sqlite3.Connection, comparisons: bool = True
) -> RetirementAssumptionsOut:
    """Map account balances onto people, run the household projection (and
    Monte Carlo when a spending goal is set), and assemble the response.
    With zero retirement/investment accounts, the manual current_balance is
    used as the first person's pretax money (conservative). With Roth
    conversions on, the same plan is also run without them for comparison,
    and with a spending goal, with the other spending pattern; `comparisons`
    False skips both runs (Home needs only the plan itself)."""
    inputs = _prepare_retirement_projection_inputs(data, people, conn)
    this_year = inputs["this_year"]
    buckets = inputs["buckets"]
    pretax_by = inputs["pretax_by"]
    roth_by = inputs["roth_by"]
    current_balance = inputs["current_balance"]
    balance_derived = inputs["balance_derived"]
    household = inputs["household"]
    spending = inputs["spending"]
    rsu_vests = inputs["rsu_vests"]
    projection_kwargs = inputs["projection_kwargs"]

    def run(kwargs: dict) -> tuple[list[dict], dict, Optional[dict]]:
        rows = compute_projection(**kwargs)
        summary = summarize_projection(
            rows,
            spending is not None,
            household["inflation_pct"],
            household["capital_gains_tax_rate_pct"],
            household["heir_tax_rate_pct"],
        )
        if spending is not None:
            annual_means, annual_volatilities = _mc_schedule_for_kwargs(
                kwargs,
                len(rows) - 1,
                household["annual_return_pct"],
                household["return_volatility_pct"],
                household["bond_tent_bond_volatility_pct"],
            )
            mc = run_monte_carlo(
                kwargs,
                years=len(rows) - 1,
                mean_return_pct=household["annual_return_pct"],
                volatility_pct=household["return_volatility_pct"],
                annual_means=annual_means,
                annual_volatilities=annual_volatilities,
            )
        else:
            mc = None
        return rows, summary, mc

    projection, summary, monte_carlo = run(projection_kwargs)
    without, without_success = None, None
    if comparisons and household["roth_conversion_strategy"] != "none":
        _, without, without_mc = run({**projection_kwargs, "roth_conversion_strategy": "none"})
        without_success = without_mc["success_pct"] if without_mc else None
    bond_tent_comparison = None
    if comparisons and household["bond_tent_enabled"]:
        _, without_bt_summary, without_bt_mc = run(
            {**projection_kwargs, "bond_tent_enabled": False}
        )
        sleeve_type = household["bond_tent_sleeve_type"]
        state_tax_exempt = household["bond_tent_state_tax_exempt"]
        inflation_linked = sleeve_type == "tips_ladder"
        eff_bond_ret = (
            (household["inflation_pct"] + household["bond_tent_tips_real_yield_pct"])
            if inflation_linked
            else household["bond_tent_bond_return_pct"]
        )
        peak_year = bond_tent_peak_year(projection_kwargs["people"])
        ramp_start_year = peak_year - household["bond_tent_years_before"]
        ramp_end_year = peak_year + household["bond_tent_years_after"]
        peak_w = household["bond_tent_peak_shift_pct"] / 100.0
        peak_expected_return_pct = round(
            (1.0 - peak_w) * household["annual_return_pct"] + peak_w * eff_bond_ret, 2
        )
        peak_volatility_pct = (
            0.0
            if household["return_volatility_pct"] == 0.0
            else round(
                math.hypot(
                    (1.0 - peak_w) * household["return_volatility_pct"],
                    peak_w * household["bond_tent_bond_volatility_pct"],
                ),
                2,
            )
        )
        has_mc = monte_carlo is not None and without_bt_mc is not None
        with_success = monte_carlo["success_pct"] if has_mc else None
        without_bt_success = without_bt_mc["success_pct"] if has_mc else None
        with_p10 = monte_carlo["bands_real"][-1]["p10"] if has_mc else None
        without_bt_p10 = without_bt_mc["bands_real"][-1]["p10"] if has_mc else None
        with_p50 = monte_carlo["bands_real"][-1]["p50"] if has_mc else None
        without_bt_p50 = without_bt_mc["bands_real"][-1]["p50"] if has_mc else None
        bond_tent_comparison = BondTentComparisonOut(
            sleeve_type=sleeve_type,
            state_tax_exempt=state_tax_exempt,
            inflation_linked=inflation_linked,
            effective_bond_return_pct=round(eff_bond_ret, 2),
            peak_year=peak_year,
            ramp_start_year=ramp_start_year,
            ramp_end_year=ramp_end_year,
            peak_expected_return_pct=peak_expected_return_pct,
            peak_volatility_pct=peak_volatility_pct,
            lifetime_state_tax_saved_real=summary["lifetime_bond_interest_state_tax_saved_real"],
            without_bond_tent_summary=without_bt_summary,
            without_bond_tent_success_pct=without_bt_success,
            without_bond_tent_p10_end_real=without_bt_p10,
            without_bond_tent_p50_end_real=without_bt_p50,
            with_bond_tent_success_pct=with_success,
            with_bond_tent_p10_end_real=with_p10,
            with_bond_tent_p50_end_real=with_p50,
            mc_success_delta_pct=round(with_success - without_bt_success, 1) if has_mc else None,
            p10_end_delta_real=round(with_p10 - without_bt_p10, 2) if has_mc else None,
            p50_end_delta_real=round(with_p50 - without_bt_p50, 2) if has_mc else None,
            ending_balance_delta_real=round(
                summary["balance_at_plan_end_real"]
                - without_bt_summary["balance_at_plan_end_real"],
                2,
            ),
            after_tax_wealth_delta_real=round(
                summary["after_tax_wealth_at_plan_end_real"]
                - without_bt_summary["after_tax_wealth_at_plan_end_real"],
                2,
            ),
            lifetime_taxes_delta_real=round(
                summary["lifetime_taxes_real"] - without_bt_summary["lifetime_taxes_real"], 2
            ),
        )
    other_pattern = None
    if comparisons and spending is not None:
        pattern = "constant" if household["spending_pattern"] == "smile" else "smile"
        _, pattern_summary, pattern_mc = run({**projection_kwargs, "spending_pattern": pattern})
        other_pattern = {
            "spending_pattern": pattern,
            "summary": pattern_summary,
            "success_pct": pattern_mc["success_pct"],
        }

    people_out = []
    for p in people:
        current_age = this_year - p["birth_year"]
        rmd_age = rmd_age_for(p["birth_year"])
        people_out.append(
            RetirementPersonOut(
                **{f: p[f] for f in _PERSON_FIELDS},
                current_age=current_age,
                rmd_age=rmd_age,
                years_until_rmd=rmd_age - current_age,
                needs_review=not p["reviewed"],
                pretax_total=round(pretax_by[p["name"]], 2),
                roth_total=round(roth_by[p["name"]], 2),
            )
        )

    household_out = {
        **household,
        "include_rental_income": inputs["include_rental_resolved"],
    }
    return RetirementAssumptionsOut(
        id=data["id"],
        updated_at=data["updated_at"],
        current_balance=current_balance,
        balance_derived=balance_derived,
        **household_out,
        effective_rental_income_annual_usd=inputs["effective_rental_annual"],
        effective_rental_income_monthly_usd=inputs["effective_rental_monthly"],
        rental_income_summary=inputs["rental_summary"],
        pretax_total=buckets.pretax_total,
        roth_total=buckets.roth_total,
        taxable_investable_total=buckets.taxable_investable_total,
        education_529_total=inputs["education_529_total"],
        life_events=inputs["life_events"],
        people=people_out,
        summary=summary,
        projection=projection,
        monte_carlo=monte_carlo,
        without_conversions=without,
        without_conversions_success_pct=without_success,
        bond_tent_comparison=bond_tent_comparison,
        other_spending_pattern=other_pattern,
        rsu_vests=[{"year": y, "value": round(v, 2)} for y, v in rsu_vests],
    )


def _saved_retirement(
    conn: sqlite3.Connection, comparisons: bool = True
) -> Optional[RetirementAssumptionsOut]:
    row = conn.execute("SELECT * FROM retirement_assumptions ORDER BY id DESC LIMIT 1").fetchone()
    people = _load_people(conn)
    if row is None or not people:
        return None
    return _build_retirement_out(row_to_dict(row), people, conn, comparisons)


@app.get("/api/retirement", response_model=Optional[RetirementAssumptionsOut])
def get_retirement(conn: sqlite3.Connection = Depends(get_db)):
    return _saved_retirement(conn)


@app.get("/api/retirement/life-events", response_model=list[RetirementLifeEventOut])
def list_retirement_life_events(conn: sqlite3.Connection = Depends(get_db)):
    return _load_life_events(conn)


@app.post("/api/retirement/life-events", response_model=RetirementLifeEventOut)
def create_retirement_life_event(
    payload: RetirementLifeEventIn, conn: sqlite3.Connection = Depends(get_db)
):
    validated = _validate_life_event(payload.model_dump())
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur = conn.execute(
        """
        INSERT INTO retirement_life_events (
            name, preset, direction, amount, start_year, end_year,
            inflation_adjusted, tax_mode, tax_rate_override_pct,
            use_529_first, enabled, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            validated["name"],
            validated["preset"],
            validated["direction"],
            validated["amount"],
            validated["start_year"],
            validated["end_year"],
            1 if validated["inflation_adjusted"] else 0,
            validated["tax_mode"],
            validated["tax_rate_override_pct"],
            1 if validated["use_529_first"] else 0,
            1 if validated["enabled"] else 0,
            validated["notes"],
            now_utc,
            now_utc,
        ),
    )
    row = conn.execute(
        "SELECT * FROM retirement_life_events WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return _row_to_life_event(row)


@app.patch("/api/retirement/life-events/{event_id}", response_model=RetirementLifeEventOut)
def update_retirement_life_event(
    event_id: int,
    payload: RetirementLifeEventPatch,
    conn: sqlite3.Connection = Depends(get_db),
):
    existing = conn.execute(
        "SELECT * FROM retirement_life_events WHERE id = ?", (event_id,)
    ).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Life event not found.")
    merged = _row_to_life_event(existing)
    fields_set = payload.model_fields_set
    non_nullable = {
        "name",
        "direction",
        "amount",
        "start_year",
        "inflation_adjusted",
        "tax_mode",
        "use_529_first",
        "enabled",
    }
    for field in fields_set:
        val = getattr(payload, field)
        if field in non_nullable and val is None:
            raise HTTPException(status_code=422, detail=f"{field} cannot be null.")
        merged[field] = val
    if "end_year" in fields_set and merged["end_year"] is None:
        merged["end_year"] = merged["start_year"]
    if merged["direction"] == "outflow":
        if "tax_mode" not in fields_set:
            merged["tax_mode"] = "tax_free"
        if "tax_rate_override_pct" not in fields_set:
            merged["tax_rate_override_pct"] = None
    else:
        if "use_529_first" not in fields_set:
            merged["use_529_first"] = False
        if merged["tax_mode"] == "tax_free" and "tax_rate_override_pct" not in fields_set:
            merged["tax_rate_override_pct"] = None
    validated = _validate_life_event(merged)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        """
        UPDATE retirement_life_events
        SET name = ?, preset = ?, direction = ?, amount = ?, start_year = ?, end_year = ?,
            inflation_adjusted = ?, tax_mode = ?, tax_rate_override_pct = ?,
            use_529_first = ?, enabled = ?, notes = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            validated["name"],
            validated["preset"],
            validated["direction"],
            validated["amount"],
            validated["start_year"],
            validated["end_year"],
            1 if validated["inflation_adjusted"] else 0,
            validated["tax_mode"],
            validated["tax_rate_override_pct"],
            1 if validated["use_529_first"] else 0,
            1 if validated["enabled"] else 0,
            validated["notes"],
            now_utc,
            event_id,
        ),
    )
    row = conn.execute("SELECT * FROM retirement_life_events WHERE id = ?", (event_id,)).fetchone()
    return _row_to_life_event(row)


@app.delete("/api/retirement/life-events/{event_id}")
def delete_retirement_life_event(event_id: int, conn: sqlite3.Connection = Depends(get_db)):
    cur = conn.execute("DELETE FROM retirement_life_events WHERE id = ?", (event_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Life event not found.")
    return {"deleted": True, "id": event_id}


def _to_stress_trajectory(rows: list[dict]) -> list[StressTestTrajectoryPoint]:
    return [
        StressTestTrajectoryPoint(
            year=r["year"],
            ages=r["ages"],
            balance_real=r["balance_real"],
            balance=r["balance"],
            shortfall=r["shortfall"],
            guardrail_triggered=any(f.startswith("Guardrail") for f in r["flags"]),
        )
        for r in rows
    ]


@app.get("/api/retirement/stress-tests", response_model=Optional[RetirementStressTestsOut])
def get_retirement_stress_tests(conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM retirement_assumptions ORDER BY id DESC LIMIT 1").fetchone()
    people = _load_people(conn)
    if row is None or not people:
        return None

    inputs = _prepare_retirement_projection_inputs(row_to_dict(row), people, conn)
    household = inputs["household"]
    spending = inputs["spending"]
    projection_kwargs = inputs["projection_kwargs"]

    base_rows = compute_projection(**projection_kwargs)
    base_summary = summarize_projection(
        base_rows,
        spending is not None,
        household["inflation_pct"],
        household["capital_gains_tax_rate_pct"],
        household["heir_tax_rate_pct"],
    )
    first_dd = next((i for i, r in enumerate(base_rows) if r["phase"] == "drawdown"), None)
    base_years = len(base_rows) - 1
    people_names = [p["name"] for p in people]
    ltc_in_base_plan = bool(household["ltc_enabled"])
    ltc_cost_tested = (
        household["ltc_annual_cost"]
        if household["ltc_annual_cost"] > 0
        else DEFAULT_LTC_ANNUAL_COST
    )
    ltc_dur_tested = household["ltc_duration_years"]

    if spending is None:
        return RetirementStressTestsOut(
            drawdown_configured=False,
            guardrail_configured=household["guardrail_cut_pct"] > 0,
            guardrail_cut_pct=household["guardrail_cut_pct"],
            guardrail_trigger_pct=household["guardrail_trigger_pct"],
            inflation_pct=household["inflation_pct"],
            annual_return_pct=household["annual_return_pct"],
            people_names=people_names,
            base=StressTestBaseOut(
                ending_balance_real=base_summary["balance_at_plan_end_real"],
                ending_balance=base_summary["balance_at_plan_end"],
                plan_end_year=base_summary["plan_end_year"],
                first_drawdown_year=base_rows[first_dd]["year"] if first_dd is not None else None,
                depletion_year=base_summary["depletion_year"],
                depletion_ages=base_summary["depletion_ages"],
                guardrail_years=base_summary["guardrail_years"],
                mc_success_pct=None,
                mc_runs=None,
                trajectory=_to_stress_trajectory(base_rows),
            ),
            scenarios=[],
            ltc_in_base_plan=ltc_in_base_plan,
            ltc_annual_cost_tested=ltc_cost_tested,
            ltc_duration_years_tested=ltc_dur_tested,
            ltc_scenario=None,
        )

    mean_ret = household["annual_return_pct"]
    vol = household["return_volatility_pct"]
    bond_vol = household["bond_tent_bond_volatility_pct"]
    base_means, base_vols = _mc_schedule_for_kwargs(
        projection_kwargs, base_years, mean_ret, vol, bond_vol
    )
    base_mc = run_monte_carlo(
        projection_kwargs,
        years=base_years,
        mean_return_pct=mean_ret,
        volatility_pct=vol,
        annual_means=base_means,
        annual_volatilities=base_vols,
    )
    ret_idx = first_dd - 1 if first_dd is not None else None

    def build_scenario(
        scen_id: str,
        name: str,
        description: str,
        scen_kwargs: dict,
        annual_returns: Optional[list[float]] = None,
        return_overrides: Optional[tuple[tuple[int, float], ...]] = None,
        mc_base_years: Optional[int] = None,
        annual_inflations: Optional[list[float]] = None,
    ) -> StressTestScenarioOut:
        det_kwargs = dict(scen_kwargs)
        if annual_returns is not None:
            det_kwargs["annual_returns"] = annual_returns
        scen_rows = compute_projection(**det_kwargs)
        scen_years = len(scen_rows) - 1
        scen_summary = summarize_projection(
            scen_rows,
            True,
            household["inflation_pct"],
            household["capital_gains_tax_rate_pct"],
            household["heir_tax_rate_pct"],
            annual_inflations=annual_inflations,
        )
        scen_means, scen_vols = _mc_schedule_for_kwargs(
            scen_kwargs, scen_years, mean_ret, vol, bond_vol
        )
        scen_mc = run_monte_carlo(
            scen_kwargs,
            years=scen_years,
            mean_return_pct=mean_ret,
            volatility_pct=vol,
            return_overrides=return_overrides,
            base_years=mc_base_years,
            annual_means=scen_means,
            annual_volatilities=scen_vols,
        )
        return StressTestScenarioOut(
            id=scen_id,
            name=name,
            description=description,
            status="shortfall" if scen_summary["depletion_year"] is not None else "funded",
            plan_end_year=scen_summary["plan_end_year"],
            depletion_year=scen_summary["depletion_year"],
            depletion_ages=scen_summary["depletion_ages"],
            ending_balance_real=scen_summary["balance_at_plan_end_real"],
            ending_balance=scen_summary["balance_at_plan_end"],
            ending_balance_delta_real=round(
                scen_summary["balance_at_plan_end_real"] - base_summary["balance_at_plan_end_real"],
                2,
            ),
            guardrail_years=scen_summary["guardrail_years"],
            mc_success_pct=scen_mc["success_pct"],
            mc_success_delta_pct=round(scen_mc["success_pct"] - base_mc["success_pct"], 1),
            trajectory=_to_stress_trajectory(scen_rows),
        )

    scenarios: list[StressTestScenarioOut] = []

    # 1. Year-1 Retirement Crash
    crash_overrides: Optional[tuple[tuple[int, float], ...]] = None
    crash_returns: Optional[list[float]] = None
    if ret_idx is not None and 0 <= ret_idx < base_years:
        crash_overrides = ((ret_idx, -35.0),)
        crash_returns = list(base_means) if base_means is not None else [mean_ret] * base_years
        crash_returns[ret_idx] = -35.0
    scenarios.append(
        build_scenario(
            "year1_crash",
            "Year-1 Retirement Crash",
            "-35% return in the first year of retirement, then normal returns.",
            projection_kwargs,
            annual_returns=crash_returns,
            return_overrides=crash_overrides,
        )
    )

    # 2. Lost Decade
    decade_overrides: Optional[tuple[tuple[int, float], ...]] = None
    decade_returns: Optional[list[float]] = None
    if ret_idx is not None and 0 <= ret_idx < base_years:
        window = range(ret_idx, min(ret_idx + 10, base_years))
        decade_overrides = tuple((idx, 2.0) for idx in window)
        decade_returns = list(base_means) if base_means is not None else [mean_ret] * base_years
        for idx in window:
            decade_returns[idx] = 2.0
    scenarios.append(
        build_scenario(
            "lost_decade",
            "Lost Decade",
            "2% nominal annual returns for the first 10 years of retirement.",
            projection_kwargs,
            annual_returns=decade_returns,
            return_overrides=decade_overrides,
        )
    )

    # 3. High Inflation
    infl_kwargs = dict(projection_kwargs)
    infls: Optional[list[float]] = None
    if ret_idx is not None and 0 <= ret_idx < base_years:
        infls = [household["inflation_pct"]] * base_years
        for idx in range(ret_idx, min(ret_idx + 10, base_years)):
            infls[idx] = 5.5
        infl_kwargs["annual_inflations"] = infls
    scenarios.append(
        build_scenario(
            "high_inflation",
            "High Inflation",
            "5.5% annual inflation for the first 10 years of retirement, then baseline.",
            infl_kwargs,
            annual_inflations=infls,
        )
    )

    # 4. Social Security Cut
    ss_kwargs = {**projection_kwargs, "ss_cut_pct": 23.0, "ss_cut_start_year": 2034}
    scenarios.append(
        build_scenario(
            "ss_cut",
            "Social Security Cut",
            "-23% reduction to Social Security benefits starting in 2034.",
            ss_kwargs,
        )
    )

    # 5. Longevity Shock
    extended_people = [
        {**p, "life_expectancy": p["life_expectancy"] + 5} for p in projection_kwargs["people"]
    ]
    longevity_kwargs = {**projection_kwargs, "people": extended_people}
    scenarios.append(
        build_scenario(
            "longevity_shock",
            "Longevity Shock",
            "+5 years added to every person's life expectancy.",
            longevity_kwargs,
            mc_base_years=base_years,
        )
    )

    ltc_kwargs = {
        **projection_kwargs,
        "ltc_enabled": True,
        "ltc_annual_cost": ltc_cost_tested,
        "ltc_duration_years": ltc_dur_tested,
    }
    unit = "year" if ltc_dur_tested == 1 else "years"
    ltc_desc = (
        f"${round(ltc_cost_tested):,}/yr per person for the final {ltc_dur_tested} {unit} "
        f"of each spouse's plan (inflating at {household['healthcare_inflation_pct']:g}%/yr)."
    )
    ltc_scenario = build_scenario("ltc_shock", "Long-Term Care Shock", ltc_desc, ltc_kwargs)

    return RetirementStressTestsOut(
        drawdown_configured=True,
        guardrail_configured=household["guardrail_cut_pct"] > 0,
        guardrail_cut_pct=household["guardrail_cut_pct"],
        guardrail_trigger_pct=household["guardrail_trigger_pct"],
        inflation_pct=household["inflation_pct"],
        annual_return_pct=household["annual_return_pct"],
        people_names=people_names,
        base=StressTestBaseOut(
            ending_balance_real=base_summary["balance_at_plan_end_real"],
            ending_balance=base_summary["balance_at_plan_end"],
            plan_end_year=base_summary["plan_end_year"],
            first_drawdown_year=base_rows[first_dd]["year"] if first_dd is not None else None,
            depletion_year=base_summary["depletion_year"],
            depletion_ages=base_summary["depletion_ages"],
            guardrail_years=base_summary["guardrail_years"],
            mc_success_pct=base_mc["success_pct"],
            mc_runs=base_mc["runs"],
            trajectory=_to_stress_trajectory(base_rows),
        ),
        scenarios=scenarios,
        ltc_in_base_plan=ltc_in_base_plan,
        ltc_annual_cost_tested=ltc_cost_tested,
        ltc_duration_years_tested=ltc_dur_tested,
        ltc_scenario=ltc_scenario,
    )


SOLVER_ALLOWED_TARGETS = (70, 75, 80, 85, 90, 95)
SOLVER_SENSITIVITY_TIERS = (75, 80, 85, 90, 95)
SOLVER_SPENDING_STEP = 50
SOLVER_MAX_SPENDING_MONTHLY = 1_000_000
SOLVER_MAX_SPENDING_STEPS = SOLVER_MAX_SPENDING_MONTHLY // SOLVER_SPENDING_STEP
SOLVER_INDIVIDUAL_NOTE_MULTI = (
    "Individual ages hold the other person's planned retirement age fixed and assume "
    "the working spouse's salary covers household living expenses and employer health "
    "coverage until they also retire. Pre-Medicare health insurance remains active "
    "whenever a person retires before age 65, and all saved RSU vests stay intact."
)
SOLVER_INDIVIDUAL_NOTE_SINGLE = (
    "Pre-Medicare health insurance remains active whenever retiring before age 65, "
    "and all saved RSU vests stay intact."
)


def _unfreeze_projection_kwargs(frozen_kwargs: tuple) -> dict:
    kwargs: dict = {}
    for k, v in frozen_kwargs:
        if k == "people":
            kwargs[k] = [dict(person) for person in v]
        elif k in ("pretax_by_person", "roth_by_person"):
            kwargs[k] = dict(v)
        elif k == "rsu_vests" and v is not None:
            kwargs[k] = [tuple(item) for item in v]
        elif k == "life_events" and v is not None:
            kwargs[k] = [dict(ev) for ev in v]
        elif k == "annual_inflations" and v is not None:
            kwargs[k] = list(v)
        else:
            kwargs[k] = v
    return kwargs


def _generate_solver_paths(
    years: int, mean_return_pct: float, volatility_pct: float
) -> list[list[float]]:
    if volatility_pct == 0.0:
        return [[mean_return_pct] * years]
    rng = random.Random(MONTE_CARLO_SEED)
    return [
        [rng.gauss(mean_return_pct, volatility_pct) for _ in range(years)]
        for _ in range(MONTE_CARLO_RUNS)
    ]


def _eval_solver_success_pct(
    candidate_kwargs: dict, paths: list[list[float]], min_legacy_real: float
) -> float:
    mc_runs = len(paths)
    successes = 0
    for returns in paths:
        mc_rows = compute_projection(
            **candidate_kwargs, annual_returns=returns, mc_only=True, mc_outcome_only=True
        )
        if not mc_rows[-1][2] and mc_rows[-1][1] >= min_legacy_real:
            successes += 1
    return round(100.0 * successes / mc_runs, 1)


def _needed_successes(mc_runs: int, target_success_pct: int) -> int:
    needed = max(0, min(mc_runs, math.ceil(mc_runs * (target_success_pct - 0.05) / 100.0)))
    while needed > 0 and round(100.0 * (needed - 1) / mc_runs, 1) >= target_success_pct:
        needed -= 1
    while needed <= mc_runs and round(100.0 * needed / mc_runs, 1) < target_success_pct:
        needed += 1
    return needed


def _eval_solver_meets_target(
    candidate_kwargs: dict,
    paths: list[list[float]],
    min_legacy_real: float,
    target_success_pct: int,
) -> bool:
    mc_runs = len(paths)
    needed = _needed_successes(mc_runs, target_success_pct)
    max_failures = mc_runs - needed
    successes = 0
    failures = 0
    for returns in paths:
        mc_rows = compute_projection(
            **candidate_kwargs, annual_returns=returns, mc_only=True, mc_outcome_only=True
        )
        if not mc_rows[-1][2] and mc_rows[-1][1] >= min_legacy_real:
            successes += 1
            if successes >= needed:
                return True
        else:
            failures += 1
            if failures > max_failures:
                return False
    return successes >= needed


def _has_drawdown_years(people: list[dict], this_year: int, years: int) -> bool:
    cur_age = [this_year - p["birth_year"] for p in people]
    for i in range(1, years + 1):
        ages = [a + i for a in cur_age]
        survivors = [k for k in range(len(people)) if ages[k] <= people[k]["life_expectancy"]]
        if survivors and all(ages[k] > people[k]["retirement_age"] for k in survivors):
            return True
    return False


def _solve_spending_tier(
    eval_step,
    known: dict[int, float],
    tier: int,
    initial_probe: int,
) -> tuple[str, Optional[float], Optional[float], float]:
    if 0 not in known:
        known[0] = eval_step(0)
    if known[0] < tier:
        return "unreachable", None, None, known[0]

    lo = 0
    hi: Optional[int] = None
    for s, pct in known.items():
        if pct >= tier:
            if s > lo:
                lo = s
        elif hi is None or s - 1 < hi:
            hi = s - 1

    if hi is None:
        probe = min(max(lo * 2, initial_probe, 20), SOLVER_MAX_SPENDING_STEPS)
        if probe <= lo:
            hi = SOLVER_MAX_SPENDING_STEPS
        while hi is None:
            pct = known[probe] if probe in known else eval_step(probe)
            known[probe] = pct
            if pct >= tier:
                lo = probe
                if probe >= SOLVER_MAX_SPENDING_STEPS:
                    hi = SOLVER_MAX_SPENDING_STEPS
                else:
                    probe = min(probe * 2, SOLVER_MAX_SPENDING_STEPS)
            else:
                hi = probe - 1

    while lo < hi:
        mid = (lo + hi + 1) // 2
        pct = known[mid] if mid in known else eval_step(mid)
        known[mid] = pct
        if pct >= tier:
            lo = mid
        else:
            hi = mid - 1

    monthly = float(lo * SOLVER_SPENDING_STEP)
    return "ok", monthly, float(monthly * 12), known[lo]


@lru_cache(maxsize=64)
def _solve_spending_curve_cached(
    frozen_kwargs: tuple,
    years: int,
    mean_return_pct: float,
    volatility_pct: float,
    min_legacy_real: float,
    include_70: bool,
    bond_volatility_pct: float = DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT,
) -> dict[int, tuple[str, Optional[float], Optional[float], float]]:
    base_kwargs = _unfreeze_projection_kwargs(frozen_kwargs)
    mus, sigs = _mc_schedule_for_kwargs(
        base_kwargs, years, mean_return_pct, volatility_pct, bond_volatility_pct
    )
    if mus is not None and sigs is not None:
        if volatility_pct == 0.0:
            paths = [list(mus)]
        else:
            rng = random.Random(MONTE_CARLO_SEED)
            paths = [
                [rng.gauss(mus[j], sigs[j]) for j in range(years)] for _ in range(MONTE_CARLO_RUNS)
            ]
    else:
        paths = _generate_solver_paths(years, mean_return_pct, volatility_pct)
    known: dict[int, float] = {}
    current_spending = base_kwargs.get("retirement_spending_monthly")
    initial_probe = int(current_spending // SOLVER_SPENDING_STEP) if current_spending else 20

    def eval_step(step: int) -> float:
        cand = {
            **base_kwargs,
            "people": [dict(p) for p in base_kwargs["people"]],
            "retirement_spending_monthly": float(step * SOLVER_SPENDING_STEP),
        }
        return _eval_solver_success_pct(cand, paths, min_legacy_real)

    solve_order = (85, 75, 95, 80, 90, 70) if include_70 else (85, 75, 95, 80, 90)
    results: dict[int, tuple[str, Optional[float], Optional[float], float]] = {}
    for tier in solve_order:
        results[tier] = _solve_spending_tier(eval_step, known, tier, initial_probe)
    return results


@lru_cache(maxsize=64)
def _solve_earliest_and_current_cached(
    frozen_kwargs: tuple,
    years: int,
    mean_return_pct: float,
    volatility_pct: float,
    min_legacy_real: float,
    target_success_pct: int,
    bond_volatility_pct: float = DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT,
) -> tuple[
    Optional[float],
    Optional[float],
    list[tuple[str, Optional[int], Optional[int], Optional[int], Optional[float]]],
    Optional[
        tuple[
            str, Optional[int], Optional[int], Optional[float], list[tuple[str, int, int, int, int]]
        ]
    ],
]:
    base_kwargs = _unfreeze_projection_kwargs(frozen_kwargs)
    people = base_kwargs["people"]
    this_year = base_kwargs["this_year"]
    spending = base_kwargs.get("retirement_spending_monthly")
    bond_tent_on = bool(base_kwargs.get("bond_tent_enabled"))
    if bond_tent_on:
        if volatility_pct > 0.0:
            rng = random.Random(MONTE_CARLO_SEED)
            z_paths: Optional[list[list[float]]] = [
                [rng.gauss(0.0, 1.0) for _ in range(years)] for _ in range(MONTE_CARLO_RUNS)
            ]
        else:
            z_paths = None

        def paths_for(cand_kwargs: dict) -> list[list[float]]:
            mus, sigs = _mc_schedule_for_kwargs(
                cand_kwargs, years, mean_return_pct, volatility_pct, bond_volatility_pct
            )
            assert mus is not None and sigs is not None
            if z_paths is None:
                return [list(mus)]
            return [[mus[j] + sigs[j] * z for j, z in enumerate(zp)] for zp in z_paths]

    else:
        fixed_paths = _generate_solver_paths(years, mean_return_pct, volatility_pct)

        def paths_for(_cand_kwargs: dict) -> list[list[float]]:
            return fixed_paths

    if spending is None:
        indiv_none = [("no_spending_goal", None, None, None, None) for _ in people]
        joint_none = ("no_spending_goal", None, None, None, []) if len(people) >= 2 else None
        return None, None, indiv_none, joint_none

    base_paths = paths_for(base_kwargs)
    base_success_pct = _eval_solver_success_pct(base_kwargs, base_paths, 0.0)
    current_success_pct = (
        base_success_pct
        if min_legacy_real == 0.0
        else _eval_solver_success_pct(base_kwargs, base_paths, min_legacy_real)
    )

    # Individual earliest retirement ages
    indiv_results: list[
        tuple[str, Optional[int], Optional[int], Optional[int], Optional[float]]
    ] = []
    for idx, person in enumerate(people):
        cur_age = this_year - person["birth_year"]
        planned_age = person["retirement_age"]
        max_age = person["life_expectancy"] - 1
        if cur_age > max_age:
            indiv_results.append(("unreachable", None, None, None, None))
            continue

        def make_indiv_kwargs(age: int, _idx: int = idx) -> dict:
            cand_people = [dict(p) for p in people]
            cand_people[_idx]["retirement_age"] = age
            return {**base_kwargs, "people": cand_people}

        hi_kwargs = make_indiv_kwargs(max_age)
        hi_pct = _eval_solver_success_pct(hi_kwargs, paths_for(hi_kwargs), min_legacy_real)
        if hi_pct < target_success_pct:
            indiv_results.append(("unreachable", None, None, None, hi_pct))
            continue

        lo, hi = cur_age, max_age
        while lo < hi:
            mid = (lo + hi) // 2
            mid_kwargs = make_indiv_kwargs(mid)
            if _eval_solver_meets_target(
                mid_kwargs, paths_for(mid_kwargs), min_legacy_real, target_success_pct
            ):
                hi = mid
            else:
                lo = mid + 1

        if lo == max_age:
            achieved = hi_pct
        else:
            lo_kwargs = make_indiv_kwargs(lo)
            achieved = _eval_solver_success_pct(lo_kwargs, paths_for(lo_kwargs), min_legacy_real)
        indiv_results.append(("ok", lo, person["birth_year"] + lo, lo - planned_age, achieved))

    # Joint / Retire together
    joint_result: Optional[
        tuple[
            str, Optional[int], Optional[int], Optional[float], list[tuple[str, int, int, int, int]]
        ]
    ] = None
    if len(people) >= 2:
        cur_ages = [this_year - p["birth_year"] for p in people]
        current_hh_ret_year = max(p["birth_year"] + p["retirement_age"] for p in people)
        max_k = min(p["life_expectancy"] - 1 - cur_ages[j] for j, p in enumerate(people))
        if max_k < 0:
            joint_result = ("unreachable", None, None, None, [])
        else:

            def make_joint_kwargs(k: int) -> dict:
                cand_people = [dict(p) for p in people]
                for j in range(len(cand_people)):
                    cand_people[j]["retirement_age"] = cur_ages[j] + k
                return {**base_kwargs, "people": cand_people}

            hi_jkwargs = make_joint_kwargs(max_k)
            hi_pct = _eval_solver_success_pct(hi_jkwargs, paths_for(hi_jkwargs), min_legacy_real)
            if hi_pct < target_success_pct:
                joint_result = ("unreachable", None, None, hi_pct, [])
            else:
                lo, hi = 0, max_k
                while lo < hi:
                    mid = (lo + hi) // 2
                    mid_jkwargs = make_joint_kwargs(mid)
                    if _eval_solver_meets_target(
                        mid_jkwargs, paths_for(mid_jkwargs), min_legacy_real, target_success_pct
                    ):
                        hi = mid
                    else:
                        lo = mid + 1
                if lo == max_k:
                    achieved = hi_pct
                else:
                    lo_jkwargs = make_joint_kwargs(lo)
                    achieved = _eval_solver_success_pct(
                        lo_jkwargs, paths_for(lo_jkwargs), min_legacy_real
                    )
                earliest_year = this_year + lo
                joint_people = [
                    (
                        p["name"],
                        cur_ages[j],
                        p["retirement_age"],
                        cur_ages[j] + lo,
                        (cur_ages[j] + lo) - p["retirement_age"],
                    )
                    for j, p in enumerate(people)
                ]
                joint_result = (
                    "ok",
                    earliest_year,
                    earliest_year - current_hh_ret_year,
                    achieved,
                    joint_people,
                )

    return base_success_pct, current_success_pct, indiv_results, joint_result


@app.get("/api/retirement/solver", response_model=Optional[RetirementSolverOut])
def get_retirement_solver(
    target_success_pct: int = 85,
    min_legacy_real: float = 0.0,
    conn: sqlite3.Connection = Depends(get_db),
):
    if target_success_pct not in SOLVER_ALLOWED_TARGETS:
        raise HTTPException(
            status_code=400,
            detail=f"target_success_pct must be one of {list(SOLVER_ALLOWED_TARGETS)}",
        )
    if not math.isfinite(min_legacy_real) or min_legacy_real < 0.0:
        raise HTTPException(
            status_code=400,
            detail="min_legacy_real must be a finite number >= 0",
        )

    row = conn.execute("SELECT * FROM retirement_assumptions ORDER BY id DESC LIMIT 1").fetchone()
    people = _load_people(conn)
    if row is None or not people:
        return None

    inputs = _prepare_retirement_projection_inputs(row_to_dict(row), people, conn)
    household = inputs["household"]
    spending = inputs["spending"]
    this_year = inputs["this_year"]
    projection_kwargs = inputs["projection_kwargs"]
    mean_return_pct = household["annual_return_pct"]
    volatility_pct = household["return_volatility_pct"]
    mc_runs = 1 if volatility_pct == 0.0 else MONTE_CARLO_RUNS

    base_rows = compute_projection(**projection_kwargs)
    years = len(base_rows) - 1
    has_drawdown_years = _has_drawdown_years(people, this_year, years)
    frozen_kwargs = _freeze_projection_value(projection_kwargs)

    # Current plan evaluations + earliest retirement
    base_success_pct, current_success_pct, indiv_raw, joint_raw = (
        _solve_earliest_and_current_cached(
            frozen_kwargs,
            years,
            mean_return_pct,
            volatility_pct,
            float(min_legacy_real),
            target_success_pct,
            bond_volatility_pct=household["bond_tent_bond_volatility_pct"],
        )
    )

    # Max safe spending & sensitivity curve
    if not has_drawdown_years:
        safe_spending = SolverSafeSpendingOut(
            target_success_pct=target_success_pct,
            status="no_drawdown_years",
        )
        sensitivity_curve = [
            SolverSensitivityPointOut(
                target_success_pct=tier,
                status="no_drawdown_years",
                is_selected_target=(tier == target_success_pct),
            )
            for tier in SOLVER_SENSITIVITY_TIERS
        ]
    else:
        tier_map = _solve_spending_curve_cached(
            frozen_kwargs,
            years,
            mean_return_pct,
            volatility_pct,
            float(min_legacy_real),
            include_70=(target_success_pct == 70),
            bond_volatility_pct=household["bond_tent_bond_volatility_pct"],
        )

        def _delta(monthly: Optional[float]) -> Optional[float]:
            if monthly is None or spending is None:
                return None
            return round(monthly - spending, 2)

        s_status, s_monthly, s_annual, s_achieved = tier_map[target_success_pct]
        safe_spending = SolverSafeSpendingOut(
            target_success_pct=target_success_pct,
            status=s_status,
            monthly_amount=s_monthly,
            annual_amount=s_annual,
            achieved_success_pct=s_achieved,
            delta_vs_current=_delta(s_monthly),
        )
        sensitivity_curve = []
        for tier in SOLVER_SENSITIVITY_TIERS:
            t_status, t_monthly, t_annual, t_achieved = tier_map[tier]
            sensitivity_curve.append(
                SolverSensitivityPointOut(
                    target_success_pct=tier,
                    status=t_status,
                    monthly_amount=t_monthly,
                    annual_amount=t_annual,
                    achieved_success_pct=t_achieved,
                    delta_vs_current=_delta(t_monthly),
                    is_selected_target=(tier == target_success_pct),
                )
            )

    current_hh_ret_year = max(p["birth_year"] + p["retirement_age"] for p in people)
    current_people_out = [
        SolverCurrentPersonOut(
            name=p["name"],
            current_age=this_year - p["birth_year"],
            planned_retirement_age=p["retirement_age"],
            planned_retirement_year=p["birth_year"] + p["retirement_age"],
            life_expectancy=p["life_expectancy"],
            pre_medicare_health_monthly=p["pre_medicare_health_monthly"],
        )
        for p in people
    ]
    individual_out = [
        SolverIndividualEarliestOut(
            name=p["name"],
            current_age=this_year - p["birth_year"],
            planned_age=p["retirement_age"],
            life_expectancy=p["life_expectancy"],
            status=raw[0],
            earliest_age=raw[1],
            earliest_year=raw[2],
            delta_years=raw[3],
            achieved_success_pct=raw[4],
        )
        for p, raw in zip(people, indiv_raw)
    ]
    joint_out: Optional[SolverJointEarliestOut] = None
    if joint_raw is not None:
        j_status, j_year, j_delta, j_achieved, j_people = joint_raw
        joint_out = SolverJointEarliestOut(
            status=j_status,
            earliest_year=j_year,
            current_household_retirement_year=current_hh_ret_year,
            delta_years=j_delta,
            achieved_success_pct=j_achieved,
            people=[
                SolverJointPersonOut(
                    name=jp[0],
                    current_age=jp[1],
                    planned_age=jp[2],
                    earliest_age=jp[3],
                    delta_years=jp[4],
                )
                for jp in j_people
            ],
        )

    return RetirementSolverOut(
        target_success_pct=target_success_pct,
        allowed_targets=list(SOLVER_ALLOWED_TARGETS),
        min_legacy_real=float(min_legacy_real),
        spending_step=SOLVER_SPENDING_STEP,
        mc_runs=mc_runs,
        drawdown_configured=(spending is not None),
        has_drawdown_years=has_drawdown_years,
        rsu_vests_preserved=True,
        pre_medicare_health_active=any(p["pre_medicare_health_monthly"] > 0 for p in people),
        current_plan=SolverCurrentPlanOut(
            retirement_spending_monthly=spending,
            success_pct=current_success_pct,
            base_success_pct=base_success_pct,
            ending_balance_real=base_rows[-1]["balance_real"],
            household_retirement_year=current_hh_ret_year,
            people=current_people_out,
        ),
        safe_spending=safe_spending,
        sensitivity_curve=sensitivity_curve,
        earliest_retirement=SolverEarliestRetirementOut(
            individual_note=(
                SOLVER_INDIVIDUAL_NOTE_MULTI if len(people) >= 2 else SOLVER_INDIVIDUAL_NOTE_SINGLE
            ),
            individual=individual_out,
            joint=joint_out,
        ),
    )


_RESERVED_SCENARIO_NAMES = {"optimistic", "average", "average (base plan)", "pessimistic"}
MAX_CUSTOM_SCENARIOS = 20
SSA_FRA67_FACTORS: dict[int, float] = {
    62: 0.70,
    63: 0.75,
    64: 0.80,
    65: 13 / 15,
    66: 14 / 15,
    67: 1.0,
    68: 1.08,
    69: 1.16,
    70: 1.24,
}


def _resolve_scenario_person(
    base_p: dict, ov: Optional[dict], *, clamp_retirement_age: bool
) -> tuple[dict, ScenarioPersonLeverOut]:
    if ov is None:
        ret_age = base_p["retirement_age"]
        ss_claim_age = base_p["ss_claim_age"]
        raw_benefit = None
    else:
        ret_age = ov["retirement_age"]
        ss_claim_age = ov.get("ss_claim_age")
        raw_benefit = ov.get("ss_monthly_benefit")
    if clamp_retirement_age:
        ret_age = min(ret_age, base_p["life_expectancy"])

    base_benefit = base_p["ss_monthly_benefit"]
    base_claim_age = base_p["ss_claim_age"]
    if raw_benefit is not None:
        eff_benefit = raw_benefit
        auto_scaled = False
    elif (
        ss_claim_age is None
        or base_benefit is None
        or base_benefit <= 0
        or base_claim_age is None
        or ss_claim_age == base_claim_age
    ):
        eff_benefit = base_benefit if ss_claim_age is not None else None
        auto_scaled = False
    else:
        eff_benefit = round(
            base_benefit * (SSA_FRA67_FACTORS[ss_claim_age] / SSA_FRA67_FACTORS[base_claim_age]),
            2,
        )
        auto_scaled = True

    proj_p = {
        **{f: base_p[f] for f in _PERSON_FIELDS},
        "retirement_age": ret_age,
        "ss_claim_age": ss_claim_age,
        "ss_monthly_benefit": eff_benefit,
    }
    lever_out = ScenarioPersonLeverOut(
        name=base_p["name"],
        retirement_age=ret_age,
        ss_claim_age=ss_claim_age,
        ss_monthly_benefit=raw_benefit,
        effective_ss_monthly_benefit=eff_benefit,
        ss_benefit_auto_scaled=auto_scaled,
    )
    return proj_p, lever_out


def _validate_scenario_name(
    conn: sqlite3.Connection, name: Optional[str], *, exclude_id: Optional[int] = None
) -> str:
    stripped = (name or "").strip()
    if not 1 <= len(stripped) <= 80:
        raise HTTPException(status_code=400, detail="Scenario name must be 1–80 characters.")
    if stripped.lower() in _RESERVED_SCENARIO_NAMES:
        raise HTTPException(
            status_code=400,
            detail=f"'{stripped}' is reserved for a built-in preset.",
        )
    if exclude_id is None:
        dup = conn.execute(
            "SELECT id FROM retirement_scenarios WHERE LOWER(name) = LOWER(?)",
            (stripped,),
        ).fetchone()
    else:
        dup = conn.execute(
            "SELECT id FROM retirement_scenarios WHERE LOWER(name) = LOWER(?) AND id != ?",
            (stripped, exclude_id),
        ).fetchone()
    if dup is not None:
        raise HTTPException(
            status_code=409,
            detail=f"A scenario named '{stripped}' already exists.",
        )
    return stripped


def _validate_scenario_levers(
    *,
    notes: str,
    annual_return_pct: Optional[float],
    inflation_pct: Optional[float],
    retirement_spending_monthly: Optional[float],
    roth_conversion_strategy: Optional[str],
    roth_conversion_bracket_pct: Optional[float],
    roth_conversion_annual: Optional[float],
    roth_conversion_stop_age: Optional[int],
    people_overrides: list[dict],
    base_people: list[dict],
) -> None:
    def bad(detail: str) -> None:
        raise HTTPException(status_code=400, detail=detail)

    if len(notes) > 300:
        bad("notes must be 300 characters or fewer.")
    if (
        annual_return_pct is None
        or not math.isfinite(annual_return_pct)
        or not -50.0 <= annual_return_pct <= 50.0
    ):
        bad("annual_return_pct must be between -50 and 50.")
    if (
        inflation_pct is None
        or not math.isfinite(inflation_pct)
        or not -10.0 <= inflation_pct <= 30.0
    ):
        bad("inflation_pct must be between -10 and 30.")
    if retirement_spending_monthly is not None and (
        not math.isfinite(retirement_spending_monthly) or retirement_spending_monthly < 0
    ):
        bad("retirement_spending_monthly must be >= 0.")
    if roth_conversion_strategy not in ROTH_CONVERSION_STRATEGIES:
        bad(f"roth_conversion_strategy must be one of {sorted(ROTH_CONVERSION_STRATEGIES)}.")
    if roth_conversion_bracket_pct not in {10, 12, 22, 24, 32, 35}:
        bad("roth_conversion_bracket_pct must be 10, 12, 22, 24, 32, or 35.")
    if (
        roth_conversion_annual is None
        or not math.isfinite(roth_conversion_annual)
        or roth_conversion_annual < 0
    ):
        bad("roth_conversion_annual must be >= 0.")
    if roth_conversion_stop_age is not None and not 1 <= roth_conversion_stop_age <= 120:
        bad("roth_conversion_stop_age must be between 1 and 120.")

    base_by_lower = {p["name"].lower(): p for p in base_people}
    seen: set[str] = set()
    for ov in people_overrides:
        key = ov["name"].strip().lower()
        if key not in base_by_lower:
            bad(f"Unknown person '{ov['name']}'.")
        if key in seen:
            bad(f"Duplicate person '{ov['name']}'.")
        seen.add(key)
        base_p = base_by_lower[key]
        if not 0 <= ov["retirement_age"] <= base_p["life_expectancy"]:
            bad(f"{base_p['name']}: retirement_age must be 0–{base_p['life_expectancy']}.")
        ss_age = ov.get("ss_claim_age")
        if ss_age is not None and not 62 <= ss_age <= 70:
            bad(f"{base_p['name']}: ss_claim_age must be 62–70.")
        ss_ben = ov.get("ss_monthly_benefit")
        if ss_ben is not None and (not math.isfinite(ss_ben) or ss_ben < 0):
            bad(f"{base_p['name']}: ss_monthly_benefit must be >= 0.")


def _merge_people_overrides(
    base_people: list[dict],
    existing_overrides: list[dict],
    incoming: Optional[list[ScenarioPersonLeverIn]],
) -> list[dict]:
    base_by_lower = {p["name"].lower(): p for p in base_people}
    if incoming is None:
        return [ov for ov in existing_overrides if ov["name"].lower() in base_by_lower]
    seen: set[str] = set()
    for p_in in incoming:
        key = p_in.name.strip().lower()
        if key not in base_by_lower:
            raise HTTPException(status_code=400, detail=f"Unknown person '{p_in.name}'.")
        if key in seen:
            raise HTTPException(status_code=400, detail=f"Duplicate person '{p_in.name}'.")
        seen.add(key)
    by_lower = {
        ov["name"].lower(): ov for ov in existing_overrides if ov["name"].lower() in base_by_lower
    }
    for p_in in incoming:
        key = p_in.name.strip().lower()
        by_lower[key] = {
            "name": base_by_lower[key]["name"],
            "retirement_age": p_in.retirement_age,
            "ss_claim_age": p_in.ss_claim_age,
            "ss_monthly_benefit": p_in.ss_monthly_benefit,
        }
    return [by_lower[p["name"].lower()] for p in base_people if p["name"].lower() in by_lower]


def _default_people_overrides(base_people: list[dict]) -> list[dict]:
    return [
        {
            "name": p["name"],
            "retirement_age": p["retirement_age"],
            "ss_claim_age": p["ss_claim_age"],
            "ss_monthly_benefit": None,
        }
        for p in base_people
    ]


def _evaluate_scenario(
    *,
    scenario_id: str,
    custom_id: Optional[int],
    kind: str,
    is_base_plan: bool,
    name: str,
    notes: str,
    annual_return_pct: float,
    inflation_pct: float,
    retirement_spending_monthly: Optional[float],
    roth_conversion_strategy: str,
    roth_conversion_bracket_pct: float,
    roth_conversion_annual: float,
    roth_conversion_stop_age: Optional[int],
    people_overrides: list[dict],
    base_people: list[dict],
    inputs: dict,
    created_at: Optional[str] = None,
    updated_at: Optional[str] = None,
    base_eval: Optional[ScenarioCompareItemOut] = None,
) -> ScenarioCompareItemOut:
    ov_by_lower = {ov["name"].lower(): ov for ov in people_overrides}
    proj_people: list[dict] = []
    lever_people: list[ScenarioPersonLeverOut] = []
    for base_p in base_people:
        proj_p, lever_p = _resolve_scenario_person(
            base_p, ov_by_lower.get(base_p["name"].lower()), clamp_retirement_age=True
        )
        proj_people.append(proj_p)
        lever_people.append(lever_p)

    household = inputs["household"]
    kwargs = {
        **inputs["projection_kwargs"],
        "people": proj_people,
        "annual_return_pct": annual_return_pct,
        "inflation_pct": inflation_pct,
        "retirement_spending_monthly": retirement_spending_monthly,
        "roth_conversion_strategy": roth_conversion_strategy,
        "roth_conversion_bracket_pct": roth_conversion_bracket_pct,
        "roth_conversion_annual": roth_conversion_annual,
        "roth_conversion_stop_age": roth_conversion_stop_age,
    }
    drawdown_configured = retirement_spending_monthly is not None
    rows = compute_projection(**kwargs)
    summary = summarize_projection(
        rows,
        drawdown_configured,
        inflation_pct,
        household["capital_gains_tax_rate_pct"],
        household["heir_tax_rate_pct"],
    )
    if drawdown_configured:
        scen_means, scen_vols = _mc_schedule_for_kwargs(
            kwargs,
            len(rows) - 1,
            annual_return_pct,
            household["return_volatility_pct"],
            household["bond_tent_bond_volatility_pct"],
        )
        mc = run_monte_carlo(
            kwargs,
            years=len(rows) - 1,
            mean_return_pct=annual_return_pct,
            volatility_pct=household["return_volatility_pct"],
            annual_means=scen_means,
            annual_volatilities=scen_vols,
        )
    else:
        mc = None
    primary_name = base_people[0]["name"]
    age_90_row = next((r for r in rows if r["ages"].get(primary_name) == 90), None)
    mc_success = mc["success_pct"] if mc is not None else None
    ending_real = summary["balance_at_plan_end_real"]
    taxes_real = summary["lifetime_taxes_real"]

    if base_eval is None:
        end_delta = 0.0
        tax_delta = 0.0
        mc_delta = 0.0 if mc_success is not None else None
    else:
        end_delta = round(ending_real - base_eval.ending_balance_real, 2)
        tax_delta = round(taxes_real - base_eval.lifetime_taxes_real, 2)
        mc_delta = (
            round(mc_success - base_eval.mc_success_pct, 1)
            if mc_success is not None and base_eval.mc_success_pct is not None
            else None
        )

    return ScenarioCompareItemOut(
        id=scenario_id,
        custom_id=custom_id,
        kind=kind,
        is_base_plan=is_base_plan,
        name=name,
        notes=notes,
        annual_return_pct=annual_return_pct,
        inflation_pct=inflation_pct,
        retirement_spending_monthly=retirement_spending_monthly,
        retirement_spending_annual=round(retirement_spending_monthly * 12, 2)
        if retirement_spending_monthly is not None
        else None,
        roth_conversion_strategy=roth_conversion_strategy,
        roth_conversion_bracket_pct=roth_conversion_bracket_pct,
        roth_conversion_annual=roth_conversion_annual,
        roth_conversion_stop_age=roth_conversion_stop_age,
        people=lever_people,
        drawdown_configured=drawdown_configured,
        retirement_ages={p.name: p.retirement_age for p in lever_people},
        ss_claim_ages={p.name: p.ss_claim_age for p in lever_people},
        first_retirement_year=summary["first_retirement_year"],
        plan_end_year=summary["plan_end_year"],
        status="shortfall" if summary["depletion_year"] is not None else "funded",
        depletion_year=summary["depletion_year"],
        depletion_ages=summary["depletion_ages"],
        mc_success_pct=mc_success,
        mc_runs=mc["runs"] if mc is not None else None,
        balance_at_age_90_real=age_90_row["balance_real"] if age_90_row else None,
        balance_at_age_90=age_90_row["balance"] if age_90_row else None,
        ending_balance_real=ending_real,
        ending_balance=summary["balance_at_plan_end"],
        after_tax_ending_balance_real=summary["after_tax_wealth_at_plan_end_real"],
        lifetime_taxes_real=taxes_real,
        total_roth_conversions_real=summary["total_roth_conversions_real"],
        ending_balance_delta_real=end_delta,
        lifetime_taxes_delta_real=tax_delta,
        mc_success_delta_pct=mc_delta,
        trajectory=[
            ScenarioTrajectoryPoint(
                year=r["year"],
                ages=r["ages"],
                balance_real=r["balance_real"],
                balance=r["balance"],
                shortfall=r["shortfall"],
            )
            for r in rows
        ],
        created_at=created_at,
        updated_at=updated_at,
    )


def _load_base_plan(conn: sqlite3.Connection) -> tuple[Optional[dict], list[dict]]:
    row = conn.execute("SELECT * FROM retirement_assumptions ORDER BY id DESC LIMIT 1").fetchone()
    people = _load_people(conn)
    if row is None or not people:
        return None, []
    return row_to_dict(row), people


def _eval_base_average(
    base_data: dict, base_people: list[dict], inputs: dict
) -> ScenarioCompareItemOut:
    household = inputs["household"]
    return _evaluate_scenario(
        scenario_id="preset_average",
        custom_id=None,
        kind="builtin",
        is_base_plan=True,
        name="Average (Base Plan)",
        notes="Current saved Base Plan assumptions",
        annual_return_pct=household["annual_return_pct"],
        inflation_pct=household["inflation_pct"],
        retirement_spending_monthly=household["retirement_spending_monthly"],
        roth_conversion_strategy=household["roth_conversion_strategy"],
        roth_conversion_bracket_pct=household["roth_conversion_bracket_pct"],
        roth_conversion_annual=household["roth_conversion_annual"],
        roth_conversion_stop_age=household["roth_conversion_stop_age"],
        people_overrides=[],
        base_people=base_people,
        inputs=inputs,
    )


def _eval_custom_row(
    scen_row: dict,
    base_people: list[dict],
    inputs: dict,
    base_eval: ScenarioCompareItemOut,
) -> ScenarioCompareItemOut:
    overrides = json.loads(scen_row["people_overrides_json"] or "[]")
    return _evaluate_scenario(
        scenario_id=f"custom_{scen_row['id']}",
        custom_id=scen_row["id"],
        kind="custom",
        is_base_plan=False,
        name=scen_row["name"],
        notes=scen_row["notes"],
        annual_return_pct=scen_row["annual_return_pct"],
        inflation_pct=scen_row["inflation_pct"],
        retirement_spending_monthly=scen_row["retirement_spending_monthly"],
        roth_conversion_strategy=scen_row["roth_conversion_strategy"],
        roth_conversion_bracket_pct=scen_row["roth_conversion_bracket_pct"],
        roth_conversion_annual=scen_row["roth_conversion_annual"],
        roth_conversion_stop_age=scen_row["roth_conversion_stop_age"],
        people_overrides=overrides,
        base_people=base_people,
        inputs=inputs,
        created_at=scen_row["created_at"],
        updated_at=scen_row["updated_at"],
        base_eval=base_eval,
    )


@app.get("/api/retirement/scenarios", response_model=Optional[RetirementScenariosOut])
def get_retirement_scenarios(conn: sqlite3.Connection = Depends(get_db)):
    base_data, base_people = _load_base_plan(conn)
    if base_data is None:
        return None
    inputs = _prepare_retirement_projection_inputs(base_data, base_people, conn)
    household = inputs["household"]
    base_ret = household["annual_return_pct"]
    base_infl = household["inflation_pct"]

    avg = _eval_base_average(base_data, base_people, inputs)
    opt = _evaluate_scenario(
        scenario_id="preset_optimistic",
        custom_id=None,
        kind="builtin",
        is_base_plan=False,
        name="Optimistic",
        notes="+1.5% return, -0.5% inflation vs. Base Plan",
        annual_return_pct=round(base_ret + 1.5, 4),
        inflation_pct=round(max(0.0, base_infl - 0.5), 4),
        retirement_spending_monthly=household["retirement_spending_monthly"],
        roth_conversion_strategy=household["roth_conversion_strategy"],
        roth_conversion_bracket_pct=household["roth_conversion_bracket_pct"],
        roth_conversion_annual=household["roth_conversion_annual"],
        roth_conversion_stop_age=household["roth_conversion_stop_age"],
        people_overrides=[],
        base_people=base_people,
        inputs=inputs,
        base_eval=avg,
    )
    pess = _evaluate_scenario(
        scenario_id="preset_pessimistic",
        custom_id=None,
        kind="builtin",
        is_base_plan=False,
        name="Pessimistic",
        notes="-1.5% return, +1.0% inflation vs. Base Plan",
        annual_return_pct=round(base_ret - 1.5, 4),
        inflation_pct=round(base_infl + 1.0, 4),
        retirement_spending_monthly=household["retirement_spending_monthly"],
        roth_conversion_strategy=household["roth_conversion_strategy"],
        roth_conversion_bracket_pct=household["roth_conversion_bracket_pct"],
        roth_conversion_annual=household["roth_conversion_annual"],
        roth_conversion_stop_age=household["roth_conversion_stop_age"],
        people_overrides=[],
        base_people=base_people,
        inputs=inputs,
        base_eval=avg,
    )

    custom_rows = [
        row_to_dict(r)
        for r in conn.execute("SELECT * FROM retirement_scenarios ORDER BY id ASC").fetchall()
    ]
    scenarios = [opt, avg, pess] + [
        _eval_custom_row(r, base_people, inputs, avg) for r in custom_rows
    ]
    return RetirementScenariosOut(
        people_names=[p["name"] for p in base_people],
        primary_person=base_people[0]["name"],
        base_drawdown_configured=household["retirement_spending_monthly"] is not None,
        base_annual_return_pct=base_ret,
        base_inflation_pct=base_infl,
        scenarios=scenarios,
    )


@app.post("/api/retirement/scenarios", response_model=ScenarioCompareItemOut)
def create_retirement_scenario(
    payload: RetirementScenarioCreateIn, conn: sqlite3.Connection = Depends(get_db)
):
    base_data, base_people = _load_base_plan(conn)
    if base_data is None:
        raise HTTPException(
            status_code=400, detail="Save a retirement plan before creating scenarios."
        )
    count = conn.execute("SELECT COUNT(*) FROM retirement_scenarios").fetchone()[0]
    if count >= MAX_CUSTOM_SCENARIOS:
        raise HTTPException(
            status_code=400,
            detail=f"You can save at most {MAX_CUSTOM_SCENARIOS} custom scenarios.",
        )

    name = _validate_scenario_name(conn, payload.name)
    notes = (payload.notes or "").strip()
    fs = payload.model_fields_set

    annual_return_pct = (
        payload.annual_return_pct if "annual_return_pct" in fs else base_data["annual_return_pct"]
    )
    inflation_pct = payload.inflation_pct if "inflation_pct" in fs else base_data["inflation_pct"]
    retirement_spending_monthly = (
        payload.retirement_spending_monthly
        if "retirement_spending_monthly" in fs
        else base_data["retirement_spending_monthly"]
    )
    roth_conversion_strategy = (
        payload.roth_conversion_strategy
        if "roth_conversion_strategy" in fs
        else base_data["roth_conversion_strategy"]
    )
    roth_conversion_bracket_pct = (
        payload.roth_conversion_bracket_pct
        if "roth_conversion_bracket_pct" in fs
        else base_data["roth_conversion_bracket_pct"]
    )
    roth_conversion_annual = (
        payload.roth_conversion_annual
        if "roth_conversion_annual" in fs
        else base_data["roth_conversion_annual"]
    )
    roth_conversion_stop_age = (
        payload.roth_conversion_stop_age
        if "roth_conversion_stop_age" in fs
        else base_data["roth_conversion_stop_age"]
    )
    default_ov = _default_people_overrides(base_people)
    people_overrides = _merge_people_overrides(
        base_people, default_ov, payload.people if "people" in fs else None
    )

    _validate_scenario_levers(
        notes=notes,
        annual_return_pct=annual_return_pct,
        inflation_pct=inflation_pct,
        retirement_spending_monthly=retirement_spending_monthly,
        roth_conversion_strategy=roth_conversion_strategy,
        roth_conversion_bracket_pct=roth_conversion_bracket_pct,
        roth_conversion_annual=roth_conversion_annual,
        roth_conversion_stop_age=roth_conversion_stop_age,
        people_overrides=people_overrides,
        base_people=base_people,
    )

    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """
        INSERT INTO retirement_scenarios (
            name, notes, annual_return_pct, inflation_pct,
            retirement_spending_monthly, roth_conversion_strategy,
            roth_conversion_bracket_pct, roth_conversion_annual,
            roth_conversion_stop_age, people_overrides_json,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            name,
            notes,
            annual_return_pct,
            inflation_pct,
            retirement_spending_monthly,
            roth_conversion_strategy,
            roth_conversion_bracket_pct,
            roth_conversion_annual,
            roth_conversion_stop_age,
            json.dumps(people_overrides),
            now,
            now,
        ),
    )
    scen_row = row_to_dict(
        conn.execute("SELECT * FROM retirement_scenarios WHERE id = ?", (cur.lastrowid,)).fetchone()
    )
    inputs = _prepare_retirement_projection_inputs(base_data, base_people, conn)
    avg = _eval_base_average(base_data, base_people, inputs)
    return _eval_custom_row(scen_row, base_people, inputs, avg)


@app.patch("/api/retirement/scenarios/{scenario_id}", response_model=ScenarioCompareItemOut)
def update_retirement_scenario(
    scenario_id: int,
    payload: RetirementScenarioUpdateIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    existing = conn.execute(
        "SELECT * FROM retirement_scenarios WHERE id = ?", (scenario_id,)
    ).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Scenario not found.")
    base_data, base_people = _load_base_plan(conn)
    if base_data is None:
        raise HTTPException(
            status_code=400, detail="Save a retirement plan before updating scenarios."
        )
    cur_d = row_to_dict(existing)
    fs = payload.model_fields_set

    name = (
        _validate_scenario_name(conn, payload.name, exclude_id=scenario_id)
        if "name" in fs
        else cur_d["name"]
    )
    notes = (payload.notes or "").strip() if "notes" in fs else cur_d["notes"]
    annual_return_pct = (
        payload.annual_return_pct if "annual_return_pct" in fs else cur_d["annual_return_pct"]
    )
    inflation_pct = payload.inflation_pct if "inflation_pct" in fs else cur_d["inflation_pct"]
    retirement_spending_monthly = (
        payload.retirement_spending_monthly
        if "retirement_spending_monthly" in fs
        else cur_d["retirement_spending_monthly"]
    )
    roth_conversion_strategy = (
        payload.roth_conversion_strategy
        if "roth_conversion_strategy" in fs
        else cur_d["roth_conversion_strategy"]
    )
    roth_conversion_bracket_pct = (
        payload.roth_conversion_bracket_pct
        if "roth_conversion_bracket_pct" in fs
        else cur_d["roth_conversion_bracket_pct"]
    )
    roth_conversion_annual = (
        payload.roth_conversion_annual
        if "roth_conversion_annual" in fs
        else cur_d["roth_conversion_annual"]
    )
    roth_conversion_stop_age = (
        payload.roth_conversion_stop_age
        if "roth_conversion_stop_age" in fs
        else cur_d["roth_conversion_stop_age"]
    )
    existing_ov = json.loads(cur_d["people_overrides_json"] or "[]")
    people_overrides = _merge_people_overrides(
        base_people, existing_ov, payload.people if "people" in fs else None
    )

    _validate_scenario_levers(
        notes=notes,
        annual_return_pct=annual_return_pct,
        inflation_pct=inflation_pct,
        retirement_spending_monthly=retirement_spending_monthly,
        roth_conversion_strategy=roth_conversion_strategy,
        roth_conversion_bracket_pct=roth_conversion_bracket_pct,
        roth_conversion_annual=roth_conversion_annual,
        roth_conversion_stop_age=roth_conversion_stop_age,
        people_overrides=people_overrides,
        base_people=base_people,
    )

    updated_at = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        UPDATE retirement_scenarios SET
            name = ?, notes = ?, annual_return_pct = ?, inflation_pct = ?,
            retirement_spending_monthly = ?, roth_conversion_strategy = ?,
            roth_conversion_bracket_pct = ?, roth_conversion_annual = ?,
            roth_conversion_stop_age = ?, people_overrides_json = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (
            name,
            notes,
            annual_return_pct,
            inflation_pct,
            retirement_spending_monthly,
            roth_conversion_strategy,
            roth_conversion_bracket_pct,
            roth_conversion_annual,
            roth_conversion_stop_age,
            json.dumps(people_overrides),
            updated_at,
            scenario_id,
        ),
    )
    scen_row = row_to_dict(
        conn.execute("SELECT * FROM retirement_scenarios WHERE id = ?", (scenario_id,)).fetchone()
    )
    inputs = _prepare_retirement_projection_inputs(base_data, base_people, conn)
    avg = _eval_base_average(base_data, base_people, inputs)
    return _eval_custom_row(scen_row, base_people, inputs, avg)


@app.delete("/api/retirement/scenarios/{scenario_id}")
def delete_retirement_scenario(scenario_id: int, conn: sqlite3.Connection = Depends(get_db)):
    cur = conn.execute("DELETE FROM retirement_scenarios WHERE id = ?", (scenario_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Scenario not found.")
    return {"deleted": True, "id": scenario_id}


@app.post(
    "/api/retirement/scenarios/{scenario_id}/promote", response_model=RetirementAssumptionsOut
)
def promote_retirement_scenario(scenario_id: int, conn: sqlite3.Connection = Depends(get_db)):
    existing = conn.execute(
        "SELECT * FROM retirement_scenarios WHERE id = ?", (scenario_id,)
    ).fetchone()
    if existing is None:
        raise HTTPException(status_code=404, detail="Scenario not found.")
    base_data, base_people = _load_base_plan(conn)
    if base_data is None:
        raise HTTPException(
            status_code=400, detail="Save a retirement plan before promoting a scenario."
        )
    scen = row_to_dict(existing)
    base_by_lower = {p["name"].lower(): p for p in base_people}
    overrides = [
        ov
        for ov in json.loads(scen["people_overrides_json"] or "[]")
        if ov["name"].lower() in base_by_lower
    ]
    _validate_scenario_levers(
        notes=scen["notes"],
        annual_return_pct=scen["annual_return_pct"],
        inflation_pct=scen["inflation_pct"],
        retirement_spending_monthly=scen["retirement_spending_monthly"],
        roth_conversion_strategy=scen["roth_conversion_strategy"],
        roth_conversion_bracket_pct=scen["roth_conversion_bracket_pct"],
        roth_conversion_annual=scen["roth_conversion_annual"],
        roth_conversion_stop_age=scen["roth_conversion_stop_age"],
        people_overrides=overrides,
        base_people=base_people,
    )

    ov_by_lower = {ov["name"].lower(): ov for ov in overrides}
    promoted_people: list[RetirementPersonIn] = []
    for base_p in base_people:
        proj_p, _ = _resolve_scenario_person(
            base_p, ov_by_lower.get(base_p["name"].lower()), clamp_retirement_age=False
        )
        promoted_people.append(RetirementPersonIn(**proj_p))

    household_payload = {f: base_data[f] for f in _HOUSEHOLD_FIELDS}
    household_payload.update(
        {
            "annual_return_pct": scen["annual_return_pct"],
            "inflation_pct": scen["inflation_pct"],
            "retirement_spending_monthly": scen["retirement_spending_monthly"],
            "roth_conversion_strategy": scen["roth_conversion_strategy"],
            "roth_conversion_bracket_pct": scen["roth_conversion_bracket_pct"],
            "roth_conversion_annual": scen["roth_conversion_annual"],
            "roth_conversion_stop_age": scen["roth_conversion_stop_age"],
        }
    )
    assumptions = RetirementAssumptionsIn(
        current_balance=base_data["current_balance"],
        people=promoted_people,
        **household_payload,
    )
    _validate_retirement(assumptions)

    now_utc = datetime.now(timezone.utc)
    updated_at = now_utc.replace(tzinfo=None).isoformat()
    for p in assumptions.people:
        conn.execute(
            """
            UPDATE retirement_people
            SET retirement_age = ?, ss_claim_age = ?, ss_monthly_benefit = ?, updated_at = ?
            WHERE name = ?
            """,
            (p.retirement_age, p.ss_claim_age, p.ss_monthly_benefit, updated_at, p.name),
        )
    first = assumptions.people[0]
    columns = {
        "current_balance": assumptions.current_balance or 0.0,
        "monthly_contribution": first.contrib_pretax_monthly
        + first.contrib_roth_monthly
        + first.contrib_taxable_monthly,
        "current_age": now_utc.year - first.birth_year,
        "retirement_age": first.retirement_age,
        **{f: getattr(assumptions, f) for f in _HOUSEHOLD_FIELDS},
        "ltc_enabled": int(assumptions.ltc_enabled),
        "senior_bonus_deduction_enabled": int(assumptions.senior_bonus_deduction_enabled),
        "bond_tent_enabled": int(assumptions.bond_tent_enabled),
        "bond_tent_state_tax_exempt": int(
            _bond_tent_is_state_tax_exempt(
                assumptions.bond_tent_sleeve_type, assumptions.bond_tent_state_tax_exempt
            )
        ),
        "updated_at": updated_at,
    }
    cur = conn.execute(
        f"INSERT INTO retirement_assumptions ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' * len(columns))})",
        list(columns.values()),
    )
    row = conn.execute(
        "SELECT * FROM retirement_assumptions WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return _build_retirement_out(row_to_dict(row), _load_people(conn), conn)


def _validate_retirement(assumptions: RetirementAssumptionsIn) -> None:
    this_year = datetime.now(timezone.utc).year

    def bad(detail: str):
        raise HTTPException(status_code=400, detail=detail)

    names = [p.name.strip() for p in assumptions.people]
    if any(not nm for nm in names) or len({nm.lower() for nm in names}) != len(names):
        bad("people need unique, non-empty names")
    for p in assumptions.people:
        if not 1900 <= p.birth_year <= this_year:
            bad(f"{p.name}: birth_year is out of range")
        if not this_year - p.birth_year <= p.life_expectancy <= 120:
            bad(f"{p.name}: life_expectancy must be between current age and 120")
        if not 0 <= p.retirement_age <= p.life_expectancy:
            bad(f"{p.name}: retirement_age must be <= life_expectancy")
        if p.ss_claim_age is not None and not 62 <= p.ss_claim_age <= 70:
            bad(f"{p.name}: ss_claim_age must be 62–70")
        if p.pre_medicare_health_monthly < 0:
            bad(f"{p.name}: pre_medicare_health_monthly must be >= 0")
        if p.medicare_monthly < 0:
            bad(f"{p.name}: medicare_monthly must be >= 0")
    if assumptions.ltc_annual_cost < 0:
        bad("ltc_annual_cost must be >= 0")
    if not 1 <= assumptions.ltc_duration_years <= 10:
        bad("ltc_duration_years must be 1–10")
    if not 0.0 <= assumptions.taxable_dividend_yield_pct <= 20.0:
        bad("taxable_dividend_yield_pct must be 0–20")
    for field in (
        "state_tax_rate_pct",
        "heir_tax_rate_pct",
        "capital_gains_tax_rate_pct",
        "rsu_vest_tax_rate_pct",
    ):
        if not 0 <= getattr(assumptions, field) < 60:
            bad(f"{field} must be 0–60")
    if not 0 <= assumptions.taxable_cost_basis_pct <= 100:
        bad("taxable_cost_basis_pct must be 0–100")
    if (
        assumptions.retirement_spending_monthly is not None
        and assumptions.retirement_spending_monthly < 0
    ):
        bad("retirement_spending_monthly must be >= 0")
    if assumptions.return_volatility_pct < 0:
        bad("return_volatility_pct must be >= 0")
    if assumptions.roth_conversion_strategy not in ROTH_CONVERSION_STRATEGIES:
        bad(f"roth_conversion_strategy must be one of {sorted(ROTH_CONVERSION_STRATEGIES)}")
    if assumptions.roth_conversion_bracket_pct not in {10, 12, 22, 24, 32, 35}:
        bad("roth_conversion_bracket_pct must be a federal bracket: 10, 12, 22, 24, 32, or 35")
    if assumptions.roth_conversion_annual < 0:
        bad("roth_conversion_annual must be >= 0")
    if assumptions.withdrawal_order not in WITHDRAWAL_ORDERS:
        bad(f"withdrawal_order must be one of {sorted(WITHDRAWAL_ORDERS)}")
    if not 0 <= assumptions.guardrail_cut_pct <= 50:
        bad("guardrail_cut_pct must be 0–50")
    if not 0 < assumptions.guardrail_trigger_pct < 100:
        bad("guardrail_trigger_pct must be between 0 and 100")
    if assumptions.spending_pattern not in SPENDING_PATTERNS:
        bad(f"spending_pattern must be one of {sorted(SPENDING_PATTERNS)}")
    if assumptions.rental_income_source not in {"configured_run_rate", "trailing_12m_actual"}:
        bad("rental_income_source must be 'configured_run_rate' or 'trailing_12m_actual'")
    if not 0.0 <= assumptions.rental_taxable_pct <= 100.0:
        bad("rental_taxable_pct must be 0–100")
    if (
        assumptions.rental_income_growth_pct is not None
        and not -10.0 <= assumptions.rental_income_growth_pct <= 20.0
    ):
        bad("rental_income_growth_pct must be between -10 and 20")
    if (
        assumptions.rental_income_end_age is not None
        and not 1 <= assumptions.rental_income_end_age <= 120
    ):
        bad("rental_income_end_age must be 1–120")
    if assumptions.bond_tent_sleeve_type not in BOND_TENT_SLEEVE_TYPES:
        bad(f"bond_tent_sleeve_type must be one of {sorted(BOND_TENT_SLEEVE_TYPES)}")
    if not 0 <= assumptions.bond_tent_years_before <= 20:
        bad("bond_tent_years_before must be 0–20")
    if not 0 <= assumptions.bond_tent_years_after <= 30:
        bad("bond_tent_years_after must be 0–30")
    if (
        not math.isfinite(assumptions.bond_tent_peak_shift_pct)
        or not 0.0 <= assumptions.bond_tent_peak_shift_pct <= 100.0
    ):
        bad("bond_tent_peak_shift_pct must be 0–100")
    if (
        not math.isfinite(assumptions.bond_tent_bond_return_pct)
        or not -10.0 <= assumptions.bond_tent_bond_return_pct <= 20.0
    ):
        bad("bond_tent_bond_return_pct must be between -10 and 20")
    if (
        not math.isfinite(assumptions.bond_tent_tips_real_yield_pct)
        or not -5.0 <= assumptions.bond_tent_tips_real_yield_pct <= 15.0
    ):
        bad("bond_tent_tips_real_yield_pct must be between -5 and 15")
    if (
        not math.isfinite(assumptions.bond_tent_bond_volatility_pct)
        or not 0.0 <= assumptions.bond_tent_bond_volatility_pct <= 30.0
    ):
        bad("bond_tent_bond_volatility_pct must be 0–30")


@app.post("/api/retirement", response_model=RetirementAssumptionsOut)
def create_retirement(
    assumptions: RetirementAssumptionsIn, conn: sqlite3.Connection = Depends(get_db)
):
    """Save the household assumptions (a new versioned row, as before) and
    replace the set of people with the ones posted."""
    _validate_retirement(assumptions)
    now_utc = datetime.now(timezone.utc)
    updated_at = now_utc.replace(tzinfo=None).isoformat()

    names = [p.name.strip() for p in assumptions.people]
    conn.execute(
        f"DELETE FROM retirement_people WHERE name NOT IN ({','.join('?' * len(names))})",
        names,
    )
    for p, name in zip(assumptions.people, names):
        values = {**p.model_dump(), "name": name}
        conn.execute(
            f"""
            INSERT INTO retirement_people ({", ".join(_PERSON_FIELDS)}, reviewed, updated_at)
            VALUES ({", ".join("?" * len(_PERSON_FIELDS))}, 1, ?)
            ON CONFLICT(name) DO UPDATE SET
                {", ".join(f"{f} = excluded.{f}" for f in _PERSON_FIELDS if f != "name")},
                reviewed = 1, updated_at = excluded.updated_at
            """,
            [values[f] for f in _PERSON_FIELDS] + [updated_at],
        )

    # current_age / retirement_age / monthly_contribution are legacy NOT NULL
    # columns; fill them from the first person so older code paths stay sane.
    first = assumptions.people[0]
    columns = {
        "current_balance": assumptions.current_balance or 0.0,
        "monthly_contribution": first.contrib_pretax_monthly
        + first.contrib_roth_monthly
        + first.contrib_taxable_monthly,
        "current_age": now_utc.year - first.birth_year,
        "retirement_age": first.retirement_age,
        **{f: getattr(assumptions, f) for f in _HOUSEHOLD_FIELDS},
        "ltc_enabled": int(assumptions.ltc_enabled),
        "senior_bonus_deduction_enabled": int(assumptions.senior_bonus_deduction_enabled),
        "bond_tent_enabled": int(assumptions.bond_tent_enabled),
        "bond_tent_state_tax_exempt": int(
            _bond_tent_is_state_tax_exempt(
                assumptions.bond_tent_sleeve_type, assumptions.bond_tent_state_tax_exempt
            )
        ),
        "updated_at": updated_at,
    }
    cur = conn.execute(
        f"INSERT INTO retirement_assumptions ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' * len(columns))})",
        list(columns.values()),
    )
    row = conn.execute(
        "SELECT * FROM retirement_assumptions WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return _build_retirement_out(row_to_dict(row), _load_people(conn), conn)


# ---------------------------------------------------------------------------
# Home overview
# ---------------------------------------------------------------------------


def _shift_month(month: str, delta: int) -> str:
    """The YYYY-MM `delta` months after `month` (before, when negative)."""
    index = int(month[:4]) * 12 + int(month[5:7]) - 1 + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _month_range(month: str) -> tuple[str, str]:
    """Bounds for ISO dates in `month`, the second exclusive. The upper bound
    stays inside the month's prefix: the first of the next month would not
    after 9999-12, since "10000-01-01" sorts before "9999-12-05"."""
    return f"{month}-01", f"{month}-32"


def _home_net_worth(conn: sqlite3.Connection) -> Optional[dict]:
    rates = _fx_rate_map(conn)
    rows = conn.execute(
        """
        SELECT n.account_id, n.month, n.balance, a.type AS account_type, a.currency AS currency
        FROM net_worth_snapshots n JOIN accounts a ON a.id = n.account_id
        ORDER BY n.month, a.name
        """
    ).fetchall()
    if not rows:
        return None
    converted_rows = [_attach_fx_to_snapshot(row_to_dict(r), rates) for r in rows]
    as_of = converted_rows[-1]["month"]

    def worth_at(month: str) -> Optional[float]:
        # Each account at its latest balance dated `month` or earlier, so an
        # account not yet updated this month still counts at its last one.
        # Rows come in GET /api/networth's order, so the sums match it.
        latest = {r["account_id"]: r for r in converted_rows if r["month"] <= month}
        if not latest:
            return None
        assets, liabilities, _ = net_worth_totals(list(latest.values()))
        return assets - liabilities

    total = worth_at(as_of) or 0.0

    def change(months: int) -> Optional[float]:
        before = worth_at(_shift_month(as_of, -months))
        return None if before is None else round(total - before, 2)

    return {
        "as_of_month": as_of,
        "total": round(total, 2),
        "change_1m": change(1),
        "change_12m": change(12),
    }


def _has_bank_transactions(conn: sqlite3.Connection, month: str) -> bool:
    return (
        conn.execute(
            f"""
            SELECT 1 FROM transactions t JOIN accounts a ON a.id = t.account_id
            WHERE a.type IN {_BANK_TYPES_SQL} AND t.date >= ? AND t.date < ? LIMIT 1
            """,
            _month_range(month),
        ).fetchone()
        is not None
    )


class _MonthFlow:
    """One month's income, spending per category, and whether any bank
    account has a transaction in it, added up by Home's rules."""

    def __init__(self) -> None:
        self.income = 0.0
        self.spending: dict[str, float] = {}
        self.has_transactions = False
        # Per kind, each category's counted sum and number of transactions.
        self.by_category: dict[str, dict[str, float]] = {INCOME: {}, SPENDING: self.spending}
        self.counts: dict[str, dict[str, int]] = {INCOME: {}, SPENDING: {}}


def _cash_flow_by_month(
    conn: sqlite3.Connection, last: str, count: int = 1
) -> dict[str, _MonthFlow]:
    """The `count` months ending with `last` (YYYY-MM), oldest first, by
    Home's rules, with the rental property's costs counted."""
    months = [_shift_month(last, i - count + 1) for i in range(count)]
    flows = {m: _MonthFlow() for m in months}
    for r, counted in counted_transactions(conn, f"{months[0]}-01", f"{last}-32"):
        flow = flows.setdefault(r["date"][:7], _MonthFlow())
        flow.has_transactions = True
        if counted is None or counted.kind == TRANSFER:
            continue
        if counted.kind == INCOME:
            flow.income += counted.amount
        sums, counts = flow.by_category[counted.kind], flow.counts[counted.kind]
        sums[counted.category] = sums.get(counted.category, 0.0) + counted.amount
        counts[counted.category] = counts.get(counted.category, 0) + 1
    return flows


def _month_cash_flow(conn: sqlite3.Connection, month: str) -> tuple[float, dict[str, float]]:
    """Income for `month` and its spending per category, by Home's rules."""
    flow = _cash_flow_by_month(conn, month)[month]
    return flow.income, flow.spending


def _default_report_month(conn: sqlite3.Connection) -> Optional[str]:
    """The latest month before the current one with a transaction on a
    checking, savings, or credit account, so a month still in progress never
    sets it; None when there is none."""
    today = date.today()
    current = f"{today.year:04d}-{today.month:02d}"
    return conn.execute(
        f"""
        SELECT MAX(SUBSTR(t.date, 1, 7)) FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE a.type IN {_BANK_TYPES_SQL} AND t.date < ?
        """,
        (f"{current}-01",),
    ).fetchone()[0]


def _home_budget(conn: sqlite3.Connection, month: str, spending: dict[str, float]) -> dict:
    rows = conn.execute(
        """
        SELECT c.name, b.amount FROM budgets b JOIN categories c ON c.id = b.category_id
        WHERE b.month = ? AND b.amount > 0 AND c.is_income = 0
        """,
        (month,),
    ).fetchall()
    # A budget that rounds to $0.00, such as 0.001, counts as a zero budget.
    rows = [r for r in rows if round(r["amount"], 2) > 0]
    categories = []
    for r in rows:
        budget = round(r["amount"], 2)
        spent = round(spending.get(r["name"], 0.0), 2)
        categories.append(
            {"category": r["name"], "budget": budget, "spent": spent, "over": spent > budget}
        )
    categories.sort(key=lambda c: (-c["spent"] / c["budget"], c["category"]))
    return {
        "budgeted": round(sum(r["amount"] for r in rows), 2),
        "spent": round(sum(spending.get(r["name"], 0.0) for r in rows), 2),
        "over_count": sum(c["over"] for c in categories),
        "categories": categories,
    }


def _home_attention(
    conn: sqlite3.Connection, last_full_month: str, as_of: Optional[str], month: Optional[str]
) -> list[dict]:
    without_balance = conn.execute(
        """
        SELECT COUNT(*) FROM accounts a
        WHERE NOT EXISTS (SELECT 1 FROM net_worth_snapshots n WHERE n.account_id = a.id)
        """
    ).fetchone()[0]
    cutoff = max(as_of, last_full_month) if as_of else last_full_month
    stale = conn.execute(
        """
        SELECT COUNT(*) FROM accounts a
        WHERE EXISTS (SELECT 1 FROM net_worth_snapshots n WHERE n.account_id = a.id)
          AND NOT EXISTS (
              SELECT 1 FROM net_worth_snapshots n WHERE n.account_id = a.id AND n.month >= ?
          )
        """,
        (cutoff,),
    ).fetchone()[0]
    uncategorized = 0
    if month is not None:
        uncategorized = conn.execute(
            f"""
            SELECT COUNT(*) FROM transactions t JOIN accounts a ON a.id = t.account_id
            WHERE a.type IN {_BANK_TYPES_SQL} AND t.date >= ? AND t.date < ?
              AND COALESCE(t.category, '') IN ('', 'Uncategorized')
            """,
            _month_range(month),
        ).fetchone()[0]
    items = [
        ("accounts_without_balance", without_balance, None),
        ("stale_balances", stale, cutoff),
        ("uncategorized_transactions", uncategorized, month),
    ]
    return [{"kind": k, "count": n, "month": m} for k, n, m in items if n > 0]


@app.get("/api/home")
def home_overview(
    month: Optional[str] = Query(
        None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$", description="Report month, YYYY-MM"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    """The Home tab: net worth and its change, the report month's income,
    spending, and budget progress against the month before, the retirement
    plan's chance of success, and what needs updating.

    The report month defaults to the latest month before the current one with
    a transaction on a checking, savings, or credit account, so a month still
    in progress never sets it."""
    today = date.today()
    current = f"{today.year:04d}-{today.month:02d}"
    last_full_month = _shift_month(current, -1)
    if month is None:
        month = _default_report_month(conn)

    cash_flow = budget = None
    if month is not None:
        income, spending = _month_cash_flow(conn, month)
        previous_month = _shift_month(month, -1)
        previous = None
        if _has_bank_transactions(conn, previous_month):
            previous_income, previous_spending = _month_cash_flow(conn, previous_month)
            previous = {
                "month": previous_month,
                "income": round(previous_income, 2),
                "spending": round(sum(previous_spending.values()), 2),
            }
        cash_flow = {
            "income": round(income, 2),
            "spending": round(sum(spending.values()), 2),
            "previous": previous,
        }
        budget = _home_budget(conn, month, spending)

    net_worth = _home_net_worth(conn)
    plan = _saved_retirement(conn, comparisons=False)
    retirement = None
    if plan is not None:
        retirement = {
            "success_pct": plan.monte_carlo.success_pct if plan.monte_carlo else None,
            "runs": plan.monte_carlo.runs if plan.monte_carlo else None,
            "plan_end_year": plan.summary.plan_end_year,
        }
    return {
        "month": month,
        "net_worth": net_worth,
        "cash_flow": cash_flow,
        "budget": budget,
        "retirement": retirement,
        "attention": _home_attention(
            conn, last_full_month, net_worth and net_worth["as_of_month"], month
        ),
    }


# ---------------------------------------------------------------------------
# Cash flow (Spending tab)
# ---------------------------------------------------------------------------


def _cents(value: float) -> float:
    """`value` rounded to cents, never -0.0."""
    return round(value, 2) + 0.0


def _flow_figures(income: float, spending: float) -> dict:
    """Income and spending rounded to cents, and the net and savings rate that
    follow from the rounded values."""
    income, spending = _cents(income), _cents(spending)
    net = _cents(income - spending)
    return {
        "income": income,
        "spending": spending,
        "net": net,
        "savings_rate": round(100 * net / income, 1) + 0.0 if income > 0 else None,
    }


def _category_list(flow: _MonthFlow, kind: str) -> list[dict]:
    """Each category counted toward `kind` in the month, largest first."""
    sums, counts = flow.by_category[kind], flow.counts[kind]
    rows = [{"category": c, "amount": _cents(sums[c]), "count": counts[c]} for c in sums]
    rows.sort(key=lambda row: (-row["amount"], row["category"]))
    return rows


@app.get("/api/cashflow")
def cash_flow(
    month: Optional[str] = Query(
        None, pattern=_MONTH_PATTERN, description="Last month of the window, YYYY-MM"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Income, spending, net, and savings rate for each of the 12 months
    ending with `month`, by Home's rules, with their totals and the chosen
    month's income and spending by category. `month` defaults to Home's
    report month."""
    if month is None:
        month = _default_report_month(conn)
    if month is None:
        return {"month": None, "months": [], "totals": None, "categories": None}
    flows = _cash_flow_by_month(conn, month, 12)
    months = [
        {
            "month": m,
            **_flow_figures(flow.income, sum(flow.spending.values())),
            "has_transactions": flow.has_transactions,
        }
        for m, flow in list(flows.items())[:12]
    ]
    totals = _flow_figures(sum(e["income"] for e in months), sum(e["spending"] for e in months))
    return {
        "month": month,
        "months": months,
        "totals": totals,
        "categories": {kind: _category_list(flows[month], kind) for kind in (INCOME, SPENDING)},
    }


@app.get("/api/cashflow/transactions")
def cash_flow_transactions(
    month: str = Query(..., pattern=_MONTH_PATTERN, description="YYYY-MM"),
    kind: Literal["income", "spending"] = Query(...),
    category: str = Query(..., min_length=1),
    conn: sqlite3.Connection = Depends(get_db),
):
    """The transactions behind one category's figure in GET /api/cashflow,
    newest first, each with the amount it counts. `Uncategorized` includes
    transactions saved without a category."""
    start, end = _month_range(month)
    matches = [
        (r, counted)
        for r, counted in counted_transactions(conn, start, end)
        if counted is not None and counted.kind == kind and counted.category == category
    ]
    # Added in id order, as GET /api/cashflow adds them, so the totals match.
    total = _cents(sum(counted.amount for _, counted in matches))
    matches.sort(key=lambda match: (match[0]["date"], match[0]["id"]), reverse=True)
    return {
        "month": month,
        "kind": kind,
        "category": category,
        "total": total,
        "transactions": [
            {
                "id": r["id"],
                "date": r["date"],
                "description": r["description"],
                "account_name": r["account_name"],
                "amount": r["amount"],
                "category": r["category"],
                "counted": counted.amount + 0.0,
            }
            for r, counted in matches
        ],
    }


# ---------------------------------------------------------------------------
# Backup, restore, and printable plan report
# ---------------------------------------------------------------------------

_DB_MAINTENANCE_LOCK = threading.Lock()
_SQLITE_HEADER = b"SQLite format 3\x00"
MAX_RESTORE_BYTES = 100 * 1024 * 1024

_REQUIRED_RESTORE_SCHEMA: dict[str, tuple[str, ...]] = {
    "accounts": ("id", "name", "type"),
    "categories": ("id", "name", "is_income"),
    "transactions": ("id", "account_id", "date", "description", "amount"),
    "budgets": ("id", "category_id", "month", "amount"),
    "net_worth_snapshots": ("id", "month", "account_id", "balance"),
    "retirement_assumptions": ("id", "annual_return_pct"),
    "users": ("id", "username", "password_hash", "salt"),
    "sessions": ("token", "username", "expires_at"),
}

_PLAN_ASSUMPTION_FIELDS = (
    "annual_return_pct",
    "return_volatility_pct",
    "inflation_pct",
    "healthcare_inflation_pct",
    "retirement_spending_monthly",
    "other_income_monthly",
    "spending_pattern",
    "withdrawal_order",
    "guardrail_trigger_pct",
    "guardrail_cut_pct",
    "state_tax_rate_pct",
    "heir_tax_rate_pct",
    "capital_gains_tax_rate_pct",
    "taxable_cost_basis_pct",
    "rsu_vest_tax_rate_pct",
    "roth_conversion_strategy",
    "roth_conversion_bracket_pct",
    "roth_conversion_annual",
    "roth_conversion_stop_age",
    "include_rental_income",
    "rental_income_source",
    "rental_income_growth_pct",
    "rental_taxable_pct",
    "rental_income_end_age",
    "effective_rental_income_monthly_usd",
    "ltc_enabled",
    "ltc_annual_cost",
    "ltc_duration_years",
    "taxable_dividend_yield_pct",
    "senior_bonus_deduction_enabled",
    "bond_tent_enabled",
    "bond_tent_sleeve_type",
    "bond_tent_years_before",
    "bond_tent_years_after",
    "bond_tent_peak_shift_pct",
    "bond_tent_bond_return_pct",
    "bond_tent_tips_real_yield_pct",
    "bond_tent_bond_volatility_pct",
    "bond_tent_state_tax_exempt",
)

_PLAN_PERSON_FIELDS = (
    "name",
    "birth_year",
    "current_age",
    "retirement_age",
    "life_expectancy",
    "rmd_age",
    "contrib_pretax_monthly",
    "contrib_roth_monthly",
    "contrib_taxable_monthly",
    "ss_claim_age",
    "ss_monthly_benefit",
    "pre_medicare_health_monthly",
    "medicare_monthly",
)


def _active_db_path() -> Path:
    """Resolve the active DB path dynamically so test monkeypatches apply."""
    return Path(database.DB_PATH).resolve()


def _backups_dir(db_path: Path) -> Path:
    return db_path.parent / "backups"


def _unlink_if_exists(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _cleanup_sqlite_sidecars(path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        _unlink_if_exists(Path(f"{path}{suffix}"))


def _snapshot_db_to_file(src_path: Path, dst_path: Path) -> None:
    with (
        closing(sqlite3.connect(str(src_path))) as src_conn,
        closing(sqlite3.connect(str(dst_path))) as dst_conn,
    ):
        src_conn.backup(dst_conn)


def _next_safety_backup_path(backups_dir: Path, now_utc: datetime) -> Path:
    stamp = now_utc.strftime("%Y%m%d-%H%M%S")
    candidate = backups_dir / f"pre-restore-{stamp}Z.db"
    suffix = 1
    while candidate.exists():
        candidate = backups_dir / f"pre-restore-{stamp}-{suffix}Z.db"
        suffix += 1
    return candidate


def _validate_required_schema(conn: sqlite3.Connection) -> None:
    """Verify every required restore table and all of its required columns exist."""
    existing_tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    }
    missing_tables = [t for t in _REQUIRED_RESTORE_SCHEMA if t not in existing_tables]
    if missing_tables:
        raise HTTPException(
            status_code=400,
            detail=f"Uploaded database is missing required tables: {', '.join(missing_tables)}",
        )

    missing_columns_by_table: list[str] = []
    for table, required_cols in _REQUIRED_RESTORE_SCHEMA.items():
        actual_cols = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
        missing_cols = [c for c in required_cols if c not in actual_cols]
        if missing_cols:
            missing_columns_by_table.append(f"{table} ({', '.join(missing_cols)})")
    if missing_columns_by_table:
        raise HTTPException(
            status_code=400,
            detail=(
                "Uploaded database is missing required columns: "
                f"{'; '.join(missing_columns_by_table)}"
            ),
        )


def _validate_staged_sqlite(staged_path: Path) -> None:
    """Verify integrity, core tables/columns, and non-empty users on a staged DB."""
    try:
        with closing(sqlite3.connect(str(staged_path))) as conn:
            try:
                integrity_rows = conn.execute("PRAGMA integrity_check").fetchall()
            except sqlite3.DatabaseError:
                raise HTTPException(
                    status_code=400, detail="Uploaded database failed integrity check"
                )
            if integrity_rows != [("ok",)]:
                raise HTTPException(
                    status_code=400, detail="Uploaded database failed integrity check"
                )

            _validate_required_schema(conn)

            user_count = conn.execute(
                "SELECT COUNT(*) FROM users "
                "WHERE username IS NOT NULL AND LENGTH(TRIM(username)) > 0"
            ).fetchone()[0]
            if user_count < 1:
                raise HTTPException(
                    status_code=400, detail="Uploaded database contains no user accounts"
                )
    except sqlite3.DatabaseError:
        raise HTTPException(status_code=400, detail="Uploaded database failed integrity check")


@app.get("/api/backup")
def download_backup():
    """Stream an atomic online SQLite snapshot of the active database.

    Authentication is enforced by the global require_session HTTP middleware
    ("/api/backup" is not in _AUTH_EXEMPT_PATHS).
    """
    with tempfile.NamedTemporaryFile(prefix=".backup-", suffix=".db", delete=False) as tmp_file:
        tmp_path = Path(tmp_file.name)
    try:
        with _DB_MAINTENANCE_LOCK:
            _snapshot_db_to_file(_active_db_path(), tmp_path)
        payload = tmp_path.read_bytes()
    finally:
        _unlink_if_exists(tmp_path)
        _cleanup_sqlite_sidecars(tmp_path)

    utc_ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    return Response(
        content=payload,
        media_type="application/x-sqlite3",
        headers={
            "Content-Disposition": f'attachment; filename="hinds-finance-backup-{utc_ts}.db"',
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/restore")
async def restore_database(request: Request, response: Response):
    """Validate an uploaded SQLite backup and atomically replace the active DB.

    Authentication is enforced by the global require_session HTTP middleware
    ("/api/restore" is not in _AUTH_EXEMPT_PATHS), which populates
    request.state.username.

    Parses request.form() directly instead of FastAPI's Form(...) so an empty
    PIN string ("") reaches authenticate() and returns 403 rather than 422.
    """
    username = getattr(request.state, "username", None)
    if not isinstance(username, str) or not username.strip():
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        form = await request.form()
    except Exception:
        raise HTTPException(status_code=422, detail="Malformed multipart form data")
    staged_path: Optional[Path] = None
    try:
        upload = form.get("file")
        pin = form.get("pin")
        if not isinstance(upload, StarletteUploadFile) or not isinstance(pin, str):
            raise HTTPException(status_code=422, detail="Both file and pin are required")

        with closing(database.get_connection()) as auth_conn:
            pin_valid = authenticate(auth_conn, username, pin)
        if not pin_valid:
            raise HTTPException(status_code=403, detail="Invalid PIN")

        raw = await upload.read(MAX_RESTORE_BYTES + 1)
        if len(raw) > MAX_RESTORE_BYTES:
            raise HTTPException(status_code=413, detail="Uploaded file exceeds 100 MB limit")

        if not raw or not raw.startswith(_SQLITE_HEADER):
            raise HTTPException(
                status_code=400, detail="Uploaded file is not a valid SQLite database"
            )

        db_path = _active_db_path()
        db_dir = db_path.parent
        db_dir.mkdir(parents=True, exist_ok=True)
        fd, staged_name = tempfile.mkstemp(prefix=".restore-", suffix=".db", dir=str(db_dir))
        staged_path = Path(staged_name)
        with os.fdopen(fd, "wb") as staged_file:
            staged_file.write(raw)

        _validate_staged_sqlite(staged_path)

        with _DB_MAINTENANCE_LOCK:
            backups_dir = _backups_dir(db_path)
            backups_dir.mkdir(parents=True, exist_ok=True)
            safety_path = _next_safety_backup_path(backups_dir, datetime.now(timezone.utc))

            bk_fd, bk_tmp_name = tempfile.mkstemp(
                prefix=".safety-", suffix=".db", dir=str(backups_dir)
            )
            os.close(bk_fd)
            bk_tmp_path = Path(bk_tmp_name)
            try:
                _snapshot_db_to_file(db_path, bk_tmp_path)
                _cleanup_sqlite_sidecars(bk_tmp_path)
                os.replace(bk_tmp_path, safety_path)
            finally:
                _cleanup_sqlite_sidecars(bk_tmp_path)
                _unlink_if_exists(bk_tmp_path)

            _cleanup_sqlite_sidecars(staged_path)
            os.replace(staged_path, db_path)
            _cleanup_sqlite_sidecars(db_path)

            # _validate_staged_sqlite already enforced >= 1 valid user row before swap.
            # Run forward migrations via database module (conftest patches main.init_db)
            # with seed_users=False so env vars never inject new users on restore.
            database.init_db(seed_users=False)

            with closing(database.get_connection()) as restored_conn:
                counts = {
                    "accounts": restored_conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[
                        0
                    ],
                    "transactions": restored_conn.execute(
                        "SELECT COUNT(*) FROM transactions"
                    ).fetchone()[0],
                    "net_worth_snapshots": restored_conn.execute(
                        "SELECT COUNT(*) FROM net_worth_snapshots"
                    ).fetchone()[0],
                }
                has_user = (
                    restored_conn.execute(
                        "SELECT 1 FROM users WHERE username = ?", (username,)
                    ).fetchone()
                    is not None
                )
                if has_user:
                    token = create_session(restored_conn, username)
                    restored_conn.commit()
                    response.set_cookie(
                        key="session_token",
                        value=token,
                        httponly=True,
                        samesite="lax",
                        max_age=60 * 60 * 24 * 14,
                    )
                    session_preserved = True
                else:
                    response.delete_cookie("session_token")
                    session_preserved = False
    finally:
        if staged_path is not None:
            _cleanup_sqlite_sidecars(staged_path)
            _unlink_if_exists(staged_path)
        await form.close()

    return {
        "status": "restored",
        "safety_backup": safety_path.name,
        "session_preserved": session_preserved,
        "counts": counts,
    }


@app.get("/api/report/plan")
def get_plan_report(conn: sqlite3.Connection = Depends(get_db)):
    """Single consistent snapshot for the printable Financial Plan Summary Report.

    Authentication is enforced by the global require_session HTTP middleware
    ("/api/report/plan" is not in _AUTH_EXEMPT_PATHS).
    """
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rates = _fx_rate_map(conn)

    snap_rows = conn.execute(
        """
        SELECT n.account_id, n.month, n.balance, a.name AS account_name,
               a.type AS account_type, a.currency AS currency
        FROM net_worth_snapshots n
        JOIN accounts a ON a.id = n.account_id
        ORDER BY n.month, a.name
        """
    ).fetchall()
    converted_snaps = [_attach_fx_to_snapshot(row_to_dict(r), rates) for r in snap_rows]
    as_of_month = converted_snaps[-1]["month"] if converted_snaps else None
    latest_by_account: dict[int, dict] = {}
    for row in converted_snaps:
        latest_by_account[row["account_id"]] = row

    assets_total, liabilities_total, asset_totals_by_type = net_worth_totals(
        list(latest_by_account.values())
    )
    by_type = [{"type": t, "total": _cents(v)} for t, v in sorted(asset_totals_by_type.items())]
    if liabilities_total:
        by_type.append({"type": "liabilities", "total": _cents(-liabilities_total)})

    account_rows = conn.execute(
        "SELECT id, name, type, owner, beneficiary, tax_treatment, currency "
        "FROM accounts ORDER BY name"
    ).fetchall()
    accounts_out = []
    for a in account_rows:
        cur = a["currency"] or "USD"
        snap = latest_by_account.get(a["id"])
        accounts_out.append(
            {
                "id": a["id"],
                "name": a["name"],
                "type": a["type"],
                "owner": a["owner"],
                "beneficiary": a["beneficiary"],
                "tax_treatment": a["tax_treatment"],
                "currency": cur,
                "native_balance": _cents(snap["balance"]) if snap else None,
                "balance": _cents(snap["balance_usd"]) if snap else None,
                "net_worth_contribution": _cents(net_worth_value(snap)) if snap else None,
                "as_of_month": snap["month"] if snap else None,
                "is_liability": a["type"] in LIABILITY_TYPES,
                "needs_snapshot": snap is None,
            }
        )

    ret = _saved_retirement(conn, comparisons=False)
    retirement_out = None
    if ret is not None:
        ret_data = ret.model_dump()
        mc = ret.monte_carlo
        summary_out = {
            **ret_data["summary"],
            "monte_carlo_success_pct": mc.success_pct if mc else None,
            "monte_carlo_runs": mc.runs if mc else None,
        }
        retirement_out = {
            "updated_at": ret_data["updated_at"],
            "balances": {
                "current_balance": ret_data["current_balance"],
                "balance_derived": ret_data["balance_derived"],
                "pretax_total": ret_data["pretax_total"],
                "roth_total": ret_data["roth_total"],
                "taxable_investable_total": ret_data["taxable_investable_total"],
            },
            "summary": summary_out,
            "assumptions": {f: ret_data[f] for f in _PLAN_ASSUMPTION_FIELDS},
            "people": [{f: p[f] for f in _PLAN_PERSON_FIELDS} for p in ret_data["people"]],
            "life_events": ret_data["life_events"],
            "education_529_total": ret_data["education_529_total"],
        }

    return {
        "generated_at": generated_at,
        "net_worth": {
            "assets": round(assets_total, 2),
            "liabilities": round(liabilities_total, 2),
            "net_worth": round(assets_total - liabilities_total, 2),
            "as_of_month": as_of_month,
            "unvested_equity_value": _total_unvested_equity_value(conn),
            "by_type": by_type,
        },
        "accounts": accounts_out,
        "retirement": retirement_out,
    }


# ---------------------------------------------------------------------------
# Emergency Fund & Debt Paydown Trackers (Spec 028)
# ---------------------------------------------------------------------------

_MAX_PAYOFF_MONTHS = 1200


class TrackerSettingsPatch(BaseModel):
    monthly_spending_override: Optional[float] = None
    excluded_cash_account_ids: Optional[list[int]] = None
    excluded_account_ids: Optional[list[int]] = None
    include_credit_cards: Optional[bool] = None


class DebtOverridePut(BaseModel):
    apr_pct: Optional[float] = None
    monthly_payment: Optional[float] = None


def _month_index(ym: str) -> int:
    return int(ym[:4]) * 12 + (int(ym[5:7]) - 1)


def _load_tracker_settings(conn: sqlite3.Connection) -> tuple[Optional[float], bool, set[int]]:
    row = conn.execute(
        "SELECT monthly_spending_override, include_credit_cards FROM tracker_settings WHERE id = 1"
    ).fetchone()
    manual_override = (
        _cents(row["monthly_spending_override"])
        if row is not None and row["monthly_spending_override"] is not None
        else None
    )
    include_cc = bool(row["include_credit_cards"]) if row is not None else False
    excl_rows = conn.execute(
        """
        SELECT e.account_id
        FROM emergency_fund_exclusions e
        JOIN accounts a ON a.id = e.account_id
        WHERE a.type IN ('checking', 'savings')
        ORDER BY e.account_id ASC
        """
    ).fetchall()
    excluded_ids = {int(r["account_id"]) for r in excl_rows}
    return manual_override, include_cc, excluded_ids


def _compute_emergency_fund(
    conn: sqlite3.Connection,
    manual_monthly_spending: Optional[float],
    excluded_ids: set[int],
    as_of: Optional[date] = None,
) -> dict:
    rates = _fx_rate_map(conn)
    acct_rows = conn.execute(
        """
        SELECT id, name, type, owner, currency
        FROM accounts
        WHERE type IN ('checking', 'savings')
        ORDER BY name ASC
        """
    ).fetchall()
    snap_rows = conn.execute(
        """
        SELECT n.account_id, n.month, n.balance, a.currency AS currency
        FROM net_worth_snapshots n
        JOIN accounts a ON a.id = n.account_id
        WHERE a.type IN ('checking', 'savings')
        ORDER BY n.month ASC, a.name ASC
        """
    ).fetchall()

    latest_by_acct: dict[int, sqlite3.Row] = {}
    for s in snap_rows:
        latest_by_acct[int(s["account_id"])] = s

    cash_accounts = []
    cash_balance = 0.0
    for a in acct_rows:
        aid = int(a["id"])
        cur = a["currency"] or "USD"
        rate = rates.get(cur, 1.0)
        snap = latest_by_acct.get(aid)
        native_bal = _cents(float(snap["balance"])) if snap is not None else None
        bal = _convert_usd(float(snap["balance"]), cur, rates) if snap is not None else None
        month = str(snap["month"]) if snap is not None else None
        excluded = aid in excluded_ids
        cash_accounts.append(
            {
                "account_id": aid,
                "account_name": a["name"],
                "account_type": a["type"],
                "owner": a["owner"],
                "currency": cur,
                "fx_rate_to_usd": rate,
                "native_balance": native_bal,
                "balance": bal,
                "month": month,
                "needs_snapshot": snap is None,
                "excluded": excluded,
            }
        )
        if not excluded and bal is not None:
            cash_balance += bal
    cash_balance = _cents(cash_balance)

    # Carry-forward cash history over included accounts only (in USD).
    included_snaps = [s for s in snap_rows if int(s["account_id"]) not in excluded_ids]
    history = []
    if included_snaps:
        running_latest: dict[int, float] = {}
        i = 0
        n = len(included_snaps)
        while i < n:
            m = str(included_snaps[i]["month"])
            while i < n and str(included_snaps[i]["month"]) == m:
                snap_cur = included_snaps[i]["currency"] or "USD"
                running_latest[int(included_snaps[i]["account_id"])] = _convert_usd(
                    float(included_snaps[i]["balance"]), snap_cur, rates
                )
                i += 1
            history.append(
                {
                    "month": m,
                    "cash_balance": _cents(sum(running_latest.values())),
                }
            )

    today = as_of if as_of is not None else date.today()
    current_month = f"{today.year:04d}-{today.month:02d}"
    window_start = _shift_month(current_month, -6)
    window_end = _shift_month(current_month, -1)
    by_month, _ = spending_by_month(
        conn, f"{window_start}-01", f"{current_month}-01", count_rental_costs=False
    )
    auto_months_used = len(by_month)
    if auto_months_used > 0:
        raw_avg = sum(sum(cats.values()) for cats in by_month.values()) / auto_months_used
        avg_clean = _cents(raw_avg)
        auto_monthly_spending: Optional[float] = avg_clean if avg_clean > 0 else None
    else:
        auto_monthly_spending = None

    if manual_monthly_spending is not None:
        spending_source = "manual"
        effective_monthly_spending: Optional[float] = manual_monthly_spending
    elif auto_monthly_spending is not None:
        spending_source = "auto"
        effective_monthly_spending = auto_monthly_spending
    else:
        spending_source = "none"
        effective_monthly_spending = None

    if effective_monthly_spending is not None:
        target_3m: Optional[float] = _cents(effective_monthly_spending * 3)
        target_6m: Optional[float] = _cents(effective_monthly_spending * 6)
        months_of_runway: Optional[float] = (
            round(max(0.0, cash_balance) / effective_monthly_spending, 1) + 0.0
        )
        gap_3m: Optional[float] = _cents(cash_balance - target_3m)
        gap_6m: Optional[float] = _cents(cash_balance - target_6m)
        if cash_balance >= target_6m:
            status = "funded"
        elif cash_balance >= target_3m:
            status = "on_track"
        else:
            status = "under_target"
    else:
        target_3m = None
        target_6m = None
        months_of_runway = None
        gap_3m = None
        gap_6m = None
        status = "no_baseline"

    return {
        "cash_balance": cash_balance,
        "window_start": window_start,
        "window_end": window_end,
        "auto_months_used": auto_months_used,
        "auto_monthly_spending": auto_monthly_spending,
        "manual_monthly_spending": manual_monthly_spending,
        "effective_monthly_spending": effective_monthly_spending,
        "spending_source": spending_source,
        "target_3m": target_3m,
        "target_6m": target_6m,
        "months_of_runway": months_of_runway,
        "gap_3m": gap_3m,
        "gap_6m": gap_6m,
        "status": status,
        "accounts": cash_accounts,
        "history": history,
    }


def _compute_debt_paydown(conn: sqlite3.Connection, include_credit_cards: bool) -> dict:
    cc_count_row = conn.execute(
        "SELECT COUNT(*) AS c FROM accounts WHERE type = 'credit'"
    ).fetchone()
    credit_card_count = int(cc_count_row["c"]) if cc_count_row is not None else 0

    rates = _fx_rate_map(conn)
    if include_credit_cards:
        acct_rows = conn.execute(
            """
            SELECT id, name, type, owner, currency
            FROM accounts
            WHERE type IN ('loan', 'credit')
            ORDER BY name ASC
            """
        ).fetchall()
    else:
        acct_rows = conn.execute(
            """
            SELECT id, name, type, owner, currency
            FROM accounts
            WHERE type = 'loan'
            ORDER BY name ASC
            """
        ).fetchall()

    acct_ids = [int(a["id"]) for a in acct_rows]
    currency_by_acct = {int(a["id"]): (a["currency"] or "USD") for a in acct_rows}
    snaps_by_acct: dict[int, list[dict]] = {aid: [] for aid in acct_ids}
    native_latest_by_acct: dict[int, float] = {}
    cfg_by_acct: dict[int, tuple[Optional[float], Optional[float]]] = {}

    if acct_ids:
        placeholders = ",".join("?" for _ in acct_ids)
        snap_rows = conn.execute(
            f"""
            SELECT account_id, month, balance
            FROM net_worth_snapshots
            WHERE account_id IN ({placeholders})
            ORDER BY month ASC
            """,
            acct_ids,
        ).fetchall()
        for s in snap_rows:
            aid = int(s["account_id"])
            cur = currency_by_acct[aid]
            native_abs = _cents(abs(float(s["balance"])))
            native_latest_by_acct[aid] = native_abs
            snaps_by_acct[aid].append(
                {
                    "month": str(s["month"]),
                    "balance": _convert_usd(abs(float(s["balance"])), cur, rates),
                }
            )
        cfg_rows = conn.execute(
            f"""
            SELECT account_id, apr_pct, monthly_payment
            FROM debt_paydown_config
            WHERE account_id IN ({placeholders})
            """,
            acct_ids,
        ).fetchall()
        for c in cfg_rows:
            apr_val = float(c["apr_pct"]) if c["apr_pct"] is not None else None
            pmt_val = float(c["monthly_payment"]) if c["monthly_payment"] is not None else None
            cfg_by_acct[int(c["account_id"])] = (apr_val, pmt_val)

    debts = []
    for a in acct_rows:
        aid = int(a["id"])
        history = snaps_by_acct[aid]
        needs_snapshot = len(history) == 0
        current_balance = history[-1]["balance"] if history else None
        latest_month = history[-1]["month"] if history else None

        # Observed historical pace (always computed when >= 2 snapshots exist).
        raw_reduction: Optional[float] = None
        observed_monthly_reduction: Optional[float] = None
        pace_months_span: Optional[int] = None
        if len(history) >= 2 and latest_month is not None:
            cutoff = _shift_month(latest_month, -6)
            recent = [p for p in history if p["month"] >= cutoff]
            if len(recent) < 2:
                recent = history[-2:]
            pace_months_span = _month_index(recent[-1]["month"]) - _month_index(recent[0]["month"])
            raw_reduction = (recent[0]["balance"] - recent[-1]["balance"]) / pace_months_span
            observed_monthly_reduction = _cents(raw_reduction)

        cfg_apr, cfg_pmt = cfg_by_acct.get(aid, (None, None))
        has_override = cfg_apr is not None and cfg_pmt is not None
        projection_mode = "amortization" if has_override else "pace"
        override = {"apr_pct": cfg_apr, "monthly_payment": cfg_pmt}

        months_to_payoff: Optional[int] = None
        estimated_payoff_month: Optional[str] = None
        estimated_total_interest: Optional[float] = None
        min_monthly_interest: Optional[float] = None

        if needs_snapshot or current_balance is None or latest_month is None:
            status = "insufficient_data"
        elif current_balance == 0.0:
            status = "paid_off"
            months_to_payoff = 0
            estimated_payoff_month = latest_month
            if has_override:
                estimated_total_interest = 0.0
                min_monthly_interest = 0.0
        elif has_override:
            assert cfg_apr is not None and cfg_pmt is not None
            r = (cfg_apr / 100.0) / 12.0
            min_monthly_interest = _cents(current_balance * r)
            if r > 0 and cfg_pmt <= current_balance * r:
                status = "payment_too_low"
            else:
                bal = current_balance
                tot_interest = 0.0
                months = 0
                while months < _MAX_PAYOFF_MONTHS and bal > 1e-9:
                    interest = bal * r
                    principal = cfg_pmt - interest
                    tot_interest += interest
                    months += 1
                    if principal >= bal - 1e-9:
                        bal = 0.0
                        break
                    bal -= principal
                if bal > 1e-9:
                    status = "over_100_years"
                else:
                    status = "paydown"
                    months_to_payoff = months
                    estimated_payoff_month = _shift_month(latest_month, months)
                    estimated_total_interest = _cents(tot_interest)
        else:
            if len(history) < 2 or raw_reduction is None or observed_monthly_reduction is None:
                status = "insufficient_data"
            elif raw_reduction <= 0 or observed_monthly_reduction <= 0:
                status = "flat_or_growing"
            else:
                months = max(1, int(math.ceil(current_balance / raw_reduction - 1e-9)))
                if months > _MAX_PAYOFF_MONTHS:
                    status = "over_100_years"
                else:
                    status = "paydown"
                    months_to_payoff = months
                    estimated_payoff_month = _shift_month(latest_month, months)

        debts.append(
            {
                "account_id": aid,
                "account_name": a["name"],
                "account_type": a["type"],
                "owner": a["owner"],
                "currency": currency_by_acct[aid],
                "fx_rate_to_usd": rates.get(currency_by_acct[aid], 1.0),
                "native_balance": native_latest_by_acct.get(aid),
                "needs_snapshot": needs_snapshot,
                "current_balance": current_balance,
                "latest_month": latest_month,
                "history": history,
                "observed_monthly_reduction": observed_monthly_reduction,
                "pace_months_span": pace_months_span,
                "override": override,
                "projection_mode": projection_mode,
                "status": status,
                "months_to_payoff": months_to_payoff,
                "estimated_payoff_month": estimated_payoff_month,
                "estimated_total_interest": estimated_total_interest,
                "min_monthly_interest": min_monthly_interest,
            }
        )

    debts.sort(
        key=lambda d: (
            d["needs_snapshot"],
            -(d["current_balance"] or 0.0),
            d["account_name"].lower(),
        )
    )
    total_debt = _cents(
        sum(d["current_balance"] for d in debts if d["current_balance"] is not None)
    )

    return {
        "include_credit_cards": include_credit_cards,
        "total_debt": total_debt,
        "credit_card_count": credit_card_count,
        "debts": debts,
    }


@app.get("/api/networth/trackers")
def get_networth_trackers(
    include_credit_cards: Optional[bool] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
):
    manual_override, persisted_include_cc, excluded_ids = _load_tracker_settings(conn)
    effective_include_cc = (
        include_credit_cards if include_credit_cards is not None else persisted_include_cc
    )
    return {
        "emergency_fund": _compute_emergency_fund(conn, manual_override, excluded_ids),
        "debt_paydown": _compute_debt_paydown(conn, effective_include_cc),
    }


@app.patch("/api/networth/trackers/settings")
def patch_networth_tracker_settings(
    payload: TrackerSettingsPatch,
    conn: sqlite3.Connection = Depends(get_db),
):
    fields = payload.model_fields_set
    manual_override, include_cc, _ = _load_tracker_settings(conn)
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()

    if "monthly_spending_override" in fields:
        val = payload.monthly_spending_override
        if val is not None:
            if not math.isfinite(val) or _cents(val) <= 0:
                raise HTTPException(
                    status_code=422,
                    detail="monthly_spending_override must be a finite number at least $0.01",
                )
            manual_override = _cents(val)
        else:
            manual_override = None

    if "include_credit_cards" in fields:
        if payload.include_credit_cards is None:
            raise HTTPException(
                status_code=422,
                detail="include_credit_cards must be a boolean",
            )
        include_cc = payload.include_credit_cards

    if "excluded_cash_account_ids" in fields or "excluded_account_ids" in fields:
        raw_excluded = (
            payload.excluded_cash_account_ids
            if "excluded_cash_account_ids" in fields
            else payload.excluded_account_ids
        )
        if raw_excluded is None:
            raise HTTPException(
                status_code=422,
                detail="excluded_cash_account_ids must be a list of account IDs",
            )
        deduped_ids = sorted(set(raw_excluded))
        if deduped_ids:
            placeholders = ",".join("?" for _ in deduped_ids)
            found_rows = conn.execute(
                f"SELECT id, type FROM accounts WHERE id IN ({placeholders})",
                deduped_ids,
            ).fetchall()
            found_map = {int(r["id"]): r["type"] for r in found_rows}
            for aid in deduped_ids:
                if aid not in found_map:
                    raise HTTPException(status_code=404, detail=f"Account {aid} not found")
                if found_map[aid] not in ("checking", "savings"):
                    raise HTTPException(
                        status_code=422,
                        detail=f"Account {aid} must be checking or savings",
                    )
        conn.execute("DELETE FROM emergency_fund_exclusions")
        conn.executemany(
            "INSERT INTO emergency_fund_exclusions (account_id) VALUES (?)",
            [(aid,) for aid in deduped_ids],
        )

    if "monthly_spending_override" in fields or "include_credit_cards" in fields:
        conn.execute(
            """
            INSERT INTO tracker_settings (id, monthly_spending_override, include_credit_cards, updated_at)
            VALUES (1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                monthly_spending_override = excluded.monthly_spending_override,
                include_credit_cards = excluded.include_credit_cards,
                updated_at = excluded.updated_at
            """,
            (manual_override, 1 if include_cc else 0, now),
        )

    final_override, final_include_cc, final_excluded_ids = _load_tracker_settings(conn)
    return {
        "monthly_spending_override": final_override,
        "excluded_cash_account_ids": sorted(final_excluded_ids),
        "include_credit_cards": final_include_cc,
    }


@app.put("/api/networth/trackers/debts/{account_id}")
def put_debt_paydown_override(
    account_id: int,
    payload: DebtOverridePut,
    conn: sqlite3.Connection = Depends(get_db),
):
    acct = conn.execute("SELECT id, type FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if acct is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if acct["type"] not in ("loan", "credit"):
        raise HTTPException(
            status_code=422,
            detail="Account must be a loan or credit account",
        )

    apr = payload.apr_pct
    pmt = payload.monthly_payment
    if apr is None and pmt is None:
        conn.execute("DELETE FROM debt_paydown_config WHERE account_id = ?", (account_id,))
        return {"account_id": account_id, "apr_pct": None, "monthly_payment": None}
    if apr is None or pmt is None:
        raise HTTPException(
            status_code=422,
            detail="Both apr_pct and monthly_payment must be provided together (or both null to clear)",
        )
    if not math.isfinite(apr) or apr < 0 or apr > 100:
        raise HTTPException(
            status_code=422,
            detail="apr_pct must be a finite number between 0 and 100",
        )
    if not math.isfinite(pmt) or _cents(pmt) <= 0:
        raise HTTPException(
            status_code=422,
            detail="monthly_payment must be a finite number at least $0.01",
        )

    apr_clean = round(apr, 4) + 0.0
    pmt_clean = _cents(pmt)
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    conn.execute(
        """
        INSERT INTO debt_paydown_config (account_id, apr_pct, monthly_payment, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(account_id) DO UPDATE SET
            apr_pct = excluded.apr_pct,
            monthly_payment = excluded.monthly_payment,
            updated_at = excluded.updated_at
        """,
        (account_id, apr_clean, pmt_clean, now),
    )
    return {"account_id": account_id, "apr_pct": apr_clean, "monthly_payment": pmt_clean}


# ---------------------------------------------------------------------------
# Recurring charges & subscriptions (Spec 027)
# ---------------------------------------------------------------------------

_RECURRING_STRIP_CHARS = " -*/,:;#._"
_RECURRING_NOISE_PATTERNS = (
    # ISO dates
    re.compile(r"(?:[\s,\-/]+|^)\d{4}[-/]\d{1,2}[-/]\d{1,2}\b"),
    # US dates with year
    re.compile(r"(?:[\s,\-/]+|^)\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b"),
    # Trailing short MM/DD date
    re.compile(r"(?:\s+on)?[\s,\-]+\d{1,2}/\d{1,2}$"),
    # Trailing month-name date
    re.compile(
        r"(?:[\s,\-]+)(?:jan|january|feb|february|mar|march|apr|april|may|jun|june|"
        r"jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)"
        r"\.?\s+(?:\d{1,2}(?:,?\s+\d{2,4})?|\d{4})$"
    ),
    # Card / account suffixes
    re.compile(r"\b(?:card|acct|account)\s*(?:no\.?|num\.?|#)?\s*(?:x+|\*+)?\d{4}\b"),
    re.compile(r"\bending\s+(?:in\s+)?\d{4}\b"),
    re.compile(r"(?:\*{2,}|x{2,})\d{3,4}\b"),
    re.compile(r"\bx\d{4}\b"),
    # Asterisk reference codes containing at least one digit
    re.compile(r"\s*\*[a-z0-9-]*\d[a-z0-9-]*\b"),
    # Labeled store/reference/invoice/order/id numbers
    re.compile(
        r"\b(?:store|str|loc|location|branch|ref|reference|conf|confirmation|"
        r"inv|invoice|order|ord|txn|trans|id|no|num)\.?\s*#?\s*[a-z0-9-]*\d[a-z0-9-]*\b"
    ),
    # Hash-prefixed numbers
    re.compile(r"#\s*[a-z0-9-]*\d[a-z0-9-]*\b"),
    # Trailing standalone 4+ digit reference tokens
    re.compile(r"(?:[\s\-/]+)\d{4,}$"),
)


def normalize_merchant_key(description: str) -> str:
    """Normalize a transaction description into a stable lowercase merchant key."""
    raw = " ".join((description or "").lower().split())
    if not raw:
        return ""
    cleaned = raw
    for _ in range(5):
        prev = cleaned
        for pattern in _RECURRING_NOISE_PATTERNS:
            cleaned = pattern.sub(" ", cleaned)
        cleaned = " ".join(cleaned.split()).strip(_RECURRING_STRIP_CHARS)
        if cleaned == prev:
            break
    return cleaned if cleaned else raw


def format_merchant_name(key: str) -> str:
    """Capitalize the first character of each space-separated token in a merchant key."""
    return " ".join(w[0].upper() + w[1:] for w in key.split(" ") if w)


class RecurringPriceChangeOut(BaseModel):
    prior_amount: float
    current_amount: float
    delta_amount: float
    delta_pct: float
    annual_impact: float


class RecurringSeriesOut(BaseModel):
    merchant_key: str
    merchant_name: str
    cadence: Literal["monthly", "yearly"]
    amount_type: Literal["fixed", "variable"]
    latest_amount: float
    monthly_equivalent: float
    annualized_cost: float
    first_charge_date: str
    last_charge_date: str
    occurrence_count: int
    category: str
    account_name: str
    is_new: bool
    price_change: Optional[RecurringPriceChangeOut] = None


class RecurringDismissedItemOut(BaseModel):
    merchant_key: str
    merchant_name: str
    dismissed_at: str
    cadence: Optional[str] = None
    latest_amount: Optional[float] = None
    annualized_cost: Optional[float] = None
    last_charge_date: Optional[str] = None


class RecurringSpendingOut(BaseModel):
    as_of_date: Optional[str]
    total_monthly_equivalent: float
    total_yearly_cost: float
    active_count: int
    fixed_count: int
    variable_count: int
    new_count: int
    price_change_count: int
    dismissed_count: int
    series: list[RecurringSeriesOut]
    dismissed: list[RecurringDismissedItemOut]


class RecurringDismissIn(BaseModel):
    merchant_key: str
    merchant_name: Optional[str] = None


class RecurringDismissedOut(BaseModel):
    merchant_key: str
    merchant_name: str
    dismissed_at: str


class _RecurringCharge(NamedTuple):
    tx_date: date
    tx_id: int
    amount: float
    category: str
    account_name: str


def _trailing_cadence_run(
    rows: list[_RecurringCharge], min_gap: int, max_gap: int
) -> list[_RecurringCharge]:
    """Return the maximal contiguous trailing run whose adjacent gaps lie in [min_gap, max_gap]."""
    run = [rows[-1]]
    for idx in range(len(rows) - 2, -1, -1):
        gap = (run[-1].tx_date - rows[idx].tx_date).days
        if min_gap <= gap <= max_gap:
            run.append(rows[idx])
        else:
            break
    run.reverse()
    return run


def _detect_recurring_series(conn: sqlite3.Connection) -> tuple[Optional[date], list[dict]]:
    income_categories = _income_categories(conn)
    rates = _fx_rate_map(conn)
    db_rows = conn.execute(
        f"""
        SELECT t.id, t.date, t.description, t.amount, t.category,
               a.type AS account_type, a.name AS account_name, a.currency AS currency
        FROM transactions t JOIN accounts a ON a.id = t.account_id
        WHERE a.type IN {_BANK_TYPES_SQL}
        ORDER BY t.id
        """
    ).fetchall()

    grouped: dict[str, list[_RecurringCharge]] = {}
    as_of_date: Optional[date] = None

    for r in db_rows:
        counted = classify_transaction(
            r["account_type"],
            _convert_usd(r["amount"], r["currency"] or "USD", rates),
            r["category"],
            r["description"],
            income_categories,
            count_rental_costs=True,
        )
        if counted is None or counted.kind != SPENDING or counted.amount <= 0:
            continue
        raw_date = (r["date"] or "")[:10]
        try:
            tx_date = date.fromisoformat(raw_date)
        except ValueError:
            continue
        key = normalize_merchant_key(r["description"] or "")
        if not key:
            continue
        if as_of_date is None or tx_date > as_of_date:
            as_of_date = tx_date
        category = counted.category or UNCATEGORIZED
        grouped.setdefault(key, []).append(
            _RecurringCharge(tx_date, r["id"], counted.amount, category, r["account_name"])
        )

    if as_of_date is None:
        return None, []

    detected: list[dict] = []
    for key, rows in grouped.items():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda c: (c.tx_date, c.tx_id))

        cadence: Optional[Literal["monthly", "yearly"]] = None
        run: list[_RecurringCharge] = []

        m_run = _trailing_cadence_run(rows, 25, 35)
        if (as_of_date - m_run[-1].tx_date).days <= 45 and (
            len(m_run) >= 3 or (len(m_run) == 2 and (as_of_date - m_run[1].tx_date).days <= 60)
        ):
            cadence = "monthly"
            run = m_run
        else:
            y_run = _trailing_cadence_run(rows, 350, 380)
            if len(y_run) >= 2 and (as_of_date - y_run[-1].tx_date).days <= 400:
                cadence = "yearly"
                run = y_run

        if cadence is None:
            continue

        latest_amount = round(run[-1].amount, 2)
        prior_amounts = [c.amount for c in run[:-1]]
        prior_amount = round(statistics.median(prior_amounts[-3:]), 2)
        latest_cents = round(latest_amount * 100)
        prior_cents = round(prior_amount * 100)
        delta_cents = latest_cents - prior_cents

        price_change: Optional[dict] = None
        if prior_cents > 0 and delta_cents >= 100 and delta_cents * 100 >= prior_cents * 5:
            delta_amount = round(delta_cents / 100.0, 2)
            delta_pct = round((delta_cents / prior_cents) * 100.0, 1)
            annual_impact = round(delta_amount * 12, 2) if cadence == "monthly" else delta_amount
            price_change = {
                "prior_amount": prior_amount,
                "current_amount": latest_amount,
                "delta_amount": delta_amount,
                "delta_pct": delta_pct,
                "annual_impact": annual_impact,
            }

        spread_vals = (
            prior_amounts
            if (price_change is not None and len(run) >= 3)
            else [c.amount for c in run]
        )
        spread_cents = round(max(spread_vals) * 100) - round(min(spread_vals) * 100)
        median_half_cents = round(statistics.median(spread_vals) * 200)
        amount_type: Literal["fixed", "variable"] = (
            "fixed" if spread_cents * 20 <= median_half_cents else "variable"
        )

        if cadence == "monthly":
            monthly_equivalent = latest_amount
            annualized_cost = round(latest_amount * 12, 2)
        else:
            monthly_equivalent = round(latest_amount / 12.0, 2)
            annualized_cost = latest_amount

        detected.append(
            {
                "merchant_key": key,
                "merchant_name": format_merchant_name(key),
                "cadence": cadence,
                "amount_type": amount_type,
                "latest_amount": latest_amount,
                "monthly_equivalent": monthly_equivalent,
                "annualized_cost": annualized_cost,
                "first_charge_date": run[0].tx_date.isoformat(),
                "last_charge_date": run[-1].tx_date.isoformat(),
                "occurrence_count": len(run),
                "category": run[-1].category,
                "account_name": run[-1].account_name,
                "is_new": (as_of_date - run[1].tx_date).days <= 60,
                "price_change": price_change,
            }
        )

    return as_of_date, detected


@app.get("/api/spending/recurring", response_model=RecurringSpendingOut)
def get_spending_recurring(conn: sqlite3.Connection = Depends(get_db)):
    """Detect active monthly/yearly recurring charges and return summary KPIs and dismissed list."""
    as_of_date, detected = _detect_recurring_series(conn)
    detected_by_key = {s["merchant_key"]: s for s in detected}

    dismissed_rows = conn.execute(
        """
        SELECT merchant_key, merchant_name, dismissed_at
        FROM recurring_dismissed_merchants
        ORDER BY dismissed_at DESC, merchant_key ASC
        """
    ).fetchall()
    dismissed_keys = {r["merchant_key"] for r in dismissed_rows}

    series = sorted(
        (s for s in detected if s["merchant_key"] not in dismissed_keys),
        key=lambda s: (-s["annualized_cost"], s["merchant_key"]),
    )

    dismissed = []
    for r in dismissed_rows:
        match = detected_by_key.get(r["merchant_key"])
        dismissed.append(
            {
                "merchant_key": r["merchant_key"],
                "merchant_name": r["merchant_name"],
                "dismissed_at": r["dismissed_at"],
                "cadence": match["cadence"] if match else None,
                "latest_amount": match["latest_amount"] if match else None,
                "annualized_cost": match["annualized_cost"] if match else None,
                "last_charge_date": match["last_charge_date"] if match else None,
            }
        )

    total_yearly_cost = round(sum(s["annualized_cost"] for s in series), 2)
    total_monthly_equivalent = round(total_yearly_cost / 12.0, 2)

    return {
        "as_of_date": as_of_date.isoformat() if as_of_date else None,
        "total_monthly_equivalent": total_monthly_equivalent,
        "total_yearly_cost": total_yearly_cost,
        "active_count": len(series),
        "fixed_count": sum(1 for s in series if s["amount_type"] == "fixed"),
        "variable_count": sum(1 for s in series if s["amount_type"] == "variable"),
        "new_count": sum(1 for s in series if s["is_new"]),
        "price_change_count": sum(1 for s in series if s["price_change"] is not None),
        "dismissed_count": len(dismissed),
        "series": series,
        "dismissed": dismissed,
    }


@app.post("/api/spending/recurring/dismiss", response_model=RecurringDismissedOut)
def dismiss_recurring_merchant(
    body: RecurringDismissIn, conn: sqlite3.Connection = Depends(get_db)
):
    """Persistently dismiss a merchant key from active recurring charges."""
    normalized_key = normalize_merchant_key(body.merchant_key)
    if not normalized_key:
        raise HTTPException(status_code=422, detail="merchant_key must not be empty")
    merchant_name = (body.merchant_name or "").strip() or format_merchant_name(normalized_key)
    dismissed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        """
        INSERT INTO recurring_dismissed_merchants (merchant_key, merchant_name, dismissed_at)
        VALUES (?, ?, ?)
        ON CONFLICT(merchant_key) DO UPDATE SET
            merchant_name = excluded.merchant_name,
            dismissed_at = excluded.dismissed_at
        """,
        (normalized_key, merchant_name, dismissed_at),
    )
    return {
        "merchant_key": normalized_key,
        "merchant_name": merchant_name,
        "dismissed_at": dismissed_at,
    }


@app.delete("/api/spending/recurring/dismiss")
def restore_recurring_merchant(
    merchant_key: str = Query(...), conn: sqlite3.Connection = Depends(get_db)
):
    """Restore a previously dismissed merchant key to active recurring charges."""
    normalized_key = normalize_merchant_key(merchant_key)
    if not normalized_key:
        raise HTTPException(status_code=422, detail="merchant_key must not be empty")
    cursor = conn.execute(
        "DELETE FROM recurring_dismissed_merchants WHERE merchant_key = ?",
        (normalized_key,),
    )
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="Dismissed merchant not found")
    return {"status": "ok", "merchant_key": normalized_key}


# ---------------------------------------------------------------------------
# Monthly check-in checklist (Spec 018)
# ---------------------------------------------------------------------------

_CHECKIN_BANK_TYPES = {"checking", "savings", "credit"}
_AS_OF_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class CheckinSkipIn(BaseModel):
    skipped: bool


class CheckinDismissalIn(BaseModel):
    month: str = Field(..., pattern=_MONTH_PATTERN)
    dismissed: bool


def _parse_checkin_as_of(as_of: Optional[str]) -> date:
    """Validate optional YYYY-MM-DD as_of query param; default to local today."""
    if as_of is None:
        return date.today()
    if not _AS_OF_DATE_RE.fullmatch(as_of):
        raise HTTPException(status_code=422, detail="as_of must be YYYY-MM-DD")
    try:
        return date.fromisoformat(as_of)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="as_of must be a valid calendar date") from exc


@app.get("/api/checkin")
def get_checkin(
    month: Optional[str] = Query(None, pattern=_MONTH_PATTERN),
    as_of: Optional[str] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
):
    today = _parse_checkin_as_of(as_of)
    current_month = f"{today.year:04d}-{today.month:02d}"
    last_month = _shift_month(current_month, -1)
    default_month = last_month if today.day <= 7 else current_month
    target_month = month if month is not None else default_month
    m_start, m_end = _month_range(target_month)

    rates = _fx_rate_map(conn)
    account_rows = conn.execute(
        "SELECT id, name, type, owner, beneficiary, currency FROM accounts ORDER BY name, id"
    ).fetchall()
    skipped_ids = {
        int(row["account_id"])
        for row in conn.execute("SELECT account_id FROM checkin_skips").fetchall()
    }
    dismissed = (
        conn.execute("SELECT 1 FROM checkin_dismissals WHERE month = ?", (target_month,)).fetchone()
        is not None
    )

    tx_counts = {
        int(row["account_id"]): int(row["cnt"])
        for row in conn.execute(
            """
            SELECT account_id, COUNT(*) AS cnt
            FROM transactions
            WHERE date >= ? AND date < ?
            GROUP BY account_id
            """,
            (m_start, m_end),
        ).fetchall()
    }
    target_month_uncat = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM transactions
            WHERE date >= ? AND date < ?
              AND COALESCE(category, '') IN ('', 'Uncategorized')
            """,
            (m_start, m_end),
        ).fetchone()[0]
    )
    overall_uncat = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM transactions
            WHERE COALESCE(category, '') IN ('', 'Uncategorized')
            """
        ).fetchone()[0]
    )

    target_balances = {
        int(row["account_id"])
        for row in conn.execute(
            "SELECT account_id FROM net_worth_snapshots WHERE month = ?",
            (target_month,),
        ).fetchall()
    }
    latest_snaps = {
        int(row["account_id"]): row
        for row in conn.execute(
            """
            SELECT s.account_id, s.month, s.balance
            FROM net_worth_snapshots s
            INNER JOIN (
                SELECT account_id, MAX(month) AS max_month
                FROM net_worth_snapshots
                GROUP BY account_id
            ) latest ON latest.account_id = s.account_id AND latest.max_month = s.month
            """
        ).fetchall()
    }

    accounts_out: list[dict[str, object]] = []
    statements_done = 0
    statements_total = 0
    balances_done = 0
    balances_total = 0
    skipped_accounts_count = 0

    for acct in account_rows:
        acct_id = int(acct["id"])
        acct_type = str(acct["type"])
        acct_cur = acct["currency"] or "USD"
        is_skipped = acct_id in skipped_ids
        requires_statement = acct_type in _CHECKIN_BANK_TYPES
        tx_count = tx_counts.get(acct_id, 0)
        has_statement: Optional[bool] = (tx_count > 0) if requires_statement else None
        has_balance = acct_id in target_balances

        snap = latest_snaps.get(acct_id)
        if snap is not None:
            latest_balance_month: Optional[str] = str(snap["month"])
            latest_balance = _display_balance(
                {"balance_usd": _convert_usd(float(snap["balance"]), acct_cur, rates)},
                acct_type in LIABILITY_TYPES,
            )
            balance_age_days: Optional[int] = max(
                0, (today - _month_end(latest_balance_month)).days
            )
            if balance_age_days <= 30:
                balance_age_status = "fresh"
            elif balance_age_days <= 60:
                balance_age_status = "aging"
            else:
                balance_age_status = "stale"
        else:
            latest_balance_month = None
            latest_balance = None
            balance_age_days = None
            balance_age_status = "missing"

        if is_skipped:
            skipped_accounts_count += 1
        else:
            if requires_statement:
                statements_total += 1
                if has_statement:
                    statements_done += 1
            balances_total += 1
            if has_balance:
                balances_done += 1

        accounts_out.append(
            {
                "account_id": acct_id,
                "account_name": str(acct["name"]),
                "account_type": acct_type,
                "owner": acct["owner"],
                "beneficiary": acct["beneficiary"],
                "skipped": is_skipped,
                "requires_statement": requires_statement,
                "has_statement": has_statement,
                "transaction_count": tx_count,
                "has_balance": has_balance,
                "latest_balance_month": latest_balance_month,
                "latest_balance": latest_balance,
                "balance_age_days": balance_age_days,
                "balance_age_status": balance_age_status,
            }
        )

    categorization_active = sum(tx_counts.values()) > 0
    categorization_done = target_month_uncat == 0
    total_items = statements_total + balances_total + (1 if categorization_active else 0)
    completed_items = (
        statements_done
        + balances_done
        + (1 if (categorization_active and categorization_done) else 0)
    )
    all_caught_up = len(accounts_out) > 0 and completed_items == total_items
    if not accounts_out:
        completion_pct = 0
    elif completed_items == total_items:
        completion_pct = 100
    else:
        completion_pct = min(99, int(round(100 * completed_items / total_items)))

    return {
        "as_of_date": today.isoformat(),
        "current_month": current_month,
        "last_month": last_month,
        "default_month": default_month,
        "target_month": target_month,
        "dismissed": dismissed,
        "all_caught_up": all_caught_up,
        "summary": {
            "completed_items": completed_items,
            "total_items": total_items,
            "completion_pct": completion_pct,
            "statements_done": statements_done,
            "statements_total": statements_total,
            "balances_done": balances_done,
            "balances_total": balances_total,
            "skipped_accounts_count": skipped_accounts_count,
            "categorization_active": categorization_active,
            "categorization_done": categorization_done,
        },
        "uncategorized": {
            "target_month_count": target_month_uncat,
            "overall_count": overall_uncat,
        },
        "accounts": accounts_out,
    }


@app.put("/api/checkin/skips/{account_id}")
def put_checkin_skip(
    account_id: int,
    payload: CheckinSkipIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    acct = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if acct is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if payload.skipped:
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        conn.execute(
            """
            INSERT INTO checkin_skips (account_id, skipped_at)
            VALUES (?, ?)
            ON CONFLICT(account_id) DO UPDATE SET skipped_at = excluded.skipped_at
            """,
            (account_id, now),
        )
    else:
        conn.execute("DELETE FROM checkin_skips WHERE account_id = ?", (account_id,))
    return {"account_id": account_id, "skipped": payload.skipped}


@app.put("/api/checkin/dismissal")
def put_checkin_dismissal(
    payload: CheckinDismissalIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    if payload.dismissed:
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        conn.execute(
            """
            INSERT INTO checkin_dismissals (month, dismissed_at)
            VALUES (?, ?)
            ON CONFLICT(month) DO UPDATE SET dismissed_at = excluded.dismissed_at
            """,
            (payload.month, now),
        )
    else:
        conn.execute("DELETE FROM checkin_dismissals WHERE month = ?", (payload.month,))
    return {"month": payload.month, "dismissed": payload.dismissed}


# ---------------------------------------------------------------------------
# Spec 022: Plan Coach (automatic checks and suggestions)
# ---------------------------------------------------------------------------

_IRS_401K_LIMIT_2026 = 24_500.0
_IRS_401K_CATCHUP_50_2026 = 8_000.0
_IRS_401K_CATCHUP_60_63_2026 = 11_250.0
_IRS_IRA_LIMIT_2026 = 7_500.0
_IRS_IRA_CATCHUP_50_2026 = 1_100.0

_COACH_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_COACH_RULE_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_:-]{0,119}$")
_COACH_401K_NAME_RE = re.compile(r"401|403|457|\btsp\b", re.I)

_COACH_DOMAIN_LABELS: dict[str, str] = {
    "retirement_tax": "Retirement & Tax",
    "investments": "Investments",
    "cash_flow": "Cash Flow & Budget",
    "debt": "Debt",
}
_COACH_DOMAIN_ORDER: dict[str, int] = {
    "retirement_tax": 0,
    "investments": 1,
    "cash_flow": 2,
    "debt": 3,
}
_COACH_SEVERITY_RANK: dict[str, int] = {
    "action": 0,
    "opportunity": 1,
    "info": 2,
}
_COACH_SEVERITY_LABEL: dict[str, Literal["Action", "Opportunity", "Info"]] = {
    "action": "Action",
    "opportunity": "Opportunity",
    "info": "Info",
}

_MUNI_SYMBOLS = {
    "MUB",
    "VTEB",
    "VTEAX",
    "TFI",
    "HYD",
    "SUB",
    "VWITX",
    "VMLTX",
    "SHM",
}
_MUNI_KEYWORDS = ("municipal", "muni ", "tax-exempt", "tax exempt")

_CASH_EQUIV_SYMBOLS = {
    "VMFXX",
    "SPAXX",
    "FDRXX",
    "SWVXX",
    "SPRXX",
    "VUSXX",
    "FZFXX",
    "SNSXX",
    "CORE",
    "CASH",
    "USD",
    "MMF",
    "FCASH",
    "QACDS",
}
_CASH_EQUIV_KEYWORDS = (
    "money market",
    "settlement fund",
    "cash sweep",
    "federal money",
    "treasury money",
)

_TAX_INEFFICIENT_FUND_SYMBOLS = {
    # Bonds
    "BND",
    "AGG",
    "VBTLX",
    "FXNAX",
    "FTBFX",
    "SCHZ",
    "TLT",
    "IEF",
    "SHY",
    "TIP",
    "VTIP",
    "SCHP",
    "LQD",
    "HYG",
    "JNK",
    "VCIT",
    "VCSH",
    "BSV",
    "BIV",
    "BLV",
    "BNDX",
    "PIMIX",
    "DODIX",
    "SGOV",
    "BIL",
    "USFR",
    # REIT ETFs/funds
    "VNQ",
    "VGSLX",
    "SCHH",
    "IYR",
    "XLRE",
    # High-dividend / income ETFs/funds
    "JEPI",
    "JEPQ",
    "QYLD",
    "XYLD",
    "RYLD",
    "DIVO",
    "SCHD",
    "VYM",
    "VHYAX",
    "HDV",
    "SPYD",
    "DVY",
    "SDY",
    "VIG",
    "DGRO",
    "PFF",
    "PGX",
}
_TAX_INEFFICIENT_STOCK_SYMBOLS = {
    "O",
    "AMT",
    "PLD",
    "SPG",
    "EQIX",
    "PSA",
    "DLR",
    "WELL",
    "VICI",
    "MAIN",
    "ARCC",
}
_TAX_INEFFICIENT_SYMBOLS = _TAX_INEFFICIENT_FUND_SYMBOLS | _TAX_INEFFICIENT_STOCK_SYMBOLS
_TAX_INEFFICIENT_KEYWORDS = (
    "bond",
    "fixed income",
    "treasury",
    "corporate debt",
    "high yield",
    "reit",
    "real estate",
    "high dividend",
    "dividend yield",
    "equity premium income",
    "covered call",
    "income fund",
    "preferred stock",
    "inflation-protected",
)

_TAX_EFFICIENT_INDEX_SYMBOLS = {
    "VOO",
    "SPY",
    "IVV",
    "SPLG",
    "VFIAX",
    "FXAIX",
    "SWPPX",
    "VTI",
    "VTSAX",
    "ITOT",
    "SCHB",
    "FSKAX",
    "SWTSX",
    "VXUS",
    "VTIAX",
    "IXUS",
    "SCHF",
    "FSPSX",
    "VEA",
    "VWO",
    "IEMG",
    "VT",
    "VTWAX",
    "QQQ",
    "QQQM",
    "VUG",
    "VTV",
    "SCHX",
    "SCHG",
}
_TAX_EFFICIENT_INDEX_KEYWORDS = (
    "s&p 500",
    "total stock",
    "total market",
    "500 index",
    "international stock",
    "developed markets",
    "emerging markets",
    "index",
)

_SINGLE_STOCK_EXCLUDED_SYMBOLS = (
    _CASH_EQUIV_SYMBOLS
    | _TAX_EFFICIENT_INDEX_SYMBOLS
    | _MUNI_SYMBOLS
    | _TAX_INEFFICIENT_FUND_SYMBOLS
)
_SINGLE_STOCK_EXCLUDED_KEYWORDS = (
    "etf",
    "index",
    "fund",
    "target date",
    "target retirement",
    "money market",
    "settlement",
    "bond",
    "treasury",
    "municipal",
    "s&p 500",
    "total stock",
    "total market",
)


class PlanCoachJumpOut(BaseModel):
    tab: Literal[
        "home",
        "spending",
        "budget",
        "networth",
        "investments",
        "rental",
        "retirement",
        "backup",
    ]
    section_id: Optional[str] = None
    label: str
    account_id: Optional[int] = None
    month: Optional[str] = None


class PlanCoachItemOut(BaseModel):
    rule_key: str
    rule_type: Literal[
        "retirement_contrib_room",
        "roth_conversion_window",
        "asset_location",
        "single_stock_concentration",
        "cash_drag",
        "budget_overrun",
        "emergency_fund_low",
        "high_apr_debt",
    ]
    domain: Literal["retirement_tax", "investments", "cash_flow", "debt"]
    domain_label: str
    severity: Literal["action", "opportunity", "info"]
    severity_label: Literal["Action", "Opportunity", "Info", "Passing"]
    state: Literal["active", "dismissed", "snoozed", "passing"]
    has_data: bool = True
    snoozed_until: Optional[str] = None
    title: str
    explanation: str
    impact_usd: Optional[float] = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    jump: PlanCoachJumpOut


class PlanCoachSummaryOut(BaseModel):
    active_count: int
    action_count: int
    opportunity_count: int
    info_count: int
    dismissed_count: int
    snoozed_count: int
    passing_count: int


class PlanCoachOut(BaseModel):
    as_of: str
    summary: PlanCoachSummaryOut
    active: list[PlanCoachItemOut]
    dismissed: list[PlanCoachItemOut]
    passing: list[PlanCoachItemOut]


class PlanCoachRuleActionIn(BaseModel):
    action: Literal["dismiss", "snooze"]
    as_of: Optional[str] = Field(
        None,
        description=(
            "Optional YYYY-MM-DD reference date for computing the 90-day "
            "snooze window; defaults to today"
        ),
    )


class PlanCoachRuleStateOut(BaseModel):
    rule_key: str
    status: Literal["dismissed", "snoozed"]
    snoozed_until: Optional[str] = None
    updated_at: str


def _parse_coach_date(raw: Optional[str], field_name: str = "as_of") -> date:
    if raw is None:
        return date.today()
    s = raw.strip()
    if not _COACH_DATE_RE.match(s):
        raise HTTPException(
            status_code=422,
            detail=f"Invalid {field_name} date {raw!r}; expected YYYY-MM-DD",
        )
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid {field_name} calendar date {raw!r}",
        ) from exc


def _validate_coach_rule_key(rule_key: str) -> str:
    key = rule_key.strip()
    if not _COACH_RULE_KEY_RE.match(key):
        raise HTTPException(
            status_code=422,
            detail=(
                f"Invalid rule_key {rule_key!r}; expected lowercase ASCII slug "
                "with optional ':', '-', or '_'"
            ),
        )
    return key


def _coach_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    return slug or "item"


def _coach_money(value: float) -> str:
    rounded = round(float(value))
    if rounded < 0:
        return f"-${abs(rounded):,d}"
    return f"${rounded:,d}"


def _coach_pct(value: float) -> str:
    return f"{float(value):.1f}%"


def _coach_active_item(
    *,
    rule_key: str,
    rule_type: Any,
    domain: Any,
    severity: Literal["action", "opportunity", "info"],
    title: str,
    explanation: str,
    impact_usd: Optional[float],
    metrics: dict[str, Any],
    jump: PlanCoachJumpOut,
) -> PlanCoachItemOut:
    return PlanCoachItemOut(
        rule_key=rule_key,
        rule_type=rule_type,
        domain=domain,
        domain_label=_COACH_DOMAIN_LABELS[domain],
        severity=severity,
        severity_label=_COACH_SEVERITY_LABEL[severity],
        state="active",
        has_data=True,
        snoozed_until=None,
        title=title,
        explanation=explanation,
        impact_usd=impact_usd,
        metrics=metrics,
        jump=jump,
    )


def _coach_passing_item(
    *,
    rule_key: str,
    rule_type: Any,
    domain: Any,
    has_data: bool,
    title: str,
    explanation: str,
    jump: PlanCoachJumpOut,
    metrics: Optional[dict[str, Any]] = None,
) -> PlanCoachItemOut:
    return PlanCoachItemOut(
        rule_key=rule_key,
        rule_type=rule_type,
        domain=domain,
        domain_label=_COACH_DOMAIN_LABELS[domain],
        severity="info",
        severity_label="Passing",
        state="passing",
        has_data=has_data,
        snoozed_until=None,
        title=title,
        explanation=explanation,
        impact_usd=None,
        metrics=metrics or {},
        jump=jump,
    )


def _classify_holding_tax_efficiency(symbol: Optional[str], description: Optional[str]) -> str:
    symbol_up = (symbol or "").strip().upper()
    desc_low = (description or "").strip().lower()
    if symbol_up in _MUNI_SYMBOLS or any(kw in desc_low for kw in _MUNI_KEYWORDS):
        return "tax_efficient_muni"
    if symbol_up in _CASH_EQUIV_SYMBOLS or any(kw in desc_low for kw in _CASH_EQUIV_KEYWORDS):
        return "cash_equivalent"
    if symbol_up in _TAX_INEFFICIENT_SYMBOLS or any(
        kw in desc_low for kw in _TAX_INEFFICIENT_KEYWORDS
    ):
        return "tax_inefficient"
    if symbol_up in _TAX_EFFICIENT_INDEX_SYMBOLS or any(
        kw in desc_low for kw in _TAX_EFFICIENT_INDEX_KEYWORDS
    ):
        return "tax_efficient_index"
    return "other_equity"


def _is_diversified_or_cash_holding(symbol: Optional[str], description: Optional[str]) -> bool:
    symbol_up = (symbol or "").strip().upper()
    desc_low = (description or "").strip().lower()
    if symbol_up in _SINGLE_STOCK_EXCLUDED_SYMBOLS:
        return True
    return any(kw in desc_low for kw in _SINGLE_STOCK_EXCLUDED_KEYWORDS)


def _latest_holdings_usd(conn: sqlite3.Connection, rates: dict[str, float]) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT h.account_id, a.name AS account_name, a.type AS account_type,
               a.tax_treatment, a.currency, h.symbol, h.description,
               h.shares, h.price, h.value, h.as_of_date
        FROM holdings h
        JOIN accounts a ON a.id = h.account_id
        JOIN (
            SELECT account_id, MAX(as_of_date) AS max_date
            FROM holdings
            GROUP BY account_id
        ) latest
          ON latest.account_id = h.account_id AND latest.max_date = h.as_of_date
        WHERE a.type IN ('investment', 'retirement', '529')
        ORDER BY h.account_id ASC, h.symbol ASC
        """
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        raw_val = r["value"]
        if raw_val is not None:
            native_val = float(raw_val)
        elif r["shares"] is not None and r["price"] is not None:
            native_val = float(r["shares"]) * float(r["price"])
        else:
            continue
        if native_val <= 0:
            continue
        cur = r["currency"] or "USD"
        usd_val = _convert_usd(native_val, cur, rates)
        if usd_val <= 0:
            continue
        out.append(
            {
                "account_id": int(r["account_id"]),
                "account_name": r["account_name"],
                "account_type": r["account_type"],
                "tax_treatment": r["tax_treatment"],
                "symbol": (r["symbol"] or "").strip().upper(),
                "description": r["description"] or "",
                "usd_value": usd_val,
                "as_of_date": r["as_of_date"],
            }
        )
    return out


def _invested_portfolio_usd(
    conn: sqlite3.Connection,
    holdings: list[dict[str, Any]],
    rates: dict[str, float],
) -> float:
    holdings_sum_by_acct: dict[int, float] = {}
    for h in holdings:
        aid = h["account_id"]
        holdings_sum_by_acct[aid] = holdings_sum_by_acct.get(aid, 0.0) + h["usd_value"]

    acct_rows = conn.execute(
        """
        SELECT a.id, a.type, a.currency,
               (SELECT n.balance FROM net_worth_snapshots n
                WHERE n.account_id = a.id ORDER BY n.month DESC LIMIT 1) AS balance
        FROM accounts a
        WHERE a.type IN ('investment', 'retirement', '529')
        """
    ).fetchall()
    breakdowns = _contribution_source_breakdowns(conn)

    total = 0.0
    for a in acct_rows:
        aid = int(a["id"])
        if holdings_sum_by_acct.get(aid, 0.0) > 0:
            total += holdings_sum_by_acct[aid]
            continue
        cur = a["currency"] or "USD"
        if a["type"] == "retirement" and breakdowns.get(aid):
            src_total = sum(_convert_usd(float(s["balance"]), cur, rates) for s in breakdowns[aid])
            if src_total > 0:
                total += src_total
            continue
        if a["balance"] is not None:
            bal_usd = _convert_usd(float(a["balance"]), cur, rates)
            if bal_usd > 0:
                total += bal_usd
    return _cents(total)


def _coach_eval_retirement_contrib_room(
    *,
    as_of: date,
    people: list[dict],
    buckets: RetirementAccountsOut,
    active_out: list[PlanCoachItemOut],
    passing_out: list[PlanCoachItemOut],
) -> None:
    jump = PlanCoachJumpOut(tab="retirement", section_id="ret-people", label="Adjust Contributions")
    if not people:
        passing_out.append(
            _coach_passing_item(
                rule_key="retirement_contrib_room",
                rule_type="retirement_contrib_room",
                domain="retirement_tax",
                has_data=False,
                title="401(k) / IRA contribution room",
                explanation=(
                    "Save your retirement plan with household members to check for unused "
                    "2026 tax-advantaged contribution room."
                ),
                jump=jump,
            )
        )
        return

    names = [p["name"] for p in people]
    working_people = [p for p in people if (as_of.year - p["birth_year"]) <= p["retirement_age"]]
    if not working_people:
        passing_out.append(
            _coach_passing_item(
                rule_key="retirement_contrib_room",
                rule_type="retirement_contrib_room",
                domain="retirement_tax",
                has_data=True,
                title="401(k) / IRA contribution room",
                explanation="All household members are past their target retirement age.",
                jump=jump,
            )
        )
        return

    for p in working_people:
        age = as_of.year - p["birth_year"]
        matched_accounts = [
            a for a in buckets.accounts if _match_person(a.owner, names) == p["name"]
        ]
        has_401k_plan = (p["contrib_pretax_monthly"] > 0) or any(
            bool(_COACH_401K_NAME_RE.search(a.name)) or bool(a.sources) for a in matched_accounts
        )
        if has_401k_plan:
            plan_kind = "401(k)"
            if 60 <= age <= 63:
                cap = _IRS_401K_LIMIT_2026 + _IRS_401K_CATCHUP_60_63_2026
            elif age >= 50:
                cap = _IRS_401K_LIMIT_2026 + _IRS_401K_CATCHUP_50_2026
            else:
                cap = _IRS_401K_LIMIT_2026
        else:
            plan_kind = "IRA"
            cap = _IRS_IRA_LIMIT_2026 + (_IRS_IRA_CATCHUP_50_2026 if age >= 50 else 0.0)

        annual_contrib = round((p["contrib_pretax_monthly"] + p["contrib_roth_monthly"]) * 12.0, 2)
        unused_room = round(cap - annual_contrib, 2)
        slug = _coach_slug(p["name"])
        rule_key = f"retirement_contrib_room:{slug}"
        metrics = {
            "person": p["name"],
            "age": age,
            "plan_kind": plan_kind,
            "annual_contrib_usd": annual_contrib,
            "annual_limit_usd": cap,
            "unused_room_usd": max(0.0, unused_room),
        }
        if unused_room >= 500.0:
            active_out.append(
                _coach_active_item(
                    rule_key=rule_key,
                    rule_type="retirement_contrib_room",
                    domain="retirement_tax",
                    severity="opportunity",
                    title=f"{p['name']} has {_coach_money(unused_room)} unused {plan_kind} room",
                    explanation=(
                        f"{p['name']} (age {age}) is contributing {_coach_money(annual_contrib)}/yr "
                        f"against the 2026 IRS {plan_kind} limit of {_coach_money(cap)}, leaving "
                        f"{_coach_money(unused_room)} of unused tax-advantaged space."
                    ),
                    impact_usd=unused_room,
                    metrics=metrics,
                    jump=jump,
                )
            )
        else:
            passing_out.append(
                _coach_passing_item(
                    rule_key=rule_key,
                    rule_type="retirement_contrib_room",
                    domain="retirement_tax",
                    has_data=True,
                    title=f"{p['name']} {plan_kind} contributions on track",
                    explanation=(
                        f"{p['name']} (age {age}) is contributing {_coach_money(annual_contrib)}/yr "
                        f"against the 2026 IRS {plan_kind} limit of {_coach_money(cap)}."
                    ),
                    metrics=metrics,
                    jump=jump,
                )
            )


def _coach_eval_roth_conversion_window(
    *,
    as_of: date,
    assumptions: Optional[sqlite3.Row],
    people: list[dict],
    buckets: RetirementAccountsOut,
    active_out: list[PlanCoachItemOut],
    passing_out: list[PlanCoachItemOut],
) -> None:
    if assumptions is None or not people:
        passing_out.append(
            _coach_passing_item(
                rule_key="roth_conversion_window",
                rule_type="roth_conversion_window",
                domain="retirement_tax",
                has_data=False,
                title="Roth conversion window",
                explanation=(
                    "Save your retirement plan and household members to evaluate "
                    "pre-RMD Roth conversion opportunities."
                ),
                jump=PlanCoachJumpOut(
                    tab="retirement",
                    section_id="retirement-form",
                    label="Set Up Retirement Plan",
                ),
            )
        )
        return

    jump = PlanCoachJumpOut(
        tab="retirement",
        section_id="ret-conv-strategy",
        label="Explore Roth Conversions",
    )
    names = [p["name"] for p in people]
    pretax_by, _ = _assign_owners(buckets, names)
    if not buckets.has_linked_accounts and names:
        pretax_by[names[0]] = float(assumptions["current_balance"] or 0.0)

    eligible_pretax = 0.0
    max_window_years = 0
    best_start_age = 0
    best_rmd_age = 0
    for p in people:
        pretax_bal = float(pretax_by.get(p["name"], 0.0))
        current_age = as_of.year - p["birth_year"]
        rmd_age = rmd_age_for(p["birth_year"])
        window_start_age = max(current_age, p["retirement_age"] + 1)
        window_years = max(0, rmd_age - window_start_age)
        if pretax_bal > 0 and window_years >= 2:
            eligible_pretax += pretax_bal
            if window_years > max_window_years:
                max_window_years = window_years
                best_start_age = window_start_age
                best_rmd_age = rmd_age

    eligible_pretax = round(eligible_pretax, 2)
    strategy = assumptions["roth_conversion_strategy"] or "none"
    annual_conv = float(assumptions["roth_conversion_annual"] or 0.0)
    conversions_enabled = (strategy == "fill_bracket") or (strategy == "fixed" and annual_conv > 0)

    metrics = {
        "eligible_pretax_usd": eligible_pretax,
        "window_years": max_window_years,
        "window_start_age": best_start_age,
        "rmd_age": best_rmd_age,
        "current_strategy": strategy,
    }
    if (not conversions_enabled) and eligible_pretax >= 100_000.0 and max_window_years >= 2:
        impact = round(eligible_pretax / max_window_years, 2)
        active_out.append(
            _coach_active_item(
                rule_key="roth_conversion_window",
                rule_type="roth_conversion_window",
                domain="retirement_tax",
                severity="opportunity",
                title=f"Roth conversion window ({max_window_years} years before RMDs)",
                explanation=(
                    f"You have {_coach_money(eligible_pretax)} in pre-tax retirement accounts "
                    f"and a {max_window_years}-year window (ages {best_start_age} to {best_rmd_age}) "
                    f"before RMDs begin at age {best_rmd_age}, with Roth conversions currently off."
                ),
                impact_usd=impact,
                metrics=metrics,
                jump=jump,
            )
        )
    else:
        if conversions_enabled:
            detail = f"Roth conversion strategy is active ({strategy})."
        elif eligible_pretax < 100_000.0:
            detail = (
                f"Eligible pre-tax balance ({_coach_money(eligible_pretax)}) is below the "
                "$100,000 threshold for this check."
            )
        else:
            detail = "Pre-RMD conversion window is shorter than 2 years."
        passing_out.append(
            _coach_passing_item(
                rule_key="roth_conversion_window",
                rule_type="roth_conversion_window",
                domain="retirement_tax",
                has_data=True,
                title="Roth conversion window",
                explanation=detail,
                metrics=metrics,
                jump=jump,
            )
        )


def _coach_eval_asset_location(
    *,
    holdings: list[dict[str, Any]],
    buckets: RetirementAccountsOut,
    active_out: list[PlanCoachItemOut],
    passing_out: list[PlanCoachItemOut],
) -> None:
    taxable_total = 0.0
    tax_ineff_total = 0.0
    tax_ineff_by_acct: dict[int, float] = {}
    flagged_by_symbol: dict[str, float] = {}
    tax_adv_holdings_total = 0.0
    tax_adv_index_total = 0.0
    tax_adv_index_by_symbol: dict[str, float] = {}

    for h in holdings:
        acct_type = h["account_type"]
        treatment = h["tax_treatment"]
        is_tax_adv = (acct_type == "retirement") or (treatment in ("pretax", "roth"))
        is_taxable = (acct_type == "investment" and treatment in (None, "", "taxable")) or (
            treatment == "taxable"
        )
        cls = _classify_holding_tax_efficiency(h["symbol"], h["description"])
        val = h["usd_value"]

        if is_tax_adv:
            tax_adv_holdings_total += val
            if cls == "tax_efficient_index":
                tax_adv_index_total += val
                sym = h["symbol"] or "INDEX"
                tax_adv_index_by_symbol[sym] = tax_adv_index_by_symbol.get(sym, 0.0) + val
        elif is_taxable:
            taxable_total += val
            if cls == "tax_inefficient":
                tax_ineff_total += val
                aid = h["account_id"]
                tax_ineff_by_acct[aid] = tax_ineff_by_acct.get(aid, 0.0) + val
                sym = h["symbol"] or "HOLDING"
                flagged_by_symbol[sym] = flagged_by_symbol.get(sym, 0.0) + val

    taxable_total = round(taxable_total, 2)
    tax_ineff_total = round(tax_ineff_total, 2)
    tax_adv_space = round(max(buckets.pretax_total + buckets.roth_total, tax_adv_holdings_total), 2)
    tax_adv_index_total = round(tax_adv_index_total, 2)

    if taxable_total <= 0:
        passing_out.append(
            _coach_passing_item(
                rule_key="asset_location",
                rule_type="asset_location",
                domain="retirement_tax",
                has_data=False,
                title="Asset location across tax buckets",
                explanation="Import taxable account holdings to check asset location efficiency.",
                jump=PlanCoachJumpOut(
                    tab="backup",
                    section_id="import-holdings-card",
                    label="Import Holdings",
                ),
            )
        )
        return

    flagged_symbols = [
        sym for sym, _ in sorted(flagged_by_symbol.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    ]
    tax_adv_index_symbols = [
        sym
        for sym, _ in sorted(tax_adv_index_by_symbol.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    ]
    share_pct = round(100.0 * tax_ineff_total / taxable_total, 1) if taxable_total > 0 else 0.0
    metrics = {
        "tax_inefficient_in_taxable_usd": tax_ineff_total,
        "taxable_holdings_total_usd": taxable_total,
        "tax_inefficient_share_pct": share_pct,
        "tax_advantaged_space_usd": tax_adv_space,
        "flagged_symbols": flagged_symbols,
        "tax_adv_index_usd": tax_adv_index_total,
        "tax_adv_index_symbols": tax_adv_index_symbols,
    }

    if tax_ineff_total >= 5_000.0 and tax_adv_space > 0.0:
        largest_acct_id = max(tax_ineff_by_acct.items(), key=lambda kv: (kv[1], -kv[0]))[0]
        sym_str = ", ".join(flagged_symbols)
        swap_note = ""
        if tax_adv_index_total > 0 and tax_adv_index_symbols:
            swap_str = ", ".join(tax_adv_index_symbols)
            swap_note = (
                f" You also hold {_coach_money(tax_adv_index_total)} of broad index funds "
                f"({swap_str}) in tax-advantaged accounts as a potential swap candidate."
            )
        active_out.append(
            _coach_active_item(
                rule_key="asset_location",
                rule_type="asset_location",
                domain="retirement_tax",
                severity="opportunity",
                title=(
                    f"{_coach_money(tax_ineff_total)} of tax-inefficient holdings "
                    "in taxable accounts"
                ),
                explanation=(
                    f"Taxable accounts hold {_coach_money(tax_ineff_total)} "
                    f"({_coach_pct(share_pct)} of taxable holdings) in tax-inefficient assets "
                    f"({sym_str}) while you have {_coach_money(tax_adv_space)} in tax-advantaged "
                    f"accounts.{swap_note}"
                ),
                impact_usd=tax_ineff_total,
                metrics=metrics,
                jump=PlanCoachJumpOut(
                    tab="investments",
                    account_id=largest_acct_id,
                    label="Review Holdings",
                ),
            )
        )
    else:
        passing_out.append(
            _coach_passing_item(
                rule_key="asset_location",
                rule_type="asset_location",
                domain="retirement_tax",
                has_data=True,
                title="Asset location across tax buckets",
                explanation=(
                    "No significant tax-inefficient holdings need relocation from taxable "
                    "to tax-advantaged accounts."
                ),
                metrics=metrics,
                jump=PlanCoachJumpOut(tab="investments", label="Review Investments"),
            )
        )


def _coach_eval_single_stock_concentration(
    *,
    holdings: list[dict[str, Any]],
    invested_portfolio_usd: float,
    active_out: list[PlanCoachItemOut],
    passing_out: list[PlanCoachItemOut],
) -> None:
    if not holdings:
        passing_out.append(
            _coach_passing_item(
                rule_key="single_stock_concentration",
                rule_type="single_stock_concentration",
                domain="investments",
                has_data=False,
                title="Single-stock concentration",
                explanation=(
                    "Import holdings for your investment or retirement accounts to check "
                    "for positions above 15% of your invested portfolio."
                ),
                jump=PlanCoachJumpOut(
                    tab="backup",
                    section_id="import-holdings-card",
                    label="Import Holdings",
                ),
            )
        )
        return

    by_symbol_total: dict[str, float] = {}
    by_symbol_acct: dict[str, dict[int, float]] = {}
    for h in holdings:
        sym = h["symbol"]
        if not sym or _is_diversified_or_cash_holding(sym, h["description"]):
            continue
        val = h["usd_value"]
        by_symbol_total[sym] = by_symbol_total.get(sym, 0.0) + val
        acct_map = by_symbol_acct.setdefault(sym, {})
        acct_map[h["account_id"]] = acct_map.get(h["account_id"], 0.0) + val

    triggered = 0
    for sym, total_val in sorted(by_symbol_total.items()):
        if invested_portfolio_usd <= 0:
            break
        share = total_val / invested_portfolio_usd
        if share > 0.15 + 1e-9:
            triggered += 1
            share_pct = round(100.0 * share, 1)
            total_val_r = round(total_val, 2)
            excess_usd = round(total_val - 0.15 * invested_portfolio_usd, 2)
            largest_acct_id = max(by_symbol_acct[sym].items(), key=lambda kv: (kv[1], -kv[0]))[0]
            active_out.append(
                _coach_active_item(
                    rule_key=f"single_stock_concentration:{_coach_slug(sym)}",
                    rule_type="single_stock_concentration",
                    domain="investments",
                    severity="action",
                    title=f"{sym} is {_coach_pct(share_pct)} of your invested portfolio",
                    explanation=(
                        f"{sym} totals {_coach_money(total_val_r)} out of "
                        f"{_coach_money(invested_portfolio_usd)} invested "
                        f"({_coach_pct(share_pct)}), above the 15.0% single-stock guideline "
                        f"by {_coach_money(excess_usd)}."
                    ),
                    impact_usd=excess_usd,
                    metrics={
                        "symbol": sym,
                        "value_usd": total_val_r,
                        "invested_portfolio_usd": invested_portfolio_usd,
                        "share_pct": share_pct,
                        "threshold_pct": 15.0,
                    },
                    jump=PlanCoachJumpOut(
                        tab="investments",
                        account_id=largest_acct_id,
                        label="Review Holdings",
                    ),
                )
            )

    if triggered == 0:
        passing_out.append(
            _coach_passing_item(
                rule_key="single_stock_concentration",
                rule_type="single_stock_concentration",
                domain="investments",
                has_data=True,
                title="Single-stock concentration",
                explanation="No single stock exceeds 15.0% of your invested portfolio.",
                jump=PlanCoachJumpOut(tab="investments", label="Review Investments"),
            )
        )


def _coach_eval_cash_drag(
    *,
    ef: dict,
    holdings: list[dict[str, Any]],
    invested_portfolio_usd: float,
    active_out: list[PlanCoachItemOut],
    passing_out: list[PlanCoachItemOut],
) -> None:
    brokerage_cash_usd = round(
        sum(
            h["usd_value"]
            for h in holdings
            if _classify_holding_tax_efficiency(h["symbol"], h["description"]) == "cash_equivalent"
        ),
        2,
    )
    bank_cash_usd = float(ef["cash_balance"])
    total_cash_usd = round(bank_cash_usd + brokerage_cash_usd, 2)
    liquid_plus_invested_usd = round(bank_cash_usd + invested_portfolio_usd, 2)
    cash_share_pct = (
        round(100.0 * total_cash_usd / liquid_plus_invested_usd, 1)
        if liquid_plus_invested_usd > 0
        else 0.0
    )
    target_6m = ef["target_6m"]
    excess_cash_usd = round(total_cash_usd - float(target_6m), 2) if target_6m is not None else None

    if liquid_plus_invested_usd == 0 and total_cash_usd == 0:
        passing_out.append(
            _coach_passing_item(
                rule_key="cash_drag",
                rule_type="cash_drag",
                domain="investments",
                has_data=False,
                title="Cash drag",
                explanation="Add checking, savings, or investment balances to check idle cash.",
                jump=PlanCoachJumpOut(
                    tab="backup",
                    section_id="bulk-balance-card",
                    label="Update Balances",
                ),
            )
        )
        return

    metrics = {
        "total_cash_usd": total_cash_usd,
        "bank_cash_usd": bank_cash_usd,
        "brokerage_cash_usd": brokerage_cash_usd,
        "target_6m_usd": target_6m,
        "excess_cash_usd": excess_cash_usd,
        "liquid_plus_invested_usd": liquid_plus_invested_usd,
        "cash_share_pct": cash_share_pct,
    }
    jump = PlanCoachJumpOut(
        tab="investments",
        section_id="inv-accounts-table",
        label="Review Investments",
    )

    if target_6m is not None and excess_cash_usd is not None:
        if excess_cash_usd >= 10_000.0 and (liquid_plus_invested_usd == 0 or cash_share_pct > 10.0):
            severity: Literal["opportunity", "info"] = (
                "opportunity" if (excess_cash_usd >= 25_000.0 or cash_share_pct >= 20.0) else "info"
            )
            active_out.append(
                _coach_active_item(
                    rule_key="cash_drag",
                    rule_type="cash_drag",
                    domain="investments",
                    severity=severity,
                    title=f"{_coach_money(excess_cash_usd)} cash above 6-month target",
                    explanation=(
                        f"You hold {_coach_money(total_cash_usd)} in cash "
                        f"({_coach_pct(cash_share_pct)} of liquid + invested assets), which is "
                        f"{_coach_money(excess_cash_usd)} above your 6-month emergency fund "
                        f"target of {_coach_money(target_6m)}."
                    ),
                    impact_usd=excess_cash_usd,
                    metrics=metrics,
                    jump=jump,
                )
            )
            return
        passing_out.append(
            _coach_passing_item(
                rule_key="cash_drag",
                rule_type="cash_drag",
                domain="investments",
                has_data=True,
                title="Cash drag",
                explanation=(
                    f"Cash is {_coach_money(total_cash_usd)} ({_coach_pct(cash_share_pct)} of "
                    f"liquid + invested assets) versus your 6-month target of "
                    f"{_coach_money(target_6m)}."
                ),
                metrics=metrics,
                jump=jump,
            )
        )
        return

    # No spending baseline available
    if total_cash_usd >= 25_000.0 and liquid_plus_invested_usd > 0 and cash_share_pct > 20.0:
        active_out.append(
            _coach_active_item(
                rule_key="cash_drag",
                rule_type="cash_drag",
                domain="investments",
                severity="info",
                title=f"Cash is {_coach_pct(cash_share_pct)} of liquid + invested assets",
                explanation=(
                    f"You hold {_coach_money(total_cash_usd)} in cash "
                    f"({_coach_pct(cash_share_pct)} of liquid + invested assets). "
                    "Add spending history or a monthly override for an exact 6-month target."
                ),
                impact_usd=total_cash_usd,
                metrics=metrics,
                jump=jump,
            )
        )
    else:
        passing_out.append(
            _coach_passing_item(
                rule_key="cash_drag",
                rule_type="cash_drag",
                domain="investments",
                has_data=True,
                title="Cash drag",
                explanation=(
                    f"Cash is {_coach_money(total_cash_usd)} ({_coach_pct(cash_share_pct)} of "
                    "liquid + invested assets), within the no-baseline guideline."
                ),
                metrics=metrics,
                jump=jump,
            )
        )


def _coach_eval_budget_overrun(
    *,
    conn: sqlite3.Connection,
    as_of: date,
    active_out: list[PlanCoachItemOut],
    passing_out: list[PlanCoachItemOut],
) -> None:
    current_month = f"{as_of.year:04d}-{as_of.month:02d}"
    tx_anchor = conn.execute(
        f"""
        SELECT MAX(SUBSTR(t.date, 1, 7))
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE a.type IN {_BANK_TYPES_SQL} AND t.date < ?
        """,
        (f"{current_month}-01",),
    ).fetchone()[0]
    b_anchor = conn.execute(
        """
        SELECT MAX(b.month)
        FROM budgets b
        JOIN categories c ON c.id = b.category_id
        WHERE c.is_income = 0 AND ROUND(b.amount, 2) > 0 AND b.month < ?
        """,
        (current_month,),
    ).fetchone()[0]
    candidates = [m for m in (tx_anchor, b_anchor) if m]
    if not candidates:
        passing_out.append(
            _coach_passing_item(
                rule_key="budget_overrun",
                rule_type="budget_overrun",
                domain="cash_flow",
                has_data=False,
                title="Consecutive over-budget streaks",
                explanation="Add monthly budgets and transactions to track over-budget streaks.",
                jump=PlanCoachJumpOut(tab="budget", label="Open Budget"),
            )
        )
        return

    anchor_month = max(candidates)
    months = [_shift_month(anchor_month, i - 11) for i in range(12)]
    flows = _cash_flow_by_month(conn, anchor_month, count=12)
    placeholders = ",".join("?" for _ in months)
    budget_rows = conn.execute(
        f"""
        SELECT b.category_id, c.name, b.month, b.amount
        FROM budgets b
        JOIN categories c ON c.id = b.category_id
        WHERE c.is_income = 0 AND b.month IN ({placeholders})
        """,
        tuple(months),
    ).fetchall()

    positive_budgets: dict[tuple[int, str], float] = {}
    cat_names: dict[int, str] = {}
    for r in budget_rows:
        amt = round(float(r["amount"]), 2)
        if amt > 0:
            cid = int(r["category_id"])
            positive_budgets[(cid, str(r["month"]))] = amt
            cat_names[cid] = str(r["name"])

    if not positive_budgets:
        passing_out.append(
            _coach_passing_item(
                rule_key="budget_overrun",
                rule_type="budget_overrun",
                domain="cash_flow",
                has_data=False,
                title="Consecutive over-budget streaks",
                explanation="Set positive monthly expense budgets to track over-budget streaks.",
                jump=PlanCoachJumpOut(tab="budget", month=anchor_month, label="Open Budget"),
            )
        )
        return

    slug_counts: dict[str, int] = {}
    for cname in cat_names.values():
        sl = _coach_slug(cname)
        slug_counts[sl] = slug_counts.get(sl, 0) + 1

    triggered = 0
    for cid, cname in sorted(cat_names.items(), key=lambda kv: kv[1]):
        if (cid, anchor_month) not in positive_budgets:
            continue
        streak: list[tuple[str, float, float]] = []
        for m in reversed(months):
            budget_amt = positive_budgets.get((cid, m))
            if budget_amt is None:
                break
            spent_amt = round(flows[m].spending.get(cname, 0.0), 2)
            if spent_amt > budget_amt:
                streak.append((m, spent_amt, budget_amt))
            else:
                break
        if len(streak) < 3:
            continue

        triggered += 1
        streak_chrono = list(reversed(streak))
        start_month = streak_chrono[0][0]
        end_month = streak_chrono[-1][0]
        count = len(streak_chrono)
        total_spent = sum(s for _, s, _ in streak_chrono)
        total_budget = sum(b for _, _, b in streak_chrono)
        avg_spent = round(total_spent / count, 2)
        avg_budget = round(total_budget / count, 2)
        total_overrun = round(total_spent - total_budget, 2)
        overrun_pct = round(100.0 * total_overrun / total_budget, 1) if total_budget > 0 else 0.0

        sl = _coach_slug(cname)
        rule_key = (
            f"budget_overrun:{sl}-{cid}" if slug_counts.get(sl, 0) > 1 else f"budget_overrun:{sl}"
        )
        active_out.append(
            _coach_active_item(
                rule_key=rule_key,
                rule_type="budget_overrun",
                domain="cash_flow",
                severity="action",
                title=f"{cname} over budget {count} months in a row",
                explanation=(
                    f"{cname} exceeded its budget for {count} consecutive months "
                    f"({start_month} to {end_month}), averaging {_coach_money(avg_spent)}/mo "
                    f"vs {_coach_money(avg_budget)}/mo budgeted "
                    f"({_coach_money(total_overrun)} total overrun, {_coach_pct(overrun_pct)})."
                ),
                impact_usd=total_overrun,
                metrics={
                    "category": cname,
                    "streak_months": count,
                    "start_month": start_month,
                    "end_month": end_month,
                    "avg_spent_usd": avg_spent,
                    "avg_budget_usd": avg_budget,
                    "total_overrun_usd": total_overrun,
                    "overrun_pct": overrun_pct,
                },
                jump=PlanCoachJumpOut(
                    tab="budget",
                    month=anchor_month,
                    label="Review Budget",
                ),
            )
        )

    if triggered == 0:
        passing_out.append(
            _coach_passing_item(
                rule_key="budget_overrun",
                rule_type="budget_overrun",
                domain="cash_flow",
                has_data=True,
                title="Consecutive over-budget streaks",
                explanation=f"No expense category is 3+ months over budget through {anchor_month}.",
                jump=PlanCoachJumpOut(tab="budget", month=anchor_month, label="Review Budget"),
            )
        )


def _coach_eval_emergency_fund_low(
    *,
    ef: dict,
    active_out: list[PlanCoachItemOut],
    passing_out: list[PlanCoachItemOut],
) -> None:
    jump = PlanCoachJumpOut(
        tab="networth",
        section_id="nw-emergency-fund-card",
        label="Open Emergency Fund",
    )
    eff_spending = ef["effective_monthly_spending"]
    if eff_spending is None:
        passing_out.append(
            _coach_passing_item(
                rule_key="emergency_fund_low",
                rule_type="emergency_fund_low",
                domain="cash_flow",
                has_data=False,
                title="Emergency fund runway",
                explanation=(
                    "Add spending history or a manual monthly spending override to check "
                    "your emergency fund runway."
                ),
                jump=jump,
            )
        )
        return

    cash_bal = float(ef["cash_balance"])
    target_3m = float(ef["target_3m"])
    runway = float(ef["months_of_runway"])
    if cash_bal < target_3m:
        shortfall = round(target_3m - cash_bal, 2)
        active_out.append(
            _coach_active_item(
                rule_key="emergency_fund_low",
                rule_type="emergency_fund_low",
                domain="cash_flow",
                severity="action",
                title=f"Emergency fund below 3 months ({runway:.1f} mo)",
                explanation=(
                    f"Cash balance is {_coach_money(cash_bal)} ({runway:.1f} months of runway) "
                    f"at {_coach_money(eff_spending)}/mo spending — {_coach_money(shortfall)} "
                    f"below your 3-month target of {_coach_money(target_3m)}."
                ),
                impact_usd=shortfall,
                metrics={
                    "cash_balance_usd": cash_bal,
                    "monthly_spending_usd": eff_spending,
                    "months_of_runway": runway,
                    "target_3m_usd": target_3m,
                    "shortfall_usd": shortfall,
                },
                jump=jump,
            )
        )
    else:
        passing_out.append(
            _coach_passing_item(
                rule_key="emergency_fund_low",
                rule_type="emergency_fund_low",
                domain="cash_flow",
                has_data=True,
                title="Emergency fund runway",
                explanation=(
                    f"Emergency fund holds {_coach_money(cash_bal)} ({runway:.1f} months of "
                    f"runway), meeting your 3-month target of {_coach_money(target_3m)}."
                ),
                metrics={
                    "cash_balance_usd": cash_bal,
                    "monthly_spending_usd": eff_spending,
                    "months_of_runway": runway,
                    "target_3m_usd": target_3m,
                    "shortfall_usd": 0.0,
                },
                jump=jump,
            )
        )


def _coach_eval_high_apr_debt(
    *,
    conn: sqlite3.Connection,
    rates: dict[str, float],
    active_out: list[PlanCoachItemOut],
    passing_out: list[PlanCoachItemOut],
) -> None:
    rows = conn.execute(
        """
        SELECT a.id, a.name, a.type, a.currency,
               d.apr_pct,
               (SELECT n.balance FROM net_worth_snapshots n
                WHERE n.account_id = a.id ORDER BY n.month DESC LIMIT 1) AS balance
        FROM accounts a
        LEFT JOIN debt_paydown_config d ON d.account_id = a.id
        WHERE a.type IN ('loan', 'credit')
        ORDER BY a.id ASC
        """
    ).fetchall()

    active_debt_count = 0
    configured_low_apr_count = 0
    triggered = 0
    for r in rows:
        if r["balance"] is None:
            continue
        cur = r["currency"] or "USD"
        bal_usd = _convert_usd(abs(float(r["balance"])), cur, rates)
        if bal_usd <= 0.0:
            continue
        active_debt_count += 1
        apr_raw = r["apr_pct"]
        if apr_raw is None:
            continue
        apr_pct = float(apr_raw)
        if apr_pct <= 7.0:
            configured_low_apr_count += 1
            continue
        triggered += 1
        aid = int(r["id"])
        est_interest = round(bal_usd * (apr_pct / 100.0), 2)
        active_out.append(
            _coach_active_item(
                rule_key=f"high_apr_debt:{aid}",
                rule_type="high_apr_debt",
                domain="debt",
                severity="action",
                title=f"{r['name']} carries {_coach_pct(apr_pct)} APR",
                explanation=(
                    f"{r['name']} has a {_coach_money(bal_usd)} balance at "
                    f"{_coach_pct(apr_pct)} APR, costing roughly "
                    f"{_coach_money(est_interest)}/yr in estimated interest."
                ),
                impact_usd=est_interest,
                metrics={
                    "account_id": aid,
                    "account_name": r["name"],
                    "account_type": r["type"],
                    "balance_usd": bal_usd,
                    "apr_pct": apr_pct,
                    "est_annual_interest_usd": est_interest,
                    "threshold_apr_pct": 7.0,
                },
                jump=PlanCoachJumpOut(
                    tab="networth",
                    section_id="nw-debt-paydown-card",
                    account_id=aid,
                    label="Open Debt Paydown",
                ),
            )
        )

    if triggered == 0:
        has_data = (len(rows) > 0 and active_debt_count == 0) or configured_low_apr_count > 0
        explanation = (
            "No debt accounts carry an APR above 7.0%."
            if has_data
            else "Enter APRs in Debt Paydown to check for high-APR debt above 7.0%."
        )
        passing_out.append(
            _coach_passing_item(
                rule_key="high_apr_debt",
                rule_type="high_apr_debt",
                domain="debt",
                has_data=has_data,
                title="High-APR debt (> 7%)",
                explanation=explanation,
                jump=PlanCoachJumpOut(
                    tab="networth",
                    section_id="nw-debt-paydown-card",
                    label="Open Debt Paydown",
                ),
            )
        )


@app.get("/api/plan-coach", response_model=PlanCoachOut)
def get_plan_coach(
    as_of: Optional[str] = Query(
        None,
        description="Reference date YYYY-MM-DD; defaults to today",
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    as_of_date = _parse_coach_date(as_of, "as_of")
    as_of_iso = as_of_date.isoformat()

    rates = _fx_rate_map(conn)
    buckets = _retirement_buckets(conn)
    people = _load_people(conn)
    assumptions = conn.execute(
        "SELECT * FROM retirement_assumptions ORDER BY id DESC LIMIT 1"
    ).fetchone()
    manual_override, _, excluded_ids = _load_tracker_settings(conn)
    ef = _compute_emergency_fund(conn, manual_override, excluded_ids, as_of=as_of_date)
    holdings = _latest_holdings_usd(conn, rates)
    invested_portfolio_usd = _invested_portfolio_usd(conn, holdings, rates)

    raw_active: list[PlanCoachItemOut] = []
    passing_items: list[PlanCoachItemOut] = []

    _coach_eval_retirement_contrib_room(
        as_of=as_of_date,
        people=people,
        buckets=buckets,
        active_out=raw_active,
        passing_out=passing_items,
    )
    _coach_eval_roth_conversion_window(
        as_of=as_of_date,
        assumptions=assumptions,
        people=people,
        buckets=buckets,
        active_out=raw_active,
        passing_out=passing_items,
    )
    _coach_eval_asset_location(
        holdings=holdings,
        buckets=buckets,
        active_out=raw_active,
        passing_out=passing_items,
    )
    _coach_eval_single_stock_concentration(
        holdings=holdings,
        invested_portfolio_usd=invested_portfolio_usd,
        active_out=raw_active,
        passing_out=passing_items,
    )
    _coach_eval_cash_drag(
        ef=ef,
        holdings=holdings,
        invested_portfolio_usd=invested_portfolio_usd,
        active_out=raw_active,
        passing_out=passing_items,
    )
    _coach_eval_budget_overrun(
        conn=conn,
        as_of=as_of_date,
        active_out=raw_active,
        passing_out=passing_items,
    )
    _coach_eval_emergency_fund_low(
        ef=ef,
        active_out=raw_active,
        passing_out=passing_items,
    )
    _coach_eval_high_apr_debt(
        conn=conn,
        rates=rates,
        active_out=raw_active,
        passing_out=passing_items,
    )

    state_rows = conn.execute(
        "SELECT rule_key, status, snoozed_until FROM plan_coach_rule_states"
    ).fetchall()
    saved_states = {str(r["rule_key"]): r for r in state_rows}

    active_items: list[PlanCoachItemOut] = []
    dismissed_items: list[PlanCoachItemOut] = []
    for item in raw_active:
        saved = saved_states.get(item.rule_key)
        if saved is None:
            active_items.append(item)
            continue
        status = str(saved["status"])
        snoozed_until = saved["snoozed_until"]
        if status == "dismissed":
            dismissed_items.append(
                item.model_copy(update={"state": "dismissed", "snoozed_until": None})
            )
        elif status == "snoozed" and snoozed_until is not None and as_of_iso < str(snoozed_until):
            dismissed_items.append(
                item.model_copy(update={"state": "snoozed", "snoozed_until": str(snoozed_until)})
            )
        else:
            # Expired snooze: read-only check, never mutate DB inside GET.
            active_items.append(item)

    active_items.sort(
        key=lambda x: (
            _COACH_SEVERITY_RANK[x.severity],
            -(x.impact_usd or 0.0),
            x.rule_key,
        )
    )
    dismissed_items.sort(
        key=lambda x: (
            0 if x.state == "snoozed" else 1,
            _COACH_SEVERITY_RANK[x.severity],
            -(x.impact_usd or 0.0),
            x.rule_key,
        )
    )
    passing_items.sort(
        key=lambda x: (
            0 if x.has_data else 1,
            _COACH_DOMAIN_ORDER[x.domain],
            x.rule_key,
        )
    )

    summary = PlanCoachSummaryOut(
        active_count=len(active_items),
        action_count=sum(1 for x in active_items if x.severity == "action"),
        opportunity_count=sum(1 for x in active_items if x.severity == "opportunity"),
        info_count=sum(1 for x in active_items if x.severity == "info"),
        dismissed_count=sum(1 for x in dismissed_items if x.state == "dismissed"),
        snoozed_count=sum(1 for x in dismissed_items if x.state == "snoozed"),
        passing_count=len(passing_items),
    )

    return PlanCoachOut(
        as_of=as_of_iso,
        summary=summary,
        active=active_items,
        dismissed=dismissed_items,
        passing=passing_items,
    )


@app.put("/api/plan-coach/rules/{rule_key}", response_model=PlanCoachRuleStateOut)
def put_plan_coach_rule_state(
    rule_key: str,
    payload: PlanCoachRuleActionIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    validated_key = _validate_coach_rule_key(rule_key)
    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if payload.action == "dismiss":
        status: Literal["dismissed", "snoozed"] = "dismissed"
        snoozed_until: Optional[str] = None
    else:
        ref_date = _parse_coach_date(payload.as_of, "as_of")
        status = "snoozed"
        snoozed_until = (ref_date + timedelta(days=90)).strftime("%Y-%m-%d")

    conn.execute(
        """
        INSERT INTO plan_coach_rule_states (rule_key, status, snoozed_until, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(rule_key) DO UPDATE SET
            status = excluded.status,
            snoozed_until = excluded.snoozed_until,
            updated_at = excluded.updated_at
        """,
        (validated_key, status, snoozed_until, updated_at),
    )
    return PlanCoachRuleStateOut(
        rule_key=validated_key,
        status=status,
        snoozed_until=snoozed_until,
        updated_at=updated_at,
    )


@app.delete("/api/plan-coach/rules/{rule_key}")
def delete_plan_coach_rule_state(
    rule_key: str,
    conn: sqlite3.Connection = Depends(get_db),
):
    validated_key = _validate_coach_rule_key(rule_key)
    cur = conn.execute(
        "DELETE FROM plan_coach_rule_states WHERE rule_key = ?",
        (validated_key,),
    )
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Rule state not found")
    return {"status": "ok", "rule_key": validated_key}
