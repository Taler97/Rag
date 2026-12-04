const state = {
  access: localStorage.getItem("tr_access") || "",
  refresh: localStorage.getItem("tr_refresh") || "",
  captchaId: "",
  email: "",
};

const $ = (id) => document.getElementById(id);

function saveTokens(data) {
  state.access = data.access_token || "";
  state.refresh = data.refresh_token || state.refresh;
  if (state.access) localStorage.setItem("tr_access", state.access);
  if (state.refresh) localStorage.setItem("tr_refresh", state.refresh);
}

function clearTokens() {
  state.access = "";
  state.refresh = "";
  localStorage.removeItem("tr_access");
  localStorage.removeItem("tr_refresh");
}

function showAuth() {
  $("authPanel").hidden = false;
  $("chatPanel").hidden = true;
  $("account").hidden = true;
}

function showChat() {
  $("authPanel").hidden = true;
  $("chatPanel").hidden = false;
  $("account").hidden = false;
  $("who").textContent = state.email || "";
}

function setMsg(id, text, isError) {
  const el = $(id);
  el.textContent = text || "";
  el.className = "msg" + (isError ? " error" : "");
}

async function parseDetail(res) {
  try {
    const data = await res.json();
    return data.detail || data.error || "请求失败";
  } catch (e) {
    return "请求失败";
  }
}

async function refreshToken() {
  if (!state.refresh) return false;
  const res = await fetch("/api/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: state.refresh }),
  });
  if (!res.ok) {
    clearTokens();
    showAuth();
    return false;
  }
  saveTokens(await res.json());
  return true;
}

async function authedFetch(path, options) {
  const opts = Object.assign({}, options || {});
  opts.headers = Object.assign({}, opts.headers || {}, {
    Authorization: "Bearer " + state.access,
  });
  let res = await fetch(path, opts);
  if (res.status === 401 && (await refreshToken())) {
    opts.headers.Authorization = "Bearer " + state.access;
    res = await fetch(path, opts);
  }
  return res;
}

async function loadCaptcha() {
  const box = $("captchaBox");
  box.textContent = "加载中…";
  try {
    const res = await fetch("/api/auth/captcha");
    if (!res.ok) throw new Error("captcha");
    const data = await res.json();
    state.captchaId = data.captcha_id;
    box.innerHTML = data.image_svg;
  } catch (e) {
    box.textContent = "验证码加载失败";
  }
}

function docTitle(doc) {
  const raw = String(doc.source_original_uri || doc.source_uri || doc.doc_id || "document");
  const clean = raw.split(/[\\/]/).pop() || raw;
  return decodeURIComponent(clean);
}

async function loadDocuments() {
  const list = $("docList");
  try {
    const res = await fetch("/api/documents");
    if (!res.ok) throw new Error("documents");
    const docs = await res.json();
    $("docCount").textContent = docs.length + " 份";
    list.innerHTML = "";
    docs.forEach((doc) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "docItem";
      const title = document.createElement("span");
      title.className = "docTitle";
      title.textContent = docTitle(doc);
      const meta = document.createElement("span");
      meta.className = "docMeta";
      meta.textContent = (doc.chunks || 0) + " chunks · " + (doc.page_count || 0) + " pages";
      const preview = document.createElement("span");
      preview.className = "docPreview";
      preview.textContent = doc.preview || "";
      button.appendChild(title);
      button.appendChild(meta);
      button.appendChild(preview);
      button.addEventListener("click", () => {
        const question = "请概述《" + docTitle(doc) + "》的主要内容，并给出引用。";
        $("question").value = question;
        if (state.access) {
          $("chatPanel").hidden = false;
          $("question").focus();
          $("chatPanel").scrollIntoView({ behavior: "smooth", block: "start" });
        } else {
          setMsg("loginMsg", "登录后可提问：" + question);
          $("authPanel").scrollIntoView({ behavior: "smooth", block: "center" });
        }
      });
      list.appendChild(button);
    });
  } catch (e) {
    list.textContent = "文档列表加载失败";
    $("docCount").textContent = "不可用";
  }
}

let progressTimer = null;

function setProgress(pct, label) {
  $("progressBar").style.width = pct + "%";
  $("progressPct").textContent = Math.round(pct) + "%";
  if (label) $("progressLabel").textContent = label;
  let active = 0;
  if (pct >= 25) active = 1;
  if (pct >= 50) active = 2;
  if (pct >= 75) active = 3;
  document.querySelectorAll("#progressStages span").forEach((span, i) => {
    span.className = i <= active ? "active" : "";
  });
}

function startProgress() {
  $("progressWrap").hidden = false;
  setProgress(6, "正在检索证据");
  let pct = 6;
  progressTimer = setInterval(() => {
    pct = Math.min(90, pct + (pct < 40 ? 7 : 3));
    const label = pct < 30 ? "正在检索证据" : pct < 55 ? "正在精排" : pct < 80 ? "正在生成答案" : "正在校验引用";
    setProgress(pct, label);
  }, 700);
}

function finishProgress() {
  if (progressTimer) clearInterval(progressTimer);
  progressTimer = null;
  setProgress(100, "完成");
  setTimeout(() => { $("progressWrap").hidden = true; }, 550);
}

function stopProgress() {
  if (progressTimer) clearInterval(progressTimer);
  progressTimer = null;
  $("progressWrap").hidden = true;
}

async function loadMe() {
  if (!state.access) return false;
  const res = await authedFetch("/api/me");
  if (!res.ok) return false;
  const me = await res.json();
  state.email = me.email;
  showChat();
  return true;
}

$("refreshCaptcha").addEventListener("click", loadCaptcha);

$("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  setMsg("loginMsg", "登录中…");
  const body = {
    email: $("loginEmail").value.trim(),
    password: $("loginPassword").value,
    captcha_id: state.captchaId,
    captcha_code: $("captchaCode").value.trim(),
  };
  const res = await fetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    setMsg("loginMsg", await parseDetail(res), true);
    await loadCaptcha();
    $("captchaCode").value = "";
    return;
  }
  const data = await res.json();
  saveTokens(data);
  state.email = data.email || body.email;
  setMsg("loginMsg", "");
  showChat();
});

$("sendCode").addEventListener("click", async () => {
  const email = $("regEmail").value.trim();
  if (!email) {
    setMsg("regMsg", "先填写邮箱", true);
    return;
  }
  $("sendCode").disabled = true;
  try {
    const res = await fetch("/api/auth/register/code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: email }),
    });
    if (!res.ok) {
      setMsg("regMsg", await parseDetail(res), true);
      return;
    }
    const data = await res.json();
    const suffix = data.debug_code ? "（开发验证码：" + data.debug_code + "）" : "";
    setMsg("regMsg", "验证码已发送" + suffix);
  } finally {
    $("sendCode").disabled = false;
  }
});

$("registerForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  setMsg("regMsg", "注册中…");
  const body = {
    email: $("regEmail").value.trim(),
    password: $("regPassword").value,
    code: $("regCode").value.trim(),
  };
  const res = await fetch("/api/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    setMsg("regMsg", await parseDetail(res), true);
    return;
  }
  const data = await res.json();
  saveTokens(data);
  state.email = data.email || body.email;
  setMsg("regMsg", "");
  showChat();
});

$("logout").addEventListener("click", async () => {
  clearTokens();
  showAuth();
  state.captchaId = "";
  await loadCaptcha();
});

$("askForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question) return;
  setMsg("askMsg", "检索、生成、引用校验中…");
  $("answerBox").hidden = true;
  startProgress();
  const button = event.submitter;
  if (button) button.disabled = true;
  try {
    const res = await authedFetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: question }),
    });
    if (!res.ok) {
      setMsg("askMsg", await parseDetail(res), true);
      stopProgress();
      return;
    }
    renderAnswer(await res.json());
    finishProgress();
    setMsg("askMsg", "");
  } catch (e) {
    setMsg("askMsg", "请求失败，请稍后重试", true);
    stopProgress();
  } finally {
    if (button) button.disabled = false;
  }
});

function renderAnswer(data) {
  $("answerBox").hidden = false;
  $("answerText").textContent = data.answer || "（无答案）";
  const gate = (data.gate && (data.gate.decision || data.gate.verdict)) || "unknown";
  const pill = $("gatePill");
  pill.textContent = "gate: " + gate;
  pill.className = "pill " + gate;
  const total = data.latency_ms && data.latency_ms.total_ms;
  $("answerMeta").textContent =
    "request_id: " + (data.request_id || "-") +
    (total ? " · " + Math.round(total) + "ms" : "") +
    (data.citation_check ? " · citations: " + (data.citation_check.used || []).length : "");

  const list = $("citations");
  list.innerHTML = "";
  const evidence = new Map();
  (data.evidence || []).forEach((e) => evidence.set(e.chunk_id, e));
  (data.citations || []).forEach((c, i) => {
    const li = document.createElement("li");
    const head = document.createElement("strong");
    const index = c.index || i + 1;
    head.textContent = "[" + index + "] " + (c.doc_id || c.chunk_id || "document");
    li.appendChild(head);
    if (c.page_from) {
      const range = c.page_to && c.page_to !== c.page_from
        ? c.page_from + "-" + c.page_to
        : String(c.page_from);
      li.appendChild(document.createTextNode(" · p." + range));
    }
    const ev = evidence.get(c.chunk_id);
    if (ev && ev.text) {
      li.appendChild(document.createElement("br"));
      li.appendChild(document.createTextNode(ev.text.slice(0, 280)));
    }
    list.appendChild(li);
  });

  const latency = data.latency_ms || {};
  const entries = Object.entries(latency).filter(([key, value]) => key !== "total_ms" && typeof value === "number");
  const labels = {
    retrieval_ms: "retrieval",
    rerank_ms: "rerank",
    gate_ms: "gate",
    generate_ms: "generate",
    support_ms: "support",
  };
  $("traceMeta").textContent =
    "request " + (data.request_id || "-") +
    " · arm " + (data.arm || "-") +
    " · config " + (data.config_version || "-") +
    " · evidence " + (data.evidence || []).length;
  const grid = $("traceGrid");
  grid.innerHTML = "";
  const max = Math.max(1, ...entries.map(([, value]) => Number(value)));
  entries.forEach(([key, value]) => {
    const row = document.createElement("div");
    row.className = "traceRow";
    const name = document.createElement("span");
    name.className = "traceName";
    name.textContent = labels[key] || key.replace(/_ms$/, "");
    const track = document.createElement("span");
    track.className = "traceTrack";
    const fill = document.createElement("span");
    fill.className = "traceFill";
    fill.style.width = Math.max(2, Math.round((Number(value) / max) * 100)) + "%";
    track.appendChild(fill);
    const ms = document.createElement("span");
    ms.className = "traceMs";
    ms.textContent = Math.round(Number(value)) + "ms";
    row.appendChild(name);
    row.appendChild(track);
    row.appendChild(ms);
    grid.appendChild(row);
  });
}

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    const isLogin = tab.dataset.tab === "login";
    $("loginForm").hidden = !isLogin;
    $("registerForm").hidden = isLogin;
    if (isLogin) loadCaptcha();
  });
});

document.querySelectorAll("#samples button").forEach((button) => {
  button.addEventListener("click", () => {
    $("question").value = button.dataset.q;
    $("question").focus();
    $("chatPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  });
});

(async function init() {
  loadDocuments();
  await loadCaptcha();
  if (state.access && (await loadMe())) {
    return;
  }
  showAuth();
})();
