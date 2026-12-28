"""Acceptance tests for Spec 021: Reading layout: accounts sidebar and a separate data-entry page.

Covers API contract criteria (1–4) and document, stylesheet, and script contract
criteria (5–9) from specs/021-reading-layout-sidebar-and-data-entry.md strictly
through the HTTP API client fixture.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable

import pytest

# ---------------------------------------------------------------------------
# API test helpers
# ---------------------------------------------------------------------------


def _create_account(client, name: str, acct_type: str, **extra) -> dict:
    resp = client.post("/api/accounts", json={"name": name, "type": acct_type, **extra})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def _put_fx_rate(client, currency: str, rate_to_usd: float) -> dict:
    resp = client.put(f"/api/fx-rates/{currency}", json={"rate_to_usd": rate_to_usd})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _snapshot_rows(db_conn) -> list[tuple[int, str, float]]:
    rows = db_conn.execute(
        "SELECT account_id, month, balance FROM net_worth_snapshots ORDER BY account_id, month"
    ).fetchall()
    return [(int(r["account_id"]), str(r["month"]), float(r["balance"])) for r in rows]


# ---------------------------------------------------------------------------
# Criterion 1: POST /api/networth/bulk happy path, currency conversion, order, upsert
# ---------------------------------------------------------------------------


def test_ac1_bulk_networth_saves_in_request_order_converts_fx_and_upserts(client, db_conn):
    """AC 1: POST /api/networth/bulk saves USD & non-USD balances in request order and upserts."""
    _put_fx_rate(client, "HKD", 0.128)

    usd_acct = _create_account(client, "Alpha Checking", "checking", currency="USD")
    hkd_acct = _create_account(client, "HK Savings", "savings", currency="HKD")
    untouched_acct = _create_account(client, "Untouched Brokerage", "investment", currency="USD")

    id_usd = usd_acct["id"]
    id_hkd = hkd_acct["id"]
    id_untouched = untouched_acct["id"]

    seed_resp = client.post(
        "/api/networth",
        json={"account_id": id_untouched, "month": "2026-12", "balance": 50000.0},
    )
    assert seed_resp.status_code in (200, 201), seed_resp.text

    # Pass [id_hkd, id_usd] deliberately opposite creation/ID/alphabetical order
    # to verify snapshots[] preserves request order.
    resp1 = client.post(
        "/api/networth/bulk",
        json={
            "month": "2026-12",
            "entries": [
                {"account_id": id_hkd, "balance": 78000.0},
                {"account_id": id_usd, "balance": 12500.5},
            ],
        },
    )
    assert resp1.status_code == 200, resp1.text
    body1 = resp1.json()
    assert body1["month"] == "2026-12"
    assert body1["saved_count"] == 2
    assert len(body1["snapshots"]) == 2
    assert [s["account_id"] for s in body1["snapshots"]] == [id_hkd, id_usd]

    snap_hkd, snap_usd = body1["snapshots"]
    required_keys = {
        "id",
        "month",
        "account_id",
        "balance",
        "account_name",
        "account_type",
        "currency",
        "balance_usd",
    }
    assert required_keys.issubset(snap_hkd.keys())
    assert required_keys.issubset(snap_usd.keys())

    assert isinstance(snap_hkd["id"], int)
    assert snap_hkd["month"] == "2026-12"
    assert snap_hkd["account_name"] == "HK Savings"
    assert snap_hkd["account_type"] == "savings"
    assert snap_hkd["currency"] == "HKD"
    assert snap_hkd["balance"] == pytest.approx(78000.0)
    assert snap_hkd["balance_usd"] == pytest.approx(78000.0 * 0.128)  # 9984.0

    assert isinstance(snap_usd["id"], int)
    assert snap_usd["month"] == "2026-12"
    assert snap_usd["account_name"] == "Alpha Checking"
    assert snap_usd["account_type"] == "checking"
    assert snap_usd["currency"] == "USD"
    assert snap_usd["balance"] == pytest.approx(12500.5)
    assert snap_usd["balance_usd"] == pytest.approx(12500.5)

    # Second bulk call for the same month updates in place (upsert) without duplicates
    # and without altering untouched accounts.
    resp2 = client.post(
        "/api/networth/bulk",
        json={
            "month": "2026-12",
            "entries": [
                {"account_id": id_usd, "balance": 14250.25},
                {"account_id": id_hkd, "balance": 85000.0},
            ],
        },
    )
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert body2["month"] == "2026-12"
    assert body2["saved_count"] == 2
    assert [s["account_id"] for s in body2["snapshots"]] == [id_usd, id_hkd]
    assert body2["snapshots"][0]["balance"] == pytest.approx(14250.25)
    assert body2["snapshots"][0]["balance_usd"] == pytest.approx(14250.25)
    assert body2["snapshots"][1]["balance"] == pytest.approx(85000.0)
    assert body2["snapshots"][1]["balance_usd"] == pytest.approx(85000.0 * 0.128)  # 10880.0

    rows = _snapshot_rows(db_conn)
    assert rows == sorted(
        [
            (id_usd, "2026-12", 14250.25),
            (id_hkd, "2026-12", 85000.0),
            (id_untouched, "2026-12", 50000.0),
        ]
    )

    nw_resp = client.get("/api/networth")
    assert nw_resp.status_code == 200, nw_resp.text
    nw = nw_resp.json()
    expected_assets = 14250.25 + (85000.0 * 0.128) + 50000.0
    assert nw["totals"]["assets"] == pytest.approx(expected_assets)
    assert nw["totals"]["net_worth"] == pytest.approx(expected_assets)
    by_name = {a["account_name"]: a for a in nw["accounts"]}
    assert by_name["Alpha Checking"]["balance"] == pytest.approx(14250.25)
    assert by_name["HK Savings"]["native_balance"] == pytest.approx(85000.0)
    assert by_name["HK Savings"]["balance"] == pytest.approx(10880.0)
    assert by_name["Untouched Brokerage"]["balance"] == pytest.approx(50000.0)


# ---------------------------------------------------------------------------
# Criterion 2: POST /api/networth/bulk validation & all-or-nothing atomicity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_month",
    [
        "2026-13",
        "2026-00",
        "2026-1",
        "26-12",
        "2026/12",
        "December 2026",
        "",
    ],
)
def test_ac2_bulk_networth_rejects_invalid_month_with_422(client, db_conn, bad_month):
    """AC 2a: Invalid YYYY-MM month returns 422 and writes zero rows."""
    acct = _create_account(client, "Checking", "checking")
    resp = client.post(
        "/api/networth/bulk",
        json={"month": bad_month, "entries": [{"account_id": acct["id"], "balance": 1000.0}]},
    )
    assert resp.status_code == 422, resp.text
    assert _snapshot_rows(db_conn) == []


def test_ac2_bulk_networth_rejects_empty_entries_with_422(client, db_conn):
    """AC 2b: Empty entries list returns 422 and writes zero rows."""
    _create_account(client, "Checking", "checking")
    resp = client.post("/api/networth/bulk", json={"month": "2026-12", "entries": []})
    assert resp.status_code == 422, resp.text
    assert _snapshot_rows(db_conn) == []


def test_ac2_bulk_networth_rejects_duplicate_account_ids_with_422(client, db_conn):
    """AC 2c: Duplicate account_id values in entries return 422 and write zero rows."""
    a1 = _create_account(client, "Checking A", "checking")
    a2 = _create_account(client, "Savings B", "savings")

    resp = client.post(
        "/api/networth/bulk",
        json={
            "month": "2026-12",
            "entries": [
                {"account_id": a1["id"], "balance": 1000.0},
                {"account_id": a2["id"], "balance": 2000.0},
                {"account_id": a1["id"], "balance": 1500.0},
            ],
        },
    )
    assert resp.status_code == 422, resp.text
    assert str(a1["id"]) in resp.text, (
        f"Expected duplicate account_id {a1['id']} named in 422 error detail, got {resp.text!r}"
    )
    assert _snapshot_rows(db_conn) == []


@pytest.mark.parametrize("non_finite_str", ["NaN", "Infinity", "-Infinity"])
def test_ac2_bulk_networth_rejects_non_finite_balances_with_422(client, db_conn, non_finite_str):
    """AC 2d: Non-finite balances (NaN, Infinity, -Infinity) return 422 and write zero rows."""
    a1 = _create_account(client, "Valid First", "checking")
    a2 = _create_account(client, "NonFinite Second", "savings")

    # Test JSON string representation (caught by allow_inf_nan=False in Pydantic v2)
    resp_str = client.post(
        "/api/networth/bulk",
        json={
            "month": "2026-12",
            "entries": [
                {"account_id": a1["id"], "balance": 500.0},
                {"account_id": a2["id"], "balance": non_finite_str},
            ],
        },
    )
    assert resp_str.status_code == 422, resp_str.text
    assert _snapshot_rows(db_conn) == []

    # Test raw non-standard JSON token (NaN / Infinity / -Infinity)
    raw_body = (
        f'{{"month":"2026-12","entries":['
        f'{{"account_id":{a1["id"]},"balance":500.0}},'
        f'{{"account_id":{a2["id"]},"balance":{non_finite_str}}}'
        f"]}}"
    )
    resp_raw = client.post(
        "/api/networth/bulk",
        content=raw_body.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert resp_raw.status_code == 422, resp_raw.text
    assert _snapshot_rows(db_conn) == []


def test_ac2_bulk_networth_missing_account_returns_404_atomically(client, db_conn):
    """AC 2e: Unknown account_id returns 404 without writing or mutating valid earlier entries."""
    a1 = _create_account(client, "Existing Checking", "checking")
    a2 = _create_account(client, "Existing Savings", "savings")
    missing_id = max(a1["id"], a2["id"]) + 9999

    # Case 1: Fresh DB — earlier valid entry must NOT be inserted when a later entry is missing
    resp_insert = client.post(
        "/api/networth/bulk",
        json={
            "month": "2026-12",
            "entries": [
                {"account_id": a1["id"], "balance": 5000.0},
                {"account_id": missing_id, "balance": 100.0},
            ],
        },
    )
    assert resp_insert.status_code == 404, resp_insert.text
    assert str(missing_id) in resp_insert.text, (
        f"Expected missing account_id {missing_id} named in 404 detail, got {resp_insert.text!r}"
    )
    assert _snapshot_rows(db_conn) == []

    # Case 2: Existing snapshot — earlier valid entry must NOT be updated when a later entry fails
    seed_resp = client.post(
        "/api/networth",
        json={"account_id": a1["id"], "month": "2026-12", "balance": 3200.0},
    )
    assert seed_resp.status_code in (200, 201), seed_resp.text

    resp_update = client.post(
        "/api/networth/bulk",
        json={
            "month": "2026-12",
            "entries": [
                {"account_id": a1["id"], "balance": 9999.99},
                {"account_id": a2["id"], "balance": 4500.0},
                {"account_id": missing_id, "balance": 100.0},
            ],
        },
    )
    assert resp_update.status_code == 404, resp_update.text
    assert str(missing_id) in resp_update.text, (
        f"Expected missing account_id {missing_id} named in 404 detail, got {resp_update.text!r}"
    )
    assert _snapshot_rows(db_conn) == [(a1["id"], "2026-12", 3200.0)]


# ---------------------------------------------------------------------------
# Criterion 3: Unauthenticated POST /api/networth/bulk returns 401
# ---------------------------------------------------------------------------


def test_ac3_bulk_networth_unauthenticated_returns_401(client, db_conn):
    """AC 3: Unauthenticated POST /api/networth/bulk returns 401 and writes zero rows."""
    acct = _create_account(client, "Checking", "checking")
    client.cookies.clear()

    resp = client.post(
        "/api/networth/bulk",
        json={"month": "2026-12", "entries": [{"account_id": acct["id"], "balance": 2500.0}]},
    )
    assert resp.status_code == 401, resp.text
    assert _snapshot_rows(db_conn) == []


# ---------------------------------------------------------------------------
# Criterion 4: GET /api/networth includes beneficiary on accounts[]
# ---------------------------------------------------------------------------


def test_ac4_get_networth_exposes_529_beneficiary_and_null_for_others(client):
    """AC 4: GET /api/networth accounts[] includes beneficiary ('Caylee' for 529, None otherwise)."""
    _create_account(client, "College 529", "529", beneficiary="Caylee")
    _create_account(client, "Main Checking", "checking")
    _create_account(client, "Joint Brokerage", "investment", owner="Alex")

    resp = client.get("/api/networth")
    assert resp.status_code == 200, resp.text
    accounts = resp.json()["accounts"]
    by_name = {a["account_name"]: a for a in accounts}

    assert "College 529" in by_name
    assert "beneficiary" in by_name["College 529"]
    assert by_name["College 529"]["beneficiary"] == "Caylee"

    for plain_name in ("Main Checking", "Joint Brokerage"):
        assert plain_name in by_name
        assert "beneficiary" in by_name[plain_name]
        assert by_name[plain_name]["beneficiary"] is None


# ---------------------------------------------------------------------------
# HTML DOM, CSS cascade, and JavaScript source helpers (for GET / criteria 5–9)
# ---------------------------------------------------------------------------

VOID_ELEMENTS = frozenset(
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


@dataclass
class HtmlNode:
    tag: str
    attrs: dict[str, str | None]
    parent: HtmlNode | None = field(default=None, repr=False)
    children: list[HtmlNode] = field(default_factory=list, repr=False)
    text_parts: list[str] = field(default_factory=list, repr=False)

    @property
    def id(self) -> str | None:
        return self.attrs.get("id")

    @property
    def classes(self) -> set[str]:
        raw = self.attrs.get("class") or ""
        return set(raw.split())

    @property
    def raw_text(self) -> str:
        chunks = list(self.text_parts)
        for child in self.children:
            chunks.append(child.raw_text)
        return "".join(chunks)

    @property
    def normalized_text(self) -> str:
        parts: list[str] = []
        self._collect_visible_text(parts)
        return " ".join(" ".join(parts).split())

    def _collect_visible_text(self, out: list[str]) -> None:
        if self.tag in ("script", "style"):
            return
        if self.text_parts:
            out.append("".join(self.text_parts))
        for child in self.children:
            child._collect_visible_text(out)

    def descendants(self) -> list[HtmlNode]:
        result: list[HtmlNode] = []
        for child in self.children:
            result.append(child)
            result.extend(child.descendants())
        return result

    def ancestors(self) -> list[HtmlNode]:
        result: list[HtmlNode] = []
        cur = self.parent
        while cur is not None:
            result.append(cur)
            cur = cur.parent
        return result

    def find_all(
        self,
        tag: str | None = None,
        *,
        predicate: Callable[[HtmlNode], bool] | None = None,
    ) -> list[HtmlNode]:
        tag_lower = tag.lower() if tag is not None else None
        matches: list[HtmlNode] = []
        for node in self.descendants():
            if tag_lower is not None and node.tag != tag_lower:
                continue
            if predicate is not None and not predicate(node):
                continue
            matches.append(node)
        return matches

    def find_by_id(self, elem_id: str) -> HtmlNode | None:
        for node in self.descendants():
            if node.id == elem_id:
                return node
        return None


class _DomBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = HtmlNode(tag="#document", attrs={})
        self._stack: list[HtmlNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        self._auto_close_implicit(tag_lower)
        attr_dict: dict[str, str | None] = {}
        for k, v in attrs:
            attr_dict[k.lower()] = v
        node = HtmlNode(tag=tag_lower, attrs=attr_dict, parent=self._stack[-1])
        self._stack[-1].children.append(node)
        if tag_lower not in VOID_ELEMENTS:
            self._stack.append(node)

    def _auto_close_implicit(self, new_tag: str) -> None:
        top = self._stack[-1].tag
        if new_tag == "option" and top == "option":
            self._stack.pop()
        elif new_tag == "li" and top == "li":
            self._stack.pop()
        elif new_tag in ("td", "th") and top in ("td", "th"):
            self._stack.pop()
        elif new_tag == "tr":
            if top in ("td", "th"):
                self._stack.pop()
                top = self._stack[-1].tag
            if top == "tr":
                self._stack.pop()
        elif new_tag in ("tbody", "thead", "tfoot"):
            while self._stack[-1].tag in ("td", "th", "tr", "thead", "tbody", "tfoot"):
                self._stack.pop()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        attr_dict: dict[str, str | None] = {}
        for k, v in attrs:
            attr_dict[k.lower()] = v
        node = HtmlNode(tag=tag_lower, attrs=attr_dict, parent=self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in VOID_ELEMENTS:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag_lower:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].text_parts.append(data)


def _parse_index(client) -> tuple[HtmlNode, str, str]:
    resp = client.get("/")
    assert resp.status_code == 200, resp.text
    assert "text/html" in resp.headers.get("content-type", "").lower()
    parser = _DomBuilder()
    parser.feed(resp.text)
    parser.close()
    doc = parser.root
    css_text = "\n".join(node.raw_text for node in doc.find_all("style"))
    js_text = "\n".join(node.raw_text for node in doc.find_all("script"))
    return doc, css_text, js_text


@dataclass
class CssRule:
    selector: str
    declarations: list[tuple[str, str, bool]]
    order: int


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def _split_css_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    paren = 0
    bracket = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(text):
                i += 1
                cur.append(text[i])
            elif ch == quote:
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
                cur.append(ch)
            elif ch == "(":
                paren += 1
                cur.append(ch)
            elif ch == ")":
                paren = max(0, paren - 1)
                cur.append(ch)
            elif ch == "[":
                bracket += 1
                cur.append(ch)
            elif ch == "]":
                bracket = max(0, bracket - 1)
                cur.append(ch)
            elif ch == sep and paren == 0 and bracket == 0:
                parts.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _split_css_whitespace(value: str) -> list[str]:
    tokens: list[str] = []
    cur: list[str] = []
    paren = 0
    quote: str | None = None
    i = 0
    while i < len(value):
        ch = value[i]
        if quote is not None:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(value):
                i += 1
                cur.append(value[i])
            elif ch == quote:
                quote = None
            else:
                pass
        else:
            if ch in ("'", '"'):
                quote = ch
                cur.append(ch)
            elif ch == "(":
                paren += 1
                cur.append(ch)
            elif ch == ")":
                paren = max(0, paren - 1)
                cur.append(ch)
            elif ch.isspace() and paren == 0:
                if cur:
                    tokens.append("".join(cur))
                    cur = []
            else:
                cur.append(ch)
        i += 1
    if cur:
        tokens.append("".join(cur))
    return tokens


def _iter_css_blocks(css: str) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    n = len(css)
    i = 0
    prelude_start = 0
    quote: str | None = None
    while i < n:
        ch = css[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "{":
            prelude = css[prelude_start:i].strip()
            depth = 1
            j = i + 1
            inner_quote: str | None = None
            while j < n and depth > 0:
                c = css[j]
                if inner_quote is not None:
                    if c == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if c == inner_quote:
                        inner_quote = None
                else:
                    if c in ("'", '"'):
                        inner_quote = c
                    elif c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                j += 1
            body = css[i + 1 : j - 1]
            blocks.append((prelude, body))
            i = j
            prelude_start = i
            continue
        if ch == ";" and css[prelude_start:i].lstrip().startswith("@"):
            prelude_start = i + 1
        i += 1
    return blocks


def _parse_declarations(body: str) -> list[tuple[str, str, bool]]:
    decls: list[tuple[str, str, bool]] = []
    for raw in _split_css_top_level(body, ";"):
        item = raw.strip()
        if not item or ":" not in item:
            continue
        prop, val = item.split(":", 1)
        prop_clean = prop.strip()
        if not prop_clean.startswith("--"):
            prop_clean = prop_clean.lower()
        val_clean = val.strip()
        important = False
        imp_match = re.search(r"\s*!important\s*$", val_clean, flags=re.IGNORECASE)
        if imp_match:
            important = True
            val_clean = val_clean[: imp_match.start()].strip()
        decls.append((prop_clean, val_clean, important))
    return decls


@dataclass
class ParsedStylesheet:
    base_rules: list[CssRule]
    mobile_639_rules: list[CssRule]
    min_640_rules: list[CssRule]
    max_1023_rules: list[CssRule]
    min_1024_rules: list[CssRule]
    print_rules: list[CssRule]
    custom_props: dict[str, str]


def _parse_stylesheet(css_raw: str) -> ParsedStylesheet:
    cleaned = _strip_css_comments(css_raw)
    base_rules: list[CssRule] = []
    mobile_639_rules: list[CssRule] = []
    min_640_rules: list[CssRule] = []
    max_1023_rules: list[CssRule] = []
    min_1024_rules: list[CssRule] = []
    print_rules: list[CssRule] = []
    custom_props: dict[str, str] = {}
    order = 0

    def add_rules(target: list[CssRule], selector_group: str, body: str) -> None:
        nonlocal order
        decls = _parse_declarations(body)
        for sel in _split_css_top_level(selector_group, ","):
            sel_clean = " ".join(sel.split())
            if sel_clean:
                target.append(CssRule(selector=sel_clean, declarations=decls, order=order))
                order += 1
                if target is base_rules and sel_clean in (":root", "html", "body"):
                    for prop_name, prop_val, _ in decls:
                        if prop_name.startswith("--"):
                            custom_props[prop_name] = prop_val

    for prelude, body in _iter_css_blocks(cleaned):
        if prelude.lower().startswith("@media"):
            is_mobile_639 = bool(
                re.search(r"\(\s*max-width\s*:\s*639px\s*\)", prelude, flags=re.IGNORECASE)
            )
            is_min_640 = bool(
                re.search(r"\(\s*min-width\s*:\s*640px\s*\)", prelude, flags=re.IGNORECASE)
            )
            is_max_1023 = bool(
                re.search(r"\(\s*max-width\s*:\s*1023px\s*\)", prelude, flags=re.IGNORECASE)
            )
            is_min_1024 = bool(
                re.search(r"\(\s*min-width\s*:\s*1024px\s*\)", prelude, flags=re.IGNORECASE)
            )
            is_print = bool(re.search(r"\bprint\b", prelude, flags=re.IGNORECASE))
            for sub_prelude, sub_body in _iter_css_blocks(body):
                if sub_prelude.startswith("@"):
                    continue
                if is_mobile_639:
                    add_rules(mobile_639_rules, sub_prelude, sub_body)
                if is_min_640:
                    add_rules(min_640_rules, sub_prelude, sub_body)
                if is_max_1023:
                    add_rules(max_1023_rules, sub_prelude, sub_body)
                if is_min_1024:
                    add_rules(min_1024_rules, sub_prelude, sub_body)
                if is_print:
                    add_rules(print_rules, sub_prelude, sub_body)
        elif prelude.startswith("@"):
            continue
        else:
            add_rules(base_rules, prelude, body)

    return ParsedStylesheet(
        base_rules=base_rules,
        mobile_639_rules=mobile_639_rules,
        min_640_rules=min_640_rules,
        max_1023_rules=max_1023_rules,
        min_1024_rules=min_1024_rules,
        print_rules=print_rules,
        custom_props=custom_props,
    )


def _resolve_css_vars(value: str, custom_props: dict[str, str]) -> str:
    out = value
    for _ in range(5):
        m = re.search(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*([^()]*))?\)", out)
        if not m:
            break
        var_name = m.group(1)
        fallback = (m.group(2) or "").strip()
        replacement = custom_props.get(var_name, fallback)
        out = out[: m.start()] + replacement + out[m.end() :]
    return out


def _split_pseudo_element(selector: str) -> tuple[str, str | None]:
    sel = selector.strip()
    m = re.search(r"(?:::|:)(before|after)\s*$", sel, flags=re.IGNORECASE)
    if m:
        return sel[: m.start()].strip(), m.group(1).lower()
    if re.search(r"::[a-zA-Z0-9_-]+\s*$", sel):
        return sel, "other"
    return sel, None


def _tokenize_selector_chain(selector: str) -> list[tuple[str | None, str]]:
    chain: list[tuple[str | None, str]] = []
    cur: list[str] = []
    pending_comb: str | None = None
    paren = 0
    bracket = 0
    quote: str | None = None
    i = 0
    n = len(selector)
    while i < n:
        ch = selector[i]
        if quote is not None:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                cur.append(selector[i])
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            cur.append(ch)
            i += 1
            continue
        if ch == "(":
            paren += 1
            cur.append(ch)
            i += 1
            continue
        if ch == ")":
            paren = max(0, paren - 1)
            cur.append(ch)
            i += 1
            continue
        if ch == "[":
            bracket += 1
            cur.append(ch)
            i += 1
            continue
        if ch == "]":
            bracket = max(0, bracket - 1)
            cur.append(ch)
            i += 1
            continue
        if paren == 0 and bracket == 0 and (ch.isspace() or ch in (">", "+", "~")):
            if cur:
                chain.append((pending_comb, "".join(cur)))
                cur = []
                pending_comb = None
            sep_chars: list[str] = []
            while i < n and (selector[i].isspace() or selector[i] in (">", "+", "~")):
                sep_chars.append(selector[i])
                i += 1
            sep_str = "".join(sep_chars)
            if ">" in sep_str:
                pending_comb = ">"
            elif "+" in sep_str:
                pending_comb = "+"
            elif "~" in sep_str:
                pending_comb = "~"
            elif chain:
                pending_comb = " "
            continue
        cur.append(ch)
        i += 1
    if cur:
        chain.append((pending_comb, "".join(cur)))
    return chain


def _match_attr_selector(expr: str, node: HtmlNode) -> bool:
    inner = expr.strip()
    if not inner:
        return False
    m = re.match(r"^([a-zA-Z0-9_:-]+)\s*(?:([~|^$*]?=)\s*(.*))?$", inner, flags=re.DOTALL)
    if not m:
        return False
    attr_name = m.group(1).lower()
    op = m.group(2)
    rest = (m.group(3) or "").strip()
    if op is None:
        return attr_name in node.attrs
    if attr_name not in node.attrs:
        return False
    actual = node.attrs.get(attr_name) or ""
    case_insensitive = attr_name == "type"
    if len(rest) >= 2 and rest[0] in ("'", '"') and rest[-1] == rest[0]:
        expected = rest[1:-1]
    else:
        expected = rest
    if case_insensitive:
        actual = actual.lower()
        expected = expected.lower()
    if op == "=":
        return actual == expected
    if op == "~=":
        return bool(expected) and expected in actual.split()
    if op == "|=":
        return actual == expected or actual.startswith(f"{expected}-")
    if op == "^=":
        return bool(expected) and actual.startswith(expected)
    if op == "$=":
        return bool(expected) and actual.endswith(expected)
    if op == "*=":
        return bool(expected) and expected in actual
    return False


def _match_compound(
    compound: str,
    node: HtmlNode,
    scope_node: HtmlNode | None = None,
) -> bool:
    i = 0
    n = len(compound)
    if i < n and (compound[i] == "*" or compound[i].isalnum() or compound[i] in ("_", "-")):
        start = i
        if compound[i] == "*":
            i += 1
        else:
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
        tag_sel = compound[start:i].lower()
        if tag_sel != "*" and node.tag != tag_sel:
            return False
    while i < n:
        ch = compound[i]
        if ch == "#":
            i += 1
            start = i
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            if node.id != compound[start:i]:
                return False
        elif ch == ".":
            i += 1
            start = i
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            if compound[start:i] not in node.classes:
                return False
        elif ch == "[":
            j = i + 1
            quote: str | None = None
            while j < n:
                c = compound[j]
                if quote is not None:
                    if c == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if c == quote:
                        quote = None
                elif c in ("'", '"'):
                    quote = c
                elif c == "]":
                    break
                j += 1
            if not _match_attr_selector(compound[i + 1 : j], node):
                return False
            i = j + 1
        elif ch == ":":
            i += 1
            start = i
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            pseudo_name = compound[start:i].lower()
            if i < n and compound[i] == "(":
                depth = 1
                j = i + 1
                quote = None
                while j < n and depth > 0:
                    c = compound[j]
                    if quote is not None:
                        if c == "\\" and j + 1 < n:
                            j += 2
                            continue
                        if c == quote:
                            quote = None
                    elif c in ("'", '"'):
                        quote = c
                    elif c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                    j += 1
                arg = compound[i + 1 : j - 1]
                i = j
                sub_sels = [s.strip() for s in _split_css_top_level(arg, ",") if s.strip()]
                if pseudo_name == "not":
                    if any(_selector_matches(s, node, scope_node) for s in sub_sels):
                        return False
                elif pseudo_name in ("is", "where", "-webkit-any", "matches"):
                    if not any(_selector_matches(s, node, scope_node) for s in sub_sels):
                        return False
                else:
                    return False
            else:
                if pseudo_name == "root":
                    if node.tag != "html":
                        return False
                else:
                    return False
        else:
            return False
    return True


def _match_chain(
    chain: list[tuple[str | None, str]],
    idx: int,
    node: HtmlNode,
    scope_node: HtmlNode | None,
) -> bool:
    comb, compound = chain[idx]
    if not _match_compound(compound, node, scope_node):
        return False
    if idx == 0:
        return comb is None
    if comb == " ":
        return any(_match_chain(chain, idx - 1, anc, scope_node) for anc in node.ancestors())
    if comb == ">":
        return node.parent is not None and _match_chain(chain, idx - 1, node.parent, scope_node)
    if comb in ("+", "~"):
        if node.parent is None:
            return False
        siblings = node.parent.children
        try:
            pos = siblings.index(node)
        except ValueError:
            return False
        if pos == 0:
            return False
        if comb == "+":
            return _match_chain(chain, idx - 1, siblings[pos - 1], scope_node)
        return any(_match_chain(chain, idx - 1, siblings[k], scope_node) for k in range(pos))
    return False


def _selector_matches(
    selector: str,
    node: HtmlNode,
    scope_node: HtmlNode | None = None,
) -> bool:
    chain = _tokenize_selector_chain(selector)
    if not chain:
        return False
    return _match_chain(chain, len(chain) - 1, node, scope_node)


def _compound_specificity(compound: str) -> tuple[int, int, int]:
    a = b = c = 0
    i = 0
    n = len(compound)
    if i < n and (compound[i] == "*" or compound[i].isalnum() or compound[i] in ("_", "-")):
        if compound[i] == "*":
            i += 1
        else:
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            c += 1
    while i < n:
        ch = compound[i]
        if ch == "#":
            a += 1
            i += 1
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
        elif ch == ".":
            b += 1
            i += 1
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
        elif ch == "[":
            b += 1
            j = i + 1
            quote: str | None = None
            while j < n:
                ch2 = compound[j]
                if quote is not None:
                    if ch2 == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if ch2 == quote:
                        quote = None
                elif ch2 in ("'", '"'):
                    quote = ch2
                elif ch2 == "]":
                    break
                j += 1
            i = j + 1
        elif ch == ":":
            i += 1
            start = i
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            pname = compound[start:i].lower()
            if i < n and compound[i] == "(":
                depth = 1
                j = i + 1
                quote = None
                while j < n and depth > 0:
                    ch2 = compound[j]
                    if quote is not None:
                        if ch2 == "\\" and j + 1 < n:
                            j += 2
                            continue
                        if ch2 == quote:
                            quote = None
                    elif ch2 in ("'", '"'):
                        quote = ch2
                    elif ch2 == "(":
                        depth += 1
                    elif ch2 == ")":
                        depth -= 1
                    j += 1
                arg = compound[i + 1 : j - 1]
                i = j
                if pname == "where":
                    continue
                if pname in ("is", "not", "has", "-webkit-any", "matches"):
                    subs = [s.strip() for s in _split_css_top_level(arg, ",") if s.strip()]
                    if subs:
                        sa, sb, sc = max(_selector_specificity(s) for s in subs)
                        a += sa
                        b += sb
                        c += sc
                else:
                    b += 1
            else:
                b += 1
        else:
            i += 1
    return (a, b, c)


def _selector_specificity(selector: str) -> tuple[int, int, int]:
    base_sel, pseudo = _split_pseudo_element(selector)
    a, b, c = 0, 0, (1 if pseudo in ("before", "after") else 0)
    for _, compound in _tokenize_selector_chain(base_sel):
        ca, cb, cc = _compound_specificity(compound)
        a += ca
        b += cb
        c += cc
    return (a, b, c)


def _compute_styles_with_importance(
    node: HtmlNode,
    rules: list[CssRule],
    *,
    custom_props: dict[str, str] | None = None,
) -> dict[str, tuple[str, bool]]:
    winners: dict[str, tuple[tuple[int, int, int, int, int, int], str, bool]] = {}
    for rule in rules:
        base_sel, rule_pseudo = _split_pseudo_element(rule.selector)
        if rule_pseudo is not None:
            continue
        if not base_sel or not _selector_matches(base_sel, node):
            continue
        spec_a, spec_b, spec_c = _selector_specificity(rule.selector)
        for decl_idx, (prop, val, important) in enumerate(rule.declarations):
            if prop.startswith("--"):
                continue
            prio = (1 if important else 0, spec_a, spec_b, spec_c, rule.order, decl_idx)
            prev = winners.get(prop)
            if prev is None or prio >= prev[0]:
                winners[prop] = (prio, val, important)
    props_map = custom_props or {}
    return {
        prop: (_resolve_css_vars(entry[1], props_map), entry[2]) for prop, entry in winners.items()
    }


def _compute_styles(
    node: HtmlNode,
    rules: list[CssRule],
    *,
    custom_props: dict[str, str] | None = None,
) -> dict[str, str]:
    with_imp = _compute_styles_with_importance(node, rules, custom_props=custom_props)
    return {prop: val for prop, (val, _) in with_imp.items()}


def _css_length_px(val: str | None) -> float | None:
    if val is None:
        return None
    s = val.strip().lower()
    if s == "0":
        return 0.0
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*(px|rem|em)$", s)
    if m:
        num = float(m.group(1))
        unit = m.group(2)
        return num if unit == "px" else num * 16.0
    return None


def _build_chain(*specs: tuple[str, dict[str, str | None]]) -> HtmlNode:
    """Create a parent->child chain of synthetic HtmlNodes and return the leaf."""
    root = HtmlNode(tag="html", attrs={})
    cur = root
    for tag, attrs in specs:
        child = HtmlNode(tag=tag, attrs=dict(attrs), parent=cur)
        cur.children.append(child)
        cur = child
    return cur


def _skip_js_template(js: str, start_after_tick: int) -> int:
    i = start_after_tick
    n = len(js)
    while i < n:
        ch = js[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "`":
            return i + 1
        if ch == "$" and i + 1 < n and js[i + 1] == "{":
            i = _skip_js_brace_block(js, i + 1)
            continue
        i += 1
    return n


def _skip_js_brace_block(js: str, open_brace_idx: int) -> int:
    assert js[open_brace_idx] == "{"
    depth = 1
    i = open_brace_idx + 1
    n = len(js)
    prev_sig = "{"
    while i < n and depth > 0:
        ch = js[i]
        if ch == "/" and i + 1 < n and js[i + 1] == "/":
            nl = js.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "/" and i + 1 < n and js[i + 1] == "*":
            end_c = js.find("*/", i + 2)
            i = n if end_c == -1 else end_c + 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if js[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if js[i] == quote:
                    i += 1
                    break
                i += 1
            prev_sig = quote
            continue
        if ch == "`":
            i = _skip_js_template(js, i + 1)
            prev_sig = "`"
            continue
        if ch == "/" and prev_sig in ("=", "(", "[", ",", ":", ";", "!", "&", "|", "?", "{", "}"):
            j = i + 1
            in_class = False
            while j < n and js[j] != "\n":
                if js[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if js[j] == "[":
                    in_class = True
                elif js[j] == "]":
                    in_class = False
                elif js[j] == "/" and not in_class:
                    j += 1
                    while j < n and js[j].isalpha():
                        j += 1
                    i = j
                    prev_sig = "/"
                    break
                j += 1
            else:
                i += 1
            continue
        if ch == "{":
            depth += 1
            prev_sig = "{"
        elif ch == "}":
            depth -= 1
            prev_sig = "}"
        elif not ch.isspace():
            prev_sig = ch
        i += 1
    return i


def _skip_js_expr_statement(js: str, start_idx: int) -> int:
    i = start_idx
    n = len(js)
    paren = 0
    bracket = 0
    brace = 0
    while i < n:
        ch = js[i]
        if ch == "/" and i + 1 < n and js[i + 1] == "/":
            nl = js.find("\n", i + 2)
            if paren == 0 and bracket == 0 and brace == 0:
                return n if nl == -1 else nl
            i = n if nl == -1 else nl + 1
            continue
        if ch == "/" and i + 1 < n and js[i + 1] == "*":
            end_c = js.find("*/", i + 2)
            i = n if end_c == -1 else end_c + 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if js[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if js[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "`":
            i = _skip_js_template(js, i + 1)
            continue
        if ch == "(":
            paren += 1
        elif ch == ")":
            if paren == 0:
                return i
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            if bracket == 0:
                return i
            bracket -= 1
        elif ch == "{":
            brace += 1
        elif ch == "}":
            if brace == 0:
                return i
            brace -= 1
        elif ch == ";" and paren == 0 and bracket == 0 and brace == 0:
            return i + 1
        elif ch == "\n" and paren == 0 and bracket == 0 and brace == 0:
            # Allow multi-line ternary if next non-space token starts with ? or :
            rest = js[i + 1 :].lstrip(" \t")
            if not rest.startswith(("?", ":", ".", "+", "&&", "||", "??")):
                return i
        i += 1
    return n


def _extract_js_functions_all(js: str) -> tuple[dict[str, str], dict[str, list[str]]]:
    funcs_last: dict[str, str] = {}
    funcs_all: dict[str, list[str]] = {}
    recorded_spans: set[tuple[str, int]] = set()
    params_re = r"(?:\([^)]*\)|[^)])*"

    block_patterns = [
        re.compile(
            rf"\b(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\({params_re}\)\s*\{{",
        ),
        re.compile(
            rf"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*"
            rf"(?:async\s+)?(?:function\s*\({params_re}\)|(?:\({params_re}\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>)\s*\{{"
        ),
    ]
    for pat in block_patterns:
        for m in pat.finditer(js):
            name = m.group(1)
            brace_idx = m.end() - 1
            end_idx = _skip_js_brace_block(js, brace_idx)
            src = js[m.start() : end_idx]
            recorded_spans.add((name, m.start()))
            funcs_last[name] = src
            funcs_all.setdefault(name, []).append(src)

    concise_arrow_pat = re.compile(
        rf"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*"
        rf"(?:async\s+)?(?:\({params_re}\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>\s*(?!\{{)"
    )
    for m in concise_arrow_pat.finditer(js):
        name = m.group(1)
        if (name, m.start()) in recorded_spans:
            continue
        end_idx = _skip_js_expr_statement(js, m.end())
        src = js[m.start() : end_idx]
        funcs_last[name] = src
        funcs_all.setdefault(name, []).append(src)

    return funcs_last, funcs_all


def _extract_js_constants(js: str) -> dict[str, str]:
    consts: dict[str, str] = {}
    for m in re.finditer(
        r"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*([^;]{1,2500})",
        js,
    ):
        name = m.group(1)
        val = m.group(2).strip()
        if not val.startswith("function") and "=>" not in val:
            consts[name] = val
    return consts


def _reachable_js_source(
    funcs: dict[str, str],
    consts: dict[str, str],
    roots: list[str],
    *,
    max_depth: int = 3,
) -> str:
    visited: list[str] = []
    seen: set[str] = set()
    frontier = [r for r in roots if r in funcs]
    for _ in range(max_depth + 1):
        next_frontier: list[str] = []
        for fn in frontier:
            if fn in seen:
                continue
            seen.add(fn)
            body = funcs[fn]
            visited.append(body)
            for cand in funcs:
                if cand not in seen and re.search(rf"\b{re.escape(cand)}\s*\(", body):
                    next_frontier.append(cand)
        frontier = next_frontier
        if not frontier:
            break
    combined = "\n".join(visited)
    extra_consts: list[str] = []
    for cname, cval in consts.items():
        if re.search(rf"\b{re.escape(cname)}\b", combined):
            extra_consts.append(f"{cname} = {cval}")
    if extra_consts:
        combined = combined + "\n" + "\n".join(extra_consts)
    return combined


def _strip_js_comments(js: str) -> str:
    out: list[str] = []
    i = 0
    n = len(js)
    while i < n:
        ch = js[i]
        if ch == "/" and i + 1 < n and js[i + 1] == "/":
            nl = js.find("\n", i + 2)
            if nl == -1:
                break
            out.append("\n")
            i = nl + 1
            continue
        if ch == "/" and i + 1 < n and js[i + 1] == "*":
            end_c = js.find("*/", i + 2)
            i = n if end_c == -1 else end_c + 2
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(js[i])
                if js[i] == "\\" and i + 1 < n:
                    i += 1
                    out.append(js[i])
                elif js[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Criterion 5: Desktop accounts sidebar markup, responsive/print CSS, and JS
# ---------------------------------------------------------------------------


def _first_grid_track_px(grid_cols: str) -> tuple[int, float | None]:
    tracks = _split_css_whitespace(grid_cols.strip())
    if not tracks:
        return 0, None
    first = tracks[0]
    direct_px = _css_length_px(first)
    if direct_px is not None:
        return len(tracks), direct_px
    m = re.match(r"^minmax\(\s*([^,]+),\s*([^)]+)\)$", first, flags=re.IGNORECASE)
    if m:
        min_px = _css_length_px(m.group(1).strip())
        max_px = _css_length_px(m.group(2).strip())
        if max_px is not None:
            return len(tracks), max_px
        if min_px is not None:
            return len(tracks), min_px
    return len(tracks), None


def test_ac5_desktop_accounts_sidebar_markup_css_and_script(client):
    """AC 5: #app-shell, #accounts-sidebar, #sidebar-toggle-btn, responsive/print CSS, and JS."""
    doc, css_text, js_text = _parse_index(client)

    app = doc.find_by_id("app")
    assert app is not None, "Expected #app in GET /"

    app_shell = app.find_by_id("app-shell")
    assert app_shell is not None, "Expected #app-shell inside #app"
    assert "app-shell" in app_shell.classes, (
        f"Expected #app-shell to carry class 'app-shell', got {app_shell.classes!r}"
    )

    sidebar = app_shell.find_by_id("accounts-sidebar")
    assert sidebar is not None, "Expected #accounts-sidebar inside #app-shell"
    assert sidebar.tag == "aside", f"Expected <aside id='accounts-sidebar'>, got <{sidebar.tag}>"
    assert "accounts-sidebar" in sidebar.classes, (
        f"Expected #accounts-sidebar to carry class 'accounts-sidebar', got {sidebar.classes!r}"
    )
    assert sidebar.attrs.get("aria-label") == "Accounts summary", (
        f"Expected aria-label='Accounts summary' on #accounts-sidebar, "
        f"got {sidebar.attrs.get('aria-label')!r}"
    )

    dash_bodies = app_shell.find_all(predicate=lambda n: "dash-body" in n.classes)
    assert len(dash_bodies) >= 1, "Expected .dash-body inside #app-shell"
    assert sidebar not in dash_bodies[0].ancestors(), (
        "Expected .dash-body to be a sibling column alongside #accounts-sidebar, not nested inside it"
    )

    headers = app.find_all(predicate=lambda n: "dash-header" in n.classes)
    assert len(headers) >= 1, "Expected .dash-header inside #app"
    toggle_btn = headers[0].find_by_id("sidebar-toggle-btn")
    assert toggle_btn is not None, "Expected #sidebar-toggle-btn inside .dash-header"
    assert toggle_btn.tag == "button", (
        f"Expected <button id='sidebar-toggle-btn'>, got <{toggle_btn.tag}>"
    )
    assert toggle_btn.attrs.get("type") == "button", "Expected type='button' on #sidebar-toggle-btn"
    assert toggle_btn.attrs.get("aria-controls") == "accounts-sidebar", (
        "Expected aria-controls='accounts-sidebar' on #sidebar-toggle-btn"
    )
    assert toggle_btn.attrs.get("aria-expanded") in ("true", "false"), (
        "Expected aria-expanded=('true'|'false') on #sidebar-toggle-btn, "
        f"got {toggle_btn.attrs.get('aria-expanded')!r}"
    )

    assert sidebar.find_by_id("sidebar-networth") is not None, (
        "Expected #sidebar-networth inside #accounts-sidebar"
    )
    assert sidebar.find_by_id("sidebar-accounts-list") is not None, (
        "Expected #sidebar-accounts-list inside #accounts-sidebar"
    )

    # Stylesheet rules: >=1024px desktop layout, <=1023px hidden, @media print hidden !important
    styles = _parse_stylesheet(css_text)
    cprops = styles.custom_props
    assert len(styles.min_1024_rules) > 0, (
        "Expected @media (min-width: 1024px) rules in inline <style>"
    )

    desktop_rules = styles.base_rules + styles.min_640_rules + styles.min_1024_rules
    shell_desktop = _compute_styles(app_shell, desktop_rules, custom_props=cprops)
    sidebar_desktop = _compute_styles(sidebar, desktop_rules, custom_props=cprops)
    toggle_desktop = _compute_styles(toggle_btn, desktop_rules, custom_props=cprops)

    assert sidebar_desktop.get("display", "block") != "none", (
        f"Expected #accounts-sidebar visible at >=1024px, got {sidebar_desktop!r}"
    )
    assert sidebar_desktop.get("position") == "sticky", (
        f"Expected #accounts-sidebar position: sticky at >=1024px, got {sidebar_desktop!r}"
    )
    assert toggle_desktop.get("display", "inline-block") != "none", (
        f"Expected #sidebar-toggle-btn visible at >=1024px, got {toggle_desktop!r}"
    )

    shell_display = shell_desktop.get("display")
    assert shell_display in ("grid", "flex"), (
        f"Expected .app-shell to use grid or flex two-column layout at >=1024px, "
        f"got display={shell_display!r}"
    )
    sidebar_width_px: float | None = None
    if shell_display == "grid":
        track_count, sidebar_width_px = _first_grid_track_px(
            shell_desktop.get("grid-template-columns", "")
        )
        assert track_count == 2, (
            "Expected .app-shell grid-template-columns to define 2 columns at >=1024px, "
            f"got {shell_desktop.get('grid-template-columns')!r}"
        )
    if sidebar_width_px is None:
        sidebar_width_px = _css_length_px(sidebar_desktop.get("width")) or _css_length_px(
            sidebar_desktop.get("flex-basis")
        )
        if sidebar_width_px is None and "flex" in sidebar_desktop:
            flex_parts = _split_css_whitespace(sidebar_desktop["flex"])
            if len(flex_parts) >= 3:
                sidebar_width_px = _css_length_px(flex_parts[2])
    assert sidebar_width_px is not None and 240.0 <= sidebar_width_px <= 320.0, (
        f"Expected desktop sticky sidebar width between 240px and 320px, got {sidebar_width_px!r}"
    )

    # Collapsed state (.sidebar-collapsed) hides #accounts-sidebar and collapses sidebar column
    collapsed_verified = False
    for collapsed_target in ("app-shell", "app", "body", "accounts-sidebar"):
        c_body_cls = "sidebar-collapsed" if collapsed_target == "body" else ""
        c_app_cls = "sidebar-collapsed" if collapsed_target == "app" else ""
        c_shell_cls = (
            "app-shell sidebar-collapsed" if collapsed_target == "app-shell" else "app-shell"
        )
        c_aside_cls = (
            "accounts-sidebar sidebar-collapsed"
            if collapsed_target == "accounts-sidebar"
            else "accounts-sidebar"
        )
        c_root = HtmlNode(tag="html", attrs={})
        c_body = HtmlNode(tag="body", attrs={"class": c_body_cls}, parent=c_root)
        c_root.children.append(c_body)
        c_app = HtmlNode(tag="div", attrs={"id": "app", "class": c_app_cls}, parent=c_body)
        c_body.children.append(c_app)
        c_shell = HtmlNode(
            tag="div",
            attrs={"id": "app-shell", "class": c_shell_cls},
            parent=c_app,
        )
        c_app.children.append(c_shell)
        c_aside = HtmlNode(
            tag="aside",
            attrs={"id": "accounts-sidebar", "class": c_aside_cls},
            parent=c_shell,
        )
        c_dash = HtmlNode(tag="div", attrs={"class": "dash-body"}, parent=c_shell)
        c_shell.children.extend([c_aside, c_dash])

        aside_collapsed = _compute_styles(c_aside, desktop_rules, custom_props=cprops)
        shell_collapsed = _compute_styles(c_shell, desktop_rules, custom_props=cprops)
        if aside_collapsed.get("display") == "none":
            if shell_collapsed.get("display") == "grid":
                col_tracks, first_px = _first_grid_track_px(
                    shell_collapsed.get("grid-template-columns", "")
                )
                if col_tracks == 1 or first_px is None or first_px == 0.0:
                    collapsed_verified = True
                    break
            else:
                collapsed_verified = True
                break
    assert collapsed_verified, (
        "Expected .sidebar-collapsed at >=1024px to hide #accounts-sidebar and collapse the "
        "sidebar column so .dash-body expands"
    )

    # Below 1024px (both <640px mobile and 640px–1023px narrow tablet): sidebar & toggle hidden
    for viewport_label, narrow_rules in (
        ("mobile <=639px", styles.base_rules + styles.mobile_639_rules + styles.max_1023_rules),
        ("tablet 640px-1023px", styles.base_rules + styles.min_640_rules + styles.max_1023_rules),
    ):
        narrow_sidebar = _compute_styles(sidebar, narrow_rules, custom_props=cprops)
        narrow_toggle = _compute_styles(toggle_btn, narrow_rules, custom_props=cprops)
        assert narrow_sidebar.get("display") == "none", (
            f"Expected #accounts-sidebar hidden ({viewport_label}), got {narrow_sidebar!r}"
        )
        assert narrow_toggle.get("display") == "none", (
            f"Expected #sidebar-toggle-btn hidden ({viewport_label}), got {narrow_toggle!r}"
        )

    # @media print hides #accounts-sidebar and #sidebar-toggle-btn with display: none !important
    print_sidebar = _compute_styles_with_importance(
        sidebar, styles.print_rules, custom_props=cprops
    )
    print_toggle = _compute_styles_with_importance(
        toggle_btn, styles.print_rules, custom_props=cprops
    )
    assert print_sidebar.get("display") == ("none", True), (
        f"Expected @media print to set display: none !important on #accounts-sidebar, "
        f"got {print_sidebar.get('display')!r}"
    )
    assert print_toggle.get("display") == ("none", True), (
        f"Expected @media print to set display: none !important on #sidebar-toggle-btn, "
        f"got {print_toggle.get('display')!r}"
    )

    # Inline <script> sidebar functions, localStorage key, and 4 account buckets
    js_clean = _strip_js_comments(js_text)
    funcs, _ = _extract_js_functions_all(js_text)
    consts = _extract_js_constants(js_clean)

    for fn_name in ("loadAccountsSidebar", "toggleAccountsSidebar", "navigateToSidebarAccount"):
        assert fn_name in funcs, f"Expected {fn_name} function in inline <script>"

    assert "hfd_sidebar_collapsed" in js_clean and "localStorage" in js_clean, (
        "Expected inline <script> to persist sidebar collapse state in localStorage under "
        "'hfd_sidebar_collapsed'"
    )

    sidebar_src = _reachable_js_source(
        funcs,
        consts,
        ["loadAccountsSidebar", "toggleAccountsSidebar", "navigateToSidebarAccount"],
        max_depth=4,
    )
    for bucket_key, bucket_heading in (
        ("cash", "Cash"),
        ("investments", "Investments"),
        ("property", "Property"),
        ("debts", "Debts"),
    ):
        assert re.search(rf"['\"]?{bucket_key}['\"]?", sidebar_src), (
            f"Expected sidebar script to define bucket key {bucket_key!r}"
        )
        assert bucket_heading in sidebar_src, (
            f"Expected sidebar script to display heading {bucket_heading!r}"
        )


# ---------------------------------------------------------------------------
# Criterion 6: Desktop tabs, mobile More sheet, consolidated #tab-backup, offline assets
# ---------------------------------------------------------------------------


def test_ac6_navigation_and_consolidated_data_settings_tab(client):
    """AC 6: 8 desktop tabs, mobile More sheet compat, #tab-backup contents & no-print, offline."""
    doc, _, _ = _parse_index(client)

    tabs_navs = doc.find_all("nav", predicate=lambda n: "tabs" in n.classes)
    assert len(tabs_navs) >= 1, "Expected desktop <nav class='tabs'>"
    tab_btns = tabs_navs[0].find_all("button", predicate=lambda n: "tab-btn" in n.classes)
    assert len(tab_btns) == 8, f"Expected 8 desktop .tab-btn buttons, got {len(tab_btns)}"

    actual_tabs = [btn.attrs.get("data-tab") for btn in tab_btns]
    assert actual_tabs == [
        "home",
        "spending",
        "budget",
        "networth",
        "investments",
        "rental",
        "retirement",
        "backup",
    ]
    backup_tab_btn = tab_btns[7]
    assert "Data & Settings" in backup_tab_btn.normalized_text, (
        "Expected desktop backup .tab-btn label to show 'Data & Settings', "
        f"got {backup_tab_btn.normalized_text!r}"
    )
    assert "Backup & Report" not in backup_tab_btn.normalized_text, (
        "Expected desktop backup .tab-btn label to replace 'Backup & Report' with 'Data & Settings'"
    )

    sheet = doc.find_by_id("mobile-more-sheet")
    assert sheet is not None, "Expected #mobile-more-sheet in HTML"
    sheet_items = sheet.find_all("button", predicate=lambda n: "mobile-sheet-item" in n.classes)
    assert len(sheet_items) == 4, (
        f"Expected 4 .mobile-sheet-item buttons in #mobile-more-sheet, got {len(sheet_items)}"
    )
    assert [it.attrs.get("data-mobile-tab") for it in sheet_items] == [
        "budget",
        "investments",
        "rental",
        "backup",
    ]
    mobile_backup_text = sheet_items[3].normalized_text
    assert "Data & Settings" in mobile_backup_text, (
        f"Expected mobile backup item text to include 'Data & Settings', got {mobile_backup_text!r}"
    )
    assert "Backup & Report" in mobile_backup_text, (
        f"Expected mobile backup item text to retain 'Backup & Report' subtitle, "
        f"got {mobile_backup_text!r}"
    )

    tab_backup = doc.find_by_id("tab-backup")
    assert tab_backup is not None and tab_backup.tag == "section", (
        "Expected <section id='tab-backup'>"
    )

    no_print_cards_and_children: list[tuple[str, tuple[str, ...]]] = [
        ("data-settings-nav", ()),
        ("import-transactions-card", ("csv-import-form", "csv-review")),
        ("import-holdings-card", ("holdings-import-form", "hold-review")),
        ("bulk-balance-card", ("bulk-balance-form", "bulk-balance-month", "bulk-balance-tbody")),
        ("manage-accounts-card", ("add-account-form", "manage-accounts-table")),
        ("fx-rates-card", ("fx-fetch-btn", "fx-rates-table", "fx-add-form")),
        ("manage-categories-card", ("add-category-form", "manage-categories-table")),
        ("backup-card", ()),
        ("restore-card", ("restore-form",)),
    ]
    for card_id, child_ids in no_print_cards_and_children:
        card = tab_backup.find_by_id(card_id)
        assert card is not None, f"Expected #{card_id} inside #tab-backup"
        assert "no-print" in card.classes, (
            f"Expected #{card_id} to carry class 'no-print', got {card.classes!r}"
        )
        for child_id in child_ids:
            assert card.find_by_id(child_id) is not None, (
                f"Expected #{child_id} inside #{card_id} in #tab-backup"
            )

    manage_accts_tbl = tab_backup.find_by_id("manage-accounts-table")
    assert manage_accts_tbl is not None
    assert "mobile-cards-table" in manage_accts_tbl.classes, (
        "Expected #manage-accounts-table to preserve class 'mobile-cards-table'"
    )

    plan_card = tab_backup.find_by_id("plan-report-card")
    assert plan_card is not None, "Expected #plan-report-card inside #tab-backup"
    assert "no-print" not in plan_card.classes, (
        "Expected #plan-report-card NOT to carry class 'no-print' so it remains printable"
    )
    for anc in plan_card.ancestors():
        if anc is tab_backup:
            break
        assert "no-print" not in anc.classes, (
            f"Expected no ancestor of #plan-report-card inside #tab-backup to have 'no-print', "
            f"found on #{anc.id}"
        )
    assert plan_card.find_by_id("plan-report-view") is not None, (
        "Expected #plan-report-view inside #plan-report-card"
    )

    for tag in ("script", "link", "img"):
        for elem in doc.find_all(tag):
            for attr in ("src", "href", "srcset"):
                val = (elem.attrs.get(attr) or "").strip().lower()
                if not val:
                    continue
                assert not val.startswith(("http://", "https://", "//")), (
                    f"External URL {val!r} found on <{tag} {attr}=...>"
                )


# ---------------------------------------------------------------------------
# Criterion 7: Clean reading tabs (Spending, Net Worth, Investments)
# ---------------------------------------------------------------------------


def test_ac7_reading_tabs_cleaned_of_data_entry_forms(client):
    """AC 7: Reading tabs exclude moved forms/settings cards and preserve reading elements."""
    doc, _, _ = _parse_index(client)

    # Spending tab
    tab_spending = doc.find_by_id("tab-spending")
    assert tab_spending is not None, "Expected #tab-spending in HTML"
    for removed_id in ("csv-import-form", "manage-categories-card"):
        assert tab_spending.find_by_id(removed_id) is None, (
            f"Expected #{removed_id} removed from #tab-spending"
        )
    for kept_id in ("cashflow-card", "recurring-card", "account-bar-chart", "transactions-card"):
        assert tab_spending.find_by_id(kept_id) is not None, (
            f"Expected #{kept_id} preserved inside #tab-spending"
        )
    spending_desc = tab_spending.descendants()
    idx_cf = spending_desc.index(tab_spending.find_by_id("cashflow-card"))  # type: ignore[arg-type]
    idx_rec = spending_desc.index(tab_spending.find_by_id("recurring-card"))  # type: ignore[arg-type]
    idx_bar = spending_desc.index(tab_spending.find_by_id("account-bar-chart"))  # type: ignore[arg-type]
    assert idx_cf < idx_rec < idx_bar, (
        "Expected #cashflow-card before #recurring-card before #account-bar-chart in #tab-spending"
    )

    # Net Worth tab
    tab_networth = doc.find_by_id("tab-networth")
    assert tab_networth is not None, "Expected #tab-networth in HTML"
    for removed_id in ("networth-form", "manage-accounts-table", "fx-rates-card"):
        assert tab_networth.find_by_id(removed_id) is None, (
            f"Expected #{removed_id} removed from #tab-networth"
        )
    for kept_id in (
        "nw-range",
        "networth-line-chart",
        "nw-accounts-card",
        "nw-trackers-section",
        "insurance-card",
    ):
        assert tab_networth.find_by_id(kept_id) is not None, (
            f"Expected #{kept_id} preserved inside #tab-networth"
        )
    nw_stat_boxes = tab_networth.find_all(predicate=lambda n: "stat-box" in n.classes)
    assert len(nw_stat_boxes) >= 3, (
        f"Expected the 3 KPI .stat-box elements preserved in #tab-networth, got {len(nw_stat_boxes)}"
    )

    # Investments tab
    tab_investments = doc.find_by_id("tab-investments")
    assert tab_investments is not None, "Expected #tab-investments in HTML"
    for removed_id in ("holdings-import-form", "realestate-form"):
        assert tab_investments.find_by_id(removed_id) is None, (
            f"Expected #{removed_id} removed from #tab-investments"
        )
    inv_table = tab_investments.find_by_id("inv-accounts-table")
    assert inv_table is not None, "Expected #inv-accounts-table preserved inside #tab-investments"
    assert "mobile-cards-table" in inv_table.classes, (
        "Expected #inv-accounts-table to preserve class 'mobile-cards-table'"
    )
    assert tab_investments.find_by_id("holdings-table-wrap") is not None, (
        "Expected #holdings-table-wrap preserved inside #tab-investments"
    )
    assert tab_investments.find_by_id("equity-comp-card") is not None, (
        "Expected #equity-comp-card preserved inside #tab-investments"
    )


# ---------------------------------------------------------------------------
# Criterion 8: Cross-tab jump functions and submitBulkBalances in inline <script>
# ---------------------------------------------------------------------------


def test_ac8_cross_tab_jump_functions_and_bulk_submit_script(client):
    """AC 8: Check-in jumps, Home attention routing, and submitBulkBalances contract."""
    _, _, js_text = _parse_index(client)
    js_clean = _strip_js_comments(js_text)
    funcs, _ = _extract_js_functions_all(js_text)
    consts = _extract_js_constants(js_clean)

    # 1. checkinImportCsv -> showTab('backup') + #import-transactions-card / #csv-import-form
    assert "checkinImportCsv" in funcs, "Expected checkinImportCsv in <script>"
    import_direct = _strip_js_comments(funcs["checkinImportCsv"])
    assert not re.search(r"showTab\(\s*['\"]spending['\"]\s*[,)]", import_direct), (
        "checkinImportCsv must not navigate to showTab('spending')"
    )
    import_reach = _strip_js_comments(
        _reachable_js_source(funcs, consts, ["checkinImportCsv"], max_depth=3)
    )
    assert re.search(r"showTab\(\s*['\"]backup['\"]\s*[,)]", import_reach), (
        "Expected checkinImportCsv to navigate via showTab('backup')"
    )
    assert "import-transactions-card" in import_reach or "csv-import-form" in import_reach, (
        "Expected checkinImportCsv to scroll to #import-transactions-card (or #csv-import-form)"
    )

    # 2. checkinUpdateBalance -> showTab('backup'), #bulk-balance-month, #bulk-bal-input-<id>
    assert "checkinUpdateBalance" in funcs, "Expected checkinUpdateBalance in <script>"
    update_direct = _strip_js_comments(funcs["checkinUpdateBalance"])
    assert not re.search(r"showTab\(\s*['\"]networth['\"]\s*[,)]", update_direct), (
        "checkinUpdateBalance must not navigate to showTab('networth')"
    )
    update_reach = _strip_js_comments(
        _reachable_js_source(funcs, consts, ["checkinUpdateBalance"], max_depth=3)
    )
    assert re.search(r"showTab\(\s*['\"]backup['\"]\s*[,)]", update_reach), (
        "Expected checkinUpdateBalance to navigate via showTab('backup')"
    )
    assert "bulk-balance-month" in update_reach, (
        "Expected checkinUpdateBalance to set #bulk-balance-month"
    )
    assert "bulk-balance-card" in update_reach, (
        "Expected checkinUpdateBalance to scroll to #bulk-balance-card"
    )
    assert "bulk-bal-input-" in update_reach, (
        "Expected checkinUpdateBalance to target #bulk-bal-input-${accountId}"
    )

    # 3. checkinJumpUncategorized -> showTab('spending') + #transactions-card
    assert "checkinJumpUncategorized" in funcs, "Expected checkinJumpUncategorized in <script>"
    uncat_reach = _strip_js_comments(
        _reachable_js_source(funcs, consts, ["checkinJumpUncategorized"], max_depth=3)
    )
    assert re.search(r"showTab\(\s*['\"]spending['\"]\s*[,)]", uncat_reach), (
        "Expected checkinJumpUncategorized to navigate via showTab('spending')"
    )
    assert "transactions-card" in uncat_reach, (
        "Expected checkinJumpUncategorized to scroll to #transactions-card"
    )

    # 4. renderHomeAttention routes accounts_without_balance & stale_balances to backup/bulk-balance-card
    assert "renderHomeAttention" in funcs, "Expected renderHomeAttention in <script>"
    attn_direct = _strip_js_comments(funcs["renderHomeAttention"])
    attn_reach = _strip_js_comments(
        _reachable_js_source(funcs, consts, ["renderHomeAttention"], max_depth=3)
    )
    for key in ("accounts_without_balance", "stale_balances", "uncategorized_transactions"):
        assert key in attn_reach, f"Expected {key!r} handled in renderHomeAttention"
    assert not re.search(r"showTab\(\s*['\"]networth['\"]\s*[,)]", attn_direct), (
        "Expected renderHomeAttention not to route balance attention items to 'networth'"
    )
    assert "bulk-balance-card" in attn_reach and (
        re.search(r"showTab\(\s*['\"]backup['\"]\s*[,)]", attn_reach)
        or re.search(r"['\"]backup['\"]", attn_reach)
    ), "Expected renderHomeAttention to route balance attention items to backup/#bulk-balance-card"
    assert re.search(r"['\"]spending['\"]", attn_reach), (
        "Expected renderHomeAttention to keep uncategorized_transactions routed to 'spending'"
    )

    # 5. submitBulkBalances posts to ${API}/networth/bulk and refreshes loadAccountsSidebar()
    assert "submitBulkBalances" in funcs, "Expected submitBulkBalances in <script>"
    bulk_reach = _strip_js_comments(
        _reachable_js_source(funcs, consts, ["submitBulkBalances"], max_depth=3)
    )
    assert "/networth/bulk" in bulk_reach, (
        "Expected submitBulkBalances to POST to ${API}/networth/bulk"
    )
    assert re.search(r"\bloadAccountsSidebar\s*\(", bulk_reach), (
        "Expected submitBulkBalances to refresh loadAccountsSidebar()"
    )


# ---------------------------------------------------------------------------
# Criterion 9: Money formatting helpers, legacy-pattern ban, and tabular-nums CSS
# ---------------------------------------------------------------------------


def test_ac9_money_formatting_helpers_callsites_and_tabular_nums_css(client):
    """AC 9: formatWholeMoney/formatExactMoney/formatCompactMoney, call sites, tabular-nums CSS."""
    _, css_text, js_text = _parse_index(client)
    js_clean = _strip_js_comments(js_text)
    funcs, funcs_all = _extract_js_functions_all(js_text)
    consts = _extract_js_constants(js_clean)

    for helper_name in ("formatWholeMoney", "formatExactMoney", "formatCompactMoney"):
        assert helper_name in funcs, f"Expected canonical helper {helper_name} in inline <script>"

    for std_helper in ("formatWholeMoney", "formatExactMoney"):
        src = _strip_js_comments(_reachable_js_source(funcs, consts, [std_helper], max_depth=3))
        assert re.search(r"['\"]en-US['\"]", src), (
            f"Expected {std_helper} to format with 'en-US' grouping commas"
        )
        assert "—" in src or "\\u2014" in src, (
            f"Expected {std_helper} to return '—' for null/undefined/NaN"
        )
        assert re.search(r"Number\.isFinite|isFinite|isNaN", src), (
            f"Expected {std_helper} to guard non-finite / NaN inputs"
        )
        assert "Math.abs" in src, (
            f"Expected {std_helper} to format magnitude with Math.abs and place '-' before symbol"
        )
        assert "\u2212" not in src, f"{std_helper} must use ASCII '-', never Unicode minus '−'"

    compact_src = _strip_js_comments(
        _reachable_js_source(funcs, consts, ["formatCompactMoney"], max_depth=3)
    )
    assert "—" in compact_src or "\\u2014" in compact_src, (
        "Expected formatCompactMoney to return '—' for null/undefined/NaN"
    )
    assert "Math.abs" in compact_src, (
        "Expected formatCompactMoney to use Math.abs and place ASCII '-' before currency symbol"
    )
    assert "\u2212" not in compact_src, (
        "formatCompactMoney must use ASCII '-', never Unicode minus '−'"
    )

    # No broken legacy `$${...toLocaleString(...)}` or `$${...toFixed(2)}` or Unicode `−$`
    broken_tofixed = re.findall(r"\$\$\{[^}`]*\.toFixed\(\s*2\s*\)\}", js_clean)
    assert broken_tofixed == [], (
        f"Found legacy broken `$${{...toFixed(2)}}` template(s) omitting commas / misplacing '-': "
        f"{broken_tofixed!r}"
    )

    broken_tolocale = re.findall(r"(?<![}\w-])\$\$\{[^}`]*\.toLocaleString\(", js_clean)
    assert broken_tolocale == [], (
        f"Found legacy broken `$${{...toLocaleString(...)}}` template(s) placing '-' after '$': "
        f"{broken_tolocale!r}"
    )

    unicode_minus_money = re.findall(r"\u2212\s*\$", js_clean)
    assert unicode_minus_money == [], (
        f"Found Unicode minus before '$' instead of ASCII '-': {unicode_minus_money!r}"
    )

    dollar_before_minus = re.findall(r"\$-\$\{", js_clean)
    assert dollar_before_minus == [], (
        f"Found broken `$-${{...}}` pattern placing '-' after '$': {dollar_before_minus!r}"
    )

    # Specific call-site delegations named in AC 9
    budget_roots = [fn for fn in funcs if re.search(r"budget", fn, flags=re.IGNORECASE)]
    assert budget_roots, "Expected Budget rendering function(s) in <script>"
    budget_src = _reachable_js_source(funcs, consts, budget_roots, max_depth=3)
    assert re.search(r"\bformatExact(?:Money|Usd)\s*\(", budget_src), (
        "Expected Budget table renderer to format Actual cell with formatExactMoney"
    )

    if "fmtMoney" in funcs_all:
        for defn in funcs_all["fmtMoney"]:
            assert re.search(r"\bformatExact(?:Money|Usd)\s*\(", defn), (
                f"Expected fmtMoney to delegate to formatExactMoney, got: {defn!r}"
            )
    else:
        rental_roots = [fn for fn in funcs if re.search(r"rental", fn, flags=re.IGNORECASE)]
        assert rental_roots, "Expected Rental rendering function(s) in <script>"
        rental_src = _reachable_js_source(funcs, consts, rental_roots, max_depth=3)
        assert re.search(r"\bformatExact(?:Money|Usd)\s*\(", rental_src), (
            "Expected Rental transactions to format with formatExactMoney"
        )

    if "fmt0" in funcs_all:
        for defn in funcs_all["fmt0"]:
            assert re.search(r"\bformatWhole(?:Money|Usd)\s*\(", defn), (
                f"Expected every fmt0 helper to delegate to formatWholeMoney, got: {defn!r}"
            )

    if "fmtShort" in funcs_all:
        for defn in funcs_all["fmtShort"]:
            assert re.search(r"\bformatCompact(?:Money|Usd)\s*\(", defn), (
                f"Expected fmtShort to delegate to formatCompactMoney, got: {defn!r}"
            )

    kpi_modules = [
        ("Net Worth", r"networth|^nw"),
        ("Cash Flow", r"cashflow"),
        ("Recurring", r"recurring"),
        ("Plan Report", r"plan.*report|report.*plan|planreport"),
    ]
    for module_label, name_pat in kpi_modules:
        roots = [fn for fn in funcs if re.search(name_pat, fn, flags=re.IGNORECASE)]
        assert roots, f"Expected {module_label} JS function(s) matching /{name_pat}/i"
        mod_src = _reachable_js_source(funcs, consts, roots, max_depth=4)
        assert re.search(r"\bformatWhole(?:Money|Usd)\s*\(", mod_src), (
            f"Expected {module_label} KPI cards to format with formatWholeMoney"
        )

    # Tabular numerals CSS across all 11 selectors listed in AC 9
    styles = _parse_stylesheet(css_text)
    desktop_rules = styles.base_rules + styles.min_640_rules + styles.min_1024_rules
    cprops = styles.custom_props

    tabular_targets: list[tuple[str, HtmlNode]] = [
        (
            ".tabular-nums",
            _build_chain(("body", {}), ("span", {"class": "tabular-nums"})),
        ),
        (
            "table td",
            _build_chain(("body", {}), ("table", {}), ("tbody", {}), ("tr", {}), ("td", {})),
        ),
        (
            ".stat-box .value",
            _build_chain(("body", {}), ("div", {"class": "stat-box"}), ("div", {"class": "value"})),
        ),
        (
            ".home-big",
            _build_chain(("body", {}), ("div", {"class": "home-big"})),
        ),
        (
            ".home-amount",
            _build_chain(("body", {}), ("span", {"class": "home-amount"})),
        ),
        (
            ".cf-figure .value",
            _build_chain(
                ("body", {}),
                ("div", {"class": "cf-figure"}),
                ("div", {"class": "value"}),
            ),
        ),
        (
            ".rec-figure .value",
            _build_chain(
                ("body", {}),
                ("div", {"class": "rec-figure"}),
                ("div", {"class": "value"}),
            ),
        ),
        (
            ".nw-tracker-kpi-value",
            _build_chain(("body", {}), ("div", {"class": "nw-tracker-kpi-value"})),
        ),
        (
            ".sidebar-nw-value",
            _build_chain(
                ("body", {}),
                ("aside", {"id": "accounts-sidebar", "class": "accounts-sidebar"}),
                ("div", {"class": "sidebar-nw-value"}),
            ),
        ),
        (
            ".sidebar-group-total",
            _build_chain(
                ("body", {}),
                ("aside", {"id": "accounts-sidebar", "class": "accounts-sidebar"}),
                ("span", {"class": "sidebar-group-total"}),
            ),
        ),
        (
            ".sidebar-acct-bal",
            _build_chain(
                ("body", {}),
                ("aside", {"id": "accounts-sidebar", "class": "accounts-sidebar"}),
                ("span", {"class": "sidebar-acct-bal"}),
            ),
        ),
    ]
    for selector_label, target_node in tabular_targets:
        computed = _compute_styles(target_node, desktop_rules, custom_props=cprops)
        fvn = (computed.get("font-variant-numeric") or "").lower()
        assert "tabular-nums" in fvn, (
            f"Expected font-variant-numeric: tabular-nums on {selector_label}, got {fvn!r}"
        )
