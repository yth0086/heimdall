<div align="center">

# Heimdall v2.0

**Silent personal triage hub, ephemeral burn-after-reading feed, local AI assistant, and Bifrost compute bridge.**

**English** | [简体中文](./README.zh-CN.md)

</div>

---

## Why Heimdall?

Group chats (QQ / WeChat), scattered files, and multi-machine AI workflows constantly pull you out of deep focus. **Heimdall** acts as a silent, monochrome gatekeeper between incoming noise and your attention:

- **Today-only ephemeral memory (23:59 auto-purge)**: Every night at `23:59`, Heimdall physically purges `items`, `drafts`, `~/Hub/attachments/`, and `~/Hub/digest.md`. Nothing piles up into an anxious backlog.
- **Headless local AI triage (Ollama `qwen3.5:9b`)**: No distracting chat window—your local model silently triages incoming messages in the background and prepares concise reply drafts for you to approve or ignore.
- **QQ & WeChat ingestion without opening chat apps**: Pulls real-time messages, attachments, and files via **QQ OneBot v11 (NapCatQQ)** and a read-only **macOS Notification Center listener** (`usernoted`).
- **Bifrost compute bridge & system HUD**: Unifies `pack` / `save` CLI workflows, Gemini window Gatekeeper (Mihomo/Clash API + Bark/ntfy push), Ollama RAM monitoring & one-click model unload, and Gravity running-status indicators in a monochrome macOS Menu Bar HUD.

---

## Architecture

| Component | Stack & Role |
| :--- | :--- |
| **Backend (`backend/`)** | Python 3 + FastAPI + SQLite — strictly today-only database with scheduled `23:59` physical wipe. |
| **Headless Local Model** | Ollama (`qwen3.5:9b`) — background triage & reply-draft generation with zero chat UI. |
| **QQ Connector** | OneBot v11 webhook (`POST /api/connectors/onebot`, compatible with NapCatQQ) for real-time group/private messages, media/files, and one-tap draft send-back. |
| **macOS Notification Listener** | Read-only listener on `group.com.apple.usernoted/db2/db` capturing WeChat & QQ notifications plus local received-file watching. |
| **Bifrost Bridge (`~/Hub/scripts/`)** | `pack` / `save` CLI utilities, Gemini Gatekeeper (Mihomo/Clash policy control + Bark/ntfy notifications), Ollama RAM monitor & unload trigger, Gravity status probe. |
| **macOS Native Client (`macos/`)** | SwiftUI app (`HeimdallApp.swift`) with monochrome `MenuBarExtra` HUD (e.g. `GM LOCKED (0/20) · AG IDLE · QW 6.2G`). |
| **Mobile PWA (`web/`)** | Single-column, distraction-free X-style feed with one-tap **Save to Files** (Web Share API + direct attachment download). |

---

## Installation & Quick Start

### 1. Configure Environment & Start Backend
```bash
cp .env.example .env
# Edit .env to set your OneBot secret, Ollama endpoint, Clash/Mihomo API, and Bark/ntfy push keys
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8787
```

### 2. Build & Install macOS Native App
```bash
bash macos/build_macos_app.sh
cp -R dist/macOS/Heimdall.app /Applications/Heimdall.app
```

### 3. Open Mobile PWA
- Visit `http://<your-mac-lan-ip>:8787/` on your phone browser and add it to your Home Screen for the single-column triage feed and one-tap file saving.

---

## How to Use

1. **Silent Triage Feed (Desktop & Mobile PWA)**:
   - Incoming QQ/WeChat notifications and files appear in a calm, single-column monochrome stream ranked by local `qwen3.5:9b`.
   - Tap any attachment to save directly to your phone's Files app (`Save to Files`), or approve/send a pre-drafted QQ reply back via OneBot without ever opening QQ.
2. **Menu Bar HUD (`Heimdall.app`)**:
   - Glance at the top bar for live system status (`GM LOCKED · AG IDLE · QW 6.2G`): Gemini window lock state, Antigravity activity, and Ollama VRAM/RAM footprint.
   - Click **Unload Ollama** anytime to free unified memory immediately.
3. **Bifrost CLI (`pack` / `save`)**:
   - Use `~/Hub/scripts/` helpers to package context or save outputs cleanly between sessions before the `23:59` ephemeral purge resets the slate for tomorrow.

---

## License

MIT
