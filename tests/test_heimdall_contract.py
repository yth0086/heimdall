"""Contract tests for Heimdall v2.0 (ephemeral daily purge, OneBot QQ, macOS NC WeChat/QQ, Gatekeeper, Bifrost)."""

from __future__ import annotations

import plistlib
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.connectors.macos_listener import MacOSNotificationListener
from backend.connectors.qq_onebot import parse_onebot_event
from backend.db import HeimdallDB
from backend.gatekeeper import evaluate_gemini_window
from backend.main import create_app


class TestEphemeralBurnAfterReading(unittest.TestCase):
    def test_today_only_and_daily_purge_removes_files_and_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = HeimdallDB(root / "h.db", root / "att", root / "digest.md")
            old_item = db.add_item(source="qq", category="high_priority", title="Old", summary="Yesterday", day="2026-12-21")
            old_file = root / "att" / "old.pdf"
            old_file.write_bytes(b"%PDF-1.4 test")
            db.add_attachment(item_id=old_item["id"], filename="old.pdf", stored_path=old_file, day="2026-12-21")

            today_item = db.add_item(source="wechat", category="high_priority", title="Today", summary="Now", day="2026-12-22")
            self.assertEqual(len(db.list_today_items(day="2026-12-22")), 1)
            self.assertEqual(db.list_today_items(day="2026-12-22")[0]["id"], today_item["id"])

            res = db.purge_expired(keep_day="2026-12-22")
            self.assertEqual(res["items_deleted"], 1)
            self.assertFalse(old_file.exists())


class TestConnectorsAndGatekeeper(unittest.TestCase):
    def test_onebot_group_message_with_file_and_image(self):
        ev = parse_onebot_event(
            {
                "post_type": "message",
                "message_type": "group",
                "group_id": 123456,
                "user_id": 9988,
                "message_id": 777,
                "sender": {"card": "张化钧"},
                "message": [
                    {"type": "text", "data": {"text": "明天提交表格请确认"}},
                    {"type": "file", "data": {"file": "BOM.xlsx", "url": "https://example.com/BOM.xlsx"}},
                ],
            }
        )
        self.assertIsNotNone(ev)
        self.assertEqual(ev["source"], "qq")
        self.assertEqual(ev["group_name"], "QQ群 123456")
        self.assertEqual(ev["target_id"], "group:123456")
        self.assertEqual(len(ev["media_urls"]), 1)

    def test_macos_notification_plist_parser(self):
        blob = plistlib.dumps({"req": {"titl": "项目群", "subt": "微信", "body": "今晚 20:00 开会"}})
        parsed = MacOSNotificationListener._parse_plist_blob(blob)
        self.assertEqual(parsed["title"], "项目群")
        self.assertEqual(parsed["body"], "今晚 20:00 开会")

    def test_gemini_gatekeeper_windows(self):
        wins = [("13:30", "13:45"), ("21:00", "21:30")]
        st_open = evaluate_gemini_window(datetime(2026, 12, 22, 13, 35, 0), wins)
        self.assertTrue(st_open["allowed"])
        self.assertEqual(st_open["state"], "OPEN")
        self.assertEqual(st_open["minutes_remaining"], 10)

        st_locked = evaluate_gemini_window(datetime(2026, 12, 22, 14, 0, 0), wins)
        self.assertFalse(st_locked["allowed"])
        self.assertEqual(st_locked["state"], "LOCKED")
        self.assertEqual(st_locked["next_window"], "21:00-21:30")


class TestFastAPIContract(unittest.TestCase):
    def test_ingest_upload_and_attachment_download_and_bifrost(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Settings(
                host="127.0.0.1",
                port=8787,
                hub_dir=root,
                db_path=root / "heimdall.db",
                attachments_dir=root / "attachments",
                inbox_file=root / "00_inbox.md",
                inbox_drop_dir=root / "inbox",
                digest_file=root / "digest.md",
                spec_file=root / "SPEC.md",
                bifrost_state_file=root / ".bifrost_state.json",
                ollama_base_url="http://127.0.0.1:1",  # force fast heuristic fallback in unit test
                ollama_model="qwen3.5:9b",
                gravity_api_url="http://127.0.0.1:1",
                gemini_windows=[("13:30", "13:45"), ("21:00", "21:30")],
                gemini_daily_limit=20,
                mihomo_api_url="http://127.0.0.1:1",
                mihomo_unix_sock="",
                mihomo_secret="",
                bark_url="",
                ntfy_url="",
                onebot_http_url="http://127.0.0.1:3000",
                onebot_access_token="",
                enable_macos_nc_listener=False,
                enable_attachments_watcher=False,
                enable_auto_drafts=False,
                access_token="",
                gemini_api_key="",
            )
            app = create_app(cfg)
            client = TestClient(app)

            # WeChat is intentionally disabled
            wx = client.post("/api/ingest", json={"text": "测试微信消息", "source": "wechat"})
            self.assertTrue(wx.json().get("ignored"))

            # QQ upload succeeds and serves attachment
            r = client.post(
                "/api/ingest/upload",
                data={"text": "明天下午 15:00 前请回复确认大创经费表格", "source": "qq", "sender": "项目群"},
                files={"file": ("budget.csv", b"item,cost\nOpenMV,450\n", "text/csv")},
            )
            self.assertEqual(r.status_code, 200)
            att_id = r.json()["attachments"][0]["id"]

            feed = client.get("/api/feed").json()
            self.assertEqual(len(feed["items"]), 1)
            self.assertEqual(len(feed["items"][0]["attachments"]), 1)

            dl = client.get(f"/api/attachments/{att_id}/download")
            self.assertEqual(dl.status_code, 200)
            self.assertIn("attachment;", dl.headers["content-disposition"])

            # Feedback endpoint records fine-tuning dataset and removes noise cards
            item_id = feed["items"][0]["id"]
            fb_ok = client.post(f"/api/items/{item_id}/feedback", json={"label": "important"})
            self.assertEqual(fb_ok.status_code, 200)
            self.assertTrue((root / "training_data" / "feedback.jsonl").exists())

            fb_noise = client.post(f"/api/items/{item_id}/feedback", json={"label": "noise"})
            self.assertEqual(fb_noise.status_code, 200)
            self.assertTrue(fb_noise.json()["removed"])
            self.assertEqual(len(client.get("/api/feed").json()["items"]), 0)

            bifrost = client.get("/api/bifrost").json()
            self.assertIn("GM ", bifrost["menubar_text"])
            self.assertIn("QW ", bifrost["menubar_text"])

            # Gemini auto-save endpoint writes both ~/Hub/outputs/*.md and ~/Hub/SPEC.md
            saved = client.post(
                "/api/spec/auto-save",
                json={"title": "大创方案", "content": "# 架构 SPEC\n\n完整内容", "kind": "auto"},
            )
            self.assertEqual(saved.status_code, 200)
            self.assertTrue(saved.json()["updated_spec"])
            self.assertTrue((root / "SPEC.md").exists())
            self.assertEqual(len(client.get("/api/outputs").json()["outputs"]), 1)


if __name__ == "__main__":
    unittest.main()
