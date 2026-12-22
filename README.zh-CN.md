<div align="center">

# Heimdall v2.0

**静默个人消息分诊中枢、当日阅后即焚信息流、本地无头 AI 助手与 Bifrost 算力桥接面板**

[English](./README.md) | **简体中文**

</div>

---

## 为什么做 Heimdall？

频繁切换 QQ / 微信群消息、翻找散落的文件附件、来回监控本地模型内存占用，会持续打断深度工作。**Heimdall** 以极简黑白建筑克制风格，挡在你和所有即时噪音之间：

- **严格当日制 · 23:59 自动物理清空**：每天 `23:59` 自动彻底清理 `items`、`drafts`、`~/Hub/attachments/` 与 `~/Hub/digest.md`，不囤积焦虑待办，每天清零重启。
- **本地无头 AI 分诊（Ollama `qwen3.5:9b`）**：没有聊天框，不诱发闲聊；本地模型只在后台静默筛选重要消息，并提前拟好极简回复草稿供你决定发或不发。
- **不打开聊天软件也能收消息与文件**：通过 **QQ OneBot v11（NapCatQQ）** 与只读 **macOS 通知中心监听器** 实时捕获 QQ / 微信通知与本地接收文件。
- **Bifrost 算力桥接与菜单栏 HUD**：集成 `pack` / `save` CLI、Gemini 窗口期 Gatekeeper（联动 Mihomo/Clash API + Bark/ntfy 推送）、Ollama 内存实时监控与一键卸载、以及 Gravity 运行状态指示。

---

## 系统架构

| 模块 | 技术栈与职责 |
| :--- | :--- |
| **后端服务（`backend/`）** | Python 3 + FastAPI + SQLite —— 严格当日存储与 `23:59` 定时物理清除机制。 |
| **本地无头模型** | Ollama（`qwen3.5:9b`）—— 后台自动分诊、摘要与回复草稿生成，零聊天窗口。 |
| **QQ 连接器** | OneBot v11 协议接口（`POST /api/connectors/onebot`，适配 NapCatQQ），实时接入群聊/私聊消息与媒体文件，支持一键回发草稿。 |
| **macOS 通知监听** | 只读监听系统通知库 `group.com.apple.usernoted/db2/db`，捕获微信与 QQ 通知，并联动监听本地接收文件目录。 |
| **Bifrost 桥接（`~/Hub/scripts/`）** | `pack` / `save` 命令行工具、Gemini 窗口 Gatekeeper（Clash/Mihomo 规则控制 + Bark/ntfy 推送）、Ollama 内存监控与一键卸载、Gravity 状态探针。 |
| **macOS 原生端（`macos/`）** | 原生 SwiftUI 应用（`HeimdallApp.swift`），提供极简单色菜单栏 `MenuBarExtra` HUD（如 `GM LOCKED (0/20) · AG IDLE · QW 6.2G`）。 |
| **移动端 PWA（`web/`）** | 极简单列信息流，支持一键 **保存到文件**（Web Share API + 附件直下）。 |

---

## 安装与快速启动

### 1. 配置环境并启动后端
```bash
cp .env.example .env
# 按需编辑 .env，填入 OneBot 密钥、Ollama 地址、Clash/Mihomo API 与 Bark/ntfy 推送配置
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8787
```

### 2. 编译并安装 macOS 原生客户端
```bash
bash macos/build_macos_app.sh
cp -R dist/macOS/Heimdall.app /Applications/Heimdall.app
```

### 3. 手机端访问（PWA）
- 局域网内用手机浏览器打开 `http://<你的Mac局域网IP>:8787/`，添加到主屏幕即可获得单列无干扰分诊流与一键保存附件体验。

---

## 日常使用方法

1. **静默信息流分诊（桌面端 / 手机 PWA）**：
   - QQ、微信新消息与附件进入后，由本地 `qwen3.5:9b` 静默归类提炼，展示在克制的单列信息流中。
   - 重要附件可一键存入手机「文件」；需要回复的 QQ 消息可直接核对本地模型拟好的草稿，点一下通过 OneBot 回发，全程无需打开 QQ 主界面。
2. **顶部菜单栏 HUD（`Heimdall.app`）**：
   - 抬头一眼掌握全局状态（`GM LOCKED (0/20) · AG IDLE · QW 6.2G`）：Gemini 窗口锁状态、Antigravity 运行态、Ollama 当前内存占用。
   - 需要腾出统一内存时，在菜单栏一键卸载 Ollama 模型即可。
3. **Bifrost 命令行（`pack` / `save`）**：
   - 配合 `~/Hub/scripts/` 打包上下文或归档重要产物；其余临时消息会在每晚 `23:59` 自动物理焚毁，绝不堆积过夜。

---

## 开源协议

MIT
