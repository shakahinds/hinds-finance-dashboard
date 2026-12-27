#!/usr/bin/env python3
"""Zero-token GitHub poller (v2) for the Hinds Finance Dashboard Conductor.

Upgrades over v1:
  - Parallel issue concurrency: runs up to HINDS_MAX_CONCURRENT (default 2)
    distinct issues/PRs concurrently via ThreadPoolExecutor, while never
    overlapping two dispatches for the same issue/PR.
  - Stage 5 agentic Google Hydrogen High primary with OpenRouter fallback:
    dispatches a fresh Antigravity Stage 5 Adversarial Reviewer thread on
    `gemini-4-hydrogen-high` (full worktree access, no diff-only blindness);
    automatically falls back to `openrouter_reviewer.py` only if Gemini quota
    is below HINDS_GEMINI_MIN_QUOTA_PCT or Antigravity dispatch fails.
  - Faster transitions: default 30s poll interval + 5s immediate re-poll after
    a completed CLI/OpenRouter dispatch to chain Stages 3 -> 4 -> 5 -> 6.
  - Aligned with the distinct-model matrix:
      * Stage 2 Planner: Google `gemini-4-neon-high`
      * Stage 3 Test Author: Google `gemini-4-carbon-high`
      * Stage 4 Implementer: Google `Orchestrator` / `gemini-4-helium-medium`
        (parallel Helium Medium workers across disjoint files when beneficial)
      * Stage 5 Adversarial Reviewer: Google `gemini-4-hydrogen-high` primary
        -> OpenRouter fallback
      * Stage 6 Verifier: Google `gemini-4-neon-medium`

Supports two Antigravity dispatch backends:
  - sidecar (default): calls `agentapi new-conversation -- <prompt>` inside an
    Antigravity App Sidecar (~/.gemini/config/sidecars/hinds-conductor/).
  - cli: calls `agy -p <prompt> --sandbox --print-timeout 20m` (for launchd).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable


def _load_local_env_file(paths: list[Path] | None = None) -> None:
    """Load `export KEY="VAL"` lines from local .env.openrouter without overwriting existing env."""
    candidates = paths or [
        Path.home() / ".gemini" / "config" / "sidecars" / "hinds-conductor" / ".env.openrouter",
        Path(__file__).resolve().parent / ".env.openrouter",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export ") :].strip()
                if "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                if key and key not in os.environ:
                    os.environ[key] = val
        except OSError:
            continue


_load_local_env_file()

REPO = os.environ.get("HINDS_REPO", "shakahinds/hinds-finance-dashboard")
OWNER = os.environ.get("HINDS_OWNER", "shakahinds")
PROJECT_TITLE = os.environ.get("HINDS_PROJECT_TITLE", "Hinds Dashboard SDLC")
BASE_REPO = os.environ.get(
    "HINDS_BASE_REPO",
    str(Path.home() / "bot-repos" / "hinds-finance-dashboard"),
)
POLL_INTERVAL = int(os.environ.get("HINDS_POLL_SECONDS", "30"))
CHAIN_POLL_DELAY = int(os.environ.get("HINDS_CHAIN_DELAY_SECONDS", "5"))
MAX_CONCURRENT = max(1, int(os.environ.get("HINDS_MAX_CONCURRENT", "2")))
ACTIVE_TTL_SECONDS = int(os.environ.get("HINDS_ACTIVE_TTL_SECONDS", "1200"))
GEMINI_MIN_QUOTA_PCT = float(os.environ.get("HINDS_GEMINI_MIN_QUOTA_PCT", "5"))
STAGE5_MODE = os.environ.get("HINDS_STAGE5_MODE", "auto").strip().lower()
OPENROUTER_MODEL = os.environ.get("HINDS_OPENROUTER_MODEL", "anthropic/claude-sonnet-4.6")
PRE_REVIEW_GATE_ENABLED = os.environ.get("HINDS_PRE_REVIEW_GATE", "1").strip() not in (
    "0",
    "false",
    "no",
)
OPENROUTER_SCRIPT = os.environ.get(
    "HINDS_OPENROUTER_SCRIPT",
    str(Path(__file__).resolve().parent / "openrouter_reviewer.py"),
)
PRE_REVIEW_GATE_SCRIPT = os.environ.get(
    "HINDS_PRE_REVIEW_GATE_SCRIPT",
    str(Path(__file__).resolve().parent / "pre_review_gate.py"),
)
DATA_DIR = Path(
    os.environ.get(
        "ANTIGRAVITY_EXECUTABLE_DATA_DIR",
        str(Path.home() / ".gemini" / "antigravity" / "hinds-conductor-state"),
    )
)
STATE_FILE = DATA_DIR / "state.json"

# macOS GUI apps (Antigravity Sidecars) and launchd often omit Homebrew & ~/.local/bin from PATH.
_EXTRA_PATHS = [
    str(Path.home() / ".local" / "bin"),
    "/opt/homebrew/bin",
    "/usr/local/bin",
]
os.environ["PATH"] = ":".join(p for p in [*_EXTRA_PATHS, os.environ.get("PATH", "")] if p)

SPEC_LINK_RE = re.compile(r"Spec:\s*(specs/\d{3}-[\w-]+\.md)")
ISSUE_NUM_FROM_SPEC_RE = re.compile(r"specs/(\d{3})-([\w-]+)\.md")
BLOCKING_RE = re.compile(r"^\s*Blocking findings:\s*([1-9]\d*)\b", re.I)
NO_BLOCKING_RE = re.compile(r"^\s*No blocking findings\b", re.I)
CLAUDE_BUCKET_RE = re.compile(r"(claude|anthropic|third[_ -]?party|partner|\b3p[-_])", re.I)
GEMINI_BUCKET_RE = re.compile(r"\bgemini\b", re.I)


def run_cmd(
    cmd: list[str], cwd: str | None = None, timeout: int = 45
) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def gh_json(args: list[str]) -> Any:
    proc = run_cmd(["gh", *args])
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout or "null")


def gh_rest_etag(endpoint: str, cache_key: str, state: dict[str, Any]) -> Any:
    """Fetch a GitHub REST endpoint with If-None-Match ETag caching.

    HTTP 304 Not Modified responses cost 0 GitHub rate-limit points and return
    the cached payload stored in state['etag_cache'].
    """
    cache = state.setdefault("etag_cache", {})
    entry = cache.get(cache_key) or {}
    cmd = ["gh", "api", "-i"]
    if entry.get("etag") and "data" in entry:
        cmd.extend(["-H", f"If-None-Match: {entry['etag']}"])
    cmd.append(endpoint)

    proc = run_cmd(cmd)
    first_line = (proc.stdout.splitlines() or [""])[0]
    if " 304 " in first_line or "HTTP 304" in proc.stderr:
        return entry.get("data")
    if proc.returncode != 0:
        raise RuntimeError(f"gh api {endpoint} failed: {proc.stderr.strip()}")

    headers_part, sep, body = proc.stdout.partition("\r\n\r\n")
    if not sep:
        headers_part, sep, body = proc.stdout.partition("\n\n")
    etag = ""
    for line in headers_part.splitlines():
        if line.lower().startswith("etag:"):
            etag = line.split(":", 1)[1].strip()
            break
    data = json.loads(body or "null")
    if etag:
        cache[cache_key] = {"etag": etag, "data": data}
    return data


def fetch_open_issues_rest(state: dict[str, Any]) -> list[dict[str, Any]]:
    """List open repo issues via REST + ETag (0 GraphQL points, 0 REST points on 304)."""
    raw = gh_rest_etag(f"repos/{REPO}/issues?state=open&per_page=100", "open_issues", state) or []
    return [
        {
            "number": int(item["number"]),
            "title": item.get("title") or "",
            "labels": [{"name": lbl.get("name", "")} for lbl in (item.get("labels") or [])],
        }
        for item in raw
        if "pull_request" not in item
    ]


def _normalize_rest_pr(
    pr: dict[str, Any],
    commits_raw: list[dict[str, Any]],
    reviews_raw: list[dict[str, Any]],
    checks_raw: dict[str, Any],
) -> dict[str, Any]:
    """Convert GitHub REST PR + commits/reviews/check-runs payloads to evaluate_triggers() shape."""
    commits = []
    for c in commits_raw or []:
        msg = ((c.get("commit") or {}).get("message") or "").strip()
        lines = msg.splitlines()
        headline = lines[0] if lines else ""
        body = "\n".join(lines[1:]).strip() if len(lines) > 1 else ""
        committed_date = (
            ((c.get("commit") or {}).get("committer") or {}).get("date")
            or ((c.get("commit") or {}).get("author") or {}).get("date")
            or ""
        )
        commits.append(
            {
                "oid": c.get("sha") or "",
                "messageHeadline": headline,
                "messageBody": body,
                "committedDate": committed_date,
            }
        )

    reviews = [
        {
            "id": str(r.get("id") or ""),
            "body": r.get("body") or "",
            "submittedAt": r.get("submitted_at") or "",
        }
        for r in (reviews_raw or [])
    ]

    rollup = [
        {
            "name": run.get("name") or "",
            "conclusion": run.get("conclusion") or "",
            "status": run.get("status") or "",
        }
        for run in ((checks_raw or {}).get("check_runs") or [])
    ]

    head = pr.get("head") or {}
    return {
        "number": int(pr["number"]),
        "title": pr.get("title") or "",
        "body": pr.get("body") or "",
        "headRefName": head.get("ref") or "",
        "headRefOid": head.get("sha") or "",
        "labels": [{"name": lbl.get("name", "")} for lbl in (pr.get("labels") or [])],
        "commits": commits,
        "reviews": reviews,
        "statusCheckRollup": rollup,
    }


def fetch_open_prs_rest(state: dict[str, Any]) -> list[dict[str, Any]]:
    """List open PRs via REST + ETag and fetch details ONLY for spec-driven pipeline PRs."""
    raw_prs = gh_rest_etag(f"repos/{REPO}/pulls?state=open&per_page=30", "open_prs", state) or []
    results: list[dict[str, Any]] = []
    for pr in raw_prs:
        pr_num = int(pr["number"])
        body = pr.get("body") or ""
        head = pr.get("head") or {}
        sha = head.get("sha") or ""
        if not SPEC_LINK_RE.search(body):
            results.append(_normalize_rest_pr(pr, [], [], {}))
            continue
        commits_raw = (
            gh_rest_etag(
                f"repos/{REPO}/pulls/{pr_num}/commits?per_page=100",
                f"pr:{pr_num}:commits",
                state,
            )
            or []
        )
        reviews_raw = (
            gh_rest_etag(
                f"repos/{REPO}/pulls/{pr_num}/reviews?per_page=100",
                f"pr:{pr_num}:reviews",
                state,
            )
            or []
        )
        checks_raw = (
            gh_rest_etag(
                f"repos/{REPO}/commits/{sha}/check-runs?per_page=100",
                f"pr:{pr_num}:checks:{sha[:12]}",
                state,
            )
            if sha
            else {}
        )
        results.append(_normalize_rest_pr(pr, commits_raw, reviews_raw, checks_raw))
    return results


def load_state(path: Path = STATE_FILE) -> dict[str, Any]:
    default: dict[str, Any] = {
        "dispatched": {},
        "active": {},
        "etag_cache": {},
        "spec_issues_cache": {},
        "project_number": None,
    }
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default
        data.setdefault("dispatched", {})
        data.setdefault("active", {})
        data.setdefault("etag_cache", {})
        data.setdefault("spec_issues_cache", {})
        data.setdefault("project_number", None)
        return data
    except (OSError, ValueError):
        return default


def save_state(state: dict[str, Any], path: Path = STATE_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _extract_pct(obj: dict[str, Any]) -> float | None:
    for key in (
        "remaining_pct",
        "remainingPct",
        "remaining_percent",
        "remainingPercent",
        "percent_remaining",
        "percentRemaining",
        "remaining_fraction",
        "remainingFraction",
    ):
        val = obj.get(key)
        if isinstance(val, (int, float)):
            return (
                float(val) * 100.0
                if (
                    "fraction" in key.lower()
                    or (
                        0.0 <= val <= 1.0
                        and "pct" not in key.lower()
                        and "percent" not in key.lower()
                    )
                )
                else float(val)
            )
    for key in ("used_pct", "usedPct", "used_percent", "usedPercent", "percent_used"):
        val = obj.get(key)
        if isinstance(val, (int, float)):
            return max(0.0, 100.0 - float(val))
    rem = obj.get("remaining")
    lim = obj.get("limit") or obj.get("total")
    if isinstance(rem, (int, float)) and isinstance(lim, (int, float)) and lim > 0:
        return (float(rem) / float(lim)) * 100.0
    if isinstance(rem, str):
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", rem)
        if m:
            return float(m.group(1))
    return None


def parse_quota_pct(raw_output: str, bucket_re: re.Pattern[str]) -> float | None:
    """Return the lowest active remaining quota percentage matching `bucket_re`.

    Supports the official `agy usage --json` `command.data.groups[].buckets[]`
    schema (ignoring `disabled: true` placeholder buckets), generic nested
    JSON dicts/lists, and plain-text fallback output.
    """
    text = (raw_output or "").strip()
    if not text:
        return None

    found: list[float] = []

    def walk(node: Any, parent_label: str = "") -> None:
        if isinstance(node, dict):
            if node.get("disabled"):
                return
            label = " ".join(
                str(node.get(k, ""))
                for k in (
                    "model",
                    "model_group",
                    "modelGroup",
                    "group",
                    "name",
                    "provider",
                    "id",
                    "label",
                )
            )
            combined_label = f"{parent_label} {label}".strip()
            if bucket_re.search(combined_label):
                pct = _extract_pct(node)
                if pct is not None:
                    found.append(pct)
            for k, v in node.items():
                next_label = combined_label if k == "buckets" else str(k)
                walk(v, next_label)
        elif isinstance(node, list):
            for item in node:
                walk(item, parent_label)

    try:
        parsed = json.loads(text)
        groups = (
            ((parsed.get("command") or {}).get("data") or {}).get("groups")
            if isinstance(parsed, dict)
            else None
        )
        if isinstance(groups, list) and groups:
            for grp in groups:
                if not isinstance(grp, dict):
                    continue
                grp_label = f"{grp.get('name', '')} {grp.get('description', '')}".strip()
                buckets = grp.get("buckets") or []
                grp_found: list[float] = []
                matched_any = False
                for b in buckets:
                    if not isinstance(b, dict):
                        continue
                    b_label = f"{grp_label} {b.get('id', '')} {b.get('name', '')}".strip()
                    if not bucket_re.search(b_label):
                        continue
                    matched_any = True
                    if b.get("disabled"):
                        continue
                    pct = _extract_pct(b)
                    if pct is not None:
                        grp_found.append(pct)
                if grp_found:
                    found.extend(grp_found)
                elif matched_any:
                    found.append(0.0)
        else:
            walk(parsed)
    except ValueError:
        for line in text.splitlines():
            if bucket_re.search(line):
                m = re.search(r"(\d+(?:\.\d+)?)\s*%", line)
                if m:
                    found.append(float(m.group(1)))

    return min(found) if found else None


def parse_claude_quota_pct(raw_output: str) -> float | None:
    """Return the lowest active remaining quota percentage across Claude/3P buckets."""
    return parse_quota_pct(raw_output, CLAUDE_BUCKET_RE)


def parse_gemini_quota_pct(raw_output: str) -> float | None:
    """Return the lowest active remaining quota percentage across Gemini buckets."""
    return parse_quota_pct(raw_output, GEMINI_BUCKET_RE)


def check_quota_snapshot() -> tuple[float | None, float | None]:
    """Query `agy usage --json` once and return (claude_pct, gemini_pct)."""
    try:
        proc = run_cmd(["agy", "usage", "--json"], timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return (None, None)
    if proc.returncode != 0:
        return (None, None)
    return (parse_claude_quota_pct(proc.stdout), parse_gemini_quota_pct(proc.stdout))


def check_claude_quota_pct() -> float | None:
    """Query `agy usage --json` for remaining Claude/Anthropic quota percentage."""
    return check_quota_snapshot()[0]


def select_stage5_runner(
    stage5_mode: str = STAGE5_MODE,
    gemini_quota_pct: float | None = None,
    min_gemini_quota_pct: float = GEMINI_MIN_QUOTA_PCT,
    has_openrouter_key: bool | None = None,
) -> tuple[str, str]:
    """Decide whether Stage 5 runs on 'antigravity' (Gemini Hydrogen High) or 'openrouter'.

    In `auto` mode:
      - Primary: agentic Antigravity Google `gemini-4-hydrogen-high` (full
        worktree access; avoids diff-only hallucinations).
      - Fallback: OpenRouter (`openrouter_reviewer.py`) only when Gemini quota
        is below `min_gemini_quota_pct` and OPENROUTER_API_KEY is set (or at
        runtime in `dispatch_trigger` if Antigravity dispatch fails).

    Returns (runner, reason).
    """
    key_present = (
        bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
        if has_openrouter_key is None
        else has_openrouter_key
    )
    mode = (stage5_mode or "auto").strip().lower()
    if mode == "antigravity":
        return ("antigravity", "HINDS_STAGE5_MODE=antigravity (Gemini Hydrogen High)")
    if mode == "openrouter":
        if key_present:
            return ("openrouter", "HINDS_STAGE5_MODE=openrouter")
        return (
            "antigravity",
            "HINDS_STAGE5_MODE=openrouter requested but OPENROUTER_API_KEY unset; falling back to Gemini Hydrogen High",
        )

    # auto mode: Antigravity Gemini Hydrogen High primary -> OpenRouter fallback if Gemini quota low
    if gemini_quota_pct is not None and gemini_quota_pct < min_gemini_quota_pct and key_present:
        return (
            "openrouter",
            f"Gemini quota {gemini_quota_pct:.1f}% < {min_gemini_quota_pct:.0f}%; falling back to OpenRouter",
        )
    return ("antigravity", "Gemini Hydrogen High primary (OpenRouter fallback on low quota/error)")


def owner_labels_for(number: int, events: list[dict[str, Any]], owner: str = OWNER) -> set[str]:
    """Return labels currently on an issue/PR that were added by the repo owner."""
    added_by: dict[str, str] = {}
    for ev in events:
        name = (ev.get("label") or {}).get("name")
        if not name:
            continue
        if ev.get("event") == "labeled":
            added_by[name] = (ev.get("actor") or {}).get("login") or ""
        elif ev.get("event") == "unlabeled":
            added_by.pop(name, None)
    return {name for name, actor in added_by.items() if actor.lower() == owner.lower()}


def fetch_issue_events(number: int) -> list[dict[str, Any]]:
    return gh_json(["api", "--paginate", f"repos/{REPO}/issues/{number}/events"])


DEFAULT_PROJECT_NUMBER = int(os.environ.get("HINDS_PROJECT_NUMBER", "1"))

PROJECT_ITEMS_QUERY = """
query($owner: String!, $number: Int!) {
  user(login: $owner) {
    projectV2(number: $number) {
      items(first: 100) {
        nodes {
          fieldValueByName(name: "Status") {
            ... on ProjectV2ItemFieldSingleSelectValue {
              name
            }
          }
          content {
            ... on Issue {
              number
              title
              url
              state
              repository {
                nameWithOwner
              }
            }
          }
        }
      }
    }
  }
}
"""


def find_project_number(state: dict[str, Any]) -> int:
    if os.environ.get("HINDS_PROJECT_NUMBER"):
        num = int(os.environ["HINDS_PROJECT_NUMBER"])
        state["project_number"] = num
        return num
    if state.get("project_number"):
        return int(state["project_number"])
    state["project_number"] = DEFAULT_PROJECT_NUMBER
    return DEFAULT_PROJECT_NUMBER


def parse_project_spec_issues(payload: dict[str, Any], repo: str = REPO) -> list[dict[str, Any]]:
    """Extract open repo issues currently in the 'Spec' column from GraphQL projectV2 payload."""
    nodes = (
        (((payload or {}).get("data") or {}).get("user") or {})
        .get("projectV2", {})
        .get("items", {})
        .get("nodes", [])
    )
    results: list[dict[str, Any]] = []
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        status = ((node.get("fieldValueByName") or {}).get("name") or "").strip().lower()
        if status != "spec":
            continue
        content = node.get("content") or {}
        if not content.get("number"):
            continue
        if (content.get("state") or "OPEN").upper() != "OPEN":
            continue
        repo_name = ((content.get("repository") or {}).get("nameWithOwner") or "").lower()
        if repo_name != repo.lower():
            continue
        results.append(
            {
                "number": int(content["number"]),
                "title": content.get("title") or "",
                "url": content.get("url") or "",
            }
        )
    return results


def graphql_rate_limit_remaining() -> tuple[int | None, int | None]:
    """Return (remaining, reset_epoch) for GitHub GraphQL via REST /rate_limit (0 cost)."""
    proc = run_cmd(["gh", "api", "rate_limit"], timeout=15)
    if proc.returncode != 0:
        return (None, None)
    try:
        data = json.loads(proc.stdout or "{}")
        gql = (data.get("resources") or {}).get("graphql") or {}
        rem = gql.get("remaining")
        reset = gql.get("reset")
        return (int(rem) if rem is not None else None, int(reset) if reset is not None else None)
    except (ValueError, TypeError):
        return (None, None)


def fetch_spec_column_issues(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Return open repo issues sitting in the 'Spec' column of Hinds Dashboard SDLC.

    Uses a direct 1-point `gh api graphql` query against `user(login: $owner)`
    (avoiding `gh project`'s flaky owner-type probe), throttled to once per
    HINDS_PROJECT_POLL_SECONDS (default 90s) and paused if GraphQL quota < 200.
    """
    cache = state.setdefault("spec_issues_cache", {})
    now = time.time()
    project_interval = int(os.environ.get("HINDS_PROJECT_POLL_SECONDS", "90"))
    last_checked = float(cache.get("checked_epoch") or 0)
    if last_checked and (now - last_checked) < project_interval:
        return list(cache.get("items") or [])

    gql_rem, gql_reset = graphql_rate_limit_remaining()
    if gql_rem is not None and gql_rem < 200:
        reset_str = time.strftime("%H:%M:%S UTC", time.gmtime(gql_reset)) if gql_reset else "soon"
        print(
            f"[warn] GitHub GraphQL quota low ({gql_rem} remaining; resets at {reset_str}); "
            "skipping Project board poll this cycle (REST PR/issue polling continues).",
            file=sys.stderr,
        )
        return list(cache.get("items") or [])

    proj_num = find_project_number(state)
    proc = run_cmd(
        [
            "gh",
            "api",
            "graphql",
            "-f",
            f"query={PROJECT_ITEMS_QUERY}",
            "-f",
            f"owner={OWNER}",
            "-F",
            f"number={proj_num}",
        ]
    )
    if proc.returncode != 0:
        print(f"[warn] Project GraphQL query failed: {proc.stderr.strip()}", file=sys.stderr)
        return list(cache.get("items") or [])
    data = json.loads(proc.stdout or "{}")
    results = parse_project_spec_issues(data, repo=REPO)
    cache["checked_epoch"] = now
    cache["items"] = results
    return results


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:32].rstrip("-") or "feature"


def worktree_path_for(issue_num: int, slug: str) -> str:
    return str(Path(BASE_REPO).parent / f"wt-{issue_num:03d}-{slug}")


def worktree_path_from_branch(head_ref: str, spec_path: str = "") -> str:
    m = ISSUE_NUM_FROM_SPEC_RE.search(spec_path)
    if m:
        return worktree_path_for(int(m.group(1)), m.group(2))
    bm = re.match(r"^(?:feat|fix)/(\d{3})-([\w-]+)$", head_ref)
    if bm:
        return worktree_path_for(int(bm.group(1)), bm.group(2))
    return str(Path(BASE_REPO).parent / f"wt-{slugify(head_ref)}")


def ci_checks_status(rollup: list[dict[str, Any]]) -> dict[str, str]:
    """Map check name -> uppercase conclusion/status."""
    statuses: dict[str, str] = {}
    for item in rollup or []:
        name = item.get("name") or item.get("context") or ""
        if not name:
            continue
        conclusion = (
            item.get("conclusion") or item.get("state") or item.get("status") or ""
        ).upper()
        statuses[name] = conclusion
    return statuses


def latest_review_verdict(reviews: list[dict[str, Any]]) -> tuple[str | None, str | None, str]:
    """Return (verdict, review_id, submitted_at) from the latest pipeline review."""
    for review in reversed(reviews or []):
        body = (review.get("body") or "").strip()
        if not body:
            continue
        first_line = body.splitlines()[0]
        rid = str(review.get("id") or review.get("submittedAt") or "")
        submitted_at = str(review.get("submittedAt") or "")
        if BLOCKING_RE.match(first_line):
            return ("blocking", rid, submitted_at)
        if NO_BLOCKING_RE.match(first_line):
            return ("no-blocking", rid, submitted_at)
    return (None, None, "")


def evaluate_triggers(
    spec_issues: list[dict[str, Any]],
    open_issues: list[dict[str, Any]],
    open_prs: list[dict[str, Any]],
    events_fetcher: Callable[[int], list[dict[str, Any]]] = fetch_issue_events,
    gemini_quota_checker: Callable[[], float | None] | None = None,
    stage5_mode: str = STAGE5_MODE,
    min_gemini_quota_pct: float = GEMINI_MIN_QUOTA_PCT,
    has_openrouter_key: bool | None = None,
) -> list[dict[str, Any]]:
    """Pure trigger evaluator returning list of trigger dicts.

    Each trigger contains: key, work_unit, stage, runner ('antigravity' | 'openrouter'),
    reason, prompt, and optional metadata (pr_number, spec_path, head_ref, worktree).
    """
    triggers: list[dict[str, Any]] = []
    cached_gemini_quota: tuple[bool, float | None] = (False, None)

    def get_gemini_quota() -> float | None:
        nonlocal cached_gemini_quota
        if not cached_gemini_quota[0]:
            val = gemini_quota_checker() if gemini_quota_checker else None
            cached_gemini_quota = (True, val)
        return cached_gemini_quota[1]

    # Index open PRs by referenced issue / spec number
    pr_by_issue: dict[int, dict[str, Any]] = {}
    for pr in open_prs:
        body = pr.get("body") or ""
        head = pr.get("headRefName") or ""
        m = ISSUE_NUM_FROM_SPEC_RE.search(body) or re.search(r"^(?:feat|fix)/(\d{3})-", head)
        if m:
            pr_by_issue[int(m.group(1))] = pr
        for closed in re.findall(r"(?:Closes|Fixes|Resolves)\s+#(\d+)", body, re.I):
            pr_by_issue[int(closed)] = pr

    # 1. Board card moved to 'Spec' with no PR yet -> Stage 2 Planner (Google)
    for issue in spec_issues:
        num = issue["number"]
        if num in pr_by_issue:
            continue
        slug = slugify(issue["title"])
        wt = worktree_path_for(num, slug)
        triggers.append(
            {
                "key": f"issue:{num}:spec",
                "work_unit": f"issue:{num}",
                "stage": "stage2",
                "runner": "antigravity",
                "reason": f"Issue #{num} moved to Spec column with no PR yet",
                "prompt": (
                    f"Use the pipeline-conductor skill. Issue #{num} ({issue['title']}) "
                    f"was moved to the Spec column on {PROJECT_TITLE}. "
                    f"Create worktree {wt} on branch feat/{num:03d}-{slug} from origin/main "
                    f"(base repo: {BASE_REPO}) and dispatch a fresh Stage 2 Planner (Google / "
                    f"gemini-4-neon-high) thread to write specs/{num:03d}-{slug}.md and open a Draft PR."
                ),
            }
        )

    # 2. Open issue with owner's `no-spec` label and no PR yet -> Small-fix Implementer (Google)
    for issue in open_issues:
        num = int(issue["number"])
        if num in pr_by_issue:
            continue
        labels = {lbl["name"] for lbl in issue.get("labels", [])}
        if "no-spec" not in labels:
            continue
        if "no-spec" not in owner_labels_for(num, events_fetcher(num)):
            continue
        slug = slugify(issue.get("title") or "fix")
        wt = worktree_path_for(num, slug)
        triggers.append(
            {
                "key": f"issue:{num}:no-spec",
                "work_unit": f"issue:{num}",
                "stage": "no-spec",
                "runner": "antigravity",
                "reason": f"Owner added no-spec to issue #{num}",
                "prompt": (
                    f"Use the pipeline-conductor skill. The owner added `no-spec` to issue #{num} "
                    f"({issue.get('title')}). Create worktree {wt} on branch fix/{num:03d}-{slug} "
                    f"from origin/main (base repo: {BASE_REPO}) and dispatch one fresh Implementer "
                    f"(Google Orchestrator / gemini-4-helium-medium) thread (PR body must include "
                    f"`Closes #{num}`; backend changes need a failing-first test)."
                ),
            }
        )

    # 3. Inspect open bot PRs for stage transitions
    for pr in open_prs:
        pr_num = int(pr["number"])
        body = pr.get("body") or ""
        head_ref = pr.get("headRefName") or ""
        head_sha = (pr.get("headRefOid") or "")[:12]
        labels = {lbl["name"] for lbl in pr.get("labels", [])}
        spec_match = SPEC_LINK_RE.search(body)
        if not spec_match:
            continue
        spec_path = spec_match.group(1)
        wt = worktree_path_from_branch(head_ref, spec_path)
        work_unit = f"pr:{pr_num}"

        checks = ci_checks_status(pr.get("statusCheckRollup") or [])
        core_ci_green = all(checks.get(c) == "SUCCESS" for c in ("lint", "test", "secrets"))
        gate_green = checks.get("pipeline-gate") == "SUCCESS"

        commits = pr.get("commits") or []
        roles: list[str] = []
        last_commit_date = ""
        last_impl_sha = ""
        last_impl_date = ""
        for c in commits:
            msg = f"{c.get('messageHeadline', '')}\n{c.get('messageBody', '')}"
            rm = re.search(r"^Pipeline-Role:\s*([a-z-]+)\s*$", msg, re.M)
            if rm:
                role = rm.group(1)
                roles.append(role)
                if role == "implementer":
                    commit_oid = str(c.get("oid") or c.get("sha") or "")[:12]
                    if commit_oid:
                        last_impl_sha = commit_oid
                    if c.get("committedDate"):
                        last_impl_date = str(c["committedDate"])
            if c.get("committedDate"):
                last_commit_date = str(c["committedDate"])
        last_role = roles[-1] if roles else None
        has_tests = "test-author" in roles
        has_impl = "implementer" in roles
        impl_key_sha = last_impl_sha or head_sha

        owner_pr_labels = set()
        if "spec-approved" in labels:
            owner_pr_labels = owner_labels_for(pr_num, events_fetcher(pr_num))

        # 3a. Owner added spec-approved, no acceptance tests yet -> Stage 3 Test Author (Google Carbon)
        if "spec-approved" in owner_pr_labels and not has_tests:
            triggers.append(
                {
                    "key": f"pr:{pr_num}:stage3:{head_sha}",
                    "work_unit": work_unit,
                    "stage": "stage3",
                    "runner": "antigravity",
                    "pr_number": pr_num,
                    "spec_path": spec_path,
                    "head_ref": head_ref,
                    "worktree": wt,
                    "reason": f"PR #{pr_num} has owner spec-approved; ready for Stage 3 Test Author",
                    "prompt": (
                        f"Use the pipeline-conductor skill. PR #{pr_num} ({head_ref}, {spec_path}) "
                        f"received owner `spec-approved`. Plain-merge origin/main into worktree {wt}, "
                        f"move board card to Ready, and dispatch a fresh Stage 3 Test Author "
                        f"(Google / gemini-4-carbon-high) thread using the spec only."
                    ),
                }
            )
            continue

        # 3b. Acceptance tests pushed, no implementer yet -> Stage 4 Implementer (Google Orchestrator / Helium Medium)
        if "spec-approved" in owner_pr_labels and has_tests and not has_impl:
            triggers.append(
                {
                    "key": f"pr:{pr_num}:stage4:{head_sha}",
                    "work_unit": work_unit,
                    "stage": "stage4",
                    "runner": "antigravity",
                    "pr_number": pr_num,
                    "spec_path": spec_path,
                    "head_ref": head_ref,
                    "worktree": wt,
                    "reason": f"PR #{pr_num} acceptance tests pushed; ready for Stage 4 Implementer",
                    "prompt": (
                        f"Use the pipeline-conductor skill. PR #{pr_num} ({head_ref}, {spec_path}) "
                        f"has its acceptance tests commit at {head_sha}. Confirm the acceptance tests fail "
                        f"as required, move card to In progress, and dispatch a fresh Stage 4 Implementer "
                        f"(Google Orchestrator / gemini-4-helium-medium — fan out parallel "
                        f"gemini-4-helium-medium subagents across disjoint files when the feature cleanly "
                        f"splits, otherwise run a single loop) thread in {wt}."
                    ),
                }
            )
            continue

        verdict, rid, review_submitted_at = latest_review_verdict(pr.get("reviews") or [])
        code_commit_date = last_impl_date or last_commit_date
        review_is_for_latest_code = bool(
            review_submitted_at
            and (not code_commit_date or review_submitted_at >= code_commit_date)
        )

        # 3c. Review posted after latest implementer commit with Blocking findings -> back to Implementer
        if (
            has_impl
            and last_role == "implementer"
            and verdict == "blocking"
            and review_is_for_latest_code
        ):
            triggers.append(
                {
                    "key": f"pr:{pr_num}:review-fix:{rid}:{impl_key_sha}",
                    "work_unit": work_unit,
                    "stage": "stage4-fix",
                    "runner": "antigravity",
                    "pr_number": pr_num,
                    "spec_path": spec_path,
                    "head_ref": head_ref,
                    "worktree": wt,
                    "reason": f"PR #{pr_num} review {rid} reported blocking findings on {impl_key_sha}",
                    "prompt": (
                        f"Use the pipeline-conductor skill. PR #{pr_num} ({head_ref}) received blocking "
                        f"review findings on {impl_key_sha}. Check the 2-round escalation cap; if under the cap, "
                        f"send the findings to the Implementer (Google Orchestrator / gemini-4-helium-medium) "
                        f"in {wt}, then return fixes to the same Reviewer model."
                    ),
                }
            )
            continue

        # 3d. Implementer pushed & core CI green -> Stage 5 Adversarial Reviewer (Hydrogen High primary -> OpenRouter fallback)
        if has_impl and last_role == "implementer" and core_ci_green:
            runner, route_reason = select_stage5_runner(
                stage5_mode=stage5_mode,
                gemini_quota_pct=get_gemini_quota(),
                min_gemini_quota_pct=min_gemini_quota_pct,
                has_openrouter_key=has_openrouter_key,
            )
            triggers.append(
                {
                    "key": f"pr:{pr_num}:stage5:{impl_key_sha}",
                    "work_unit": work_unit,
                    "stage": "stage5",
                    "runner": runner,
                    "pr_number": pr_num,
                    "spec_path": spec_path,
                    "head_ref": head_ref,
                    "worktree": wt,
                    "reason": (
                        f"PR #{pr_num} build green at {impl_key_sha}; ready for Stage 5 Reviewer "
                        f"via {runner} ({route_reason})"
                    ),
                    "prompt": (
                        f"Use the pipeline-conductor skill. PR #{pr_num} ({head_ref}, {spec_path}) "
                        f"passed lint, test, and secrets at {head_sha}. Move card to Review and dispatch "
                        f"a fresh Stage 5 Adversarial Reviewer (Google / gemini-4-hydrogen-high — "
                        f"distinct model from Helium Implementer and Carbon Test Author) thread in {wt}."
                    ),
                }
            )
            continue

        # 3e. Reviewer commit landed after implementer & not blocked -> Stage 6 Verifier (Google Neon Medium)
        if (
            has_impl
            and last_role == "reviewer"
            and core_ci_green
            and not (verdict == "blocking" and review_is_for_latest_code)
        ):
            triggers.append(
                {
                    "key": f"pr:{pr_num}:stage6:{impl_key_sha}",
                    "work_unit": work_unit,
                    "stage": "stage6",
                    "runner": "antigravity",
                    "pr_number": pr_num,
                    "spec_path": spec_path,
                    "head_ref": head_ref,
                    "worktree": wt,
                    "reason": f"PR #{pr_num} cleared review at {impl_key_sha}; ready for Stage 6 Verifier (Google)",
                    "prompt": (
                        f"Use the pipeline-conductor skill. PR #{pr_num} ({head_ref}, {spec_path}) "
                        f"cleared review at {head_sha}. Move card to Verify and dispatch a fresh Stage 6 "
                        f"Verifier (Google / gemini-4-neon-medium) thread in {wt} using pipeline-verifier."
                    ),
                }
            )
            continue

        # 3f. Verifier commit landed -> ready to approve OR failed verification
        if has_impl and last_role == "verifier":
            if core_ci_green and gate_green:
                triggers.append(
                    {
                        "key": f"pr:{pr_num}:ready-to-approve:{head_sha}",
                        "work_unit": work_unit,
                        "stage": "stage7-ready",
                        "runner": "antigravity",
                        "pr_number": pr_num,
                        "spec_path": spec_path,
                        "head_ref": head_ref,
                        "worktree": wt,
                        "reason": f"PR #{pr_num} verified and all checks green at {head_sha}",
                        "prompt": (
                            f"Use the pipeline-conductor skill. PR #{pr_num} ({head_ref}, {spec_path}) "
                            f"passed Stage 6 verification and all CI + pipeline-gate checks at {head_sha}. "
                            f"Ensure branch is up to date with origin/main, enable auto-merge if not already "
                            f"enabled, and notify the owner ({OWNER}) that it is ready for final approval."
                        ),
                    }
                )
            elif checks.get("pipeline-gate") == "FAILURE":
                triggers.append(
                    {
                        "key": f"pr:{pr_num}:verify-failed:{head_sha}",
                        "work_unit": work_unit,
                        "stage": "stage6-failed",
                        "runner": "antigravity",
                        "pr_number": pr_num,
                        "spec_path": spec_path,
                        "head_ref": head_ref,
                        "worktree": wt,
                        "reason": f"PR #{pr_num} verification or pipeline-gate failed at {head_sha}",
                        "prompt": (
                            f"Use the pipeline-conductor skill. PR #{pr_num} ({head_ref}, {spec_path}) "
                            f"failed pipeline-gate after Stage 6 verification at {head_sha}. Inspect the "
                            f"verification report; if a criterion is FAIL, send it to the Implementer (subject "
                            f"to the 2-round escalation cap) and then back through Stage 5 and Stage 6."
                        ),
                    }
                )

    return triggers


def prune_active_slots(
    active: dict[str, dict[str, Any]],
    current_trigger_keys: set[str],
    now: float | None = None,
    ttl_seconds: int = ACTIVE_TTL_SECONDS,
) -> dict[str, dict[str, Any]]:
    """Remove active slots whose work unit has moved to a new stage key or expired TTL."""
    ts = time.time() if now is None else now
    kept: dict[str, dict[str, Any]] = {}
    for unit, info in (active or {}).items():
        started = float(info.get("started_epoch") or 0)
        key = str(info.get("key") or "")
        # If the trigger key is no longer pending (PR advanced!) or TTL elapsed, free the slot.
        if key not in current_trigger_keys:
            continue
        if (ts - started) >= ttl_seconds:
            continue
        kept[unit] = info
    return kept


def select_batch_for_dispatch(
    triggers: list[dict[str, Any]],
    dispatched: dict[str, Any],
    active: dict[str, dict[str, Any]],
    max_concurrent: int = MAX_CONCURRENT,
) -> list[dict[str, Any]]:
    """Pick up to `max_concurrent` triggers across distinct work units."""
    selected: list[dict[str, Any]] = []
    busy_units = set(active.keys())
    available_slots = max(0, max_concurrent - len(busy_units))
    if available_slots == 0:
        return selected

    for trig in triggers:
        if len(selected) >= available_slots:
            break
        if trig["key"] in dispatched:
            continue
        unit = trig["work_unit"]
        if unit in busy_units:
            continue
        busy_units.add(unit)
        selected.append(trig)
    return selected


def ensure_worktree_synced(wt: str, head_ref: str) -> None:
    """Ensure the issue worktree exists and matches origin/<head_ref> for OpenRouter review."""
    wt_path = Path(wt)
    if wt_path.is_dir():
        run_cmd(["git", "fetch", "origin", head_ref], cwd=wt)
        run_cmd(["git", "checkout", head_ref], cwd=wt)
        run_cmd(["git", "pull", "--ff-only", "origin", head_ref], cwd=wt)
        return
    run_cmd(["git", "fetch", "origin", head_ref], cwd=BASE_REPO)
    proc = run_cmd(
        ["git", "worktree", "add", "-B", head_ref, wt, f"origin/{head_ref}"],
        cwd=BASE_REPO,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git worktree add failed for {wt}: {proc.stderr.strip()}")


def dispatch_trigger(trigger: dict[str, Any], backend: str, dry_run: bool) -> bool:
    runner = trigger.get("runner", "antigravity")
    if dry_run:
        print(
            f"[dry-run] WOULD DISPATCH ({trigger['key']}, runner={runner}, unit={trigger['work_unit']}): "
            f"{trigger['reason']}"
        )
        if runner == "openrouter":
            print(
                f"          cmd: python3 {OPENROUTER_SCRIPT} --provider openrouter --pr {trigger['pr_number']} "
                f"--worktree {trigger['worktree']} --spec {trigger['spec_path']} --model {OPENROUTER_MODEL}"
            )
            print("          fallback: antigravity (gemini-4-hydrogen-high)")
        else:
            print(f"          prompt: {trigger['prompt']}")
        return True

    # Run fast deterministic pre-review gate (JS syntax + ruff + mypy) before Stage 5 LLM spend
    if (
        trigger.get("stage") == "stage5"
        and PRE_REVIEW_GATE_ENABLED
        and Path(PRE_REVIEW_GATE_SCRIPT).is_file()
        and trigger.get("worktree")
    ):
        ensure_worktree_synced(trigger["worktree"], trigger["head_ref"])
        gproc = run_cmd(
            [
                sys.executable,
                PRE_REVIEW_GATE_SCRIPT,
                "--worktree",
                trigger["worktree"],
                "--spec",
                trigger["spec_path"],
                "--skip-pytest",
            ],
            cwd=trigger["worktree"],
            timeout=90,
        )
        if gproc.returncode != 0:
            print(
                f"[pre-review-gate] BLOCKED Stage 5 for PR #{trigger['pr_number']}:\n{gproc.stdout.strip()}",
                file=sys.stderr,
            )
            return False

    if runner == "openrouter":
        ensure_worktree_synced(trigger["worktree"], trigger["head_ref"])
        cmd = [
            sys.executable,
            OPENROUTER_SCRIPT,
            "--provider",
            "openrouter",
            "--pr",
            str(trigger["pr_number"]),
            "--worktree",
            trigger["worktree"],
            "--spec",
            trigger["spec_path"],
            "--model",
            OPENROUTER_MODEL,
        ]
        print(f"[dispatch:openrouter] {trigger['key']} — {trigger['reason']}", flush=True)
        proc = run_cmd(cmd, cwd=trigger["worktree"], timeout=300)
        if proc.stdout.strip():
            print(proc.stdout.strip(), flush=True)
        if proc.returncode == 0:
            return True
        print(
            f"[warn] openrouter reviewer failed ({proc.returncode}): {proc.stderr.strip()}; "
            f"falling back to Antigravity (gemini-4-hydrogen-high)",
            file=sys.stderr,
            flush=True,
        )
        trigger["runner"] = "antigravity"
        trigger["reason"] = (
            f"OpenRouter Stage 5 failed ({proc.returncode}); fell back to Antigravity (gemini-4-hydrogen-high)"
        )

    if backend == "sidecar":
        cmd = ["agentapi", "new-conversation", "--", trigger["prompt"]]
    elif backend == "cli":
        cmd = [
            "agy",
            "-p",
            trigger["prompt"],
            "--sandbox",
            "--print-timeout",
            "20m",
        ]
    else:
        raise ValueError(f"Unknown backend: {backend}")

    print(f"[dispatch:{backend}] {trigger['key']} — {trigger['reason']}", flush=True)
    proc = run_cmd(cmd, cwd=BASE_REPO, timeout=1260 if backend == "cli" else 60)
    if proc.returncode != 0:
        print(
            f"[error] dispatch failed ({proc.returncode}): {proc.stderr.strip()}", file=sys.stderr
        )
        # If Stage 5 Antigravity dispatch fails and OpenRouter is configured, fall back to OpenRouter.
        if (
            trigger.get("stage") == "stage5"
            and runner == "antigravity"
            and os.environ.get("OPENROUTER_API_KEY", "").strip()
            and trigger.get("worktree")
        ):
            print(
                "[warn] Antigravity Stage 5 dispatch failed; falling back to OpenRouter",
                file=sys.stderr,
                flush=True,
            )
            ensure_worktree_synced(trigger["worktree"], trigger["head_ref"])
            or_cmd = [
                sys.executable,
                OPENROUTER_SCRIPT,
                "--provider",
                "openrouter",
                "--pr",
                str(trigger["pr_number"]),
                "--worktree",
                trigger["worktree"],
                "--spec",
                trigger["spec_path"],
                "--model",
                OPENROUTER_MODEL,
            ]
            or_proc = run_cmd(or_cmd, cwd=trigger["worktree"], timeout=300)
            if or_proc.stdout.strip():
                print(or_proc.stdout.strip(), flush=True)
            if or_proc.returncode == 0:
                trigger["runner"] = "openrouter"
                return True
            print(
                f"[error] openrouter fallback failed ({or_proc.returncode}): {or_proc.stderr.strip()}",
                file=sys.stderr,
            )
        return False
    if proc.stderr.strip():
        print(f"[stderr] {proc.stderr.strip()}", file=sys.stderr)
    return True


STAGE_PRIORITY: dict[str, int] = {
    "stage7-ready": 0,
    "stage6-failed": 1,
    "stage6": 2,
    "stage5": 3,
    "stage4-fix": 4,
    "stage4": 5,
    "stage3": 6,
    "no-spec": 7,
    "stage2": 8,
}


def prioritize_triggers(triggers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order triggers so open PRs closest to merge finish before starting new specs."""
    return sorted(triggers, key=lambda t: STAGE_PRIORITY.get(str(t.get("stage", "")), 99))


def filter_batch_by_gemini_quota(
    batch: list[dict[str, Any]],
    gemini_quota_pct: float | None,
    min_quota_pct: float = GEMINI_MIN_QUOTA_PCT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Pause Antigravity dispatches when Gemini quota is below threshold.

    OpenRouter Stage 5 triggers consume zero Gemini quota and always pass
    through. Returns (allowed, paused).
    """
    if gemini_quota_pct is None or gemini_quota_pct >= min_quota_pct:
        return (list(batch), [])
    allowed: list[dict[str, Any]] = []
    paused: list[dict[str, Any]] = []
    for trig in batch:
        if trig.get("runner", "antigravity") == "openrouter":
            allowed.append(trig)
        else:
            paused.append(trig)
    return (allowed, paused)


def poll_once(
    backend: str,
    dry_run: bool,
    max_concurrent: int = MAX_CONCURRENT,
    stage5_mode: str = STAGE5_MODE,
    quota_snapshot_fn: Callable[[], tuple[float | None, float | None]] = check_quota_snapshot,
) -> tuple[int, bool]:
    """Run one poll cycle. Returns (dispatched_count, should_fast_chain)."""
    state = load_state()
    spec_issues = fetch_spec_column_issues(state)
    open_issues = fetch_open_issues_rest(state)
    open_prs = fetch_open_prs_rest(state)

    cached_snap: list[tuple[float | None, float | None]] = []

    def get_snapshot() -> tuple[float | None, float | None]:
        if not cached_snap:
            cached_snap.append(quota_snapshot_fn())
        return cached_snap[0]

    triggers = evaluate_triggers(
        spec_issues,
        open_issues,
        open_prs,
        gemini_quota_checker=lambda: get_snapshot()[1],
        stage5_mode=stage5_mode,
    )
    triggers = prioritize_triggers(triggers)
    current_keys = {t["key"] for t in triggers}
    state["active"] = prune_active_slots(state.get("active") or {}, current_keys)

    batch = select_batch_for_dispatch(
        triggers,
        dispatched=state["dispatched"],
        active=state["active"],
        max_concurrent=max_concurrent,
    )
    if batch and any(t.get("runner", "antigravity") == "antigravity" for t in batch):
        _, gemini_pct = get_snapshot()
        batch, paused = filter_batch_by_gemini_quota(batch, gemini_pct)
        if paused:
            keys_str = ", ".join(t["key"] for t in paused)
            print(
                f"[quota-guard] Gemini quota low ({gemini_pct:.1f}% < {GEMINI_MIN_QUOTA_PCT:.0f}%); "
                f"pausing Antigravity dispatch ({keys_str}) until quota resets.",
                file=sys.stderr,
                flush=True,
            )

    if not batch:
        if not dry_run:
            save_state(state)
        return (0, False)

    dispatched_count = 0
    synchronous_completed = False

    if dry_run or len(batch) == 1:
        results = [
            (trig, dispatch_trigger(trig, backend=backend, dry_run=dry_run)) for trig in batch
        ]
    else:
        results = []
        with ThreadPoolExecutor(max_workers=min(max_concurrent, len(batch))) as pool:
            fut_map = {
                pool.submit(dispatch_trigger, trig, backend, dry_run): trig for trig in batch
            }
            for fut in as_completed(fut_map):
                trig = fut_map[fut]
                try:
                    ok = fut.result()
                except Exception as exc:
                    print(f"[error] worker exception for {trig['key']}: {exc}", file=sys.stderr)
                    ok = False
                results.append((trig, ok))

    now_epoch = time.time()
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_epoch))
    for trig, ok in results:
        if not ok:
            continue
        dispatched_count += 1
        if not dry_run:
            state["dispatched"][trig["key"]] = {
                "reason": trig["reason"],
                "runner": trig.get("runner", "antigravity"),
                "dispatched_at": now_iso,
            }
            # In sidecar mode, agentapi returns immediately so hold the active slot until PR advances/TTL.
            # In cli/openrouter mode, the process already finished so release the slot and fast-chain.
            if backend == "sidecar" and trig.get("runner") != "openrouter":
                state["active"][trig["work_unit"]] = {
                    "key": trig["key"],
                    "started_epoch": now_epoch,
                }
            else:
                state["active"].pop(trig["work_unit"], None)
                synchronous_completed = True

    if not dry_run:
        save_state(state)
    return (dispatched_count, synchronous_completed)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Hinds Finance Dashboard zero-token Conductor poller (v2: parallel + Hydrogen High primary / OpenRouter fallback)"
    )
    parser.add_argument("--backend", choices=("sidecar", "cli"), default="sidecar")
    parser.add_argument("--max-concurrent", type=int, default=MAX_CONCURRENT)
    parser.add_argument(
        "--stage5-mode",
        choices=("auto", "openrouter", "antigravity"),
        default=STAGE5_MODE if STAGE5_MODE in ("auto", "openrouter", "antigravity") else "auto",
    )
    parser.add_argument("--once", action="store_true", help="Poll once and exit")
    parser.add_argument("--dry-run", action="store_true", help="Print triggers without dispatching")
    args = parser.parse_args()

    if args.once:
        poll_once(
            backend=args.backend,
            dry_run=args.dry_run,
            max_concurrent=max(1, args.max_concurrent),
            stage5_mode=args.stage5_mode,
        )
        return 0

    print(
        f"[hinds-conductor v2] Watching {REPO} every {POLL_INTERVAL}s "
        f"(backend={args.backend}, max_concurrent={args.max_concurrent}, "
        f"stage5_mode={args.stage5_mode}, gemini_min_quota={GEMINI_MIN_QUOTA_PCT:.0f}%, dry_run={args.dry_run})",
        flush=True,
    )
    while True:
        sleep_for = POLL_INTERVAL
        try:
            count, fast_chain = poll_once(
                backend=args.backend,
                dry_run=args.dry_run,
                max_concurrent=max(1, args.max_concurrent),
                stage5_mode=args.stage5_mode,
            )
            if count > 0 and fast_chain:
                sleep_for = CHAIN_POLL_DELAY
        except Exception as exc:
            print(f"[error] poll cycle failed: {exc}", file=sys.stderr, flush=True)
        time.sleep(sleep_for)


if __name__ == "__main__":
    raise SystemExit(main())
