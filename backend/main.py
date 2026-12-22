"""Heimdall v2.0 FastAPI backend — Triage, Future Drafts, Ephemeral Daily Purge, Bifrost & Connectors."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import subprocess
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.config import PROJECT_ROOT, Settings, get_settings
from backend.connectors.macos_listener import LocalAttachmentsWatcher, MacOSNotificationListener
from backend.connectors.qq_onebot import download_onebot_media, parse_onebot_event, send_onebot_reply
from backend.db import HeimdallDB
from backend.gatekeeper import GatekeeperMonitor
from backend.qwen_digest import get_ollama_memory_status, synthesize_event_with_qwen

WEB_DIR = PROJECT_ROOT / "web"


def _system_free_memory_gb() -> float:
    try:
        out = subprocess.check_output(["vm_stat"], text=True, timeout=1.5)
        page_size = 16384
        free_pages = 0
        for line in out.splitlines():
            if "page size of" in line:
                parts = line.split("page size of", 1)[1].strip().split()
                if parts and parts[0].isdigit():
                    page_size = int(parts[0])
            elif line.startswith(("Pages free:", "Pages inactive:", "Pages speculative:")):
                val = line.split(":", 1)[1].strip().rstrip(".")
                if val.isdigit():
                    free_pages += int(val)
        return round((free_pages * page_size) / (1024**3), 2)
    except Exception:
        return 0.0


async def _fetch_gravity_status(gravity_url: str) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=1.2) as client:
            r = await client.get(gravity_url)
            r.raise_for_status()
            d = r.json()
            return {
                "online": True,
                "antigravity_running": bool(d.get("antigravity_running", False)),
                "gate_state": d.get("gate", {}).get("state", "SEALED"),
                "seconds_until_change": d.get("gate", {}).get("seconds_until_change", 0),
                "sessions_used": d.get("quota", {}).get("sessions_used", 0),
            }
    except Exception:
        # Fallback direct process check if Gravity HTTP server is closed
        running = False
        try:
            out = subprocess.check_output(["ps", "-Ax", "-o", "args="], text=True, timeout=1.2)
            running = any("/Antigravity.app/Contents/MacOS/Antigravity" in line for line in out.splitlines())
        except Exception:
            pass
        return {
            "online": False,
            "antigravity_running": running,
            "gate_state": "UNKNOWN",
            "seconds_until_change": 0,
            "sessions_used": 0,
        }


class IngestJSON(BaseModel):
    text: str
    source: str = "inbox"
    sender: str = ""
    group_name: str = ""
    target_id: str = ""
    dedup_key: str | None = None


class DraftUpdate(BaseModel):
    content: str | None = None
    status: str | None = None


class CalibrateBifrost(BaseModel):
    gemini_pack_count: int | None = None
    gemini_daily_limit: int | None = None
    reset: bool = False


class GeminiAutoSave(BaseModel):
    title: str = ""
    content: str
    kind: str = "auto"  # "spec" | "doc" | "auto"
    url: str = ""


class FeedbackBody(BaseModel):
    label: str  # "important" | "noise"


class GeminiRunBody(BaseModel):
    prompt: str
    title: str = ""
    prefer: str = "auto"  # "auto" | "cli" | "api"
    save_to_hub: bool = True


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    db = HeimdallDB(cfg.db_path, cfg.attachments_dir, cfg.digest_file)
    gatekeeper = GatekeeperMonitor(cfg)
    nc_listener = MacOSNotificationListener()
    att_watcher = LocalAttachmentsWatcher(cfg.inbox_drop_dir, cfg.attachments_dir)

    last_purge_day = {"value": date.today().isoformat()}
    # Event-centric batching buffer: groups burst messages from the same QQ chat/group before Qwen synthesis
    # Key: (source, chat_key) -> {"messages": [...], "attachments": [...], "last_ts": float, "group_name": str, "sender": str}
    event_buffers: dict[tuple[str, str], dict[str, Any]] = {}
    BATCH_QUIET_SECONDS = 20.0
    BATCH_MAX_MESSAGES = 12

    async def flush_event_group(key: tuple[str, str]) -> dict[str, Any] | None:
        buf = event_buffers.pop(key, None)
        if not buf:
            return None
        source, _ = key
        if source == "wechat":
            return None
        msgs = buf["messages"]
        atts = buf["attachments"]
        group_name = buf["group_name"]
        sender = buf["sender"]

        synthesized = await synthesize_event_with_qwen(
            msgs,
            ollama_base_url=cfg.ollama_base_url,
            model=cfg.ollama_model,
            group_name=group_name or sender,
            attachments=atts,
        )
        if synthesized.get("ignore"):
            return {"ignored": True, "msg_count": len(msgs)}

        item = db.add_item(
            source=source,
            category=synthesized["category"],
            title=synthesized["title"],
            summary=synthesized["summary"],
            sender=sender,
            group_name=group_name,
            deadline=synthesized.get("deadline", ""),
            action_needed=synthesized.get("action_needed", ""),
            msg_count=len(msgs),
        )
        saved_atts = []
        for att in atts:
            saved_atts.append(
                db.add_attachment(
                    item_id=item["id"],
                    filename=att["filename"],
                    stored_path=att["stored_path"],
                    mime_type=att.get("mime_type", "application/octet-stream"),
                )
            )
        _rebuild_digest_md()
        return {"item": item, "attachments": saved_atts}

    def enqueue_message(
        *,
        text: str,
        source: str,
        sender: str = "",
        group_name: str = "",
        attachments: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str] | None:
        if source == "wechat":
            return None
        chat_key = (group_name or sender or "default").strip()
        key = (source, chat_key)
        now_t = time.time()
        buf = event_buffers.setdefault(
            key,
            {
                "messages": [],
                "attachments": [],
                "last_ts": now_t,
                "group_name": group_name,
                "sender": sender,
            },
        )
        if text.strip():
            buf["messages"].append(
                {
                    "sender": sender or group_name or "群成员",
                    "text": text.strip(),
                    "ts": datetime.now().strftime("%H:%M"),
                }
            )
        if attachments:
            buf["attachments"].extend(attachments)
        buf["last_ts"] = now_t
        return key

    async def ingest_event(
        *,
        text: str,
        source: str,
        sender: str = "",
        group_name: str = "",
        target_id: str = "",
        dedup_key: str | None = None,
        attachments: list[dict[str, Any]] | None = None,
        immediate: bool = True,
    ) -> dict[str, Any]:
        if source == "wechat":
            return {"ignored": True, "reason": "wechat_disabled"}
        key = enqueue_message(
            text=text,
            source=source,
            sender=sender,
            group_name=group_name,
            attachments=attachments,
        )
        if key and (immediate or len(event_buffers[key]["messages"]) >= BATCH_MAX_MESSAGES):
            res = await flush_event_group(key)
            return res or {"ignored": True}
        return {"buffered": True, "chat": group_name or sender}

    def _rebuild_digest_md() -> None:
        items = db.list_today_items()
        lines = [f"# Heimdall 当日简报 ({date.today().isoformat()})\n"]
        labels = [
            ("high_priority", "## 高优先级待办"),
            ("tech_learning", "## 技术 / 学习待解决"),
            ("archived", "## 已静默归档"),
        ]
        for cat, heading in labels:
            group = [x for x in items if x["category"] == cat]
            if not group:
                continue
            lines.append(heading)
            for x in group:
                att_note = f" [附件×{len(x['attachments'])}]" if x["attachments"] else ""
                lines.append(f"- **{x['title']}** ({x['source']}): {x['summary']}{att_note}")
            lines.append("")
        try:
            cfg.digest_file.write_text("\n".join(lines), encoding="utf-8")
        except OSError:
            pass

    async def background_loop() -> None:
        while True:
            try:
                now = datetime.now()
                today_s = now.date().isoformat()
                # Daily automatic burn-after-reading purge at 23:59 or day rollover
                if today_s != last_purge_day["value"] or (now.hour == 23 and now.minute == 59 and now.second < 10):
                    db.purge_expired(keep_day=today_s, purge_all=(now.hour == 23 and now.minute == 59))
                    last_purge_day["value"] = today_s

                # 1. Gemini Gatekeeper tick
                await gatekeeper.tick(now)

                # 2. Poll ~/Hub/00_inbox.md (if non-empty, ingest and clear)
                if cfg.inbox_file.exists():
                    raw_inbox = cfg.inbox_file.read_text(encoding="utf-8").strip()
                    if raw_inbox:
                        cfg.inbox_file.write_text("", encoding="utf-8")
                        for block in [b.strip() for b in raw_inbox.split("\n---\n") if b.strip()]:
                            await ingest_event(text=block, source="inbox")

                # 3. Poll macOS Notification Center (QQ only — buffered by conversation)
                if cfg.enable_macos_nc_listener:
                    for ev in nc_listener.poll_new_messages():
                        enqueue_message(
                            text=ev["text"],
                            source=ev["source"],
                            sender=ev["sender"],
                            group_name=ev["group_name"],
                        )

                # 4. Poll local attachments dropzone + QQ received files (buffered)
                if cfg.enable_attachments_watcher:
                    for f in att_watcher.poll_new_files():
                        enqueue_message(
                            text=f"发送了文件：{f['filename']}",
                            source=f["source"],
                            group_name="QQ 文件" if f["source"] == "qq" else "收件箱",
                            attachments=[f],
                        )

                # 5. Flush quiet event buffers (20s quiet window or >= 12 msgs)
                now_t = time.time()
                ready_keys = [
                    k for k, b in list(event_buffers.items())
                    if (now_t - b["last_ts"] >= BATCH_QUIET_SECONDS) or (len(b["messages"]) >= BATCH_MAX_MESSAGES)
                ]
                for rk in ready_keys:
                    await flush_event_group(rk)
            except Exception:
                pass
            await asyncio.sleep(3.0)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.purge_expired()
        task = asyncio.create_task(background_loop())
        try:
            yield
        finally:
            task.cancel()

    app = FastAPI(title="Heimdall v2.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.db = db
    app.state.cfg = cfg

    @app.middleware("http")
    async def optional_token_guard(request: Request, call_next):
        if cfg.access_token and request.url.path.startswith("/api/"):
            # Allow localhost extension & local scripts without forcing token
            client_host = request.client.host if request.client else ""
            if client_host not in ("127.0.0.1", "::1", "testclient"):
                auth = request.headers.get("authorization", "")
                q_tok = request.query_params.get("token", "")
                if auth != f"Bearer {cfg.access_token}" and q_tok != cfg.access_token:
                    from fastapi.responses import JSONResponse
                    return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    async def serve_index() -> HTMLResponse:
        return HTMLResponse((WEB_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/icon.svg")
    async def serve_icon() -> FileResponse:
        return FileResponse(WEB_DIR / "icon.svg", media_type="image/svg+xml")

    @app.get("/manifest.json")
    async def serve_manifest() -> FileResponse:
        return FileResponse(WEB_DIR / "manifest.json", media_type="application/manifest+json")

    @app.get("/sw.js")
    async def serve_sw() -> FileResponse:
        return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript")

    @app.get("/api/feed")
    async def get_today_feed() -> dict[str, Any]:
        return {
            "date": date.today().isoformat(),
            "ephemeral": True,
            "items": db.list_today_items(),
        }

    @app.get("/api/drafts")
    async def get_today_drafts() -> dict[str, Any]:
        return {
            "date": date.today().isoformat(),
            "drafts": db.list_today_drafts(),
        }

    @app.patch("/api/drafts/{draft_id}")
    async def patch_draft(draft_id: str, body: DraftUpdate) -> dict[str, Any]:
        updated = db.update_draft(draft_id, content=body.content, status=body.status)
        if not updated:
            raise HTTPException(status_code=404, detail="Draft not found for today")
        return {"draft": updated}

    @app.post("/api/drafts/{draft_id}/send")
    async def send_draft(draft_id: str) -> dict[str, Any]:
        drafts = [d for d in db.list_today_drafts() if d["id"] == draft_id]
        if not drafts:
            raise HTTPException(status_code=404, detail="Draft not found")
        draft = drafts[0]
        if draft["channel"] == "qq" and draft["target_id"]:
            res = await send_onebot_reply(
                onebot_http_url=cfg.onebot_http_url,
                access_token=cfg.onebot_access_token,
                target_id=draft["target_id"],
                message=draft["content"],
            )
            if not res.get("ok"):
                raise HTTPException(status_code=502, detail=res.get("error", "OneBot send failed"))
            db.update_draft(draft_id, status="sent")
            return {"ok": True, "mode": "onebot", "result": res}
        db.update_draft(draft_id, status="copied")
        return {"ok": True, "mode": "manual_copy"}

    @app.post("/api/ingest")
    async def api_ingest_json(body: IngestJSON) -> dict[str, Any]:
        return await ingest_event(
            text=body.text,
            source=body.source,
            sender=body.sender,
            group_name=body.group_name,
            target_id=body.target_id,
            dedup_key=body.dedup_key,
        )

    @app.post("/api/ingest/upload")
    async def api_ingest_upload(
        text: str = Form(""),
        source: str = Form("inbox"),
        sender: str = Form(""),
        group_name: str = Form(""),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        orig_name = Path(file.filename or "upload.bin").name
        safe_name = f"{uuid.uuid4().hex[:8]}_{orig_name}"
        dest = cfg.attachments_dir / safe_name
        content = await file.read()
        dest.write_bytes(content)
        mime = file.content_type or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
        summary_text = text.strip() or f"附带文件：{orig_name}"
        return await ingest_event(
            text=summary_text,
            source=source,
            sender=sender,
            group_name=group_name,
            attachments=[{"filename": orig_name, "stored_path": dest, "mime_type": mime}],
        )

    @app.post("/api/connectors/onebot")
    async def onebot_webhook(request: Request) -> dict[str, Any]:
        payload = await request.json()
        parsed = parse_onebot_event(payload)
        if not parsed:
            return {"ignored": True}
        atts = await download_onebot_media(parsed["media_urls"], cfg.attachments_dir)
        res = await ingest_event(
            text=parsed["text"],
            source="qq",
            sender=parsed["sender"],
            group_name=parsed["group_name"],
            target_id=parsed["target_id"],
            dedup_key=parsed["dedup_key"],
            attachments=atts,
            immediate=False,
        )
        return {"ok": True, **res}

    @app.post("/api/flush")
    async def flush_pending_events() -> dict[str, Any]:
        flushed = []
        for k in list(event_buffers.keys()):
            r = await flush_event_group(k)
            if r:
                flushed.append(r)
        return {"flushed": len(flushed), "results": flushed}

    @app.get("/api/attachments/{att_id}/download")
    async def download_attachment(att_id: str) -> FileResponse:
        att = db.get_attachment(att_id)
        if not att:
            raise HTTPException(status_code=404, detail="Attachment expired or not found")
        p = Path(att["stored_path"])
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Attachment file already purged")
        return FileResponse(
            path=p,
            filename=att["filename"],
            media_type=att["mime_type"],
            headers={"Content-Disposition": f'attachment; filename="{att["filename"]}"'},
        )

    @app.post("/api/attachments/{att_id}/mark-saved")
    async def mark_saved(att_id: str) -> dict[str, Any]:
        db.mark_attachment_saved(att_id)
        return {"ok": True}

    @app.get("/api/bifrost")
    async def get_bifrost() -> dict[str, Any]:
        # Sync ~/Hub/.bifrost_state.json if CLI pack/save updated it
        if cfg.bifrost_state_file.exists():
            try:
                st = json.loads(cfg.bifrost_state_file.read_text(encoding="utf-8"))
                if st.get("date") == date.today().isoformat():
                    db.update_bifrost_metrics(
                        pack_set=int(st.get("gemini_pack_count", 0)),
                        spec_updated_at=st.get("spec_updated_at"),
                    )
            except Exception:
                pass

        metrics = db.get_bifrost_metrics(default_limit=cfg.gemini_daily_limit)
        gemini = await gatekeeper.tick()
        ollama = await get_ollama_memory_status(cfg.ollama_base_url)
        gravity = await _fetch_gravity_status(cfg.gravity_api_url)
        free_gb = _system_free_memory_gb()

        spec_mtime = metrics.get("spec_updated_at")
        if not spec_mtime and cfg.spec_file.exists() and cfg.spec_file.stat().st_size > 0:
            spec_mtime = datetime.fromtimestamp(cfg.spec_file.stat().st_mtime).isoformat(timespec="seconds")

        ag_tag = "AG RUN" if gravity["antigravity_running"] else "AG IDLE"
        gm_tag = (
            f"GM OPEN {gemini['minutes_remaining']}m ({metrics['gemini_pack_count']}/{metrics['gemini_daily_limit']})"
            if gemini["allowed"]
            else f"GM LOCKED ({metrics['gemini_pack_count']}/{metrics['gemini_daily_limit']})"
        )
        qw_tag = f"QW {ollama['memory_gb']:.1f}G"
        menubar_text = f"{gm_tag} · {ag_tag} · {qw_tag}"

        return {
            "date": date.today().isoformat(),
            "menubar_text": menubar_text,
            "gemini": {
                **gemini,
                "pack_count": metrics["gemini_pack_count"],
                "daily_limit": metrics["gemini_daily_limit"],
            },
            "ollama": {
                **ollama,
                "model": cfg.ollama_model,
                "system_free_gb": free_gb,
            },
            "gravity": {
                **gravity,
                "status_label": "正在运行反重力" if gravity["antigravity_running"] else "IDLE",
                "ag_exec_count": metrics["ag_exec_count"],
                "spec_updated_at": spec_mtime,
            },
            "listeners": {
                "macos_notifications": nc_listener.status(),
                "qq_onebot_url": cfg.onebot_http_url,
            },
        }

    @app.post("/api/bifrost/pack-hit")
    async def bifrost_pack_hit() -> dict[str, Any]:
        return {"metrics": db.update_bifrost_metrics(pack_delta=1)}

    @app.post("/api/spec/auto-save")
    async def gemini_auto_save(body: GeminiAutoSave) -> dict[str, Any]:
        text = body.content.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Empty content")

        now = datetime.now()
        now_iso = now.isoformat(timespec="seconds")
        outputs_dir = cfg.hub_dir / "outputs"
        outputs_dir.mkdir(parents=True, exist_ok=True)

        # Clean filename slug from title or first heading
        raw_title = body.title.strip()
        if not raw_title:
            first_line = text.splitlines()[0].lstrip("#").strip()
            raw_title = first_line[:24] or "gemini_output"
        safe_title = "".join(c if (c.isalnum() or c in "-_ ") else "_" for c in raw_title).strip().replace(" ", "_")[:36] or "gemini_output"
        out_file = outputs_dir / f"{now.strftime('%Y-%m-%d_%H%M')}_{safe_title}.md"

        header = f"<!-- Saved automatically by Heimdall Bifrost at {now_iso} -->\n"
        if body.url:
            header += f"<!-- Source: {body.url} -->\n"
        full_doc = header + "\n" + text + "\n"
        out_file.write_text(full_doc, encoding="utf-8")

        # Also update ~/Hub/SPEC.md when kind is spec/auto
        kind = body.kind.lower()
        is_spec = kind == "spec" or (kind == "auto" and any(k in text.lower() for k in ("spec", "api", "schema", "接口", "架构", "目录", "代码", "phase")))
        if is_spec:
            cfg.spec_file.write_text(full_doc, encoding="utf-8")

        db.update_bifrost_metrics(spec_updated_at=now_iso)
        try:
            st = json.loads(cfg.bifrost_state_file.read_text(encoding="utf-8")) if cfg.bifrost_state_file.exists() else {}
        except Exception:
            st = {}
        st["date"] = date.today().isoformat()
        st["spec_updated_at"] = now_iso
        st["last_auto_save"] = str(out_file.name)
        cfg.bifrost_state_file.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # Optional mobile push alert
        from backend.gatekeeper import send_mobile_push
        await send_mobile_push(cfg, "Bifrost", f"[Bifrost] Gemini 任务已完成并自动保存：{out_file.name}")

        return {
            "ok": True,
            "saved_file": str(out_file),
            "filename": out_file.name,
            "updated_spec": is_spec,
            "saved_at": now_iso,
        }

    @app.post("/api/gemini/run")
    async def api_gemini_run(body: GeminiRunBody) -> dict[str, Any]:
        from backend.gemini_worker import run_gemini_headless
        res = await run_gemini_headless(
            body.prompt,
            api_key=cfg.gemini_api_key,
            prefer=body.prefer,
        )
        if not res.get("ok"):
            raise HTTPException(status_code=502, detail=res.get("error", "Gemini headless call failed"))
        saved = None
        if body.save_to_hub:
            saved = await gemini_auto_save(
                GeminiAutoSave(title=body.title, content=res["text"], kind="auto")
            )
        return {"ok": True, "backend": res["backend"], "model": res["model"], "text": res["text"], "saved": saved}

    @app.get("/api/outputs")
    async def list_auto_saved_outputs() -> dict[str, Any]:
        outputs_dir = cfg.hub_dir / "outputs"
        if not outputs_dir.exists():
            return {"outputs": []}
        files = sorted(outputs_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:15]
        return {
            "outputs": [
                {
                    "filename": p.name,
                    "size_bytes": p.stat().st_size,
                    "modified_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
                }
                for p in files
            ]
        }

    @app.post("/api/bifrost/calibrate")
    async def bifrost_calibrate(body: CalibrateBifrost) -> dict[str, Any]:
        if body.reset:
            m = db.update_bifrost_metrics(pack_set=0, daily_limit=body.gemini_daily_limit)
        else:
            m = db.update_bifrost_metrics(
                pack_set=body.gemini_pack_count,
                daily_limit=body.gemini_daily_limit,
            )
        return {"metrics": m}

    @app.post("/api/bifrost/ollama/unload")
    async def unload_ollama() -> dict[str, Any]:
        try:
            subprocess.run(
                ["ollama", "stop", cfg.ollama_model],
                capture_output=True,
                text=True,
                timeout=8.0,
            )
            return {"ok": True, "message": f"已卸载 {cfg.ollama_model} 释放内存"}
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    @app.post("/api/items/{item_id}/feedback")
    async def item_feedback(item_id: str, body: FeedbackBody) -> dict[str, Any]:
        if body.label not in ("important", "noise"):
            raise HTTPException(status_code=400, detail="label must be 'important' or 'noise'")
        items = db.list_today_items()
        target = next((x for x in items if x["id"] == item_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="Item not found")

        train_dir = cfg.hub_dir / "training_data"
        train_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "recorded_at": datetime.now().isoformat(timespec="seconds"),
            "label": body.label,
            "source": target["source"],
            "group_name": target["group_name"],
            "sender": target["sender"],
            "title": target["title"],
            "summary": target["summary"],
            "category": target["category"],
            "deadline": target.get("deadline", ""),
            "action_needed": target.get("action_needed", ""),
        }
        with (train_dir / "feedback.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        if body.label == "noise":
            with db._conn() as conn:
                conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            _rebuild_digest_md()

        return {"ok": True, "label": body.label, "removed": body.label == "noise"}

    @app.post("/api/purge")
    async def manual_purge() -> dict[str, Any]:
        return {"purged": db.purge_expired(purge_all=True)}

    return app


app = create_app()
