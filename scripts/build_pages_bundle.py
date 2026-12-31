"""Build a strictly allowlisted static GitHub Pages bundle (pure Python stdlib)."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path


REQUIRED_ROOT_FILES: tuple[str, ...] = (
    "index.html",
    "help.html",
    "privacy.html",
    "terms.html",
    "thank-you.html",
    "404.html",
    "CNAME",
    "manifest.json",
    "robots.txt",
    "sitemap.xml",
    "sw.js",
    "styles.css",
    "app.js",
    "favicon.svg",
    "favicon.ico",
    "favicon-16x16.png",
    "favicon-32x32.png",
    "apple-touch-icon.png",
    "android-chrome-192x192.png",
    "android-chrome-512x512.png",
    "og-image.png",
    "og-image.webp",
)

OPTIONAL_ROOT_FILES: tuple[str, ...] = (
    "og-image.jpg",
)

FORBIDDEN_TOP_LEVEL: frozenset[str] = frozenset({
    "private_assistant",
    "workers",
    "tests",
    "scratch",
    "docs",
    "scripts",
    "aegis",
    "proofledger",
    "intel_desk",
    "data",
    "briefs",
    ".git",
    ".github",
    ".githooks",
    ".agents",
    ".gemini",
    ".env",
    ".env.example",
    "cortex_server.py",
    "cortex_bot.py",
    "markets_watchlist.json",
    "alerts_config.json",
    "alerts_config.example.json",
    "alerts_topics.json",
    "BUILD.md",
    "PROGRESS.md",
    "AGENTS.md",
    "GEMINI.md",
    "HARNESS.md",
    "RELEASE_NOTES.md",
    "README.md",
    "firebase.json",
    "requirements.txt",
    "requirements-dev.txt",
})

FORBIDDEN_SUFFIXES: tuple[str, ...] = (".py", ".pyc", ".db", ".sqlite", ".sqlite3", ".ps1", ".bat", ".toml")


def audit_bundle(out_dir: Path) -> list[str]:
    """Fail-closed audit ensuring no backend, internal, secret, or test files leaked into the bundle."""
    violations: list[str] = []
    for child in out_dir.iterdir():
        if child.name in FORBIDDEN_TOP_LEVEL or child.name.startswith(".env"):
            violations.append(f"Forbidden top-level entry in bundle: {child.name}")
    for path in out_dir.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(out_dir).as_posix()
        name = path.name.lower()
        if name == ".env" or name.startswith(".env."):
            violations.append(f"Forbidden env file in bundle: {rel}")
        elif name.endswith(FORBIDDEN_SUFFIXES):
            violations.append(f"Forbidden file extension in bundle: {rel}")
        elif "__pycache__" in path.parts:
            violations.append(f"Forbidden __pycache__ file in bundle: {rel}")
    return violations


def build_bundle(repo_root: Path, out_dir: Path) -> int:
    """Copy strictly allowlisted public site assets into out_dir and audit the output."""
    repo_root = repo_root.resolve()
    out_dir = out_dir.resolve()
    if out_dir == repo_root or repo_root in out_dir.parents and out_dir.name not in ("_site", "dist", "public"):
        # Allow any external tempdir or dedicated _site/dist/public build folder
        pass
    if out_dir == repo_root:
        raise ValueError("Output directory must not be the repository root.")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    copied = 0
    for rel in REQUIRED_ROOT_FILES:
        src = repo_root / rel
        if not src.is_file():
            raise FileNotFoundError(f"Required public asset missing: {rel}")
        shutil.copy2(src, out_dir / rel)
        copied += 1

    for rel in OPTIONAL_ROOT_FILES:
        src = repo_root / rel
        if src.is_file():
            shutil.copy2(src, out_dir / rel)
            copied += 1

    # Copy only JavaScript files under src/
    src_root = repo_root / "src"
    if not src_root.is_dir():
        raise FileNotFoundError("Required directory missing: src/")
    for item in sorted(src_root.rglob("*.js")):
        if "__pycache__" in item.parts:
            continue
        rel = item.relative_to(repo_root)
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dest)
        copied += 1

    # Copy static showcase/site/ assets preserving /showcase/site/ URL
    showcase_root = repo_root / "showcase" / "site"
    if not showcase_root.is_dir():
        raise FileNotFoundError("Required directory missing: showcase/site/")
    for item in sorted(showcase_root.rglob("*")):
        if not item.is_file() or "__pycache__" in item.parts or item.name.startswith("."):
            continue
        rel = item.relative_to(repo_root)
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dest)
        copied += 1

    violations = audit_bundle(out_dir)
    if violations:
        raise RuntimeError("Bundle audit failed:\n" + "\n".join(f"  - {v}" for v in violations))

    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build allowlisted GitHub Pages static bundle.")
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Repository root path.",
    )
    parser.add_argument(
        "--out",
        default="_site",
        help="Output directory for the static Pages bundle (default: _site).",
    )
    args = parser.parse_args(argv)
    count = build_bundle(Path(args.repo_root), Path(args.out))
    print(f"Built allowlisted Pages bundle in {Path(args.out)} ({count} files, 0 violations).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
