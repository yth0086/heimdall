# Heimdall v2.0

Silent personal triage hub, ephemeral burn-after-reading feed, Bifrost compute bridge, and QQ/WeChat listener — designed with strict monochrome architectural restraint.

## Architecture
- **Backend**: Python 3 + FastAPI + SQLite (`backend/`) — strictly today-only storage with automatic 23:59 physical purge (`items`, `drafts`, `~/Hub/attachments/`, `~/Hub/digest.md`).
- **Local Headless Model**: Ollama (`qwen3.5:9b`) — zero chat window; background triage & future reply drafts only.
- **Connectors**:
  - **QQ OneBot v11 (NapCatQQ)**: `POST /api/connectors/onebot` for real-time group/private messages + media/files, plus draft send-back.
  - **macOS Notification Center Listener**: Read-only listener on `group.com.apple.usernoted/db2/db` for WeChat & QQ notifications + local received-files watcher.
- **Bifrost Bridge**: `pack` / `save` CLI (`~/Hub/scripts/`), Gemini window Gatekeeper (Mihomo/Clash API + Bark/ntfy push), Ollama RAM monitor & unload button, Gravity running indicator.
- **Clients**:
  - **macOS Native SwiftUI App** (`macos/HeimdallApp.swift`) with monochrome `MenuBarExtra` HUD (`GM LOCKED (0/20) · AG IDLE · QW 6.2G`).
  - **Mobile PWA** (`web/`) with single-column X-style feed and one-tap **Save to Files** (Web Share API + attachment download).

## Quick Start
```bash
cp .env.example .env
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8787
```

## Build macOS App
```bash
bash macos/build_macos_app.sh
cp -R dist/macOS/Heimdall.app /Applications/Heimdall.app
```

## License
MIT
