"""Unit tests for repo-tracked Mac Mini conductor & infra scripts under scripts/conductor/."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

CONDUCTOR_DIR = Path(__file__).resolve().parent.parent / "scripts" / "conductor"
if str(CONDUCTOR_DIR) not in sys.path:
    sys.path.insert(0, str(CONDUCTOR_DIR))

import auto_deploy_8010 as deploy  # noqa: E402
import conductor_watcher as cw  # noqa: E402
import openrouter_reviewer as orr  # noqa: E402
import pre_review_gate as gate  # noqa: E402


def _owner_label_event(label: str, actor: str = "shakahinds") -> list[dict]:
    return [{"event": "labeled", "label": {"name": label}, "actor": {"login": actor}}]


def _make_pr(
    number: int,
    spec: str,
    head: str,
    sha: str = "abcdef123456",
    labels: list[str] | None = None,
    roles: list[str] | None = None,
    ci_ok: bool = True,
    gate_status: str = "SUCCESS",
    reviews: list[dict] | None = None,
) -> dict:
    commits = [
        {
            "messageHeadline": f"commit {i}",
            "messageBody": f"Pipeline-Role: {r}",
            "committedDate": f"2026-12-25T0{i}:00:00Z",
        }
        for i, r in enumerate(roles or ["planner"], start=1)
    ]
    rollup = [
        {"name": "lint", "conclusion": "SUCCESS" if ci_ok else "FAILURE"},
        {"name": "test", "conclusion": "SUCCESS" if ci_ok else "FAILURE"},
        {"name": "secrets", "conclusion": "SUCCESS"},
        {"name": "pipeline-gate", "conclusion": gate_status},
    ]
    return {
        "number": number,
        "title": f"PR {number}",
        "body": f"Spec: {spec}",
        "headRefName": head,
        "headRefOid": sha,
        "labels": [{"name": lbl} for lbl in (labels or [])],
        "commits": commits,
        "reviews": reviews or [],
        "statusCheckRollup": rollup,
    }


def test_parse_claude_quota_formats():
    raw_list = json.dumps(
        [
            {"group": "Gemini Models", "remaining_pct": 92},
            {"group": "Claude & GPT (5h)", "remaining_pct": 14},
            {"group": "Claude & GPT (Weekly)", "remaining_pct": 48},
        ]
    )
    assert cw.parse_claude_quota_pct(raw_list) == 14.0

    raw_dict = json.dumps(
        {
            "quotas": {
                "anthropic_5h": {"remainingFraction": 0.18},
                "gemini_5h": {"remainingFraction": 0.85},
            }
        }
    )
    assert cw.parse_claude_quota_pct(raw_dict) == pytest.approx(18.0)

    raw_text = "Gemini Pro: 88% remaining\nClaude / GPT 5h: 12% remaining\n"
    assert cw.parse_claude_quota_pct(raw_text) == 12.0


def test_stage5_hydrogen_primary_and_openrouter_fallback():
    # auto mode defaults to agentic Antigravity (Gemini Hydrogen High) when Gemini quota is healthy
    runner, reason = cw.select_stage5_runner(
        stage5_mode="auto", gemini_quota_pct=45.0, min_gemini_quota_pct=5.0, has_openrouter_key=True
    )
    assert runner == "antigravity"
    assert "Hydrogen" in reason

    # auto mode falls back to OpenRouter only when Gemini quota is below threshold and key is set
    runner, reason = cw.select_stage5_runner(
        stage5_mode="auto", gemini_quota_pct=2.0, min_gemini_quota_pct=5.0, has_openrouter_key=True
    )
    assert runner == "openrouter"
    assert "2.0%" in reason

    # auto mode stays on Antigravity if Gemini quota is low but no OpenRouter key is configured
    runner, _ = cw.select_stage5_runner(
        stage5_mode="auto", gemini_quota_pct=2.0, min_gemini_quota_pct=5.0, has_openrouter_key=False
    )
    assert runner == "antigravity"

    # explicit openrouter mode uses openrouter when key is set, else falls back to antigravity
    runner, _ = cw.select_stage5_runner(stage5_mode="openrouter", has_openrouter_key=True)
    assert runner == "openrouter"
    runner, reason = cw.select_stage5_runner(stage5_mode="openrouter", has_openrouter_key=False)
    assert runner == "antigravity"
    assert "OPENROUTER_API_KEY" in reason

    # explicit antigravity mode goes directly to Gemini Hydrogen High
    runner, reason = cw.select_stage5_runner(stage5_mode="antigravity", has_openrouter_key=True)
    assert runner == "antigravity"
    assert "Hydrogen" in reason


def test_parallel_batch_and_active_slot_pruning():
    triggers = [
        {"key": "issue:23:spec", "work_unit": "issue:23"},
        {"key": "issue:30:spec", "work_unit": "issue:30"},
        {"key": "pr:41:stage3:aaa", "work_unit": "pr:41"},
        {"key": "pr:41:stage4:bbb", "work_unit": "pr:41"},
    ]
    batch = cw.select_batch_for_dispatch(triggers, dispatched={}, active={}, max_concurrent=2)
    assert [t["key"] for t in batch] == ["issue:23:spec", "issue:30:spec"]

    active = {"pr:41": {"key": "pr:41:stage3:aaa", "started_epoch": 1000.0}}
    batch2 = cw.select_batch_for_dispatch(
        [triggers[2], triggers[0], triggers[1]], dispatched={}, active=active, max_concurrent=2
    )
    assert [t["key"] for t in batch2] == ["issue:23:spec"]

    pruned = cw.prune_active_slots(
        {
            "pr:41": {"key": "pr:41:stage3:old", "started_epoch": 900.0},
            "issue:23": {"key": "issue:23:spec", "started_epoch": 100.0},
            "issue:30": {"key": "issue:30:spec", "started_epoch": 950.0},
        },
        current_trigger_keys={"pr:41:stage4:new", "issue:23:spec", "issue:30:spec"},
        now=1000.0,
        ttl_seconds=600,
    )
    assert list(pruned.keys()) == ["issue:30"]


def test_stage5_trigger_routes_hydrogen_primary_and_openrouter_on_low_gemini_quota():
    pr = _make_pr(
        41,
        "specs/015-cash-flow.md",
        "feat/015-cash-flow",
        labels=["spec-approved"],
        roles=["planner", "test-author", "implementer"],
    )
    triggers = cw.evaluate_triggers(
        spec_issues=[],
        open_issues=[],
        open_prs=[pr],
        events_fetcher=lambda _: _owner_label_event("spec-approved"),
        gemini_quota_checker=lambda: 60.0,
        stage5_mode="auto",
        has_openrouter_key=True,
    )
    assert len(triggers) == 1
    assert triggers[0]["stage"] == "stage5"
    assert triggers[0]["runner"] == "antigravity"
    assert "gemini-4-hydrogen-high" in triggers[0]["prompt"]
    assert triggers[0]["worktree"].endswith("wt-015-cash-flow")

    # When Gemini quota is below threshold, falls back to OpenRouter
    triggers_fallback = cw.evaluate_triggers(
        spec_issues=[],
        open_issues=[],
        open_prs=[pr],
        events_fetcher=lambda _: _owner_label_event("spec-approved"),
        gemini_quota_checker=lambda: 1.0,
        min_gemini_quota_pct=5.0,
        stage5_mode="auto",
        has_openrouter_key=True,
    )
    assert triggers_fallback[0]["runner"] == "openrouter"

    # Stage 4 uses Helium Medium + parallel disjoint-file guidance; Stage 6 uses Neon Medium
    pr_stage4 = _make_pr(
        42,
        "specs/016-test.md",
        "feat/016-test",
        labels=["spec-approved"],
        roles=["planner", "test-author"],
    )
    t4 = cw.evaluate_triggers(
        spec_issues=[],
        open_issues=[],
        open_prs=[pr_stage4],
        events_fetcher=lambda _: _owner_label_event("spec-approved"),
    )
    assert "gemini-4-helium-medium" in t4[0]["prompt"]
    assert "disjoint files" in t4[0]["prompt"]

    pr_stage6 = _make_pr(
        43,
        "specs/017-test.md",
        "feat/017-test",
        labels=["spec-approved"],
        roles=["planner", "test-author", "implementer", "reviewer"],
    )
    t6 = cw.evaluate_triggers(
        spec_issues=[],
        open_issues=[],
        open_prs=[pr_stage6],
        events_fetcher=lambda _: _owner_label_event("spec-approved"),
    )
    assert "gemini-4-neon-medium" in t6[0]["prompt"]


def test_openrouter_reviewer_verdict_and_safety(tmp_path):
    assert orr.validate_verdict("No blocking findings\n\nLooks solid.") == ("no-blocking", 0)
    assert orr.validate_verdict("Blocking findings: 2\n\n1. Bug A\n2. Bug B") == ("blocking", 2)
    wrapped = (
        "<analysis>Wait, maybe Blocking findings: 3? Let me check... actually all fine.</analysis>\n"
        "<review>\nNo blocking findings\n\n### Non-blocking notes\n- Clean.\n</review>"
    )
    assert orr.extract_review_body(wrapped).startswith("No blocking findings")
    assert orr.validate_verdict(wrapped) == ("no-blocking", 0)
    with pytest.raises(ValueError):
        orr.validate_verdict("Blocking findings: 0\nNothing wrong")
    with pytest.raises(ValueError):
        orr.validate_verdict("LGTM! Ship it.")

    live = Path.home() / "hinds-finance-dashboard"
    with pytest.raises(ValueError):
        orr.validate_worktree_safety(str(live), allow_any_dir=True)
    with pytest.raises(ValueError):
        orr.validate_worktree_safety(str(tmp_path), allow_any_dir=False)
    assert orr.validate_worktree_safety(str(tmp_path), allow_any_dir=True) == tmp_path.resolve()


def test_pre_review_gate_js_syntax_and_live_guard(tmp_path):
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "index.html").write_text(
        "<html><body><script>function ok() { return 1; }</script></body></html>",
        encoding="utf-8",
    )
    ok, detail = gate.check_js_syntax(tmp_path)
    assert ok, detail

    (tmp_path / "frontend" / "index.html").write_text(
        "<html><body><script>function broken( { return 1; }</script></body></html>",
        encoding="utf-8",
    )
    ok2, detail2 = gate.check_js_syntax(tmp_path)
    if shutil.which("node"):
        assert not ok2
        assert "index.html" in detail2
    else:
        assert ok2 and "skipped" in detail2

    with pytest.raises(ValueError):
        gate.validate_worktree_safety(
            str(Path.home() / "hinds-finance-dashboard"), allow_any_dir=True
        )


def test_auto_deploy_atomic_backup_and_retention(tmp_path):
    db = tmp_path / "finance.db"
    bdir = tmp_path / "backups"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO items (name) VALUES ('checking')")
    conn.commit()
    conn.close()

    for i in range(4):
        p = deploy.atomic_sqlite_backup(db, bdir, f"sha{i}", keep=2)
        assert p is not None

    remaining = sorted(bdir.glob("pre-deploy-*.db"))
    assert len(remaining) == 2
    c2 = sqlite3.connect(str(remaining[-1]))
    row = c2.execute("SELECT name FROM items").fetchone()
    c2.close()
    assert deploy.HEALTH_URL == "http://127.0.0.1:8010/"
    assert deploy.LAUNCHD_LABEL == "com.hinds.financedashboard"
    assert row == ("checking",)


def test_gh_rest_etag_caches_and_reuses_304(monkeypatch):
    import subprocess

    calls = []

    def fake_run(cmd, cwd=None, timeout=45):
        calls.append(cmd)
        if any("If-None-Match" in arg for arg in cmd):
            return subprocess.CompletedProcess(
                cmd, 1, stdout="HTTP/2.0 304 Not Modified\r\n\r\n", stderr="gh: HTTP 304"
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='HTTP/2.0 200 OK\r\nETag: "abc123"\r\n\r\n[{"number": 23}]',
            stderr="",
        )

    monkeypatch.setattr(cw, "run_cmd", fake_run)
    state: dict = {}
    first = cw.gh_rest_etag("repos/o/r/issues", "open_issues", state)
    assert first == [{"number": 23}]
    assert state["etag_cache"]["open_issues"]["etag"] == '"abc123"'

    second = cw.gh_rest_etag("repos/o/r/issues", "open_issues", state)
    assert second == [{"number": 23}]
    assert any('If-None-Match: "abc123"' in arg for arg in calls[1])


def test_normalize_rest_pr():
    pr = {
        "number": 41,
        "title": "Cash flow",
        "body": "Spec: specs/015-cash-flow.md",
        "head": {"ref": "feat/015-cash-flow", "sha": "deadbeef1234"},
        "labels": [{"name": "spec-approved"}],
    }
    commits = [
        {
            "commit": {
                "message": "Implement feature\n\nPipeline-Role: implementer",
                "committer": {"date": "2026-12-25T12:00:00Z"},
            }
        }
    ]
    reviews = [{"id": 99, "body": "No blocking findings", "submitted_at": "2026-12-25T13:00:00Z"}]
    checks = {"check_runs": [{"name": "test", "conclusion": "success", "status": "completed"}]}
    norm = cw._normalize_rest_pr(pr, commits, reviews, checks)
    assert norm["headRefName"] == "feat/015-cash-flow"
    assert norm["commits"][0]["messageBody"] == "Pipeline-Role: implementer"
    assert norm["reviews"][0]["id"] == "99"
    assert cw.ci_checks_status(norm["statusCheckRollup"]) == {"test": "SUCCESS"}


def test_parse_project_spec_issues():
    payload = {
        "data": {
            "user": {
                "projectV2": {
                    "items": {
                        "nodes": [
                            {
                                "fieldValueByName": {"name": "Spec"},
                                "content": {
                                    "number": 23,
                                    "title": "Lifetime income",
                                    "url": "https://github.com/shakahinds/hinds-finance-dashboard/issues/23",
                                    "state": "OPEN",
                                    "repository": {
                                        "nameWithOwner": "shakahinds/hinds-finance-dashboard"
                                    },
                                },
                            },
                            {
                                "fieldValueByName": {"name": "Spec"},
                                "content": {
                                    "number": 15,
                                    "title": "Closed issue",
                                    "url": "https://github.com/shakahinds/hinds-finance-dashboard/issues/15",
                                    "state": "CLOSED",
                                    "repository": {
                                        "nameWithOwner": "shakahinds/hinds-finance-dashboard"
                                    },
                                },
                            },
                            {
                                "fieldValueByName": {"name": "Backlog"},
                                "content": {
                                    "number": 24,
                                    "title": "Backlog item",
                                    "url": "https://github.com/shakahinds/hinds-finance-dashboard/issues/24",
                                    "state": "OPEN",
                                    "repository": {
                                        "nameWithOwner": "shakahinds/hinds-finance-dashboard"
                                    },
                                },
                            },
                        ]
                    }
                }
            }
        }
    }
    parsed = cw.parse_project_spec_issues(payload, repo="shakahinds/hinds-finance-dashboard")
    assert [i["number"] for i in parsed] == [23]


def test_load_local_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env.openrouter"
    env_file.write_text(
        '# comment\nexport TEST_HINDS_FOO="bar"\nTEST_HINDS_BAZ=qux\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("TEST_HINDS_FOO", raising=False)
    monkeypatch.setenv("TEST_HINDS_BAZ", "keep_existing")
    cw._load_local_env_file([env_file])
    assert cw.os.environ["TEST_HINDS_FOO"] == "bar"
    assert cw.os.environ["TEST_HINDS_BAZ"] == "keep_existing"


def test_parse_real_agy_usage_json_claude_and_gemini():
    real_payload = json.dumps(
        {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "remaining_fraction": 0.35785,
                                },
                                {
                                    "id": "gemini-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "remaining_fraction": 0.955,
                                },
                            ],
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {
                                    "id": "3p-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "remaining_fraction": 0,
                                },
                                {
                                    "id": "3p-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "disabled": True,
                                    "remaining_fraction": 1,
                                },
                            ],
                        },
                    ]
                },
            },
        }
    )
    assert cw.parse_claude_quota_pct(real_payload) == 0.0
    assert cw.parse_gemini_quota_pct(real_payload) == pytest.approx(35.785, rel=1e-3)


def test_dispatch_openrouter_falls_back_to_antigravity_hydrogen(monkeypatch, tmp_path):
    import subprocess

    cmds_run: list[list[str]] = []

    def fake_run(cmd, cwd=None, timeout=300):
        cmds_run.append(cmd)
        if "--provider" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="OpenRouter 502 error")
        return subprocess.CompletedProcess(cmd, 0, stdout="dispatched", stderr="")

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(cw, "PRE_REVIEW_GATE_ENABLED", False)
    monkeypatch.setattr(cw, "ensure_worktree_synced", lambda wt, ref: None)
    monkeypatch.setattr(cw, "run_cmd", fake_run)

    trig = {
        "key": "pr:51:stage5:abc",
        "work_unit": "pr:51",
        "stage": "stage5",
        "runner": "openrouter",
        "pr_number": 51,
        "spec_path": "specs/030-backup.md",
        "head_ref": "feat/030-backup",
        "worktree": str(tmp_path),
        "reason": "test",
        "prompt": "Dispatch Stage 5 Adversarial Reviewer (Google / gemini-4-hydrogen-high)",
    }
    ok = cw.dispatch_trigger(trig, backend="sidecar", dry_run=False)
    assert ok is True
    assert trig["runner"] == "antigravity"
    assert len(cmds_run) == 2
    assert "--provider" in cmds_run[0]
    assert cmds_run[1][:2] == ["agentapi", "new-conversation"]
    assert "gemini-4-hydrogen-high" in cmds_run[1][-1]


def test_dispatch_antigravity_stage5_falls_back_to_openrouter(monkeypatch, tmp_path):
    import subprocess

    cmds_run: list[list[str]] = []

    def fake_run(cmd, cwd=None, timeout=300):
        cmds_run.append(cmd)
        if cmd[0] == "agentapi":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="sidecar unavailable")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(cw, "PRE_REVIEW_GATE_ENABLED", False)
    monkeypatch.setattr(cw, "ensure_worktree_synced", lambda wt, ref: None)
    monkeypatch.setattr(cw, "run_cmd", fake_run)

    trig = {
        "key": "pr:51:stage5:abc",
        "work_unit": "pr:51",
        "stage": "stage5",
        "runner": "antigravity",
        "pr_number": 51,
        "spec_path": "specs/030-backup.md",
        "head_ref": "feat/030-backup",
        "worktree": str(tmp_path),
        "reason": "test",
        "prompt": "Dispatch Stage 5 Adversarial Reviewer (Google / gemini-4-hydrogen-high)",
    }
    ok = cw.dispatch_trigger(trig, backend="sidecar", dry_run=False)
    assert ok is True
    assert trig["runner"] == "openrouter"
    assert len(cmds_run) == 2
    assert cmds_run[0][:2] == ["agentapi", "new-conversation"]
    assert "--provider" in cmds_run[1]


def test_gemini_quota_guard_and_pr_priority():
    triggers = [
        {"key": "issue:27:spec", "stage": "stage2", "runner": "antigravity"},
        {"key": "pr:51:stage4:aaa", "stage": "stage4", "runner": "antigravity"},
        {"key": "pr:52:stage5:bbb", "stage": "stage5", "runner": "openrouter"},
        {"key": "pr:53:stage6:ccc", "stage": "stage6", "runner": "antigravity"},
    ]
    ordered = cw.prioritize_triggers(triggers)
    assert [t["key"] for t in ordered] == [
        "pr:53:stage6:ccc",
        "pr:52:stage5:bbb",
        "pr:51:stage4:aaa",
        "issue:27:spec",
    ]

    allowed, paused = cw.filter_batch_by_gemini_quota(
        ordered, gemini_quota_pct=2.0, min_quota_pct=5.0
    )
    assert [t["key"] for t in allowed] == ["pr:52:stage5:bbb"]
    assert len(paused) == 3

    allowed_ok, paused_ok = cw.filter_batch_by_gemini_quota(
        ordered, gemini_quota_pct=35.0, min_quota_pct=5.0
    )
    assert len(allowed_ok) == 4
    assert paused_ok == []


def test_stage5_and_stage6_dedup_key_ignores_merge_main_and_empty_reviewer_commits():
    """Plain Merge branch 'main' or duplicate reviewer commits must NOT re-trigger Stage 5/6."""
    base_commits = [
        {
            "oid": "111111111111",
            "messageHeadline": "Spec",
            "messageBody": "Pipeline-Role: planner",
            "committedDate": "2026-12-27T01:00:00Z",
        },
        {
            "oid": "222222222222",
            "messageHeadline": "Tests",
            "messageBody": "Pipeline-Role: test-author",
            "committedDate": "2026-12-27T02:00:00Z",
        },
        {
            "oid": "implsha12345",
            "messageHeadline": "Implement",
            "messageBody": "Pipeline-Role: implementer",
            "committedDate": "2026-12-27T03:00:00Z",
        },
        {
            "oid": "revsha111111",
            "messageHeadline": "Review passed",
            "messageBody": "Pipeline-Role: reviewer",
            "committedDate": "2026-12-27T04:00:00Z",
        },
    ]
    pr_before_merge = _make_pr(
        53,
        "specs/019-search.md",
        "feat/019-search",
        sha="revsha111111",
        labels=["spec-approved"],
    )
    pr_before_merge["commits"] = list(base_commits)

    pr_after_merge = _make_pr(
        53,
        "specs/019-search.md",
        "feat/019-search",
        sha="mergesha9999",
        labels=["spec-approved"],
    )
    pr_after_merge["commits"] = [
        *base_commits,
        {
            "oid": "mergesha9999",
            "messageHeadline": "Merge branch 'main' into feat/019-search",
            "messageBody": "",
            "committedDate": "2026-12-27T05:00:00Z",
        },
    ]

    t1 = cw.evaluate_triggers(
        [], [], [pr_before_merge], events_fetcher=lambda _: _owner_label_event("spec-approved")
    )
    t2 = cw.evaluate_triggers(
        [], [], [pr_after_merge], events_fetcher=lambda _: _owner_label_event("spec-approved")
    )
    assert t1[0]["key"] == "pr:53:stage6:implsha12345"
    assert t2[0]["key"] == "pr:53:stage6:implsha12345"

    # A new implementer commit MUST produce a new Stage 5 key
    pr_new_impl = _make_pr(
        53,
        "specs/019-search.md",
        "feat/019-search",
        sha="newimpl67890",
        labels=["spec-approved"],
    )
    pr_new_impl["commits"] = [
        *pr_after_merge["commits"],
        {
            "oid": "newimpl67890",
            "messageHeadline": "Fix bug",
            "messageBody": "Pipeline-Role: implementer",
            "committedDate": "2026-12-27T06:00:00Z",
        },
    ]
    t3 = cw.evaluate_triggers(
        [], [], [pr_new_impl], events_fetcher=lambda _: _owner_label_event("spec-approved")
    )
    assert t3[0]["key"] == "pr:53:stage5:newimpl67890"
