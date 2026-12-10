"""The browser must not read stored provider keys or call a provider directly."""

from __future__ import annotations

import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
KEY_NAMES = (
    "ambu_key_openrouter",
    "openrouter_api_key",
    "ambu_key_openai",
    "ambu_key_claude",
    "ambu_key_deepseek",
    "cortex_encrypted_vault_v1",
)


def _browser_sources():
    yield REPO_ROOT / "app.js"
    yield from (REPO_ROOT / "src").rglob("*.js")


class TestNoBrowserProviderKeys(unittest.TestCase):
    def test_app_and_src_only_purge_stored_keys_and_never_call_providers(self) -> None:
        offenders: list[str] = []
        for path in _browser_sources():
            text = path.read_text(encoding="utf-8")
            rel = path.relative_to(REPO_ROOT).as_posix()
            for lineno, line in enumerate(text.splitlines(), start=1):
                if "openrouter.ai" in line or "api.openai.com" in line or "api.anthropic.com" in line:
                    offenders.append(f"{rel}:{lineno}: provider fetch: {line.strip()}")
                for name in KEY_NAMES:
                    if name in line and "removeItem" not in line:
                        offenders.append(f"{rel}:{lineno}: key read: {line.strip()}")
        self.assertEqual(offenders, [], "Browser key or provider call remains:\n" + "\n".join(offenders))

    def test_settings_markup_has_no_key_field(self) -> None:
        html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('id="apiKeyInput"', html)
        self.assertNotIn('id="authSetupApiKey"', html)
        self.assertNotIn("sk-or-v1-", html)
