"""Zero-dependency pre-commit hygiene check blocking .env files, live-looking keys, and personal emails.

Requires only Python 3.11+ (CI: 3.12, local laptop: 3.14) standard library and native Git (core.hooksPath=.githooks).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, Mapping, Sequence


FORBIDDEN_EXACT_BASENAMES: frozenset[str] = frozenset({
    ".env",
    ".env.local",
    ".env.prod",
    ".env.production",
    ".env.secret",
    "cortex_private.db",
})

FORBIDDEN_DB_SUFFIXES: tuple[str, ...] = (".db", ".sqlite", ".sqlite3")

ALLOWED_ENV_TEMPLATES: frozenset[str] = frozenset({".env.example", ".env.template"})

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OpenRouter API key", re.compile(r"sk-or-[A-Za-z0-9_-]{12,}")),
    ("Secret sk-* API key", re.compile(r"(?<![A-Za-z0-9_-])sk-(?!or-)[A-Za-z0-9]{20,}")),
    ("Google AIza API key", re.compile(r"AIza[0-9A-Za-z_-]{20,}")),
    ("GitHub personal token", re.compile(r"(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("Slack API token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("AWS access key ID", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----")),
    ("Discord webhook URL", re.compile(r"https://discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]{8,}")),
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

PERSONAL_DOMAINS: frozenset[str] = frozenset({
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "icloud.com",
    "live.com",
})

SAFE_EMAIL_DOMAINS: frozenset[str] = frozenset({
    "users.noreply.github.com",
    "example.com",
    "example.net",
    "example.org",
    "cortex-research.org",
    "cortex.local",
    "system.gserviceaccount.com",
})

BLOCKED_INTERNAL_DOMAINS: frozenset[str] = frozenset({
    "".join(("nexus", ".", "ai")),
})

BLOCKED_DOMAIN_RE = re.compile(
    r"\b" + re.escape("".join(("nexus", ".", "ai"))) + r"\b",
    re.IGNORECASE,
)

LEGACY_TAILNET_TOKEN_RE = re.compile(
    re.escape("".join(("tail", "2c7788"))),
    re.IGNORECASE,
)

ALLOWED_TAILNET_HOSTS: frozenset[str] = frozenset({
    "example-tailnet.ts.net",
    "machine.example.ts.net",
})


EXAMPLE_TAILNET_SUFFIX: str = "." + ".".join(("example", "ts", "net"))


def is_allowed_example_tailnet_host(host: str) -> bool:
    """Allow only explicit example *.ts.net placeholder hosts in tracked files."""
    low = host.strip().lower()
    return low in ALLOWED_TAILNET_HOSTS or low.endswith(EXAMPLE_TAILNET_SUFFIX)

TAILNET_HOST_RE = re.compile(
    r"(?<![*])(?:\b[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+ts\.net\b",
    re.IGNORECASE,
)

RULE8_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Rule-8 term (abbr)", re.compile(r"\b" + "".join(("m", "d", "m")) + r"\b", re.IGNORECASE)),
    (
        "Rule-8 term (expanded platform phrase)",
        re.compile(r"\b" + r"\s+".join(("mobile", "device", "management")) + r"\b", re.IGNORECASE),
    ),
    ("Rule-8 term (fleet phrase)", re.compile(r"\b" + r"\s+".join(("device", "fleets?")) + r"\b", re.IGNORECASE)),
    ("Rule-8 term (OS enterprise phrase)", re.compile(r"\b" + r"\s+".join(("android", "enterprise")) + r"\b", re.IGNORECASE)),
    ("Rule-8 term (scale metric)", re.compile(r"\b" + "".join(("750", "k")) + r"\b", re.IGNORECASE)),
    ("Rule-8 term (employer name)", re.compile(r"\b" + r"\s+".join(("social", "mobile")) + r"\b", re.IGNORECASE)),
    ("Rule-8 term (product mark)", re.compile(r"\b" + "".join(("n", "e", "x", "a")) + r"\b", re.IGNORECASE)),
)

SYNTHETIC_TEST_MARKERS: tuple[str, ...] = (
    "dummy",
    "testkey",
    "abcdef",
    "999888",
    "replace_token",
    "replace_id",
    "secret_token_never_leak",
    "secret_webhook_token",
    "webhooks/111/secret222",
    "mock_hook",
    "mock_token",
    "mock_score",
    "should-be-deleted",
    "demo-redacted",
    "never_leak",
    "placeholder",
)


def _mask_secret(raw: str) -> str:
    s = raw.strip()
    if len(s) <= 8:
        return "***REDACTED***"
    return f"{s[:4]}...{s[-4:]}"


def _mask_email(addr: str) -> str:
    user, _, domain = addr.strip().partition("@")
    prefix = (user[:2] + "***") if len(user) > 2 else "***"
    return f"{prefix}@{domain}"


def load_blocked_emails(repo_root: Path, env: Mapping[str, str] | None = None) -> set[str]:
    """Load personal email addresses dynamically from untracked local .env or env vars."""
    blocked: set[str] = set()
    eff_env = env if env is not None else os.environ
    for key in ("ADMIN_EMAIL", "SEC_USER_AGENT_EMAIL", "CORTEX_BLOCKED_EMAILS"):
        raw = str(eff_env.get(key) or "")
        for part in raw.split(","):
            cand = part.strip().lower()
            if "@" in cand and not cand.endswith("@example.com"):
                blocked.add(cand)

    dotenv = repo_root / ".env"
    if dotenv.exists() and dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            if k.strip() in ("ADMIN_EMAIL", "SEC_USER_AGENT_EMAIL", "CORTEX_BLOCKED_EMAILS"):
                for part in v.strip().strip('"').strip("'").split(","):
                    cand = part.strip().lower()
                    if "@" in cand and not cand.endswith("@example.com"):
                        blocked.add(cand)
    return blocked


def _normalize_rel_path(raw: str) -> str:
    norm = raw.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def load_allowlist(repo_root: Path, filename: str = ".hygiene-allowlist") -> set[str]:
    """Load optional repo-relative allowlist paths for Rule-8/tailnet hygiene checks."""
    allowlist_file = repo_root / filename
    if not allowlist_file.exists() or not allowlist_file.is_file():
        return set()
    entries: set[str] = set()
    for raw in allowlist_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        clean = _normalize_rel_path(raw.split("#", 1)[0])
        if clean:
            entries.add(clean)
    return entries


def _is_test_file(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lower()
    name = norm.rsplit("/", 1)[-1]
    return norm.startswith("tests/") or name.startswith("test_")


def _is_personal_email(email: str, blocked_emails: set[str]) -> bool:
    low = email.strip().lower()
    if not low or "@" not in low:
        return False
    _, _, domain = low.partition("@")
    if domain in SAFE_EMAIL_DOMAINS:
        return False
    if low in blocked_emails:
        return True
    return domain in PERSONAL_DOMAINS


def _parse_staged_added_lines(diff_text: str) -> list[tuple[str, str]]:
    """Parse `git diff --cached -U0` into `(file_path, added_line)` pairs."""
    pairs: list[tuple[str, str]] = []
    cur_file = ""
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:].strip()
        elif line.startswith("+") and not line.startswith("+++"):
            if cur_file:
                pairs.append((cur_file, line[1:]))
    return pairs


def check_staged_changes(
    *,
    staged_files: Sequence[str],
    staged_diff_text: str,
    git_user_email: str = "",
    blocked_emails: Iterable[str] = (),
    allowlist_paths: Iterable[str] = (),
) -> list[str]:
    """Return human-readable blocking violations for staged files, added lines, and git author email."""
    violations: list[str] = []
    blocked_set = {e.strip().lower() for e in blocked_emails if e and "@" in e}
    allow_set = {_normalize_rel_path(p) for p in allowlist_paths if p and p.strip()}

    # 1. Check git commit author email (personal domains, .env blocked list, internal domains)
    author_email = git_user_email.strip().lower()
    _, _, author_domain = author_email.partition("@")
    if author_domain in BLOCKED_INTERNAL_DOMAINS:
        violations.append(
            f"Blocked internal git user.email (`{_mask_email(author_email)}`). "
            "Set GitHub noreply email: git config user.email \"13958851+Hitesh-15@users.noreply.github.com\""
        )
    elif _is_personal_email(author_email, blocked_set):
        violations.append(
            f"Personal git user.email blocked (`{_mask_email(author_email)}`). "
            "Set GitHub noreply email: git config user.email \"13958851+Hitesh-15@users.noreply.github.com\""
        )

    # 2. Check staged filenames (.env*, SQLite DBs, blocked tailnet/Rule-8 filenames)
    for rel in staged_files:
        norm = _normalize_rel_path(rel)
        base = norm.rsplit("/", 1)[-1].lower()
        if base in ALLOWED_ENV_TEMPLATES:
            continue
        if base in FORBIDDEN_EXACT_BASENAMES or base.startswith(".env."):
            violations.append(f"Blocked forbidden secret/env file in commit: `{norm}`")
        elif base.endswith(FORBIDDEN_DB_SUFFIXES):
            violations.append(f"Blocked SQLite database binary in commit: `{norm}`")
        elif norm not in allow_set:
            if LEGACY_TAILNET_TOKEN_RE.search(norm):
                violations.append(f"Blocked legacy tailnet identifier in filename: `{norm}`")
            for label, rx in RULE8_PATTERNS:
                if rx.search(norm.replace("-", " ").replace("_", " ")):
                    violations.append(f"Blocked {label} in filename `{norm}`")

    # 3. Scan staged added lines for live-looking API keys, personal emails, internal domains, tailnets, and Rule-8 terms
    for rel_path, line in _parse_staged_added_lines(staged_diff_text):
        norm_rel = _normalize_rel_path(rel_path)
        low_line = line.lower()
        in_test = _is_test_file(norm_rel)

        for label, rx in SECRET_PATTERNS:
            for match in rx.finditer(line):
                has_synthetic_marker = any(marker in low_line for marker in SYNTHETIC_TEST_MARKERS)
                if in_test and has_synthetic_marker:
                    continue
                violations.append(
                    f"Blocked {label} ({_mask_secret(match.group(0))}) in staged file `{norm_rel}`"
                )

        if not in_test:
            for email_match in EMAIL_RE.findall(line):
                if _is_personal_email(email_match, blocked_set):
                    violations.append(
                        f"Blocked personal email ({_mask_email(email_match)}) in staged file `{norm_rel}`"
                    )

        if norm_rel in allow_set:
            continue

        if BLOCKED_DOMAIN_RE.search(line):
            violations.append(f"Blocked internal domain reference in staged file `{norm_rel}`")

        if LEGACY_TAILNET_TOKEN_RE.search(line):
            violations.append(f"Blocked legacy tailnet identifier in staged file `{norm_rel}`")

        for host_match in TAILNET_HOST_RE.finditer(line):
            host = host_match.group(0).lower()
            if not is_allowed_example_tailnet_host(host):
                violations.append(
                    f"Blocked non-placeholder Tailscale hostname (`{host}`) in staged file `{norm_rel}`"
                )

        for label, rx in RULE8_PATTERNS:
            if rx.search(line):
                violations.append(f"Blocked {label} in staged file `{norm_rel}`")

    return violations


def _git_stdout(repo_root: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        return ""
    return res.stdout


BINARY_EXTENSIONS: frozenset[str] = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".bmp", ".pdf",
    ".woff", ".woff2", ".ttf", ".eot", ".zip", ".gz", ".tar", ".pptx",
})


def check_all_tracked_files(
    repo_root: Path,
    *,
    blocked_emails: Iterable[str] = (),
    allowlist_paths: Iterable[str] = (),
) -> list[str]:
    """Scan all git-tracked files using the same privacy, secret, tailnet, and Rule-8 rules."""
    raw = _git_stdout(repo_root, "ls-files")
    tracked = [line.strip() for line in raw.splitlines() if line.strip()]
    diff_chunks: list[str] = []
    for rel in tracked:
        norm = _normalize_rel_path(rel)
        if Path(norm).suffix.lower() in BINARY_EXTENSIONS:
            continue
        file_path = repo_root / norm
        if not file_path.is_file():
            continue
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        lines = [f"+{ln}" for ln in text.splitlines()]
        diff_chunks.append(f"+++ b/{norm}\n" + "\n".join(lines))
    return check_staged_changes(
        staged_files=tracked,
        staged_diff_text="\n".join(diff_chunks),
        git_user_email="",
        blocked_emails=blocked_emails,
        allowlist_paths=allowlist_paths,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-dependency pre-commit hygiene check.")
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Git repository root to inspect (defaults to script parent repo).",
    )
    parser.add_argument(
        "--all-tracked",
        action="store_true",
        help="Scan all git-tracked files instead of only staged changes (used by CI).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    repo_root = Path(args.repo_root).resolve()
    blocked = load_blocked_emails(repo_root)
    allowlist = load_allowlist(repo_root)

    if args.all_tracked:
        violations = check_all_tracked_files(
            repo_root,
            blocked_emails=blocked,
            allowlist_paths=allowlist,
        )
    else:
        staged_raw = _git_stdout(repo_root, "diff", "--cached", "--name-only", "--diff-filter=ACMR")
        staged_files = [line.strip() for line in staged_raw.splitlines() if line.strip()]
        diff_text = _git_stdout(repo_root, "diff", "--cached", "-U0")
        user_email = _git_stdout(repo_root, "config", "--get", "user.email").strip()
        violations = check_staged_changes(
            staged_files=staged_files,
            staged_diff_text=diff_text,
            git_user_email=user_email,
            blocked_emails=blocked,
            allowlist_paths=allowlist,
        )
    if violations:
        print("PRE-COMMIT HYGIENE CHECK FAILED (Zero External Tools Needed):", file=sys.stderr)
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
