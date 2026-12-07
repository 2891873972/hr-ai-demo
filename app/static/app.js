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

const STAGES = {
  screening: "HR 初筛",
  supplement: "待补充",
  assessment: "测评",
  first_interview: "人工初面",
  final_interview: "主管终面",
  negotiation: "谈薪",
  offer_pending: "Offer 待回复",
  accepted: "已接受",
  declined: "已拒绝",
  closed: "已结束",
};

const ROLES = { candidate: "候选人", hr: "HR", interviewer: "面试官", manager: "主管" };
const TODO_KINDS = {
  screening: "初筛",
  supplement: "待补充",
  assessment: "测评",
  first_interview: "人工初面",
  final_interview: "主管终面",
  negotiation: "谈薪",
  offer_overdue: "Offer 逾期",
  offer_response: "Offer 回复",
};
const NOTE_ACTIONS = new Set([
  "close", "assessment_pass", "technical_feedback", "hr_feedback", "final_pass",
]);
const ACTION_LABELS = {
  invite: "邀请测评",
  request_info: "要求补充",
  close: "结束流程",
  assessment_pass: "测评通过",
  technical_feedback: "登记技术面反馈",
  hr_feedback: "登记 HR 面反馈",
  advance: "推进终面",
  final_pass: "终面通过",
  issue: "发出模拟 Offer",
  accept: "登记接受",
  decline: "登记拒绝",
  extend: "延期",
};
const OFFER_STATUS = { pending: "待回复", accepted: "已接受", declined: "已拒绝" };
const STAGE_STEPS = [
  ["screening", "初筛"],
  ["assessment", "测评"],
  ["first_interview", "人工初面"],
  ["final_interview", "主管终面"],
  ["negotiation", "谈薪"],
  ["offer_pending", "Offer"],
];
const SYNC_STATES = {
  pending: "待发送", sending: "发送中", succeeded: "成功", failed: "失败",
  unknown: "回执不明", superseded: "已作废",
};

const state = {
  draft: null,
  poll: null,
  transcript: [],
  identity: null,
  jobs: [],
  applications: [],
  selected: null,
  detail: null,
  dashboard: null,
  revision: null,
  filterJob: "",
  workspacePoll: null,
};

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.message || "请求失败");
  return body;
}

function newKey() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (char) => {
    const value = Math.floor(Math.random() * 16);
    return (char === "x" ? value : (value & 0x3) | 0x8).toString(16);
  });
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function formatTime(value) {
  if (!value) return "—";
  return new Date(value).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });
}

function stageLabel(stage) {
  return STAGES[stage] || stage;
}

function setStatus(message, isError = false) {
  const target = $("upload-status");
  target.textContent = message;
  target.className = isError ? "error" : "note";
}

function setWorkspaceStatus(message, isError = false) {
  const target = $("workspace-status");
  target.textContent = message;
  target.className = isError ? "error" : "note";
}

async function loadJobs() {
  const jobs = await api("/api/jobs");
  $("job").innerHTML = jobs.map((job) => `<option value="${job.id}">${job.title}</option>`).join("");
  return jobs;
}

async function login(event) {
  event.preventDefault();
  try {
    state.identity = await api("/api/session", {
      method: "POST",
      body: JSON.stringify({ account: $("account").value, password: $("password").value }),
    });
    $("login-panel").hidden = true;
    $("logout").hidden = false;
    if (state.identity.role === "candidate") {
      $("intake-panel").hidden = false;
      await loadJobs();
    } else {
      await startWorkspace();
    }
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function logout() {
  try {
    await api("/api/session", { method: "DELETE" });
  } finally {
    clearTimeout(state.poll);
    clearTimeout(state.workspacePoll);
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
    $("result").textContent = `已生成应聘记录 ${application.id}，当前阶段：${stageLabel(application.stage)}`;
  } catch (error) {
    setStatus(error.message, true);
    $("confirm").disabled = false;
  }
}

async function startWorkspace() {
  $("workspace-panel").hidden = false;
  $("role-label").textContent = `${ROLES[state.identity.role]} · ${state.identity.user_id}`;
  state.jobs = await api("/api/jobs");
  $("filter-job").innerHTML = '<option value="">全部</option>' + state.jobs
    .map((job) => `<option value="${job.id}">${job.title}</option>`)
    .join("");
  if (state.identity.role === "hr") {
    $("dashboard-panel").hidden = false;
    $("simulation-panel").hidden = false;
    await loadDashboard(true);
    await loadSimulation();
  }
  await loadApplications();
  scheduleWorkspacePoll();
}

function scheduleWorkspacePoll() {
  clearTimeout(state.workspacePoll);
  state.workspacePoll = setTimeout(async () => {
    try {
      if (state.identity && state.identity.role === "hr") {
        await loadDashboard(false);
      } else if (state.identity) {
        await pollApplications();
      }
    } catch (error) {
      setWorkspaceStatus(error.message, true);
    }
    scheduleWorkspacePoll();
  }, 1000);
}

async function pollApplications() {
  const applications = await fetchApplications();
  if (JSON.stringify(applications) !== JSON.stringify(state.applications)) {
    state.applications = applications;
    renderApplications();
    if (state.selected) await openApplication(state.selected);
  }
}

async function fetchApplications() {
  const params = new URLSearchParams();
  if (state.filterJob) params.set("job_id", state.filterJob);
  return api(`/api/applications?${params}`);
}

async function loadApplications() {
  state.applications = await fetchApplications();
  renderApplications();
}

function jobTitle(jobId) {
  const job = state.jobs.find((item) => item.id === jobId);
  return job ? job.title : jobId;
}

function renderApplications() {
  const rows = state.applications.map((application) => `
    <tr data-id="${application.id}" class="${state.selected === application.id ? "selected" : ""}">
      <td>${application.id.slice(0, 8)}</td>
      <td>${escapeHtml(jobTitle(application.job_id))}</td>
      <td>${stageLabel(application.stage)}</td>
      <td>${escapeHtml(application.next_action || "—")}</td>
      <td>${formatTime(application.updated_at)}</td>
    </tr>`).join("");
  $("application-rows").innerHTML = rows;
  $("application-empty").hidden = state.applications.length > 0;
}

async function openApplication(applicationId) {
  state.selected = applicationId;
  state.detail = await api(`/api/applications/${applicationId}`);
  $("detail-panel").hidden = false;
  renderDetail();
  renderApplications();
}

function renderDetail() {
  const detail = state.detail;
  if (!detail) return;
  const application = detail.application;
  const offer = application.offer;
  const offerText = offer
    ? ` · 模拟 Offer：${OFFER_STATUS[offer.status]}，截止 ${formatTime(offer.deadline)}`
    : "";
  $("detail-summary").textContent =
    `${jobTitle(application.job_id)} · ${stageLabel(application.stage)} · 负责人 ${application.owner_id}` +
    ` · 版本 ${application.version} · 更新 ${formatTime(application.updated_at)}${offerText}`;

  renderProgress(application.stage);

  const summary = detail.summary_state === "ready" ? detail.summary : null;
  $("detail-ai").hidden = !summary;
  $("detail-ai-text").textContent = summary || "";

  const labels = Object.fromEntries(FIELDS.map((field) => [field.key, field.label]));
  $("detail-fields").innerHTML = detail.fields.map((field) => `
    <tr><td>${labels[field.key] || field.key}</td><td>${escapeHtml(field.value || "未提供")}</td></tr>
  `).join("");

  $("detail-history").innerHTML = detail.history.map((item) => `
    <tr>
      <td>${formatTime(item.at)}</td>
      <td>${ROLES[item.role] || item.role}</td>
      <td>${ACTION_LABELS[item.action] || item.action}</td>
      <td>${item.from ? stageLabel(item.from) : "—"} → ${stageLabel(item.to)}</td>
      <td>${escapeHtml(item.note || "")}</td>
    </tr>`).join("");

  $("detail-sync").innerHTML = detail.sync.map((item) => `
    <tr>
      <td>${item.platform === "wecom" ? "企微" : "腾讯文档"}</td>
      <td>${item.mode === "simulation" ? "模拟" : "真实"}</td>
      <td>${SYNC_STATES[item.state] || item.state}</td>
      <td>${escapeHtml(item.error_code || "—")}</td>
      <td>${item.state === "failed"
        ? `<button class="small" data-retry="${item.id}">重试</button>` : ""}</td>
    </tr>`).join("");

  renderActions();
}

function renderProgress(stage) {
  if (stage === "supplement") {
    const rest = STAGE_STEPS.slice(1).map(([, label]) => `<span class="step">${label}</span>`);
    $("detail-progress").innerHTML = [
      '<span class="step done">初筛</span>',
      '<span class="step current">待补充资料</span>',
      ...rest,
    ].join('<span class="arrow">›</span>');
    return;
  }
  const index = STAGE_STEPS.findIndex(([key]) => key === stage);
  const terminal = { accepted: "已接受", declined: "已拒绝", closed: "已结束" }[stage] || "";
  const parts = STAGE_STEPS.map(([, label], position) => {
    if (terminal === "已接受" || position < index) {
      return `<span class="step done">${label}</span>`;
    }
    if (position === index) {
      return `<span class="step current">${label}</span>`;
    }
    return `<span class="step">${label}</span>`;
  });
  if (terminal) {
    parts.push(`<span class="step terminal">${terminal}</span>`);
  }
  $("detail-progress").innerHTML = parts.join('<span class="arrow">›</span>');
}

function availableActions(stage, role) {
  const actions = [];
  if (stage === "screening" && role === "hr") {
    actions.push("invite", "request_info", "close");
  } else if (stage === "assessment" && role === "hr") {
    actions.push("assessment_pass", "close");
  } else if (stage === "first_interview") {
    if (role === "interviewer") actions.push("technical_feedback");
    if (role === "hr") actions.push("technical_feedback", "hr_feedback", "advance", "close");
  } else if (stage === "final_interview" && (role === "manager" || role === "hr")) {
    actions.push("final_pass", "close");
  } else if (stage === "negotiation" && role === "hr") {
    actions.push("issue", "close");
  } else if (stage === "offer_pending" && role === "hr") {
    actions.push("accept", "decline", "extend");
  }
  return actions;
}

function actionFields(action) {
  if (action === "request_info") {
    const options = FIELDS
      .filter((field) => field.key !== "name")
      .map((field) => `<label class="inline"><input type="checkbox" name="key" value="${field.key}"> ${field.label}</label>`)
      .join("");
    return `<div class="options">${options}</div><input name="note" placeholder="说明需要补充的原因" required>`;
  }
  if (action === "issue" || action === "extend") {
    return `<input name="deadline" type="datetime-local" required>` +
      `<input name="note" placeholder="备注" required>`;
  }
  if (NOTE_ACTIONS.has(action)) {
    return `<input name="note" placeholder="填写反馈或原因" required>`;
  }
  return "";
}

function renderActions() {
  const application = state.detail.application;
  const actions = availableActions(application.stage, state.identity.role);
  if (actions.length === 0) {
    $("action-area").innerHTML = '<p class="note">当前角色在此阶段没有可用操作。</p>';
    return;
  }
  $("action-area").innerHTML = actions.map((action) => `
    <form class="action-form" data-action="${action}">
      <strong>${ACTION_LABELS[action]}</strong>
      ${actionFields(action)}
      <button type="submit">${ACTION_LABELS[action]}</button>
    </form>`).join("");
  document.querySelectorAll(".action-form").forEach((form) => {
    form.addEventListener("submit", submitActionForm);
  });
}

async function submitActionForm(event) {
  event.preventDefault();
  const form = event.target;
  const action = form.dataset.action;
  const application = state.detail.application;
  const payload = { action, version: application.version };
  const note = form.querySelector('[name="note"]');
  const deadline = form.querySelector('[name="deadline"]');
  if (note) payload.note = note.value.trim();
  if (deadline) {
    if (!deadline.value) {
      setWorkspaceStatus("请选择回复期限", true);
      return;
    }
    payload.deadline = new Date(deadline.value).toISOString();
  }
  if (action === "request_info") {
    payload.keys = [...form.querySelectorAll('input[name="key"]:checked')].map((item) => item.value);
    if (payload.keys.length === 0) {
      setWorkspaceStatus("请至少选择一个待补充字段", true);
      return;
    }
  }
  try {
    await api(`/api/applications/${application.id}/actions`, {
      method: "POST",
      headers: { "Idempotency-Key": newKey() },
      body: JSON.stringify(payload),
    });
    setWorkspaceStatus(`已更新：${ACTION_LABELS[action]}`);
    await refreshAfterChange();
  } catch (error) {
    setWorkspaceStatus(error.message, true);
  }
}

async function retrySync(eventId) {
  try {
    await api(`/api/sync/${eventId}/retry`, {
      method: "POST",
      body: JSON.stringify({ version: state.detail.application.version }),
    });
    setWorkspaceStatus("已重试外部同步");
    await refreshAfterChange();
  } catch (error) {
    setWorkspaceStatus(error.message, true);
  }
}

async function refreshAfterChange() {
  if (state.identity.role === "hr") {
    await loadDashboard(true);
    await loadSimulation();
  }
  await loadApplications();
  if (state.selected) await openApplication(state.selected);
}

async function loadDashboard(initial) {
  if (state.identity.role !== "hr") return;
  const params = new URLSearchParams();
  if (state.filterJob) params.set("job_id", state.filterJob);
  if (!initial && state.revision !== null) params.set("since", state.revision);
  const snapshot = await api(`/api/dashboard?${params.toString()}`);
  if (!snapshot) return;
  const changed = state.revision !== null && snapshot.revision !== state.revision;
  state.dashboard = snapshot;
  state.revision = snapshot.revision;
  $("revision").textContent = `版本 ${snapshot.revision}`;
  renderDashboard();
  if (changed) {
    await loadApplications();
    if (state.selected) await openApplication(state.selected);
    await loadSimulation();
  }
}

function renderDashboard() {
  const dashboard = state.dashboard;
  if (!dashboard) return;
  $("stage-rows").innerHTML = dashboard.stages.map((item) => `
    <tr><td>${escapeHtml(jobTitle(item.job_id))}</td><td>${stageLabel(item.stage)}</td><td>${item.count}</td></tr>
  `).join("");
  $("stage-empty").hidden = dashboard.stages.length > 0;

  $("todo-rows").innerHTML = dashboard.todos.map((item) => `
    <tr>
      <td>${item.application_id.slice(0, 8)}</td>
      <td>${item.owner_id}</td>
      <td>${TODO_KINDS[item.kind] || item.kind}</td>
      <td>${formatTime(item.due_at)}</td>
    </tr>`).join("");
  $("todo-empty").hidden = dashboard.todos.length > 0;

  $("offer-rows").innerHTML = dashboard.offers.map((item) => `
    <tr>
      <td>${escapeHtml(item.batch)}</td>
      <td>${item.sent}</td>
      <td>${item.accepted}</td>
      <td>${item.declined}</td>
      <td>${item.pending}</td>
      <td>${item.overdue}</td>
      <td>${item.rate === null ? "暂无数据" : `${Math.round(item.rate * 100)}%`}</td>
    </tr>`).join("");
  $("offer-empty").hidden = dashboard.offers.length > 0;
}

async function loadSimulation() {
  if (state.identity.role !== "hr") return;
  const simulation = await api("/api/simulation");
  $("sim-messages").innerHTML = simulation.messages.map((item) => `
    <li class="message">
      <div class="note">${formatTime(item.at)} · ${item.application_id.slice(0, 8)}</div>
      <div>${escapeHtml(item.body).replaceAll("\n", "<br>")}</div>
    </li>`).join("");
  $("sim-message-empty").hidden = simulation.messages.length > 0;
  $("sim-rows").innerHTML = simulation.rows.map((row) => `
    <tr data-id="${row.application_id}">
      <td>${row.application_id.slice(0, 8)}</td>
      <td>${escapeHtml(row.job_title)}</td>
      <td>${stageLabel(row.stage)}</td>
      <td>${row.owner_id}</td>
      <td>${formatTime(row.updated_at)}</td>
      <td>
        <input class="remark" value="${escapeHtml(row.remark || "")}">
        <button class="small" data-save="${row.application_id}" data-version="${row.version}">保存</button>
      </td>
    </tr>`).join("");
  $("sim-empty").hidden = simulation.rows.length > 0;
}

async function saveRemark(button) {
  const row = button.closest("tr");
  const remark = row.querySelector("input").value.trim();
  try {
    await api(`/api/simulation/rows/${button.dataset.save}`, {
      method: "PATCH",
      body: JSON.stringify({
        version: Number(button.dataset.version),
        remark: remark === "" ? null : remark,
      }),
    });
    setWorkspaceStatus("备注已保存到模拟台账");
    await loadSimulation();
  } catch (error) {
    setWorkspaceStatus(error.message, true);
  }
}

$("login-form").addEventListener("submit", login);
$("logout").addEventListener("click", logout);
$("upload").addEventListener("click", upload);
$("field-form").addEventListener("submit", saveAndConfirm);
$("chat-form").addEventListener("submit", answerQuestion);

$("filter-job").addEventListener("change", async () => {
  state.filterJob = $("filter-job").value;
  state.revision = null;
  state.selected = null;
  state.detail = null;
  $("detail-panel").hidden = true;
  if (state.identity.role === "hr") await loadDashboard(true);
  await loadApplications();
});

$("application-rows").addEventListener("click", (event) => {
  const row = event.target.closest("tr[data-id]");
  if (row) openApplication(row.dataset.id);
});

$("detail-sync").addEventListener("click", (event) => {
  const button = event.target.closest("[data-retry]");
  if (button) retrySync(button.dataset.retry);
});

$("sim-rows").addEventListener("click", (event) => {
  const button = event.target.closest("[data-save]");
  if (button) saveRemark(button);
});
