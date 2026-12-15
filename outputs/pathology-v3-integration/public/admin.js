"use strict";

const adminPageSize = 20;
const adminSummarySize = 10;
const adminStatuses = ["pending", "approved", "rejected"];
const securityEventLabels = {
  login_succeeded: "登录成功", login_failed: "登录失败", login_throttled: "登录限流",
  refresh_reuse: "刷新凭证重复使用", password_reset: "重置密码", password_changed: "修改密码",
  logout: "退出登录", logout_session: "退出指定会话", logout_all: "退出全部会话"
};
const auditEventLabels = {
  document_preview_requested: "请求预览", document_download_requested: "请求下载",
  document_text_read: "读取文档文字", document_rows_read: "读取表格行",
  doctor_access_granted: "授予医生访问权限", doctor_access_revoked: "撤回医生访问权限"
};
const adminQueries = {
  applications: { offset: 0, status: "pending" },
  workbench: { offset: 0, security_offset: 0 },
  security: { offset: 0, filters: {} },
  audit: { offset: 0, filters: {} }
};
const adminEventPages = {
  security: { title: "账号安全事件", path: "/admin/security-events", labels: securityEventLabels,
    fields: [["account_id", "账号 ID"]] },
  "case-audit": { title: "病例访问审计", path: "/admin/case-audit-events", labels: auditEventLabels,
    fields: [["case_id", "病例 ID"], ["actor_id", "操作账号 ID"]] }
};
const adminDate = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "medium" });
let adminSession = null;
let adminSessionEpoch = 0;
let adminRefresh = null;
let adminRequestNumber = 0;
let adminData = null;
let adminError = "";
let adminLoading = false;
let adminRestoring = false;
let adminReviewBusy = false;

const demoReviewExamples = [
  { id: "8a41d8b9-2b55-44e1-8f0a-d97dc7b13ba0", full_name: "李明（示例）", hospital: "演示中心医院",
    department: "病理科", license_number: "DEMO-PATH-001", status: "pending", created_at: new Date().toISOString() },
  { id: "8a41d8b9-2b55-44e1-8f0a-d97dc7b13ba1", full_name: "陈青（示例）", hospital: "演示教学医院",
    department: "病理科", license_number: "DEMO-PATH-002", status: "approved", created_at: new Date().toISOString() }
];
const demoLogTime = Date.now();
const demoAccountId = "90f30e92-d8e9-4028-bb3b-8931c7d87d73";
const demoCaseUuid = "0f845850-4229-4b39-80f6-47cebca78990";
const demoSecurityEvents = [
  { event_type: "login_throttled", action: "登录限流", account_id: demoAccountId, limit_scope: "account" },
  { event_type: "login_failed", action: "拒绝登录", account_id: null },
  { event_type: "login_succeeded", action: "创建会话", account_id: demoAccountId }
].map((event, index) => ({
  ...event, id: `security-demo-${index}`, occurred_at: new Date(demoLogTime - (index + 1) * 300000).toISOString()
}));
const demoCaseEvents = [
  { event_type: "document_preview_requested", actor_role: "doctor", document_id: "DEMO-DOC-001", version: 2 },
  { event_type: "doctor_access_granted", actor_role: "patient", doctor_id: demoAccountId }
].map((event, index) => ({
  ...event, id: `audit-demo-${index}`, case_id: demoCaseUuid, actor_id: demoAccountId,
  occurred_at: new Date(demoLogTime - (index + 1) * 700000).toISOString()
}));

function portalBrand(label) {
  return `<div class="admin-brand"><span class="portal-mark" aria-hidden="true"></span>
    <span>病理资料接力</span><span class="admin-brand-section">${label}</span></div>`;
}

function portalShell(body, actions) {
  const role = state.role;
  const demoRules = role === "admin" && isPreview;
  const current = state.page === "doctor-detail" ? "doctor-cases" : state.page;
  const links = navigation[role].map(([page, icon, label]) => `
    <button class="admin-nav-item" type="button" data-action="page:${page}" ${current === page ? 'aria-current="page"' : ""}>
      <span class="admin-nav-icon admin-nav-${icon}" aria-hidden="true"></span>${page === "new" && state.draft ? "编辑申请草稿" : label}
    </button>`);
  const identity = isLive ? escape(state.accountEmail) : "离线演示";
  return `<div class="admin-portal admin-theme">
    <header class="admin-header">
      ${portalBrand(role === "admin" ? "管理员门户" : role === "doctor" ? "医生门户" : "患者门户")}
      <div class="admin-identity"><small>${identity}</small><div class="top-actions">${actions}</div></div>
    </header>
    <div class="admin-shell">
      <nav class="admin-nav" aria-label="${roles[role]}工作台导航">
        ${(demoRules ? links.slice(0, 4) : links).join("")}
        ${demoRules ? `<div class="admin-demo-nav"><small>规则演示</small>${links.slice(4).join("")}</div>` : ""}
      </nav>
      <section class="work admin-content">${body}</section>
    </div>
  </div>`;
}

function adminLoginScreen() {
  return `<div class="admin-portal admin-theme">
    <header class="admin-header">${portalBrand("管理员门户")}</header>
    <section class="admin-login">
      <div class="admin-login-intro">
        <h1>管理员工作台</h1>
        <p>审核医生资格，查看账号安全事件与病例访问审计。</p>
      </div>
      <section class="signin"><div class="signin-inner">${workbenchLoginForm()}</div></section>
    </section>
  </div>`;
}

function adminTime(value) {
  const time = value && new Date(value);
  return time && Number.isFinite(time.getTime()) ? adminDate.format(time) : "—";
}

function adminCell(value) {
  return escape(value ?? "—");
}

function applicationBadge(status) {
  const style = status === "pending" ? "pending" : status === "rejected" ? "rejected" : "";
  return `<span class="pill ${style}">${escape(applicationLabels[status] ?? "未知状态")}</span>`;
}

function adminTable(headers, rows) {
  return `<div class="admin-table-scroll" role="region" aria-label="数据列表" tabindex="0"><table class="admin-table">
    <thead><tr>${headers.map(header => `<th scope="col">${header}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(cells => `<tr>${cells.map(cell => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody>
  </table></div>`;
}

function adminPagination(key, offset, size, hasNext) {
  if (!offset && !hasNext) return "";
  return `<nav class="admin-pagination" aria-label="列表分页">
    <button class="btn" type="button" data-action="admin-offset:${key},${Math.max(0, offset - size)}" ${offset ? "" : "disabled"}>上一页</button>
    <span>第 ${Math.floor(offset / size) + 1} 页</span>
    <button class="btn" type="button" data-action="admin-offset:${key},${offset + size}" ${hasNext ? "" : "disabled"}>下一页</button>
  </nav>`;
}

function adminResults(data, emptyTitle) {
  if (adminLoading) return '<div class="empty" role="status">正在加载…</div>';
  if (adminError) {
    return `<div class="empty"><p role="alert">${escape(adminError)}</p>${button("重新加载", "admin-retry")}</div>`;
  }
  return data || `<div class="empty"><h3>${emptyTitle}</h3></div>`;
}

const ontologyFields = {
  origin_org: "来源机构", origin_accession: "原病理号", origin_block: "原蜡块号",
  receiving_org: "接收机构", receiving_accession: "接收病理号",
  receiving_slide: "接收切片号", transfer_ref: "交接单号",
};
const ontologyEndpoint = "/admin/case-ontology/releases";

function adminOntology() {
  const data = adminData;
  const body = data ? `<section class="panel pad">
    <h2>审核模板表头</h2><p>当前版本 <strong>${escape(data.active_version)}</strong></p>
    <form class="modal-form" data-form="admin-ontology">
      <label>新表头<input name="header" required maxlength="80"></label>
      <label>映射字段<select name="field" required>${Object.entries(ontologyFields)
        .map(([value, label]) => `<option value="${value}">${label}</option>`).join("")}</select></label>
      <label>模板或规范来源<input name="reference" required maxlength="500" placeholder="填写模板名称、版本与表头位置"></label>
      <label>发布说明<input name="summary" required maxlength="500"></label>
      <button class="btn primary" type="submit">审核并发布</button>
      <p data-ontology-feedback role="status"></p>
    </form></section>
    <section class="panel pad"><h2>版本记录</h2>${data.releases.length ? data.releases.map(release => `
      <details class="analysis-nexent"><summary>${escape(release.mapping_version)} · ${escape(release.summary)}</summary>
      <p>${escape(adminTime(release.published_at))}</p>
      <ul>${Object.entries(release.aliases).map(([header, item]) =>
        `<li><strong>${escape(header)} → ${escape(ontologyFields[item.field])}</strong>
        <p>${escape(item.reference)}${item.standard ? ` · ${escape(item.standard.element)}` : ""}</p></li>`).join("")}</ul>
      </details>`).join("") : "<p>当前使用内置版本。</p>"}</section>` : "";
  return `${heading("交接模板映射", "审核新表头与系统字段的对应关系。发布后，医生可在原件上重跑核验。")}
    <div class="admin-results" tabindex="-1">${adminResults(body, "暂无映射版本")}</div>`;
}

async function publishAdminOntology(form, submitter) {
  if (!adminData?.active_version || !submitter) return;
  const values = new FormData(form);
  const feedback = form.querySelector("[data-ontology-feedback]");
  const epoch = adminSessionEpoch;
  submitter.disabled = true;
  try {
    const release = await adminRequest(ontologyEndpoint, {method: "POST", body: {
      base_version: adminData.active_version, summary: values.get("summary"),
      aliases: [{header: values.get("header"), field: values.get("field"), reference: values.get("reference")}],
    }});
    if (epoch === adminSessionEpoch && state.page === "ontology") {
      await loadAdminPage();
      if (epoch === adminSessionEpoch) showNotice("已发布 " + release.mapping_version);
    }
  } catch (error) {
    if (form.isConnected) feedback.textContent = adminErrorText(error, "发布失败，请重新加载版本后再试。");
  } finally {
    submitter.disabled = false;
  }
}

function adminWorkbench() {
  const data = adminData;
  const { offset, security_offset } = adminQueries.workbench;
  const applications = data?.applications ?? [];
  const events = data?.security_events ?? [];
  const counts = Object.entries(data?.security_event_counts ?? {}).filter(([, count]) => count > 0);
  const body = data ? `
    <section class="panel admin-summary" aria-label="工作台统计">
      <div class="admin-stat admin-priority">
        <h2>待审核申请</h2>
        <strong>${adminCell(data.pending_application_count)}</strong>
        ${button("进入审核列表", "page:accounts", "primary")}
      </div>
      <div class="admin-stat">
        <h2>近 24 小时安全事件</h2>
        <strong>${adminCell(data.security_event_count)}</strong>
        <p>${adminTime(data.security_window_start)} 至 ${adminTime(data.security_window_end)}</p>
        ${button("查看安全事件", "page:security", "text")}
      </div>
    </section>
    <div class="admin-overview">
      <section class="panel">
        <header class="panel-top"><h2>待审申请列表</h2></header>
        ${applications.length ? adminTable(["申请人", "医院 / 科室", "提交时间"], applications.map(row => [
          `<strong>${adminCell(row.full_name)}</strong>`, `${adminCell(row.hospital)} · ${adminCell(row.department)}`, adminTime(row.created_at)
        ])) : '<div class="empty">暂无待审申请</div>'}
        ${adminPagination("workbench", offset, adminSummarySize, offset + applications.length < data.pending_application_count)}
      </section>
      <section class="panel">
        <header class="panel-top"><h2>近期安全事件</h2></header>
        ${counts.length ? `<ul class="admin-event-counts">${counts.map(([type, count]) =>
          `<li>${adminCell(securityEventLabels[type] ?? type)} <strong>${adminCell(count)}</strong></li>`).join("")}</ul>` : ""}
        ${events.length ? adminTable(["事件", "发生时间"], events.map(row => [
          adminCell(securityEventLabels[row.event_type] ?? row.event_type), adminTime(row.occurred_at)
        ])) : '<div class="empty">近 24 小时暂无安全事件</div>'}
        ${adminPagination("security_offset", security_offset, adminSummarySize, security_offset + events.length < data.security_event_count)}
      </section>
    </div>` : "";
  return `${heading("管理员工作台", "查看待审申请与最近的账号安全事件。")}
    <div class="admin-results" tabindex="-1">${adminResults(body, "暂无数据")}</div>`;
}

function adminAccounts() {
  const { status, offset } = adminQueries.applications;
  const rows = adminData?.rows ?? [];
  return `${heading("医生资格审核", "核对申请人的执业信息，审核医生资格。")}
    <section class="panel">
      <div class="audit-filters" role="group" aria-label="按审核状态筛选">
        ${adminStatuses.map(key => `<button class="btn" type="button" data-action="admin-status:${key}" aria-pressed="${key === status}">
          ${applicationLabels[key]}</button>`).join("")}
      </div>
      <div class="admin-results" tabindex="-1">
        ${adminResults(rows.length ? adminTable(["申请人", "医院 / 科室", "提交时间", "状态", "操作"], rows.map(row => [
          `<strong>${adminCell(row.full_name)}</strong>`, `${adminCell(row.hospital)} · ${adminCell(row.department)}`,
          adminTime(row.created_at), applicationBadge(row.status),
          button(row.status === "pending" ? "查看并审核" : "查看结果", "admin-review:" + encodeURIComponent(row.id))
        ])) : "", "当前状态下暂无申请")}
        ${adminPagination("applications", offset, adminPageSize, adminData?.hasNext)}
      </div>
    </section>`;
}

function adminEvents() {
  const page = adminEventPages[state.page];
  const security = state.page === "security";
  const { filters, offset } = adminQueries[security ? "security" : "audit"];
  const headers = security ? ["发生时间", "事件", "系统动作", "账号 / 会话", "来源"] :
    ["发生时间", "事件", "病例 ID", "操作账号", "相关对象"];
  const rows = (adminData?.rows ?? []).map(row => [
    adminTime(row.occurred_at), adminCell(page.labels[row.event_type] ?? row.event_type),
    ...(security ? [adminCell(row.action),
      `<span class="mono">${adminCell(row.account_id)}</span><small>会话 ${adminCell(row.session_id)}</small>`,
      `${adminCell(row.source_ip)}${row.limit_scope ? `<small>限流范围 ${row.limit_scope === "account" ? "账号" : "来源"}</small>` : ""}`
    ] : [`<span class="mono">${adminCell(row.case_id)}</span>`,
      `<span class="mono">${adminCell(row.actor_id)}</span><small>${adminCell(roles[row.actor_role] ?? row.actor_role)}</small>`,
      row.document_id ? `资料 <span class="mono">${adminCell(row.document_id)}</span>${row.version != null ? `<small>版本 ${adminCell(row.version)}</small>` : ""}`
        : row.doctor_id ? `医生 <span class="mono">${adminCell(row.doctor_id)}</span>` : "—"])
  ]);
  return `${heading(page.title, security ? "按账号、事件类型或时间查询安全记录。" : "查看病理资料访问请求与医生授权变更。")}
    <section class="panel">
      <form class="admin-filters" data-form="admin-events">
        <fieldset ${adminLoading ? "disabled" : ""}>
        ${page.fields.map(([key, label]) => `<label>${label}<input name="${key}" value="${adminCell(filters[key] ?? "")}"
          placeholder="输入 UUID" pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"></label>`).join("")}
        <label>事件类型<select name="event_type"><option value="">全部事件</option>
          ${Object.entries(page.labels).map(([key, label]) => `<option value="${key}" ${key === filters.event_type ? "selected" : ""}>${label}</option>`).join("")}
        </select></label>
        ${[["start_at", "开始时间"], ["end_at", "结束时间"]].map(([key, label]) =>
          `<label>${label}<input type="datetime-local" name="${key}" value="${adminCell(filters[key] ?? "")}"></label>`).join("")}
        <div class="request-actions"><button class="btn primary" type="submit">查询</button>${button("重置", "admin-reset")}</div>
        </fieldset>
        <p class="admin-filter-error" role="alert" hidden></p>
      </form>
      <div class="admin-results" tabindex="-1">
        ${adminResults(rows.length ? adminTable(headers, rows) : "", "暂无符合条件的记录")}
        ${adminPagination(security ? "security" : "audit", offset, adminPageSize, adminData?.hasNext)}
      </div>
    </section>`;
}

function demoAdminApplications() {
  return [
    ...state.applications.map(row => ({
      id: row.id ?? row.email, full_name: row.fullName, hospital: row.hospital, department: row.department,
      license_number: row.licenseNumber, created_at: row.createdAt, status: row.status,
      reviewed_at: row.reviewedAt, review_note: row.note
    })),
    ...(isPreview ? demoReviewExamples : [])
  ];
}

function adminEventQuery() {
  return adminQueries[state.page === "security" ? "security" : "audit"];
}

function adminSearchFilters(filters) {
  const search = {};
  for (const [key, value] of Object.entries(filters)) {
    if (value) search[key] = key.endsWith("_at") ? new Date(value).toISOString() : value;
  }
  return search;
}

function readAdminPage(page) {
  if (page === "ontology") return adminRequest(ontologyEndpoint);
  if (page === "admin-home") {
    const { offset, security_offset } = adminQueries.workbench;
    if (isLive) return adminRequest("/admin/workbench", {}, { offset, security_offset, limit: adminSummarySize });
    const rows = demoAdminApplications().filter(row => row.status === "pending");
    return {
      pending_application_count: rows.length, applications: rows.slice(offset, offset + adminSummarySize),
      security_window_start: new Date(demoLogTime - 86400000).toISOString(),
      security_window_end: new Date(demoLogTime).toISOString(),
      security_event_count: demoSecurityEvents.length,
      security_event_counts: Object.fromEntries(demoSecurityEvents.map(event => [event.event_type, 1])),
      security_events: demoSecurityEvents.slice(security_offset, security_offset + adminSummarySize)
    };
  }
  if (page === "accounts") {
    const { status, offset } = adminQueries.applications;
    if (isLive) return adminRequest("/admin/doctor-applications", {}, { status, offset, limit: adminPageSize + 1 });
    return demoAdminApplications().filter(row => row.status === status).slice(offset, offset + adminPageSize + 1);
  }
  const { offset, filters } = adminEventQuery();
  const query = adminSearchFilters(filters);
  if (isLive) return adminRequest(adminEventPages[page].path, {}, { ...query, offset, limit: adminPageSize + 1 });
  const events = page === "security" ? demoSecurityEvents : demoCaseEvents;
  return events.filter(event => Object.entries(query).every(([key, value]) => {
    if (key === "start_at") return event.occurred_at >= value;
    if (key === "end_at") return event.occurred_at <= value;
    return event[key] === value;
  })).slice(offset, offset + adminPageSize + 1);
}

async function loadAdminPage(scroll = false) {
  const page = state.page;
  const request = ++adminRequestNumber;
  adminLoading = isLive;
  adminError = "";
  adminData = null;

  function accept(result) {
    adminData = ["admin-home", "ontology"].includes(page) ? result :
      { rows: result.slice(0, adminPageSize), hasNext: result.length > adminPageSize };
  }

  if (!isLive) {
    accept(readAdminPage(page));
    render(scroll, ".admin-results");
    return;
  }

  render(scroll, ".admin-results");
  try {
    const result = await readAdminPage(page);
    if (request === adminRequestNumber) accept(result);
  } catch (error) {
    if (request === adminRequestNumber) adminError = adminErrorText(error, "无法加载数据，请检查后端连接。");
  } finally {
    if (request === adminRequestNumber && state.role === "admin" && state.page === page) {
      adminLoading = false;
      render(false, ".admin-results");
    }
  }
}

function adminOpenReview(id) {
  const row = adminData?.rows?.find(application => application.id === id);
  if (!row || adminReviewBusy) return;
  const fields = [
    ["申请人", row.full_name], ["所属医院", row.hospital], ["科室", row.department],
    ["执业证书编号", row.license_number], ["账号 ID", row.account_id], ["提交时间", adminTime(row.created_at)]
  ];
  if (row.status !== "pending") fields.push(
    ["审核时间", adminTime(row.reviewed_at)], ["审核人 ID", row.reviewed_by], ["审核意见", row.review_note]);
  const details = `<dl class="audit-details">${fields.map(([label, value]) =>
    `<div><dt>${label}</dt><dd>${adminCell(value)}</dd></div>`).join("")}</dl>`;
  if (row.status !== "pending") {
    dialog("资格审核结果", `${applicationBadge(row.status)}${details}`, "", true);
    return;
  }
  dialog("审核医生资格", `${details}
    <form class="modal-form" data-form="admin-review">
      <input type="hidden" name="id" value="${escape(row.id)}">
      <label>审核意见<textarea name="note" rows="3" maxlength="500" placeholder="驳回申请时填写原因"></textarea></label>
      <p role="alert" data-review-error hidden></p>
      <div class="audit-actions">
        <button class="btn" type="submit" name="decision" value="rejected">驳回申请</button>
        <button class="btn primary" type="submit" name="decision" value="approved">通过申请</button>
      </div>
    </form>`, "", true);
}

async function adminReview(form, decision) {
  if (adminReviewBusy || !["approved", "rejected"].includes(decision)) return;
  const id = form.elements.id.value;
  const epoch = adminSessionEpoch;
  const note = form.elements.note.value.trim();
  const feedback = form.querySelector("[data-review-error]");
  if (decision === "rejected" && !note) {
    feedback.textContent = "请填写驳回原因。";
    feedback.hidden = false;
    form.elements.note.focus();
    return;
  }
  feedback.hidden = true;
  adminReviewBusy = true;
  const buttons = form.querySelectorAll("button[type=submit]");
  buttons.forEach(control => { control.disabled = true; });
  try {
    if (isLive) {
      await adminRequest(`/admin/doctor-applications/${encodeURIComponent(id)}/review`, {
        method: "POST", body: { decision, note: note || null }
      });
    } else {
      const local = state.applications.find(row => (row.id ?? row.email) === id);
      const demo = demoReviewExamples.find(row => row.id === id);
      if (local?.status === "pending") {
        local.status = decision;
        local.note = note;
        local.reviewedAt = new Date().toISOString();
        saveApplications();
      } else if (isPreview && demo?.status === "pending") {
        Object.assign(demo, { status: decision, review_note: note, reviewed_at: new Date().toISOString() });
      } else {
        throw Object.assign(new Error("该申请已被处理。"), { status: 409 });
      }
    }
    if (epoch !== adminSessionEpoch || state.role !== "admin" || state.page !== "accounts") return;
    if (modal.open && modal.contains(form)) modal.close();
    adminQueries.applications.offset = 0;
    await loadAdminPage();
    if (epoch === adminSessionEpoch && state.role === "admin") showNotice(decision === "approved"
      ? isLive ? "审核已通过。申请人可用原账号重新登录。" : "演示申请已通过。"
      : "申请已驳回。");
  } catch (error) {
    if (epoch !== adminSessionEpoch || state.role !== "admin" || state.page !== "accounts") return;
    if ([404, 409].includes(error.status)) {
      if (modal.open && modal.contains(form)) modal.close();
      adminQueries.applications.offset = 0;
      await loadAdminPage();
      if (epoch === adminSessionEpoch && state.role === "admin") showNotice(error.status === 409 ? "该申请状态已变化，列表已刷新。" : "未找到该申请，列表已刷新。");
    } else {
      feedback.textContent = adminErrorText(error, "提交结果暂未确认。请刷新列表核对申请状态。");
      feedback.hidden = false;
    }
  } finally {
    adminReviewBusy = false;
    buttons.forEach(control => { control.disabled = false; });
  }
}

function handleAdminAction(action, value) {
  switch (action) {
    case "admin-status":
      adminQueries.applications.status = value;
      adminQueries.applications.offset = 0;
      loadAdminPage();
      break;
    case "admin-offset": {
      const [key, offset] = value.split(",");
      if (key === "security_offset") adminQueries.workbench.security_offset = Number(offset);
      else adminQueries[key].offset = Number(offset);
      loadAdminPage();
      break;
    }
    case "admin-retry":
      loadAdminPage();
      break;
    case "admin-reset": {
      const query = adminEventQuery();
      query.filters = {};
      query.offset = 0;
      loadAdminPage();
      break;
    }
    case "admin-review":
      adminOpenReview(decodeURIComponent(value));
      break;
  }
}

function submitAdminFilters(form) {
  const filters = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
  if (filters.start_at && filters.end_at && new Date(filters.start_at) > new Date(filters.end_at)) {
    const feedback = form.querySelector(".admin-filter-error");
    feedback.textContent = "结束时间须晚于或等于开始时间。";
    feedback.hidden = false;
    form.elements.end_at.focus();
    return;
  }
  Object.assign(adminEventQuery(), { filters, offset: 0 });
  loadAdminPage();
}

function workbenchLoginForm() {
  const doctor = state.auth === "doctor";
  const title = doctor ? "医生资格申请" : "登录";
  const description = doctor ? "使用已验证的邮箱登录，填写执业信息或查看审核进度。" : "使用项目账号打开对应工作台。";
  return `<h2>${title}</h2><p>${description}</p>
    <form data-form="workbench-login">
      <label>邮箱<input type="email" name="email" autocomplete="username" value="${escape(state.accountEmail)}" required></label>
      <label>密码<input type="password" name="password" autocomplete="current-password" maxlength="128" required></label>
      <p class="admin-filter-error" role="alert" hidden></p>
      <button class="btn primary block" type="submit" ${adminRestoring ? "disabled" : ""}>${adminRestoring ? "验证会话中…" : "登录"}</button>
    </form>
    <div class="signin-actions">
      ${doctor ? accountLink("register-doctor", "创建账号") : isAdminEntry ? accountLink("login", "统一登录") : accountLink("register", "注册患者账号")}
      ${doctor ? accountLink("login", "返回统一登录") : isAdminEntry ? "" : accountLink("doctor", "医生资格申请")}
      ${accountLink("reset", "找回密码")}
    </div>`;
}

async function adminFetch(path, {
  method = "GET", body, accessToken, keepalive = false, binary = false, idempotencyKey
} = {}, query = {}) {
  const params = new URLSearchParams(query);
  const url = `/api/v1${path}${params.size ? "?" + params : ""}`;
  const headers = { Accept: "application/json" };
  const multipart = body instanceof FormData;
  if (body !== undefined && !multipart) headers["Content-Type"] = "application/json";
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  const response = await fetch(url, {
    method, headers, keepalive, cache: "no-store", body: multipart ? body : JSON.stringify(body)
  });
  if (response.status === 204) return null;
  if (response.ok && binary) return response.blob();
  const json = await response.json().catch(() => null);
  if (!response.ok) throw Object.assign(new Error("请求失败"), { status: response.status, detail: json?.detail });
  if (json === null) throw new Error("后端返回了无效响应。");
  return json;
}

function adminErrorText(error, fallback) {
  if (error.status === 403) return "当前账号无权执行此操作。";
  if (error.status === 401) return "登录凭证已失效，请重新登录。";
  if (error.status === 429) return "操作过于频繁，请稍后再试。";
  if (typeof error.detail === "string" && error.detail) return error.detail;
  if (Array.isArray(error.detail)) return error.detail.map(item => item.msg).filter(Boolean).join("，") || fallback;
  return fallback;
}

function storeAdminSession(session) {
  adminSession = session;
  saveWorkbenchSession(session);
}

function clearAdminSession() {
  adminSessionEpoch++;
  storeAdminSession(null);
  adminRequestNumber++;
  adminRestoring = false;
  adminData = null;
  resetDoctorWorkspace();
  if (modal.open) modal.close();
  modal.replaceChildren();
  outgoingPage?.remove();
  state.role = null;
  state.page = null;
  state.auth = accountView();
  doctorApplicant = null;
  doctorApplication = null;
  doctorApplicationError = "";
  render(true);
}

function refreshAdminSession(session) {
  if (adminRefresh?.session !== session) {
    const operation = { session, promise: null };
    operation.promise = adminFetch("/auth/refresh", {
      method: "POST", body: { refresh_token: session.refresh_token }
    }).then(tokens => {
      if (adminSession === session) {
        if (tokens.token_type !== "bearer") throw new Error("联调入口需要 Bearer 会话。");
        storeAdminSession(tokens);
      }
    }).catch(error => {
      if (adminSession === session) {
        clearAdminSession();
        showNotice("会话续期失败，请重新登录。");
      }
      throw error;
    }).finally(() => {
      if (adminRefresh === operation) adminRefresh = null;
    });
    adminRefresh = operation;
  }
  return adminRefresh.promise;
}

async function adminRequest(path, options, query, retry = true) {
  const epoch = adminSessionEpoch;
  let session = adminSession;
  if (!session) throw Object.assign(new Error("未登录"), { status: 401 });
  if (retry && Date.parse(session.expires_at) <= Date.now()) {
    await refreshAdminSession(session);
    if (epoch !== adminSessionEpoch) throw new Error("会话已结束。");
    session = adminSession;
  }
  try {
    return await adminFetch(path, { ...options, accessToken: session.access_token }, query);
  } catch (error) {
    if (error.status !== 401 || epoch !== adminSessionEpoch) throw error;
    if (!retry) {
      if (adminSession === session) {
        clearAdminSession();
        showNotice("登录已失效，请重新登录。");
      }
      throw error;
    }
    if (adminSession === session) await refreshAdminSession(session);
    if (epoch !== adminSessionEpoch) throw error;
    return adminRequest(path, options, query, false);
  }
}

async function loginWorkbench(form) {
  const submit = form.querySelector("button[type=submit]");
  if (submit.disabled) return;
  const feedback = form.querySelector("[role=alert]");
  const email = form.elements.email.value.trim();
  state.accountEmail = email;
  submit.disabled = true;
  feedback.hidden = true;
  try {
    const { account, ...tokens } = await adminFetch("/auth/login", {
      method: "POST", body: { email, password: form.elements.password.value }
    });
    if (!Object.hasOwn(roles, account.role) || tokens.token_type !== "bearer") {
      if (tokens.token_type === "bearer") {
        await adminFetch("/auth/logout", { method: "POST", accessToken: tokens.access_token }).catch(() => {});
      }
      feedback.textContent = "此入口需要项目支持的账号角色和 Bearer 会话。";
      feedback.hidden = false;
      return;
    }
    state.accountEmail = account.email;
    adminSessionEpoch++;
    storeAdminSession(tokens);
    form.reset();
    openWorkbenchAccount(account);
  } catch (error) {
    if (form.isConnected && error.status === 403 && error.detail === "请先验证邮箱") {
      goToAccountView(state.auth === "doctor" ? "verify-doctor" : "verify", "请验证邮箱后再登录。", email);
      return;
    }
    feedback.textContent = error.status === 401
      ? "邮箱或密码错误。" : adminErrorText(error, "登录失败，请确认 /api 已代理到后端。");
    feedback.hidden = false;
  } finally {
    submit.disabled = false;
  }
}

function openWorkbenchAccount(account) {
  if (state.auth === "doctor") {
    if (account.role === "patient") void loadDoctorApplication(account);
    else window.location.replace("index.html");
  } else if (account.role === "patient") {
    window.location.replace("patient/index.html");
  } else if (isAdminEntry && account.role !== "admin") {
    window.location.replace("index.html");
  } else {
    enter(account.role);
  }
}

async function restoreWorkbenchSession() {
  const session = readWorkbenchSession();
  if (!session) {
    if (adminSession) clearAdminSession();
    return;
  }
  storeAdminSession(session);
  adminRestoring = true;
  render();
  try {
    const account = await adminRequest("/auth/me");
    if (!Object.hasOwn(roles, account.role)) {
      clearAdminSession();
      showNotice("该账号角色无法打开工作台。");
      return;
    }
    state.accountEmail = account.email;
    adminRestoring = false;
    openWorkbenchAccount(account);
  } catch {
    if (adminSession) {
      clearAdminSession();
      showNotice("登录会话已失效，请重新登录。");
    }
  }
}

async function signOutWorkbench() {
  const session = adminSession;
  clearAdminSession();
  if (!session) return;
  try {
    await adminFetch("/auth/logout", { method: "POST", accessToken: session.access_token, keepalive: true });
  } catch {
    if (!adminSession) showNotice("已退出本页。后端会话撤销未获确认。");
  }
}
