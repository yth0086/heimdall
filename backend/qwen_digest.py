"""Headless local Ollama (qwen3.5:9b) triage & future-draft engine.

Never exposes a chat window; strictly transforms raw inbox/message text into
structured triage items and restrained reply drafts.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

TRIAGE_SYSTEM_PROMPT = """你是 Heimdall 后台静默事务清洗引擎。你的任务是将杂乱的群消息/私聊/备忘提炼为极简、零噪音的结构化事务卡片。
严格输出合法 JSON（不要 markdown 代码块，不要废话）：
{
  "category": "high_priority" | "tech_learning" | "archived",
  "title": "不超过24字的凝练标题",
  "summary": "不超过90字的客观事实摘要（保留截止时间、人名、附件说明）",
  "needs_reply": true | false,
  "draft_reply": "若 needs_reply 为 true，生成一句克制、得体、简洁的回复草稿；否则为空字符串"
}"""


def _extract_json(text: str) -> dict[str, Any] | None:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def _heuristic_fallback(raw_text: str, sender: str = "", group_name: str = "") -> dict[str, Any]:
    text = raw_text.strip()
    low = text.lower()
    high_kw = ("截止", "deadline", "提交", "开会", "通知", "签字", "汇报", "紧急", "明天", "今天", "作业", "请回复", "确认")
    tech_kw = ("bug", "报错", "代码", "模型", "论文", "仿真", "stm32", "openmv", "abaqus", "github", "api", "算法")

    if any(k in low for k in high_kw):
        cat = "high_priority"
        needs_reply = any(k in low for k in ("请回复", "确认", "收到", "发我", "?", "？"))
    elif any(k in low for k in tech_kw):
        cat = "tech_learning"
        needs_reply = False
    else:
        cat = "archived"
        needs_reply = False

    prefix = f"[{group_name}] " if group_name else (f"[{sender}] " if sender else "")
    title = (prefix + text.splitlines()[0])[:28]
    summary = text[:120]
    draft = "收到，我稍后核对完同步你。" if needs_reply else ""
    return {
        "category": cat,
        "title": title or "新事务",
        "summary": summary,
        "needs_reply": needs_reply,
        "draft_reply": draft,
    }


async def triage_with_qwen(
    raw_text: str,
    *,
    ollama_base_url: str,
    model: str = "qwen3.5:9b",
    sender: str = "",
    group_name: str = "",
    timeout_sec: float = 25.0,
) -> dict[str, Any]:
    """Call local headless Ollama /api/generate; fall back cleanly if Ollama is unloaded/offline."""
    prompt = f"来源群聊：{group_name or '私聊/收件箱'}\n发送人：{sender or '未知'}\n原文：\n{raw_text.strip()}"
    payload = {
        "model": model,
        "system": TRIAGE_SYSTEM_PROMPT,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.2, "num_predict": 320},
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            resp = await client.post(f"{ollama_base_url}/api/generate", json=payload)
            resp.raise_for_status()
            data = resp.json()
            parsed = _extract_json(data.get("response", ""))
            if parsed and isinstance(parsed.get("title"), str) and isinstance(parsed.get("summary"), str):
                cat = parsed.get("category", "high_priority")
                if cat not in ("high_priority", "tech_learning", "archived"):
                    cat = "high_priority"
                return {
                    "category": cat,
                    "title": parsed["title"].strip()[:40],
                    "summary": parsed["summary"].strip()[:160],
                    "needs_reply": bool(parsed.get("needs_reply", False)),
                    "draft_reply": str(parsed.get("draft_reply", "")).strip(),
                }
    except Exception:
        pass
    return _heuristic_fallback(raw_text, sender=sender, group_name=group_name)


async def get_ollama_memory_status(ollama_base_url: str) -> dict[str, Any]:
    """Poll /api/ps to report exact VRAM/RAM used by loaded Ollama models."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{ollama_base_url}/api/ps")
            resp.raise_for_status()
            models = resp.json().get("models", [])
            total_bytes = sum(int(m.get("size", 0) or 0) for m in models)
            names = [m.get("name", "") for m in models]
            return {
                "online": True,
                "loaded_models": names,
                "memory_gb": round(total_bytes / (1024**3), 2),
                "loaded": len(models) > 0,
            }
    except Exception:
        return {"online": False, "loaded_models": [], "memory_gb": 0.0, "loaded": False}
