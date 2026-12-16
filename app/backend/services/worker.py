"""Single-threaded background worker built with threading + queue.

The upload endpoint only stores bytes and enqueues a document id. Jobs survive
a restart because their status is persisted in SQLite; queued/processing jobs
are recovered at startup. Failures are caught per job so a broken file never
blocks the rest of the queue. Automatic retries are bounded by max_attempts.
"""
from __future__ import annotations

import queue
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from .. import config, db
from . import extraction, indexing


class ProcessingWorker:
    def __init__(self) -> None:
        self.queue: queue.Queue[int] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._active_lock = threading.Lock()
        self._active = False

    # ---------- lifecycle ----------
    def start(self) -> None:
        self.recover_jobs()
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="practice-desk-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def recover_jobs(self) -> None:
        """Reset interrupted work to queued, but never loop forever."""
        with db.db_scope() as conn:
            rows = conn.execute(
                "SELECT id, attempts, max_attempts FROM documents WHERE status IN ('queued','processing')"
            ).fetchall()
            for row in rows:
                doc_id = int(row["id"])
                attempts = int(row["attempts"])
                with db.write_lock:
                    if attempts >= int(row["max_attempts"]):
                        conn.execute(
                            """UPDATE documents SET status='failed', extraction_status='failed',
                               indexing_status='failed', error='Retry limit reached after restart'
                               WHERE id=?""",
                            (doc_id,),
                        )
                        conn.execute(
                            """UPDATE jobs SET status='failed', finished_at=datetime('now'),
                               last_error='Retry limit reached after restart'
                               WHERE document_id=?""",
                            (doc_id,),
                        )
                    else:
                        conn.execute(
                            """UPDATE documents SET status='queued', extraction_status='queued',
                               indexing_status='queued' WHERE id=?""",
                            (doc_id,),
                        )
                        conn.execute(
                            "UPDATE jobs SET status='queued', last_error='Recovered after restart' WHERE document_id=?",
                            (doc_id,),
                        )
                    conn.commit()
                if attempts < int(row["max_attempts"]):
                    self.enqueue(doc_id)

    # ---------- public helpers ----------
    def enqueue(self, document_id: int) -> None:
        self.queue.put(int(document_id))

    def is_idle(self) -> bool:
        with self._active_lock:
            return not self._active and self.queue.empty()

    def wait_for_idle(self, timeout: float = 60.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.is_idle():
                return True
            time.sleep(0.05)
        return False

    # ---------- internals ----------
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                document_id = self.queue.get(timeout=0.25)
            except queue.Empty:
                continue
            with self._active_lock:
                self._active = True
            try:
                self._process(document_id)
            except Exception as exc:  # defensive: a job must never kill the worker
                print(f"[worker] unexpected error for document {document_id}: {exc}")
                traceback.print_exc()
                try:
                    self._mark_failed(document_id, str(exc), "extraction", retry=False)
                except Exception:
                    pass
            finally:
                with self._active_lock:
                    self._active = False
                self.queue.task_done()

    def _load(self, conn: Any, document_id: int) -> dict[str, Any] | None:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        return dict(row) if row else None

    def _process(self, document_id: int) -> None:
        with db.db_scope() as conn:
            doc = self._load(conn, document_id)
            if doc is None or doc["status"] not in ("queued", "processing"):
                return  # already done, duplicate queue entry, or deleted
            with db.write_lock:
                attempts = int(doc["attempts"]) + 1
                conn.execute(
                    """UPDATE documents SET status='processing', extraction_status='processing',
                       indexing_status='queued', attempts=?, error=NULL WHERE id=?""",
                    (attempts, document_id),
                )
                conn.execute(
                    """UPDATE jobs SET status='processing', attempts=?, started_at=datetime('now'),
                       last_error=NULL WHERE document_id=?""",
                    (attempts, document_id),
                )
                conn.commit()

        stage = "extraction"
        try:
            stored_path = Path(doc["storage_path"])
            raw = extraction.extract_document(
                stored_path, stored_path.suffix.lower(), document_id
            )
            chunks = extraction.build_chunks(raw["pages"], document_id)
            stage = "indexing"
            with db.db_scope() as conn:
                with db.write_lock:
                    extraction.persist_extraction(conn, document_id, raw, chunks)
                    conn.execute(
                        """UPDATE documents SET extraction_status='ready', indexing_status='processing'
                           WHERE id=?""",
                        (document_id,),
                    )
                    conn.commit()
                indexing.bump_index_version(conn, int(doc["firm_id"]), int(doc["client_id"]))
                with db.write_lock:
                    conn.execute(
                        """UPDATE documents SET status='ready', indexing_status='ready', error=NULL
                           WHERE id=?""",
                        (document_id,),
                    )
                    conn.execute(
                        "UPDATE jobs SET status='done', finished_at=datetime('now') WHERE document_id=?",
                        (document_id,),
                    )
                    conn.commit()
        except Exception as exc:
            self._mark_failed(document_id, f"{stage}: {exc}", stage, retry=True)

    def _mark_failed(
        self, document_id: int, message: str, stage: str, retry: bool
    ) -> None:
        with db.db_scope() as conn:
            doc = self._load(conn, document_id)
            if doc is None:
                return
            attempts = int(doc["attempts"])
            can_retry = retry and attempts < int(doc["max_attempts"])
            if stage == "extraction":
                extraction_status = "queued" if can_retry else "failed"
            else:
                extraction_status = "ready"  # extraction already completed
            indexing_status = "queued" if can_retry else "failed"
            if can_retry:
                conn.execute(
                    """UPDATE documents SET status='queued', extraction_status=?, indexing_status=?,
                       error=? WHERE id=?""",
                    (extraction_status, indexing_status, message, document_id),
                )
                conn.execute(
                    "UPDATE jobs SET status='queued', last_error=? WHERE document_id=?",
                    (message, document_id),
                )
            else:
                conn.execute(
                    """UPDATE documents SET status='failed', extraction_status=?,
                       indexing_status=?, error=? WHERE id=?""",
                    ("failed" if stage == "extraction" else "ready", "failed", message, document_id),
                )
                conn.execute(
                    """UPDATE jobs SET status='failed', finished_at=datetime('now'), last_error=?
                       WHERE document_id=?""",
                    (message, document_id),
                )
            conn.commit()
        if can_retry:
            # Bounded backoff; still processed by the same worker thread.
            time.sleep(min(0.5 * attempts, 1.5))
            self.enqueue(document_id)


worker = ProcessingWorker()
