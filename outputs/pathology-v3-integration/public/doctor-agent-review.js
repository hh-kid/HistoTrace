"use strict";

const agentReviewStates = { queued: "已排队", running: "正在核验", completed: "核验已完成", failed: "核验失败" };
const agentReviewErrors = {
  worker_lease_expired: "上次核验已超时，可以重新发起。",
  evidence_changed_before_review: "排队期间证据发生变化，请重新发起核验。",
  evidence_changed_during_review: "核验期间证据发生变化，请重新发起核验。",
  public_evidence_unavailable: "公开证据暂不可用，请稍后重试。",
};

function gdcRecordLink(source) {
  let url;
  try {
    url = new URL(source);
  } catch {
    return "";
  }
  if (url.origin !== "https://api.gdc.cancer.gov" || url.username || url.password
      || !/^\/cases\/[0-9a-f-]{36}$/i.test(url.pathname)) return "";
  return `<a class="agent-review-source" href="${escape(url.href)}" target="_blank" rel="noopener noreferrer">查看 GDC 登记 ↗</a>`;
}

function renderReviewRecommendation(result, record, historical) {
  const advice = result.recommendation;
  if (!advice) return "";
  const archived = record.review.status === "completed" || historical;
  const stale = result.document_evidence.some(source =>
    record.documents.find(document => document.id === source.document_id)?.latest_version !== source.version);
  const existing = record.issues.find(issue =>
    issue.status !== "closed" && issue.description === advice.supplement_draft);
  return `<section class="agent-review-recommendation">
    <header><div><h3>复核建议</h3><strong>${escape(advice.title)}</strong></div>
      <span class="agent-review-priority" data-priority="${escape(advice.priority)}">${advice.priority === "high" ? "优先复核" : "常规复核"}</span>
    </header>
    <p>${escape(advice.rationale)}</p>
    <p><strong>建议补交</strong> ${escape(advice.supplement_draft)}</p>
    ${stale ? '<p class="agent-review-validation">病例中有更新的资料版本。请先查阅最新版，再处理这条建议。</p>' : ""}
    ${archived || stale ? "" : existing
      ? button("查看已有补件", "doctor-issue:" + encodeURIComponent(existing.id))
      : '<button class="btn" type="button" data-review-supplement>填写补件草稿</button>'}
    ${historical || stale ? "" : '<button class="btn text" type="button" data-review-handoff>生成交接草稿</button>'}
  </section>`;
}

function agentReviewFinding(result, record, historical) {
  const { review } = record;
  const { claims, document_evidence: evidence, agent_status: agentStatus } = result;
  const report = evidence.find(source => source.role === "pathology_report");
  const slide = evidence.find(source => source.role === "slide_image");
  const conflict = result.reason === "gdc_portion_slide_barcode_conflict";
  return renderReviewRecommendation(result, record, historical) + `<details class="agent-review-finding" open>
    <summary><span>${conflict ? "组织材料与切片编号存在差异" : "组织材料与切片登记编号一致"}</span><span class="agent-review-flag">待人工复核</span></summary>
    <div class="agent-review-finding-body">
      <p>${conflict ? "GDC 将这张切片登记在该组织材料下，两个编号的对应段存在差异。" :
        "GDC 将这张切片登记在该组织材料下，两个编号的对应段一致。"}报告正文与这张切片的直接对应关系仍待确认。</p>
      <dl class="agent-review-compare">
        <div><dt>组织材料登记号</dt><dd>${escape(claims.portion_code)}</dd></div>
        <div><dt>切片登记号</dt><dd>${escape(claims.slide_code)}</dd></div>
      </dl>
      <div class="agent-review-reference">
        <div><span>共享样本</span> <code>${escape(claims.sample_code)}</code></div>
        ${gdcRecordLink(result.registration_source)}
      </div>
      <div class="agent-review-files" aria-label="证据原件">
        ${report ? claims.report_pages.map(page => `<button class="btn" type="button" data-report-page="${Number(page)}">查看报告第 ${Number(page)} 页 <small>v${Number(report.version)}</small></button>`).join("") : ""}
        ${slide ? `<button class="btn" type="button" data-review-slide>${slide.source_kind === "slide_tile" ? "查看切片局部图" : "查看切片缩略图"} <small>v${Number(slide.version)}</small></button>` : ""}
      </div>
      <p class="agent-review-validation">${agentStatus === "evidence_checked"
        ? "AI 输出已与病理报告页码及 GDC 登记核对。"
        : "AI 输出未通过证据校验。上方显示后台单独核实的证据。"}</p>
      ${review.status === "in_review" && review.open_issue_count === 0
        ? '<div class="agent-review-files"><button class="btn primary" type="button" data-review-write>引用证据并填写复核意见</button></div>'
        : review.status === "draft" ? '<p class="agent-review-validation">患者提交复核后，可将原件证据引用到医生意见。</p>'
        : review.status !== "completed" ? '<p class="agent-review-validation">开始复核并处理完待办补件后，可将原件证据引用到医生意见。</p>' : ""}
    </div>
  </details>`;
}

async function mountDoctorAgentReview(root, casePath, record, availability, openEvidence) {
  const endpoint = casePath + "/agent-reviews";
  const historyPageSize = 5;
  let job = null;
  let historicalJob = null;
  let historyRevision = 0;
  let historySelection = 0;
  let historyOffset = 0;
  let timer;
  let busy = false;
  let requestKey;
  let loaded = false;
  let message = "";

  function loseAccess() {
    clearTimeout(timer);
    if (!root.isConnected) return;
    root.replaceChildren();
    root.hidden = true;
    void loadDoctorPage();
  }

  let start, statusRow, finding, history, historyList;

  function renderFinding() {
    const current = historicalJob ?? job;
    const key = current ? current.id + ":" + current.status + ":" + Boolean(historicalJob) : "";
    if (finding.dataset.job === key) return;
    finding.dataset.job = key;
    finding.innerHTML = (historicalJob ? `<div class="agent-review-history-selected">
      <strong>历史核验 · ${adminTime(historicalJob.created_at)}</strong>
      <button class="btn text" type="button" data-review-latest>返回最新核验</button>
      </div>` : "") + (current?.result ? agentReviewFinding(current.result, record, Boolean(historicalJob))
      : historicalJob ? `<p class="agent-review-history-outcome">${escape(agentReviewStates[historicalJob.status])}
        ${escape(agentReviewErrors[historicalJob.error_code] ?? "")}</p>` : "");
  }

  async function loadHistory(offset = 0) {
    const revision = ++historyRevision;
    historyOffset = offset;
    historyList.textContent = "正在读取核验记录…";
    try {
      const rows = await adminRequest(endpoint, {}, { offset, limit: historyPageSize + 1 });
      if (!root.isConnected || revision !== historyRevision) return;
      historyList.innerHTML = rows.length ? `<ul class="doctor-task-list">${rows.slice(0, historyPageSize).map(item => {
        const result = item.result;
        const label = result ? result.reason === "gdc_portion_slide_barcode_conflict" ? "登记编号有差异" : "登记编号一致"
          : agentReviewStates[item.status];
        const validation = result ? result.agent_status === "evidence_checked" ? "AI 输出已校验" : "AI 输出未通过校验" : "";
        return `<li><div><strong>${escape(label)}</strong><small>${adminTime(item.created_at)}${validation ? " · " + validation : ""}</small></div>
          <button class="btn" type="button" data-review-history-id="${escape(item.id)}">查看记录</button></li>`;
      }).join("")}</ul>` : "<p>暂无核验记录。</p>";
      if (offset || rows.length > historyPageSize) {
        historyList.insertAdjacentHTML("beforeend", `<div class="agent-review-history-nav">
          <button class="btn" type="button" data-review-history-offset="${Math.max(0, offset - historyPageSize)}" ${offset ? "" : "disabled"}>上一页</button>
          <button class="btn" type="button" data-review-history-offset="${offset + historyPageSize}" ${rows.length > historyPageSize ? "" : "disabled"}>下一页</button>
        </div>`);
      }
    } catch (error) {
      if (!root.isConnected || revision !== historyRevision) return;
      if (error.status === 404) return loseAccess();
      historyList.innerHTML = '<p>暂时无法读取核验记录。</p><button class="btn" type="button" data-review-history-offset="0">重新读取</button>';
    }
  }

  async function showHistory(id, control) {
    const selection = ++historySelection;
    control.disabled = true;
    try {
      const entry = await adminRequest(endpoint + "/" + encodeURIComponent(id));
      if (!root.isConnected || selection !== historySelection || !history.open) return;
      historicalJob = entry;
      renderFinding();
      finding.querySelector("[data-review-latest]").focus();
      finding.scrollIntoView({block: "nearest"});
    } catch (error) {
      if (!root.isConnected || selection !== historySelection) return;
      if (error.status === 404 && error.detail === "病例不存在") return loseAccess();
      showNotice(adminErrorText(error, "暂时无法打开该次核验记录。"));
    } finally {
      control.disabled = false;
    }
  }

  function render() {
    if (!root.isConnected) return;
    const running = job?.status === "queued" || job?.status === "running";
    root.setAttribute("data-review-state", job?.status ?? "idle");
    start.disabled = busy || running || !loaded;
    start.textContent = busy ? "正在提交…" : running ? "核验进行中" : job?.status === "failed" ? "重新核验"
      : job ? "再次核验" : "发起 AI 核验";
    const stateText = !loaded ? "正在读取核验记录" : job ? agentReviewStates[job.status] : "还未发起核验";
    const note = message || (running ? "可以离开病例页，任务会继续执行。"
      : job?.status === "failed" ? agentReviewErrors[job.error_code] ?? "核验未完成，可以重新发起。"
      : "");
    statusRow.innerHTML = `<span class="agent-review-state">${escape(stateText)}</span>
      ${note ? `<span>${escape(note)}</span>` : ""}
      ${message && !busy ? '<button class="btn text" type="button" data-review-refresh>刷新状态</button>' : ""}
      ${job?.finished_at ? `<time datetime="${escape(job.finished_at)}">${adminTime(job.finished_at)}</time>` : ""}`;
    renderFinding();
  }

  function acceptsResult(value) {
    if (!root.isConnected) return;
    const jobChanged = value?.status !== job?.status || value?.id !== job?.id;
    const updated = jobChanged || message || !loaded;
    job = value;
    loaded = true;
    message = "";
    if (updated) render();
    if (jobChanged && history.open) void loadHistory(historyOffset);
    if (job?.status === "queued" || job?.status === "running") {
      timer = setTimeout(() => void refresh(job.id), 2200);
    }
  }

  async function refresh(id) {
    clearTimeout(timer);
    if (!root.isConnected) return;
    try {
      const result = id ? await adminRequest(endpoint + "/" + encodeURIComponent(id))
        : (await adminRequest(endpoint, {}, { limit: 1 }))[0] ?? null;
      acceptsResult(result);
    } catch (error) {
      if (error.status === 404) return loseAccess();
      message = adminErrorText(error, "暂时无法获取核验状态，任务可能仍在后台执行。");
      render();
    }
  }

  async function submit() {
    if (busy || !loaded || !root.isConnected) return;
    busy = true;
    historySelection++;
    historicalJob = null;
    requestKey ??= crypto.randomUUID();
    render();
    try {
      const result = await adminRequest(endpoint, { method: "POST", idempotencyKey: requestKey });
      requestKey = undefined;
      acceptsResult(result);
    } catch (error) {
      if (error.status === 404) return loseAccess();
      if (error.detail?.code === "agent_review_active") {
        requestKey = undefined;
        await refresh(error.detail.job_id);
      } else {
        message = error.detail?.code === "outside_public_scope" ? "这个病例暂无可核验的公开证据。"
          : adminErrorText(error, "暂未确认任务是否创建，请刷新状态或重试。");
      }
    } finally {
      busy = false;
      render();
    }
  }

  try {
    const { available } = await availability;
    if (!available || !root.isConnected) return;
  } catch (error) {
    if (error.status === 404 && error.detail === "病例不存在") loseAccess();
    return;
  }

  root.className = "panel agent-review-panel";
  root.innerHTML = `<header class="agent-review-header">
    <div><h2 id="doctor-agent-review-title">AI 资料核验</h2><p>核对病理报告与切片登记，定位需要人工确认的差异。</p></div>
    <button class="btn primary" type="button" data-review-start>发起 AI 核验</button>
  </header><div class="agent-review-status" role="status"></div><div class="agent-review-result"></div>
  <details class="agent-review-history"><summary>核验历史</summary><div class="agent-review-history-list"></div></details>`;
  root.setAttribute("role", "region");
  root.setAttribute("aria-labelledby", "doctor-agent-review-title");
  root.hidden = false;
  start = root.querySelector("[data-review-start]");
  statusRow = root.querySelector(".agent-review-status");
  finding = root.querySelector(".agent-review-result");
  history = root.querySelector(".agent-review-history");
  historyList = root.querySelector(".agent-review-history-list");
  history.addEventListener("toggle", () => {
    if (history.open) void loadHistory(historyOffset);
    else historySelection++;
  });
  start.addEventListener("click", () => void submit());
  root.addEventListener("click", event => {
    const control = event.target.closest("button");
    if (!control) return;
    const result = (historicalJob ?? job)?.result;
    if (control.hasAttribute("data-review-refresh")) {
      control.disabled = true;
      void refresh(job?.id);
    } else if (control.hasAttribute("data-report-page")) {
      const report = result?.document_evidence.find(source => source.role === "pathology_report");
      if (report) void openEvidence(report, { kind: "pdf_page", page: Number(control.dataset.reportPage) });
    } else if (control.hasAttribute("data-review-slide")) {
      const slide = result?.document_evidence.find(source => source.role === "slide_image");
      if (slide) void openEvidence(slide);
    } else if (control.hasAttribute("data-review-write") && result) {
      showDoctorCompletion(result);
    } else if (control.hasAttribute("data-review-supplement") && !historicalJob && result?.recommendation) {
      showDoctorSupplement(result.recommendation.supplement_draft);
    } else if (control.hasAttribute("data-review-handoff") && !historicalJob && job?.result) {
      const revision = ++doctorDialogRevision;
      doctorDrawer("AI 交接草稿", '<p role="status">盘古正在整理已核对的资料…</p>');
      void adminRequest(endpoint + "/" + encodeURIComponent(job.id) + "/handoff-draft", {method: "POST"})
        .then(({text}) => {
          if (!root.isConnected || !modal.open || revision !== doctorDialogRevision) return;
          const canEdit = record.review.status === "in_review" && record.review.open_issue_count === 0 && text.length <= 2000;
          doctorDrawer("AI 交接草稿", `<p>由华为盘古整理。请核对编号和来源后再写入正式复核意见。</p>
            <div class="case-assistant-answer"><p>${escape(text)}</p></div>
            ${canEdit ? '<button class="btn primary" type="button" data-handoff-edit>带入复核意见</button>' : ""}`);
          modal.querySelector("[data-handoff-edit]")?.addEventListener("click", () => showDoctorCompletion(result, text));
        }).catch(error => {
          if (!root.isConnected || !modal.open || revision !== doctorDialogRevision) return;
          doctorDrawer("AI 交接草稿", `<p role="alert">${escape(adminErrorText(error, "暂时无法生成交接草稿。"))}</p>`);
        });
    } else if (control.hasAttribute("data-review-history-offset")) {
      historySelection++;
      void loadHistory(Number(control.dataset.reviewHistoryOffset));
    } else if (control.hasAttribute("data-review-history-id")) {
      void showHistory(control.dataset.reviewHistoryId, control);
    } else if (control.hasAttribute("data-review-latest")) {
      historySelection++;
      historicalJob = null;
      renderFinding();
      history.querySelector("summary").focus();
    }
  });
  render();
  await refresh();
}
