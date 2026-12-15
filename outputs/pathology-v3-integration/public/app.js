"use strict";

const app = document.querySelector("#app");
const modal = document.querySelector("#modal");
const notice = document.querySelector("#notice");
const isPreview = app.hasAttribute("data-preview");
const isAdminEntry = app.hasAttribute("data-admin-live");
const isLive = isAdminEntry || app.hasAttribute("data-backend");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const adminAccount = "admin@example.test";
const adminPassword = "Preview123!";
const applicationStorageKey = "pathology-preview-doctor-applications";
const applicationLabels = { pending: "待审核", approved: "已通过", rejected: "已驳回" };
const localAccounts = new Map();
const roles = { patient: "患者", doctor: "病理科", admin: "管理员" };
const caseId = "TCGA-A8-A09E";
const sampleId = caseId + "-01A";
const slideId = sampleId + "-01-TS1";
const gdcCase = "https://portal.gdc.cancer.gov/cases/dfefb76a-ec6b-4cd2-9d45-2e1e4befc7ea";
const reportUrl = "https://api.gdc.cancer.gov/data/9ac45736-4643-47cf-b8d3-30d81c1267ba";
const slideUrl = "https://api.gdc.cancer.gov/data/7681299e-290a-41cb-8f75-d63a0af4e77f";
const standardUrl = "https://hl7.org/fhir/R4/diagnosticreport-definitions.html#DiagnosticReport.specimen";

const navigation = {
  patient: [["home", "home", "我的复核申请"], ["new", "accounts", "新建申请"]],
  doctor: isLive
    ? [["doctor-home", "home", "概览"], ["doctor-cases", "accounts", "授权病例"], ["doctor-tasks", "rules", "补件待办"]]
    : [["case", "home", "病例复核工作台"], ["queue", "accounts", "病例列表"]],
  admin: [
    ["admin-home", "home", "概览"], ["accounts", "accounts", "医生资格审核"],
    ["security", "security", "账号安全事件"], ["case-audit", "audit", "病例访问审计"],
    ...(isLive ? [["ontology", "rules", "交接模板映射"]] : []),
    ...(isPreview ? [["rules", "rules", "知识与核验规则"], ["impact", "audit", "影响范围"]] : [])
  ]
};
const state = {
  role: null, page: null, auth: "login", asset: "slide", draft: null, review: "",
  rulePublished: false, question: "", answer: "", accountEmail: "", statusEmail: "",
  applications: isLive ? [] : readApplications() ?? []
};
let noticeTimer;
let renderedView;
let outgoingPage;
let linkTransition;
let stopHeroParticles;

function readApplications() {
  try {
    const applications = JSON.parse(localStorage.getItem(applicationStorageKey));
    return Array.isArray(applications) ? applications : [];
  } catch {
    return null;
  }
}

function saveApplications() {
  try {
    localStorage.setItem(applicationStorageKey, JSON.stringify(state.applications));
  } catch {
    // The current page still supports the full demo if browser storage is unavailable.
  }
}

function findApplication(email) {
  return state.applications.find(application => application.email === email);
}

function escape(value) {
  return String(value).replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[character]);
}

function button(label, action, variant = "") {
  return `<button type="button" class="btn ${variant}" data-action="${action}">${label}</button>`;
}

function external(label, url) {
  return `<a href="${url}" target="_blank" rel="noopener noreferrer">${label} ↗</a>`;
}

function badge(label, pending = false) {
  return `<span class="pill ${pending ? "pending" : ""}">${label}</span>`;
}

function brand() {
  return '<div class="brand"><span class="portal-mark" aria-hidden="true"></span><span>病理资料接力</span></div>';
}

function heading(title, description, action = "") {
  return `<header class="page-title"><div><h1>${title}</h1><p>${description}</p></div>${action}</header>`;
}

function showNotice(message) {
  clearTimeout(noticeTimer);
  notice.classList.toggle("admin-theme", isLive || state.role === "admin");
  notice.textContent = message;
  notice.hidden = false;
  noticeTimer = setTimeout(() => { notice.hidden = true; }, 4600);
}

function authForm() {
  if (isLive) return state.auth === "login" ? workbenchLoginForm() : liveAccountForm();
  if (state.auth === "register") {
    return `
      <h2>患者注册</h2><p>体验注册和登录时，请使用演示邮箱和密码。</p>
      <form data-form="register">
        <label>邮箱<input name="email" type="email" maxlength="120" autocomplete="email" placeholder="请输入邮箱" required></label>
        <label>邮箱验证码<span class="field-wrap"><input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="输入演示验证码" required>${button("获取验证码", "code", "text")}</span></label>
        <label>设置密码<input name="password" type="password" placeholder="至少 8 个字符" minlength="8" autocomplete="new-password" required></label>
        <button class="btn primary block" type="submit">注册</button>
      </form>
      ${button("返回登录", "auth:login", "text")}`;
  }
  if (state.auth === "apply") return doctorApplicationForm();
  if (state.auth === "status") return doctorApplicationStatus();
  if (state.auth === "reset") {
    return `
      <h2>找回密码</h2><p>填写与账号关联的邮箱。</p>
      <form data-form="reset">
        <label>邮箱<input type="email" placeholder="请输入邮箱" required></label>
        <button class="btn primary block" type="submit">发送重置邮件</button>
      </form>
      ${button("返回登录", "auth:login", "text")}`;
  }
  return `
    <h2>登录</h2>
    <form data-form="login">
      <label>邮箱或工作账号<input name="email" autocomplete="username" value="${escape(state.accountEmail)}" placeholder="输入注册邮箱或医院开通的账号" required></label>
      <label>密码<span class="field-wrap"><input id="login-password" name="password" type="password" autocomplete="current-password" placeholder="输入密码" required>${button("显示", "password", "text")}</span></label>
      <button class="btn primary block" type="submit">登录 <span aria-hidden="true">→</span></button>
    </form>
    <div class="signin-actions">
      <div class="account-links">${button("患者注册", "auth:register", "text")}${button("医生账号申请", "auth:apply", "text")}</div>
      ${button("忘记密码", "auth:reset", "text")}
    </div>
    <div class="demo-help">${button("查看演示账号", "demo-account", "text")} <a href="admin.html" data-motion-link>管理员联调入口</a></div>`;
}

function doctorApplicationForm() {
  return `
    <h2>医生账号申请</h2><p>提交工作信息，管理员审核通过后可设置密码。</p>
    <form data-form="doctor-application">
      <label>姓名<input name="fullName" maxlength="40" autocomplete="name" placeholder="输入姓名" required></label>
      <div class="fields">
        <label>所属医院<input name="hospital" maxlength="100" placeholder="输入医院全称" required></label>
        <label>科室<input name="department" maxlength="60" placeholder="如病理科" required></label>
      </div>
      <label>工作邮箱<input name="email" type="email" maxlength="120" autocomplete="email" placeholder="输入工作邮箱" required></label>
      <label>执业证书编号<input name="licenseNumber" maxlength="80" placeholder="如 DEMO-PATH-001"></label>
      <p class="hint">前端演示可使用 example.test 邮箱和演示信息。</p>
      <button class="btn primary block" type="submit">提交申请</button>
    </form>
    <div class="signin-actions">${button("返回登录", "auth:login", "text")}${button("查询审核进度", "auth:status", "text")}</div>`;
}

function doctorApplicationStatus() {
  const application = findApplication(state.statusEmail);
  return `
    <h2>医生账号申请进度</h2><p>输入申请时填写的工作邮箱，查看处理结果。</p>
    <form data-form="application-status">
      <label>工作邮箱<input name="email" type="email" maxlength="120" autocomplete="email" value="${escape(state.statusEmail)}" placeholder="输入工作邮箱" required></label>
      <button class="btn primary block" type="submit">查询进度</button>
    </form>
    ${application ? `<div class="application-status">
      ${applicationBadge(application.status)}
      <p>${escape(application.hospital)} · ${escape(application.department)}</p>
      ${application.note ? `<p>审核意见　${escape(application.note)}</p>` : ""}
      ${application.status === "approved" && !localAccounts.has(application.email)
        ? `<form data-form="activate-doctor"><label>设置密码<input name="password" type="password" minlength="8" autocomplete="new-password" placeholder="至少 8 个字符" required></label><button class="btn primary block" type="submit">完成开通</button></form>`
        : ""}
    </div>` : ""}
    <div class="signin-actions">${button("返回登录", "auth:login", "text")}${button("医生账号申请", "auth:apply", "text")}</div>`;
}

function mountHeroParticles(canvas) {
  const context = canvas.getContext("2d");
  if (!context) return;

  const hero = canvas.parentElement;
  const guide = hero.querySelector(".hero-dna");
  const pointer = { x: 0, y: 0, active: false };
  let width = 0;
  let height = 0;
  let helix;
  let ambient = [];
  let frame = 0;
  let lastTime;
  let travel = 0;
  let visible = true;

  function makeParticle() {
    return { dx: 0, dy: 0 };
  }

  function buildHelix(bounds, guideBounds) {
    const pitch = Math.min(235, guideBounds.height * 0.55);
    const spacing = pitch / 12;
    const rowCount = 12 * Math.ceil(guideBounds.height / pitch);
    const stepsPerRow = guideBounds.width < 120 ? 2 : 4;
    const detail = Math.min(1, guideBounds.width / 150);

    return {
      top: guideBounds.top - bounds.top,
      center: guideBounds.left - bounds.left + guideBounds.width / 2,
      height: guideBounds.height,
      radius: guideBounds.width * 0.34,
      pitch,
      span: rowCount * spacing,
      spacing,
      detail,
      rungs: Array.from({ length: rowCount }, () => Array.from({ length: 5 }, makeParticle)),
      strands: Array.from({ length: rowCount * stepsPerRow }, () => [makeParticle(), makeParticle()])
    };
  }

  function dot(particle, x, y, radius, color, alpha, push, response) {
    let targetX = 0;
    let targetY = 0;
    if (pointer.active) {
      const dx = x - pointer.x;
      const dy = y - pointer.y;
      const distance = Math.hypot(dx, dy);
      const influence = Math.max(0, 1 - distance / 112);
      const strength = push * influence ** 2;
      targetX = distance > 0.01 ? strength * dx / distance : strength;
      targetY = distance > 0.01 ? strength * dy / distance : 0;
      alpha *= 1 + 0.65 * influence;
    }
    particle.dx += (targetX - particle.dx) * response;
    particle.dy += (targetY - particle.dy) * response;

    context.globalAlpha = Math.min(1, alpha);
    context.fillStyle = color;
    context.beginPath();
    context.arc(x + particle.dx, y + particle.dy, radius, 0, Math.PI * 2);
    context.fill();
  }

  function draw(response) {
    context.clearRect(0, 0, width, height);
    for (const mote of ambient) {
      dot(mote, mote.x, mote.y, mote.radius, "#e0c8ff", mote.alpha, 68, response);
    }

    const { top, center, height: helixHeight, radius, pitch, span, spacing, detail, rungs, strands } = helix;
    const shift = travel % span;
    const yAt = offset => (offset + span - shift) % span;
    const phaseAt = y => (y + shift) / pitch * Math.PI * 2 + 0.8;
    const fade = y => Math.max(0, Math.min(1, y / (helixHeight * 0.2), (helixHeight - y) / (helixHeight * 0.2)));

    rungs.forEach((particles, row) => {
      const y = yAt(row * spacing);
      const amplitude = Math.sin(phaseAt(y)) * radius;
      const opacity = fade(y) * 0.48;
      if (opacity === 0) return;
      particles.forEach((particle, index) => {
        const fraction = (index + 1) / (particles.length + 1);
        const x = center + amplitude * (2 * fraction - 1);
        dot(particle, x, top + y, 1.25 * detail, "#dbb8ff", opacity, 19, response);
      });
    });

    strands.forEach(([first, second], row) => {
      const y = yAt(row / strands.length * span);
      const phase = phaseAt(y);
      const opacity = fade(y);
      if (opacity === 0) return;
      const offset = Math.sin(phase) * radius;
      const depth = (1 + Math.cos(phase)) / 2;
      dot(first, center + offset, top + y, (1.3 + 1.15 * depth) * detail, "#f4e2ff",
        opacity * (0.38 + 0.62 * depth), 25, response);
      dot(second, center - offset, top + y, (2.45 - 1.15 * depth) * detail, "#b290ff",
        opacity * (1 - 0.62 * depth), 25, response);
    });
    context.globalAlpha = 1;
  }

  function tick(time) {
    const elapsed = lastTime === undefined ? 16 : Math.min(time - lastTime, 50);
    travel += elapsed * 0.043;
    lastTime = time;
    draw(1 - Math.exp(-elapsed / 65));
    frame = requestAnimationFrame(tick);
  }

  function syncMotion() {
    if (visible && !document.hidden && !reducedMotion.matches && helix) {
      if (!frame) frame = requestAnimationFrame(tick);
    } else {
      cancelAnimationFrame(frame);
      frame = 0;
      lastTime = undefined;
      pointer.active = false;
      if (helix && reducedMotion.matches) draw(1);
    }
  }

  function resize() {
    const bounds = canvas.getBoundingClientRect();
    const guideBounds = guide.getBoundingClientRect();
    width = bounds.width;
    height = bounds.height;
    helix = undefined;
    if (width && height && guideBounds.width && guideBounds.height) {
      const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * pixelRatio);
      canvas.height = Math.round(height * pixelRatio);
      context.setTransform(canvas.width / width, 0, 0, canvas.height / height, 0, 0);
      helix = buildHelix(bounds, guideBounds);
      const count = Math.min(200, Math.round(width * height / 2550));
      ambient = Array.from({ length: count }, () => ({
        ...makeParticle(),
        x: Math.random() * width,
        y: Math.random() * height,
        alpha: 0.14 + Math.random() * 0.38,
        radius: 0.7 + Math.random() * 1.05
      }));
      draw(1);
    }
    syncMotion();
  }

  function trackPointer(event) {
    if (event.pointerType === "touch" || reducedMotion.matches) return;
    const bounds = canvas.getBoundingClientRect();
    pointer.x = event.clientX - bounds.left;
    pointer.y = event.clientY - bounds.top;
    pointer.active = true;
  }

  function resetPointer() {
    pointer.active = false;
  }

  const resizeObserver = new ResizeObserver(resize);
  const visibilityObserver = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    syncMotion();
  });
  resize();
  resizeObserver.observe(canvas);
  resizeObserver.observe(guide);
  visibilityObserver.observe(canvas);
  hero.addEventListener("pointermove", trackPointer);
  hero.addEventListener("pointerleave", resetPointer);
  hero.addEventListener("pointercancel", resetPointer);
  document.addEventListener("visibilitychange", syncMotion);
  reducedMotion.addEventListener("change", syncMotion);

  return () => {
    cancelAnimationFrame(frame);
    resizeObserver.disconnect();
    visibilityObserver.disconnect();
    hero.removeEventListener("pointermove", trackPointer);
    hero.removeEventListener("pointerleave", resetPointer);
    hero.removeEventListener("pointercancel", resetPointer);
    document.removeEventListener("visibilitychange", syncMotion);
    reducedMotion.removeEventListener("change", syncMotion);
  };
}

function loginScreen() {
  if (isAdminEntry) return adminLoginScreen();
  return `
    <div class="split">
      <section class="hero">
        <canvas class="hero-particles" aria-hidden="true"></canvas>
        ${brand()}
        <div class="hero-inner">
          <div class="hero-copy">
            <h1>跨院病理复核<br>与诊疗资料接力</h1>
            <p>在同一份病例里提交材料、核对切片来源，查看每项判断的原件依据。</p>
            <figure class="hero-visual">
              <img src="slide.webp" alt="公开病理切片，可见两处组织轮廓">
              <figcaption class="hero-meta"><span class="mono">${slideId}</span>${external("NCI GDC 公开切片", gdcCase)}</figcaption>
            </figure>
            <div class="hero-path"><span>病理报告</span>→<span>送检样本</span>→<span>数字切片</span></div>
          </div>
          <div class="hero-dna" aria-hidden="true"></div>
        </div>
        <p class="hero-foot">华为 ICT 大赛创新赛</p>
      </section>
      <section class="signin"><div class="signin-inner">${authForm()}</div></section>
    </div>`;
}

function previewScreen() {
  const descriptions = {
    patient: "查看病例、资料原件和复核进度。",
    doctor: "核对病理报告、样本登记和数字切片。",
    admin: "审核医生资格，查看账号安全事件和病例访问审计。"
  };
  return `
    <section class="content preview-content">
      ${brand()}
      ${heading("工作区预览", "直接打开前端演示，无需账号。", '<a class="btn" href="demo-login.html" data-motion-link>体验账号流程</a>')}
      <div class="preview-grid">
        ${Object.entries(roles).map(([role, label]) => `
          <section class="panel pad preview-card">
            <h2>${label}工作区</h2><p>${descriptions[role]}</p>
            <div>${button("预览" + label + "工作区 →", "role:" + role, "primary")}</div>
          </section>`).join("")}
      </div>
    </section>`;
}

function workbenchActions() {
  if (!isPreview) return button("退出登录", "sign-out", "text");
  return `<label><select id="role-picker" aria-label="切换预览身份">
    ${Object.entries(roles).map(([key, label]) => `<option value="${key}" ${key === state.role ? "selected" : ""}>预览 · ${label}</option>`).join("")}
  </select></label>${button("返回预览页", "sign-out", "text")}`;
}

function shell(body) {
  return portalShell(body, workbenchActions());
}

function patientHome() {
  const draft = state.draft;
  return `
    ${heading("我的复核申请", "准备原就诊医院的病理资料，填写跨院复核申请草稿。")}
    <div class="two-col">
      <section class="panel"><header class="panel-top"><h2>申请记录</h2></header>
        ${draft ? `
          <div class="request-body">
            <div>${badge("草稿 · 未提交")}</div>
            <dl class="draft-details">
              <div><dt>接收医院</dt><dd>${escape(draft.receiver)}</dd></div>
              <div><dt>已选文件</dt><dd>${draft.fileCount} 个</dd></div>
              <div><dt>原就诊医院</dt><dd>${escape(draft.source)}</dd></div>
            </dl>
            <div class="request-actions">${button("继续编辑", "page:new", "primary")}${button("查看材料清单", "materials")}</div>
          </div>` : `
          <div class="request-body request-empty">
            <h3>暂无复核申请</h3>
            <p>先选择接收医院，再按清单准备报告、送检单和切片资料。</p>
            <div class="request-actions">${button("新建申请", "page:new", "primary")}${button("查看材料清单", "materials")}</div>
          </div>`}
      </section>
      <section class="panel"><header class="panel-top"><h2>公开病例示例</h2></header>
      <div class="row"><div><h3 class="mono">${caseId}</h3><p>来自 NCI GDC 的报告与数字切片</p></div>${button("查看来源", "public-case", "text")}</div></section>
    </div>`;
}

function patientNew() {
  const draft = state.draft;
  return `
    ${heading(draft ? "编辑申请草稿" : "新建复核申请", "填写来源与接收医院，再选择复核所需资料。", button("返回申请列表", "page:home"))}
    <section class="panel pad form-content">
      <form data-form="draft">
        <div class="fields">
          <label>原就诊医院<input name="source" value="${escape(draft?.source ?? "")}" required placeholder="输入报告出具医院"></label>
          <label>接收医院<input name="receiver" value="${escape(draft?.receiver ?? "")}" required placeholder="输入拟复核的医院"></label>
        </div>
        <label>申请原因<textarea name="reason" rows="3" placeholder="填写需要复核的问题">${escape(draft?.reason ?? "")}</textarea></label>
        <label>选择资料<input type="file" name="files" accept=".pdf,.xlsx,.xls,.csv,.png,.jpg,.jpeg,.svs" multiple></label>
        ${draft?.fileCount ? `
          <div class="draft-file-note">
            <p>上次选择了 ${draft.fileCount} 个文件。选择新文件会替换该数量。</p>
            <label class="checkline"><input type="checkbox" name="clearFiles">清除上次记录的文件数量</label>
          </div>` : ""}
        <p class="hint">前端预览仅记录文件数量，请勿选择含个人敏感信息的资料。</p>
        <div class="request-actions"><button class="btn primary" type="submit">${draft ? "更新草稿" : "预览申请草稿"}</button>${button("查看材料清单", "materials")}</div>
      </form>
    </section>`;
}

const assets = {
  report: { title: "病理报告", chainLabel: "病理报告", type: "PDF", detail: "GDC 原始文档" },
  sample: { title: "样本登记", chainLabel: "样本 01A", type: "DATA", detail: sampleId },
  slide: { title: "数字切片", chainLabel: "切片 TS1", type: "SVS", detail: "01A-01-TS1" }
};

function assetPreview() {
  const previews = {
    slide: `<img src="slide.webp" alt="数字切片 ${slideId} 的全图缩略预览">
      <div class="preview-caption"><span class="mono">${slideId}</span>${external("原始 SVS", slideUrl)}</div>`,
    report: `<div class="file-preview"><h3>病理报告 PDF</h3><p class="small">GDC 将这份报告登记在样本 <span class="mono">${sampleId}</span> 下。</p><div>${external("打开原始报告", reportUrl)}</div></div>`,
    sample: `<div class="file-preview"><h3>样本登记</h3><p class="mono">${sampleId}</p><p class="small">GDC 病例记录中，该样本下包含切片 <span class="mono">${slideId}</span>。</p><div>${external("查看 GDC 病例登记", gdcCase)}</div></div>`
  };
  return previews[state.asset];
}

function selectAsset(id) {
  if (!Object.hasOwn(assets, id) || id === state.asset) return;
  state.asset = id;
  app.querySelector("#evidence-title").textContent = assets[id].title;
  app.querySelector(".evidence-view").innerHTML = assetPreview();
  for (const control of app.querySelectorAll('[data-action^="asset:"][aria-pressed]')) {
    control.setAttribute("aria-pressed", String(control.dataset.action === `asset:${id}`));
  }
}

function doctorCase() {
  const answer = state.answer || "GDC 将报告关联到样本 01A，该样本下登记了切片 TS1。公开材料可以核对这三项的关系，跨院交接信息仍需由接收科室核实。";
  return `
    ${heading("病例复核工作台", "查看材料、核对出处并记录处理意见。", button("交接记录预览", "handoff"))}
    <dl class="panel summary-bar">
      <div><dt>病例编号</dt><dd><span class="mono">${caseId}</span></dd></div>
      <div><dt>材料来源</dt><dd>NCI GDC · 公开研究资料</dd></div>
      <div><dt>交接记录</dt><dd>${badge("公开资料中未提供", true)}</dd></div>
    </dl>
    <section class="panel material-flow" aria-labelledby="material-flow-title">
      <h2 id="material-flow-title">材料关联</h2>
      <ol class="material-chain" role="list">
        ${Object.entries(assets).map(([id, asset], index) => `
          <li>
            ${index ? '<span class="material-arrow" aria-hidden="true">→</span>' : ""}
            <button class="material-node" type="button" data-action="asset:${id}" aria-controls="evidence-panel" aria-pressed="${id === state.asset}">${asset.chainLabel}</button>
          </li>`).join("")}
      </ol>
    </section>
    <div class="doctor-grid">
      <section class="panel"><header class="panel-top"><h2>资料目录</h2></header>
        <div class="asset-list">${Object.entries(assets).map(([id, asset]) => `
          <button class="asset" type="button" data-action="asset:${id}" aria-controls="evidence-panel" aria-pressed="${id === state.asset}">
            <span class="type-icon">${asset.type}</span><span><strong>${asset.title}</strong><small>${asset.detail}</small></span>
          </button>`).join("")}</div>
      </section>
      <section class="panel evidence-panel" id="evidence-panel" aria-labelledby="evidence-title">
        <header class="panel-top"><h2 id="evidence-title" aria-live="polite">${assets[state.asset].title}</h2><small>原件出处</small></header>
        <div class="evidence-view">${assetPreview()}</div>
      </section>
      <div class="stack">
        <section class="panel review-panel ${state.review ? "" : "needs-review"}">
          <header class="panel-top"><h2>复核待办</h2>${badge(state.review ? "已填写本页意见" : "待人工核对", !state.review)}</header>
          <div class="issue">
            <h3>核对跨院接收记录</h3>
            <p>${state.review ? escape(state.review) : "当前来源可追到报告、样本及切片。需查看医院接收记录才能确认跨院交接。"}</p>
            <div>${state.review ? button("修改核对意见", "review") : button("填写核对意见", "review", "primary")}</div>
          </div>
        </section>
        <section class="panel"><header class="panel-top"><h2>AI 病例助手</h2><small>回答示例</small></header>
          <div class="assistant-body">
            <div class="question">${escape(state.question || "报告和切片是怎么对应的？")}</div>
            <div class="answer">${escape(answer)}</div>
            <div class="chain">${button("报告依据", "asset:report", "text")}${button("样本登记", "asset:sample", "text")}</div>
            <form class="ask" data-form="ask">
              <input name="question" aria-label="输入病例相关问题" placeholder="试问缺什么资料" maxlength="100" required>
              <button class="btn" type="submit">查看</button>
            </form>
          </div>
        </section>
      </div>
    </div>`;
}

function doctorQueue() {
  return `
    ${heading("病例列表", "打开公开病例，体验资料核对流程。")}
    <section class="panel"><header class="panel-top"><h2>可预览病例</h2></header>
      <div class="row"><div><h3 class="mono">${caseId}</h3><p>NCI GDC · 病理报告、样本登记和数字切片</p></div>${button("打开工作台", "page:case", "primary")}</div>
    </section>`;
}

function adminRules() {
  return `
    ${heading("知识与核验规则", "审核关系定义、适用范围和引用出处。")}
    <div class="two-col">
      <section class="panel">
        <header class="panel-top"><h2>规则变更</h2>${badge(state.rulePublished ? "本页已审核" : "待审核示例", !state.rulePublished)}</header>
        <div class="rule-display">
          <h3>报告与样本关联</h3>
          <div class="rule-compare">
            <div><h4>更新前规则</h4><p>按病例编号归集报告与切片。</p></div>
            <div class="rule-change"><h4>${state.rulePublished ? "更新后规则" : "拟更新规则"}</h4><p>先找到报告登记的样本，再<mark>用样本编号核对切片归属</mark>。</p></div>
          </div>
          <p>参考字段 ${external("FHIR R4 · DiagnosticReport.specimen", standardUrl)}</p>
          <div>${button("查看影响", "page:impact")} ${button(state.rulePublished ? "查看审核记录" : "审核规则", "rule", "primary")}</div>
        </div>
      </section>
      <section class="panel">
        <header class="panel-top"><h2>引用与范围</h2></header>
        <div class="rule-display"><h3>病理报告 → 送检样本 → 切片</h3>
          <p>适用于具有公开样本登记的病例。跨院接收仍需接收科室的原始交接记录。</p>
          <p>${external("查看公开病例来源", gdcCase)}</p>
        </div>
      </section>
    </div>`;
}

function adminImpact() {
  return `
    ${heading("影响范围", "预览同一份病例在不同规则下可以追到哪些依据。", button("返回规则", "page:rules"))}
    <section class="panel">
      <header class="panel-top"><h2 class="mono">${caseId}</h2>${badge("公开病例")}</header>
      <div class="rule-display"><div class="rule-compare">
        <div><h3>更新前</h3><p>报告和切片可按病例编号归档。</p></div>
        <div class="rule-change"><h3>更新后</h3><p>可<mark>通过样本 01A</mark>追查报告与切片 TS1 的对应关系。</p></div>
      </div><p>${external("核对 GDC 原始记录", gdcCase)}</p></div>
    </section>`;
}

const pages = {
  home: patientHome, new: patientNew, case: doctorCase, queue: doctorQueue,
  "admin-home": adminWorkbench, accounts: adminAccounts, security: adminEvents, "case-audit": adminEvents,
  ontology: adminOntology,
  rules: adminRules, impact: adminImpact,
  "doctor-home": doctorWorkbench, "doctor-cases": doctorWorkbench, "doctor-tasks": doctorWorkbench,
  "doctor-detail": doctorDetail
};

function fadeOutgoingPage(target) {
  const { left, top, width, height } = target.getBoundingClientRect();
  const fadeHeight = target === app ? Math.max(height, window.innerHeight - top) : height;
  const copy = target.cloneNode(true);
  copy.removeAttribute("id");
  for (const element of copy.querySelectorAll("[id]")) element.removeAttribute("id");

  const particles = copy.querySelector(".hero-particles");
  if (particles) particles.getContext("2d")?.drawImage(target.querySelector(".hero-particles"), 0, 0);

  // Keep the outgoing image above the new page without intercepting its controls.
  const layer = document.createElement("div");
  layer.className = "page-outgoing";
  if (target.closest(".admin-theme")) layer.classList.add("admin-theme");
  layer.inert = true;
  layer.setAttribute("aria-hidden", "true");
  Object.assign(layer.style, {
    left: `${left}px`, top: `${top}px`, width: `${width}px`, height: `${fadeHeight}px`
  });
  layer.append(copy);
  document.body.append(layer);
  outgoingPage = layer;
  const animation = layer.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 240, easing: "ease-in-out" });
  function removeLayer() {
    layer.remove();
    if (outgoingPage === layer) outgoingPage = undefined;
  }
  animation.finished.then(removeLayer, removeLayer);
}

function render(scroll = false, focusSelector) {
  const view = state.role ? `${state.role}:${state.page}` : (isPreview ? "preview" : `auth:${state.auth}`);
  const sameAuthLayout = view.startsWith("auth:") && renderedView?.startsWith("auth:");
  const sameWorkspace = state.role && renderedView?.startsWith(`${state.role}:`);
  const firstRender = renderedView === undefined;
  const leavingLiveRole = isLive && !state.role && /^(admin|doctor):/.test(renderedView);
  const animate = view !== renderedView && !leavingLiveRole
    && !reducedMotion.matches && !document.hidden && app.animate;

  if (animate && !firstRender) {
    outgoingPage?.remove();
    const target = sameAuthLayout ? app.querySelector(".signin")
      : sameWorkspace ? app.querySelector(".work") : app;
    fadeOutgoingPage(target);
  }

  if (sameAuthLayout) {
    app.querySelector(".signin-inner").innerHTML = authForm();
  } else {
    stopHeroParticles?.();
    app.innerHTML = state.role ? shell(pages[state.page]()) : (isPreview ? previewScreen() : loginScreen());
    const canvas = app.querySelector(".hero-particles");
    stopHeroParticles = canvas ? mountHeroParticles(canvas) : undefined;
  }
  renderedView = view;
  if (typeof syncDoctorAssistant === "function") syncDoctorAssistant(isLive && state.role === "doctor");
  if (scroll) {
    notice.hidden = true;
    window.scrollTo(0, 0);
  }
  if (focusSelector) app.querySelector(focusSelector)?.focus({ preventScroll: true });
  if (animate && firstRender) {
    app.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 220, easing: "ease-out" });
  }
}

function enter(role) {
  if (isPreview && role === "patient") {
    window.location.assign("patient-demo/index.html");
    return;
  }
  state.role = role;
  state.page = navigation[role][0][0];
  if (role === "admin") {
    if (!isLive) state.applications = readApplications() ?? state.applications;
    Object.assign(adminQueries.applications, { status: "pending", offset: 0 });
    Object.assign(adminQueries.workbench, { offset: 0, security_offset: 0 });
    Object.assign(adminQueries.security, { offset: 0, filters: {} });
    Object.assign(adminQueries.audit, { offset: 0, filters: {} });
    loadAdminPage(true);
  } else if (isLive && role === "doctor") {
    loadDoctorPage(true);
  } else {
    adminRequestNumber++;
    render(true);
  }
}

function dialog(title, content, actions = button("关闭", "close"), drawer = false) {
  modal.classList.toggle("admin-theme", isLive || state.role === "admin");
  modal.classList.toggle("admin-review-drawer", drawer);
  const label = `<h2 id="modal-title">${title}</h2>`;
  modal.innerHTML = drawer
    ? `<header class="admin-drawer-header">${label}<button class="btn" type="button" data-action="close" aria-label="关闭详情">×</button></header>
       <div class="admin-drawer-body">${content}</div>`
    : `${label}${content}<div class="dialog-actions">${actions}</div>`;
  if (!modal.open) modal.showModal();
}

const dialogs = {
  "demo-account"() {
    dialog("管理员演示账号", `<p>可以用这个账号登录，审核当前浏览器中的医生申请。</p><dl class="audit-details"><div><dt>账号</dt><dd class="mono">${adminAccount}</dd></div><div><dt>密码</dt><dd class="mono">${adminPassword}</dd></div></dl>`);
  },
  materials() {
    dialog("复核材料清单", "<p>病理报告、送检单和切片交接表用于核对材料来源。若有切片标签照片或数字切片，可一并选择。以接收医院的实际要求为准。</p>");
  },
  "public-case"() {
    dialog("公开病例示例", `<p class="mono">${caseId}</p><p>此病例的病理报告和数字切片公开收录于 NCI GDC。</p><p>${external("查看原始登记", gdcCase)}</p>`, button("关闭", "close") + (isPreview ? button("预览医生工作台", "role:doctor", "primary") : ""));
  },
  review() {
    dialog("填写核对意见", `<form class="modal-form" data-form="review"><label>核对意见<textarea name="review" rows="4" maxlength="300" required>${escape(state.review)}</textarea></label><button class="btn primary" type="submit">应用到本页预览</button></form>`);
  },
  handoff() {
    dialog("交接记录预览", `<p>已登记材料为病理报告、样本登记与数字切片。</p><p>核对意见 · ${state.review ? escape(state.review) : "待填写"}</p><p>${external("查看 GDC 材料出处", gdcCase)}</p>`);
  },
  rule() {
    if (state.rulePublished) {
      dialog("审核记录", "<p>本页预览已标记为通过。审核意见为按样本登记核对报告和切片。</p>");
      return;
    }
    dialog("审核规则", "<p>确认后，当前页面将显示「已审核」，可以继续查看规则对病例关联的影响。</p>", button("取消", "close") + button("通过并查看影响", "publish", "primary"));
  }
};

document.addEventListener("click", event => {
  const link = event.target.closest("[data-motion-link]");
  if (link && !reducedMotion.matches && app.animate && event.button === 0
      && !event.defaultPrevented && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
    event.preventDefault();
    if (!linkTransition) {
      linkTransition = app.animate([{ opacity: 1 }, { opacity: 0 }], {
        duration: 140, easing: "ease-in", fill: "forwards"
      });
      linkTransition.finished.then(() => window.location.assign(link.href), () => {});
    }
    return;
  }

  const control = event.target.closest("[data-action]");
  if (!control) return;
  const [action, value] = control.dataset.action.split(":");
  if (action.startsWith("admin-")) {
    if (state.role === "admin") handleAdminAction(action, value);
    return;
  }
  if (action.startsWith("doctor-")) {
    if (isLive && state.role === "doctor") handleDoctorAction(action, value, control);
    return;
  }
  switch (action) {
    case "role":
      if (!isPreview) break;
      if (modal.open) modal.close();
      enter(value);
      break;
    case "page":
      if (!navigation[state.role]?.some(([key]) => key === value)) break;
      state.page = value;
      if (state.role === "admin" && ["admin-home", "accounts", "security", "case-audit", "ontology"].includes(value)) {
        loadAdminPage(true);
      } else if (isLive && state.role === "doctor") {
        loadDoctorPage(true);
      } else {
        adminRequestNumber++;
        render(true);
      }
      break;
    case "auth":
      state.auth = value;
      render(true, "form input");
      break;
    case "refresh-doctor-application":
      if (state.auth === "doctor" && doctorApplicant) void loadDoctorApplication(doctorApplicant);
      break;
    case "sign-out":
      if (isLive) {
        signOutWorkbench();
        break;
      }
      adminRequestNumber++;
      state.role = null;
      state.accountEmail = "";
      state.auth = "login";
      render(true);
      break;
    case "password": {
      const field = document.querySelector("#login-password");
      field.type = field.type === "password" ? "text" : "password";
      control.textContent = field.type === "password" ? "显示" : "隐藏";
      break;
    }
    case "code":
      showNotice("本次演示验证码为 123456。");
      break;
    case "asset":
      selectAsset(value);
      break;
    case "close":
      modal.close();
      break;
    case "publish":
      if (!isPreview || state.role !== "admin") break;
      state.rulePublished = true;
      state.page = "impact";
      modal.close();
      render(true);
      break;
    default:
      dialogs[action]?.();
  }
});

document.addEventListener("change", event => {
  if (event.target.id === "role-picker") enter(event.target.value);
});

modal.addEventListener("close", () => {
  if (!modal.open) doctorModalClosed();
});

window.addEventListener("pageshow", event => {
  linkTransition?.cancel();
  linkTransition = undefined;
  if (isLive && ["login", "doctor"].includes(state.auth) && event.persisted) restoreWorkbenchSession();
});

reducedMotion.addEventListener("change", () => {
  if (reducedMotion.matches) outgoingPage?.remove();
});

window.addEventListener("storage", event => {
  if (isLive || event.key !== applicationStorageKey) return;
  state.applications = readApplications() ?? state.applications;
  if (modal.open) return;
  if (state.role === "admin" && ["admin-home", "accounts"].includes(state.page)) loadAdminPage();
  if (!state.role && state.auth === "status") render();
});

function updateAuth(view, message, email = "") {
  state.auth = view;
  state.accountEmail = email;
  render(true);
  if (message) showNotice(message);
}

function handleAccountForm(form) {
  const data = new FormData(form);
  const email = String(data.get("email") ?? state.statusEmail).trim().toLowerCase();
  const password = data.get("password");
  const application = findApplication(email);
  const account = localAccounts.get(email);

  switch (form.dataset.form) {
    case "login":
      if (email === adminAccount && password === adminPassword) {
        enter("admin");
      } else if (account?.password === password) {
        enter(account.role);
      } else {
        showNotice("账号或密码有误。");
      }
      break;
    case "register":
      if (email === adminAccount || account || application) {
        showNotice("该邮箱已被使用。");
      } else if (data.get("code").trim() !== "123456") {
        showNotice("演示验证码有误。点击「获取验证码」查看。");
      } else {
        localAccounts.set(email, { password, role: "patient" });
        updateAuth("login", "注册成功，请登录。", email);
      }
      break;
    case "doctor-application": {
      const fullName = data.get("fullName").trim();
      const hospital = data.get("hospital").trim();
      const department = data.get("department").trim();
      if (!fullName || !hospital || !department) {
        showNotice("请填写姓名、医院和科室。");
        return;
      }
      if (email === adminAccount || account || (application && application.status !== "rejected")) {
        showNotice("该邮箱已有账号或申请记录，可查询审核进度。");
        return;
      }
      state.applications = state.applications.filter(item => item.email !== email);
      state.applications.unshift({
        id: window.crypto?.randomUUID?.() ?? email, email, fullName, hospital, department,
        licenseNumber: data.get("licenseNumber")?.trim() || null, createdAt: new Date().toISOString(),
        status: "pending", note: ""
      });
      saveApplications();
      state.statusEmail = email;
      updateAuth("status", "已提交审核申请。");
      break;
    }
    case "application-status":
      state.statusEmail = email;
      updateAuth("status", application ? "" : "未找到该邮箱的申请记录。");
      break;
    case "activate-doctor":
      if (application?.status === "approved" && !account) {
        localAccounts.set(email, { password, role: "doctor" });
        updateAuth("login", "账号已开通，请使用工作邮箱登录。", email);
      }
      break;
  }
}

document.addEventListener("submit", event => {
  const form = event.target;
  if (!form.dataset.form) return;
  event.preventDefault();
  if (form.dataset.form.startsWith("doctor-")) {
    if (isLive && state.auth === "doctor" && form.dataset.form === "doctor-qualification") {
      void submitDoctorApplication(form);
    } else if (isLive && state.role === "doctor") handleDoctorForm(form, event.submitter);
    return;
  }
  switch (form.dataset.form) {
    case "login":
    case "register":
    case "doctor-application":
    case "application-status":
    case "activate-doctor":
      handleAccountForm(form);
      break;
    case "live-account":
      if (isLive && !state.role) void submitLiveAccount(form, event.submitter);
      break;
    case "workbench-login":
      if (isLive && !state.role) loginWorkbench(form);
      break;
    case "admin-review":
      if (state.role === "admin") adminReview(form, event.submitter?.value);
      break;
    case "admin-events":
      if (state.role === "admin") submitAdminFilters(form);
      break;
    case "admin-ontology":
      if (state.role === "admin") void publishAdminOntology(form, event.submitter);
      break;
    case "reset":
      showNotice("当前仅展示页面，密码重置需接入账号服务。");
      break;
    case "draft": {
      const fileCount = form.elements.files.files.length;
      const previousCount = form.elements.clearFiles?.checked ? 0 : state.draft?.fileCount ?? 0;
      state.draft = {
        source: form.elements.source.value.trim(),
        receiver: form.elements.receiver.value.trim(),
        reason: form.elements.reason.value.trim(),
        fileCount: fileCount || previousCount
      };
      state.page = "home";
      render(true);
      break;
    }
    case "review":
      state.review = form.elements.review.value.trim();
      modal.close();
      render(false, '.review-panel [data-action="review"]');
      break;
    case "ask":
      state.question = form.elements.question.value.trim();
      state.answer = /交接|补|缺|医院/.test(state.question)
        ? "可以查到报告、样本和数字切片的登记关系。该公开资料未提供跨院接收记录，需查接收医院的交接表或登记单。"
        : "请从「报告依据」和「样本登记」查看来源。报告与切片通过 GDC 样本 01A 对应。";
      render();
      break;
  }
});

if (isLive) {
  state.auth = accountView();
  const flow = readAccountFlow(state.auth);
  state.accountEmail = flow?.email ?? "";
  render();
  if (flow?.message) showNotice(flow.message);
  if (["login", "doctor"].includes(state.auth)) void restoreWorkbenchSession();
} else {
  render();
}
