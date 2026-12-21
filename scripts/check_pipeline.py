"""Pipeline gates for a pull request (see AGENTS.md, "Development pipeline").

Run by .github/workflows/pipeline.yml on every pull request, from the copy of
this file on main, so a pull request cannot weaken the gate that judges it:

    python scripts/check_pipeline.py --base <base sha> --head <head sha>

It reads the pull request from the environment: PR_NUMBER, PR_BODY,
GITHUB_REPOSITORY, GITHUB_REPOSITORY_OWNER, and GITHUB_TOKEN. To run it by hand:

    PR_NUMBER=33 PR_BODY="$(gh pr view 33 --json body --jq .body)" \
    GITHUB_REPOSITORY=shakahinds/hinds-finance-dashboard \
    GITHUB_REPOSITORY_OWNER=shakahinds GITHUB_TOKEN="$(gh auth token)" \
    python scripts/check_pipeline.py --base origin/main --head HEAD

A label counts only when the repository owner added it. The gate asks GitHub
who added each label; agents can add labels, and theirs are ignored.

There are three ways through:

A. The pull request has the owner's `no-spec` label: every gate is skipped.
   This is the only way to change .github/ or this script.

B. The pull request closes (`Closes #N`) an open issue that has the owner's
   `no-spec` label, a small fix the owner approved at intake. The spec and
   stage gates are skipped, but the fix may not touch the gate, specs/, or
   tests/acceptance/, and if it changes backend/ it must change a test under
   tests/ that FAILS on the code it branched from.

C. Otherwise, the full pipeline:

1. The description names a spec, specs/NNN-name.md, that exists.
2. The PR has the owner's `spec-approved` label.
3. Every commit names its stage in a `Pipeline-Role:` trailer and touches
   only the files that role owns (ROLE_RULES below).
4. Exactly one commit touches tests/acceptance/, and those tests FAIL at that
   commit (pytest exit code 1, not a collection error).
5. The spec doesn't change once the acceptance tests exist.
6. A reviewer commit and a verifier commit exist, and the verification file
   records no FAIL, so the PR can't merge before stages 5 and 6.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from typing import Optional

ACCEPTANCE_DIR = "tests/acceptance/"
GATE_PATHS = (".github/", "scripts/check_pipeline.py")
SPEC_RE = re.compile(r"^specs/\d{3}-[\w-]+\.md$")
VERIFICATION_RE = re.compile(r"^specs/\d{3}-[\w-]+\.verification(\.md$|/)")
TEST_FILE_RE = re.compile(r"(^|/)test_[^/]*\.py$")
# The words GitHub itself reads to close an issue when a pull request merges.
CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+#(\d+)\b", re.I)
OWNER_LABELS = ("no-spec", "spec-approved")
# A report's totals line, "FAIL: 0" or "0 FAIL", is not a failed criterion.
ZERO_FAILS_RE = re.compile(r"\bFAIL\W{0,6}0\b|\b0\W{0,6}FAIL\b")


class GateError(Exception):
    """The gate could not get what it needs to decide; the pull request does not pass."""


def _is_gate(path: str) -> bool:
    return path.startswith(GATE_PATHS[0]) or path == GATE_PATHS[1]


# Role -> (what it may touch, test for one path).
ROLE_RULES = {
    "planner": ("its spec, specs/NNN-name.md", lambda p: bool(SPEC_RE.match(p))),
    "test-author": (ACCEPTANCE_DIR, lambda p: p.startswith(ACCEPTANCE_DIR)),
    "implementer": (
        f"anything but specs/, {ACCEPTANCE_DIR}, and the gate files",
        lambda p: not (p.startswith("specs/") or p.startswith(ACCEPTANCE_DIR) or _is_gate(p)),
    ),
    "reviewer": (
        f"tests/ outside {ACCEPTANCE_DIR}",
        lambda p: p.startswith("tests/") and not p.startswith(ACCEPTANCE_DIR),
    ),
    "verifier": (
        "specs/NNN-name.verification.md and specs/NNN-name.verification/",
        lambda p: bool(VERIFICATION_RE.match(p)),
    ),
}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def changed_files(commit: str) -> list[str]:
    return git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", commit).split()


def role_of(commit: str) -> str:
    return git("log", "-1", "--format=%(trailers:key=Pipeline-Role,valueonly)", commit).strip()


def github_get(path: str):
    """GET https://api.github.com/repos/<this repo>/<path> as parsed JSON."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    if not repo or not token:
        raise GateError("GITHUB_REPOSITORY and GITHUB_TOKEN must be set to ask GitHub.")
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, ValueError) as error:
        raise GateError(f"GitHub did not answer for {path}: {error}")


def issue_events(number: int) -> list:
    """Every event on an issue or pull request, oldest first."""
    events: list = []
    page = 1
    while True:
        batch = github_get(f"issues/{number}/events?per_page=100&page={page}")
        events.extend(batch)
        if len(batch) < 100:
            return events
        page += 1


def label_adders(events: list) -> dict:
    """Who added each label that is on the issue or pull request now."""
    added_by: dict = {}
    for event in events:
        name = (event.get("label") or {}).get("name")
        if event.get("event") == "labeled":
            added_by[name] = (event.get("actor") or {}).get("login") or ""
        elif event.get("event") == "unlabeled":
            added_by.pop(name, None)
    return added_by


def owner_labels(events: list, owner: str) -> set:
    """The labels on the issue or pull request now that the owner added."""
    return {name for name, actor in label_adders(events).items() if actor.lower() == owner.lower()}


def records_a_fail(report: str) -> bool:
    """Whether a verification report marks anything FAIL, apart from a total of zero."""
    return bool(re.search(r"\bFAIL\b", ZERO_FAILS_RE.sub("", report)))


def linked_issues(body: str) -> list:
    """Issue numbers the description says the pull request closes."""
    return [int(number) for number in CLOSES_RE.findall(body)]


def issue_approved_at_intake(body: str, owner: str) -> Optional[int]:
    """The open issue this pull request closes that has the owner's `no-spec`, if any."""
    for number in linked_issues(body):
        issue = github_get(f"issues/{number}")
        if "pull_request" in issue or issue.get("state") != "open":
            continue
        if "no-spec" in owner_labels(issue_events(number), owner):
            return number
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args()

    body = os.environ.get("PR_BODY", "")
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
    try:
        if not owner or not os.environ.get("PR_NUMBER", "").isdigit():
            raise GateError("GITHUB_REPOSITORY_OWNER and PR_NUMBER must be set.")
        adders = label_adders(issue_events(int(os.environ["PR_NUMBER"])))
        labels = {name for name, actor in adders.items() if actor.lower() == owner.lower()}
        if "no-spec" in labels:
            print(f"no-spec label from {owner}: pipeline gates skipped.")
            return 0
        intake_issue = issue_approved_at_intake(body, owner)
    except GateError as error:
        print(f"FAIL: Can't tell who approved this pull request. {error}")
        return 1

    errors = [
        f"The '{name}' label was added by {adders[name] or 'an unknown account'}; "
        f"it counts only when {owner} adds it."
        for name in OWNER_LABELS
        if name in adders and name not in labels
    ]
    if intake_issue is not None:
        print(f"Issue #{intake_issue} has {owner}'s no-spec label: checking this as a small fix.")
        errors.extend(check_small_fix(args.base, args.head))
        return finish(errors)

    specs = re.findall(r"specs/\d{3}-[\w-]+\.md", body)
    if not specs:
        errors.append("PR description must name its spec, e.g. 'Spec: specs/001-rsu-markers.md'.")
    for spec in specs:
        if subprocess.run(["git", "cat-file", "-e", f"{args.head}:{spec}"]).returncode != 0:
            errors.append(f"{spec} does not exist on this branch.")
    if "spec-approved" not in labels:
        errors.append(
            f"PR needs the 'spec-approved' label, added by {owner} after reading the spec."
        )

    # Three-dot: changes on this branch since it left main, merges included.
    gate_changes = git("diff", "--name-only", f"{args.base}...{args.head}", "--", *GATE_PATHS)
    if gate_changes:
        errors.append(
            "Only the owner changes the gate, in a no-spec PR: " + ", ".join(gate_changes.split())
        )

    commits = git("rev-list", "--no-merges", "--reverse", f"{args.base}..{args.head}").split()
    roles = {}
    for commit in commits:
        role = role_of(commit)
        roles[commit] = role
        if role not in ROLE_RULES:
            errors.append(
                f"{commit[:7]} needs a 'Pipeline-Role:' trailer naming one of "
                f"{', '.join(ROLE_RULES)}; found {role or 'none'!r}."
            )
            continue
        owns, allowed = ROLE_RULES[role]
        outside = [path for path in changed_files(commit) if not allowed(path)]
        if outside:
            errors.append(f"{commit[:7]} ({role}) may touch only {owns}: " + ", ".join(outside))

    test_commits = [
        c for c in commits if any(p.startswith(ACCEPTANCE_DIR) for p in changed_files(c))
    ]
    if len(test_commits) != 1:
        errors.append(
            f"Exactly one commit may touch {ACCEPTANCE_DIR} (the test author's); "
            f"found {len(test_commits)}. Put reviewer tests elsewhere under tests/."
        )
    else:
        after_tests = commits[commits.index(test_commits[0]) + 1 :]
        for commit in after_tests:
            edited = [p for p in changed_files(commit) if SPEC_RE.match(p)]
            if edited:
                errors.append(
                    f"{commit[:7]} changes the spec after the acceptance tests were written: "
                    + ", ".join(edited)
                )
        errors.extend(check_tests_fail_first(test_commits[0]))

    for role in ("reviewer", "verifier"):
        if role not in roles.values():
            errors.append(f"No {role} commit yet: stage {'5' if role == 'reviewer' else '6'}.")
    for spec in specs:
        verification = spec[: -len(".md")] + ".verification.md"
        if "verifier" in roles.values():
            report = subprocess.run(
                ["git", "show", f"{args.head}:{verification}"], capture_output=True, text=True
            )
            if report.returncode != 0:
                errors.append(f"The verifier's report {verification} is missing.")
            elif records_a_fail(report.stdout):
                errors.append(f"{verification} records a FAIL; the implementer fixes it first.")

    return finish(errors)


def finish(errors: list) -> int:
    for error in errors:
        print(f"FAIL: {error}")
    if not errors:
        print("Pipeline gates passed.")
    return 1 if errors else 0


def run_pytest(tests: list, tree: str) -> subprocess.CompletedProcess:
    """Run a pull request's tests without the token: they are the PR's code, not main's."""
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests],
        cwd=tree,
        capture_output=True,
        text=True,
        env=env,
    )


def check_small_fix(base: str, head: str) -> list:
    """Gates for a fix the owner approved on its issue (way B in the module docstring)."""
    changed = git("diff", "--name-only", f"{base}...{head}").splitlines()
    errors = []
    reserved = [
        path
        for path in changed
        if _is_gate(path) or path.startswith("specs/") or path.startswith(ACCEPTANCE_DIR)
    ]
    if reserved:
        errors.append(
            f"A fix approved on its issue can't change the gate, specs/, or {ACCEPTANCE_DIR}; "
            "the owner adds no-spec to the pull request itself for that: " + ", ".join(reserved)
        )
    if any(path.startswith("backend/") for path in changed):
        errors.extend(check_regression_test(base, head))
    return errors


def check_regression_test(base: str, head: str) -> list:
    """The tests this fix adds or changes must fail on the code the branch started from."""
    changed = git(
        "diff", "--name-only", "--diff-filter=AM", f"{base}...{head}", "--", "tests/"
    ).splitlines()
    tests = [
        path
        for path in changed
        if TEST_FILE_RE.search(path) and not path.startswith(ACCEPTANCE_DIR)
    ]
    if not tests:
        return [
            "A fix that changes backend/ needs a regression test: add or change a test_*.py "
            f"under tests/ (outside {ACCEPTANCE_DIR}) that fails without the fix."
        ]
    fork = git("merge-base", base, head)
    with tempfile.TemporaryDirectory() as tree:
        git("worktree", "add", "--detach", tree, fork)
        try:
            for path in tests:
                content = subprocess.run(
                    ["git", "show", f"{head}:{path}"], check=True, capture_output=True
                ).stdout
                os.makedirs(os.path.dirname(os.path.join(tree, path)), exist_ok=True)
                with open(os.path.join(tree, path), "wb") as file:
                    file.write(content)
            result = run_pytest(tests, tree)
        finally:
            git("worktree", "remove", "--force", tree)
    print(result.stdout[-2000:])
    if result.returncode == 1:
        return []
    if result.returncode == 0:
        return [
            "The fix's tests already pass without it (" + ", ".join(tests) + "); "
            "a regression test must fail on the code the branch started from."
        ]
    return [
        f"The fix's tests errored without it (pytest exit {result.returncode}) instead of "
        "failing; test through the HTTP API so they fail on assertions."
    ]


def check_tests_fail_first(commit: str) -> list[str]:
    """Run the acceptance tests added in `commit` against that commit's code."""
    added = git(
        "diff-tree",
        "--no-commit-id",
        "--name-only",
        "-r",
        "--diff-filter=AM",
        commit,
        "--",
        ACCEPTANCE_DIR,
    ).split()
    tests = [path for path in added if TEST_FILE_RE.search(path)]
    if not tests:
        return [f"Commit {commit[:7]} adds no test_*.py files under {ACCEPTANCE_DIR}."]
    with tempfile.TemporaryDirectory() as tree:
        git("worktree", "add", "--detach", tree, commit)
        try:
            result = run_pytest(tests, tree)
        finally:
            git("worktree", "remove", "--force", tree)
    print(result.stdout[-2000:])
    if result.returncode == 1:
        return []
    if result.returncode == 0:
        return [f"Acceptance tests already pass at {commit[:7]}; they must fail before the build."]
    return [
        f"Acceptance tests at {commit[:7]} errored (pytest exit {result.returncode}) "
        "instead of failing; test through the HTTP API so they fail on assertions."
    ]


if __name__ == "__main__":
    sys.exit(main())
