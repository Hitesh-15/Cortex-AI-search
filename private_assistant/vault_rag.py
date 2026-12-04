"""Local-only Private Vault RAG with auto re-index, exact document+page citations, and hard cloud block."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any, Callable

from private_assistant.action_log import log_action
from private_assistant.db import _DB_LOCK, get_user_settings, utc_now_iso
from private_assistant.guardrails import format_error
from private_assistant.ollama_client import OllamaClient
from private_assistant.safety import assert_capability_allowed


TEXT_EXTS = {".txt", ".md", ".csv"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tiff"}
SUPPORTED_EXTS = TEXT_EXTS | {".docx", ".pdf"} | IMAGE_EXTS
LOCAL_VEC_DIM = 128
_STOPWORDS = frozenset({
    "the", "is", "are", "was", "were", "in", "on", "of", "to", "for", "and", "or",
    "what", "when", "who", "how", "why", "my", "your", "an", "at", "by", "be", "with",
})


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _tokenize(text: str) -> list[str]:
    return [tok for tok in re.findall(r"[a-z0-9]{2,}", (text or "").lower()) if tok not in _STOPWORDS]


def _local_hash_embedding(text: str, dim: int = LOCAL_VEC_DIM) -> list[float]:
    vec = [0.0] * dim
    tokens = _tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        idx = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).hexdigest(), 16) % dim
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _extract_docx_sections(path: Path) -> list[tuple[str, str]]:
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            return []
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for p in root.iter():
        if p.tag.endswith("}p"):
            texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    if not paragraphs:
        return []
    chunks: list[tuple[str, str]] = []
    step = 8
    for i in range(0, len(paragraphs), step):
        sec_num = (i // step) + 1
        chunks.append((f"section {sec_num}", "\n".join(paragraphs[i : i + step])))
    return chunks


def _extract_pdf_pages(path: Path) -> list[tuple[str, str]]:
    # Optional pypdf if present in environment
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(path))
        pages = []
        for idx, page in enumerate(reader.pages, 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append((f"page {idx}", txt))
        if pages:
            return pages
    except Exception:
        pass

    # Built-in pure-Python fallback extracting literal PDF text streams (supports uncompressed & FlateDecode)
    raw = path.read_bytes()
    texts: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, flags=re.DOTALL):
        stream_data = match.group(1)
        decoded_bytes = stream_data
        try:
            decoded_bytes = zlib.decompress(stream_data)
        except Exception:
            pass
        decoded_str = decoded_bytes.decode("latin-1", errors="ignore")
        parts = re.findall(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*(?:Tj|'|\"|TJ)", decoded_str)
        if not parts:
            parts = re.findall(r"\(([^()]{2,})\)", decoded_str)
        cleaned = " ".join(p.replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\") for p in parts).strip()
        if cleaned:
            texts.append(cleaned)

    if not texts:
        return []
    return [(f"page {idx}", t) for idx, t in enumerate(texts, 1)]


def _extract_text_chunks(path: Path) -> list[tuple[str, str]]:
    content = path.read_text(encoding="utf-8", errors="replace")
    lines = content.splitlines()
    if not lines:
        return []
    out: list[tuple[str, str]] = []
    step = 40
    for i in range(0, len(lines), step):
        start_ln = i + 1
        end_ln = min(len(lines), i + step)
        chunk_txt = "\n".join(lines[i:end_ln]).strip()
        if chunk_txt:
            out.append((f"lines {start_ln}-{end_ln}", chunk_txt))
    return out


def _extract_image_ocr(path: Path) -> tuple[list[tuple[str, str]], str | None]:
    tess = shutil.which("tesseract")
    if not tess:
        return [], "Local OCR binary `tesseract` not installed; skipped image without cloud calls."
    try:
        proc = subprocess.run([tess, str(path), "stdout"], capture_output=True, text=True, timeout=30)
        txt = (proc.stdout or "").strip()
        return ([("image OCR", txt)] if txt else []), None
    except Exception as exc:
        return [], f"Local OCR failed for `{path.name}`: {exc}"


def resolve_user_vault_dir(conn: sqlite3.Connection, user_id: str, default_vault_dir: Path) -> Path:
    settings = get_user_settings(conn, user_id)
    custom = (settings.get("vault_dir") or "").strip()
    if custom:
        return Path(os.path.expanduser(custom)).resolve()
    return default_vault_dir.resolve()


def _compute_embedding(ollama: OllamaClient | None, text: str, embed_model: str) -> tuple[list[float], str]:
    if ollama is not None:
        vec = ollama.embed(text, embed_model=embed_model)
        if vec:
            return vec, "ollama_embed"
    return _local_hash_embedding(text), "local_tfidf_hash"


def reindex_vault(
    conn: sqlite3.Connection,
    user_id: str,
    vault_dir: Path,
    ollama: OllamaClient | None = None,
    embed_model: str = "nomic-embed-text",
) -> dict[str, Any]:
    """Scan local vault folder and incrementally re-index added, modified, or removed files."""
    assert_capability_allowed("read")
    folder = Path(vault_dir)
    if not folder.exists():
        return {
            "ok": True,
            "vault_dir": str(folder),
            "indexed_files": 0,
            "updated_files": 0,
            "removed_files": 0,
            "warnings": [f"Vault folder does not exist yet: `{folder}`."],
        }

    existing_rows = {
        r["file_path"]: dict(r)
        for r in conn.execute("SELECT * FROM vault_files WHERE user_id = ?", (user_id,)).fetchall()
    }
    seen_paths: set[str] = set()
    updated_files = 0
    indexed_files = 0
    warnings: list[str] = []
    embed_backend = "local_tfidf_hash"

    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext not in SUPPORTED_EXTS:
            continue
        rel = str(p.relative_to(folder)).replace("\\", "/")
        seen_paths.add(rel)
        stat = p.stat()
        mtime = float(stat.st_mtime)
        prev = existing_rows.get(rel)
        if prev and abs(float(prev["mtime"]) - mtime) < 1e-6:
            indexed_files += 1
            continue
        sha = _sha256_file(p)
        if prev and prev["sha256"] == sha:
            with _DB_LOCK:
                conn.execute("UPDATE vault_files SET mtime = ? WHERE user_id = ? AND file_path = ?", (mtime, user_id, rel))
                conn.commit()
            indexed_files += 1
            continue

        chunks: list[tuple[str, str]] = []
        if ext in TEXT_EXTS:
            chunks = _extract_text_chunks(p)
        elif ext == ".docx":
            chunks = _extract_docx_sections(p)
        elif ext == ".pdf":
            chunks = _extract_pdf_pages(p)
        elif ext in IMAGE_EXTS:
            chunks, warn = _extract_image_ocr(p)
            if warn:
                warnings.append(warn)

        with _DB_LOCK:
            conn.execute("DELETE FROM vault_chunks WHERE user_id = ? AND file_path = ?", (user_id, rel))
            now = utc_now_iso()
            for page_sec, txt in chunks:
                vec, embed_backend = _compute_embedding(ollama, txt, embed_model)
                conn.execute(
                    """
                    INSERT INTO vault_chunks(user_id, file_path, page_or_section, content, embedding_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, rel, page_sec, txt, json.dumps(vec), now),
                )
            conn.execute(
                """
                INSERT INTO vault_files(file_path, user_id, mtime, sha256, chunk_count, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, file_path) DO UPDATE SET
                    mtime = excluded.mtime,
                    sha256 = excluded.sha256,
                    chunk_count = excluded.chunk_count,
                    indexed_at = excluded.indexed_at
                """,
                (rel, user_id, mtime, sha, len(chunks), now),
            )
            conn.commit()
        updated_files += 1
        indexed_files += 1

    removed_files = 0
    for stale_path in set(existing_rows.keys()) - seen_paths:
        with _DB_LOCK:
            conn.execute("DELETE FROM vault_chunks WHERE user_id = ? AND file_path = ?", (user_id, stale_path))
            conn.execute("DELETE FROM vault_files WHERE user_id = ? AND file_path = ?", (user_id, stale_path))
            conn.commit()
        removed_files += 1

    log_action(
        conn,
        user_id,
        "vault_rag",
        "vault_reindex",
        "success",
        f"Indexed {indexed_files} vault files ({updated_files} updated, {removed_files} removed).",
    )
    return {
        "ok": True,
        "vault_dir": str(folder),
        "indexed_files": indexed_files,
        "updated_files": updated_files,
        "removed_files": removed_files,
        "embed_backend": embed_backend,
        "warnings": warnings,
    }


def query_vault(
    conn: sqlite3.Connection,
    user_id: str,
    question: str,
    ollama: OllamaClient,
    vault_dir: Path | None = None,
    embed_model: str = "nomic-embed-text",
    allow_cloud_fallback: bool = False,
    cloud_fn: Callable[[str, str], str] | None = None,
    top_k: int = 4,
) -> dict[str, Any]:
    """
    Answer a question strictly from the user's local vault chunks using local Ollama.
    Hard-blocks any cloud calls even when allow_cloud_fallback=True.
    """
    assert_capability_allowed("read")
    # Never invoke cloud_fn under any circumstance
    _ = (allow_cloud_fallback, cloud_fn)

    if vault_dir is not None and Path(vault_dir).exists():
        reindex_vault(conn, user_id, Path(vault_dir), ollama=ollama, embed_model=embed_model)

    rows = conn.execute("SELECT file_path, page_or_section, content, embedding_json FROM vault_chunks WHERE user_id = ?", (user_id,)).fetchall()
    if not rows:
        return {
            "ok": True,
            "found": False,
            "answer": "Not found in your vault documents (your local vault index is empty).",
            "citations": [],
            "cloud_blocked": True,
        }

    q_tokens = set(_tokenize(question))
    q_hash_vec = _local_hash_embedding(question)
    q_ollama_vec = ollama.embed(question, embed_model=embed_model) if ollama else None

    scored: list[tuple[float, float, dict[str, str]]] = []
    for r in rows:
        content = r["content"]
        c_tokens = set(_tokenize(content))
        lexical = (len(q_tokens & c_tokens) / max(1, len(q_tokens))) if q_tokens else 0.0
        emb = json.loads(r["embedding_json"])
        if q_ollama_vec and len(emb) == len(q_ollama_vec):
            sim = _cosine(q_ollama_vec, emb)
        elif len(emb) == len(q_hash_vec):
            sim = _cosine(q_hash_vec, emb)
        else:
            sim = 0.0
        combined = (0.65 * lexical) + (0.35 * max(0.0, sim))
        scored.append((combined, lexical, {"file_path": r["file_path"], "page_or_section": r["page_or_section"], "content": content}))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = [item for item in scored[:top_k] if item[0] >= 0.20 or item[1] >= 0.25]
    if not top:
        return {
            "ok": True,
            "found": False,
            "answer": "Not found in your vault documents.",
            "citations": [],
            "cloud_blocked": True,
        }

    citations = [
        {
            "file": item[2]["file_path"],
            "location": item[2]["page_or_section"],
            "score": round(item[0], 3),
            "excerpt": item[2]["content"][:220],
        }
        for item in top
    ]
    context_text = "\n\n".join(
        f"[{c['file']} — {c['location']}]\n{item[2]['content']}"
        for c, item in zip(citations, top)
    )
    sys_prompt = (
        "Answer ONLY using the local document excerpts below. "
        "Include exact citations like [filename — page/section]. "
        "If the excerpts do not contain the answer, reply exactly: 'Not found in your vault documents.'"
    )
    gen = ollama.generate(
        prompt=f"Question: {question}\n\nVault Excerpts:\n{context_text}",
        system_prompt=sys_prompt,
        data_scope="vault",
        allow_cloud_fallback=False,
        cloud_fn=None,
    )
    if not gen.ok:
        return format_error("OLLAMA_UNAVAILABLE", gen.error, gen.next_step)

    return {
        "ok": True,
        "found": "not found in your vault" not in gen.text.lower(),
        "answer": gen.text,
        "citations": citations,
        "model_used": gen.model_used,
        "cloud_blocked": True,
    }


def get_vault_status(conn: sqlite3.Connection, user_id: str, vault_dir: Path) -> dict[str, Any]:
    files = [dict(r) for r in conn.execute("SELECT file_path, chunk_count, indexed_at FROM vault_files WHERE user_id = ? ORDER BY file_path", (user_id,)).fetchall()]
    return {
        "ok": True,
        "vault_dir": str(vault_dir),
        "exists": Path(vault_dir).exists(),
        "file_count": len(files),
        "total_chunks": sum(int(f["chunk_count"]) for f in files),
        "files": files,
    }
