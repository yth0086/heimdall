"""Heimdall SQLite storage — strictly ephemeral (today-only, zero history browsing, daily purge)."""

from __future__ import annotations

import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

VALID_CATEGORIES = ("high_priority", "tech_learning", "archived")


class HeimdallDB:
    def __init__(self, db_path: Path, attachments_dir: Path, digest_file: Path) -> None:
        self.db_path = Path(db_path)
        self.attachments_dir = Path(attachments_dir)
        self.digest_file = Path(digest_file)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY,
                    day TEXT NOT NULL,
                    source TEXT NOT NULL,
                    category TEXT NOT NULL,
                    sender TEXT NOT NULL DEFAULT '',
                    group_name TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    deadline TEXT NOT NULL DEFAULT '',
                    action_needed TEXT NOT NULL DEFAULT '',
                    msg_count INTEGER NOT NULL DEFAULT 1,
                    dedup_key TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_items_day ON items(day);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_items_day_dedup ON items(day, dedup_key) WHERE dedup_key IS NOT NULL;

                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
                    day TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    stored_path TEXT NOT NULL,
                    saved_by_user INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_att_item ON attachments(item_id);

                CREATE TABLE IF NOT EXISTS drafts (
                    id TEXT PRIMARY KEY,
                    item_id TEXT REFERENCES items(id) ON DELETE CASCADE,
                    day TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'manual',
                    recipient TEXT NOT NULL DEFAULT '',
                    target_id TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_drafts_day ON drafts(day);

                CREATE TABLE IF NOT EXISTS bifrost_metrics (
                    day TEXT PRIMARY KEY,
                    gemini_pack_count INTEGER NOT NULL DEFAULT 0,
                    gemini_daily_limit INTEGER NOT NULL DEFAULT 20,
                    ag_exec_count INTEGER NOT NULL DEFAULT 0,
                    spec_updated_at TEXT
                );
                """
            )

            # Idempotent schema upgrade for existing local DBs
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
            if "deadline" not in cols:
                conn.execute("ALTER TABLE items ADD COLUMN deadline TEXT NOT NULL DEFAULT ''")
            if "action_needed" not in cols:
                conn.execute("ALTER TABLE items ADD COLUMN action_needed TEXT NOT NULL DEFAULT ''")
            if "msg_count" not in cols:
                conn.execute("ALTER TABLE items ADD COLUMN msg_count INTEGER NOT NULL DEFAULT 1")

    def add_item(
        self,
        *,
        source: str,
        category: str,
        title: str,
        summary: str,
        sender: str = "",
        group_name: str = "",
        deadline: str = "",
        action_needed: str = "",
        msg_count: int = 1,
        dedup_key: str | None = None,
        day: str | None = None,
    ) -> dict[str, Any]:
        today = day or date.today().isoformat()
        cat = category if category in VALID_CATEGORIES else "high_priority"
        now_iso = datetime.now().isoformat(timespec="seconds")
        item_id = uuid.uuid4().hex[:12]

        with self._conn() as conn:
            if dedup_key:
                existing = conn.execute(
                    "SELECT * FROM items WHERE day = ? AND dedup_key = ?",
                    (today, dedup_key),
                ).fetchone()
                if existing:
                    return dict(existing)

            conn.execute(
                """
                INSERT INTO items (id, day, source, category, sender, group_name, title, summary, deadline, action_needed, msg_count, dedup_key, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (item_id, today, source, cat, sender, group_name, title, summary, deadline, action_needed, msg_count, dedup_key, now_iso),
            )
            row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
            return dict(row)

    def add_attachment(
        self,
        *,
        item_id: str,
        filename: str,
        stored_path: Path,
        mime_type: str = "application/octet-stream",
        day: str | None = None,
    ) -> dict[str, Any]:
        today = day or date.today().isoformat()
        now_iso = datetime.now().isoformat(timespec="seconds")
        att_id = uuid.uuid4().hex[:12]
        size = stored_path.stat().st_size if stored_path.exists() else 0

        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO attachments (id, item_id, day, filename, mime_type, size_bytes, stored_path, saved_by_user, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (att_id, item_id, today, filename, mime_type, size, str(stored_path), now_iso),
            )
            row = conn.execute("SELECT * FROM attachments WHERE id = ?", (att_id,)).fetchone()
            return dict(row)

    def list_today_items(self, day: str | None = None) -> list[dict[str, Any]]:
        """Strictly return ONLY today's items — historical browsing is physically unsupported."""
        today = day or date.today().isoformat()
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM items WHERE day = ? ORDER BY created_at DESC",
                (today,),
            ).fetchall()
            att_rows = conn.execute(
                "SELECT * FROM attachments WHERE day = ? ORDER BY created_at ASC",
                (today,),
            ).fetchall()

        att_by_item: dict[str, list[dict[str, Any]]] = {}
        for a in att_rows:
            d = dict(a)
            d["download_url"] = f"/api/attachments/{d['id']}/download"
            att_by_item.setdefault(d["item_id"], []).append(d)

        result: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["attachments"] = att_by_item.get(d["id"], [])
            result.append(d)
        return result

    def get_attachment(self, att_id: str, day: str | None = None) -> dict[str, Any] | None:
        today = day or date.today().isoformat()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM attachments WHERE id = ? AND day = ?",
                (att_id, today),
            ).fetchone()
            return dict(row) if row else None

    def mark_attachment_saved(self, att_id: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE attachments SET saved_by_user = 1 WHERE id = ?", (att_id,))

    def add_draft(
        self,
        *,
        content: str,
        item_id: str | None = None,
        channel: str = "manual",
        recipient: str = "",
        target_id: str = "",
        day: str | None = None,
    ) -> dict[str, Any]:
        today = day or date.today().isoformat()
        now_iso = datetime.now().isoformat(timespec="seconds")
        draft_id = uuid.uuid4().hex[:12]
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO drafts (id, item_id, day, channel, recipient, target_id, content, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (draft_id, item_id, today, channel, recipient, target_id, content, now_iso),
            )
            row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            return dict(row)

    def list_today_drafts(self, day: str | None = None) -> list[dict[str, Any]]:
        today = day or date.today().isoformat()
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM drafts WHERE day = ? ORDER BY created_at DESC",
                (today,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_draft(self, draft_id: str, *, content: str | None = None, status: str | None = None) -> dict[str, Any] | None:
        today = date.today().isoformat()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM drafts WHERE id = ? AND day = ?", (draft_id, today)).fetchone()
            if not row:
                return None
            new_content = content if content is not None else row["content"]
            new_status = status if status is not None else row["status"]
            conn.execute(
                "UPDATE drafts SET content = ?, status = ? WHERE id = ?",
                (new_content, new_status, draft_id),
            )
            updated = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            return dict(updated)

    def get_bifrost_metrics(self, default_limit: int = 20, day: str | None = None) -> dict[str, Any]:
        today = day or date.today().isoformat()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM bifrost_metrics WHERE day = ?", (today,)).fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO bifrost_metrics (day, gemini_pack_count, gemini_daily_limit, ag_exec_count) VALUES (?, 0, ?, 0)",
                    (today, default_limit),
                )
                row = conn.execute("SELECT * FROM bifrost_metrics WHERE day = ?", (today,)).fetchone()
            return dict(row)

    def update_bifrost_metrics(
        self,
        *,
        pack_delta: int = 0,
        pack_set: int | None = None,
        daily_limit: int | None = None,
        ag_delta: int = 0,
        spec_updated_at: str | None = None,
        day: str | None = None,
    ) -> dict[str, Any]:
        today = day or date.today().isoformat()
        cur = self.get_bifrost_metrics(day=today)
        new_pack = pack_set if pack_set is not None else max(0, cur["gemini_pack_count"] + pack_delta)
        new_limit = daily_limit if daily_limit is not None else cur["gemini_daily_limit"]
        new_ag = max(0, cur["ag_exec_count"] + ag_delta)
        new_spec = spec_updated_at if spec_updated_at is not None else cur["spec_updated_at"]

        with self._conn() as conn:
            conn.execute(
                """
                UPDATE bifrost_metrics
                SET gemini_pack_count = ?, gemini_daily_limit = ?, ag_exec_count = ?, spec_updated_at = ?
                WHERE day = ?
                """,
                (new_pack, new_limit, new_ag, new_spec, today),
            )
            row = conn.execute("SELECT * FROM bifrost_metrics WHERE day = ?", (today,)).fetchone()
            return dict(row)

    def purge_expired(self, *, keep_day: str | None = None, purge_all: bool = False) -> dict[str, int]:
        """Daily physical burn-after-reading purge: wipe DB rows, ~/Hub/attachments/, and digest.md."""
        today = keep_day or date.today().isoformat()
        with self._conn() as conn:
            if purge_all:
                att_rows = conn.execute("SELECT stored_path FROM attachments").fetchall()
                items_deleted = conn.execute("DELETE FROM items").rowcount
                drafts_deleted = conn.execute("DELETE FROM drafts").rowcount
                conn.execute("DELETE FROM attachments")
            else:
                att_rows = conn.execute("SELECT stored_path FROM attachments WHERE day != ?", (today,)).fetchall()
                items_deleted = conn.execute("DELETE FROM items WHERE day != ?", (today,)).rowcount
                drafts_deleted = conn.execute("DELETE FROM drafts WHERE day != ?", (today,)).rowcount
                conn.execute("DELETE FROM attachments WHERE day != ?", (today,))

        files_removed = 0
        for row in att_rows:
            p = Path(row["stored_path"])
            if p.exists() and p.is_file():
                try:
                    p.unlink()
                    files_removed += 1
                except OSError:
                    pass

        if purge_all and self.attachments_dir.exists():
            for child in self.attachments_dir.iterdir():
                try:
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                    files_removed += 1
                except OSError:
                    pass
            try:
                self.digest_file.write_text("", encoding="utf-8")
            except OSError:
                pass

        return {
            "items_deleted": items_deleted,
            "drafts_deleted": drafts_deleted,
            "files_removed": files_removed,
        }
