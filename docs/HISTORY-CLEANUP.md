# Git History Cleanup Plan (PLAN ONLY — DO NOT EXECUTE WITHOUT EXPLICIT APPROVAL)

> **Status:** Unexecuted reference plan per independent review finding #8.  
> **Scope:** GitHub public repository `Hitesh-15/Cortex-AI-search`.

## Background

Although working-tree files on `main` (and `fix/security-review-hardening`) now enforce pre-commit hygiene rules (`scripts/pre_commit_hygiene.py`), older commits in the public git history still contain:
- Legacy employer-brand audit documentation (`docs/pre-review/...`) and related product/fleet terminology in historical commits.
- Legacy non-noreply author email addresses (personal email and historical work/domain author metadata).
- Historical real Tailscale (`*.ts.net`) node hostnames prior to `machine.example.ts.net` standardization.

---

## Option Comparison

| Criterion | Option (a): `git filter-repo` History Rewrite | Option (b): Clean Snapshot Recreate **(RECOMMENDED)** |
| :--- | :--- | :--- |
| **Mechanism** | Rewrites commit blobs/paths and author metadata in place, followed by deleting stale branches and force-pushing all refs. | Preserves old repo as a **PRIVATE** archive (`Cortex-AI-search-archive`), then initializes a brand-new public `Cortex-AI-search` repo from the single clean merged snapshot commit. |
| **Removes sensitive paths & strings from commits?** | Yes, if every path + replacement string + mailmap rule is specified completely. Easy to miss variants in old commit messages or diffs. | **100% guaranteed.** Zero historical blobs, diffs, or legacy author emails exist in the new public repository. |
| **Eliminates GitHub hidden PR refs (`refs/pull/*`)?** | **No.** GitHub retains read-only pull request head/merge refs (`refs/pull/*/head`, `refs/pull/*/merge`) server-side even after force-push unless GitHub Support purges cached views and refs. | **Yes.** Archiving/renaming the old repository privately removes all historical PR refs from public view immediately. |
| **Preserves stars / forks / old issue numbers?** | Yes (same repository object), though clones diverge and require hard reset. | Stars/forks stay on the private archive; public repo starts cleanly at commit #1. |
| **Operational risk** | Medium–High (incomplete string replacement leaves leaks; requires Support ticket for PR refs). | Low & deterministic (full local mirror backup + reversible private archive). |

**Recommendation:** **Option (b) Clean Snapshot Recreate** is strongly recommended for a public portfolio repository so zero historical diffs, legacy commit emails, or cached GitHub `refs/pull/*` refs remain reachable.

---

## Step-by-Step Execution Plan (When Explicitly Approved by Owner)

### Step 0: Full Mirror Backup (Mandatory Before Either Option)
Run outside the working checkout:
```powershell
git clone --mirror https://github.com/Hitesh-15/Cortex-AI-search.git C:\backups\Cortex-AI-search-mirror.git
```
Verify the mirror archive independently (`git --git-dir C:\backups\Cortex-AI-search-mirror.git fsck`).

---

### Recommended Path — Option (b): Clean Snapshot Recreate

1. **Merge & verify clean `main` locally first:**
   Ensure all security hardening PRs are merged into `main`, `scripts/pre_commit_hygiene.py` passes cleanly across all tracked files, and tests pass.
2. **Rename and privatize the existing GitHub repository (do NOT delete):**
   - On GitHub (`Settings -> General`), rename `Hitesh-15/Cortex-AI-search` to `Hitesh-15/Cortex-AI-search-archive`.
   - Change repository visibility to **Private** (retaining full commit/PR history for owner reference only).
   - Remove GitHub Pages custom domain binding (`ai.ambulkar.com`) from `Cortex-AI-search-archive` if still attached.
3. **Create a new public `Hitesh-15/Cortex-AI-search` repository from the clean merged snapshot:**
   ```powershell
   mkdir C:\clean-export\Cortex-AI-search
   # Copy clean working tree files from merged main (excluding .git, .env, data/, *.db, workers/.wrangler/)
   cd C:\clean-export\Cortex-AI-search
   git init -b main
   git config user.name "Hitesh-15"
   git config user.email "13958851+Hitesh-15@users.noreply.github.com"
   git add .
   git commit -m "chore: initial verified public snapshot (v7.4.13)"
   git log -1 --format="%an <%ae>"
   git remote add origin https://github.com/Hitesh-15/Cortex-AI-search.git
   git push -u origin main
   ```
4. **Re-link GitHub Pages for `ai.ambulkar.com`:**
   - Enable GitHub Pages from `main` / root on the new `Hitesh-15/Cortex-AI-search` repo.
   - Confirm `CNAME` (`ai.ambulkar.com`) is present and Enforce HTTPS is enabled.
   - Verify `.githooks/pre-commit` is re-enabled locally (`.\scripts\install_git_hooks.ps1`).
5. **Re-tag release cleanly (after verification):**
   Create annotated tag `v7.4.13` on the clean snapshot commit once owner approves.

---

### Alternative Path — Option (a): `git filter-repo` (Reference Only)
If keeping the exact GitHub repository object were ever required:
1. Complete **Step 0** mirror backup.
2. Install `git-filter-repo` and rewrite history on a bare mirror:
   - `--invert-paths` for removed legacy audit/doc paths.
   - `--replace-text` rules mapping any sensitive legacy strings/hostnames to `REDACTED` / `machine.example.ts.net`.
   - `--mailmap` rewriting all historical author/committer names and emails to `Hitesh-15 <13958851+Hitesh-15@users.noreply.github.com>`.
3. Delete stale remote feature branches (`git push origin --delete <branch>`) and force-push rewritten `main` + tags.
4. Contact **GitHub Support** to request garbage collection / purging of cached views and read-only `refs/pull/*` refs that survive force-push.
