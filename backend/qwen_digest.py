"""Headless local Ollama (qwen3.5:9b) event-centric synthesis engine.

Aggregates a burst of raw QQ messages from the same chat/group into ONE clean,
human-readable event card — filtering out chatter/noise and highlighting deadline & action.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

EVENT_SYNTHESIS_PROMPT = """你是用户的私人事务整理官，负责阅读 QQ 群/私聊里的一组连续消息，将其整合成一条**极度清晰、一眼看懂的人话事件简报**。

严格遵守以下原则：
1. **过滤噪音**：如果这组消息只是闲聊、刷屏、表情包、"收到/好的/哈哈/谢谢"、转发广告、与用户无关的日常水群，直接输出 {"ignore": true}。
2. **按事件整合，禁止机械复读**：把多条零散发言融合成完整的一件事，说清「发生了什么、谁提到的、什么时候截止、需要我做什么」。
3. **自然人话，禁止机器腔**：
   - 标题不超过 22 字，直接说事（例如「大创项目 BOM 预算表需确认」），**严禁**出现中括号套娃（如 `[群名] [测试]`）、**严禁**写「收到未知发送人的文件附件」这种废话。
   - 正文 1~3 句流畅中文，重点信息放前面。
   - 若有明确时间或截止节点，单独填入 `deadline`（如「明天 15:00」）；没有则留空 `""`。
   - 若需要用户本人采取行动，用一句短语填入 `action_needed`（如「核对预算表并在群里回复确认」）；仅知悉则留空 `""`。

严格输出合法 JSON（不要 markdown 代码块，不要解释）：
{
  "ignore": false,
  "category": "high_priority" | "tech_learning" | "archived",
  "title": "一句清晰的事件标题",
  "deadline": "明确截止时间或空字符串",
  "summary": "1~3句通顺易懂的事件整合说明",
  "action_needed": "需要用户做的具体动作或空字符串"
}"""

NOISE_ONLY_RE = re.compile(
    r"^(收到|好的|好哒|嗯+|哦+|ok|okay|哈哈+|谢谢|感谢|1|\+1|👍|👌|\[表情\]|\[图片\]|\[语音\]|\[动画表情\])[\s!！。.~～]*$",
    re.IGNORECASE,
)


def _extract_json(text: str) -> dict[str, Any] | None:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def _heuristic_event_fallback(
    messages: list[dict[str, Any]],
    *,
    group_name: str = "",
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    texts = [str(m.get("text", "")).strip() for m in messages if str(m.get("text", "")).strip()]
    atts = attachments or []

    # Drop pure chatter if no attachments
    if not atts and all(NOISE_ONLY_RE.match(t) for t in texts):
        return {"ignore": True}

    joined = "；".join(texts)
    low = joined.lower()
    high_kw = ("截止", "deadline", "提交", "开会", "通知", "签字", "汇报", "紧急", "明天", "今天", "作业", "请回复", "确认", "考试", "答辩")
    tech_kw = ("bug", "报错", "代码", "模型", "论文", "仿真", "stm32", "openmv", "abaqus", "github", "api", "算法", "资料", "课件", "ppt")

    if any(k in low for k in high_kw):
        cat = "high_priority"
    elif any(k in low for k in tech_kw) or atts:
        cat = "tech_learning"
    else:
        cat = "archived"

    # Extract simple time hint
    deadline = ""
    tm = re.search(r"((?:今天|明天|后天|本周[一二三四五六日天]|周[一二三四五六日天]|\d{1,2}月\d{1,2}[日号])(?:\s*(?:上午|下午|晚上)?\s*\d{1,2}[:：点]\d{0,2})?)", joined)
    if tm:
        deadline = tm.group(1).strip()

    first_clean = re.sub(r"^\[[^\]]+\]\s*", "", texts[0] if texts else "").strip()
    if atts and not first_clean:
        title = f"{group_name or 'QQ'} 发来 {len(atts)} 份文件" if len(atts) > 1 else f"新文件：{atts[0]['filename'][:18]}"
        summary = f"附带文件：{', '.join(a['filename'] for a in atts[:3])}" + (" 等。" if len(atts) > 3 else "。")
    else:
        title = (first_clean[:22] + ("…" if len(first_clean) > 22 else "")) or "QQ 新动态"
        summary = joined[:160]

    action = "请查看并按需回复确认" if cat == "high_priority" else ""
    return {
        "ignore": False,
        "category": cat,
        "title": title,
        "deadline": deadline,
        "summary": summary,
        "action_needed": action,
    }


async def synthesize_event_with_qwen(
    messages: list[dict[str, Any]],
    *,
    ollama_base_url: str,
    model: str = "qwen3.5:9b",
    group_name: str = "",
    attachments: list[dict[str, Any]] | None = None,
    timeout_sec: float = 35.0,
) -> dict[str, Any]:
    """Synthesize a batch of messages + attachments from one QQ chat into ONE readable event."""
    atts = attachments or []
    lines = []
    for m in messages:
        who = m.get("sender") or "群成员"
        ts = str(m.get("ts") or "")
        txt = str(m.get("text") or "").strip()
        if txt:
            lines.append(f"[{ts}] {who}: {txt}" if ts else f"{who}: {txt}")

    # Fast local filter before even waking Ollama
    if not atts and lines and all(NOISE_ONLY_RE.match(str(m.get("text") or "").strip()) for m in messages):
        return {"ignore": True}

    att_block = ""
    if atts:
        att_names = ", ".join(a["filename"] for a in atts[:10])
        att_block = f"\n附带文件（共 {len(atts)} 个）：{att_names}"

    prompt = (
        f"对话来源：{group_name or 'QQ 私聊'}\n"
        f"消息记录（共 {len(lines)} 条）：\n"
        + "\n".join(lines)
        + att_block
    )

    payload = {
        "model": model,
        "system": EVENT_SYNTHESIS_PROMPT,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.2, "num_predict": 360},
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            resp = await client.post(f"{ollama_base_url}/api/generate", json=payload)
            resp.raise_for_status()
            parsed = _extract_json(resp.json().get("response", ""))
            if parsed:
                if parsed.get("ignore") is True and not atts:
                    return {"ignore": True}
                title = str(parsed.get("title") or "").strip()
                summary = str(parsed.get("summary") or "").strip()
                if title and summary:
                    cat = parsed.get("category", "high_priority")
                    if cat not in ("high_priority", "tech_learning", "archived"):
                        cat = "high_priority"
                    return {
                        "ignore": False,
                        "category": cat,
                        "title": title[:36],
                        "deadline": str(parsed.get("deadline") or "").strip()[:32],
                        "summary": summary[:220],
                        "action_needed": str(parsed.get("action_needed") or "").strip()[:80],
                    }
    except Exception:
        pass

    return _heuristic_event_fallback(messages, group_name=group_name, attachments=atts)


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
