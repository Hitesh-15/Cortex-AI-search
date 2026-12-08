"""Unit tests for zero-dependency pre-commit hygiene hook ($0.00 offline)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.pre_commit_hygiene import check_staged_changes, load_blocked_emails


class PreCommitHygieneTest(unittest.TestCase):
    def test_blocks_dotenv_and_sqlite_files_but_allows_example(self) -> None:
        clean = check_staged_changes(
            staged_files=[".env.example", "README.md"],
            staged_diff_text="",
            git_user_email="13958851+Hitesh-15@users.noreply.github.com",
        )
        self.assertEqual(clean, [])

        bad = check_staged_changes(
            staged_files=[".env", ".env.local", "data/cortex_private.db"],
            staged_diff_text="",
            git_user_email="13958851+Hitesh-15@users.noreply.github.com",
        )
        self.assertEqual(len(bad), 3)
        self.assertTrue(any(".env" in msg for msg in bad))
        self.assertTrue(any("cortex_private.db" in msg for msg in bad))

    def test_blocks_real_looking_api_keys_and_allows_synthetic_test_fixtures(self) -> None:
        fake_prod_key = "sk-or-v1-" + ("9f8e7d6c5b4a" * 3)
        fake_google_key = "AIza" + ("B1C2D3E4F5G6H7I8J9K0" * 2)
        diff_prod = "\n".join([
            "+++ b/app.js",
            f'+const apiKey = "{fake_prod_key}";',
            f'+const backupKey = "{fake_google_key}";',
        ])
        bad = check_staged_changes(
            staged_files=["app.js"],
            staged_diff_text=diff_prod,
            git_user_email="13958851+Hitesh-15@users.noreply.github.com",
        )
        self.assertEqual(len(bad), 2)

        dummy_test_key = "sk-or-" + "v1-dummytestkeyplaceholder99"
        diff_test_dummy = "\n".join([
            "+++ b/tests/test_sample.py",
            f'+DUMMY_KEY = "{dummy_test_key}"',
        ])
        ok_test = check_staged_changes(
            staged_files=["tests/test_sample.py"],
            staged_diff_text=diff_test_dummy,
            git_user_email="13958851+Hitesh-15@users.noreply.github.com",
        )
        self.assertEqual(ok_test, [])

    def test_blocks_personal_emails_and_author_config_allows_noreply(self) -> None:
        bad_author = check_staged_changes(
            staged_files=["README.md"],
            staged_diff_text="+++ b/README.md\n+Clean line\n",
            git_user_email="fake-test-user-0000@gmail.com",  # Synthetic placeholder verifying gmail.com author block
        )
        self.assertEqual(len(bad_author), 1)
        self.assertIn("noreply.github.com", bad_author[0])

        bad_body = check_staged_changes(
            staged_files=["docs/note.md"],
            staged_diff_text="+++ b/docs/note.md\n+Email me at secondary.private@customdomain.org\n",
            git_user_email="13958851+Hitesh-15@users.noreply.github.com",
            blocked_emails={"secondary.private@customdomain.org"},
        )
        self.assertEqual(len(bad_body), 1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("SEC_USER_AGENT_EMAIL=alt.private@mailtest.org\n", encoding="utf-8")
            loaded = load_blocked_emails(root, env={})
            self.assertIn("alt.private@mailtest.org", loaded)

    def test_real_git_hook_execution_blocks_secret_in_temp_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Hitesh-15"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "13958851+Hitesh-15@users.noreply.github.com"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            bad_env = repo / ".env"
            bad_env.write_text("OPENROUTER_API_KEY=secret\n", encoding="utf-8")
            subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True, capture_output=True)

            script_path = Path(__file__).resolve().parent.parent / "scripts" / "pre_commit_hygiene.py"
            proc = subprocess.run(
                [sys.executable, str(script_path), "--repo-root", str(repo)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("PRE-COMMIT HYGIENE CHECK FAILED", proc.stderr)
            self.assertIn(".env", proc.stderr)


if __name__ == "__main__":
    unittest.main()
