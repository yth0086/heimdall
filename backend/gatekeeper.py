"""Bifrost Gemini Window Gatekeeper — schedule evaluator, Mihomo/Clash API lock, and Bark/ntfy push."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from backend.config import Settings


def _to_minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def evaluate_gemini_window(now: datetime, windows: list[tuple[str, str]]) -> dict[str, Any]:
    cur_sec = now.hour * 3600 + now.minute * 60 + now.second
    ordered = sorted(windows, key=lambda w: _to_minutes(w[0]))

    for start_s, end_s in ordered:
        s_sec = _to_minutes(start_s) * 60
        e_sec = _to_minutes(end_s) * 60
        if s_sec <= cur_sec < e_sec:
            rem = e_sec - cur_sec
            return {
                "state": "OPEN",
                "allowed": True,
                "active_window": f"{start_s}-{end_s}",
                "next_window": None,
                "seconds_remaining": rem,
                "minutes_remaining": max(1, (rem + 59) // 60),
                "schedule": [f"{a}-{b}" for a, b in ordered],
            }

    next_start_s, next_end_s = ordered[0]
    next_delta = (24 * 3600 - cur_sec) + _to_minutes(next_start_s) * 60
    for start_s, end_s in ordered:
        s_sec = _to_minutes(start_s) * 60
        if s_sec > cur_sec:
            next_start_s, next_end_s = start_s, end_s
            next_delta = s_sec - cur_sec
            break

    return {
        "state": "LOCKED",
        "allowed": False,
        "active_window": None,
        "next_window": f"{next_start_s}-{next_end_s}",
        "seconds_remaining": next_delta,
        "minutes_remaining": max(1, (next_delta + 59) // 60),
        "schedule": [f"{a}-{b}" for a, b in ordered],
    }


async def send_mobile_push(settings: Settings, title: str, body: str) -> bool:
    """Send minimalist status alert via Bark and/or ntfy."""
    sent = False
    async with httpx.AsyncClient(timeout=5.0) as client:
        if settings.bark_url:
            try:
                base = settings.bark_url.rstrip("/")
                url = f"{base}/{quote(title)}/{quote(body)}"
                r = await client.get(url)
                if r.status_code < 400:
                    sent = True
            except Exception:
                pass
        if settings.ntfy_url:
            try:
                r = await client.post(
                    settings.ntfy_url,
                    content=body.encode("utf-8"),
                    headers={"Title": title},
                )
                if r.status_code < 400:
                    sent = True
            except Exception:
                pass
    return sent


async def apply_mihomo_gemini_lock(settings: Settings, *, allow: bool) -> dict[str, Any]:
    """Toggle Gemini proxy group via local Mihomo/Clash Verge External Controller."""
    target_proxy = "DIRECT" if allow else "REJECT"
    headers = {}
    if settings.mihomo_secret:
        headers["Authorization"] = f"Bearer {settings.mihomo_secret}"

    transport = None
    base_url = settings.mihomo_api_url
    if settings.mihomo_unix_sock:
        transport = httpx.AsyncHTTPTransport(uds=settings.mihomo_unix_sock)
        base_url = "http://localhost"

    try:
        async with httpx.AsyncClient(transport=transport, timeout=2.5) as client:
            r = await client.put(
                f"{base_url}/proxies/Gemini",
                json={"name": target_proxy},
                headers=headers,
            )
            return {"ok": r.status_code < 400, "status_code": r.status_code, "target": target_proxy}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "target": target_proxy}


class GatekeeperMonitor:
    """Tracks OPEN/LOCKED transitions, enforces Mihomo lock, and triggers iPhone push."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.last_state: str | None = None
        self.last_mihomo_result: dict[str, Any] = {"ok": False, "target": "UNKNOWN"}

    async def tick(self, now: datetime | None = None) -> dict[str, Any]:
        ts = now or datetime.now()
        status = evaluate_gemini_window(ts, self.settings.gemini_windows)
        cur = status["state"]

        if self.last_state is not None and cur != self.last_state:
            self.last_mihomo_result = await apply_mihomo_gemini_lock(
                self.settings, allow=(cur == "OPEN")
            )
            if cur == "OPEN":
                mins = status["minutes_remaining"]
                await send_mobile_push(
                    self.settings,
                    "Bifrost",
                    f"[Bifrost] Gemini 窗口已解锁（剩余 {mins}m）",
                )
            else:
                await send_mobile_push(
                    self.settings,
                    "Bifrost",
                    "[Bifrost] Gemini 窗口已关闭，网络层已锁定",
                )
        self.last_state = cur
        status["mihomo"] = self.last_mihomo_result
        return status
