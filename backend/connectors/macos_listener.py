"""macOS read-only Notification Center listener (WeChat & QQ) + local received-files watcher.

Zero process injection, zero encrypted DB cracking, zero UI focus hijacking.
Requires macOS Full Disk Access for the host process to read usernoted/db2/db;
degrades cleanly with an explicit permission hint if not yet granted.
"""

from __future__ import annotations

import mimetypes
import plistlib
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Any

TARGET_BUNDLES = {
    "com.tencent.xinWeChat": "wechat",
    "com.tencent.qq": "qq",
    "com.tencent.mqq": "qq",
}

ALLOWED_WATCH_EXTS = {
    ".pdf", ".xls", ".xlsx", ".csv", ".doc", ".docx", ".ppt", ".pptx",
    ".png", ".jpg", ".jpeg", ".webp", ".md", ".txt",
}


class MacOSNotificationListener:
    def __init__(self) -> None:
        self.db_path = Path.home() / "Library" / "Group Containers" / "group.com.apple.usernoted" / "db2" / "db"
        self.last_rec_id: int = 0
        self.initialized: bool = False
        self.permission_ok: bool = False
        self.last_error: str = ""

    def status(self) -> dict[str, Any]:
        return {
            "db_exists": self.db_path.exists(),
            "permission_ok": self.permission_ok,
            "last_rec_id": self.last_rec_id,
            "hint": "" if self.permission_ok else "请在「系统设置 → 隐私与安全性 → 完全磁盘访问权限」中勾选终端或 Heimdall.app 以启用微信/QQ 静默通知监听。",
            "last_error": self.last_error,
        }

    def poll_new_messages(self) -> list[dict[str, Any]]:
        if not self.db_path.exists():
            self.permission_ok = False
            self.last_error = "usernoted db not found"
            return []

        events: list[dict[str, Any]] = []
        try:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=1.5)
            try:
                cur = conn.cursor()
                if not self.initialized:
                    row = cur.execute("SELECT COALESCE(MAX(rec_id), 0) FROM record").fetchone()
                    self.last_rec_id = int(row[0] or 0) if row else 0
                    self.initialized = True
                    self.permission_ok = True
                    self.last_error = ""
                    return []

                rows = cur.execute(
                    """
                    SELECT r.rec_id, a.identifier, r.data
                    FROM record r
                    JOIN app a ON r.app_id = a.app_id
                    WHERE r.rec_id > ?
                    ORDER BY r.rec_id ASC
                    LIMIT 50
                    """,
                    (self.last_rec_id,),
                ).fetchall()

                self.permission_ok = True
                self.last_error = ""

                for rec_id, bundle_id, blob in rows:
                    self.last_rec_id = max(self.last_rec_id, int(rec_id))
                    source = TARGET_BUNDLES.get(str(bundle_id))
                    if not source or not blob:
                        continue
                    parsed = self._parse_plist_blob(blob)
                    if not parsed:
                        continue
                    events.append(
                        {
                            "source": source,
                            "sender": parsed["title"],
                            "group_name": parsed["subtitle"],
                            "text": parsed["body"],
                            "dedup_key": f"nc:{source}:{rec_id}",
                        }
                    )
            finally:
                conn.close()
        except Exception as exc:
            self.permission_ok = False
            self.last_error = str(exc)
        return events

    @staticmethod
    def _parse_plist_blob(blob: bytes) -> dict[str, str] | None:
        try:
            obj = plistlib.loads(blob)
            req = obj.get("req") if isinstance(obj, dict) else None
            if not isinstance(req, dict):
                return None
            title = str(req.get("titl") or "").strip()
            subtitle = str(req.get("subt") or "").strip()
            body = str(req.get("body") or "").strip()
            if not body and not title:
                return None
            return {"title": title, "subtitle": subtitle, "body": body or title}
        except Exception:
            return None


class LocalAttachmentsWatcher:
    """Watches ~/Hub/inbox plus local WeChat/QQ received file folders for new PDFs/tables/images."""

    def __init__(self, hub_inbox_dir: Path, attachments_dir: Path) -> None:
        self.hub_inbox_dir = hub_inbox_dir
        self.attachments_dir = attachments_dir
        self.seen_files: set[str] = set()
        self.initialized: bool = False

    def _watch_roots(self) -> list[tuple[str, Path]]:
        roots: list[tuple[str, Path]] = [("inbox", self.hub_inbox_dir)]
        wx_root = Path.home() / "Library" / "Containers" / "com.tencent.xinWeChat" / "Data" / "Documents" / "xwechat_files"
        if wx_root.exists():
            roots.append(("wechat", wx_root))
        qq_root = Path.home() / "Library" / "Containers" / "com.tencent.qq" / "Data" / "Library" / "Application Support" / "QQ"
        if qq_root.exists():
            roots.append(("qq", qq_root))
        return roots

    def poll_new_files(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for source, root in self._watch_roots():
            if not root.exists():
                continue
            try:
                candidates = list(root.glob("*")) if source == "inbox" else list(root.glob("**/msg/file/**/*")) + list(root.glob("**/nt_data/File/**/*"))
            except OSError:
                continue

            for p in candidates[:100]:
                if not p.is_file() or p.name.startswith("."):
                    continue
                if p.suffix.lower() not in ALLOWED_WATCH_EXTS:
                    continue
                key = str(p)
                if key in self.seen_files:
                    continue
                self.seen_files.add(key)
                if not self.initialized and source != "inbox":
                    continue

                safe_name = f"{uuid.uuid4().hex[:8]}_{p.name}"
                dest = self.attachments_dir / safe_name
                try:
                    shutil.copy2(p, dest)
                    if source == "inbox":
                        p.unlink(missing_ok=True)
                    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                    found.append(
                        {
                            "source": source,
                            "filename": p.name,
                            "stored_path": dest,
                            "mime_type": mime,
                            "dedup_key": f"file:{source}:{p.name}:{dest.stat().st_size}",
                        }
                    )
                except OSError:
                    continue

        self.initialized = True
        return found
