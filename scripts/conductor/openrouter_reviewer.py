#!/usr/bin/env python3
"""Standalone Stage 5 Adversarial Reviewer backed by OpenRouter (stdlib only).

Used by the Mac Mini conductor_watcher.py as the automatic Stage 5 fallback
when Gemini quota is low or Antigravity dispatch fails (or when Stage 5 is
explicitly pinned via HINDS_STAGE5_MODE=openrouter). Reads ONLY the spec and
PR diff, never live family data.

Environment variables:
  OPENROUTER_API_KEY       Required (unless --dry-run with --mock-response).
  HINDS_OPENROUTER_MODEL   Default: anthropic/claude-sonnet-4.6
  HINDS_REPO               Default: shakahinds/hinds-finance-dashboard
  HINDS_BOT_LOGIN          Default: shakahinds-bot
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO = os.environ.get("HINDS_REPO", "shakahinds/hinds-finance-dashboard")
BOT_LOGIN = os.environ.get("HINDS_BOT_LOGIN", "shakahinds-bot")
DEFAULT_MODEL = os.environ.get("HINDS_OPENROUTER_MODEL", "anthropic/claude-sonnet-4.6")
OPENROUTER_URL = os.environ.get(
    "HINDS_OPENROUTER_URL", "https://openrouter.ai/api/v1/chat/completions"
)
MAX_DIFF_CHARS = int(os.environ.get("HINDS_MAX_DIFF_CHARS", "120000"))

BLOCKING_RE = re.compile(r"^\s*Blocking findings:\s*([1-9]\d*)\b", re.I)
NO_BLOCKING_RE = re.compile(r"^\s*No blocking findings\b", re.I)
ISSUE_NUM_FROM_SPEC_RE = re.compile(r"specs/(\d{3})-[\w-]+\.md")

SYSTEM_PROMPT = """You are the Stage 5 Adversarial Reviewer for the Hinds Finance Dashboard.
You are strictly independent from the Implementer and your job is to find real
correctness, spec, security, or data-integrity defects.

Important repository context:
- CI (lint, secrets, pytest including all acceptance tests) has ALREADY passed on this diff.
- `backend/main.py` enforces authentication via global session middleware (not per-route
  `Depends(require_session)`). Do NOT flag missing per-route auth decorators unless an
  endpoint is explicitly exempted from middleware.
- Only flag a defect as blocking if you are certain it is a real bug in the diff, NOT a
  speculation about code outside the diff.

Output format (STRICT):
1. First, do all of your private reasoning inside `<analysis>...</analysis>` tags.
2. Then output the final GitHub PR review inside `<review>...</review>` tags.
3. Line 1 INSIDE `<review>` MUST be EITHER:
   - `Blocking findings: N` (where N is a positive integer matching the exact numbered blocking findings inside `<review>`), OR
   - `No blocking findings`
4. Every blocking finding must cite the exact file path, concrete defect, and required fix.
5. Do not invent style nits as blocking findings—only real correctness, spec, security, or data bugs block.
6. Optional non-blocking notes may follow under a `### Non-blocking notes` heading inside `<review>`.
"""

REVIEW_TAG_RE = re.compile(r"<review>\s*(.*?)\s*</review>", re.I | re.S)
ANALYSIS_TAG_RE = re.compile(r"<analysis>.*?</analysis>", re.I | re.S)


def run_cmd(
    cmd: list[str], cwd: str | None = None, timeout: int = 60
) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def validate_worktree_safety(worktree: str, allow_any_dir: bool = False) -> Path:
    """Reject paths pointing at the live ~/hinds-finance-dashboard checkout."""
    wt = Path(worktree).expanduser().resolve()
    live_checkout = (Path.home() / "hinds-finance-dashboard").resolve()
    if wt == live_checkout or live_checkout in wt.parents:
        raise ValueError(f"Refusing to operate on live checkout path: {wt}")
    if not allow_any_dir and "bot-repos" not in wt.parts:
        raise ValueError(
            f"Worktree {wt} is outside bot-repos/ (pass --allow-any-dir only in tests)"
        )
    if not wt.is_dir():
        raise ValueError(f"Worktree does not exist: {wt}")
    return wt


def verify_bot_identity(expected_login: str = BOT_LOGIN) -> str:
    proc = run_cmd(["gh", "api", "user", "--jq", ".login"])
    if proc.returncode != 0:
        raise RuntimeError(f"gh api user failed: {proc.stderr.strip()}")
    login = proc.stdout.strip()
    if login.lower() != expected_login.lower():
        raise RuntimeError(
            f"Refusing GitHub write as '{login}'; expected bot account '{expected_login}'"
        )
    return login


def extract_review_body(raw_text: str) -> str:
    """Extract the final <review>...</review> block so scratchpad reasoning never pollutes line 1."""
    text = (raw_text or "").strip()
    if not text:
        return ""
    m = REVIEW_TAG_RE.search(text)
    if m:
        return m.group(1).strip()
    stripped = ANALYSIS_TAG_RE.sub("", text).strip()
    return stripped or text


def validate_verdict(review_text: str) -> tuple[str, int]:
    """Validate first line of review and return ('blocking'|'no-blocking', count)."""
    text = extract_review_body(review_text)
    if not text:
        raise ValueError("Empty review response from OpenRouter")
    first_line = text.splitlines()[0].strip()
    m = BLOCKING_RE.match(first_line)
    if m:
        return ("blocking", int(m.group(1)))
    if NO_BLOCKING_RE.match(first_line):
        return ("no-blocking", 0)
    raise ValueError(
        f"Invalid Stage 5 review header: {first_line!r} "
        "(must start with 'Blocking findings: N' or 'No blocking findings')"
    )


def call_openrouter(
    spec_text: str,
    diff_text: str,
    pr_num: int,
    spec_path: str,
    model: str,
    api_key: str,
    api_url: str = OPENROUTER_URL,
    timeout: int = 180,
) -> str:
    truncated_note = ""
    if len(diff_text) > MAX_DIFF_CHARS:
        diff_text = diff_text[:MAX_DIFF_CHARS]
        truncated_note = (
            f"\n\n[NOTE: PR diff truncated at {MAX_DIFF_CHARS} characters; "
            "flag if critical files were cut off.]\n"
        )

    user_prompt = (
        f"Review PR #{pr_num} against `{spec_path}`.\n\n"
        f"## Specification ({spec_path})\n\n{spec_text}\n\n"
        f"## Pull Request Diff\n\n```diff\n{diff_text}\n```{truncated_note}"
    )

    payload: dict[str, Any] = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "HTTP-Referer": f"https://github.com/{REPO}",
        "X-Title": "Hinds Finance Dashboard Stage 5 Reviewer",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Reviewer endpoint HTTP {exc.code}: {err_body[:400]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Reviewer endpoint network error: {exc.reason}") from exc

    choices = body.get("choices") or []
    if not choices:
        raise RuntimeError(f"Reviewer endpoint returned no choices: {body}")
    content = (choices[0].get("message") or {}).get("content") or ""
    return content.strip()


def record_stage_model(
    spec_path: str, model: str, verdict: str, dry_run: bool, provider: str = "openrouter"
) -> None:
    m = ISSUE_NUM_FROM_SPEC_RE.search(spec_path)
    if not m:
        return
    issue_num = int(m.group(1))
    note = (
        f"Stage 5 Adversarial Review completed via {provider} (`{provider}/{model}`): `{verdict}`."
    )
    if dry_run:
        print(f"[dry-run] WOULD COMMENT on issue #{issue_num}: {note}")
        return
    run_cmd(["gh", "issue", "comment", str(issue_num), "--repo", REPO, "--body", note])


def post_review_and_commit(
    pr_num: int,
    wt: Path,
    review_text: str,
    verdict: str,
    model: str,
    dry_run: bool,
    provider: str = "openrouter",
) -> None:
    footer = f"\n\n---\n_Stage 5 Adversarial Reviewer: `{provider}/{model}`_"
    full_body = f"{review_text.strip()}{footer}"

    if dry_run:
        print(f"[dry-run] WOULD POST PR #{pr_num} review ({verdict}):\n{full_body[:600]}")
        if verdict == "no-blocking":
            print(
                f"[dry-run] WOULD COMMIT --allow-empty (Pipeline-Role: reviewer) and push in {wt}"
            )
        return

    proc = run_cmd(
        ["gh", "pr", "review", str(pr_num), "--repo", REPO, "--comment", "--body", full_body],
        cwd=str(wt),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh pr review failed: {proc.stderr.strip()}")

    if verdict == "no-blocking":
        cproc = run_cmd(
            [
                "git",
                "commit",
                "--allow-empty",
                "-m",
                f"Adversarial review: no blocking findings ({provider}/{model})",
                "-m",
                "Pipeline-Role: reviewer",
            ],
            cwd=str(wt),
        )
        if cproc.returncode != 0:
            raise RuntimeError(f"git commit --allow-empty failed: {cproc.stderr.strip()}")
        pproc = run_cmd(["git", "push"], cwd=str(wt))
        if pproc.returncode != 0:
            raise RuntimeError(f"git push failed: {pproc.stderr.strip()}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Stage 5 Adversarial Review via OpenRouter.")
    parser.add_argument("--pr", type=int, required=True, help="Pull request number")
    parser.add_argument("--worktree", required=True, help="Absolute path to issue worktree")
    parser.add_argument("--spec", required=True, help="Spec path relative to worktree")
    parser.add_argument(
        "--provider",
        choices=("openrouter",),
        default="openrouter",
        help="Backend provider ('openrouter' cloud)",
    )
    parser.add_argument("--model", default=None, help="OpenRouter model slug")
    parser.add_argument("--api-url", default=None, help="Override OpenAI-compatible chat URL")
    parser.add_argument("--dry-run", action="store_true", help="Do not post review or push")
    parser.add_argument(
        "--allow-any-dir",
        action="store_true",
        help="Allow non-bot-repos worktree path (for unit tests only)",
    )
    args = parser.parse_args()

    wt = validate_worktree_safety(args.worktree, allow_any_dir=args.allow_any_dir)
    if not args.dry_run:
        verify_bot_identity()

    spec_file = (wt / args.spec).resolve()
    if wt not in spec_file.parents or not spec_file.is_file():
        raise FileNotFoundError(f"Spec file not found inside worktree: {args.spec}")
    spec_text = spec_file.read_text(encoding="utf-8")

    diff_proc = run_cmd(["gh", "pr", "diff", str(args.pr), "--repo", REPO], cwd=str(wt), timeout=90)
    if diff_proc.returncode != 0:
        raise RuntimeError(f"gh pr diff failed: {diff_proc.stderr.strip()}")
    diff_text = diff_proc.stdout

    api_url = args.api_url or OPENROUTER_URL
    model = args.model or DEFAULT_MODEL
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY environment variable is not set")

    raw_review = call_openrouter(
        spec_text=spec_text,
        diff_text=diff_text,
        pr_num=args.pr,
        spec_path=args.spec,
        model=model,
        api_key=api_key,
        api_url=api_url,
    )
    review_text = extract_review_body(raw_review)
    verdict, count = validate_verdict(review_text)
    print(f"[{args.provider}-reviewer] PR #{args.pr} verdict={verdict} count={count} model={model}")

    post_review_and_commit(
        pr_num=args.pr,
        wt=wt,
        review_text=review_text,
        verdict=verdict,
        model=model,
        dry_run=args.dry_run,
        provider=args.provider,
    )
    record_stage_model(args.spec, model, verdict, dry_run=args.dry_run, provider=args.provider)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
