"""Check local HTML/SW/manifest asset references and required public files (pure stdlib)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path


REQUIRED_ROOT_PAGES: tuple[str, ...] = (
    "index.html",
    "help.html",
    "privacy.html",
    "terms.html",
    "thank-you.html",
    "404.html",
)

LAPTOP_ONLY_ROUTES: frozenset[str] = frozenset({"/health", "/scorecard"})


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        for k, v in attrs:
            if not v:
                continue
            attr = k.lower()
            if (t in ("a", "link") and attr == "href") or (t in ("script", "img", "source") and attr == "src"):
                self.refs.append((t, v.strip()))


def _is_external_or_special(ref: str) -> bool:
    low = ref.lower()
    return (
        not ref
        or ref.startswith("#")
        or ref.startswith("//")
        or low.startswith(("http://", "https://", "mailto:", "tel:", "data:", "javascript:"))
        or "{" in ref
    )


def _resolve_local_path(repo_root: Path, page_path: Path, ref: str) -> Path | None:
    clean = ref.split("#", 1)[0].split("?", 1)[0].strip()
    if not clean:
        return None
    if clean == "/":
        return repo_root / "index.html"
    if clean == "/help":
        return repo_root / "help.html"
    if clean in LAPTOP_ONLY_ROUTES:
        return None
    if clean.startswith("/"):
        return repo_root / clean.lstrip("/")
    cand = (page_path.parent / clean).resolve()
    if cand.is_dir():
        return cand / "index.html"
    return cand


def check_public_links(repo_root: Path) -> list[str]:
    repo_root = repo_root.resolve()
    errors: list[str] = []

    pages = [repo_root / p for p in REQUIRED_ROOT_PAGES]
    showcase_index = repo_root / "showcase" / "site" / "index.html"
    pages.append(showcase_index)

    for page in pages:
        if not page.is_file():
            errors.append(f"Missing required public page: {page.relative_to(repo_root).as_posix()}")
            continue
        parser = _LinkParser()
        parser.feed(page.read_text(encoding="utf-8", errors="replace"))
        for _tag, ref in parser.refs:
            if _is_external_or_special(ref):
                continue
            resolved = _resolve_local_path(repo_root, page, ref)
            if resolved is None:
                continue
            if not resolved.exists():
                rel_page = page.relative_to(repo_root).as_posix()
                errors.append(f"Broken local reference in {rel_page}: {ref}")

    sw_path = repo_root / "sw.js"
    if sw_path.is_file():
        sw_txt = sw_path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"APP_SHELL\s*=\s*\[([\s\S]*?)\]", sw_txt)
        if m:
            for item in re.findall(r"['\"]([^'\"]+)['\"]", m.group(1)):
                if item in ("./", "/"):
                    continue
                target = (repo_root / item.lstrip("./")).resolve()
                if not target.is_file():
                    errors.append(f"Missing sw.js APP_SHELL asset: {item}")
    else:
        errors.append("Missing required sw.js")

    manifest_path = repo_root / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for icon in manifest.get("icons", []):
            src = str(icon.get("src") or "").strip()
            if src and not _is_external_or_special(src):
                clean = src.split("?", 1)[0].lstrip("./")
                if not (repo_root / clean).is_file():
                    errors.append(f"Missing manifest.json icon: {src}")
    else:
        errors.append("Missing required manifest.json")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate public HTML/SW/manifest links and assets.")
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Repository root path.",
    )
    args = parser.parse_args(argv)
    errors = check_public_links(Path(args.repo_root))
    if errors:
        print("PUBLIC LINK CHECK FAILED:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    print("Public link & asset check passed (0 broken local references).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
