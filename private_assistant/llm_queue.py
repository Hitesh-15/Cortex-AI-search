"""Thread-safe FIFO queue serializing shared local Ollama inference across users."""

from __future__ import annotations

import queue
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

from private_assistant.ollama_client import OllamaClient, OllamaResponse


@dataclass
class QueuedJob:
    job_id: str
    user_id: str
    prompt: str
    system_prompt: str
    data_scope: str
    model: str | None
    status: str = "queued"  # queued | running | completed | failed
    text: str = ""
    model_used: str = ""
    error: str = ""
    next_step: str = ""
    done_event: threading.Event = field(default_factory=threading.Event)


class OllamaRequestQueue:
    """Serialize all local model generation so concurrent family/friend requests wait cleanly in line."""

    def __init__(self, ollama: OllamaClient):
        self.ollama = ollama
        self._q: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._jobs: dict[str, QueuedJob] = {}
        self._waiting_order: list[str] = []
        self._active_job_id: str | None = None
        self._stopped = False
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker.start()

    def _worker_loop(self) -> None:
        while not self._stopped:
            job_id = self._q.get()
            if job_id is None:
                break
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None:
                    continue
                if job_id in self._waiting_order:
                    self._waiting_order.remove(job_id)
                self._active_job_id = job_id
                job.status = "running"

            try:
                res: OllamaResponse = self.ollama.generate(
                    prompt=job.prompt,
                    system_prompt=job.system_prompt,
                    data_scope=job.data_scope,
                    model=job.model,
                    allow_cloud_fallback=False,
                )
                with self._lock:
                    job.model_used = res.model_used
                    if res.ok:
                        job.status = "completed"
                        job.text = res.text
                    else:
                        job.status = "failed"
                        job.error = res.error
                        job.next_step = res.next_step
            except Exception as exc:
                with self._lock:
                    job.status = "failed"
                    job.error = str(exc)
                    job.next_step = "Verify Ollama is running locally (`ollama serve`) and retry."
            finally:
                with self._lock:
                    self._active_job_id = None
                    job.done_event.set()
                self._q.task_done()

    def submit(
        self,
        user_id: str,
        prompt: str,
        system_prompt: str = "",
        data_scope: str = "personal",
        model: str | None = None,
        wait_seconds: float = 0.0,
    ) -> dict[str, Any]:
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        job = QueuedJob(
            job_id=job_id,
            user_id=user_id,
            prompt=prompt,
            system_prompt=system_prompt,
            data_scope=data_scope,
            model=model,
        )
        with self._lock:
            self._jobs[job_id] = job
            self._waiting_order.append(job_id)
            queue_pos = self._compute_position_locked(job_id)

        self._q.put(job_id)

        if wait_seconds > 0:
            job.done_event.wait(timeout=wait_seconds)

        snap = self.get_status(job_id, user_id=user_id)
        if snap and snap["status"] == "queued" and queue_pos >= 1:
            snap["message"] = f"Busy, you're in line (position {snap['position']})."
        return snap or {"ok": False, "error": "Queue job vanished"}

    def _compute_position_locked(self, job_id: str) -> int:
        if job_id == self._active_job_id:
            return 0
        if job_id in self._waiting_order:
            ahead = self._waiting_order.index(job_id)
            return ahead + (1 if self._active_job_id is not None else 0)
        return 0

    def get_status(self, job_id: str, user_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.user_id != user_id:
                return None
            pos = self._compute_position_locked(job_id)
            if job.status == "queued":
                msg = f"Busy, you're in line (position {max(1, pos)})."
            elif job.status == "running":
                msg = "Running on local Ollama..."
            elif job.status == "completed":
                msg = "Completed."
            else:
                msg = job.error or "Failed."

            return {
                "ok": job.status != "failed",
                "job_id": job.job_id,
                "status": job.status,
                "position": pos,
                "message": msg,
                "text": job.text,
                "model_used": job.model_used,
                "error": job.error,
                "next_step": job.next_step,
            }

    def depth(self) -> int:
        with self._lock:
            return len(self._waiting_order) + (1 if self._active_job_id else 0)

    def stop(self) -> None:
        self._stopped = True
        self._q.put(None)
