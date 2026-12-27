"""Acceptance tests for spec 030: Backup, restore, and printable plan report.

Covers API acceptance criteria 1 through 8 via the HTTP API client fixture.
"""

import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

TEST_PIN = "test-pin-1234"
BACKUP_DISPOSITION_RE = re.compile(
    r'^attachment; filename="hinds-finance-backup-\d{8}-\d{6}Z\.db"$'
)
SAFETY_BACKUP_RE = re.compile(r"^pre-restore-\d{8}-\d{6}(?:-\d+)?Z\.db$")
ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
SQLITE_HEADER = b"SQLite format 3\x00"


def _extract_accounts(payload):
    if isinstance(payload, list):
        return payload
    return payload["accounts"]


def _create_account(client, **payload):
    resp = client.post("/api/accounts", json=payload)
    assert resp.status_code in (200, 201), resp.text
    body = resp.json()
    if isinstance(body, dict) and "id" in body:
        return body["id"]
    accts_resp = client.get("/api/accounts")
    assert accts_resp.status_code == 200, accts_resp.text
    for acct in _extract_accounts(accts_resp.json()):
        if acct["name"] == payload["name"]:
            return acct["id"]
    raise AssertionError(f"Created account {payload['name']!r} not found")


def _snapshot_sqlite_file(src_path: Path, dst_path: Path) -> bytes:
    with (
        closing(sqlite3.connect(str(src_path))) as src,
        closing(sqlite3.connect(str(dst_path))) as dst,
    ):
        src.backup(dst)
    with closing(sqlite3.connect(str(dst_path))) as dst:
        dst.execute("PRAGMA journal_mode = DELETE")
    return dst_path.read_bytes()


def _assert_no_backups(backups_dir: Path) -> None:
    if backups_dir.exists():
        assert list(backups_dir.iterdir()) == []


def test_ac1_unauthenticated_requests_return_401_without_side_effects(client, test_db, tmp_path):
    """AC 1: Signed-out requests to backup, restore, and plan report return 401."""
    db_path = Path(test_db)
    backups_dir = db_path.parent / "backups"

    empty_backup_bytes = _snapshot_sqlite_file(db_path, tmp_path / "pre_account.db")
    _create_account(client, name="Stay Intact", type="checking")

    client.cookies.clear()

    r_backup = client.get("/api/backup")
    r_restore = client.post(
        "/api/restore",
        files={"file": ("backup.db", empty_backup_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    r_report = client.get("/api/report/plan")

    assert r_backup.status_code == 401
    assert r_restore.status_code == 401
    assert r_report.status_code == 401

    _assert_no_backups(backups_dir)
    with closing(sqlite3.connect(str(db_path))) as conn:
        names = [
            row[0] for row in conn.execute("SELECT name FROM accounts ORDER BY name").fetchall()
        ]
    assert names == ["Stay Intact"]


def test_ac2_backup_downloads_valid_complete_sqlite_database(client, tmp_path):
    """AC 2: GET /api/backup returns headers and a valid, complete SQLite snapshot."""
    checking_id = _create_account(client, name="Main Checking", type="checking")
    card_id = _create_account(client, name="Rewards Card", type="credit")

    tx_resp = client.post(
        "/api/transactions",
        json={
            "account_id": checking_id,
            "date": "2026-11-05",
            "description": "COFFEE SHOP",
            "amount": -12.5,
        },
    )
    assert tx_resp.status_code in (200, 201), tx_resp.text

    for acct_id, bal in ((checking_id, 4200.75), (card_id, 350.0)):
        nw_resp = client.post(
            "/api/networth",
            json={"month": "2026-11", "account_id": acct_id, "balance": bal},
        )
        assert nw_resp.status_code in (200, 201), nw_resp.text

    resp = client.get("/api/backup")
    assert resp.status_code == 200
    assert resp.headers.get("content-type", "").startswith("application/x-sqlite3")
    assert "no-store" in resp.headers.get("cache-control", "").lower()
    assert BACKUP_DISPOSITION_RE.match(resp.headers.get("content-disposition", ""))
    assert resp.content.startswith(SQLITE_HEADER)

    downloaded_path = tmp_path / "downloaded_backup.db"
    downloaded_path.write_bytes(resp.content)

    with closing(sqlite3.connect(str(downloaded_path))) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        accounts = conn.execute("SELECT name, type FROM accounts ORDER BY name").fetchall()
        transactions = conn.execute("SELECT date, description, amount FROM transactions").fetchall()
        snapshots = conn.execute(
            "SELECT month, balance FROM net_worth_snapshots ORDER BY balance"
        ).fetchall()

    assert accounts == [("Main Checking", "checking"), ("Rewards Card", "credit")]
    assert transactions == [("2026-11-05", "COFFEE SHOP", -12.5)]
    assert snapshots == [("2026-11", 350.0), ("2026-11", 4200.75)]


def test_ac3_backup_mutate_and_restore_roundtrip_creates_safety_copy(client, test_db):
    """AC 3: Restoring a backup rolls back mutations, preserves session, saves pre-restore DB."""
    orig_id = _create_account(client, name="Original Checking", type="checking")
    nw_resp = client.post(
        "/api/networth",
        json={"month": "2026-11", "account_id": orig_id, "balance": 5000.0},
    )
    assert nw_resp.status_code in (200, 201), nw_resp.text

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200
    backup_bytes = backup_resp.content

    after_id = _create_account(client, name="After Backup Card", type="credit")
    tx_resp = client.post(
        "/api/transactions",
        json={
            "account_id": after_id,
            "date": "2026-11-12",
            "description": "POST BACKUP CHARGE",
            "amount": -85.0,
        },
    )
    assert tx_resp.status_code in (200, 201), tx_resp.text

    restore_resp = client.post(
        "/api/restore",
        files={"file": ("backup.db", backup_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert restore_resp.status_code == 200, restore_resp.text
    body = restore_resp.json()
    assert body["status"] == "restored"
    assert body["session_preserved"] is True
    assert body["counts"] == {
        "accounts": 1,
        "transactions": 0,
        "net_worth_snapshots": 1,
    }
    safety_name = body["safety_backup"]
    assert isinstance(safety_name, str)
    assert SAFETY_BACKUP_RE.match(safety_name)

    safety_path = Path(test_db).parent / "backups" / safety_name
    assert safety_path.is_file()
    with closing(sqlite3.connect(str(safety_path))) as safety_conn:
        assert safety_conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        safety_accounts = {
            row[0] for row in safety_conn.execute("SELECT name FROM accounts").fetchall()
        }
        safety_txs = {
            row[0] for row in safety_conn.execute("SELECT description FROM transactions").fetchall()
        }
    assert "Original Checking" in safety_accounts
    assert "After Backup Card" in safety_accounts
    assert "POST BACKUP CHARGE" in safety_txs

    accts_resp = client.get("/api/accounts")
    assert accts_resp.status_code == 200
    acct_names = [a["name"] for a in _extract_accounts(accts_resp.json())]
    assert acct_names == ["Original Checking"]

    networth_resp = client.get("/api/networth")
    assert networth_resp.status_code == 200
    assert networth_resp.json()["totals"]["net_worth"] == 5000.0


def test_ac4_restore_rejects_wrong_or_empty_pin_and_missing_form_fields(client, test_db, tmp_path):
    """AC 4: Wrong/empty PIN returns 403 keeping session alive; missing file/pin returns 422."""
    db_path = Path(test_db)
    backups_dir = db_path.parent / "backups"
    valid_backup = _snapshot_sqlite_file(db_path, tmp_path / "valid_empty.db")

    _create_account(client, name="Active Checking", type="checking")

    for bad_pin in ("wrong-pin", ""):
        resp = client.post(
            "/api/restore",
            files={"file": ("backup.db", valid_backup, "application/x-sqlite3")},
            data={"pin": bad_pin},
        )
        assert resp.status_code == 403
        _assert_no_backups(backups_dir)
        assert client.get("/api/auth/me").status_code == 200
        accts_resp = client.get("/api/accounts")
        assert accts_resp.status_code == 200
        assert [a["name"] for a in _extract_accounts(accts_resp.json())] == ["Active Checking"]

    missing_pin_resp = client.post(
        "/api/restore",
        files={"file": ("backup.db", valid_backup, "application/x-sqlite3")},
    )
    assert missing_pin_resp.status_code == 422

    missing_file_resp = client.post("/api/restore", data={"pin": TEST_PIN})
    assert missing_file_resp.status_code == 422

    _assert_no_backups(backups_dir)
    assert client.get("/api/auth/me").status_code == 200
    accts_resp = client.get("/api/accounts")
    assert [a["name"] for a in _extract_accounts(accts_resp.json())] == ["Active Checking"]


def _build_invalid_restore_payload(kind: str, db_path: Path, tmp_path: Path) -> bytes:
    if kind == "csv_text":
        return b"date,description,amount\n2026-11-01,Groceries,-64.10\n"
    if kind == "empty_file":
        return b""
    if kind == "corrupted_sqlite":
        return SQLITE_HEADER + (b"\xff\xfe\xfd\xfc" * 2048)
    if kind == "missing_core_tables":
        bad_db = tmp_path / "only_notes.db"
        with closing(sqlite3.connect(str(bad_db))) as conn:
            conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
            conn.execute("INSERT INTO notes (body) VALUES ('not a finance db')")
            conn.commit()
        return bad_db.read_bytes()
    if kind == "missing_accounts_type_column":
        bad_db = tmp_path / "missing_accounts_type.db"
        _snapshot_sqlite_file(db_path, bad_db)
        with closing(sqlite3.connect(str(bad_db))) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DROP TABLE accounts")
            conn.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
            conn.commit()
            conn.execute("PRAGMA journal_mode = DELETE")
        return bad_db.read_bytes()
    if kind == "zero_users":
        bad_db = tmp_path / "zero_users.db"
        _snapshot_sqlite_file(db_path, bad_db)
        with closing(sqlite3.connect(str(bad_db))) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM users")
            conn.commit()
            conn.execute("PRAGMA journal_mode = DELETE")
        return bad_db.read_bytes()
    raise ValueError(f"Unknown invalid payload kind: {kind}")


@pytest.mark.parametrize(
    "invalid_kind",
    [
        "csv_text",
        "empty_file",
        "corrupted_sqlite",
        "missing_core_tables",
        "missing_accounts_type_column",
        "zero_users",
    ],
)
def test_ac5_restore_rejects_invalid_uploads_without_temp_or_backup_leftovers(
    client, test_db, tmp_path, invalid_kind
):
    """AC 5: Invalid uploads return 400 with unchanged DB, no safety copy, no leftover temp files."""
    db_path = Path(test_db)
    db_dir = db_path.parent
    backups_dir = db_dir / "backups"

    payload = _build_invalid_restore_payload(invalid_kind, db_path, tmp_path)
    _create_account(client, name="Sentinel Checking", type="checking")
    allowed_db_files = {
        db_path.name,
        f"{db_path.name}-wal",
        f"{db_path.name}-shm",
        f"{db_path.name}-journal",
    }

    resp = client.post(
        "/api/restore",
        files={"file": ("invalid.db", payload, "application/octet-stream")},
        data={"pin": TEST_PIN},
    )
    assert resp.status_code == 400

    _assert_no_backups(backups_dir)
    remaining_names = {entry.name for entry in db_dir.iterdir()}
    assert remaining_names <= allowed_db_files

    accts_resp = client.get("/api/accounts")
    assert accts_resp.status_code == 200
    assert [a["name"] for a in _extract_accounts(accts_resp.json())] == ["Sentinel Checking"]


def test_ac6a_restore_migrates_older_schema_backup(client, test_db, tmp_path):
    """AC 6 (part 1): Older backup missing equity_grants and sessions.last_active_at is migrated."""
    older_path = tmp_path / "older_schema.db"
    _snapshot_sqlite_file(Path(test_db), older_path)
    with closing(sqlite3.connect(str(older_path))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP TABLE IF EXISTS equity_grants")

        cols = conn.execute("PRAGMA table_info(sessions)").fetchall()
        kept_cols = [col for col in cols if col[1] != "last_active_at"]
        col_defs = []
        col_names = []
        for _cid, name, col_type, notnull, dflt_value, pk in kept_cols:
            col_names.append(name)
            parts = [name, col_type or "TEXT"]
            if pk:
                parts.append("PRIMARY KEY")
            if notnull:
                parts.append("NOT NULL")
            if dflt_value is not None:
                parts.append(f"DEFAULT {dflt_value}")
            col_defs.append(" ".join(parts))

        cols_csv = ", ".join(col_names)
        conn.execute(f"CREATE TABLE sessions_legacy ({', '.join(col_defs)})")
        conn.execute(f"INSERT INTO sessions_legacy ({cols_csv}) SELECT {cols_csv} FROM sessions")
        conn.execute("DROP TABLE sessions")
        conn.execute("ALTER TABLE sessions_legacy RENAME TO sessions")
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]

    restore_resp = client.post(
        "/api/restore",
        files={"file": ("older.db", older_path.read_bytes(), "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert restore_resp.status_code == 200, restore_resp.text
    assert restore_resp.json()["session_preserved"] is True

    assert client.get("/api/equity-grants").status_code == 200
    assert client.get("/api/auth/me").status_code == 200

    with closing(sqlite3.connect(test_db)) as restored_conn:
        tables = {
            row[0]
            for row in restored_conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        session_cols = {
            row[1] for row in restored_conn.execute("PRAGMA table_info(sessions)").fetchall()
        }
    assert "equity_grants" in tables
    assert "last_active_at" in session_cols


def test_ac6b_back_to_back_restores_create_distinct_safety_backups(client, test_db, tmp_path):
    """AC 6 (part 2): Immediate second restore creates a distinct pre-restore-*.db file."""
    clean_bytes = _snapshot_sqlite_file(Path(test_db), tmp_path / "clean_base.db")

    _create_account(client, name="Before First Restore", type="checking")
    r1 = client.post(
        "/api/restore",
        files={"file": ("backup.db", clean_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r1.status_code == 200, r1.text

    _create_account(client, name="Before Second Restore", type="checking")
    r2 = client.post(
        "/api/restore",
        files={"file": ("backup.db", clean_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r2.status_code == 200, r2.text

    safety_1 = r1.json()["safety_backup"]
    safety_2 = r2.json()["safety_backup"]
    assert safety_1 != safety_2
    assert SAFETY_BACKUP_RE.match(safety_1)
    assert SAFETY_BACKUP_RE.match(safety_2)

    backups_dir = Path(test_db).parent / "backups"
    path_1 = backups_dir / safety_1
    path_2 = backups_dir / safety_2
    assert path_1.is_file()
    assert path_2.is_file()

    with closing(sqlite3.connect(str(path_1))) as conn1:
        names_1 = [row[0] for row in conn1.execute("SELECT name FROM accounts").fetchall()]
    with closing(sqlite3.connect(str(path_2))) as conn2:
        names_2 = [row[0] for row in conn2.execute("SELECT name FROM accounts").fetchall()]
    assert names_1 == ["Before First Restore"]
    assert names_2 == ["Before Second Restore"]


def test_ac6c_restore_with_only_different_user_invalidates_session(client, test_db, tmp_path):
    """AC 6 (part 3): Restoring DB without signed-in username sets session_preserved=False."""
    candy_db_path = tmp_path / "candy_only.db"
    _snapshot_sqlite_file(Path(test_db), candy_db_path)
    with closing(sqlite3.connect(str(candy_db_path))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM users WHERE username != 'shaka'")
        user_cols = {row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "display_name" in user_cols:
            conn.execute(
                "UPDATE users SET username = 'candy', display_name = 'Candy' "
                "WHERE username = 'shaka'"
            )
        else:
            conn.execute("UPDATE users SET username = 'candy' WHERE username = 'shaka'")
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")
        assert conn.execute("SELECT username FROM users").fetchall() == [("candy",)]

    restore_resp = client.post(
        "/api/restore",
        files={"file": ("candy.db", candy_db_path.read_bytes(), "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert restore_resp.status_code == 200, restore_resp.text
    assert restore_resp.json()["session_preserved"] is False

    me_resp = client.get("/api/auth/me")
    assert me_resp.status_code == 401


def test_ac7_plan_report_on_empty_database(client):
    """AC 7: GET /api/report/plan on fresh empty DB returns zeroes, empty lists, null retirement."""
    resp = client.get("/api/report/plan")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    generated_at = data["generated_at"]
    assert isinstance(generated_at, str)
    assert ISO_UTC_RE.match(generated_at)
    datetime.fromisoformat(generated_at[:-1] + "+00:00")

    assert data["net_worth"] == {
        "assets": 0.0,
        "liabilities": 0.0,
        "net_worth": 0.0,
        "as_of_month": None,
        "unvested_equity_value": 0.0,
        "by_type": [],
    }
    assert data["accounts"] == []
    assert data["retirement"] is None


def test_ac8a_plan_report_matches_demo_seed_figures(client):
    """AC 8 (part 1): GET /api/report/plan matches demo net worth, accounts, and retirement."""
    from scripts.seed_demo_db import seed

    seed(client)

    report_resp = client.get("/api/report/plan")
    assert report_resp.status_code == 200, report_resp.text
    report = report_resp.json()

    home = client.get("/api/home").json()
    networth = client.get("/api/networth").json()
    retirement = client.get("/api/retirement").json()

    nw = report["net_worth"]
    assert nw["assets"] == 2165650.0
    assert nw["liabilities"] == 311800.0
    assert nw["net_worth"] == 1853850.0
    assert nw["unvested_equity_value"] == 70000.0
    assert nw["as_of_month"] == home["net_worth"]["as_of_month"]
    assert nw["by_type"] == networth["by_type"]

    accounts = report["accounts"]
    assert len(accounts) == 8
    account_names = [a["name"] for a in accounts]
    assert account_names == sorted(account_names)

    by_name = {a["name"]: a for a in accounts}
    assert by_name["Demo Credit Card"]["is_liability"] is True
    assert by_name["Demo Credit Card"]["net_worth_contribution"] == -1800.0
    assert by_name["Mortgage"]["is_liability"] is True
    assert by_name["Mortgage"]["net_worth_contribution"] == -310000.0
    assert by_name["Alex RSU Plan"]["balance"] is None
    assert by_name["Alex RSU Plan"]["net_worth_contribution"] is None
    assert by_name["Alex RSU Plan"]["needs_snapshot"] is True

    ret_plan = report["retirement"]
    assert ret_plan is not None
    assert ret_plan["balances"] == {
        "current_balance": 1297650.0,
        "balance_derived": True,
        "pretax_total": 675200.0,
        "roth_total": 221550.0,
        "taxable_investable_total": 400900.0,
    }

    for key, expected_val in retirement["summary"].items():
        assert ret_plan["summary"][key] == expected_val
    assert (
        ret_plan["summary"]["monte_carlo_success_pct"] == retirement["monte_carlo"]["success_pct"]
    )
    assert ret_plan["summary"]["monte_carlo_runs"] == retirement["monte_carlo"]["runs"]

    assumptions = ret_plan["assumptions"]
    assert assumptions["annual_return_pct"] == 6.0
    assert assumptions["inflation_pct"] == 2.5
    assert assumptions["return_volatility_pct"] == 14.0
    assert assumptions["retirement_spending_monthly"] == 9000.0

    people_by_name = {p["name"]: p for p in ret_plan["people"]}
    expected_people = {p["name"]: p for p in retirement["people"]}
    assert people_by_name["Alex"]["retirement_age"] == 58
    assert people_by_name["Sam"]["retirement_age"] == 56
    for person_name in ("Alex", "Sam"):
        for field in (
            "contrib_pretax_monthly",
            "contrib_roth_monthly",
            "contrib_taxable_monthly",
            "ss_claim_age",
            "ss_monthly_benefit",
            "pre_medicare_health_monthly",
        ):
            assert people_by_name[person_name][field] == expected_people[person_name][field]


def test_ac8b_plan_report_handles_529_beneficiary_and_negative_credit_snapshot(client):
    """AC 8 (part 2): 529 beneficiary is reported and -250.0 credit snapshot lowers net worth."""
    from scripts.seed_demo_db import seed

    seed(client)
    home = client.get("/api/home").json()
    as_of_month = home["net_worth"]["as_of_month"]

    _create_account(client, name="Caylee College 529", type="529", beneficiary="Caylee")
    neg_card_id = _create_account(client, name="Negative Snapshot Card", type="credit")
    snap_resp = client.post(
        "/api/networth",
        json={
            "month": as_of_month,
            "account_id": neg_card_id,
            "balance": -250.0,
        },
    )
    assert snap_resp.status_code in (200, 201), snap_resp.text

    updated_resp = client.get("/api/report/plan")
    assert updated_resp.status_code == 200, updated_resp.text
    updated = updated_resp.json()
    updated_by_name = {a["name"]: a for a in updated["accounts"]}

    assert updated_by_name["Caylee College 529"]["beneficiary"] == "Caylee"
    assert updated_by_name["Negative Snapshot Card"]["is_liability"] is True
    assert updated_by_name["Negative Snapshot Card"]["net_worth_contribution"] == -250.0
    assert updated["net_worth"]["liabilities"] == 311800.0 + 250.0
