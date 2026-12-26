#!/usr/bin/env python3
"""Deterministic Pre-Stage-5 Gate for Hinds Finance Dashboard.

Runs fast, zero-LLM checks on an issue worktree BEFORE waking the Stage 5
Adversarial Reviewer, catching lint, type, test, JS syntax, and pipeline-rule
defects in seconds so cross-family review tokens aren't wasted on broken builds.

Exit codes:
  0 — All deterministic checks passed (ready for Stage 5 Adversarial Review)
  1 — One or more checks failed (return findings to Stage 4 Implementer)
"""

from __future__ import annotations

import argparse
import html.parser
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


class _InlineScriptExtractor(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_script = False
        self._buf: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "script":
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if "src" in attr_map:
            return  # External script checked as its own .js file
        stype = attr_map.get("type", "").lower()
        if stype and stype not in ("text/javascript", "application/javascript", "module"):
            return
        self._in_script = True
        self._buf = []

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_script:
            self._in_script = False
            content = "".join(self._buf).strip()
            if content:
                self.scripts.append(content)


def run_cmd(cmd: list[str], cwd: Path, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)


def validate_worktree_safety(worktree: str, allow_any_dir: bool = False) -> Path:
    wt = Path(worktree).expanduser().resolve()
    live = (Path.home() / "hinds-finance-dashboard").resolve()
    if wt == live or live in wt.parents:
        raise ValueError(f"Refusing to run pre-review gate on live checkout: {wt}")
    if not allow_any_dir and "bot-repos" not in wt.parts:
        raise ValueError(f"Worktree {wt} is outside bot-repos/ (use --allow-any-dir in tests)")
    if not wt.is_dir():
        raise ValueError(f"Worktree does not exist: {wt}")
    return wt


def check_js_syntax(wt: Path) -> tuple[bool, str]:
    """Validate all frontend/**/*.js files and inline <script> blocks with `node --check`."""
    node = shutil.which("node")
    if not node:
        return (True, "skipped (node not installed)")

    frontend_dir = wt / "frontend"
    if not frontend_dir.is_dir():
        return (True, "no frontend/ directory")

    errors: list[str] = []
    checked = 0

    for js_file in sorted(frontend_dir.rglob("*.js")):
        checked += 1
        proc = run_cmd([node, "--check", str(js_file)], cwd=wt, timeout=30)
        if proc.returncode != 0:
            errors.append(f"{js_file.relative_to(wt)}: {proc.stderr.strip()}")

    for html_file in sorted(frontend_dir.rglob("*.html")):
        parser = _InlineScriptExtractor()
        parser.feed(html_file.read_text(encoding="utf-8", errors="replace"))
        for idx, script in enumerate(parser.scripts, start=1):
            checked += 1
            with tempfile.NamedTemporaryFile(
                "w", suffix=".js", delete=False, encoding="utf-8"
            ) as tf:
                tf.write(script)
                tmp_path = Path(tf.name)
            try:
                proc = run_cmd([node, "--check", str(tmp_path)], cwd=wt, timeout=30)
                if proc.returncode != 0:
                    errors.append(
                        f"{html_file.relative_to(wt)} <script #{idx}>: {proc.stderr.strip()}"
                    )
            finally:
                tmp_path.unlink(missing_ok=True)

    if errors:
        return (False, "\n".join(errors))
    return (True, f"ok ({checked} JS files/blocks syntax-checked)")


def check_spec_criteria_present(wt: Path, spec_rel: str) -> tuple[bool, str]:
    spec_file = (wt / spec_rel).resolve()
    if wt not in spec_file.parents or not spec_file.is_file():
        return (False, f"Spec file missing: {spec_rel}")
    text = spec_file.read_text(encoding="utf-8")
    if "## Acceptance criteria" not in text and "## acceptance criteria" not in text.lower():
        return (False, f"{spec_rel} missing '## Acceptance criteria' heading")
    return (True, f"ok ({spec_rel})")


def run_gate(
    wt: Path,
    spec_rel: str | None = None,
    skip_pytest: bool = False,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    py = wt / ".venv" / "bin" / "python"
    python_exe = str(py) if py.exists() else sys.executable

    # 1. JS syntax check (catches broken frontend scripts before LLM review)
    js_ok, js_detail = check_js_syntax(wt)
    results.append({"check": "js-syntax", "passed": js_ok, "detail": js_detail})

    # 2. Spec sanity check (if provided)
    if spec_rel:
        spec_ok, spec_detail = check_spec_criteria_present(wt, spec_rel)
        results.append({"check": "spec-format", "passed": spec_ok, "detail": spec_detail})

    # 3. Ruff lint check (if available in .venv or PATH)
    ruff = wt / ".venv" / "bin" / "ruff"
    ruff_exe = str(ruff) if ruff.exists() else shutil.which("ruff")
    if ruff_exe:
        proc = run_cmd([ruff_exe, "check", "."], cwd=wt, timeout=60)
        results.append(
            {
                "check": "ruff",
                "passed": proc.returncode == 0,
                "detail": "ok"
                if proc.returncode == 0
                else (proc.stdout + proc.stderr).strip()[:600],
            }
        )

    # 4. Mypy on typed backend modules
    mypy = wt / ".venv" / "bin" / "mypy"
    mypy_exe = str(mypy) if mypy.exists() else shutil.which("mypy")
    if mypy_exe and (wt / "backend" / "auth.py").exists():
        proc = run_cmd(
            [mypy_exe, "backend/auth.py", "backend/database.py", "--follow-imports=silent"],
            cwd=wt,
            timeout=60,
        )
        results.append(
            {
                "check": "mypy",
                "passed": proc.returncode == 0,
                "detail": "ok"
                if proc.returncode == 0
                else (proc.stdout + proc.stderr).strip()[:600],
            }
        )

    # 5. Fast pytest check
    if not skip_pytest:
        proc = run_cmd([python_exe, "-m", "pytest", "-q"], cwd=wt, timeout=300)
        tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-8:])
        results.append(
            {
                "check": "pytest",
                "passed": proc.returncode == 0,
                "detail": tail,
            }
        )

    all_ok = all(r["passed"] for r in results)
    return {"passed": all_ok, "worktree": str(wt), "checks": results}


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic Pre-Stage-5 Gate")
    parser.add_argument("--worktree", required=True, help="Absolute path to feature worktree")
    parser.add_argument("--spec", default=None, help="Optional relative path to specs/NNN-*.md")
    parser.add_argument(
        "--skip-pytest", action="store_true", help="Skip pytest (e.g. if CI just ran)"
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON report")
    parser.add_argument(
        "--allow-any-dir", action="store_true", help="Allow non-bot-repos path (tests)"
    )
    args = parser.parse_args()

    wt = validate_worktree_safety(args.worktree, allow_any_dir=args.allow_any_dir)
    report = run_gate(wt, spec_rel=args.spec, skip_pytest=args.skip_pytest)

    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            status = "PASS" if item["passed"] else "FAIL"
            print(f"[{status}] {item['check']}: {item['detail']}")

    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
