"""Pydantic request/response schemas for the Hinds Finance Dashboard API."""

from typing import Optional

from pydantic import BaseModel, Field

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
    people: list[RetirementPersonIn] = Field(..., min_length=1)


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
    ss_income: float = 0.0
    other_income: float = 0.0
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
    penalties: float = 0.0
    shortfall: float = 0.0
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


class RetirementAssumptionsOut(RetirementAssumptionsIn):
    id: int
    updated_at: str
    current_balance: float
    balance_derived: bool
    pretax_total: float
    roth_total: float
    taxable_investable_total: float
    people: list[RetirementPersonOut]
    summary: RetirementSummary
    projection: list[RetirementProjectionYear] = []
    monte_carlo: Optional[MonteCarloResult] = None
    # The same plan with roth_conversion_strategy='none', when conversions are on.
    without_conversions: Optional[RetirementSummary] = None
    without_conversions_success_pct: Optional[float] = None
    # Unvested equity grants fed into the projection: (vest year, value today).
    rsu_vests: list["RsuVest"] = []
    # The same plan under the other spending_pattern, when spending is set.
    other_spending_pattern: Optional["SpendingPatternResult"] = None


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
    # True when people are configured but this account's owner matches none of
    # them; the projection then assigns it to the first person.
    needs_owner: bool = False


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
