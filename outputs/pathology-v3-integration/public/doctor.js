"use strict";

const doctorStatus = {
  draft: "草稿", submitted: "待复核", in_review: "复核中",
  awaiting_supplement: "待补件", completed: "已完成"
};
const doctorIssueStatus = { awaiting_submission: "待补交", awaiting_confirmation: "待确认", closed: "已关闭" };
const doctorDocumentType = {
  pathology_report: "病理报告", imaging_report: "影像报告", lab_result: "检验结果",
  discharge_summary: "出院记录", slide_image: "切片图像", other: "其他资料"
};
const doctorPageSize = 10;
let doctorData;
let doctorLoading = false;
let doctorError = "";
let doctorRevision = 0;
let doctorDialogRevision = 0;
let doctorFileUrl;
let doctorCaseId;
let doctorStatusFilter = "";
let doctorCaseSearch = "";
let doctorCaseOffset = 0;
let doctorIssueOffset = 0;
let doctorMutation = false;

function resetDoctorWorkspace() {
  doctorRevision++;
  doctorDialogRevision++;
  clearDoctorFile();
  doctorData = undefined;
  doctorCaseId = undefined;
  doctorStatusFilter = "";
  doctorCaseSearch = "";
  doctorCaseOffset = 0;
  doctorIssueOffset = 0;
}

function clearDoctorFile() {
  if (doctorFileUrl) URL.revokeObjectURL(doctorFileUrl);
  doctorFileUrl = undefined;
}

function doctorCasePath(id = doctorCaseId) {
  return "/cases/" + encodeURIComponent(id);
}

function doctorTag(labels, status, pending = false) {
  return badge(escape(labels[status] ?? status ?? "—"), pending);
}

function doctorResults(body, empty) {
  if (doctorLoading) return '<div class="empty" role="status">正在加载…</div>';
  if (doctorError) return `<div class="empty"><p role="alert">${escape(doctorError)}</p>${button("重新加载", "doctor-retry")}</div>`;
  return body || `<div class="empty">${empty}</div>`;
}

function doctorPagination(key, offset, total) {
  if (!offset && total <= doctorPageSize) return "";
  return `<nav class="admin-pagination" aria-label="列表分页">
    <button type="button" class="btn" data-action="doctor-offset:${key},${Math.max(0, offset - doctorPageSize)}" ${offset ? "" : "disabled"}>上一页</button>
    <span>第 ${Math.floor(offset / doctorPageSize) + 1} 页</span>
    <button type="button" class="btn" data-action="doctor-offset:${key},${offset + doctorPageSize}" ${offset + doctorPageSize < total ? "" : "disabled"}>下一页</button>
  </nav>`;
}

function doctorWorkbench() {
  const overview = state.page === "doctor-home";
  const cases = state.page !== "doctor-tasks";
  const tasks = state.page !== "doctor-cases";
  const title = overview ? "医生工作台" : cases ? "授权病例" : "补件待办";
  const description = overview ? "查看待复核病例、复核进度与待确认的补交材料。"
    : cases ? "查找已获授权的病例，按复核状态筛选。" : "打开病例并核对患者补交的资料版本。";
  const data = doctorData;
  const filters = [["", "全部"], ...Object.entries(doctorStatus)];
  const records = cases ? `<section class="panel">
    <header class="panel-top"><h2>授权病例</h2>${overview ? button("查看列表", "page:doctor-cases", "text") : ""}</header>
    ${overview ? "" : `<form class="doctor-case-search" data-form="doctor-search" role="search" aria-label="授权病例搜索">
      <label for="doctor-case-search">查找病例</label>
      <div class="doctor-case-search-controls">
        <input type="search" id="doctor-case-search" name="q" maxlength="160" autocomplete="off"
          placeholder="TCGA 编号、样本编号或来源" value="${escape(doctorCaseSearch)}">
        <button class="btn primary" type="submit">搜索</button>
        ${doctorCaseSearch ? button("清除搜索", "doctor-clear-search", "text") : ""}
      </div>
    </form>
    <div class="audit-filters doctor-case-filters" role="group" aria-label="复核状态">
      ${filters.map(([value, label]) => `<button class="btn" type="button" data-action="doctor-filter:${value}"
        aria-pressed="${doctorStatusFilter === value}">${label}</button>`).join("")}
      <span class="doctor-case-count" role="status">共 ${data?.case_count ?? 0} 例</span>
    </div>`}
    ${data?.cases.length ? adminTable(["病例来源", "就诊日期", "复核状态", "操作"], data.cases.map(row => [
      `<strong>${adminCell(row.original_hospital)}</strong>`, adminCell(row.visit_date), doctorTag(doctorStatus, row.review_status),
      button("打开病例", "doctor-case:" + encodeURIComponent(row.case_id))
    ])) : `<div class="empty">${doctorCaseSearch && !overview ? "找不到符合当前关键词和状态的病例。" : "暂无符合条件的病例"}</div>`}
    ${doctorPagination("case", doctorCaseOffset, data?.case_count ?? 0)}
  </section>` : "";
  const supplements = tasks ? `<section class="panel">
    <header class="panel-top"><h2>待确认补件</h2>${overview ? button("查看待办", "page:doctor-tasks", "text") : ""}</header>
    ${data?.supplements.length ? `<ul class="doctor-task-list">${data.supplements.map(row =>
      `<li><div><strong>${adminCell(row.description)}</strong><small>已补交 ${adminCell(row.submission_count)} 份资料</small></div>
        ${button("核对", "doctor-task:" + encodeURIComponent(row.case_id) + "," + encodeURIComponent(row.id))}</li>`
    ).join("")}</ul>` : '<div class="empty">暂无待确认补件</div>'}
    ${doctorPagination("issue", doctorIssueOffset, data?.supplement_count ?? 0)}
  </section>` : "";
  const summary = data && overview ? `<section class="panel admin-summary" aria-label="工作台统计">
    <div class="admin-stat admin-priority"><h2>待复核病例</h2><strong>${adminCell(data.case_counts.submitted ?? 0)}</strong>
      ${button("查看待复核病例", "doctor-filter:submitted", "primary")}</div>
    <div class="admin-stat"><h2>待确认补件</h2><strong>${adminCell(data.supplement_count)}</strong>
      ${button("查看补件待办", "page:doctor-tasks", "text")}</div>
  </section>` : "";
  return `${heading(title, description)}<div class="admin-results" tabindex="-1">
    ${doctorResults(data ? `${summary}<div class="${overview ? "admin-overview" : ""}">${records}${supplements}</div>` : "", "暂无数据")}
  </div>`;
}

function doctorDetail() {
  const data = doctorData;
  const title = heading("病例复核", data ? `${adminCell(data.record.original_hospital)} · 就诊日期 ${adminCell(data.record.visit_date)}` : "",
    `<div class="doctor-case-heading-actions">
      ${button("返回授权病例", "page:doctor-cases", "text")}
      ${data ? '<button type="button" class="btn primary" data-action="doctor-case-assistant" hidden>病例证据助手</button>' : ""}
    </div>`);
  if (!data) return `${title}<div class="admin-results" tabindex="-1">${doctorResults("", "暂无病例详情")}</div>`;
  const { record, review, documents, issues } = data;
  const active = review.status !== "completed";
  return `${title}<div class="admin-results" tabindex="-1">
    <section class="panel admin-summary">
      <div class="admin-stat admin-priority">
        <h2>复核事由</h2><p class="doctor-reason">${adminCell(record.review_reason)}</p>
        <p class="mono">${adminCell(record.id)}</p>
      </div>
      <div class="admin-stat">
        <div>${doctorTag(doctorStatus, review.status, review.status === "awaiting_supplement")}</div>
        <p>未关闭补件 ${adminCell(review.open_issue_count)} 项</p>
        <div class="request-actions">
          ${active && review.submitted_at && !review.started_at ? button("开始复核", "doctor-start", "primary") : ""}
          ${active ? button("发起补件", "doctor-open-issue") : ""}
          ${active && review.started_at && review.open_issue_count === 0 ? button("填写意见并完成", "doctor-open-completion", "primary") : ""}
          ${button("样本档案", "doctor-samples", "text")}
          ${button("病例时间线", "doctor-timeline", "text")}
          ${button("交接清单", "doctor-handoffs", "text")}
        </div>
      </div>
    </section>
    <div id="doctor-case-dossier" hidden></div>
    <div id="doctor-agent-review" hidden></div>
    <div class="admin-overview">
      <section class="panel">
        <header class="panel-top"><h2>病例资料</h2></header>
        ${documents.length ? adminTable(["资料类型", "来源医院 / 样本", "最新版本", "操作"], documents.map(item => [
          adminCell(doctorDocumentType[item.document_type] ?? item.document_type),
          `${adminCell(item.source_hospital)}<small>${adminCell(item.sample_number)}</small>`, adminCell(item.latest_version),
          button("查看版本", "doctor-document:" + encodeURIComponent(item.id))
        ])) : '<div class="empty">暂无已归档资料</div>'}
      </section>
      <section class="panel">
        <header class="panel-top"><h2>补件记录</h2></header>
        ${issues.length ? `<ul class="doctor-task-list">${issues.map(issue =>
          `<li><div><strong>${adminCell(issue.description)}</strong>
            <small>${doctorIssueStatus[issue.status] ?? "—"} · 补交 ${adminCell(issue.submission_count)} 份</small></div>
            ${button("查看", "doctor-issue:" + encodeURIComponent(issue.id))}</li>`
        ).join("")}</ul>` : '<div class="empty">暂无补件记录</div>'}
      </section>
    </div>
    <div id="doctor-analysis"></div>
    ${review.note ? `<section class="panel pad doctor-note"><h2>复核意见</h2><p>${adminCell(review.note)}</p>
      ${review.evidence?.length ? `<ul>${review.evidence.map(item => `<li>
        ${adminCell(doctorDocumentType[documents.find(doc => doc.id === item.document_id)?.document_type] ?? item.document_id)} · 版本 ${adminCell(item.version)}
        ${escape(evidencePosition(item.locator))}
        ${button("查看依据", "doctor-review-evidence:" + review.evidence.indexOf(item), "text")}</li>`).join("")}</ul>` : ""}</section>` : ""}
  </div>`;
}

async function doctorAll(path) {
  const rows = [];
  for (let offset = 0; ; offset += 100) {
    const page = await adminRequest(path, {}, { offset, limit: 100 });
    rows.push(...page);
    if (page.length < 100) return rows;
  }
}

async function mountDoctorCaseDossier(root, path, availability) {
  try {
    const { available } = await availability;
    if (!root.isConnected || !available) return;
    const evidence = await adminRequest(path + "/agent-reviews/public-evidence");
    if (!root.isConnected) return;
    const { claims, barcode_status: barcodeStatus, document_evidence: documents } = evidence;
    const report = documents.find(item => item.role === "pathology_report");
    const slide = documents.find(item => item.role === "slide_image");
    const slideTitle = slide.source_kind === "slide_tile" ? "切片局部图" : "切片缩略图";
    const conflict = barcodeStatus === "conflict";
    root.innerHTML = `<section class="panel doctor-dossier" aria-labelledby="dossier-title">
      <header class="dossier-header">
        <div><p>NCI GDC · TCGA 公开数据</p><h2 id="dossier-title">${escape(claims.case_code)}</h2></div>
        <span class="dossier-status" data-status="${conflict ? "conflict" : "consistent"}">
          ${conflict ? "登记编号对应段有差异" : "登记编号对应段一致"}
        </span>
      </header>
      <div class="dossier-layout">
        <div class="dossier-graph" data-dossier-graph></div>
        <div class="dossier-records">
          <div class="dossier-review-note">
            <strong>跨院交接待核对</strong>
            <p>公开登记可追溯报告与切片的共同样本。确认两院交接仍需院方交接清单及接收院切片标签。</p>
            ${gdcRecordLink(evidence.registration_source)}
            <button class="btn text" type="button" data-dossier-check>核对院方资料</button>
          </div>
        </div>
        <figure class="dossier-slide">
          <button class="dossier-image-button" type="button" data-dossier-slide aria-label="打开${slideTitle}原件">
            <span role="status">正在加载${slideTitle}…</span>
          </button>
          <figcaption><span>${slideTitle}</span><button class="btn text" type="button" data-dossier-slide>查看原件</button></figcaption>
        </figure>
      </div>
    </section>`;
    root.hidden = false;
    root.querySelector("[data-dossier-check]").addEventListener("click", () => {
      const panel = document.getElementById("doctor-analysis");
      if (!panel) return;
      panel.scrollIntoView({ block: "start" });
      panel.querySelector("button, select")?.focus({ preventScroll: true });
    });
    root.querySelector("[data-dossier-graph]").append(renderPublicRegistrationGraph(evidence, report, slide));
    root.querySelectorAll("[data-dossier-slide]").forEach(control => control.addEventListener("click", () =>
      void showDoctorBlob(slide.document_id, slide.version, { kind: "whole_file" })));
    const imageButton = root.querySelector(".dossier-image-button");
    try {
      const blob = await adminRequest(`${path}/documents/${slide.document_id}/versions/${slide.version}/file`, { binary: true });
      if (!root.isConnected) return;
      const image = new Image();
      image.alt = `${claims.case_code} ${slideTitle}`;
      const url = URL.createObjectURL(blob);
      image.src = url;
      try {
        await image.decode();
        if (root.isConnected) imageButton.replaceChildren(image);
      } finally {
        URL.revokeObjectURL(url);
      }
    } catch {
      if (root.isConnected) imageButton.textContent = "切片预览加载失败，点击重试原件";
    }
  } catch (error) {
    if (!root.isConnected || error.status === 404) return;
    root.innerHTML = `<section class="panel pad"><h2>病例档案</h2><p role="status">${escape(
      adminErrorText(error, "暂时无法读取公开证据。"))}</p>
      <button class="btn" type="button" data-action="doctor-retry">重新读取</button></section>`;
    root.hidden = false;
  }
}

async function loadDoctorPage(scroll = false) {
  const page = state.page;
  const revision = ++doctorRevision;
  doctorLoading = true;
  doctorData = undefined;
  doctorError = "";
  render(scroll, ".admin-results");
  try {
    const path = doctorCasePath();
    const result = page === "doctor-detail"
      ? await Promise.all([adminRequest(path), adminRequest(path + "/review"),
        doctorAll(path + "/documents"), doctorAll(path + "/issues")])
      : await adminRequest("/doctor/workbench", {}, {
        offset: page === "doctor-cases" ? doctorCaseOffset : 0,
        supplement_offset: doctorIssueOffset, limit: doctorPageSize,
        ...(page === "doctor-cases" && doctorStatusFilter ? { review_status: doctorStatusFilter } : {}),
        ...(page === "doctor-cases" && doctorCaseSearch ? { q: doctorCaseSearch } : {}),
      });
    if (revision !== doctorRevision) return;
    if (page === "doctor-detail") {
      const [record, review, documents, issues] = result;
      doctorData = { record, review, documents, issues };
    } else {
      doctorData = result;
    }
  } catch (error) {
    if (revision === doctorRevision) doctorError = adminErrorText(error, "加载失败，请重试。");
  } finally {
    if (revision === doctorRevision && state.role === "doctor" && state.page === page) {
      doctorLoading = false;
      render(false, ".admin-results");
      const panel = document.getElementById("doctor-analysis");
      const path = doctorCasePath();
      const agentReview = document.getElementById("doctor-agent-review");
      if (agentReview) {
        const assistant = app.querySelector('[data-action="doctor-case-assistant"]');
        const availability = adminRequest(path + "/agent-reviews/availability");
        const dossier = document.getElementById("doctor-case-dossier");
        if (dossier) void mountDoctorCaseDossier(dossier, path, availability);
        void availability.then(({available}) => {
          if (assistant?.isConnected) assistant.hidden = !available;
        }).catch(() => {});
        void mountDoctorAgentReview(agentReview, path, doctorData, availability, (source, locator) =>
          showDoctorBlob(source.document_id, source.version, locator));
      }
      if (panel) {
        const loadNames = async documents => {
          const versions = new Map(documents.map(item => [item.id, item.latest_version]));
          const events = await doctorAll(path + "/timeline").catch(() => []);
          return new Map(events.filter(item => item.filename && versions.get(item.document_id) === item.version)
            .map(item => [item.document_id, item.filename]));
        };
        const openSource = openDoctorGraphSource;
        const options = {
          request: adminRequest, list: doctorAll, loadNames, documentLabel: doc => doctorDocumentType[doc.document_type] ?? doc.document_type,
          openSource,
        };
        panel.replaceChildren(
          documentAnalysisPanel(path, {
            ...options, canExtract: false, canCompare: true, canUseNexent: true,
            onSupplement: doctorData.review.status !== "completed" ? showDoctorSupplement : undefined,
            onGraphSupplement: doctorData.review.status !== "completed" ? openDoctorGraphSupplement : undefined,
          }),
          slideQualityPanel(path, options),
        );
      }
    }
  }
}

async function openDoctorCase(id, issueId) {
  doctorCaseId = id;
  state.page = "doctor-detail";
  await loadDoctorPage(true);
  if (issueId && state.role === "doctor" && doctorCaseId === id && state.page === "doctor-detail" && doctorData) {
    void showDoctorIssue(issueId);
  }
}

function doctorDrawer(title, body) {
  dialog(title, body, "", true);
}

function showDoctorSupplement(description = "") {
  doctorDrawer("发起补件", `<form class="modal-form" data-form="doctor-create-issue">
    <label>需要补交的资料<textarea name="description" required maxlength="1000">${escape(description)}</textarea></label>
    <button class="btn primary" type="submit">发起补件</button></form>`);
}

function openDoctorGraphSupplement(control, sources) {
  return saveDoctorAction(doctorCasePath() + "/document-verifications/graph-supplements", control, {
    sources: sources.map(({role, document_id, version}) => ({role, document_id, version})),
  });
}

function showDoctorCaseAssistant() {
  const caseId = doctorCaseId;
  const revision = ++doctorDialogRevision;
  const path = doctorCasePath(caseId);
  const prompts = ["报告证据在哪一页？", "报告和切片怎么关联？", "登记编号有差异吗？"];
  doctorDrawer("病例证据助手", `
    <p class="case-assistant-help">可询问这份公开病例的资料位置、样本关联和登记差异。</p>
    <div class="case-assistant-prompts">${prompts.map(prompt =>
      `<button type="button" class="btn" data-assistant-prompt="${escape(prompt)}">${escape(prompt)}</button>`).join("")}</div>
    <form class="modal-form" id="doctor-assistant-form">
      <label>病例问题<textarea name="question" rows="3" maxlength="600" required></textarea></label>
      <button class="btn primary" type="submit">提问</button>
    </form>
    <p class="case-assistant-help" data-assistant-status role="status"></p>
    <div class="case-assistant-output" aria-live="polite"></div>`);
  const form = modal.querySelector("#doctor-assistant-form");
  const input = form.elements.question;
  const submit = form.querySelector("button");
  const status = modal.querySelector("[data-assistant-status]");
  const output = modal.querySelector(".case-assistant-output");
  const active = () => modal.open && form.isConnected && revision === doctorDialogRevision && caseId === doctorCaseId;
  for (const control of modal.querySelectorAll("[data-assistant-prompt]")) {
    control.addEventListener("click", () => {
      if (submit.disabled) return;
      input.value = control.dataset.assistantPrompt;
      form.requestSubmit();
    });
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const question = input.value.trim();
    if (!question || submit.disabled) return;
    submit.disabled = true;
    status.textContent = "正在查阅病例证据…";
    try {
      const result = await adminRequest(path + "/assistant", { method: "POST", body: {question} });
      if (!active()) return;
      const references = result.evidence.map(item => {
        const label = item.locator.kind === "pdf_page" ? "报告 · " + evidencePosition(item.locator) : "查看切片原件";
        return button(escape(label), "doctor-archive-evidence:" + encodeURIComponent(JSON.stringify(item)));
      });
      output.insertAdjacentHTML("afterbegin", `<section class="case-assistant-answer">
        <strong>${escape(question)}</strong><p>${escape(result.answer)}</p>
        <small>${escape(result.model)}</small>
        <div class="agent-review-files" aria-label="病例原件">${references.join("")}</div>
        <p>${gdcRecordLink(result.registration_source)}</p></section>`);
      if (output.children.length > 8) output.lastElementChild.remove();
      if (input.value.trim() === question) input.value = "";
      status.textContent = "";
    } catch (error) {
      if (!active()) return;
      if (error.status === 404) {
        modal.close();
        void loadDoctorPage();
        return;
      }
      status.textContent = adminErrorText(error, "助手暂时无法回答，请稍后重试。");
    } finally {
      submit.disabled = false;
    }
  });
  input.focus();
}

async function showDoctorDocument(id) {
  const revision = ++doctorDialogRevision;
  const path = doctorCasePath() + "/documents/" + encodeURIComponent(id);
  doctorDrawer("资料版本", '<p role="status">正在加载版本记录…</p>');
  try {
    const versions = await doctorAll(path + "/versions");
    if (!modal.open || revision !== doctorDialogRevision) return;
    doctorDrawer("资料版本", versions.length ? `<ul class="doctor-task-list">${versions.map(item => `<li>
      <div><strong>${adminCell(item.filename)}</strong><small>版本 ${adminCell(item.version)} · ${adminTime(item.created_at)}</small></div>
      ${button("查看原件", `doctor-blob:${encodeURIComponent(id)},${item.version}`)}
    </li>`).join("")}</ul>` : "<p>暂无版本记录。</p>");
  } catch (error) {
    if (modal.open && revision === doctorDialogRevision) doctorDrawer("资料版本", `<p role="alert">${escape(adminErrorText(error, "无法读取版本。"))}</p>`);
  }
}

function doctorFileAction(id, version, filename) {
  return "doctor-download:" + [id, version, filename ?? ""].map(encodeURIComponent).join(",");
}

async function downloadDoctorFile(id, version, filename, control) {
  const revision = doctorDialogRevision;
  const versionPath = doctorCasePath() + "/documents/" + encodeURIComponent(id) + "/versions";
  control.disabled = true;
  try {
    const name = filename || (await doctorAll(versionPath)).find(item => String(item.version) === version)?.filename;
    const blob = await adminRequest(versionPath + "/" + encodeURIComponent(version) + "/file", { binary: true }, { download: true });
    if (revision !== doctorDialogRevision || !modal.open) return;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = name || "资料原件";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    if (revision === doctorDialogRevision) showNotice(adminErrorText(error, "下载失败。"));
  } finally {
    control.disabled = false;
  }
}

function openDoctorGraphSource(source, locator, opener) {
  const dialogContents = opener && modal.open && modal.contains(opener) ? [...modal.childNodes] : null;
  const goBack = opener ? () => {
    if (dialogContents) {
      ++doctorDialogRevision;
      clearDoctorFile();
      modal.replaceChildren(...dialogContents);
    } else {
      modal.close();
    }
    if (opener.isConnected) opener.focus({ preventScroll: true });
  } : undefined;
  void showDoctorBlob(source.document_id, source.version, locator, source.filename, goBack);
}

async function showDoctorBlob(id, version, locator, filename, goBack) {
  clearDoctorFile();
  const revision = ++doctorDialogRevision;
  function show(title, body) {
    doctorDrawer(title, body);
    if (goBack) {
      const back = analysisButton("返回证据图谱", "btn text");
      back.addEventListener("click", goBack, { once: true });
      modal.querySelector(".admin-drawer-body").append(back);
    }
  }
  show("资料原件", '<p role="status">正在加载原件…</p>');
  try {
    const path = doctorCasePath() + "/documents/" + encodeURIComponent(id) + "/versions/" + encodeURIComponent(version);
    if (locator?.kind === "table_row") {
      const query = { start_row: locator.row, limit: 1 };
      if (locator.sheet) query.sheet = locator.sheet;
      const table = await adminRequest(path + "/rows", {}, query);
      if (!modal.open || revision !== doctorDialogRevision) return;
      show("表格原件", `<p>${escape(filename ?? "")} · ${escape(locator.sheet ?? "")} · 第 ${escape(locator.row)} 行</p>
        <pre class="analysis-table-row">${escape(table.rows[0]?.cells.join("  |  ") ?? "此行为空")}</pre>
        ${button("下载完整表格", doctorFileAction(id, version, filename))}`);
      return;
    }
    const blob = await adminRequest(path + "/file", { binary: true });
    if (!modal.open || revision !== doctorDialogRevision) return;
    if (!["application/pdf", "image/png", "image/jpeg"].includes(blob.type)) {
      show("资料原件", `<p>请下载文件后使用切片查看器打开。</p>
        ${button("下载原件", doctorFileAction(id, String(version), filename))}`);
      return;
    }
    doctorFileUrl = URL.createObjectURL(blob);
    let preview = "";
    if (blob.type === "application/pdf") {
      const page = locator?.kind === "pdf_page" ? "#page=" + Number(locator.page) : "";
      preview = `<iframe class="doctor-original" title="病理资料 PDF" src="${doctorFileUrl}${page}"></iframe>`;
    }
    if (["image/png", "image/jpeg"].includes(blob.type)) preview = `<img class="doctor-original" alt="资料原件" src="${doctorFileUrl}">`;
    const reportPage = blob.type === "application/pdf" && locator?.kind === "pdf_page" ? Number(locator.page) : null;
    show(reportPage ? `资料原件 · 第 ${reportPage} 页` : "资料原件",
      `${preview}<div><a class="btn" href="${doctorFileUrl}${reportPage ? "#page=" + reportPage : ""}" target="_blank" rel="noopener noreferrer">打开原件</a>
      ${button("下载原件", doctorFileAction(id, version, filename), "text")}</div>`);
    if (locator?.bbox && blob.type.startsWith("image/")) {
      const original = modal.querySelector("img.doctor-original");
      if (original) markAnalysisImage(original, locator.bbox);
    }
  } catch (error) {
    if (modal.open && revision === doctorDialogRevision) show("资料原件", `<p role="alert">${escape(adminErrorText(error, "无法读取原件。"))}</p>`);
  }
}

async function showDoctorIssue(id) {
  const revision = ++doctorDialogRevision;
  const path = doctorCasePath() + "/issues/" + encodeURIComponent(id);
  doctorDrawer("补件详情", '<p role="status">正在加载补交记录…</p>');
  try {
    const [issue, submissions] = await Promise.all([adminRequest(path), doctorAll(path + "/submissions")]);
    if (!modal.open || revision !== doctorDialogRevision) return;
    const versions = submissions.map(item => `<li><div><strong>${adminCell(item.filename)}</strong><small>版本 ${adminCell(item.version)}</small></div>
      ${button("查看原件", `doctor-blob:${encodeURIComponent(item.document_id)},${item.version}`)}</li>`).join("");
    const close = !issue.graph_context && issue.status === "awaiting_confirmation" && issue.submission_count === submissions.length
      ? `<form class="modal-form" data-form="doctor-close-issue">
        <input type="hidden" name="id" value="${escape(issue.id)}"><input type="hidden" name="count" value="${escape(issue.submission_count)}">
        <label>核对意见（选填）<textarea name="note" maxlength="1000"></textarea></label>
        <button class="btn primary" type="submit">确认已核对 ${escape(issue.submission_count)} 份资料</button></form>` : "";
    doctorDrawer("补件详情", `<div>${doctorTag(doctorIssueStatus, issue.status)}<p>${adminCell(issue.description)}</p></div>
      ${versions ? `<ul class="doctor-task-list">${versions}</ul>` : "<p>暂无补交资料。</p>"}${close}<div data-issue-graph></div>`);
    if (issue.graph_context) mountDoctorGraphRecheck(modal.querySelector("[data-issue-graph]"), path, issue, submissions);
  } catch (error) {
    if (modal.open && revision === doctorDialogRevision) doctorDrawer("补件详情", `<p role="alert">${escape(adminErrorText(error, "无法读取补件。"))}</p>`);
  }
}

function mountDoctorGraphRecheck(root, path, issue, submissions) {
  const openSource = openDoctorGraphSource;
  const confirmed = issue.graph_context.confirmation;
  if (confirmed) {
    root.append(analysisNode("h3", "已确认的跨院交接"), renderCrossHospitalEvidence({
      case_graph: { ...confirmed, cross_hospital_paths: confirmed.paths },
    }, openSource));
    return;
  }
  if (issue.status === "closed" || !submissions.length) return;
  const form = analysisNode("div", null, "analysis-form");
  const grid = analysisNode("div", null, "analysis-grid");
  const run = analysisButton("重核验补交资料", "btn primary");
  const resultPanel = analysisNode("div", null, "analysis-result");
  resultPanel.setAttribute("aria-live", "polite");
  const selections = new Map();
  for (const role of issue.graph_context.requested_roles) {
    const definition = analysisRoles[role];
    const select = analysisNode("select");
    const label = analysisNode("label", null, "analysis-source");
    label.append(analysisNode("strong", definition.label), select);
    select.append(new Option("暂不替换", ""));
    for (const file of submissions.filter(file => definition.extensions.some(ext => file.filename.toLowerCase().endsWith(ext)))) {
      select.append(new Option(`${file.filename} · v${file.version}`, file.version_id));
    }
    if (select.options.length === 1) select.disabled = true;
    if (select.options.length === 2 && role !== "report" && role !== "requisition") select.selectedIndex = 1;
    select.addEventListener("change", () => resultPanel.replaceChildren());
    selections.set(role, select);
    grid.append(label);
  }
  run.addEventListener("click", async () => {
    const sources = [];
    for (const [role, select] of selections) {
      const selected = submissions.find(file => file.version_id === select.value);
      if (selected) sources.push({role, document_id: selected.document_id, version: selected.version});
    }
    if (!sources.length) {
      resultPanel.textContent = "请选择要重核验的补交资料版本。";
      return;
    }
    const controls = [run, ...[...selections.values()].filter(select => !select.disabled)];
    controls.forEach(control => { control.disabled = true; });
    resultPanel.textContent = "正在核对证据…";
    const endpoint = path + "/graph-recheck";
    try {
      const result = await adminRequest(endpoint, { method: "POST", body: { sources } });
      if (!root.isConnected) return;
      resultPanel.replaceChildren(renderCrossHospitalEvidence(result, openSource));
      if (result.incomplete_sources.length) {
        resultPanel.append(analysisNode("p", "提取未完成 · " + result.incomplete_sources.map(role => analysisRoles[role].label).join("、")));
      }
      if (result.status === "confirmed") {
        const confirm = analysisButton("确认交接证据并关闭待办", "btn primary");
        confirm.addEventListener("click", () => void saveDoctorAction(endpoint, confirm, {
          sources, evidence_sha256: result.evidence_sha256,
          confirmation: { submission_count: issue.submission_count },
        }));
        resultPanel.append(confirm);
      }
    } catch (error) {
      if (root.isConnected) resultPanel.textContent = adminErrorText(error, "重核验失败，请重试。");
    } finally {
      controls.forEach(control => { control.disabled = false; });
    }
  });
  const note = analysisNode("p", "选择本待办下的补交版本。确认后，系统会保存本次使用的资料和原件位置。", "analysis-hint");
  form.append(analysisNode("h3", "核对补交资料"), note, grid, run, resultPanel);
  root.append(form);
}

async function saveDoctorAction(path, control, body) {
  if (!control || doctorMutation) return false;
  const id = doctorCaseId;
  const epoch = adminSessionEpoch;
  doctorMutation = true;
  control.disabled = true;
  try {
    await adminRequest(path, { method: "POST", body });
    if (epoch !== adminSessionEpoch || state.page !== "doctor-detail" || doctorCaseId !== id) return;
    if (modal.open) modal.close();
    await loadDoctorPage();
    if (epoch === adminSessionEpoch) showNotice("操作已保存。");
    return true;
  } catch (error) {
    if (epoch !== adminSessionEpoch || state.page !== "doctor-detail" || doctorCaseId !== id) return;
    if (error.status === 409 || error.status === 404) {
      if (modal.open) modal.close();
      await loadDoctorPage();
      const issue = path.match(/\/issues\/([^/]+)\/close$/);
      if (error.status === 409 && issue && doctorData && doctorCaseId === id) {
        await showDoctorIssue(decodeURIComponent(issue[1]));
      }
    }
    showNotice(adminErrorText(error, "操作结果暂未确认，请刷新后核对。"));
  } finally {
    doctorMutation = false;
    control.disabled = false;
  }
}

function handleDoctorAction(action, value, control) {
  const path = doctorCasePath();
  switch (action) {
    case "doctor-retry":
      void loadDoctorPage();
      break;
    case "doctor-filter":
      if (state.page === "doctor-home") doctorCaseSearch = "";
      doctorStatusFilter = value;
      doctorCaseOffset = 0;
      state.page = "doctor-cases";
      void loadDoctorPage(true);
      break;
    case "doctor-clear-search":
      doctorCaseSearch = "";
      doctorCaseOffset = 0;
      void loadDoctorPage();
      break;
    case "doctor-offset": {
      const [kind, offset] = value.split(",");
      if (kind === "case") {
        if (state.page === "doctor-home") {
          doctorStatusFilter = "";
          doctorCaseSearch = "";
          state.page = "doctor-cases";
        }
        doctorCaseOffset = Number(offset);
      } else doctorIssueOffset = Number(offset);
      void loadDoctorPage();
      break;
    }
    case "doctor-case":
      void openDoctorCase(decodeURIComponent(value));
      break;
    case "doctor-task": {
      const [id, issueId] = value.split(",").map(decodeURIComponent);
      void openDoctorCase(id, issueId);
      break;
    }
    case "doctor-start":
      void saveDoctorAction(path + "/review/start", control);
      break;
    case "doctor-open-issue":
      showDoctorSupplement();
      break;
    case "doctor-open-completion":
      showDoctorCompletion();
      break;
    case "doctor-case-assistant":
      showDoctorCaseAssistant();
      break;
    case "doctor-archive-evidence": {
      const item = JSON.parse(decodeURIComponent(value));
      void showDoctorBlob(item.document_id, item.version, item.locator, item.filename);
      break;
    }
    case "doctor-review-evidence": {
      const item = doctorData?.review.evidence?.[Number(value)];
      if (item) void showDoctorBlob(item.document_id, item.version, item.locator);
      break;
    }
    case "doctor-samples":
    case "doctor-timeline":
    case "doctor-handoffs":
    case "doctor-handoff-download":
    case "doctor-handoff-view":
    case "doctor-handoff-create":
    case "doctor-sample-evidence":
      void showDoctorArchive(action, value, control);
      break;
    case "doctor-document":
      void showDoctorDocument(decodeURIComponent(value));
      break;
    case "doctor-issue":
      void showDoctorIssue(decodeURIComponent(value));
      break;
    case "doctor-download": {
      const [id, version, file] = value.split(",").map(decodeURIComponent);
      void downloadDoctorFile(id, version, file, control);
      break;
    }
    case "doctor-blob": {
      const [id, version, file] = value.split(",");
      void showDoctorBlob(decodeURIComponent(id), Number(version), undefined, file && decodeURIComponent(file));
      break;
    }
  }
}

function showDoctorCompletion(agentResult, draft = "") {
  const evidence = [];
  const suggested = [];
  for (const source of agentResult?.document_evidence ?? []) {
    const locators = source.role === "pathology_report"
      ? agentResult.claims.report_pages.map(page => ({kind: "pdf_page", page})) : [{kind: "file"}];
    const name = source.role === "pathology_report" ? "病理报告" : source.source_kind === "slide_tile" ? "切片局部图" : "切片缩略图";
    for (const locator of locators) {
      suggested.push({name, item: {document_id: source.document_id, version: source.version, locator}});
    }
  }
  doctorDrawer("完成复核", `${suggested.length ? `<section class="agent-review-suggested">
      <h3>核验关联的原件</h3><p>选择你已查阅且要引用的证据。</p>
      <div class="agent-review-files">${suggested.map(({name, item}, index) =>
        `<button class="btn" type="button" data-suggested-evidence="${index}">${escape(name)} · ${escape(evidencePosition(item.locator))} · v${item.version}</button>`
      ).join("")}</div><p data-suggested-feedback role="status"></p>
    </section>` : ""}<div id="doctor-evidence-picker"></div><ul id="doctor-evidence-list" class="doctor-task-list"></ul>
    <form class="modal-form" data-form="doctor-complete">
        <label>复核意见<textarea name="note" required maxlength="2000">${escape(draft)}</textarea></label>
        <button class="btn primary" type="submit">保存意见并完成复核</button></form>`);
  const list = modal.querySelector("#doctor-evidence-list");
  const form = modal.querySelector('[data-form="doctor-complete"]');
  form.evidence = evidence;
  function addEvidence(item, name, suggestedButton) {
    if (evidence.length === 10) throw new Error("最多引用 10 处资料。");
    if (evidence.some(existing => existing.document_id === item.document_id && existing.version === item.version
      && existing.locator.kind === item.locator.kind && existing.locator.page === item.locator.page
      && existing.locator.row === item.locator.row && (existing.locator.sheet ?? null) === (item.locator.sheet ?? null))) {
      throw new Error("已添加该位置。");
    }
    evidence.push(item);
    const row = document.createElement("li");
    const description = document.createElement("span");
    description.textContent = name + " · v" + item.version + " · " + evidencePosition(item.locator);
    const remove = analysisButton("移除", "btn text");
    remove.addEventListener("click", () => {
      evidence.splice(evidence.indexOf(item), 1);
      row.remove();
      if (suggestedButton) suggestedButton.disabled = false;
    });
    row.append(description, remove);
    list.append(row);
  }
  const feedback = modal.querySelector("[data-suggested-feedback]");
  for (const control of modal.querySelectorAll("[data-suggested-evidence]")) {
    control.addEventListener("click", () => {
      const { item, name } = suggested[Number(control.dataset.suggestedEvidence)];
      try {
        addEvidence(item, name, control);
        control.disabled = true;
        feedback.textContent = "已添加引用，可在下方移除。";
      } catch (error) {
        feedback.textContent = error.message;
      }
    });
  }
  const path = doctorCasePath();
  if (!doctorData.documents.length) return;
  const picker = evidencePicker({
    documents: doctorData.documents, path, getVersions: doctorAll, getJson: adminRequest,
    label: item => [doctorDocumentType[item.document_type], item.source_hospital, item.sample_number].filter(Boolean).join(" · "),
    apply: addEvidence,
  });
  modal.querySelector("#doctor-evidence-picker").append(picker);
}

function handleDoctorForm(form, submitter) {
  const path = doctorCasePath();
  const values = new FormData(form);
  if (form.dataset.form === "doctor-search") {
    doctorCaseSearch = values.get("q").trim();
    doctorCaseOffset = 0;
    void loadDoctorPage();
    return;
  }
  if (form.dataset.form === "doctor-close-issue") {
    void saveDoctorAction(path + "/issues/" + encodeURIComponent(values.get("id")) + "/close", submitter, {
      submission_count: Number(values.get("count")), note: values.get("note").trim() || null
    });
    return;
  }
  if (form.dataset.form === "doctor-create-issue") {
    const description = values.get("description").trim();
    if (description) void saveDoctorAction(path + "/issues", submitter, { description });
    else showNotice("请填写补件说明。");
    return;
  }
  const note = values.get("note").trim();
  if (form.dataset.form !== "doctor-complete") return;
  if (!note) {
    showNotice("请填写复核意见。");
    return;
  }
  void saveDoctorAction(path + "/review/complete", submitter, { note, evidence: form.evidence });
}

function doctorModalClosed() {
  doctorDialogRevision++;
  clearDoctorFile();
}

async function showDoctorArchive(action, value, control) {
  const path = doctorCasePath();
  const operations = {
    "doctor-samples": ["样本档案", "/samples"],
    "doctor-sample-evidence": ["样本关联资料", "/samples/" + value + "/evidence"],
    "doctor-timeline": ["病例时间线", "/timeline"],
    "doctor-handoffs": ["交接清单", "/handoffs"],
    "doctor-handoff-view": ["交接清单 · 版本 " + Number(value), "/handoffs/" + value],
    "doctor-handoff-create": ["交接清单", "/handoffs"],
    "doctor-handoff-download": ["下载交接清单", "/handoffs/" + value + "/pdf"],
  };
  const [title, endpoint] = operations[action];
  const original = item => button("查看原件", "doctor-blob:" +
    [item.document_id, item.version, item.filename].map(encodeURIComponent).join(","), "text");
  const list = rows => rows.length ? '<ul class="doctor-task-list">' + rows.join("") + '</ul>' : '<p>暂无记录。</p>';
  const evidence = item => button("查看依据", "doctor-archive-evidence:" + encodeURIComponent(JSON.stringify(item)), "text");
  const timelineLabels = {
    case_created: "创建病例", document_uploaded: "归档资料", issue_opened: "发起补件",
    supplement_submitted: "提交补件", issue_closed: "确认补件", review_submitted: "提交复核",
    review_started: "开始复核", review_completed: "完成复核",
  };
  const revision = ++doctorDialogRevision;
  if (action !== "doctor-handoff-download") doctorDrawer(title, '<p role="status">正在读取…</p>');
  try {
    if (action === "doctor-handoff-download") {
      control.disabled = true;
      const blob = await adminRequest(path + endpoint, { binary: true });
      if (!modal.open || revision !== doctorDialogRevision) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "病例交接清单-V" + Number(value) + ".pdf";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      return;
    }
    if (action === "doctor-handoff-create") {
      await adminRequest(path + endpoint, { method: "POST" });
      if (modal.open && revision === doctorDialogRevision) await showDoctorArchive("doctor-handoffs");
      return;
    }
    const result = action === "doctor-handoff-view" ? await adminRequest(path + endpoint) : await doctorAll(path + endpoint);
    if (!modal.open || revision !== doctorDialogRevision) return;
    if (action === "doctor-samples") {
      doctorDrawer(title, list(result.map(item => `<li><div><strong>${adminCell(item.sample_number)}</strong>
        <small>${adminCell(item.source_hospital)} · ${adminCell(item.collection_date)}</small></div>
        ${button("查看关联资料", "doctor-sample-evidence:" + encodeURIComponent(item.id))}</li>`)));
    } else if (action === "doctor-sample-evidence") {
      doctorDrawer(title, list(result.map(item => `<li><div><strong>${adminCell(item.filename)}</strong>
        <small>v${item.version} · ${escape(evidencePosition(item.locator))}</small></div>${evidence(item)}</li>`)));
    } else if (action === "doctor-timeline") {
      doctorDrawer(title, list(result.map(item => `<li><div><strong>${adminCell(timelineLabels[item.event_type] ?? item.event_type)}</strong>
        <small>${adminTime(item.occurred_at)} ${escape(item.filename ?? "")}</small></div>
        ${item.document_id && item.version ? original(item) : ""}</li>`)));
    } else if (action === "doctor-handoff-view") {
      const snapshot = result.snapshot;
      const files = snapshot.documents.map(item => `<li><div><strong>${adminCell(item.file_version.filename)}</strong>
        <small>版本 ${item.file_version.version}</small></div>${original({ document_id: item.id, ...item.file_version })}</li>`);
      const samples = snapshot.samples.map(item => `<li>${adminCell(item.sample_number)} · ${adminCell(item.source_hospital)}</li>`);
      const issues = snapshot.issues.map(item => `<li>${adminCell(item.description)} · ${adminCell(doctorIssueStatus[item.status])}</li>`);
      const references = (snapshot.review.evidence ?? []).map(item => {
        const document = snapshot.documents.find(doc => doc.id === item.document_id);
        const label = doctorDocumentType[document?.document_type] ?? "资料原件";
        return `<li><div><strong>${escape(label)}</strong><small>v${item.version} · ${escape(evidencePosition(item.locator))}</small></div>${evidence(item)}</li>`;
      });
      doctorDrawer(title, `<p>${adminCell(snapshot.case.original_hospital)} · ${adminCell(snapshot.case.visit_date)}</p>
        <p>${adminCell(snapshot.case.review_reason)} · ${adminCell(doctorStatus[snapshot.review.status])}</p>
        <h3>归档资料</h3>${list(files)}<h3>样本</h3>${list(samples)}<h3>补件</h3>${list(issues)}
        ${snapshot.review.note ? '<h3>复核意见</h3><p>' + escape(snapshot.review.note) + '</p>' : ""}
        ${references.length ? '<h3>医生引用的证据</h3>' + list(references) : ""}
        ${button("下载 PDF", "doctor-handoff-download:" + result.version)}`);
    } else {
      doctorDrawer(title, button("生成交接清单", "doctor-handoff-create", "primary") +
        list(result.map(item => `<li><div><strong>版本 ${item.version}</strong><small>${adminTime(item.created_at)}</small></div>
          ${button("查看", "doctor-handoff-view:" + item.version)} ${button("下载 PDF", "doctor-handoff-download:" + item.version, "text")}</li>`)));
    }
  } catch (error) {
    if (modal.open && revision === doctorDialogRevision) showNotice(adminErrorText(error, "病例资料暂时无法读取。"));
    if (modal.open && revision === doctorDialogRevision && action !== "doctor-handoff-download") {
      doctorDrawer(title, `<p role="alert">${escape(adminErrorText(error, "病例资料暂时无法读取。"))}</p>`);
    }
  } finally {
    if (control) control.disabled = false;
  }
}

