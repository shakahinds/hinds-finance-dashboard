"""Pipeline gates for a pull request (see AGENTS.md, "Development pipeline").

Run by .github/workflows/pipeline.yml on every pull request, from the copy of
this file on main, so a pull request cannot weaken the gate that judges it:

    python scripts/check_pipeline.py --base <base sha> --head <head sha>

Reads the pull request's labels from PR_LABELS (comma-separated) and its
description from PR_BODY. Unless the PR has the owner's `no-spec` label:

1. The description names a spec, specs/NNN-name.md, that exists.
2. The PR has the `spec-approved` label (a human adds it).
3. Every commit names its stage in a `Pipeline-Role:` trailer and touches
   only the files that role owns (ROLE_RULES below). Nobody but the owner,
   in a `no-spec` PR, changes .github/ or this script.
4. Exactly one commit touches tests/acceptance/, and those tests FAIL at that
   commit (pytest exit code 1, not a collection error).
5. The spec doesn't change once the acceptance tests exist.
6. A reviewer commit and a verifier commit exist, and the verification file
   records no FAIL, so the PR can't merge before stages 5 and 6.
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile

ACCEPTANCE_DIR = "tests/acceptance/"
GATE_PATHS = (".github/", "scripts/check_pipeline.py")
SPEC_RE = re.compile(r"^specs/\d{3}-[\w-]+\.md$")
VERIFICATION_RE = re.compile(r"^specs/\d{3}-[\w-]+\.verification(\.md$|/)")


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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args()

    labels = {label.strip() for label in os.environ.get("PR_LABELS", "").split(",") if label}
    body = os.environ.get("PR_BODY", "")
    if "no-spec" in labels:
        print("no-spec label: pipeline gates skipped (only the owner adds this label).")
        return 0

    errors = []
    specs = re.findall(r"specs/\d{3}-[\w-]+\.md", body)
    if not specs:
        errors.append("PR description must name its spec, e.g. 'Spec: specs/001-rsu-markers.md'.")
    for spec in specs:
        if subprocess.run(["git", "cat-file", "-e", f"{args.head}:{spec}"]).returncode != 0:
            errors.append(f"{spec} does not exist on this branch.")
    if "spec-approved" not in labels:
        errors.append(
            "PR needs the 'spec-approved' label, added by a human after reading the spec."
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
            elif re.search(r"\bFAIL\b", report.stdout):
                errors.append(f"{verification} records a FAIL; the implementer fixes it first.")

    for error in errors:
        print(f"FAIL: {error}")
    if not errors:
        print("Pipeline gates passed.")
    return 1 if errors else 0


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
    tests = [path for path in added if re.search(r"/test_[^/]*\.py$", path)]
    if not tests:
        return [f"Commit {commit[:7]} adds no test_*.py files under {ACCEPTANCE_DIR}."]
    with tempfile.TemporaryDirectory() as tree:
        git("worktree", "add", "--detach", tree, commit)
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests],
                cwd=tree,
                capture_output=True,
                text=True,
            )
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
