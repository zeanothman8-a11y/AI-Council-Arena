const DEFAULT_BACKEND_URL = "https://ai-council-backend.onrender.com";

// Load saved keys from localStorage
["backendUrl", "geminiKey", "anthropicKey", "openaiKey", "tavilyKey", "sessionIdInput"].forEach(id => {
  const el = document.getElementById(id);
  if (el && localStorage.getItem("aic_" + id)) {
    el.value = localStorage.getItem("aic_" + id);
  }
  el?.addEventListener("change", () => localStorage.setItem("aic_" + id, el.value.trim()));
});

function getBaseUrl() {
  return (document.getElementById("backendUrl").value.trim() || DEFAULT_BACKEND_URL).replace(/\/+$/, "");
}

function getSessionId() {
  return document.getElementById("sessionIdInput").value.trim() || "project-1";
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function renderChatLog(messages) {
  const panel = document.getElementById("historyPanel");
  const box = document.getElementById("chatLogBox");
  if (!messages || !messages.length) {
    panel.style.display = "none";
    box.innerHTML = "";
    return;
  }
  panel.style.display = "block";
  box.innerHTML = messages.map(m => `
    <div class="chat-msg ${m.role === "council" ? "council" : ""}">
      <strong>${m.role === "council" ? "🤖 المجلس" : "👤 أنت"}:</strong>\n${escapeHtml(m.content)}
    </div>
  `).join("");
  box.scrollTop = box.scrollHeight;
}

async function refreshSidebar() {
  try {
    const res = await fetch(`${getBaseUrl()}/api/sessions`);
    if (!res.ok) return;
    const data = await res.json();
    const activeId = getSessionId();
    const listEl = document.getElementById("sessionsList");
    listEl.innerHTML = (data.sessions || []).map(s => `
      <div class="session-item ${s.session_id === activeId ? "active" : ""}" onclick="selectSession('${escapeHtml(s.session_id)}')">
        <strong>${escapeHtml(s.session_id)}</strong>
        <small>${s.msg_count} رسالة ${s.pinned_facts ? "• حقائق مثبتة" : ""}</small>
      </div>
    `).join("") || `<small style="color:#94a3b8;">لا توجد محادثات محفوظة بعد</small>`;
  } catch (_) {}
}

function selectSession(sid) {
  document.getElementById("sessionIdInput").value = sid;
  localStorage.setItem("aic_sessionIdInput", sid);
  loadMemory();
  refreshSidebar();
}

function createNewSession() {
  const newId = "chat-" + Math.floor(1000 + Math.random() * 9000);
  selectSession(newId);
}

async function loadMemory() {
  try {
    const res = await fetch(`${getBaseUrl()}/api/memory/${encodeURIComponent(getSessionId())}`);
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    document.getElementById("pinnedFactsInput").value = data.pinned_facts || "";
    document.getElementById("memoryInfo").textContent =
      `الرسائل المحفوظة: ${data.total_messages || 0}` +
      (data.rolling_summary ? " • تم ضغط السياق القديم لمنع الهلوسة ✅" : "");
    renderChatLog(data.display_messages || []);
  } catch (err) {
    document.getElementById("memoryInfo").textContent = "تعذر الاتصال بالذاكرة: " + err.message;
  }
}

async function savePinnedFacts() {
  try {
    const facts = document.getElementById("pinnedFactsInput").value;
    const res = await fetch(`${getBaseUrl()}/api/memory/${encodeURIComponent(getSessionId())}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pinned_facts: facts })
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    document.getElementById("memoryInfo").textContent = "✅ تم حفظ الحقائق المثبتة في الذاكرة الدائمة.";
    refreshSidebar();
  } catch (err) {
    document.getElementById("memoryInfo").textContent = "خطأ في الحفظ: " + err.message;
  }
}

async function clearMemory() {
  try {
    const res = await fetch(`${getBaseUrl()}/api/memory/${encodeURIComponent(getSessionId())}`, {
      method: "DELETE"
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    document.getElementById("pinnedFactsInput").value = "";
    document.getElementById("memoryInfo").textContent = "🗑️ تم مسح ذاكرة هذه الجلسة.";
    renderChatLog([]);
    refreshSidebar();
  } catch (err) {
    document.getElementById("memoryInfo").textContent = "خطأ في المسح: " + err.message;
  }
}

document.getElementById("docsInput")?.addEventListener("change", e => {
  const count = e.target.files.length;
  document.getElementById("docsCount").textContent = `${count} / 15 ملف${count > 15 ? " (الحد الأقصى 15!)" : ""}`;
});

document.getElementById("imagesInput")?.addEventListener("change", e => {
  const count = e.target.files.length;
  document.getElementById("imagesCount").textContent = `${count} / 15 صورة${count > 15 ? " (الحد الأقصى 15!)" : ""}`;
});

document.getElementById("audioInput")?.addEventListener("change", e => {
  document.getElementById("audioCount").textContent = `${e.target.files.length} ملف صوتي`;
});

function cardClass(provider) {
  if (provider.includes("Anthropic")) return "anthropic";
  if (provider.includes("OpenAI")) return "openai";
  return "";
}

function renderCards(containerId, items) {
  const container = document.getElementById(containerId);
  container.innerHTML = (items || []).map(item => `
    <div class="model-card ${cardClass(item.provider)}">
      <div class="model-header">
        <span>${item.provider}</span>
        <small style="color:#94a3b8;">${item.model}</small>
      </div>
      <div class="response-body">${escapeHtml(item.content)}</div>
    </div>
  `).join("");
}

async function sendToCouncil() {
  const baseUrl = getBaseUrl();
  const prompt = document.getElementById("promptInput").value.trim();
  const docs = document.getElementById("docsInput").files;
  const imgs = document.getElementById("imagesInput").files;
  const auds = document.getElementById("audioInput").files;

  if (!prompt) {
    document.getElementById("statusText").textContent = "يرجى كتابة السؤال أو موضوع النقاش أولاً.";
    return;
  }
  if (docs.length > 15 || imgs.length > 15) {
    document.getElementById("statusText").textContent = "الحد الأقصى هو 15 ملفاً و15 صورة.";
    return;
  }

  const btn = document.getElementById("sendBtn");
  btn.disabled = true;
  document.getElementById("statusText").textContent = "⏳ جاري استرجاع الذاكرة، البحث في الإنترنت، ومناقشة النماذج الثلاثة...";

  try {
    const fd = new FormData();
    fd.append("prompt", prompt);
    fd.append("session_id", getSessionId());
    fd.append("mode", document.getElementById("modeSelect").value);
    fd.append("enable_web_search", document.getElementById("webSearchToggle").checked);
    fd.append("gemini_key", document.getElementById("geminiKey").value.trim());
    fd.append("anthropic_key", document.getElementById("anthropicKey").value.trim());
    fd.append("openai_key", document.getElementById("openaiKey").value.trim());
    fd.append("tavily_key", document.getElementById("tavilyKey").value.trim());
    fd.append("gemini_model", document.getElementById("geminiModel").value.trim());
    fd.append("anthropic_model", document.getElementById("anthropicModel").value.trim());
    fd.append("openai_model", document.getElementById("openaiModel").value.trim());

    for (const f of docs) fd.append("files", f);
    for (const i of imgs) fd.append("images", i);
    for (const a of auds) fd.append("audio_files", a);

    const res = await fetch(`${baseUrl}/api/council`, { method: "POST", body: fd });
    if (!res.ok) {
      const errText = await res.text();
      throw new Error(`HTTP ${res.status}: ${errText}`);
    }
    const data = await res.json();

    const sourcesPanel = document.getElementById("sourcesPanel");
    if (data.web_sources && data.web_sources.length) {
      sourcesPanel.style.display = "block";
      document.getElementById("sourcesList").innerHTML = data.web_sources
        .map(s => `<li><a href="${escapeHtml(s.url)}" target="_blank" rel="noopener">${escapeHtml(s.title)}</a></li>`)
        .join("");
    } else {
      sourcesPanel.style.display = "none";
    }

    renderCards("round1Grid", data.round_1);

    const debateHeader = document.getElementById("debateHeader");
    const consensusPanel = document.getElementById("consensusPanel");
    if (data.mode === "debate" && data.round_2_debate?.length) {
      debateHeader.style.display = "block";
      renderCards("round2Grid", data.round_2_debate);
      consensusPanel.style.display = "block";
      document.getElementById("consensusBox").textContent = data.consensus || "";
    } else {
      debateHeader.style.display = "none";
      consensusPanel.style.display = "none";
    }

    if (data.memory_status) {
      document.getElementById("memoryInfo").textContent =
        `الرسائل المحفوظة: ${data.memory_status.total_messages}` +
        (data.memory_status.rolling_summary ? " • السياق مضغوط تلقائياً لمنع الهلوسة ✅" : "");
      renderChatLog(data.memory_status.display_messages || []);
    }

    refreshSidebar();
    document.getElementById("statusText").textContent = "✅ اكتمل النقاش وتم حفظه في الذاكرة.";
  } catch (err) {
    document.getElementById("statusText").textContent = "❌ خطأ: " + err.message;
  } finally {
    btn.disabled = false;
  }
}

// Auto-restore sidebar and active session on page load/refresh
window.addEventListener("DOMContentLoaded", () => {
  refreshSidebar();
  loadMemory();
});
