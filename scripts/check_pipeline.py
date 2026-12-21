"""Pipeline gates for a pull request (see AGENTS.md, "Development pipeline").

Run by .github/workflows/pipeline.yml on every pull request into main, from the
copy of this file on main, so a pull request cannot weaken the gate that judges it:

    python scripts/check_pipeline.py --base <base sha> --head <head sha>

It reads the pull request from the environment: PR_NUMBER, PR_BODY,
GITHUB_REPOSITORY, GITHUB_REPOSITORY_OWNER, and GITHUB_TOKEN. To run it by hand:

    PR_NUMBER=33 PR_BODY="$(gh pr view 33 --json body --jq .body)" \\
    GITHUB_REPOSITORY=shakahinds/hinds-finance-dashboard \\
    GITHUB_REPOSITORY_OWNER=shakahinds GITHUB_TOKEN="$(gh auth token)" \\
    python scripts/check_pipeline.py --base origin/main --head HEAD

A label counts only when the repository owner added it. The gate asks GitHub
who added each label; agents can add labels, and theirs are ignored.

There are three ways through:

A. The pull request has the owner's `no-spec` label: every gate is skipped.
   This is the only way to change .github/ or this script.

B. GitHub will close, when the pull request merges, an open issue that has the
   owner's `no-spec` label: a small fix the owner approved at intake. The spec
   and stage gates are skipped, but the fix may not touch the gate, specs/, or
   tests/acceptance/, and if it changes backend/ it must change a test under
   tests/ that FAILS on the code it branched from.

C. Otherwise, the full pipeline:

1. The pull request adds or changes exactly one spec, specs/NNN-name.md (not
   the template), and its description names it.
2. The PR has the owner's `spec-approved` label.
3. Every commit names its stage in a `Pipeline-Role:` trailer and touches
   only the files that role owns (ROLE_RULES below). A merge commit that is
   exactly git's own merge of its parents needs no role; one that settles a
   conflict or edits anything is checked like any other commit, on those files.
4. Exactly one commit touches tests/acceptance/, and those tests FAIL at that
   commit (pytest exit code 1 with at least one failed test).
5. The spec doesn't change once the acceptance tests exist.
6. One reviewer commit, and one verifier commit that wrote the verification
   report, come after every implementer commit, so stages 5 and 6 have each
   seen all the code that merges, together. The report marks every criterion
   the spec lists on a line starting with its number and PASS or FAIL
   ("3. **PASS** ..."), and none is FAIL.

The gate catches mistakes and shortcuts. It runs the pull request's own tests,
so it must never hold a token that can write or any secret (see pipeline.yml).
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
OWNER_LABELS = ("no-spec", "spec-approved")
TEMPLATE = "specs/000-template.md"
# How a verification report marks a criterion: its number, then PASS or FAIL.
# Both start in the first column, so an indented sub-list is never mistaken for one.
VERDICT_RE = re.compile(r"^(\d+)[.)]\s+\**\s*(PASS|FAIL)\b", re.M)
# How a spec lists its acceptance criteria: numbered items under that heading.
CRITERIA_SECTION_RE = re.compile(
    r"^## Acceptance criteria[ \t]*$(.*?)(?=^## |\Z)", re.I | re.M | re.S
)
CRITERION_RE = re.compile(r"^(\d+)\.\s", re.M)
PYTEST_SUMMARY_RE = re.compile(r"\b\d+ (?:failed|passed|errors?|skipped)\b.* in [\d.]+s")
CLOSING_ISSUES_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      closingIssuesReferences(first: 50) {
        nodes { number state repository { nameWithOwner } }
      }
    }
  }
}
"""


class GateError(Exception):
    """The gate could not get what it needs to decide; the pull request does not pass."""


def _is_gate(path: str) -> bool:
    return path.startswith(GATE_PATHS[0]) or path == GATE_PATHS[1]


def is_spec(path: str) -> bool:
    """A feature's spec. The template every spec starts from is not one."""
    return bool(SPEC_RE.match(path)) and path != TEMPLATE


# Role -> (what it may touch, test for one path).
ROLE_RULES = {
    "planner": ("its spec, specs/NNN-name.md", is_spec),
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


def paths(command: str, *args: str) -> list:
    """File names from a git command that lists them, whatever characters they contain."""
    listing = subprocess.run(
        ["git", command, "-z", *args], check=True, capture_output=True, text=True
    ).stdout
    return [path for path in listing.split("\0") if path]


def changed_files(commit: str) -> list:
    return paths("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", commit)


def role_of(commit: str) -> str:
    return git("log", "-1", "--format=%(trailers:key=Pipeline-Role,valueonly)", commit).strip()


def parents_of(commit: str) -> list:
    return git("rev-list", "--parents", "-n", "1", commit).split()[1:]


def is_ancestor(older: str, newer: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer]).returncode == 0


def merge_edits(commit: str, parents: list) -> list:
    """Files where a merge commit differs from git's own merge of its two parents.

    Bringing a branch up to date makes a merge commit with nothing of its own.
    A merge that settles a conflict or edits files does carry changes; these are
    the files it changed, to be checked against its role like any commit's.
    """
    if len(parents) != 2:
        raise GateError(f"{commit[:7]} merges {len(parents)} branches at once; merge one.")
    merged = subprocess.run(
        ["git", "merge-tree", "--write-tree", *parents], capture_output=True, text=True
    )
    if merged.returncode not in (0, 1) or not merged.stdout.strip():
        raise GateError(f"git could not redo the merge {commit[:7]} (git 2.38 or later needed).")
    return paths("diff", "--name-only", "--no-renames", merged.stdout.split()[0], commit)


def repository() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo:
        raise GateError("GITHUB_REPOSITORY must be set to ask GitHub.")
    return repo


def _ask_github(url: str, payload: Optional[dict] = None):
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise GateError("GITHUB_TOKEN must be set to ask GitHub.")
    request = urllib.request.Request(
        url,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, ValueError) as error:
        raise GateError(f"GitHub did not answer for {url}: {error}")


def github_get(path: str):
    """GET https://api.github.com/repos/<this repo>/<path> as parsed JSON."""
    return _ask_github(f"https://api.github.com/repos/{repository()}/{path}")


def github_graphql(query: str, variables: dict) -> dict:
    answer = _ask_github("https://api.github.com/graphql", {"query": query, "variables": variables})
    if answer.get("errors") or not answer.get("data"):
        raise GateError(f"GitHub's GraphQL API returned an error: {answer.get('errors')}")
    return answer["data"]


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


def closing_issues(pr_number: int) -> list:
    """Open issues in this repository that GitHub will close when the pull request merges.

    GitHub's own list is used, not a reading of the description: text in a code
    span or a comment looks like a link and closes nothing, so an issue's
    approval could be claimed again and again.
    """
    owner, _, name = repository().partition("/")
    data = github_graphql(CLOSING_ISSUES_QUERY, {"owner": owner, "name": name, "number": pr_number})
    pull = (data.get("repository") or {}).get("pullRequest")
    if pull is None:
        raise GateError(f"GitHub has no pull request #{pr_number} in {repository()}.")
    return [
        node["number"]
        for node in pull["closingIssuesReferences"]["nodes"]
        if node["state"] == "OPEN"
        and node["repository"]["nameWithOwner"].lower() == repository().lower()
    ]


def issue_approved_at_intake(pr_number: int, owner: str) -> Optional[int]:
    """The open issue this pull request closes that has the owner's `no-spec`, if any."""
    for number in closing_issues(pr_number):
        if "no-spec" in owner_labels(issue_events(number), owner):
            return number
    return None


def criteria_count(spec: str) -> int:
    """How many acceptance criteria a spec lists: its items numbered 1, 2, 3, ... in a row."""
    section = CRITERIA_SECTION_RE.search(spec)
    listed = section.group(1) if section else ""
    numbers = {int(number) for number in CRITERION_RE.findall(listed)}
    count = 0
    while count + 1 in numbers:
        count += 1
    return count


def verification_problem(report: str, criteria: int) -> Optional[str]:
    """Why a verification report doesn't clear the feature to merge; None if it does.

    Only lines that start with a criterion's number and PASS or FAIL are read, so
    totals, tables, and prose can use those words freely. Each of the spec's
    criteria needs such a line: a failure written some other way leaves its
    criterion unmarked, which blocks the merge instead of slipping through.
    """
    verdicts = [(int(number), mark) for number, mark in VERDICT_RE.findall(report)]
    if not verdicts:
        return (
            "marks no criterion: start each criterion's line with its number and PASS or "
            "FAIL, as in '3. **PASS** ...'"
        )
    failed = sorted({number for number, mark in verdicts if mark == "FAIL"})
    if failed:
        numbers = ", ".join(str(number) for number in failed)
        return f"records a FAIL for criterion {numbers}; the implementer fixes it first"
    marked = {number for number, _ in verdicts}
    missing = sorted(set(range(1, criteria + 1)) - marked)
    if missing:
        numbers = ", ".join(str(number) for number in missing)
        return (
            f"has no PASS or FAIL at the start of a line for criterion {numbers} "
            f"(the spec lists {criteria})"
        )
    return None


def failed_count(output: str) -> int:
    """How many tests pytest's summary line says failed (errors don't count)."""
    for line in reversed(output.strip().splitlines()):
        if PYTEST_SUMMARY_RE.search(line):
            match = re.search(r"\b(\d+) failed\b", line)
            return int(match.group(1)) if match else 0
    return 0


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
        pr_number = int(os.environ["PR_NUMBER"])
        adders = label_adders(issue_events(pr_number))
        labels = {name for name, actor in adders.items() if actor.lower() == owner.lower()}
        if "no-spec" in labels:
            print(f"no-spec label from {owner}: pipeline gates skipped.")
            return 0
        errors = [
            f"The '{name}' label was added by {adders[name] or 'an unknown account'}; "
            f"it counts only when {owner} adds it."
            for name in OWNER_LABELS
            if name in adders and name not in labels
        ]
        intake_issue = issue_approved_at_intake(pr_number, owner)
        if intake_issue is not None:
            print(f"Issue #{intake_issue} has {owner}'s no-spec label: checking a small fix.")
            errors.extend(check_small_fix(args.base, args.head))
        else:
            errors.extend(check_feature(args.base, args.head, body, labels, owner))
    except GateError as error:
        print(f"FAIL: The gate could not decide, so the pull request does not pass. {error}")
        return 1

    for error in errors:
        print(f"FAIL: {error}")
    if not errors:
        print("Pipeline gates passed.")
    return 1 if errors else 0


def check_feature(base: str, head: str, body: str, labels: set, owner: str) -> list:
    """The full pipeline (way C in the module docstring)."""
    errors = []
    # Three-dot: changes on this branch since it left main, merges included.
    changed = paths("diff", "--name-only", "--no-renames", f"{base}...{head}")

    # The spec is the one this pull request writes, never one the description points
    # to: a spec already on main would bring its own old, clean verification report.
    specs = [path for path in changed if is_spec(path)]
    spec = specs[0] if len(specs) == 1 else None
    criteria = 0  # how many acceptance criteria the spec lists
    if spec is None:
        errors.append(
            "A feature pull request adds or changes exactly one spec, specs/NNN-name.md; "
            f"this one changes {', '.join(specs) or 'none'}."
        )
    elif subprocess.run(["git", "cat-file", "-e", f"{head}:{spec}"]).returncode != 0:
        errors.append(f"The spec {spec} is deleted by this pull request; a feature writes one.")
    else:
        if spec not in body:
            errors.append(f"PR description must name its spec: 'Spec: {spec}'.")
        criteria = criteria_count(git("show", f"{head}:{spec}"))
        if criteria == 0:
            errors.append(
                f"{spec} lists no numbered acceptance criteria under '## Acceptance "
                "criteria'; number them 1, 2, 3, as the template does."
            )
    if "spec-approved" not in labels:
        errors.append(
            f"PR needs the 'spec-approved' label, added by {owner} after reading the spec."
        )

    gate_changes = [path for path in changed if _is_gate(path)]
    if gate_changes:
        errors.append(
            "Only the owner changes the gate, in a pull request with the owner's no-spec "
            "label: " + ", ".join(gate_changes)
        )

    # Every commit that changes files, oldest first, with its role and those files.
    roles = {}
    touched = {}
    for commit in git("rev-list", "--reverse", "--topo-order", f"{base}..{head}").split():
        parents = parents_of(commit)
        if len(parents) > 1:
            files = merge_edits(commit, parents)
            if not files:
                continue  # git's own merge: it brings nothing of its own
            name = f"Merge {commit[:7]}, which settles a conflict or edits files,"
        else:
            files = changed_files(commit)
            name = commit[:7]
        role = role_of(commit)
        roles[commit] = role
        touched[commit] = files
        if role not in ROLE_RULES:
            errors.append(
                f"{name} needs a 'Pipeline-Role:' trailer naming one of "
                f"{', '.join(ROLE_RULES)}; found {role or 'none'!r}."
            )
            continue
        owns, allowed = ROLE_RULES[role]
        outside = [path for path in files if not allowed(path)]
        if outside:
            errors.append(f"{commit[:7]} ({role}) may touch only {owns}: " + ", ".join(outside))

    test_commits = [c for c in roles if any(p.startswith(ACCEPTANCE_DIR) for p in touched[c])]
    if len(test_commits) != 1:
        errors.append(
            f"Exactly one commit may touch {ACCEPTANCE_DIR} (the test author's); "
            f"found {len(test_commits)}. Put reviewer tests elsewhere under tests/."
        )
    else:
        # Asked of the history itself, not of the order commits are listed in:
        # a commit on a side branch can be listed early and still arrive late.
        for commit in roles:
            edited = [p for p in touched[commit] if is_spec(p)]
            if edited and not is_ancestor(commit, test_commits[0]):
                errors.append(
                    f"{commit[:7]} changes the spec after the acceptance tests were written: "
                    + ", ".join(edited)
                )
        errors.extend(check_tests_fail_first(test_commits[0], touched[test_commits[0]]))

    # Review and verification must have seen all the code that merges: every
    # implementer commit needs a reviewer commit after it, and a verifier commit
    # after it that wrote the report. An empty verifier commit proves nothing.
    report = spec[: -len(".md")] + ".verification.md" if spec else None
    builds = [commit for commit, role in roles.items() if role == "implementer"]
    reviews = [commit for commit, role in roles.items() if role == "reviewer"]
    verifiers = [commit for commit, role in roles.items() if role == "verifier"]
    verifications = [commit for commit in verifiers if report in touched[commit]]
    if not reviews:
        errors.append("No reviewer commit yet: stage 5.")
    if not verifiers:
        errors.append("No verifier commit yet: stage 6.")
    elif report and not verifications:
        errors.append(f"The verifier's report {report} is not in this pull request.")
    for stage, role, done in ((5, "reviewer", reviews), (6, "verifier", verifications)):
        if not done or not builds:
            continue
        # One commit of that stage must come after all the code: two halves checked
        # apart and then merged have not been checked together.
        seen_most = max(done, key=lambda commit: sum(is_ancestor(b, commit) for b in builds))
        unseen = [b[:7] for b in builds if not is_ancestor(b, seen_most)]
        if unseen:
            errors.append(
                f"No {role} commit follows all the code changes; {', '.join(unseen)} came "
                f"after or apart from it: stage {stage} again."
            )

    if verifications:
        written = subprocess.run(
            ["git", "show", f"{head}:{report}"], capture_output=True, text=True
        )
        if written.returncode != 0:
            errors.append(f"The verifier's report {report} is not in this pull request.")
        else:
            problem = verification_problem(written.stdout, criteria) if criteria else None
            if problem:
                errors.append(f"{report} {problem}.")
    return errors


def run_pytest(tests: list, tree: str) -> subprocess.CompletedProcess:
    """Run a pull request's tests. They are the PR's code, not main's.

    The token is left out of their environment as a courtesy, not a wall: code in
    the same job can find it. What protects the repository is that the workflow
    gives the job a read-only token and no secrets.
    """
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
    # --no-renames: a moved file counts as changed at both its old and new place.
    changed = paths("diff", "--name-only", "--no-renames", f"{base}...{head}")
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
    """The tests this fix adds or changes must fail on the code the branch started from.

    This shows a failing test exists, not that it covers the fix; the owner's
    reading of the diff is what judges that.
    """
    listing = ("--name-only", "--no-renames", "--diff-filter=AM")
    changed = paths("diff", *listing, f"{base}...{head}", "--", "tests/")
    support = [path for path in changed if not path.startswith(ACCEPTANCE_DIR)]
    tests = [path for path in support if TEST_FILE_RE.search(path)]
    if not tests:
        return [
            "A fix that changes backend/ needs a regression test: add or change a test_*.py "
            f"under tests/ (outside {ACCEPTANCE_DIR}) that fails without the fix."
        ]
    fork = git("merge-base", base, head)
    with tempfile.TemporaryDirectory() as tree:
        git("worktree", "add", "--detach", tree, fork)
        try:
            # Everything the fix changed under tests/, so new fixtures and helpers are there.
            for path in support:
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
    if result.returncode == 0:
        return [
            "The fix's tests already pass without it (" + ", ".join(tests) + "); "
            "a regression test must fail on the code the branch started from."
        ]
    if result.returncode != 1 or failed_count(result.stdout) == 0:
        return [
            f"The fix's tests errored without it (pytest exit {result.returncode}) instead of "
            "failing; test through the HTTP API so they fail on assertions."
        ]
    return []


def check_tests_fail_first(commit: str, files: list) -> list:
    """Run the acceptance tests `commit` added, out of the `files` it changed, on its code."""
    tests = [
        path
        for path in files
        if path.startswith(ACCEPTANCE_DIR)
        and TEST_FILE_RE.search(path)
        and subprocess.run(["git", "cat-file", "-e", f"{commit}:{path}"]).returncode == 0
    ]
    if not tests:
        return [f"Commit {commit[:7]} adds no test_*.py files under {ACCEPTANCE_DIR}."]
    with tempfile.TemporaryDirectory() as tree:
        git("worktree", "add", "--detach", tree, commit)
        try:
            result = run_pytest(tests, tree)
        finally:
            git("worktree", "remove", "--force", tree)
    print(result.stdout[-2000:])
    if result.returncode == 0:
        return [f"Acceptance tests already pass at {commit[:7]}; they must fail before the build."]
    if result.returncode != 1 or failed_count(result.stdout) == 0:
        return [
            f"Acceptance tests at {commit[:7]} errored (pytest exit {result.returncode}) "
            "instead of failing; test through the HTTP API so they fail on assertions."
        ]
    return []


if __name__ == "__main__":
    sys.exit(main())
