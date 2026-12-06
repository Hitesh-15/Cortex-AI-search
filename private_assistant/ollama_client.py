"""Local Ollama client with strict cloud-fallback block for personal data."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from private_assistant.guardrails import OutboundGuard


PERSONAL_DATA_SCOPES = frozenset({
    "email",
    "emails",
    "notes",
    "note",
    "threads",
    "thread",
    "vault",
    "holdings",
    "plans",
    "user_data",
    "personal",
    "logs",
})

PUBLIC_DATA_SCOPES = frozenset({
    "public",
    "public_web",
    "public_market",
    "public_news",
})


class OllamaUnavailableError(RuntimeError):
    """Raised when the local Ollama server cannot be reached or returns an error."""

    def __init__(self, message: str = "Ollama isn't running, start it with `ollama serve`", next_step: str = "Run `ollama serve` in a terminal on this laptop and retry."):
        super().__init__(message)
        self.next_step = next_step


class PersonalDataCloudBlockedError(PermissionError):
    """Raised if any caller tries to send personal data to a cloud AI provider."""


def classify_data_scope(context_type: str | None) -> str:
    """Fail-closed classifier: only explicit public tags are public; everything else is personal."""
    normalized = (context_type or "").strip().lower()
    if normalized in PUBLIC_DATA_SCOPES:
        return "public"
    return "personal"


def is_local_ollama_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in ("localhost", "127.0.0.1", "::1")


def choose_model(installed_models: list[str], configured_model: str | None = None, default_model: str = "gpt-oss:20b") -> str:
    """Select configured model, else default_model if installed, else first installed model."""
    clean = [str(m).strip() for m in (installed_models or []) if str(m).strip()]
    conf = (configured_model or "").strip()
    if conf and conf in clean:
        return conf
    if conf and not clean:
        return conf
    for candidate in clean:
        if candidate == default_model or candidate.startswith(default_model):
            return candidate
    if clean:
        return clean[0]
    return conf or default_model


@dataclass
class OllamaResponse:
    ok: bool
    text: str
    model_used: str
    via: str
    cloud_blocked: bool = False
    error: str = ""
    next_step: str = ""


class OllamaClient:
    """Per-install configurable local Ollama client. Never sends personal data to cloud."""

    def __init__(self, base_url: str = "http://localhost:11434", default_model: str = "gpt-oss:20b"):
        self.base_url = (base_url or "http://localhost:11434").strip().rstrip("/")
        if not is_local_ollama_url(self.base_url):
            raise ValueError(f"Ollama base_url must stay on localhost/127.0.0.1, got: {self.base_url}")
        self.default_model = (default_model or "gpt-oss:20b").strip() or "gpt-oss:20b"

    def list_models(self, timeout: float = 5.0) -> dict[str, Any]:
        """Discover installed models dynamically from local Ollama /api/tags."""
        try:
            url = OutboundGuard.validate_url(f"{self.base_url}/api/tags", purpose="ollama", data_scope="personal", method="GET")
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
            payload = resp.json() if resp.content else {}
            models = [
                str(m.get("name") or m.get("model")).strip()
                for m in (payload.get("models") or [])
                if isinstance(m, dict) and (m.get("name") or m.get("model"))
            ]
            return {
                "ok": True,
                "reachable": True,
                "base_url": self.base_url,
                "models": models,
                "selected_model": choose_model(models, None, self.default_model),
            }
        except requests.RequestException as exc:
            return {
                "ok": False,
                "reachable": False,
                "base_url": self.base_url,
                "models": [],
                "selected_model": self.default_model,
                "error": "Ollama isn't running, start it with `ollama serve`",
                "next_step": "Start Ollama locally with `ollama serve` and refresh model detection.",
                "detail": str(exc),
            }

    def generate(
        self,
        prompt: str,
        system_prompt: str = "",
        data_scope: str = "personal",
        model: str | None = None,
        allow_cloud_fallback: bool = False,
        cloud_fn: Callable[[str, str], str] | None = None,
        timeout: float = 120.0,
        format_json: bool = False,
        think: bool | None = None,
    ) -> OllamaResponse:
        """
        Generate completion via local Ollama.

        Hard rule: personal data (email, notes, threads, vault, holdings, user_data) NEVER falls back
        to OpenRouter or any cloud callback, even when allow_cloud_fallback=True.
        If Ollama is unreachable, returns ok=False with an actionable error.
        """
        scope = classify_data_scope(data_scope)
        chosen_model = (model or self.default_model).strip() or self.default_model

        # Guardrail: cloud fallback is strictly stripped whenever data scope is personal.
        cloud_permitted = (scope == "public") and bool(allow_cloud_fallback) and (cloud_fn is not None)
        cloud_blocked = (scope != "public")

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        req_body: dict[str, Any] = {"model": chosen_model, "messages": messages, "stream": False}
        if format_json:
            req_body["format"] = "json"
        if think is not None:
            req_body["think"] = bool(think)

        try:
            chat_url = OutboundGuard.validate_url(f"{self.base_url}/api/chat", purpose="ollama", data_scope=scope, method="POST")
            resp = requests.post(chat_url, json=req_body, timeout=timeout)
            if resp.status_code == 400 and "think" in req_body:
                err_probe = ""
                try:
                    err_probe = str((resp.json() or {}).get("error") or "")
                except Exception:
                    err_probe = getattr(resp, "text", "") or ""
                if "think" in err_probe.lower():
                    fallback_body = {k: v for k, v in req_body.items() if k != "think"}
                    resp = requests.post(chat_url, json=fallback_body, timeout=timeout)
            if resp.status_code == 200:
                data = resp.json()
                text = ""
                if isinstance(data, dict):
                    msg = data.get("message")
                    if isinstance(msg, dict):
                        text = str(msg.get("content") or "")
                    elif isinstance(data.get("response"), str):
                        text = data["response"]
                if text.strip():
                    return OllamaResponse(
                        ok=True,
                        text=text.strip(),
                        model_used=chosen_model,
                        via="local_ollama",
                        cloud_blocked=cloud_blocked,
                    )
                err_msg = f"Local model `{chosen_model}` returned an empty response."
            else:
                detail = ""
                try:
                    detail = str((resp.json() or {}).get("error") or "")
                except Exception:
                    detail = ""
                err_msg = detail or f"Ollama returned HTTP {resp.status_code} for model `{chosen_model}`."
        except requests.RequestException:
            err_msg = "Ollama isn't running, start it with `ollama serve`"

        if cloud_permitted and cloud_fn is not None:
            cloud_text = cloud_fn(system_prompt, prompt)
            return OllamaResponse(
                ok=bool(cloud_text and cloud_text.strip()),
                text=(cloud_text or "").strip(),
                model_used="openrouter_public",
                via="openrouter_public",
                cloud_blocked=False,
            )

        next_step = (
            "Start Ollama with `ollama serve` on this laptop. Cloud fallback is permanently blocked for personal data."
            if scope != "public"
            else "Start Ollama with `ollama serve`, or enable cloud fallback for public-only queries."
        )
        if "HTTP" in err_msg and "model" in err_msg.lower():
            next_step = f"Run `ollama pull {chosen_model}` or choose an installed model from Settings."
        return OllamaResponse(
            ok=False,
            text="",
            model_used=chosen_model,
            via="blocked" if cloud_blocked else "offline",
            cloud_blocked=cloud_blocked,
            error=err_msg,
            next_step=next_step,
        )

    def embed(self, text: str, embed_model: str = "nomic-embed-text", timeout: float = 30.0) -> list[float] | None:
        """Compute local embeddings via Ollama /api/embed or /api/embeddings. Returns None if unavailable."""
        cleaned = (text or "").strip()
        if not cleaned:
            return None
        try:
            embed_url = OutboundGuard.validate_url(f"{self.base_url}/api/embed", purpose="ollama_embed", data_scope="vault", method="POST")
            resp = requests.post(
                embed_url,
                json={"model": embed_model, "input": cleaned},
                timeout=timeout,
            )
            if resp.status_code == 200:
                data = resp.json() or {}
                embs = data.get("embeddings")
                if isinstance(embs, list) and embs and isinstance(embs[0], list):
                    return [float(x) for x in embs[0]]
        except requests.RequestException:
            return None

        try:
            legacy_url = OutboundGuard.validate_url(f"{self.base_url}/api/embeddings", purpose="ollama_embed", data_scope="vault", method="POST")
            resp = requests.post(
                legacy_url,
                json={"model": embed_model, "prompt": cleaned},
                timeout=timeout,
            )
            if resp.status_code == 200:
                data = resp.json() or {}
                emb = data.get("embedding")
                if isinstance(emb, list) and emb:
                    return [float(x) for x in emb]
        except requests.RequestException:
            return None
        return None
