"""Pipeline gates for a pull request (see AGENTS.md, "Development pipeline").

Run by CI on every pull request:

    python scripts/check_pipeline.py --base <base sha> --head <head sha>

Reads the pull request's labels from PR_LABELS (comma-separated) and its
description from PR_BODY. Checks, unless the PR has the `no-spec` label:

1. The description names a spec file, specs/NNN-name.md, that exists.
2. The PR has the `spec-approved` label (a human adds it).
3. Exactly one commit touches tests/acceptance/ (the test author's commit),
   so the implementer and reviewer cannot weaken the acceptance tests.
4. Those acceptance tests FAIL at that commit (pytest exit code 1, not a
   collection error), proving they test something not built yet.
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile

ACCEPTANCE_DIR = "tests/acceptance/"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args()

    labels = {label.strip() for label in os.environ.get("PR_LABELS", "").split(",") if label}
    body = os.environ.get("PR_BODY", "")
    if "no-spec" in labels:
        print("no-spec label: spec and acceptance-test gates skipped.")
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

    commits = git(
        "log", "--format=%H", "--reverse", f"{args.base}..{args.head}", "--", ACCEPTANCE_DIR
    ).split()
    if len(commits) != 1:
        errors.append(
            f"Exactly one commit may touch {ACCEPTANCE_DIR} (the test author's); "
            f"found {len(commits)}. Put reviewer tests elsewhere under tests/."
        )
    else:
        errors.extend(check_tests_fail_first(commits[0]))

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
