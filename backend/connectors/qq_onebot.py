"""QQ OneBot v11 (NapCatQQ) connector — real-time message/file ingest and draft reply sender."""

from __future__ import annotations

import mimetypes
import re
import uuid
from pathlib import Path
from typing import Any

import httpx

CQ_IMAGE_RE = re.compile(r"\[CQ:image,[^\]]*url=([^,\]]+)[^\]]*\]")
CQ_FILE_RE = re.compile(r"\[CQ:file,[^\]]*\]")
CQ_ANY_RE = re.compile(r"\[CQ:[^\]]+\]")


def parse_onebot_event(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Parse an OneBot v11 message event (array or CQ-code string) into normalized Heimdall structure."""
    if payload.get("post_type") != "message":
        return None

    msg_type = payload.get("message_type", "private")
    sender_obj = payload.get("sender") or {}
    sender_name = sender_obj.get("card") or sender_obj.get("nickname") or str(payload.get("user_id", ""))
    group_id = payload.get("group_id")
    user_id = payload.get("user_id")
    group_name = f"QQ群 {group_id}" if msg_type == "group" and group_id else ""
    target_id = f"group:{group_id}" if msg_type == "group" and group_id else f"private:{user_id}"

    text_parts: list[str] = []
    media_urls: list[dict[str, str]] = []

    raw_msg = payload.get("message")
    if isinstance(raw_msg, list):
        for seg in raw_msg:
            if not isinstance(seg, dict):
                continue
            stype = seg.get("type")
            sdata = seg.get("data") or {}
            if stype == "text":
                t = str(sdata.get("text", "")).strip()
                if t:
                    text_parts.append(t)
            elif stype == "image":
                url = str(sdata.get("url") or sdata.get("file") or "")
                if url.startswith("http"):
                    media_urls.append({"url": url, "filename": str(sdata.get("file") or "qq_image.jpg"), "kind": "image"})
                    text_parts.append("[图片]")
            elif stype == "file":
                url = str(sdata.get("url") or "")
                fname = str(sdata.get("file") or sdata.get("name") or "qq_file")
                if url.startswith("http"):
                    media_urls.append({"url": url, "filename": fname, "kind": "file"})
                text_parts.append(f"[文件: {fname}]")
    else:
        raw_str = str(payload.get("raw_message") or raw_msg or "")
        for url in CQ_IMAGE_RE.findall(raw_str):
            clean_url = url.replace("&amp;", "&")
            media_urls.append({"url": clean_url, "filename": "qq_image.jpg", "kind": "image"})
        plain = CQ_ANY_RE.sub(" ", raw_str).strip()
        if plain:
            text_parts.append(plain)

    full_text = " ".join(text_parts).strip()
    if not full_text and not media_urls:
        return None

    return {
        "source": "qq",
        "sender": sender_name,
        "group_name": group_name,
        "target_id": target_id,
        "text": full_text or "[媒体消息]",
        "media_urls": media_urls,
        "dedup_key": f"qq:{payload.get('message_id') or uuid.uuid4().hex[:10]}",
    }


async def download_onebot_media(media_urls: list[dict[str, str]], dest_dir: Path) -> list[dict[str, Any]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        for item in media_urls:
            url = item["url"]
            orig_name = Path(item.get("filename") or "attachment.bin").name
            safe_name = f"{uuid.uuid4().hex[:8]}_{orig_name}"
            out_path = dest_dir / safe_name
            try:
                r = await client.get(url)
                r.raise_for_status()
                out_path.write_bytes(r.content)
                mime = r.headers.get("content-type", "").split(";")[0].strip() or (
                    mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
                )
                saved.append({"filename": orig_name, "stored_path": out_path, "mime_type": mime})
            except Exception:
                continue
    return saved


async def send_onebot_reply(
    *,
    onebot_http_url: str,
    access_token: str,
    target_id: str,
    message: str,
) -> dict[str, Any]:
    """Send an approved draft reply back to QQ via OneBot v11 HTTP API."""
    if ":" not in target_id:
        return {"ok": False, "error": f"无效的 QQ 目标 ID: {target_id}"}

    kind, raw_id = target_id.split(":", 1)
    headers = {"Content-Type": "application/json"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"

    if kind == "group":
        endpoint = f"{onebot_http_url}/send_group_msg"
        body = {"group_id": int(raw_id), "message": message}
    else:
        endpoint = f"{onebot_http_url}/send_private_msg"
        body = {"user_id": int(raw_id), "message": message}

    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.post(endpoint, json=body, headers=headers)
            r.raise_for_status()
            return {"ok": True, "response": r.json()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
