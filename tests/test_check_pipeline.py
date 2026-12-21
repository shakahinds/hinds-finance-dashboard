"""The pipeline gate (scripts/check_pipeline.py) decides which pull requests may merge.

These tests run it against a small git repository and a stand-in for GitHub's
answers. They cover who may approve (a label counts only when the owner added
it), what a small fix approved on its issue must still prove, and the ways a
feature could slip past its stages.
"""

import subprocess
import sys

import pytest

import scripts.check_pipeline as gate

OWNER = "shakahinds"
BOT = "shakahinds-bot"
REPO = "shakahinds/hinds-finance-dashboard"
PR = 40

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
PASSES_ANYWAY = "from backend.calc import add\n\n\ndef test_zero():\n    assert add(0, 0) == 0\n"
CATCHES_BUG = "from backend.calc import add\n\n\ndef test_sum():\n    assert add(2, 3) == 5\n"
ONLY_ERRORS = "def test_sum(no_such_fixture):\n    assert True\n"
CLEAN_REPORT = "- PASS: 1\n- **FAIL:** 0\n\n1. **PASS**: adds up\n"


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


def _head():
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _merge_main(repo, files_on_main, edits=None, role=None):
    """Move main forward, then bring the `fix` branch up to date.

    `edits` are written into the merge commit itself: settling a conflict, or
    changing files that the merge had no need to touch.
    """
    _git("checkout", "-q", "main")
    _commit(repo, files_on_main, "Other work lands on main")
    _git("checkout", "-q", "fix")
    # A conflict makes git stop with an error; the edits below settle it.
    subprocess.run(["git", "merge", "-q", "--no-ff", "--no-commit", "main"], capture_output=True)
    for path, content in (edits or {}).items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(content)
    _git("add", "-A")
    trailer = ["-m", f"Pipeline-Role: {role}"] if role else []
    _git("commit", "-q", "-m", "Merge branch 'main' into fix", *trailer)


class FakeGitHub:
    """Answers what the gate asks GitHub: an issue's events, and which issues a PR closes."""

    def __init__(self):
        self.events = {}
        self.closing = []

    def label(self, number, name, actor, event="labeled"):
        self.events.setdefault(number, []).append(
            {"event": event, "label": {"name": name}, "actor": {"login": actor}}
        )

    def link(self, number, state="OPEN", repo=REPO):
        """GitHub will close this issue when the pull request merges."""
        self.closing.append(
            {"number": number, "state": state, "repository": {"nameWithOwner": repo}}
        )

    def get(self, path):
        number = int(path.split("/")[1])
        assert path.startswith(f"issues/{number}/events?"), path
        return self.events.get(number, [])

    def graphql(self, query, variables):
        assert variables == {"owner": OWNER, "name": REPO.split("/")[1], "number": PR}
        return {"repository": {"pullRequest": {"closingIssuesReferences": {"nodes": self.closing}}}}


@pytest.fixture()
def github(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(gate, "github_get", fake.get)
    monkeypatch.setattr(gate, "github_graphql", fake.graphql)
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
    start = {
        "backend/calc.py": BUGGY,
        "tests/test_calc.py": PASSES_ANYWAY,
        "scripts/check_pipeline.py": "# the gate\n",
        "specs/000-template.md": "# NNN: Feature name\n",
    }
    _commit(path, start, "Start")
    _git("checkout", "-q", "-b", "fix")
    return path


def _run_gate(monkeypatch, capsys, body=""):
    monkeypatch.setenv("PR_NUMBER", str(PR))
    monkeypatch.setenv("PR_BODY", body)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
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


def test_the_gate_fails_when_github_cannot_be_asked(repo, monkeypatch, capsys):
    def unreachable(path):
        raise gate.GateError("no answer")

    monkeypatch.setattr(gate, "github_get", unreachable)

    code, out = _run_gate(monkeypatch, capsys)

    assert code == 1
    assert "could not decide" in out


# --- A small fix approved on its issue --------------------------------------


@pytest.fixture()
def approved_issue(github):
    github.link(31)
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


def test_fix_whose_test_only_errors_without_it_is_rejected(
    repo, github, approved_issue, monkeypatch, capsys
):
    # A test that can't even start fails for every version of the code, so it shows nothing.
    _commit(repo, {"backend/calc.py": FIXED, "tests/test_sum.py": ONLY_ERRORS}, "Fix add")

    code, out = _run_gate(monkeypatch, capsys, body="Closes #31")

    assert code == 1
    assert "errored without it" in out


def test_fix_may_bring_the_fixtures_its_test_needs(
    repo, github, approved_issue, monkeypatch, capsys
):
    files = {
        "backend/calc.py": FIXED,
        "tests/conftest.py": "import pytest\n\n\n@pytest.fixture()\ndef pair():\n    return 2, 3\n",
        "tests/test_sum.py": "from backend.calc import add\n\n\n"
        "def test_sum(pair):\n    assert add(*pair) == 5\n",
    }
    _commit(repo, files, "Fix add")

    code, out = _run_gate(monkeypatch, capsys, body="Closes #31")

    assert code == 0, out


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


def test_fix_approved_on_its_issue_cannot_move_the_gate_away(
    repo, github, approved_issue, monkeypatch, capsys
):
    _git("mv", "scripts/check_pipeline.py", "scripts/old_gate.py")
    _commit(repo, {}, "Tidy scripts")

    code, out = _run_gate(monkeypatch, capsys, body="Closes #31")

    assert code == 1
    assert "scripts/check_pipeline.py" in out


@pytest.mark.parametrize(
    "problem",
    ["label from an agent", "issue closed", "issue in another repository", "only looks linked"],
)
def test_only_an_open_issue_github_will_close_with_the_owners_label_approves_a_fix(
    repo, github, monkeypatch, capsys, problem
):
    if problem == "issue closed":
        github.link(31, state="CLOSED")
    elif problem == "issue in another repository":
        github.link(31, repo="someone/else")
    elif problem != "only looks linked":
        github.link(31)
    github.label(31, "no-spec", BOT if problem == "label from an agent" else OWNER)
    _commit(repo, {"backend/calc.py": FIXED, "tests/test_sum.py": CATCHES_BUG}, "Fix add")

    # The description's words don't decide; GitHub's list of issues it will close does.
    code, out = _run_gate(monkeypatch, capsys, body="Closes #31\n<!-- Closes #31 -->")

    # Without the approval it is judged as a feature, which it is not.
    assert code == 1
    assert "A feature pull request adds or changes exactly one spec" in out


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

SPEC = "specs/001-sum.md"
SPEC_BODY = f"Spec: {SPEC}\n\nCloses #20"
SPEC_TEXT = (
    "# 001: Sum\n\n## Acceptance criteria\n\n"
    "1. **Given** 2 and 3, **when** they are added, **then** the result is 5.\n\n"
    "## Risks for the reviewer\n\n1. Signs.\n2. Zero.\n"
)


def _spec(repo, text=SPEC_TEXT):
    _commit(repo, {SPEC: text}, "Add spec", role="planner")


def _tests(repo, content=CATCHES_BUG):
    _commit(repo, {"tests/acceptance/test_001_sum.py": content}, "Add tests", role="test-author")


def _build(repo, content=FIXED):
    _commit(repo, {"backend/calc.py": content}, "Fix add", role="implementer")


def _review(repo):
    _commit(repo, {}, "Review: no new tests", role="reviewer")


def _verify(repo, report=CLEAN_REPORT, screenshots=None):
    files = {"specs/001-sum.verification.md": report, **(screenshots or {})}
    _commit(repo, files, "Verify", role="verifier")


def _build_feature(repo, report=CLEAN_REPORT):
    _spec(repo)
    _tests(repo)
    _build(repo)
    _review(repo)
    _verify(repo, report)


@pytest.fixture()
def approved_spec(github):
    github.label(PR, "spec-approved", OWNER)


def test_finished_feature_with_the_owners_spec_approval_passes(
    repo, github, approved_spec, monkeypatch, capsys
):
    _build_feature(repo)

    # Other specs and issue numbers in the prose are only prose.
    body = SPEC_BODY + "\n\nFollows specs/000-template.md. Fixes #99999 along the way."
    code, out = _run_gate(monkeypatch, capsys, body=body)

    assert code == 0, out


def test_finished_feature_with_an_agents_spec_approval_fails(repo, github, monkeypatch, capsys):
    _build_feature(repo)
    github.label(PR, "spec-approved", BOT)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert f"The 'spec-approved' label was added by {BOT}" in out
    assert f"added by {OWNER} after reading the spec" in out


def test_bringing_the_branch_up_to_date_with_main_is_allowed(
    repo, github, approved_spec, monkeypatch, capsys
):
    _spec(repo)
    _tests(repo)
    _build(repo)
    _merge_main(repo, {"README.md": "Notes\n"})
    _review(repo)
    _verify(repo, screenshots={"specs/001-sum.verification/home page.png": "image\n"})

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 0, out


def test_merge_that_settles_a_conflict_is_checked_like_a_commit_of_its_role(
    repo, github, approved_spec, monkeypatch, capsys
):
    _spec(repo)
    _tests(repo)
    _build(repo)
    # main rewrote the same lines, so the merge needs a hand: that is code, written
    # by an implementer, and review and verification come after it.
    on_main = {"backend/calc.py": "def add(a, b):\n    return b - a\n"}
    _merge_main(repo, on_main, edits={"backend/calc.py": FIXED}, role="implementer")
    _review(repo)
    _verify(repo)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 0, out


@pytest.mark.parametrize(
    "path, content, role, complaint",
    [
        # No role: edits inside a merge would escape every stage's rules.
        ("backend/calc.py", "def add(a, b):\n    return 0\n", None, "needs a 'Pipeline-Role:'"),
        # A role, but not its files.
        (
            "tests/acceptance/test_001_sum.py",
            "def test_sum():\n    assert True\n",
            "implementer",
            "(implementer) may touch only",
        ),
        (SPEC, "# 001: Something else\n", "implementer", "(implementer) may touch only"),
        # Its role and its files, but after review and verification were done.
        ("backend/calc.py", "def add(a, b):\n    return 0\n", "implementer", "stage 5 again"),
    ],
)
def test_merge_that_also_edits_files_answers_for_them(
    repo, github, approved_spec, monkeypatch, capsys, path, content, role, complaint
):
    _build_feature(repo)
    _merge_main(repo, {"README.md": "Notes\n"}, edits={path: content}, role=role)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert complaint in out


def test_acceptance_tests_added_while_settling_a_conflict_are_still_run(
    repo, github, approved_spec, monkeypatch, capsys
):
    _spec(repo)
    tests = {"tests/acceptance/test_001_sum.py": CATCHES_BUG}
    _merge_main(repo, {"README.md": "Notes\n"}, edits=tests, role="test-author")
    _build(repo)
    _review(repo)
    _verify(repo)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 0, out


def test_two_halves_reviewed_and_verified_apart_have_not_been_checked_together(
    repo, github, approved_spec, monkeypatch, capsys
):
    _spec(repo)
    _tests(repo)
    fork = _head()
    _build(repo)
    _review(repo)
    _verify(repo)
    # A second line of work from the same point, with its own review and its own
    # report in the same words, then a plain merge of the two.
    _git("checkout", "-q", "-b", "side", fork)
    _commit(repo, {"backend/extra.py": "x = 1\n"}, "More code", role="implementer")
    _review(repo)
    _verify(repo)
    _git("checkout", "-q", "fix")
    _git("merge", "-q", "--no-ff", "--no-edit", "side")

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert "stage 5 again" in out
    assert "stage 6 again" in out


@pytest.mark.parametrize(
    "role, files, complaint",
    [
        ("implementer", {"backend/extra.py": "x = 1\n"}, "stage 5 again"),
        ("planner", {SPEC: "# 001: Something else\n"}, "changes the spec after the acceptance"),
    ],
)
def test_work_on_a_side_branch_merged_in_late_is_not_mistaken_for_early_work(
    repo, github, approved_spec, monkeypatch, capsys, role, files, complaint
):
    _spec(repo)
    _tests(repo)
    fork = _head()
    _build(repo)
    _review(repo)
    _verify(repo)
    # The late commit sits on a branch that starts before review; the finished
    # feature is merged into it, so in the history it looks like the older line.
    _git("checkout", "-q", "-b", "side", fork)
    _commit(repo, files, "Late work", role=role)
    _git("merge", "-q", "--no-ff", "--no-edit", "fix")
    _git("checkout", "-q", "-B", "fix")

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert complaint in out


def test_description_cannot_point_the_gate_at_a_spec_already_on_main(
    repo, github, approved_spec, monkeypatch, capsys
):
    _git("checkout", "-q", "main")
    old = {"specs/000-old.md": "# 000: Old\n", "specs/000-old.verification.md": CLEAN_REPORT}
    _commit(repo, old, "An earlier feature, verified")
    _git("checkout", "-q", "fix")
    _git("merge", "-q", "main")
    _build_feature(repo, report="- FAIL: 1\n\n1. **FAIL**: 2 + 3 gave -1\n")

    code, out = _run_gate(monkeypatch, capsys, body="Spec: specs/000-old.md")

    assert code == 1
    assert f"PR description must name its spec: 'Spec: {SPEC}'" in out
    assert "specs/001-sum.verification.md records a FAIL" in out


def test_feature_must_write_exactly_one_spec(repo, github, approved_spec, monkeypatch, capsys):
    _build_feature(repo)
    _commit(repo, {"specs/002-other.md": "# 002: Other\n"}, "Add another spec", role="planner")

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert "exactly one spec" in out


def test_spec_must_number_its_acceptance_criteria(repo, github, approved_spec, monkeypatch, capsys):
    _spec(repo, text="# 001: Sum\n\n## Acceptance criteria\n\n- Adding 2 and 3 gives 5.\n")
    _tests(repo)
    _build(repo)
    _review(repo)
    _verify(repo)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert "lists no numbered acceptance criteria" in out


def test_criteria_are_counted_across_subsections_and_nothing_else_is():
    spec = (
        "# 014: Home\n\n## Goal\n\n1. Not a criterion.\n\n"
        "## Acceptance criteria\n\nIntro.\n\n### API\n\n"
        "1. **Given** a.\n   continued\n2. **Given** b.\n\n### Page\n\n3. **Then** c.\n\n"
        "### Test setup\n\n1. Seed the data.\n2. Sign in.\n   4. An indented step.\n\n"
        "## Risks for the reviewer\n\n4. Not a criterion either.\n"
    )

    assert gate.criteria_count(spec) == 3
    assert gate.criteria_count("# 001\n\n## Goal\n\n1. One.\n") == 0


def test_the_template_is_not_a_features_spec(repo, github, approved_spec, monkeypatch, capsys):
    template = {"specs/000-template.md": "# NNN: Feature name, reworded\n"}
    _commit(repo, template, "Edit the template", role="planner")

    code, out = _run_gate(monkeypatch, capsys, body="Spec: specs/000-template.md")

    assert code == 1
    assert "this one changes none" in out
    assert "(planner) may touch only its spec" in out


def test_deleting_a_spec_is_not_writing_one(repo, github, approved_spec, monkeypatch, capsys):
    _git("checkout", "-q", "main")
    _commit(repo, {"specs/002-old.md": "# 002: Old\n"}, "An earlier feature")
    _git("checkout", "-q", "fix")
    _git("merge", "-q", "main")
    (repo / "specs/002-old.md").unlink()
    _commit(repo, {}, "Remove the old spec", role="planner")

    code, out = _run_gate(monkeypatch, capsys, body="Spec: specs/002-old.md")

    assert code == 1
    assert "specs/002-old.md is deleted by this pull request" in out


@pytest.mark.parametrize("on_main", ["no report anywhere", "an old clean report on main"])
def test_verification_report_must_be_written_in_this_pull_request(
    repo, github, approved_spec, monkeypatch, capsys, on_main
):
    if on_main == "an old clean report on main":
        # The spec is being revised: its report from last time says nothing about this code.
        _git("checkout", "-q", "main")
        earlier = {
            SPEC: "# 001: Sum, first version\n",
            "specs/001-sum.verification.md": CLEAN_REPORT,
        }
        _commit(repo, earlier, "The feature as first shipped")
        _git("checkout", "-q", "fix")
        _git("merge", "-q", "main")
    _spec(repo)
    _tests(repo)
    _build(repo)
    _review(repo)
    _commit(repo, {}, "Verify, with no report", role="verifier")

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert "specs/001-sum.verification.md is not in this pull request" in out


def test_code_changed_after_review_and_verification_sends_both_stages_again(
    repo, github, approved_spec, monkeypatch, capsys
):
    _build_feature(repo)
    _build(repo, content=FIXED + "\n\ndef subtract(a, b):\n    return a - b\n")

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert "stage 5 again" in out
    assert "stage 6 again" in out


def test_verifier_commit_that_writes_no_report_does_not_cover_later_code(
    repo, github, approved_spec, monkeypatch, capsys
):
    _build_feature(repo)
    _build(repo, content=FIXED + "\n\ndef subtract(a, b):\n    return a - b\n")
    _review(repo)
    _commit(repo, {}, "Verify again, writing nothing", role="verifier")

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert "stage 6 again" in out
    assert "stage 5 again" not in out


def test_acceptance_tests_that_only_error_do_not_count_as_failing_first(
    repo, github, approved_spec, monkeypatch, capsys
):
    _spec(repo)
    _tests(repo, content=ONLY_ERRORS)
    _build(repo)
    _review(repo)
    _verify(repo)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert "errored" in out


@pytest.mark.parametrize(
    "report, complaint",
    [
        ("- PASS: 0\n- FAIL: 1\n\n1. **FAIL**: 2 + 3 gave -1\n", "records a FAIL for criterion 1"),
        ("Summary: 10 FAIL, 15 PASS\n", "marks no criterion"),
    ],
)
def test_feature_whose_verification_does_not_clear_it_cannot_merge(
    repo, github, approved_spec, monkeypatch, capsys, report, complaint
):
    _build_feature(repo, report=report)

    code, out = _run_gate(monkeypatch, capsys, body=SPEC_BODY)

    assert code == 1
    assert f"specs/001-sum.verification.md {complaint}" in out


# Words a clean report may well contain. None of them is a verdict on a criterion.
PROSE = (
    "- **PASS:** 3\n- **FAIL:** 0 (0%)\n- Not checked: 0\n\n"
    "Summary: 3 PASS, 0 FAIL\n\n| # | Criterion | Pass | Fail |\n|---|---|---|---|\n\n"
    "The **Failed** badge is hidden and the fail-safe default holds.\n\n"
)


@pytest.mark.parametrize(
    "report, problem",
    [
        (PROSE + "1. **PASS**: ok\n2) PASS, 0 accounts returned\n3. **PASS** (FAIL: 0)\n", None),
        (
            "1. **PASS** \u2014 Failed: a wrong PIN returns 401\n2. PASS\n3. PASS\n4. PASS extra\n",
            None,
        ),
        (
            PROSE + "1. **PASS**: ok\n2. **FAIL**: 0 accounts returned\n3. PASS\n",
            "FAIL for criterion 2",
        ),
        ("1. **FAIL** (0/5 passed)\n2. PASS\n3. PASS\n", "FAIL for criterion 1"),
        # A failure written any other way leaves its criterion unmarked, which blocks too,
        # wherever it is in the list.
        ("1. **PASS**: ok\n2. Failed: got 500\n3. **PASS**: ok\n", "for criterion 2"),
        ("1. **PASS**: ok\n3. **PASS**: ok\n| 2 | Check | FAIL | 0 |\n", "for criterion 2"),
        ("1. **PASS**: ok\n2. **PASS**: ok\n3. **Not checked**: it crashed\n", "for criterion 3"),
        ("0. **PASS**: ok\n1. **Failed**: no\n2. PASS\n3. PASS\n", "for criterion 1"),
        # An indented step under another criterion is not that criterion's verdict.
        ("1. **PASS**: ok\n   2. PASS for a sub-step\n2. **Failed**\n3. PASS\n", "for criterion 2"),
        (PROSE + "All good.\n", "marks no criterion"),
    ],
)
def test_a_report_clears_a_feature_only_when_every_criterion_is_marked_pass(report, problem):
    found = gate.verification_problem(report, criteria=3)

    assert (found is None) if problem is None else (problem in found), found


def test_failed_count_reads_pytests_summary_even_when_output_follows_it():
    output = "F.\nFAILED tests/test_sum.py::test_sum\n1 failed, 1 passed in 0.03s\nbye\n"

    assert gate.failed_count(output) == 1
    assert gate.failed_count("1 error in 0.01s\n") == 0
