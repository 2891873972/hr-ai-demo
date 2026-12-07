const FIELDS = [
  { key: "name", label: "姓名", required: true },
  { key: "school", label: "学校" },
  { key: "degree", label: "学历" },
  { key: "major", label: "专业" },
  { key: "direction", label: "求职方向" },
  { key: "city", label: "意向工作地" },
  { key: "availability", label: "到岗时间" },
];

const STEPS = {
  queued: "排队中",
  reading: "正在读取简历",
  extracting: "正在提取字段",
  questioning: "正在生成补问",
  review: "请核对并确认",
  error: "处理失败，可手工补录",
  confirmed: "已确认",
};

const state = { draft: null, poll: null, transcript: [] };

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.message || "请求失败");
  return body;
}

function setStatus(message, isError = false) {
  const target = $("upload-status");
  target.textContent = message;
  target.className = isError ? "error" : "note";
}

async function loadJobs() {
  const jobs = await api("/api/jobs");
  $("job").innerHTML = jobs.map((job) => `<option value="${job.id}">${job.title}</option>`).join("");
}

async function login(event) {
  event.preventDefault();
  try {
    await api("/api/session", {
      method: "POST",
      body: JSON.stringify({ account: $("account").value, password: $("password").value }),
    });
    $("login-panel").hidden = true;
    $("intake-panel").hidden = false;
    $("logout").hidden = false;
    await loadJobs();
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function logout() {
  try {
    await api("/api/session", { method: "DELETE" });
  } finally {
    clearTimeout(state.poll);
    window.location.reload();
  }
}

async function upload() {
  const file = $("resume").files[0];
  if (!file) {
    setStatus("请选择简历文件", true);
    return;
  }
  setStatus("正在上传并识别…");
  $("upload").disabled = true;
  try {
    const response = await fetch(`/api/drafts?job_id=${encodeURIComponent($("job").value)}`, {
      method: "POST",
      headers: { "Content-Type": file.type },
      body: file,
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.message || "上传失败");
    state.draft = body;
    state.transcript = [];
    $("result").hidden = true;
    $("draft-panel").hidden = false;
    renderDraft();
    if (body.step !== "review" && body.step !== "error") schedulePoll();
    else setStatus("已识别，请核对资料");
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    $("upload").disabled = false;
  }
}

function schedulePoll() {
  clearTimeout(state.poll);
  state.poll = setTimeout(loadDraft, 1000);
}

async function loadDraft() {
  if (!state.draft) return;
  try {
    state.draft = await api(`/api/drafts/${state.draft.id}`);
    renderDraft();
    if (["queued", "reading", "extracting", "questioning"].includes(state.draft.step)) {
      schedulePoll();
    }
  } catch (error) {
    setStatus(error.message, true);
  }
}

function renderDraft() {
  const draft = state.draft;
  $("draft-step").textContent = STEPS[draft.step] || draft.step;
  const error = $("draft-error");
  error.hidden = !draft.error_code;
  error.textContent = draft.error_code ? `错误代码：${draft.error_code}` : "";

  renderChat();

  const byKey = Object.fromEntries(draft.fields.map((field) => [field.key, field]));
  $("field-rows").innerHTML = FIELDS.map((field) => {
    const current = byKey[field.key];
    const value = current && current.value ? current.value : "";
    const stateText = current ? current.state : "missing";
    const rowClass = current && current.state === "conflict" ? "conflict"
      : current && current.state === "missing" ? "missing" : "";
    return `<tr class="${rowClass}">
      <td>${field.label}${field.required ? "（必填）" : ""}<span class="field-state">${stateText}</span></td>
      <td><input id="field-${field.key}" value="${escapeHtml(value)}" ${draft.step === "confirmed" ? "disabled" : ""}></td>
    </tr>`;
  }).join("");

  $("confirm").disabled = draft.step !== "review";
}

function renderChat() {
  const draft = state.draft;
  const bubbles = state.transcript
    .map((item) => `<div class="bubble ${item.role}">${escapeHtml(item.text)}</div>`)
    .join("");
  let prompt;
  if (draft.step === "review" && draft.questions.length > 0) {
    prompt = `<div class="bubble assistant">${escapeHtml(draft.questions[0].prompt)}</div>`;
  } else if (draft.step === "review") {
    prompt = '<div class="bubble assistant">信息已齐全，请在下方核对并确认。</div>';
  } else if (draft.step === "error") {
    prompt = '<div class="bubble assistant">简历读取失败，请在下方手工填写姓名等必填字段。</div>';
  } else if (draft.step === "confirmed") {
    prompt = '<div class="bubble assistant">资料已确认。</div>';
  } else {
    prompt = '<div class="bubble assistant">正在处理，请稍候…</div>';
  }
  $("chat").innerHTML = bubbles + prompt;
  const canAnswer = draft.step === "review" && draft.questions.length > 0;
  $("chat-form").hidden = !canAnswer;
  if (canAnswer) $("chat-answer").focus();
}

async function answerQuestion(event) {
  event.preventDefault();
  const draft = state.draft;
  const question = draft.questions[0];
  const value = $("chat-answer").value.trim();
  if (!question || value === "") return;
  state.transcript.push({ role: "assistant", text: question.prompt });
  state.transcript.push({ role: "user", text: value });
  $("chat-answer").value = "";
  try {
    state.draft = await api(`/api/drafts/${draft.id}`, {
      method: "PATCH",
      body: JSON.stringify({
        version: draft.version,
        answers: [{ key: question.key, value }],
      }),
    });
    renderDraft();
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function saveAndConfirm(event) {
  event.preventDefault();
  const draft = state.draft;
  const answers = FIELDS.map((field) => {
    const value = $(`field-${field.key}`).value.trim();
    return { key: field.key, value: value === "" ? null : value };
  });
  $("confirm").disabled = true;
  try {
    const patched = await api(`/api/drafts/${draft.id}`, {
      method: "PATCH",
      body: JSON.stringify({ version: draft.version, answers }),
    });
    state.draft = patched;
    const application = await api(`/api/drafts/${draft.id}/confirm`, {
      method: "POST",
      body: JSON.stringify({ version: patched.version }),
    });
    state.draft = { ...patched, step: "confirmed", application_id: application.id };
    renderDraft();
    $("result").hidden = false;
    $("result").textContent = `已生成应聘记录 ${application.id}，当前阶段：${application.stage}`;
  } catch (error) {
    setStatus(error.message, true);
    $("confirm").disabled = false;
  }
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

$("login-form").addEventListener("submit", login);
$("logout").addEventListener("click", logout);
$("upload").addEventListener("click", upload);
$("field-form").addEventListener("submit", saveAndConfirm);
$("chat-form").addEventListener("submit", answerQuestion);
