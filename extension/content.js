(() => {
  "use strict";

  const ENDPOINT = "http://127.0.0.1:8787/api/spec/auto-save";
  let wasGenerating = false;
  let settleTimer = null;
  let lastSavedHash = "";
  let deepModeRequested = false;
  let autoClickedPlan = false;

  function simpleHash(str) {
    let h = 0;
    for (let i = 0; i < str.length; i++) {
      h = ((h << 5) - h + str.charCodeAt(i)) | 0;
    }
    return String(h) + "_" + str.length;
  }

  function createPill() {
    if (document.getElementById("heimdall-autosave-pill")) return;
    const pill = document.createElement("button");
    pill.id = "heimdall-autosave-pill";
    pill.type = "button";
    pill.textContent = "Heimdall · 自动存盘就绪";
    Object.assign(pill.style, {
      position: "fixed",
      right: "18px",
      bottom: "18px",
      zIndex: "99999",
      background: "#111113",
      color: "#EDEDEF",
      border: "1px solid rgba(255,255,255,0.18)",
      borderRadius: "999px",
      padding: "6px 12px",
      fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
      fontSize: "11px",
      letterSpacing: "0.04em",
      cursor: "pointer",
      opacity: "0.86",
    });
    pill.title = "点击可立即手动保存当前最新一条 Gemini 回复到 ~/Hub/";
    pill.addEventListener("click", () => saveLatest(true));
    document.body.appendChild(pill);
  }

  function setStatus(text) {
    const pill = document.getElementById("heimdall-autosave-pill");
    if (pill) pill.textContent = text;
  }

  function isCurrentlyGenerating() {
    // Gemini shows a Stop response button / aria-label while streaming
    const stopBtn = document.querySelector(
      'button[aria-label*="Stop"], button[aria-label*="停止"], .stop-icon, mat-icon[fonticon="stop"]'
    );
    return Boolean(stopBtn && stopBtn.offsetParent !== null);
  }

  function extractLatestResponse() {
    const selectors = [
      "model-response .markdown",
      "message-content .markdown",
      ".model-response-text",
      "model-response",
    ];
    for (const sel of selectors) {
      const nodes = document.querySelectorAll(sel);
      if (nodes.length > 0) {
        const last = nodes[nodes.length - 1];
        const text = (last.innerText || "").trim();
        if (text.length >= 20) return text;
      }
    }
    return "";
  }

  async function saveLatest(force = false) {
    const content = extractLatestResponse();
    if (!content) {
      if (force) setStatus("Heimdall · 未检测到回复内容");
      return;
    }
    const h = simpleHash(content);
    if (!force && h === lastSavedHash) return;

    setStatus("Heimdall · 正在存盘…");
    try {
      const title = (document.title || "").replace(/\s*[-–|]\s*Gemini.*$/i, "").trim();
      const resp = await new Promise((resolve) => {
        chrome.runtime.sendMessage(
          {
            type: "HEIMDALL_SAVE",
            payload: { title, content, kind: "auto", url: window.location.href },
          },
          (r) => resolve(r || { ok: false, error: "no response" })
        );
      });
      if (!resp.ok) throw new Error(resp.error || "save failed");
      lastSavedHash = h;
      setStatus(`Heimdall · 已存 ${resp.data.filename.slice(0, 22)}`);
    } catch (e) {
      setStatus("Heimdall · 本地服务未连上");
    }
  }

  function checkDeepResearchTrigger() {
    const editor = document.querySelector('rich-textarea [contenteditable="true"], textarea, div[role="textbox"]');
    const inputText = editor ? (editor.innerText || editor.value || "").trim() : "";
    if (inputText.startsWith("[DEEP]")) {
      deepModeRequested = true;
      autoClickedPlan = false;
      // Click Deep Research chip/button if visible and not already active
      const btns = Array.from(document.querySelectorAll("button, [role='button'], [role='menuitem']"));
      const deepBtn = btns.find((b) => /deep research|深度研究/i.test(b.innerText || b.getAttribute("aria-label") || ""));
      if (deepBtn && deepBtn.getAttribute("aria-pressed") !== "true") {
        deepBtn.click();
        setStatus("Heimdall · 已自动开启 Deep Research");
      }
    }

    // Auto-confirm "Start research / 开始研究" plan button when Deep Research asks
    if (deepModeRequested && !autoClickedPlan) {
      const btns = Array.from(document.querySelectorAll("button"));
      const startBtn = btns.find((b) =>
        /^(start research|开始研究)$/i.test((b.innerText || "").trim()) && b.offsetParent !== null && !b.disabled
      );
      if (startBtn) {
        autoClickedPlan = true;
        startBtn.click();
        setStatus("Heimdall · 已自动确认开始研究…");
      }
    }
  }

  function tick() {
    createPill();
    checkDeepResearchTrigger();
    const generating = isCurrentlyGenerating();
    if (generating) {
      wasGenerating = true;
      if (settleTimer) {
        clearTimeout(settleTimer);
        settleTimer = null;
      }
      setStatus("Heimdall · 等待生成完成…");
    } else if (wasGenerating) {
      wasGenerating = false;
      setStatus("Heimdall · 即将自动存盘…");
      settleTimer = setTimeout(() => {
        settleTimer = null;
        saveLatest(false);
      }, 2500);
    }
  }

  createPill();
  setInterval(tick, 1200);
})();
