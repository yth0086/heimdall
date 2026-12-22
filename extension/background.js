chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || msg.type !== "HEIMDALL_SAVE") return;
  fetch("http://127.0.0.1:8787/api/spec/auto-save", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(msg.payload),
  })
    .then(async (res) => {
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      sendResponse({ ok: true, data });
    })
    .catch((err) => {
      sendResponse({ ok: false, error: String(err) });
    });
  return true; // keep async channel open
});
