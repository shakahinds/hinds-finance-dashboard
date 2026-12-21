"""The pipeline gate (scripts/check_pipeline.py) decides which pull requests may merge.

These tests run it against a small git repository and a stand-in for GitHub's
answers, and cover the rules about who may approve: a label counts only when
the owner added it, and a small fix approved on its issue must still prove
itself with a test that fails without the fix.
"""

import re
import subprocess
import sys

import pytest

import scripts.check_pipeline as gate

OWNER = "shakahinds"
BOT = "shakahinds-bot"
PR = 40

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
PASSES_ANYWAY = "from backend.calc import add\n\n\ndef test_zero():\n    assert add(0, 0) == 0\n"
CATCHES_BUG = "from backend.calc import add\n\n\ndef test_sum():\n    assert add(2, 3) == 5\n"


def _git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


def _commit(repo, files, message, role=None):
    for path, content in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    _git("add", "-A")
    trailer = ["-m", f"Pipeline-Role: {role}"] if role else []
    _git("commit", "-q", "--allow-empty", "-m", message, *trailer)


class FakeGitHub:
    """Answers the two questions the gate asks: an issue's events, and the issue itself."""

    def __init__(self):
        self.events = {}
        self.issues = {}

    def label(self, number, name, actor, event="labeled"):
        self.events.setdefault(number, []).append(
            {"event": event, "label": {"name": name}, "actor": {"login": actor}}
        )

    def issue(self, number, state="open", is_pull_request=False):
        self.issues[number] = {"number": number, "state": state}
        if is_pull_request:
            self.issues[number]["pull_request"] = {}

    def get(self, path):
        events = re.match(r"issues/(\d+)/events\?", path)
        if events:
            return self.events.get(int(events.group(1)), [])
        return self.issues[int(re.match(r"issues/(\d+)$", path).group(1))]


@pytest.fixture()
def github(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(gate, "github_get", fake.get)
    return fake


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """A repository whose main has a bug in backend/calc.py, with a `fix` branch checked out."""
    path = tmp_path / "repo"
    path.mkdir()
    monkeypatch.chdir(path)
    for key in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{key}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{key}_EMAIL", "test@example.com")
    _git("init", "-q", "-b", "main")
    _commit(path, {"backend/calc.py": BUGGY, "tests/test_calc.py": PASSES_ANYWAY}, "Start")
    _git("checkout", "-q", "-b", "fix")
    return path


def _run_gate(monkeypatch, capsys, body=""):
    monkeypatch.setenv("PR_NUMBER", str(PR))
    monkeypatch.setenv("PR_BODY", body)
    monkeypatch.setenv("GITHUB_REPOSITORY_OWNER", OWNER)
    monkeypatch.setattr(sys, "argv", ["check_pipeline.py", "--base", "main", "--head", "fix"])
    code = gate.main()
    return code, capsys.readouterr().out


# --- Who added a label -------------------------------------------------------


@pytest.mark.parametrize(
    "history, expected",
    [
        ([("labeled", OWNER)], {"no-spec"}),
        ([("labeled", BOT)], set()),
        ([("labeled", OWNER), ("unlabeled", OWNER)], set()),
        # The latest add decides, so nobody can ride on an approval the owner withdrew
        # or re-add a label the owner's approval was attached to.
        ([("labeled", OWNER), ("unlabeled", BOT), ("labeled", BOT)], set()),
        ([("labeled", BOT), ("unlabeled", OWNER), ("labeled", OWNER)], {"no-spec"}),
        ([("labeled", "ShakaHinds")], {"no-spec"}),
    ],
)
def test_a_label_counts_only_when_the_owner_added_it_last(history, expected):
    events = [
        {"event": event, "label": {"name": "no-spec"}, "actor": {"login": actor}}
        for event, actor in history
    ]
    events.insert(0, {"event": "assigned", "actor": {"login": BOT}})

    assert gate.owner_labels(events, OWNER) == expected


def test_linked_issues_reads_the_words_github_closes_issues_on():
    body = "Closes #31\n\nAlso fixes #7, resolved: #8. See #9 and specs/014-home.md. Encloses #10."

    assert gate.linked_issues(body) == [31, 7, 8]


# --- no-spec on the pull request --------------------------------------------


def test_owners_no_spec_on_the_pull_request_skips_the_gates(repo, github, monkeypatch, capsys):
    _commit(repo, {"scripts/check_pipeline.py": "# changed\n"}, "Change the gate")
    github.label(PR, "no-spec", OWNER)

    code, _ = _run_gate(monkeypatch, capsys)

    assert code == 0


def test_an_agents_no_spec_on_the_pull_request_is_ignored(repo, github, monkeypatch, capsys):
    _commit(repo, {"backend/calc.py": FIXED}, "Fix add")
    github.label(PR, "no-spec", BOT)

    code, out = _run_gate(monkeypatch, capsys)

    assert code == 1
    assert f"The 'no-spec' label was added by {BOT}" in out


def test_the_gate_fails_when_github_cannot_say_who_added_the_labels(repo, monkeypatch, capsys):
    def unreachable(path):
        raise gate.GateError("no answer")

    monkeypatch.setattr(gate, "github_get", unreachable)

    code, out = _run_gate(monkeypatch, capsys)

    assert code == 1
    assert "Can't tell who approved" in out


# --- A small fix approved on its issue --------------------------------------


@pytest.fixture()
def approved_issue(github):
    github.issue(31)
    github.label(31, "no-spec", OWNER)
    return 31


def test_fix_with_a_test_that_fails_without_it_passes(
    repo, github, approved_issue, monkeypatch, capsys
):
    _commit(repo, {"backend/calc.py": FIXED, "tests/test_sum.py": CATCHES_BUG}, "Fix add")

    code, out = _run_gate(monkeypatch, capsys, body="Closes #31")

    assert code == 0, out


def test_fix_whose_test_passes_without_it_is_rejected(
    repo, github, approved_issue, monkeypatch, capsys
):
    _commit(repo, {"backend/calc.py": FIXED, "tests/test_more.py": PASSES_ANYWAY}, "Fix add")

    code, out = _run_gate(monkeypatch, capsys, body="Closes #31")

    assert code == 1
    assert "already pass without it" in out


def test_backend_fix_without_a_test_is_rejected(repo, github, approved_issue, monkeypatch, capsys):
    _commit(repo, {"backend/calc.py": FIXED}, "Fix add")

    code, out = _run_gate(monkeypatch, capsys, body="Closes #31")

    assert code == 1
    assert "needs a regression test" in out


def test_fix_outside_backend_needs_no_test(repo, github, approved_issue, monkeypatch, capsys):
    _commit(repo, {"frontend/index.html": "<p>fixed typo</p>\n"}, "Fix a typo")

    code, out = _run_gate(monkeypatch, capsys, body="Fixes #31")

    assert code == 0, out


@pytest.mark.parametrize(
    "path",
    [
        "scripts/check_pipeline.py",
        ".github/workflows/pipeline.yml",
        "specs/014-home-overview.md",
        "tests/acceptance/test_014_home_overview.py",
    ],
)
def test_fix_approved_on_its_issue_cannot_touch_the_gate_specs_or_acceptance_tests(
    repo, github, approved_issue, monkeypatch, capsys, path
):
    _commit(repo, {path: "# changed\n"}, "Change a protected file")

    code, out = _run_gate(monkeypatch, capsys, body="Closes #31")

    assert code == 1
    assert path in out


@pytest.mark.parametrize("problem", ["label from an agent", "issue closed", "is a pull request"])
def test_only_an_open_issue_with_the_owners_label_approves_a_fix(
    repo, github, monkeypatch, capsys, problem
):
    github.issue(
        31,
        state="closed" if problem == "issue closed" else "open",
        is_pull_request=problem == "is a pull request",
    )
    github.label(31, "no-spec", BOT if problem == "label from an agent" else OWNER)
    _commit(repo, {"backend/calc.py": FIXED, "tests/test_sum.py": CATCHES_BUG}, "Fix add")

    code, out = _run_gate(monkeypatch, capsys, body="Closes #31")

    # Without the approval it is judged as a feature, which it is not.
    assert code == 1
    assert "PR description must name its spec" in out


def test_a_pull_requests_tests_run_without_the_token(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    monkeypatch.setenv("GH_TOKEN", "secret")
    (tmp_path / "test_env.py").write_text(
        "import os\n\n\ndef test_no_token():\n"
        "    assert 'GITHUB_TOKEN' not in os.environ and 'GH_TOKEN' not in os.environ\n"
    )

    result = gate.run_pytest(["test_env.py"], str(tmp_path))

    assert result.returncode == 0, result.stdout


# --- The full pipeline -------------------------------------------------------

SPEC_BODY = "Spec: specs/001-sum.md\n\nCloses #20"


def _build_feature(repo, report="- PASS: 1\n- **FAIL:** 0\n\n1. **PASS**: adds up\n"):
    _commit(repo, {"specs/001-sum.md": "# 001: Sum\n"}, "Add spec", role="planner")
    _commit(repo, {"tests/acceptance/test_001_sum.py": CATCHES_BUG}, "Add tests", "test-author")
    _commit(repo, {"backend/calc.py": FIXED}, "Fix add", role="implementer")
    _commit(repo, {}, "Review: no new tests", role="reviewer")
    _commit(repo, {"specs/001-sum.verification.md": report}, "Verify", role="verifier")


def test_finished_feature_with_the_owners_spec_approval_passes(repo, github, monkeypatch, capsys):
    _build_feature(repo)
    github.issue(20)
    github.label(PR, "spec-approved", OWNER)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 0, out


def test_finished_feature_with_an_agents_spec_approval_fails(repo, github, monkeypatch, capsys):
    _build_feature(repo)
    github.issue(20)
    github.label(PR, "spec-approved", BOT)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert f"The 'spec-approved' label was added by {BOT}" in out
    assert f"added by {OWNER} after reading the spec" in out


@pytest.mark.parametrize(
    "report",
    ["- PASS: 0\n- FAIL: 1\n\n1. **FAIL**: 2 + 3 gave -1\n", "Summary: 10 FAIL, 15 PASS\n"],
)
def test_feature_whose_verification_records_a_fail_cannot_merge(
    repo, github, monkeypatch, capsys, report
):
    _build_feature(repo, report=report)
    github.issue(20)
    github.label(PR, "spec-approved", OWNER)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert "records a FAIL" in out
