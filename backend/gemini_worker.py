"""Headless 24/7 Gemini worker — supports BOTH official gemini-cli (OAuth free tier) and AI Studio REST API."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx


def _find_gemini_cli() -> str | None:
    local_bin = Path.home() / ".local" / "bin" / "gemini"
    if local_bin.is_file():
        return str(local_bin)
    return shutil.which("gemini")


async def run_gemini_api(
    prompt: str,
    *,
    api_key: str,
    model: str = "gemini-3.5-flash-lite",
    timeout_sec: float = 60.0,
) -> dict[str, Any]:
    if not api_key:
        return {"ok": False, "error": "GEMINI_API_KEY not configured"}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4},
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            r = await client.post(url, params={"key": api_key}, json=payload)
            if r.status_code >= 400:
                return {"ok": False, "status_code": r.status_code, "error": r.text[:300]}
            data = r.json()
            cands = data.get("candidates") or []
            parts = (cands[0].get("content", {}).get("parts") or []) if cands else []
            text = "\n".join(str(p.get("text", "")) for p in parts if p.get("text")).strip()
            if not text:
                return {"ok": False, "error": "Empty Gemini API response"}
            return {"ok": True, "backend": "api", "model": model, "text": text}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def run_gemini_cli(prompt: str, *, timeout_sec: float = 120.0) -> dict[str, Any]:
    cli = _find_gemini_cli()
    if not cli:
        return {"ok": False, "error": "gemini-cli not installed"}
    env = os.environ.copy()
    local_bin = str(Path.home() / ".local" / "bin")
    node_bin = str(Path.home() / ".local" / "node" / "bin")
    env["PATH"] = f"{local_bin}:{node_bin}:{env.get('PATH', '')}"
    try:
        out = subprocess.run(
            [cli, "-p", prompt],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            env=env,
        )
        if out.returncode != 0:
            return {"ok": False, "error": (out.stderr or out.stdout)[:300]}
        text = out.stdout.strip()
        if not text:
            return {"ok": False, "error": "Empty gemini-cli output"}
        return {"ok": True, "backend": "cli", "model": "gemini-cli", "text": text}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def run_gemini_headless(
    prompt: str,
    *,
    api_key: str = "",
    prefer: str = "auto",
    model: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    """Run headless Gemini: prefers gemini-cli (1000 req/day free) when available, falls back to AI Studio API."""
    if prefer == "api":
        return await run_gemini_api(prompt, api_key=api_key, model=model)
    if prefer == "cli":
        return run_gemini_cli(prompt)

    # auto: try CLI first if installed, else API
    if _find_gemini_cli():
        res = run_gemini_cli(prompt)
        if res.get("ok"):
            return res
    return await run_gemini_api(prompt, api_key=api_key, model=model)
