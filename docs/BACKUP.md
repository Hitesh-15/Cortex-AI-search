# Encrypted Backup Guide (Optional — OFF by Default)

Cortex stores all personal data (SQLite database, chat threads, notes, email summaries, holdings, and your local `Cortex-Vault` documents) **only on your laptop's local drive**. There is **zero** automatic cloud sync, OneDrive API, M365 Copilot, or Google Drive integration in Cortex.

If you want an **off-site disaster backup** of your laptop files without exposing plaintext documents to the cloud, use **Cryptomator** + **OneDrive** manually (completely optional and OFF by default):

---

## 1. Install Cryptomator (Client-Side Zero-Knowledge Encryption)
1. Download Cryptomator (`https://cryptomator.org/`) on Windows.
2. Create a new **Cryptomator Vault** inside your OneDrive folder (e.g., `OneDrive\EncryptedBackups\CortexVault`).
3. Choose a strong passphrase and store a recovery key offline.

## 2. Back Up Your Local Folders into the Encrypted Vault
1. Unlock the Cryptomator virtual drive (e.g., `Z:\`).
2. Copy (or schedule a local Windows Robocopy task while unlocked) into `Z:\CortexBackup\`:
   - `Documents\Cortex-Vault` (your personal PDFs/DOCX/notes)
   - `Cortex-AI-search\data\cortex_private.db` (copy while Cortex server is stopped or use SQLite online backup)
3. **Lock** the Cryptomator vault when done.

OneDrive only ever sees opaque encrypted Cryptomator blocks — never readable documents, emails, or financial holdings.
