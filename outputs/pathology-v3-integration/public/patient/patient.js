"use strict";

const isPatientDemo = document.body.hasAttribute("data-patient-demo");

const reviewLabels = {
  draft: "待提交", submitted: "待复核", in_review: "复核中", awaiting_supplement: "待补件", completed: "已完成",
  awaiting_submission: "待补件", awaiting_confirmation: "待医生确认", closed: "已确认",
};
const eventLabels = {
  case_created: "创建病例", document_uploaded: "归档资料", review_submitted: "提交复核",
  review_started: "医生开始复核", issue_opened: "医生发起补件", supplement_submitted: "提交补件",
  issue_closed: "医生确认补件", review_completed: "复核完成",
};
const dateTime = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const timeLabel = (value) => dateTime.format(new Date(value));
const casePath = (id = activeCase?.id) => "/cases/" + id;
const publicCase = (item) => item?.original_hospital === "NCI GDC" && item.review_reason?.startsWith("TCGA-A8-A09E · ");
const caseDate = item => item.visit_date ? (publicCase(item) ? "示例登记 " : "就诊 ") + item.visit_date : "就诊日期未提供";
let view = "home";
let activeTab = "documents";
let review;
let filter = "";
let caseOffset = 0;
let pendingOffset = 0;
let viewRevision = 0;
let tabRevision = 0;
let reviewRevision = 0;

function node(tag, value, className) {
  const element = document.createElement(tag);
  if (value !== undefined) element.textContent = value;
  if (className) element.className = className;
  return element;
}

function actionButton(label, handler, style = "text") {
  const button = node("button", label, "button " + style);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function pill(status) {
  const label = node("span", reviewLabels[status], "status-pill");
  label.dataset.status = status;
  return label;
}

function record(title, detail, ...actions) {
  const row = node("div", undefined, "record");
  const content = node("div", undefined, "record-main");
  content.append(node("strong", title));
  if (detail) content.append(node("small", detail));
  row.append(content, ...actions);
  return row;
}

function empty(text) {
  return node("p", text, "empty");
}

function resetWorkbench() {
  viewRevision++;
  tabRevision++;
  reviewRevision++;
  review = undefined;
  filter = "";
  caseOffset = 0;
  pendingOffset = 0;
  for (const id of ["case-list", "pending-list", "summary", "case-tab-content", "case-badge", "review-steps"]) {
    get(id).replaceChildren();
  }
  get("case-heading").textContent = "病例详情";
  get("case-description").textContent = "";
  message("page-error");
}

function allowNavigation() {
  return !busy && (!files.some((entry) => !entry.document) ||
    window.confirm("尚有资料未归档。离开此处会清空待上传列表。继续？"));
}

function setNav(page) {
  for (const button of document.querySelectorAll(".patient-nav [data-page]")) {
    if (button.dataset.page === page) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
}

function renderPagination(kind, total, offset, limit) {
  const panel = get(kind + "-pagination");
  panel.hidden = total <= limit;
  panel.querySelector('[data-direction="-1"]').disabled = offset === 0;
  panel.querySelector('[data-direction="1"]').disabled = offset + limit >= total;
  panel.querySelector("small").textContent = total ? (offset + 1) + "–" + Math.min(total, offset + limit) + " / " + total : "";
}

function renderDashboard(data, limit) {
  renderPendingCount(data.supplement_count);
  const workflowStates = [
    ["draft", "待准备", "资料尚未提交复核", "metric-draft"],
    ["submitted", "待医生复核", "已提交，等待医生处理", "metric-submitted"],
    ["in_review", "复核中", "医生正在核对资料", "metric-review"],
    ["awaiting_supplement", "待补件", "需要补充指定资料", "metric-supplement"],
    ["completed", "已完成", "查看历史复核意见", "metric-complete"],
  ];
  const totalCases = Object.values(data.case_counts ?? {}).reduce((sum, count) => sum + count, 0);
  get("case-total").textContent = `共 ${totalCases} 份病例 · 数据实时来自当前账号`;
  get("workflow-metrics").replaceChildren(...workflowStates.map(([status, label, description, tone]) => {
    const card = actionButton("", () => openDashboard("cases", status), "workflow-metric " + tone);
    card.setAttribute("aria-label", `${label} ${data.case_counts?.[status] ?? 0} 份，${description}`);
    const amount = node("strong", String(data.case_counts?.[status] ?? 0), "metric-count");
    const copy = node("span", undefined, "metric-copy");
    copy.append(node("b", label), node("small", description));
    card.append(copy, amount, node("span", "查看 →", "metric-link"));
    return card;
  }));
  const filters = [["", "全部"], ...Object.entries(reviewLabels).slice(0, 5)];
  const buttons = filters.map(([status, title]) => {
    const control = actionButton(title, () => openDashboard("cases", status), "");
    control.setAttribute("aria-pressed", String(filter === status));
    return control;
  });
  get("case-filters").replaceChildren(...buttons);

  const records = data.cases.map((item) => {
    const detail = caseDate(item) +
      (item.awaiting_submission_count ? " · " + item.awaiting_submission_count + " 项待补件" : "");
    const button = actionButton("查看病例 →", () => void openCase(item.case_id));
    button.setAttribute("aria-label", "查看病例 " + item.original_hospital + " " + caseDate(item));
    const row = record(item.original_hospital, detail, pill(item.review_status), button);
    row.classList.add("case-list-row");
    return row;
  });
  get("case-columns").hidden = records.length === 0;
  get("case-list").replaceChildren(...(records.length ? records : [empty(filter ? "这个状态下暂无病例。" : "暂无病例，可以先新建一份病例。")]));

  const issues = data.supplements.map((issue) => {
    const row = record(issue.description, "发起于 " + timeLabel(issue.opened_at),
      actionButton("去补件 →", () => void openCase(issue.case_id, { issue })));
    row.classList.add("pending-record");
    return row;
  });
  get("pending-list").replaceChildren(...(issues.length ? issues : [empty("当前没有需要你补交的资料。")]));
  renderPagination("case", data.case_count, view === "cases" ? caseOffset : 0, limit);
  renderPagination("pending", data.supplement_count, view === "pending" ? pendingOffset : 0, limit);
  if (view === "home") {
    get("case-pagination").hidden = true;
    get("pending-pagination").hidden = true;
  }
}

async function renderCurrentCase(data, revision) {
  const issue = data.supplements[0];
  const current = data.cases.find((item) => item.case_id === issue?.case_id) ??
    data.cases.find((item) => item.review_status !== "completed") ?? data.cases[0];
  const id = issue?.case_id ?? current?.case_id;
  const panel = get("summary");
  delete panel.dataset.publicCase;
  if (!id) {
    panel.replaceChildren(node("h2", "建立第一份病例"), node("p", "保存就诊信息后，就可以上传报告、切片图像和其他诊疗资料。", "muted"));
    panel.hidden = false;
    return;
  }

  const [caseResult, docsResult] = await Promise.allSettled([
    api(casePath(id)), api(casePath(id) + "/documents?limit=3"),
  ]);
  if (revision !== viewRevision) return;
  const item = caseResult.status === "fulfilled" ? caseResult.value : current?.case_id === id ? current : null;
  if (publicCase(item)) panel.dataset.publicCase = "true";
  const docs = docsResult.status === "fulfilled" ? docsResult.value : [];
  const status = issue ? "awaiting_supplement" : current?.review_status;
  const main = node("div", undefined, "current-main");
  const line = node("div", undefined, "current-label");
  line.append(node("span", issue ? "需要你处理" : "当前病例"));
  if (status) line.append(pill(status));
  main.append(line, node("h2", item?.review_reason ?? item?.original_hospital ?? "病例补件"));
  if (item) main.append(node("p", item.original_hospital + " · " + caseDate(item), "muted"));
  const typesInCase = [...new Set(docs.map((doc) => types[doc.document_type]))];
  if (typesInCase.length) {
    const tags = node("div", undefined, "document-tags");
    tags.append(...typesInCase.map((name) => node("span", name)));
    main.append(tags);
  }
  const next = node("div", undefined, "current-action");
  let title = "查看复核进度";
  let description = "打开病例查看进度和原件。";
  let options = { tab: "progress" };
  if (issue) {
    title = "补交资料";
    description = issue.description;
    options = { issue };
  } else if (status === "draft") {
    title = docs.length ? "继续准备复核" : "上传资料";
    description = docs.length ? "查看已归档资料，然后提交复核。" : "把原医院的报告和切片归入这份病例。";
    options = { openUpload: !docs.length };
  }
  next.append(node("strong", title), node("p", description, "muted"),
    actionButton(title + " →", () => void openCase(id, options), "primary"));
  panel.replaceChildren(main, next);
  panel.hidden = false;
}

function renderPendingCount(count) {
  const pending = get("nav-pending");
  pending.hidden = count === 0;
  pending.textContent = count;
}

async function loadDashboard() {
  const revision = ++viewRevision;
  const limit = view === "home" ? 5 : 10;
  const params = new URLSearchParams({
    limit, offset: view === "cases" ? caseOffset : 0, supplement_offset: view === "pending" ? pendingOffset : 0,
  });
  if (view === "cases" && filter) params.set("review_status", filter);
  try {
    const data = await api("/patient/workbench?" + params);
    if (revision !== viewRevision) return;
    renderDashboard(data, limit);
    if (view === "home") await renderCurrentCase(data, revision);
  } catch (error) {
    if (revision === viewRevision) message("page-error", error.message);
  }
}

function openDashboard(page, status = "") {
  if (!allowNavigation()) return;
  clearInlinePreview();
  activeCase = undefined;
  resetQueue();
  archiveRevision++;
  tabRevision++;
  reviewRevision++;
  const changed = page !== view || status !== filter;
  view = page;
  filter = status;
  if (changed) {
    caseOffset = 0;
    pendingOffset = 0;
  }
  message("page-error");
  setNav(page);
  get("dashboard").hidden = false;
  get("case-workspace").hidden = true;
  const heading = get("dashboard-title").querySelector("h1");
  heading.textContent = { home: "患者工作台", cases: "我的病例", pending: "待办补件" }[page];
  get("dashboard-caption").textContent = {
    home: "查看当前病例和需要处理的事项",
    cases: "查看就诊资料、复核申请和历史记录",
    pending: "按医生发起的事项补交资料",
  }[page];
  get("new-case").hidden = page === "pending";
  get("summary").hidden = true;
  get("case-pulse").hidden = page !== "home";
  get("dashboard-side").hidden = page === "cases";
  get("case-columns").hidden = true;
  get("dashboard-grid").dataset.mode = page;
  get("case-list-panel").hidden = page === "pending";
  get("pending-list-panel").hidden = page === "cases";
  get("case-filters").hidden = page !== "cases";
  get("case-list-panel").querySelector(".panel-head button").hidden = page !== "home";
  get("pending-list-panel").querySelector(".panel-head button").hidden = page !== "home";
  get("case-pagination").hidden = true;
  get("pending-pagination").hidden = true;
  get("case-list").replaceChildren(empty("正在读取病例…"));
  get("pending-list").replaceChildren(empty("正在读取补件…"));
  void loadDashboard();
}

async function openCase(id, { issue, openUpload = false, createdCase, tab = "documents" } = {}) {
  if (!allowNavigation()) return;
  const revision = ++viewRevision;
  tabRevision++;
  reviewRevision++;
  message("page-error");
  try {
    const [item, status] = await Promise.all([
      createdCase ?? api(casePath(id)),
      api(casePath(id) + "/review"),
    ]);
    if (revision !== viewRevision) return;
    view = "case";
    review = status;
    selectCase(item);
    setNav("cases");
    get("dashboard").hidden = true;
    get("case-workspace").hidden = false;
    renderCaseHeading();
    hideUpload();
    openTab(tab);
    window.scrollTo(0, 0);
    get("case-heading").focus({ preventScroll: true });
    if (issue || openUpload) showUpload({ issue });
  } catch (error) {
    if (revision === viewRevision) message("page-error", error.message);
  }
}

function renderCaseHeading() {
  get("case-heading").textContent = activeCase.review_reason;
  get("case-description").textContent = activeCase.original_hospital + " · " + caseDate(activeCase);
  get("public-case-source").hidden = !publicCase(activeCase);
  get("drawer-case").textContent = activeCase.original_hospital + " · " + activeCase.review_reason;
  get("case-badge").replaceChildren(pill(review.status));
  get("edit-case").disabled = false;
  renderNextAction();
  const progress = review.status === "completed" ? 3 : review.started_at ? 2 : review.submitted_at ? 1 : 0;
  const list = ["准备资料", "已送审", "医生复核", "复核完成"].map((title, index) => {
    const step = node("li", title, index < progress ? "reached" : "");
    if (index === progress) step.setAttribute("aria-current", "step");
    return step;
  });
  get("review-steps").replaceChildren(...list);
}

function renderNextAction() {
  if (!activeCase || !review) return;
  const heading = get("next-heading");
  const info = get("next-detail");
  const action = get("case-next-action");
  const submit = get("send-review");
  get("case-next").dataset.status = review.status;
  const hasDocuments = documents.length > 0;
  submit.hidden = review.status !== "draft" || (isPatientDemo && !hasDocuments);
  submit.classList.toggle("primary", hasDocuments);
  submit.classList.toggle("text", !hasDocuments);
  action.hidden = false;
  if (review.status === "draft") {
    heading.textContent = hasDocuments ? "准备提交复核" : "准备病例资料";
    info.textContent = hasDocuments ? "已归档 " + documents.length + " 份资料。" : "可以上传报告、切片图像或检查结果。";
    action.hidden = hasDocuments;
    action.textContent = "上传资料";
    action.onclick = () => showUpload();
  } else if (review.status === "awaiting_supplement") {
    heading.textContent = "补交医生需要的资料";
    info.textContent = "有 " + review.awaiting_submission_count + " 项待补件，打开记录可看医生要求。";
    action.textContent = "查看补件";
    action.onclick = () => void openTab("issues");
  } else {
    heading.textContent = { submitted: "等待医生开始复核", in_review: "医生正在复核", completed: "复核已完成" }[review.status];
    info.textContent = review.status === "completed" ? "打开进度查看医生意见和对应证据。"
      : review.open_issue_count ? "已补交的资料等待医生确认。" : "查看病例时间线了解当前进度。";
    action.textContent = review.status === "completed" ? "查看复核意见" : "查看进度";
    action.onclick = () => void openTab("progress");
  }
}

async function refreshCaseReview() {
  if (view !== "case") return;
  const revision = ++reviewRevision;
  try {
    const [status, summary] = await Promise.all([
      api(casePath() + "/review"),
      api("/patient/workbench?limit=1"),
    ]);
    if (revision !== reviewRevision) return;
    review = status;
    renderCaseHeading();
    renderPendingCount(summary.supplement_count);
  } catch (error) {
    if (revision === reviewRevision) message("page-error", error.message);
  }
}

function openCaseForm(edit = false) {
  if (!edit && !allowNavigation()) return;
  const form = get("case-form");
  form.reset();
  delete form.dataset.caseId;
  if (edit) {
    form.dataset.caseId = activeCase.id;
    for (const input of ["review_reason", "original_hospital", "visit_date"]) form.elements.namedItem(input).value = activeCase[input];
  }
  get("new-case-title").textContent = edit ? "编辑病例信息" : "新建病例";
  get("new-case-hint").hidden = edit;
  form.querySelector('[type="submit"]').textContent = edit ? "保存信息" : "创建并上传资料";
  message("case-error");
  get("case-dialog").showModal();
}

function hideUpload() {
  if (get("upload-dialog").open) get("upload-dialog").close();
  get("upload-context").hidden = true;
}

function showUpload({ issue, target } = {}) {
  if ((issue?.id !== uploadIssue?.id || target?.id !== versionTarget?.id) && !allowNavigation()) return;
  if (busy) return;
  if (issue?.id !== uploadIssue?.id || target?.id !== versionTarget?.id) resetQueue();
  uploadIssue = issue;
  versionTarget = target;
  openTab("documents");
  get("upload-dialog-title").textContent = issue ? "补交资料" : target ? "上传新版本" : "上传资料";
  get("upload-context").hidden = !issue && !target;
  get("upload-context-title").textContent = issue ? "补交以下资料" : "上传新版本";
  get("upload-context-text").textContent = issue?.description ??
    (target ? types[target.document_type] + " · " + target.source_hospital + " · 当前版本 " + target.latest_version : "");
  get("dropzone").querySelector("h2").textContent = target ? "选择一个文件作为新版本" : "拖入文件，或从设备选择";
  get("review-heading").querySelector("p").textContent = target
    ? "新版本沿用这份资料已登记的类型、来源医院和样本信息。"
    : "请确认资料类型和来源医院，也可以补充检查日期与样本编号。";
  get("file-input").multiple = !target;
  const requiredRoles = issue?.graph_context?.requested_roles;
  get("file-input").accept = requiredRoles?.length
    ? [...new Set(requiredRoles.flatMap(role => analysisRoles[role].extensions))].join(",")
    : Object.keys(formats).map(value => "." + value).join(",");
  renderFlow();
  if (!get("upload-dialog").open) get("upload-dialog").showModal();
  get("choose-files").focus({ preventScroll: true });
}

function closeUpload() {
  if (!allowNavigation()) return;
  resetQueue();
  uploadIssue = undefined;
  versionTarget = undefined;
  hideUpload();
  get("toggle-upload").focus();
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = node("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function originalDownload(versionPath, filename) {
  const control = actionButton("下载原件", async () => {
    control.disabled = true;
    const status = node("p", undefined, "muted");
    status.setAttribute("role", "status");
    control.after(status);
    try {
      const blob = await api(versionPath + "/file?download=true", { binary: true });
      if (control.isConnected) downloadBlob(blob, filename);
      status.remove();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      control.disabled = false;
    }
  });
  return control;
}

async function viewExactFile(caseId, documentId, version, filename = "", locator) {
  const revision = startPreview(filename || "资料原件");
  const path = casePath(caseId) + "/documents/" + documentId + "/versions";
  try {
    let name = filename;
    if (!name) {
      const versions = await allPages(path);
      name = versions.find((item) => item.version === version)?.filename;
      if (!name) throw new Error("找不到此版本的原件。");
    }
    if (locator?.kind === "table_row") {
      const params = new URLSearchParams({ start_row: locator.row, limit: 1 });
      if (locator.sheet) params.set("sheet", locator.sheet);
      const table = await api(path + "/" + version + "/rows?" + params);
      if (revision !== previewRevision) return;
      get("preview-title").textContent = name;
      const values = table.rows[0]?.cells ?? [];
      get("preview-content").replaceChildren(
        node("p", (locator.sheet ? locator.sheet + " · " : "") + "第 " + locator.row + " 行"),
        node("pre", values.join("  |  ")),
        originalDownload(path + "/" + version, name),
      );
      return;
    }
    const blob = await api(path + "/" + version + "/file", { binary: true });
    if (revision !== previewRevision) return;
    get("preview-title").textContent = name;
    await showPreview(blob, name, revision, locator, path + "/" + version);
  } catch (error) {
    if (revision === previewRevision) get("preview-content").textContent = error.message;
  }
}

async function viewVersions(item) {
  const revision = startPreview("资料版本");
  try {
    const list = await allPages(casePath(item.case_id) + "/documents/" + item.id + "/versions");
    if (revision !== previewRevision) return;
    const rows = list.map((version) => record(version.filename, "版本 " + version.version + " · " + timeLabel(version.created_at),
      actionButton("查看原件", () => void viewExactFile(item.case_id, item.id, version.version, version.filename))));
    get("preview-content").replaceChildren(...rows);
  } catch (error) {
    if (revision === previewRevision) get("preview-content").textContent = error.message;
  }
}

function detail(title, ...children) {
  const section = node("section", undefined, "surface detail-surface");
  section.append(node("h2", title), ...children);
  return section;
}

async function showIssueHistory(issue) {
  const revision = startPreview("补件记录");
  try {
    const list = await allPages(casePath(issue.case_id) + "/issues/" + issue.id + "/submissions");
    if (revision !== previewRevision) return;
    const rows = list.map(item => {
      const actions = [actionButton("查看原件", () => void viewExactFile(issue.case_id, item.document_id, item.version, item.filename))];
      if (issue.graph_context && issue.status !== "closed") {
        const feedback = node("p");
        feedback.setAttribute("role", "status");
        const extract = actionButton("重新提取", async () => {
          extract.disabled = true;
          feedback.textContent = "正在提取…";
          try {
            feedback.textContent = await extractSupplement(issue.case_id, item) ? "提取完成" : "提取未完成，请核对原件是否清晰。";
          } catch (error) {
            feedback.textContent = error.message;
          } finally {
            extract.disabled = false;
          }
        });
        actions.push(extract, feedback);
      }
      return record(item.filename, timeLabel(item.submitted_at), ...actions);
    });
    get("preview-content").replaceChildren(node("p", issue.description), ...rows);
  } catch (error) {
    if (revision === previewRevision) get("preview-content").textContent = error.message;
  }
}

function issuePanel(issues) {
  const list = issues.map((issue) => {
    const actions = [pill(issue.status)];
    if (issue.submission_count) actions.push(actionButton("查看记录", () => void showIssueHistory(issue)));
    if (issue.status !== "closed") actions.push(actionButton("补交资料", () => showUpload({ issue })));
    return record(issue.description, "发起于 " + timeLabel(issue.opened_at) + " · 已补交 " + issue.submission_count + " 份", ...actions);
  });
  return detail("补件记录", ...(list.length ? list : [empty("暂无补件记录。")]));
}

function samplePanel(samples, path) {
  const form = node("form", undefined, "detail-form");
  const inputs = [
    ["source_hospital", "来源医院", "text", 160, activeCase.original_hospital],
    ["sample_number", "样本编号", "text", 80, ""],
    ["collection_date", "取材日期（选填）", "date", 0, ""],
  ];
  for (const [name, title, type, max, value] of inputs) {
    const label = node("label", title);
    const input = node("input");
    Object.assign(input, { name, type, value, required: type === "text" });
    if (max) input.maxLength = max;
    label.append(input);
    form.append(label);
  }
  const save = node("button", "登记样本", "button primary");
  save.type = "submit";
  form.append(save);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (save.disabled) return;
    const data = Object.fromEntries(new FormData(form));
    data.source_hospital = data.source_hospital.trim();
    data.sample_number = data.sample_number.trim();
    if (!data.collection_date) delete data.collection_date;
    void performAction(save, () => api(path + "/samples", { method: "POST", data }),
      () => { if (activeTab === "samples") openTab("samples"); });
  });
  const rows = samples.map((sample) => record(sample.sample_number,
    [sample.source_hospital, sample.collection_date].filter(Boolean).join(" · "),
    actionButton("关联资料", () => void sampleEvidence(sample, activeCase.id))));
  return detail("样本档案", node("p", "样本编号与来源医院一致时，系统会查找匹配资料。", "muted detail-block"),
    form, ...(rows.length ? rows : [empty("当前病例暂无样本档案。")]));
}

async function sampleEvidence(sample, caseId) {
  const revision = startPreview("样本 " + sample.sample_number + " · 关联资料");
  const path = casePath(caseId) + "/samples/" + sample.id + "/evidence";
  const pane = get("preview-content");
  try {
    const [links, choices] = await Promise.all([allPages(path), allPages(casePath(caseId) + "/documents")]);
    if (revision !== previewRevision) return;
    const rows = links.map((link) => {
      const actions = [actionButton("查看原件", () => void viewExactFile(caseId, link.document_id, link.version, link.filename, link.locator))];
      if (link.link_id) {
        const remove = actionButton("取消关联", () => void performAction(remove,
          () => api(path + "/" + link.link_id, { method: "DELETE" }),
          () => { if (revision === previewRevision) void sampleEvidence(sample, caseId); }));
        actions.push(remove);
      }
      return record(link.filename, (link.method === "manual" ? "手动关联" : "按样本编号关联") + " · 版本 " + link.version, ...actions);
    });
    if (!isPatientDemo) {
      const picker = choices.length ? evidencePicker({
        documents: choices, path: casePath(caseId), getVersions: allPages, getJson: api,
        label: item => documentNames.get(item.id) ?? types[item.document_type] + " · " + item.source_hospital,
        apply: async evidence => {
          await api(path, { method: "POST", data: evidence });
          if (revision === previewRevision) await sampleEvidence(sample, caseId);
        },
      }) : null;
      pane.replaceChildren(...(picker ? [picker] : []), ...(rows.length ? rows : [empty("该样本暂无关联资料。")]));
      return;
    }
    const form = node("form", undefined, "detail-form");
    const label = node("label", "选择要关联的整份资料");
    const select = node("select");
    for (const document of choices) {
      const name = documentNames.get(document.id) ?? types[document.document_type] + " · " + document.source_hospital;
      select.add(new Option(name + " · 版本 " + document.latest_version, document.id));
    }
    label.append(select);
    const save = node("button", "确认关联", "button primary");
    save.type = "submit";
    form.append(label, save);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const item = choices.find((document) => document.id === select.value);
      if (!item || save.disabled) return;
      void performAction(save, () => api(path, {
        method: "POST",
        data: { document_id: item.id, version: item.latest_version, locator: { kind: "file" } },
      }), () => { if (revision === previewRevision) void sampleEvidence(sample, caseId); });
    });
    pane.replaceChildren(...(choices.length ? [form] : []), ...(rows.length ? rows : [empty("该样本暂无关联资料。")]));
  } catch (error) {
    if (revision === previewRevision) pane.textContent = error.message;
  }
}

async function performAction(control, operation, success) {
  const id = activeCase?.id;
  const account = session;
  control.disabled = true;
  message("page-error");
  try {
    const result = await operation();
    if (session === account && activeCase?.id === id && view === "case") success?.(result);
  } catch (error) {
    if (session === account && activeCase?.id === id && view === "case") message("page-error", error.message);
  } finally {
    control.disabled = false;
  }
}

function doctorGrantForm(path) {
  const form = node("form", undefined, "detail-form");
  const label = node("label", "医生账号邮箱");
  const email = node("input");
  email.type = "email";
  email.required = true;
  email.placeholder = isPatientDemo ? "doctor@example.test" : "输入已通过资格审核的医生邮箱";
  label.append(email);
  const submit = node("button", "授权医生", "button primary");
  submit.type = "submit";
  form.append(label, submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const recipient = email.value.trim().toLowerCase();
    if (!recipient || submit.disabled) return;
    if (!window.confirm("确认允许 " + recipient + " 查看当前病例及资料？")) return;
    void performAction(submit, () => api(path + "/doctor-grants", {
      method: "POST", data: { email: recipient },
    }), () => {
      if (activeTab === "grants") void openTab("grants");
    });
  });
  return form;
}

function doctorDirectory(path, grants) {
  const section = node("section", undefined, "doctor-directory");
  const form = node("form", undefined, "detail-form doctor-search");
  const label = node("label", "查找复核医生");
  const input = node("input");
  input.type = "search";
  input.maxLength = 160;
  input.placeholder = "输入医院、科室或医生姓名";
  label.append(input);
  const submit = node("button", "搜索医生", "button");
  submit.type = "submit";
  form.append(label, submit);
  const results = node("div", undefined, "doctor-results");
  results.setAttribute("aria-live", "polite");
  let searchRevision = 0;
  const size = 8;

  async function search(keyword, offset = 0) {
    const revision = ++searchRevision;
    results.replaceChildren(empty("正在查找医生…"));
    try {
      const query = new URLSearchParams({ q: keyword, offset, limit: size + 1 });
      const matches = await api(path + "/doctors?" + query);
      if (revision !== searchRevision || !results.isConnected) return;
      const rows = matches.slice(0, size).map((doctor) => {
        const detail = doctor.hospital + " · " + doctor.department;
        if (grants.some((item) => item.doctor_id === doctor.doctor_id)) {
          return record(doctor.full_name, detail, node("span", "已授权", "status-pill"));
        }
        const grantButton = actionButton("选择医生", () => {
          if (!window.confirm("确认允许" + doctor.hospital + " " + doctor.department + "的" + doctor.full_name +
              "医生查看当前病例及资料？")) return;
          void performAction(grantButton, () => api(path + "/doctor-grants", {
            method: "POST", data: { doctor_id: doctor.doctor_id },
          }), () => {
            if (activeTab === "grants") void openTab("grants");
          });
        });
        grantButton.setAttribute("aria-label", "选择医生 " + doctor.full_name + " · " + detail);
        return record(doctor.full_name, detail, grantButton);
      });
      const controls = node("div", undefined, "pagination");
      if (offset) controls.append(actionButton("上一页", () => void search(keyword, offset - size), ""));
      if (matches.length > size) controls.append(actionButton("下一页", () => void search(keyword, offset + size), ""));
      if (controls.childElementCount) rows.push(controls);
      const noMatches = keyword ? "没有找到匹配的医生，请试试医院简称或医生姓名。" : "目前暂无通过审核的医生。";
      results.replaceChildren(...(rows.length ? rows : [empty(noMatches)]));
    } catch (error) {
      if (revision === searchRevision && results.isConnected) results.replaceChildren(empty(error.message));
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void search(input.value.trim());
  });
  section.append(form, results);
  void search("");
  return section;
}

function grantPanel(grants, path) {
  const grantsPath = path + "/doctor-grants";
  const rows = grants.map((grant) => {
    const remove = actionButton("撤回授权", () => {
      if (!window.confirm("撤回后，这位医生将不能继续访问该病例。确认撤回？")) return;
      void performAction(remove, () => api(grantsPath + "/" + grant.doctor_id, { method: "DELETE" }),
        () => {
          if (activeTab === "grants") void openTab("grants");
        });
    });
    const profile = grant.profile;
    const description = [profile?.hospital, profile?.department, "授权于 " + timeLabel(grant.granted_at)].filter(Boolean).join(" · ");
    return record(profile?.full_name ?? grant.doctor_email ?? "已授权医生", description, remove);
  });
  return detail("病例访问权限", node("p", "仅向选中的医生开放当前病例及其资料。", "muted detail-block"),
    isPatientDemo ? doctorGrantForm(path) : doctorDirectory(path, grants), node("h3", "已授权医生", "grant-list-title"),
    ...(rows.length ? rows : [empty("当前病例暂无已授权医生。")]));
}

function reviewEvidenceLinks(evidence, caseId) {
  return (evidence ?? []).map((item, index) =>
    actionButton("证据 " + (index + 1) + " · v" + item.version + " · " + evidencePosition(item.locator),
      () => void viewExactFile(caseId, item.document_id, item.version, "", item.locator)));
}

function progressPanels(events, caseId) {
  const panels = [];
  if (review.note) {
    const note = node("div", undefined, "detail-block");
    note.append(node("p", review.note));
    panels.push(detail("医生复核意见", note, ...reviewEvidenceLinks(review.evidence, caseId)));
  }
  const list = node("ol", undefined, "timeline");
  list.append(...events.map((event) => {
    const row = node("li");
    row.append(node("strong", eventLabels[event.event_type]), node("small", timeLabel(event.occurred_at)));
    if (event.document_id && event.version && event.filename) {
      row.append(actionButton(event.filename, () => void viewExactFile(caseId, event.document_id, event.version, event.filename)));
    }
    return row;
  }));
  panels.push(detail("病例时间线", list));
  return panels;
}

async function viewHandoff(item, path) {
  const revision = startPreview("交接清单 · 版本 " + item.version);
  try {
    const result = await api(path + "/" + item.version);
    if (revision !== previewRevision) return;
    const details = result.snapshot;
    const files = details.documents.map(doc => record(doc.file_version.filename,
      types[doc.document_type] + " · 版本 " + doc.file_version.version,
      actionButton("查看原件", () => void viewExactFile(result.case_id, doc.id, doc.file_version.version, doc.file_version.filename))));
    get("preview-content").replaceChildren(
      node("strong", details.case.review_reason),
      node("p", caseDate(details.case) + " · " + details.case.original_hospital, "detail-block muted"),
      node("p", "复核状态 " + reviewLabels[details.review.status] + " · " + files.length + " 份资料"),
      ...files,
      ...(details.samples ?? []).map(item => record("样本 " + item.sample_number, [item.source_hospital, item.collection_date].filter(Boolean).join(" · "))),
      ...(details.issues ?? []).map(item => record(item.description, reviewLabels[item.status] ?? item.status)),
      ...(details.review.note ? [node("h3", "复核意见"), node("p", details.review.note),
        ...reviewEvidenceLinks(details.review.evidence, result.case_id)] : []),
    );
  } catch (error) {
    if (revision === previewRevision) get("preview-content").textContent = error.message;
  }
}

function handoffPanel(list, path) {
  const generate = actionButton("生成交接清单", () => void performAction(generate,
    () => api(path, { method: "POST" }),
    () => { if (activeTab === "handoffs") openTab("handoffs"); }), "primary");
  const controls = node("div", undefined, "panel-actions");
  controls.append(node("p", "保存当前病例资料与复核进度，供后续交接。", "muted"), generate);
  const rows = list.map((item) => {
    const download = actionButton("下载 PDF", () => void performAction(download,
      () => api(path + "/" + item.version + "/pdf", { binary: true }),
      (blob) => downloadBlob(blob, "病例交接清单-V" + item.version + ".pdf")));
    const actions = [actionButton("查看", () => void viewHandoff(item, path))];
    if (!isPatientDemo) actions.push(download);
    return record("清单版本 " + item.version, timeLabel(item.created_at), ...actions);
  });
  return detail("交接清单", controls, ...(rows.length ? rows : [empty("暂无已生成的交接清单。")]));
}

async function openTab(tab) {
  activeTab = tab;
  const revision = ++tabRevision;
  const more = get("case-more");
  more.open = false;
  const moreTitle = more.querySelector("summary");
  const moreLabel = { samples: "样本档案", handoffs: "交接清单" }[tab];
  moreTitle.firstChild.textContent = (moreLabel ?? "档案与交接") + " ";
  if (moreLabel) moreTitle.setAttribute("aria-current", "page");
  else moreTitle.removeAttribute("aria-current");
  for (const button of document.querySelectorAll("[data-tab]")) {
    if (button.dataset.tab === tab) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  const pane = get("case-tab-content");
  get("document-pane").hidden = tab !== "documents";
  pane.hidden = tab === "documents";
  if (pane.hidden) return;
  pane.replaceChildren(empty("正在读取…"));
  const caseId = activeCase.id;
  const path = casePath(caseId);
  try {
    if (tab === "analysis" && !isPatientDemo) {
      pane.replaceChildren(documentAnalysisPanel(path, {
        request: (endpoint, options) => api(endpoint, options && { method: options.method, data: options.body }),
        list: allPages, canExtract: true, documentLabel: doc => documentNames.get(doc.id) ?? types[doc.document_type],
        openSource: (source, locator) => void viewExactFile(caseId, source.document_id, source.version, source.filename, locator),
      }));
      return;
    }
    const routes = { samples: "/samples", issues: "/issues", grants: "/doctor-grants", progress: "/timeline", handoffs: "/handoffs" };
    const [data, currentReview] = await Promise.all([
      allPages(path + routes[tab]), tab === "progress" ? api(path + "/review") : null,
    ]);
    if (revision !== tabRevision) return;
    if (tab === "samples") pane.replaceChildren(samplePanel(data, path));
    if (tab === "issues") pane.replaceChildren(issuePanel(data));
    if (tab === "grants") pane.replaceChildren(grantPanel(data, path));
    if (tab === "progress") {
      review = currentReview;
      renderCaseHeading();
      pane.replaceChildren(...progressPanels(data, caseId));
    }
    if (tab === "handoffs") pane.replaceChildren(handoffPanel(data, path + routes[tab]));
  } catch (error) {
    if (revision === tabRevision) pane.replaceChildren(empty(error.message));
  }
}

get("workbench").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.page) openDashboard(button.dataset.page);
  if (button.dataset.tab && activeCase) void openTab(button.dataset.tab);
  if (button.dataset.paginate) {
    const step = Number(button.dataset.direction) * 10;
    if (button.dataset.paginate === "cases") caseOffset += step;
    else pendingOffset += step;
    button.disabled = true;
    void loadDashboard();
  }
});

get("sample-matches")?.addEventListener("click", async () => {
  const item = inlineSelection;
  if (!item) return;
  const revision = startPreview("样本匹配");
  const path = casePath(item.case_id);
  const pane = get("preview-content");
  try {
    const result = await api(path + "/documents/" + item.id + "/sample-matches");
    if (previewRevision !== revision) return;
    const summary = result.status === "matched" ? "按来源医院和样本编号找到唯一匹配。"
      : result.candidate_count ? "找到 " + result.candidate_count + " 个候选，请核对后手动关联。"
      : "没有匹配样本，可先登记样本，再关联原件。";
    pane.replaceChildren(node("p", summary), ...result.candidates.map(sample =>
      record(sample.sample_number, [sample.source_hospital, sample.collection_date].filter(Boolean).join(" · "),
        actionButton("查看样本关联", () => void sampleEvidence(sample, item.case_id)))));
  } catch (error) {
    if (previewRevision === revision) pane.textContent = error.message;
  }
});
get("edit-case").addEventListener("click", () => openCaseForm(true));
get("toggle-upload").addEventListener("click", () => showUpload());
get("close-upload").addEventListener("click", closeUpload);
get("return-archive").addEventListener("click", closeUpload);
get("upload-dialog").addEventListener("cancel", (event) => {
  event.preventDefault();
  closeUpload();
});
get("ordinary-upload").addEventListener("click", () => showUpload());
get("send-review").addEventListener("click", () => {
  const control = get("send-review");
  if (busy) return;
  if (files.some((entry) => !entry.document)) {
    message("page-error", "还有资料未归档，请先完成上传。");
    return;
  }
  if (!window.confirm("确认提交这份病例复核？")) return;
  void performAction(control, () => api(casePath() + "/review/submit", { method: "POST" }), (status) => {
    review = status;
    renderCaseHeading();
    void openTab("progress");
  });
});
