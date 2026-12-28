"""Acceptance tests for Spec 003: Portfolio Analysis.

Covers Stage 3 acceptance criteria 1-12 from specs/003-portfolio-analysis.md
through the FastAPI HTTP client fixture.
"""

from __future__ import annotations

import io
import re
import sqlite3
from html.parser import HTMLParser
from typing import Any

import pytest

from backend.auth import hash_password
from backend.database import init_db
from scripts.seed_demo_db import seed

VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


class _DOMNode:
    def __init__(
        self,
        tag: str,
        attrs: dict[str, str | None],
        parent: _DOMNode | None = None,
    ) -> None:
        self.tag = tag.lower()
        self.attrs = {k.lower(): v for k, v in attrs.items()}
        self.parent = parent
        self.children: list[_DOMNode] = []
        self.text_parts: list[str] = []

    @property
    def id(self) -> str | None:
        return self.attrs.get("id")

    @property
    def classes(self) -> set[str]:
        raw = self.attrs.get("class") or ""
        return set(raw.split())

    def text(self) -> str:
        parts = list(self.text_parts)
        for child in self.children:
            parts.append(child.text())
        return "".join(parts)

    def iter_descendants(self) -> list[_DOMNode]:
        out: list[_DOMNode] = []
        for child in self.children:
            out.append(child)
            out.extend(child.iter_descendants())
        return out

    def find_by_id(self, target_id: str) -> _DOMNode | None:
        for node in self.iter_descendants():
            if node.id == target_id:
                return node
        return None


class _MiniHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DOMNode("document", {})
        self._stack: list[_DOMNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _DOMNode(tag, dict(attrs), parent=self._stack[-1])
        self._stack[-1].children.append(node)
        if node.tag not in VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _DOMNode(tag, dict(attrs), parent=self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].text_parts.append(data)


def _parse_html(html_text: str) -> _DOMNode:
    parser = _MiniHTMLParser()
    parser.feed(html_text)
    return parser.root


def _extract_js_function_body(script_text: str, func_name: str) -> str:
    pattern = (
        rf"(?:(?:async\s+)?function\s+{re.escape(func_name)}\s*\([\s\S]*?\)\s*\{{|"
        rf"(?:const|let|var)\s+{re.escape(func_name)}\s*=\s*(?:async\s*)?(?:\([\s\S]*?\)|[A-Za-z_$][\w$]*)\s*=>\s*\{{)"
    )
    match = re.search(pattern, script_text)
    assert match is not None, f"Function {func_name} not found in <script>"
    start = match.end() - 1
    depth = 0
    in_str: str | None = None
    escaped = False
    for idx in range(start, len(script_text)):
        ch = script_text[idx]
        if in_str is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return script_text[start : idx + 1]
    raise AssertionError(f"Unclosed function body for {func_name}")


def _create_account(
    client: Any,
    name: str,
    acct_type: str = "investment",
    tax_treatment: str | None = "taxable",
    currency: str = "USD",
) -> int:
    payload: dict[str, Any] = {
        "name": name,
        "type": acct_type,
        "tax_treatment": tax_treatment,
        "currency": currency,
    }
    resp = client.post("/api/accounts", json=payload)
    assert resp.status_code in (200, 201), resp.text
    return int(resp.json()["id"])


def _set_fx_rate(db_conn: sqlite3.Connection, currency: str, rate_to_usd: float) -> None:
    cols = [r[1] for r in db_conn.execute("PRAGMA table_info(fx_rates)").fetchall()]
    if "updated_at" in cols:
        db_conn.execute(
            "INSERT OR REPLACE INTO fx_rates (currency, rate_to_usd, updated_at) "
            "VALUES (?, ?, '2026-03-01T00:00:00Z')",
            (currency, rate_to_usd),
        )
    else:
        db_conn.execute(
            "INSERT OR REPLACE INTO fx_rates (currency, rate_to_usd) VALUES (?, ?)",
            (currency, rate_to_usd),
        )
    db_conn.commit()


# ---------------------------------------------------------------------------
# Criterion 1: Schema, idempotent init_db(), built-in lookup, and 401 auth
# ---------------------------------------------------------------------------


def test_01_schema_idempotency_lookup_and_auth(client: Any, db_conn: sqlite3.Connection) -> None:
    # Re-run init_db() a second time to verify idempotency.
    init_db()

    holding_cols = {row[1] for row in db_conn.execute("PRAGMA table_info(holdings)").fetchall()}
    assert "asset_class" in holding_cols
    assert "expense_ratio" in holding_cols

    target_tbl = db_conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name = 'portfolio_target_allocation'"
    ).fetchone()
    assert target_tbl is not None

    # Case-insensitive lookup for VOO
    resp = client.get("/api/holdings/lookup", params={"symbol": "voo"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "symbol": "VOO",
        "found": True,
        "name": "Vanguard S&P 500 ETF",
        "asset_class": "us_stocks",
        "expense_ratio": 0.03,
    }

    expected_defaults = {
        "VTI": ("us_stocks", 0.03),
        "VXUS": ("intl_stocks", 0.07),
        "BND": ("bonds", 0.03),
        "QQQ": ("us_stocks", 0.20),
        "SCHD": ("us_stocks", 0.06),
    }
    for sym, (exp_cls, exp_er) in expected_defaults.items():
        r = client.get("/api/holdings/lookup", params={"symbol": sym})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["symbol"] == sym
        assert body["found"] is True
        assert isinstance(body["name"], str) and body["name"]
        assert body["asset_class"] == exp_cls
        assert body["expense_ratio"] == pytest.approx(exp_er)

    # Unknown symbol
    miss = client.get("/api/holdings/lookup", params={"symbol": "ZZZZZ"})
    assert miss.status_code == 200, miss.text
    assert miss.json() == {
        "symbol": "ZZZZZ",
        "found": False,
        "name": None,
        "asset_class": None,
        "expense_ratio": None,
    }

    # Full catalog (no symbol parameter)
    catalog = client.get("/api/holdings/lookup")
    assert catalog.status_code == 200, catalog.text
    funds = catalog.json()["funds"]
    assert len(funds) >= 50
    symbols = [f["symbol"] for f in funds]
    assert symbols == sorted(symbols)

    # Unauthenticated checks when session cookie is cleared
    client.cookies.clear()
    assert client.get("/api/holdings/lookup").status_code == 401
    assert (
        client.post(
            "/api/holdings",
            json={"account_id": 1, "symbol": "VOO", "value": 1000.0},
        ).status_code
        == 401
    )
    assert client.patch("/api/holdings/1", json={"asset_class": "us_stocks"}).status_code == 401
    assert client.delete("/api/holdings/1").status_code == 401
    assert client.get("/api/portfolio/analysis").status_code == 401
    assert (
        client.put("/api/portfolio/targets", json={"targets": {"us_stocks": 100.0}}).status_code
        == 401
    )


# ---------------------------------------------------------------------------
# Criterion 2: Holdings CRUD, auto-fill, explicit overrides, CSV import, 422/404
# ---------------------------------------------------------------------------


def test_02_holdings_crud_import_and_validation(client: Any) -> None:
    acct_a = _create_account(client, "Brokerage A", "investment", "taxable")
    acct_b = _create_account(client, "Brokerage B", "investment", "taxable")

    # Verify CSV import endpoint setup first before 003 assertions
    csv_text = (
        "symbol,description,shares,price,value\n"
        "VTI,,10,250,2500\n"
        "BND,Vanguard Bond,20,75,1500\n"
        "ACME,Acme Corp,5,100,500\n"
    )
    imp = client.post(
        "/api/import/holdings",
        params={"account_id": acct_b, "as_of_date": "2026-03-01"},
        files={"file": ("holdings.csv", io.BytesIO(csv_text.encode("utf-8")), "text/csv")},
    )
    assert imp.status_code == 200, f"import/holdings failed: {imp.status_code} {imp.text}"

    # POST /api/holdings auto-fills VOO metadata and computes value = shares * price
    r1 = client.post(
        "/api/holdings",
        json={"account_id": acct_a, "symbol": "voo", "shares": 10, "price": 500.0},
    )
    assert r1.status_code == 200, r1.text
    h1 = r1.json()
    assert h1["symbol"] == "VOO"
    assert h1["value"] == pytest.approx(5000.0)
    assert h1["asset_class"] == "us_stocks"
    assert h1["expense_ratio"] == pytest.approx(0.03)
    assert h1["description"] == "Vanguard S&P 500 ETF"

    # Explicit expense_ratio: 0.05 and explicit asset_class: null preserved
    r2 = client.post(
        "/api/holdings",
        json={
            "account_id": acct_a,
            "symbol": "VOO",
            "value": 2500.0,
            "expense_ratio": 0.05,
            "asset_class": None,
        },
    )
    assert r2.status_code == 200, r2.text
    h2 = r2.json()
    assert h2["expense_ratio"] == pytest.approx(0.05)
    assert h2["asset_class"] is None

    # GET /api/holdings?account_id=acct_b returns only acct_b holdings
    list_b = client.get("/api/holdings", params={"account_id": acct_b})
    assert list_b.status_code == 200, list_b.text
    by_sym_b = {row["symbol"]: row for row in list_b.json()}
    assert set(by_sym_b.keys()) == {"VTI", "BND", "ACME"}
    assert all(row["account_id"] == acct_b for row in list_b.json())
    assert by_sym_b["VTI"]["asset_class"] == "us_stocks"
    assert by_sym_b["VTI"]["expense_ratio"] == pytest.approx(0.03)
    assert by_sym_b["BND"]["asset_class"] == "bonds"
    assert by_sym_b["BND"]["expense_ratio"] == pytest.approx(0.03)
    assert by_sym_b["ACME"]["asset_class"] is None
    assert by_sym_b["ACME"]["expense_ratio"] is None

    # GET /api/holdings without account_id returns all holdings across accounts
    list_all = client.get("/api/holdings")
    assert list_all.status_code == 200, list_all.text
    all_rows = list_all.json()
    assert len(all_rows) == 5
    for row in all_rows:
        assert "asset_class" in row
        assert "expense_ratio" in row

    # PATCH /api/holdings/{id} partial updates without clobbering sibling fields
    hid = h1["id"]
    p1 = client.patch(f"/api/holdings/{hid}", json={"asset_class": "single_stock"})
    assert p1.status_code == 200, p1.text
    assert p1.json()["asset_class"] == "single_stock"
    assert p1.json()["expense_ratio"] == pytest.approx(0.03)

    p2 = client.patch(f"/api/holdings/{hid}", json={"expense_ratio": 0.0})
    assert p2.status_code == 200, p2.text
    assert p2.json()["expense_ratio"] == 0.0
    assert p2.json()["asset_class"] == "single_stock"

    p3 = client.patch(f"/api/holdings/{hid}", json={"asset_class": None})
    assert p3.status_code == 200, p3.text
    assert p3.json()["asset_class"] is None
    assert p3.json()["expense_ratio"] == 0.0

    # Re-running init_db() must NOT overwrite explicit NULL or user edits
    init_db()
    after_reinit = {
        row["id"]: row for row in client.get("/api/holdings", params={"account_id": acct_a}).json()
    }
    assert after_reinit[hid]["asset_class"] is None
    assert after_reinit[hid]["expense_ratio"] == 0.0

    # Validation errors (422) and missing IDs (404)
    for bad_cls in ("crypto", "unclassified"):
        assert (
            client.post(
                "/api/holdings",
                json={
                    "account_id": acct_a,
                    "symbol": "VOO",
                    "value": 100.0,
                    "asset_class": bad_cls,
                },
            ).status_code
            == 422
        )
        assert (
            client.patch(f"/api/holdings/{hid}", json={"asset_class": bad_cls}).status_code == 422
        )

    for bad_er in (-0.01, 10.01, "NaN", "Infinity"):
        assert (
            client.post(
                "/api/holdings",
                json={
                    "account_id": acct_a,
                    "symbol": "VOO",
                    "value": 100.0,
                    "expense_ratio": bad_er,
                },
            ).status_code
            == 422
        )
        assert (
            client.patch(f"/api/holdings/{hid}", json={"expense_ratio": bad_er}).status_code == 422
        )

    raw_nan = client.post(
        "/api/holdings",
        content=f'{{"account_id": {acct_a}, "symbol": "VOO", "value": 100.0, "expense_ratio": NaN}}',
        headers={"Content-Type": "application/json"},
    )
    assert raw_nan.status_code == 422

    assert (
        client.post(
            "/api/holdings",
            json={"account_id": 999999, "symbol": "VOO", "value": 100.0},
        ).status_code
        == 404
    )
    assert client.patch("/api/holdings/999999", json={"asset_class": "bonds"}).status_code == 404
    assert client.delete("/api/holdings/999999").status_code == 404

    # DELETE /api/holdings/{id}
    del_resp = client.delete(f"/api/holdings/{hid}")
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json() == {"deleted": True, "id": hid}

    remaining_ids = {row["id"] for row in client.get("/api/holdings").json()}
    assert hid not in remaining_ids


# ---------------------------------------------------------------------------
# Criterion 3: Empty DB contract & per-account MAX(as_of_date) snapshot filter
# ---------------------------------------------------------------------------


def test_03_empty_portfolio_and_latest_snapshot_per_account(client: Any) -> None:
    empty = client.get("/api/portfolio/analysis")
    assert empty.status_code == 200, empty.text
    data = empty.json()

    assert data["total_holdings_value_usd"] == 0.0
    assert data["holdings_count"] == 0
    assert data["accounts_with_holdings"] == 0
    assert data["accounts_without_holdings"] == []
    assert data["has_targets"] is False
    assert data["allocation"] == []

    fees = data["fees"]
    assert fees["weighted_expense_ratio_pct"] is None
    assert fees["annual_fee_cost_usd"] == 0.0
    assert fees["fee_drag_10yr_usd"] == 0.0
    assert fees["rated_value_usd"] == 0.0
    assert fees["unrated_value_usd"] == 0.0
    assert fees["rated_holdings_count"] == 0
    assert fees["unrated_holdings_count"] == 0
    assert fees["coverage_pct"] == 0.0
    assert fees["assumed_return_pct"] == 7.0
    assert fees["holdings"] == []

    conc = data["concentration"]
    assert conc["include_unvested_rsu"] is False
    assert conc["denominator_usd"] == 0.0
    assert conc["unvested_rsu_value_usd"] == 0.0
    assert conc["alerts_count"] == 0
    assert conc["warning_count"] == 0
    assert conc["high_alert_count"] == 0
    assert conc["positions"] == []

    loc = data["asset_location"]
    assert loc["rows"] == []
    for key in (
        "taxable_usd",
        "tax_deferred_usd",
        "roth_usd",
        "total_usd",
        "taxable_pct",
        "tax_deferred_pct",
        "roth_pct",
    ):
        assert loc["bucket_totals"][key] == 0.0

    # Account A: imported on 2026-01-31 ($50k VOO), re-imported on 2026-02-28 ($60k VOO + $0 OLD)
    # Account B: imported only on 2026-01-15 ($40k BND)
    acct_a = _create_account(client, "Account A", "investment", "taxable")
    acct_b = _create_account(client, "Account B", "retirement", "pretax")

    assert (
        client.post(
            "/api/holdings",
            json={
                "account_id": acct_a,
                "symbol": "VOO",
                "value": 50000.0,
                "as_of_date": "2026-01-31",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/holdings",
            json={
                "account_id": acct_a,
                "symbol": "VOO",
                "value": 60000.0,
                "as_of_date": "2026-02-28",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/holdings",
            json={
                "account_id": acct_a,
                "symbol": "OLD",
                "value": 0.0,
                "as_of_date": "2026-02-28",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/holdings",
            json={
                "account_id": acct_b,
                "symbol": "BND",
                "value": 40000.0,
                "as_of_date": "2026-01-15",
            },
        ).status_code
        == 200
    )

    res = client.get("/api/portfolio/analysis")
    assert res.status_code == 200, res.text
    snap = res.json()
    assert snap["total_holdings_value_usd"] == pytest.approx(100000.0)
    assert snap["holdings_count"] == 2
    assert snap["accounts_with_holdings"] == 2


# ---------------------------------------------------------------------------
# Criterion 4: FX conversion, unclassified bucket, canonical order, missing list
# ---------------------------------------------------------------------------


def test_04_multicurrency_allocation_and_accounts_without_holdings(
    client: Any, db_conn: sqlite3.Connection
) -> None:
    _set_fx_rate(db_conn, "EUR", 1.10)

    usd_acct = _create_account(client, "USD Brokerage", "investment", "taxable", "USD")
    eur_acct = _create_account(client, "EUR Investment", "investment", "taxable", "EUR")
    _create_account(client, "Kids 529 Plan", "529", None, "USD")
    _create_account(client, "Family Checking", "checking", None, "USD")
    _create_account(client, "Auto Loan", "loan", None, "USD")

    assert (
        client.post(
            "/api/holdings",
            json={"account_id": usd_acct, "symbol": "VTI", "value": 60000.0},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/holdings",
            json={
                "account_id": usd_acct,
                "symbol": "MYSTERY",
                "value": 20000.0,
                "asset_class": None,
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/holdings",
            json={"account_id": eur_acct, "symbol": "VWCE", "value": 10000.0},
        ).status_code
        == 200
    )

    resp = client.get("/api/portfolio/analysis")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["total_holdings_value_usd"] == pytest.approx(91000.0)
    alloc = body["allocation"]
    assert [row["asset_class"] for row in alloc] == [
        "us_stocks",
        "intl_stocks",
        "unclassified",
    ]

    by_cls = {row["asset_class"]: row for row in alloc}
    assert by_cls["us_stocks"]["actual_value_usd"] == pytest.approx(60000.0)
    assert by_cls["us_stocks"]["actual_pct"] == pytest.approx(65.93)
    assert by_cls["intl_stocks"]["actual_value_usd"] == pytest.approx(11000.0)
    assert by_cls["intl_stocks"]["actual_pct"] == pytest.approx(12.09)
    assert by_cls["unclassified"]["actual_value_usd"] == pytest.approx(20000.0)
    assert by_cls["unclassified"]["actual_pct"] == pytest.approx(21.98)

    assert body["accounts_without_holdings"] == ["Kids 529 Plan"]


# ---------------------------------------------------------------------------
# Criterion 5: Target allocation mix, drift calculations, validation, and reset
# ---------------------------------------------------------------------------


def test_05_targets_drift_validation_and_clear(client: Any) -> None:
    acct = _create_account(client, "Core Portfolio", "investment", "taxable")
    assert (
        client.post(
            "/api/holdings",
            json={"account_id": acct, "symbol": "VTI", "value": 70000.0},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/holdings",
            json={"account_id": acct, "symbol": "BND", "value": 20000.0},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/holdings",
            json={
                "account_id": acct,
                "symbol": "UNKNOWN1",
                "value": 10000.0,
                "asset_class": None,
            },
        ).status_code
        == 200
    )

    put_ok = client.put(
        "/api/portfolio/targets",
        json={"targets": {"us_stocks": 60, "intl_stocks": 20, "bonds": 20}},
    )
    assert put_ok.status_code == 200, put_ok.text
    put_body = put_ok.json()
    assert put_body["has_targets"] is True
    assert put_body["targets"] == {
        "us_stocks": 60.0,
        "intl_stocks": 20.0,
        "bonds": 20.0,
    }

    analysis = client.get("/api/portfolio/analysis").json()
    assert analysis["has_targets"] is True
    alloc = analysis["allocation"]
    assert [r["asset_class"] for r in alloc] == [
        "us_stocks",
        "intl_stocks",
        "bonds",
        "unclassified",
    ]
    by_cls = {r["asset_class"]: r for r in alloc}

    assert by_cls["us_stocks"]["actual_pct"] == pytest.approx(70.0)
    assert by_cls["us_stocks"]["target_pct"] == pytest.approx(60.0)
    assert by_cls["us_stocks"]["drift_pct"] == pytest.approx(10.0)
    assert by_cls["us_stocks"]["drift_usd"] == pytest.approx(10000.0)

    assert by_cls["intl_stocks"]["actual_value_usd"] == pytest.approx(0.0)
    assert by_cls["intl_stocks"]["actual_pct"] == pytest.approx(0.0)
    assert by_cls["intl_stocks"]["target_pct"] == pytest.approx(20.0)
    assert by_cls["intl_stocks"]["drift_pct"] == pytest.approx(-20.0)
    assert by_cls["intl_stocks"]["drift_usd"] == pytest.approx(-20000.0)

    assert by_cls["bonds"]["actual_pct"] == pytest.approx(20.0)
    assert by_cls["bonds"]["target_pct"] == pytest.approx(20.0)
    assert by_cls["bonds"]["drift_pct"] == pytest.approx(0.0)
    assert by_cls["bonds"]["drift_usd"] == pytest.approx(0.0)

    assert by_cls["unclassified"]["actual_pct"] == pytest.approx(10.0)
    assert by_cls["unclassified"]["target_pct"] == pytest.approx(0.0)
    assert by_cls["unclassified"]["drift_pct"] == pytest.approx(10.0)
    assert by_cls["unclassified"]["drift_usd"] == pytest.approx(10000.0)

    # Invalid target payloads return 422 without altering saved targets
    invalid_target_payloads: list[dict[str, Any]] = [
        {"targets": {"us_stocks": 55, "intl_stocks": 20, "bonds": 20}},  # sum 95
        {"targets": {"us_stocks": 65, "intl_stocks": 20, "bonds": 20}},  # sum 105
        {"targets": {"us_stocks": 80, "unclassified": 20}},  # unclassified forbidden
        {"targets": {"us_stocks": 80, "crypto": 20}},  # unknown key
        {"targets": {"us_stocks": 110, "bonds": -10}},  # negative & > 100
        {"targets": {"us_stocks": 105}},  # > 100
        {"targets": {"us_stocks": "NaN", "bonds": 100}},  # non-finite
        {"targets": {"us_stocks": "Infinity"}},  # non-finite
    ]
    for bad_payload in invalid_target_payloads:
        r_bad = client.put("/api/portfolio/targets", json=bad_payload)
        assert r_bad.status_code == 422, f"Expected 422 for {bad_payload}, got {r_bad.status_code}"

    raw_nan_target = client.put(
        "/api/portfolio/targets",
        content='{"targets": {"us_stocks": NaN, "bonds": 100}}',
        headers={"Content-Type": "application/json"},
    )
    assert raw_nan_target.status_code == 422

    # Saved targets remain intact after rejected updates
    still_saved = client.get("/api/portfolio/analysis").json()
    assert still_saved["has_targets"] is True
    assert still_saved["targets"] == {
        "us_stocks": 60.0,
        "intl_stocks": 20.0,
        "bonds": 20.0,
    }

    # Clear targets with empty dict
    cleared = client.put("/api/portfolio/targets", json={"targets": {}})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["has_targets"] is False
    assert cleared.json()["targets"] == {}

    after_clear = client.get("/api/portfolio/analysis").json()
    assert after_clear["has_targets"] is False
    for row in after_clear["allocation"]:
        assert row["target_pct"] is None
        assert row["drift_pct"] is None
        assert row["drift_usd"] is None


# ---------------------------------------------------------------------------
# Criterion 6: Weighted ER, explicit 0.0% vs NULL, and 10-year fee drag
# ---------------------------------------------------------------------------


def _insert_retirement_assumption_return_pct(
    db_conn: sqlite3.Connection, annual_return_pct: float
) -> None:
    db_conn.execute("DELETE FROM retirement_assumptions")
    ra_cols = {
        r[1]: r for r in db_conn.execute("PRAGMA table_info(retirement_assumptions)").fetchall()
    }
    assert "annual_return_pct" in ra_cols, f"Unexpected cols: {list(ra_cols.keys())}"
    insert_cols: list[str] = []
    insert_vals: list[Any] = []
    defaults_map: dict[str, Any] = {
        "annual_return_pct": annual_return_pct,
        "inflation_pct": 2.5,
        "safe_withdrawal_rate_pct": 4.0,
        "swr_pct": 4.0,
        "current_age": 38,
        "retirement_age": 60,
        "life_expectancy_age": 90,
        "end_age": 90,
        "desired_annual_spending": 80000.0,
        "target_annual_spending": 80000.0,
        "annual_spending": 80000.0,
        "annual_contribution": 30000.0,
        "monthly_contribution": 2500.0,
        "social_security_annual": 0.0,
        "tax_rate_pct": 15.0,
        "effective_tax_rate_pct": 15.0,
        "updated_at": "2026-03-01T00:00:00Z",
    }
    for col_name, col_info in ra_cols.items():
        if col_name == "id":
            continue
        if col_name in defaults_map:
            insert_cols.append(col_name)
            insert_vals.append(defaults_map[col_name])
        elif col_info[3] == 1 and col_info[4] is None:
            col_type = (col_info[2] or "").upper()
            insert_cols.append(col_name)
            insert_vals.append(1 if "INT" in col_type or "REAL" in col_type else "default")
    placeholders = ", ".join("?" for _ in insert_cols)
    db_conn.execute(
        f"INSERT INTO retirement_assumptions ({', '.join(insert_cols)}) VALUES ({placeholders})",
        insert_vals,
    )
    db_conn.commit()


def test_06_fund_fees_weighted_er_and_10yr_drag(client: Any, db_conn: sqlite3.Connection) -> None:
    # Verify retirement_assumptions insert & cleanup works cleanly on current schema
    _insert_retirement_assumption_return_pct(db_conn, 6.0)
    db_conn.execute("DELETE FROM retirement_assumptions")
    db_conn.commit()

    acct = _create_account(client, "Fee Test Account", "investment", "taxable")
    holdings_in = [
        {"account_id": acct, "symbol": "VTI", "value": 500000.0, "expense_ratio": 0.03},
        {
            "account_id": acct,
            "symbol": "ACTIVE",
            "value": 300000.0,
            "asset_class": "us_stocks",
            "expense_ratio": 0.75,
        },
        {
            "account_id": acct,
            "symbol": "AAPL",
            "value": 100000.0,
            "asset_class": "single_stock",
            "expense_ratio": 0.0,
        },
        {
            "account_id": acct,
            "symbol": "UNRATED",
            "value": 100000.0,
            "asset_class": "other",
            "expense_ratio": None,
        },
    ]
    for item in holdings_in:
        r = client.post("/api/holdings", json=item)
        assert r.status_code == 200, r.text

    # When no retirement_assumptions row exists -> assumed_return_pct defaults to 7.0
    default_res = client.get("/api/portfolio/analysis")
    assert default_res.status_code == 200, default_res.text
    assert default_res.json()["fees"]["assumed_return_pct"] == pytest.approx(7.0)

    # Insert retirement_assumptions row with annual_return_pct = 6.0
    _insert_retirement_assumption_return_pct(db_conn, 6.0)

    res = client.get("/api/portfolio/analysis")
    assert res.status_code == 200, res.text
    fees = res.json()["fees"]

    assert fees["rated_value_usd"] == pytest.approx(900000.0)
    assert fees["unrated_value_usd"] == pytest.approx(100000.0)
    assert fees["rated_holdings_count"] == 3
    assert fees["unrated_holdings_count"] == 1
    assert fees["coverage_pct"] == pytest.approx(90.0)
    assert fees["annual_fee_cost_usd"] == pytest.approx(2400.0)
    assert fees["weighted_expense_ratio_pct"] == pytest.approx(0.2667)
    assert fees["assumed_return_pct"] == pytest.approx(6.0)

    expected_drag = round(900000.0 * (1.06**10 - (1.06 - 2400.0 / 900000.0) ** 10), 2)
    assert fees["fee_drag_10yr_usd"] == pytest.approx(expected_drag, abs=0.01)

    assert [h["symbol"] for h in fees["holdings"]] == ["ACTIVE", "VTI", "AAPL"]
    assert [h["annual_fee_usd"] for h in fees["holdings"]] == [
        pytest.approx(2250.0),
        pytest.approx(150.0),
        pytest.approx(0.0),
    ]


# ---------------------------------------------------------------------------
# Criterion 7: Single-stock concentration, cross-account merge, exact bounds
# ---------------------------------------------------------------------------


def test_07_single_stock_concentration_and_exact_thresholds(client: Any) -> None:
    brokerage = _create_account(client, "Brokerage", "investment", "taxable")
    roth_ira = _create_account(client, "Roth IRA", "retirement", "roth")

    r_voo = client.post(
        "/api/holdings",
        json={"account_id": brokerage, "symbol": "VOO", "value": 40000.0},
    )
    assert r_voo.status_code == 200, r_voo.text
    voo_id = r_voo.json()["id"]

    r_ok = client.post(
        "/api/holdings",
        json={
            "account_id": brokerage,
            "symbol": "OKCO",
            "value": 10000.0,
            "asset_class": "single_stock",
            "expense_ratio": 0.0,
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    ok_id = r_ok.json()["id"]

    r_warn_1 = client.post(
        "/api/holdings",
        json={
            "account_id": brokerage,
            "symbol": "WARNCO",
            "value": 12000.0,
            "asset_class": "single_stock",
            "expense_ratio": 0.0,
        },
    )
    assert r_warn_1.status_code == 200, r_warn_1.text
    warn_1_id = r_warn_1.json()["id"]

    r_warn_2 = client.post(
        "/api/holdings",
        json={
            "account_id": roth_ira,
            "symbol": "WARNCO",
            "value": 8000.0,
            "asset_class": "single_stock",
            "expense_ratio": 0.0,
        },
    )
    assert r_warn_2.status_code == 200, r_warn_2.text

    r_high = client.post(
        "/api/holdings",
        json={
            "account_id": brokerage,
            "symbol": "HIGHCO",
            "value": 30000.0,
            "asset_class": "single_stock",
            "expense_ratio": 0.0,
        },
    )
    assert r_high.status_code == 200, r_high.text

    res = client.get("/api/portfolio/analysis")
    assert res.status_code == 200, res.text
    conc = res.json()["concentration"]

    by_sym = {p["symbol"]: p for p in conc["positions"]}
    assert "VOO" not in by_sym

    assert by_sym["WARNCO"]["value_usd"] == pytest.approx(20000.0)
    assert by_sym["WARNCO"]["pct_of_portfolio"] == pytest.approx(20.0)
    assert by_sym["WARNCO"]["severity"] == "warning"
    assert set(by_sym["WARNCO"]["account_names"]) == {"Brokerage", "Roth IRA"}

    assert by_sym["OKCO"]["value_usd"] == pytest.approx(10000.0)
    assert by_sym["OKCO"]["pct_of_portfolio"] == pytest.approx(10.0)
    assert by_sym["OKCO"]["severity"] == "ok"

    assert by_sym["HIGHCO"]["value_usd"] == pytest.approx(30000.0)
    assert by_sym["HIGHCO"]["pct_of_portfolio"] == pytest.approx(30.0)
    assert by_sym["HIGHCO"]["severity"] == "high"

    assert conc["warning_count"] == 1
    assert conc["high_alert_count"] == 1
    assert conc["alerts_count"] == conc["warning_count"] + conc["high_alert_count"]

    # Boundary check: $10,001 / $100,000 (10.001% -> warning) and
    # $20,001 / $100,000 (20.001% -> high) keeping denominator == $100,000.
    assert client.patch(f"/api/holdings/{voo_id}", json={"value": 39998.0}).status_code == 200
    assert client.patch(f"/api/holdings/{ok_id}", json={"value": 10001.0}).status_code == 200
    assert client.patch(f"/api/holdings/{warn_1_id}", json={"value": 12001.0}).status_code == 200

    res_bound = client.get("/api/portfolio/analysis").json()["concentration"]
    assert res_bound["denominator_usd"] == pytest.approx(100000.0)
    bound_by_sym = {p["symbol"]: p for p in res_bound["positions"]}
    assert bound_by_sym["OKCO"]["severity"] == "warning"
    assert bound_by_sym["WARNCO"]["severity"] == "high"
    assert res_bound["alerts_count"] == res_bound["warning_count"] + res_bound["high_alert_count"]


# ---------------------------------------------------------------------------
# Criterion 8: Unvested RSU toggle, card isolation, and single-stock merge
# ---------------------------------------------------------------------------


def test_08_unvested_rsu_concentration_toggle_and_merge(
    client: Any, db_conn: sqlite3.Connection
) -> None:
    brokerage = _create_account(client, "Joint Brokerage", "investment", "taxable", "USD")
    rsu_acct = _create_account(client, "Alex RSU Plan", "investment", "taxable", "USD")

    # Insert an unvested RSU grant worth $30,000 on Alex RSU Plan
    db_conn.execute(
        """
        INSERT INTO equity_grants (
            account_id, award_year, grant_price, vested_quantity,
            unvested_quantity, current_value, next_vest_date, as_of_date
        ) VALUES (?, 2026, 100.0, 0.0, 300.0, 30000.0, '2027-03-15', '2026-03-01')
        """,
        (rsu_acct,),
    )
    db_conn.commit()

    nw = client.get("/api/networth")
    assert nw.status_code == 200, nw.text
    assert nw.json()["unvested_equity_value"] == pytest.approx(30000.0)

    assert (
        client.post(
            "/api/holdings",
            json={"account_id": brokerage, "symbol": "VOO", "value": 100000.0},
        ).status_code
        == 200
    )

    # Default include_unvested_rsu=false
    r_off = client.get("/api/portfolio/analysis")
    assert r_off.status_code == 200, r_off.text
    d_off = r_off.json()
    c_off = d_off["concentration"]
    assert c_off["include_unvested_rsu"] is False
    assert c_off["denominator_usd"] == pytest.approx(100000.0)
    assert c_off["unvested_rsu_value_usd"] == pytest.approx(30000.0)
    assert c_off["positions"] == []
    assert c_off["alerts_count"] == 0

    # Toggled on: include_unvested_rsu=true
    r_on = client.get("/api/portfolio/analysis", params={"include_unvested_rsu": "true"})
    assert r_on.status_code == 200, r_on.text
    d_on = r_on.json()
    c_on = d_on["concentration"]
    assert c_on["include_unvested_rsu"] is True
    assert c_on["denominator_usd"] == pytest.approx(130000.0)
    assert len(c_on["positions"]) == 1
    pos = c_on["positions"][0]
    assert pos["value_usd"] == pytest.approx(30000.0)
    assert pos["pct_of_portfolio"] == pytest.approx(23.08)
    assert pos["severity"] == "high"
    assert pos["source"] == "unvested_rsu"

    # Allocation, fees, and asset_location remain strictly unchanged
    assert d_on["total_holdings_value_usd"] == pytest.approx(100000.0)
    assert d_on["allocation"] == d_off["allocation"]
    assert d_on["fees"] == d_off["fees"]
    assert d_on["asset_location"] == d_off["asset_location"]

    # Add single_stock ACME ($10,000) on Alex RSU Plan -> merges into ACME ($40,000)
    assert (
        client.post(
            "/api/holdings",
            json={
                "account_id": rsu_acct,
                "symbol": "ACME",
                "value": 10000.0,
                "asset_class": "single_stock",
                "expense_ratio": 0.0,
            },
        ).status_code
        == 200
    )
    r_merged = client.get("/api/portfolio/analysis", params={"include_unvested_rsu": "true"})
    assert r_merged.status_code == 200, r_merged.text
    c_merged = r_merged.json()["concentration"]
    assert c_merged["denominator_usd"] == pytest.approx(140000.0)
    assert len(c_merged["positions"]) == 1
    m_pos = c_merged["positions"][0]
    assert m_pos["symbol"] == "ACME"
    assert m_pos["value_usd"] == pytest.approx(40000.0)
    assert m_pos["source"] == "holdings_and_rsu"


# ---------------------------------------------------------------------------
# Criterion 9: Asset location matrix across taxable, tax-deferred, and Roth
# ---------------------------------------------------------------------------


def test_09_asset_location_matrix_and_mixed_401k_split(
    client: Any, db_conn: sqlite3.Connection
) -> None:
    taxable_acct = _create_account(client, "Taxable Brokerage", "investment", "taxable")
    k401_acct = _create_account(client, "Employer 401(k)", "retirement", "pretax")
    roth_acct = _create_account(client, "Roth IRA", "retirement", "roth")
    plan529_acct = _create_account(client, "Child 529", "529", None)

    # Populate retirement_contribution_sources on k401_acct: 75% pretax / 25% roth
    db_conn.execute(
        "INSERT INTO retirement_contribution_sources "
        "(account_id, month, source_name, tax_bucket, balance) VALUES (?, '2026-02', 'Employee Pre-Tax', 'pretax', 90000.0)",
        (k401_acct,),
    )
    db_conn.execute(
        "INSERT INTO retirement_contribution_sources "
        "(account_id, month, source_name, tax_bucket, balance) VALUES (?, '2026-02', 'Roth 401(k)', 'roth', 30000.0)",
        (k401_acct,),
    )
    db_conn.commit()

    holdings_setup = [
        {"account_id": taxable_acct, "symbol": "VTI", "value": 100000.0},
        {"account_id": taxable_acct, "symbol": "BND", "value": 20000.0},
        {"account_id": k401_acct, "symbol": "VTI", "value": 80000.0},
        {"account_id": k401_acct, "symbol": "BND", "value": 40000.0},
        {"account_id": roth_acct, "symbol": "VXUS", "value": 50000.0},
        {"account_id": plan529_acct, "symbol": "VOO", "value": 10000.0},
    ]
    for h in holdings_setup:
        resp = client.post("/api/holdings", json=h)
        assert resp.status_code == 200, resp.text

    res = client.get("/api/portfolio/analysis")
    assert res.status_code == 200, res.text
    loc = res.json()["asset_location"]

    assert [r["asset_class"] for r in loc["rows"]] == [
        "us_stocks",
        "intl_stocks",
        "bonds",
    ]
    rows = {r["asset_class"]: r for r in loc["rows"]}

    assert rows["us_stocks"]["taxable_usd"] == pytest.approx(100000.0)
    assert rows["us_stocks"]["tax_deferred_usd"] == pytest.approx(60000.0)
    assert rows["us_stocks"]["roth_usd"] == pytest.approx(30000.0)
    assert rows["us_stocks"]["total_usd"] == pytest.approx(190000.0)

    assert rows["intl_stocks"]["taxable_usd"] == pytest.approx(0.0)
    assert rows["intl_stocks"]["tax_deferred_usd"] == pytest.approx(0.0)
    assert rows["intl_stocks"]["roth_usd"] == pytest.approx(50000.0)
    assert rows["intl_stocks"]["total_usd"] == pytest.approx(50000.0)

    assert rows["bonds"]["taxable_usd"] == pytest.approx(20000.0)
    assert rows["bonds"]["tax_deferred_usd"] == pytest.approx(30000.0)
    assert rows["bonds"]["roth_usd"] == pytest.approx(10000.0)
    assert rows["bonds"]["total_usd"] == pytest.approx(60000.0)

    totals = loc["bucket_totals"]
    assert totals["taxable_usd"] == pytest.approx(120000.0)
    assert totals["taxable_pct"] == pytest.approx(40.0)
    assert totals["tax_deferred_usd"] == pytest.approx(90000.0)
    assert totals["tax_deferred_pct"] == pytest.approx(30.0)
    assert totals["roth_usd"] == pytest.approx(90000.0)
    assert totals["roth_pct"] == pytest.approx(30.0)
    assert totals["total_usd"] == pytest.approx(300000.0)


# ---------------------------------------------------------------------------
# Criterion 10: Pre-003 SQLite backup restore + seed_demo_db.py verification
# ---------------------------------------------------------------------------


def test_10a_pre_003_backup_restore_migrates_and_backfills(
    client: Any, db_conn: sqlite3.Connection, tmp_path: Any
) -> None:
    user_cols = [r[1] for r in db_conn.execute("PRAGMA table_info(users)").fetchall()]
    pw_hash, pw_salt = hash_password("2468")
    hash_col = [c for c in user_cols if "hash" in c][0]
    db_conn.execute(f"UPDATE users SET {hash_col} = ?, salt = ?", (pw_hash, pw_salt))
    db_conn.commit()

    acct_id = _create_account(client, "Legacy Brokerage", "investment", "taxable")

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200
    pre_003_db = tmp_path / "pre_003_backup.db"
    pre_003_db.write_bytes(backup_resp.content)

    # Downgrade the backup file to pre-003 schema (no asset_class, expense_ratio, or target table)
    conn = sqlite3.connect(str(pre_003_db))
    try:
        conn.execute("DROP TABLE IF EXISTS portfolio_target_allocation")
        conn.execute("DROP TABLE IF EXISTS holdings")
        conn.execute(
            """
            CREATE TABLE holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                description TEXT,
                shares REAL,
                price REAL,
                value REAL,
                as_of_date TEXT NOT NULL,
                import_batch_id TEXT,
                FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            "INSERT INTO holdings (account_id, symbol, description, shares, price, value, as_of_date) "
            "VALUES (?, 'VOO', NULL, 10.0, 500.0, 5000.0, '2026-02-01')",
            (acct_id,),
        )
        conn.commit()

        legacy_cols = {r[1] for r in conn.execute("PRAGMA table_info(holdings)").fetchall()}
        assert "asset_class" not in legacy_cols
        assert "expense_ratio" not in legacy_cols
    finally:
        conn.close()

    restore_resp = client.post(
        "/api/restore",
        data={"pin": "2468"},
        files={
            "file": (
                "pre_003_backup.db",
                io.BytesIO(pre_003_db.read_bytes()),
                "application/octet-stream",
            )
        },
    )
    assert restore_resp.status_code == 200, (
        f"restore failed: {restore_resp.status_code} {restore_resp.text}"
    )

    holdings_resp = client.get("/api/holdings", params={"account_id": acct_id})
    assert holdings_resp.status_code == 200, holdings_resp.text
    rows = holdings_resp.json()
    assert len(rows) == 1
    assert rows[0]["symbol"] == "VOO"
    assert rows[0]["asset_class"] == "us_stocks"
    assert rows[0]["expense_ratio"] == pytest.approx(0.03)

    analysis_resp = client.get("/api/portfolio/analysis")
    assert analysis_resp.status_code == 200, analysis_resp.text
    assert analysis_resp.json()["total_holdings_value_usd"] == pytest.approx(5000.0)


def test_10b_seed_demo_db_portfolio_analysis_and_networth_invariants(client: Any) -> None:
    seed(client)

    nw_resp = client.get("/api/networth")
    assert nw_resp.status_code == 200, nw_resp.text
    nw = nw_resp.json()
    assert nw["totals"]["net_worth"] == pytest.approx(1853850.0)
    assert nw["unvested_equity_value"] == pytest.approx(70000.0)

    pa_resp = client.get("/api/portfolio/analysis")
    assert pa_resp.status_code == 200, pa_resp.text
    pa = pa_resp.json()

    assert pa["total_holdings_value_usd"] == pytest.approx(1297650.0)
    assert pa["accounts_with_holdings"] == 3
    assert pa["has_targets"] is True
    assert pa["fees"]["weighted_expense_ratio_pct"] is not None
    assert pa["fees"]["weighted_expense_ratio_pct"] > 0

    assert pa["concentration"]["warning_count"] >= 1
    acme_positions = [p for p in pa["concentration"]["positions"] if p["symbol"] == "ACME"]
    assert len(acme_positions) == 1
    assert acme_positions[0]["pct_of_portfolio"] > 10.0

    bt = pa["asset_location"]["bucket_totals"]
    assert bt["taxable_usd"] > 0
    assert bt["tax_deferred_usd"] > 0
    assert bt["roth_usd"] > 0


# ---------------------------------------------------------------------------
# Criterion 11: Document structure contract via GET /
# ---------------------------------------------------------------------------


def test_11_document_dom_contract_investments_tab(client: Any) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    doc = _parse_html(resp.text)

    tab_inv = doc.find_by_id("tab-investments")
    assert tab_inv is not None, "#tab-investments missing"

    pa_section = tab_inv.find_by_id("portfolio-analysis-section")
    assert pa_section is not None, "#portfolio-analysis-section missing inside #tab-investments"

    # Card 1: Allocation
    alloc_card = pa_section.find_by_id("portfolio-allocation-card")
    assert alloc_card is not None
    chart = alloc_card.find_by_id("portfolio-allocation-chart")
    assert chart is not None and chart.tag == "canvas"
    assert alloc_card.find_by_id("portfolio-allocation-table") is not None
    assert alloc_card.find_by_id("portfolio-edit-targets-btn") is not None
    assert alloc_card.find_by_id("portfolio-targets-editor") is not None

    # Card 2: Fees
    fees_card = pa_section.find_by_id("portfolio-fees-card")
    assert fees_card is not None
    assert fees_card.find_by_id("portfolio-weighted-er") is not None
    assert fees_card.find_by_id("portfolio-annual-fee") is not None
    assert fees_card.find_by_id("portfolio-fee-drag-10yr") is not None

    # Card 3: Concentration
    conc_card = pa_section.find_by_id("portfolio-concentration-card")
    assert conc_card is not None
    rsu_toggle = conc_card.find_by_id("portfolio-include-rsu")
    assert rsu_toggle is not None
    assert rsu_toggle.tag == "input"
    assert (rsu_toggle.attrs.get("type") or "").lower() == "checkbox"
    assert conc_card.find_by_id("portfolio-concentration-list") is not None

    # Card 4: Asset Location Matrix wrapped in .table-scroll or .mobile-scroll-wrap
    loc_card = pa_section.find_by_id("portfolio-location-card")
    assert loc_card is not None
    loc_table = loc_card.find_by_id("portfolio-location-table")
    assert loc_table is not None
    anc = loc_table.parent
    wrapped_in_scroll = False
    while anc is not None and anc is not loc_card.parent:
        if anc.classes & {"table-scroll", "mobile-scroll-wrap"}:
            wrapped_in_scroll = True
            break
        anc = anc.parent
    assert wrapped_in_scroll, (
        "#portfolio-location-table must be wrapped in .table-scroll or .mobile-scroll-wrap"
    )

    # Preserved elements & absent bulk-import forms inside #tab-investments
    inv_table = tab_inv.find_by_id("inv-accounts-table")
    assert inv_table is not None
    assert "mobile-cards-table" in inv_table.classes

    holdings_card = tab_inv.find_by_id("holdings-card")
    assert holdings_card is not None
    holdings_table_wrap = tab_inv.find_by_id("holdings-table-wrap")
    assert holdings_table_wrap is not None
    assert tab_inv.find_by_id("equity-comp-card") is not None

    assert tab_inv.find_by_id("holdings-import-form") is None
    assert tab_inv.find_by_id("realestate-form") is None

    # #holdings-card button + table headers
    assert holdings_card.find_by_id("add-holding-btn") is not None
    th_texts = [
        n.text().strip().lower() for n in holdings_table_wrap.iter_descendants() if n.tag == "th"
    ]
    assert any("asset class" in t for t in th_texts), f"Missing Asset Class header in {th_texts}"
    assert any("expense ratio" in t for t in th_texts), (
        f"Missing Expense Ratio header in {th_texts}"
    )

    # #add-holding-modal with symbol, value/shares/price, asset_class, and expense_ratio inputs
    modal = doc.find_by_id("add-holding-modal")
    assert modal is not None, "#add-holding-modal missing"
    controls = [n for n in modal.iter_descendants() if n.tag in ("input", "select", "textarea")]
    input_controls = [n for n in controls if n.tag == "input"]
    select_controls = [n for n in controls if n.tag == "select"]
    assert len(input_controls) >= 4, "Expected symbol, shares/price/value, and expense_ratio inputs"
    assert len(select_controls) >= 1, "Expected asset_class <select> in #add-holding-modal"
    modal_searchable = (
        " ".join(
            f"{n.tag}:{n.id or ''}:{n.attrs.get('name') or ''}:{n.attrs.get('placeholder') or ''}"
            for n in controls
        )
        + " "
        + modal.text()
    ).lower()
    assert "symbol" in modal_searchable
    assert any(k in modal_searchable for k in ("value", "shares", "price"))
    assert "asset" in modal_searchable
    assert "expense" in modal_searchable

    # Zero external <script> or <link> CDN URLs
    for node in doc.iter_descendants():
        if node.tag == "script":
            src = (node.attrs.get("src") or "").strip()
            assert not src.startswith(("http://", "https://", "//")), f"External script {src}"
        elif node.tag == "link":
            href = (node.attrs.get("href") or "").strip()
            assert not href.startswith(("http://", "https://", "//")), f"External link {href}"


# ---------------------------------------------------------------------------
# Criterion 12: Inline <script> and <style> contract via GET /
# ---------------------------------------------------------------------------


def test_12_script_and_stylesheet_contract(client: Any) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    html_text = resp.text
    doc = _parse_html(html_text)

    script_text = "\n".join(n.text() for n in doc.iter_descendants() if n.tag == "script")
    style_text = "\n".join(n.text() for n in doc.iter_descendants() if n.tag == "style")

    # Confirm existing loadInvestmentsTab hook can be parsed cleanly
    load_inv_body = _extract_js_function_body(script_text, "loadInvestmentsTab")

    required_functions = (
        "loadPortfolioAnalysis",
        "savePortfolioTargets",
        "updateHoldingMetadata",
        "openAddHoldingModal",
        "submitAddHolding",
        "lookupHoldingSymbol",
    )
    for fn in required_functions:
        assert re.search(rf"(?:function\s+{fn}\b|(?:const|let|var)\s+{fn}\s*=)", script_text), (
            f"Missing JS function {fn}"
        )

    # Match both '/api/...' and `${API}/...` endpoint invocations
    for endpoint_suffix in (
        "/portfolio/analysis",
        "/portfolio/targets",
        "/holdings/lookup",
        "/holdings",
    ):
        assert endpoint_suffix in script_text, (
            f"Missing endpoint call {endpoint_suffix} in <script>"
        )

    load_pa_body = _extract_js_function_body(script_text, "loadPortfolioAnalysis")
    assert re.search(
        r"""renderChart\(\s*['"`]portfolio-allocation-chart['"`]""",
        script_text,
    ), "Expected renderChart('portfolio-allocation-chart', ...)"
    assert re.search(
        r"""type\s*:\s*['"`]doughnut['"`]""",
        script_text,
    ), "Expected Chart.js type 'doughnut' for #portfolio-allocation-chart"

    assert "loadPortfolioAnalysis(" in load_inv_body

    # Money formatting rules
    assert "formatWholeMoney(" in load_pa_body or "formatWholeMoney(" in script_text
    assert "formatExactMoney(" in script_text or "formatDualNativePrimary(" in script_text
    assert re.search(r"\$\$\{[^}`]*toLocaleString\s*\(", script_text) is None, (
        "Found forbidden `$${...toLocaleString(...)}` template"
    )
    assert re.search(r"\$\$\{[^}`]*toFixed\s*\(\s*2\s*\)", script_text) is None, (
        "Found forbidden `$${...toFixed(2)}` template"
    )

    # Responsive .portfolio-alloc-grid CSS (2-column desktop, stacked below 768px) + .tabular-nums
    assert re.search(r"\.portfolio-alloc-grid[^{]*\{[^}]*grid-template-columns\s*:", style_text), (
        "Missing .portfolio-alloc-grid grid-template-columns rule"
    )
    has_desktop_first_media = re.search(
        r"@media\s*\([^)]*max-width\s*:\s*76[78]px[^)]*\)\s*\{[\s\S]*?\.portfolio-alloc-grid[^{]*\{[^}]*(?:grid-template-columns|flex-direction\s*:\s*column)",
        style_text,
    )
    has_mobile_first_media = re.search(
        r"@media\s*\([^)]*min-width\s*:\s*76[89]px[^)]*\)\s*\{[\s\S]*?\.portfolio-alloc-grid[^{]*\{[^}]*grid-template-columns",
        style_text,
    )
    assert has_desktop_first_media or has_mobile_first_media, (
        "Missing responsive 768px @media rule for .portfolio-alloc-grid"
    )

    pa_section = doc.find_by_id("portfolio-analysis-section")
    assert pa_section is not None
    has_tabular_in_pa = any("tabular-nums" in n.classes for n in pa_section.iter_descendants()) or (
        "tabular-nums" in load_pa_body
    )
    assert has_tabular_in_pa and ".tabular-nums" in style_text
