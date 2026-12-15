"use strict";

const get = (id) => document.getElementById(id);
const types = {
  pathology_report: "病理报告", slide_image: "切片图像", imaging_report: "影像报告",
  lab_result: "检验结果", discharge_summary: "出院记录", other: "其他资料",
};
const provenanceLabels = {
  internal_generated: "内部流程测试资料",
  gdc_public_original: "GDC 公开原始资料",
  gdc_public_preview: "GDC 公开切片预览",
  user_uploaded_unclassified: "来源待核验",
};
const formats = {
  pdf: "application/pdf", jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png",
  csv: "text/csv", xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
};
const maxBytes = 32 * 1024 * 1024;
const steps = Array.from(document.querySelectorAll(".upload-steps li"));
let session;
let refreshRequest;
let activeCase;
let documents = [];
let documentNames = new Map();
let files = [];
let stage = 1;
let busy = false;
let uploadIssue;
let versionTarget;
let archiveRevision = 0;
let previewRevision = 0;
let previewUrl;
let inlineSelection;
let inlineRevision = 0;
let inlineUrl;
let imageZoom = 100;

async function request(path, { method = "GET", data, token, binary = false } = {}) {
  const headers = new Headers();
  if (token) headers.set("Authorization", "Bearer " + token);
  const form = data instanceof FormData;
  if (data && !form) headers.set("Content-Type", "application/json");
  let response;
  try {
    response = await fetch("/api/v1" + path, {
      method, headers, body: data && (form ? data : JSON.stringify(data)), cache: "no-store",
    });
  } catch {
    const error = new Error("连接中断，请确认服务正在运行。");
    error.connectionLost = true;
    throw error;
  }
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const message = typeof detail === "string" ? detail : "请求未成功（" + response.status + "）";
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  if (response.status === 204) return null;
  return binary ? response.blob() : response.json();
}

async function api(path, options) {
  const current = session;
  if (!current) throw new Error("请先登录患者账号。");
  const token = current.access_token;
  try {
    return await request(path, { ...options, token });
  } catch (error) {
    if (error.status !== 401 || current !== session) throw error;
    if (current.access_token === token) {
      refreshRequest ??= request("/auth/refresh", {
        method: "POST", data: { refresh_token: current.refresh_token },
      }).then((tokens) => {
        if (tokens.token_type !== "bearer") throw new Error("请使用 Bearer 会话。");
        if (current === session) {
          Object.assign(current, tokens);
          saveWorkbenchSession(current);
        }
      }).finally(() => { refreshRequest = undefined; });
      try {
        await refreshRequest;
      } catch {
        if (current === session) signOut("会话已失效，请重新登录。");
        throw new Error("会话已失效，请重新登录。");
      }
    }
    if (current !== session) throw new Error("会话已结束。");
    return request(path, { ...options, token: current.access_token });
  }
}

async function allPages(path) {
  const records = [];
  for (let offset = 0; ; offset += 100) {
    const page = await api(path + "?limit=100&offset=" + offset);
    records.push(...page);
    if (page.length < 100) return records;
  }
}

function message(id, text = "", error = false) {
  const element = get(id);
  element.textContent = text;
  element.dataset.error = String(error);
  element.hidden = !text;
}

function signOut(text = "") {
  session = undefined;
  saveWorkbenchSession(null);
  activeCase = undefined;
  documents = [];
  documentNames.clear();
  files = [];
  stage = 1;
  busy = false;
  archiveRevision++;
  clearInlinePreview();
  get("file-rows").replaceChildren();
  get("archive-rows").replaceChildren();
  resetWorkbench();
  if (get("upload-dialog").open) get("upload-dialog").close();
  if (get("case-dialog").open) get("case-dialog").close();
  if (get("preview-dialog").open) get("preview-dialog").close();
  clearPreview();
  get("back-login").hidden = false;
  get("identity").textContent = "";
  get("identity").hidden = true;
  get("logout").hidden = true;
  get("workbench").hidden = true;
  get("login-screen").hidden = false;
  get("case-form").reset();
  get("login-form").reset();
  message("login-error", text);
}

function extension(name) {
  return name.slice(name.lastIndexOf(".") + 1).toLowerCase();
}

function readableSize(size) {
  if (size < 1024) return size + " B";
  if (size < 1024 * 1024) return (size / 1024).toFixed(1) + " KiB";
  return (size / (1024 * 1024)).toFixed(1) + " MiB";
}

function inferredType(name) {
  if (/切片|slide/i.test(name)) return "slide_image";
  if (/影像/.test(name)) return "imaging_report";
  if (/出院/.test(name)) return "discharge_summary";
  if (/检验|\.(csv|xlsx)$/i.test(name)) return "lab_result";
  if (/病理|pathology/i.test(name)) return "pathology_report";
  return "other";
}

function resetQueue() {
  files = [];
  stage = 1;
  get("file-rows").replaceChildren();
  message("upload-message");
}

function selectCase(record) {
  clearInlinePreview();
  activeCase = record;
  uploadIssue = undefined;
  versionTarget = undefined;
  documents = [];
  resetQueue();
  renderFlow();
  void loadArchive();
}

async function loadArchive() {
  const revision = ++archiveRevision;
  const caseId = activeCase?.id;
  renderArchive();
  if (!caseId) return;
  message("archive-message", "正在读取已归档资料…");
  try {
    const result = await allPages("/cases/" + caseId + "/documents");
    if (revision !== archiveRevision) return;
    documents = result;
    renderArchive();
    if (result.some((item) => !documentNames.has(item.id))) {
      const path = "/cases/" + caseId + "/timeline";
      const events = await allPages(path);
      if (revision !== archiveRevision) return;
      const versions = new Map(result.map((item) => [item.id, item.latest_version]));
      for (const event of events) {
        if (event.filename && versions.get(event.document_id) === event.version) {
          documentNames.set(event.document_id, event.filename);
        }
      }
      renderArchive();
    }
  } catch (error) {
    if (revision === archiveRevision) message("archive-message", error.message);
  }
}

function renderArchive() {
  get("archive-panel").hidden = !activeCase;
  get("archive-total").textContent = documents.length + " 份";
  renderNextAction();
  message("archive-message", activeCase && !documents.length ? "这个病例还没有归档资料。" : "");
  const rows = documents.map((item) => {
    const row = document.createElement("article");
    row.className = "archived-file";
    const details = document.createElement("div");
    details.className = "file-description";
    const name = document.createElement("strong");
    name.textContent = documentNames.get(item.id) ?? types[item.document_type];
    const meta = document.createElement("small");
    meta.textContent = [types[item.document_type], item.source_hospital, item.examination_date, "版本 " + item.latest_version]
      .filter(Boolean).join(" · ");
    const provenance = node("span", provenanceLabels[item.source_provenance] ?? "来源待核验", "source-provenance");
    provenance.dataset.source = item.source_provenance ?? "user_uploaded_unclassified";
    provenance.setAttribute("title", item.extraction_provenance === "internal_fixture_fields_not_ocr"
      ? "资料字段来自内部验收设置，并非 OCR 识别结果。"
      : item.source_provenance === "internal_generated"
        ? "内部构造资料，仅用于系统流程测试。"
        : item.source_provenance?.startsWith("gdc_public_")
          ? "公开数据来源本身不代表真实医院间的交接关系。"
          : "系统未对上传机构或资料真实性作独立认证。");
    details.append(name, meta, provenance);
    const control = actionButton("", () => void pickArchiveFile(item, true), "archive-choice");
    control.setAttribute("aria-controls", "inline-viewer");
    control.dataset.document = item.id;
    const mark = node("span", item.document_type === "slide_image" ? "切片" : "资料", "file-mark");
    mark.setAttribute("aria-hidden", "true");
    const arrow = node("span", "›", "archive-arrow");
    arrow.setAttribute("aria-hidden", "true");
    control.append(mark, details, arrow);
    row.append(control);
    return row;
  });
  get("archive-rows").replaceChildren(...rows);
  const selected = documents.find((item) => item.id === inlineSelection?.id) ?? documents[0];
  if (!selected) {
    clearInlinePreview();
  } else if (selected.id !== inlineSelection?.id || selected.latest_version !== inlineSelection.latest_version) {
    void pickArchiveFile(selected);
  } else {
    highlightArchiveSelection();
  }
}

function clearInlinePreview() {
  inlineRevision++;
  inlineSelection = undefined;
  get("inline-viewer").hidden = true;
  const content = get("inline-content");
  content.replaceChildren();
  content.scrollTo(0, 0);
  get("image-zoom").hidden = true;
  setImageZoom(100);
  if (inlineUrl) URL.revokeObjectURL(inlineUrl);
  inlineUrl = undefined;
}

function highlightArchiveSelection() {
  for (const button of get("archive-rows").querySelectorAll("[data-document]")) {
    button.setAttribute("aria-pressed", String(button.dataset.document === inlineSelection?.id));
  }
}

async function pickArchiveFile(item, userSelected = false) {
  clearInlinePreview();
  inlineSelection = item;
  const revision = inlineRevision;
  const isCurrent = () => revision === inlineRevision;
  const pane = get("inline-content");
  const viewer = get("inline-viewer");
  const expand = get("expand-preview");
  highlightArchiveSelection();
  viewer.hidden = false;
  expand.disabled = true;
  get("inline-title").textContent = documentNames.get(item.id) ?? types[item.document_type];
  get("inline-version").textContent = types[item.document_type] + " · 版本 " + item.latest_version;
  message("inline-status", "正在读取原件…");
  if (userSelected && window.matchMedia("(max-width: 760px)").matches) {
    viewer.scrollIntoView({ block: "nearest" });
  }
  try {
    const result = await loadArchivedFile(item, isCurrent);
    if (!result || !isCurrent()) return;
    const { latest, file } = result;
    get("inline-title").textContent = latest.filename;
    get("inline-version").textContent = types[item.document_type] + " · 版本 " + latest.version + " · " + readableSize(file.size);
    const versionPath = casePath(item.case_id) + "/documents/" + item.id + "/versions/" + latest.version;
    await renderFile(file, latest.filename, pane, isCurrent, (url) => { inlineUrl = url; }, undefined, versionPath);
    if (!isCurrent()) return;
    get("image-zoom").hidden = !pane.querySelector("img");
    expand.disabled = false;
    message("inline-status");
  } catch (error) {
    if (isCurrent()) message("inline-status", error.message, true);
  }
}

get("expand-preview").addEventListener("click", () => {
  if (inlineSelection) void viewArchived(inlineSelection);
});
function setImageZoom(value) {
  imageZoom = value;
  get("inline-content").style.setProperty("--image-scale", value / 100);
  get("zoom-reset").textContent = value + "%";
  get("zoom-out").disabled = value <= 100;
  get("zoom-in").disabled = value >= 250;
}
get("zoom-out").addEventListener("click", () => setImageZoom(imageZoom - 25));
get("zoom-in").addEventListener("click", () => setImageZoom(imageZoom + 25));
get("zoom-reset").addEventListener("click", () => setImageZoom(100));
get("inline-versions").addEventListener("click", () => {
  if (inlineSelection) void viewVersions(inlineSelection);
});
get("inline-replace").addEventListener("click", () => {
  if (inlineSelection) showUpload({ target: inlineSelection });
});

function finishBatch() {
  stage = 3;
  const pendingExtraction = files.filter(entry => entry.extractionPending).length;
  get("done-summary").textContent = "本次已归档 " + files.length + " 份资料。" + (pendingExtraction
    ? `其中 ${pendingExtraction} 份提取未完成，可在补件记录中重试。` : "");
}

async function extractSupplement(caseId, item) {
  const path = `/cases/${caseId}/documents/${item.document_id}/versions/${item.version}/extraction`;
  const result = await api(path, { method: "POST", data: { language: "ch" } });
  return result.analysis.status === "completed";
}

function renderFlow() {
  const remaining = files.filter((entry) => !entry.document);
  steps.forEach((step, index) => {
    step.classList.toggle("reached", index + 1 < stage);
    if (index + 1 === stage) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  });
  get("dropzone").hidden = stage !== 1;
  get("review-heading").hidden = stage !== 2;
  get("done-heading").hidden = stage !== 3;
  get("file-section").hidden = files.length === 0;
  get("choose-files").disabled = !activeCase || busy;
  get("select-case-hint").hidden = !!activeCase;
  get("new-case").disabled = busy;
  get("logout").disabled = busy;
  get("back").hidden = stage !== 2;
  get("back").disabled = busy;
  get("return-archive").hidden = stage !== 3;
  get("close-upload").disabled = busy;
  get("next").disabled = busy || !activeCase || (stage !== 3 && !remaining.length);
  const nextLabel = remaining.some((entry) => entry.error) ? "重试未归档资料" : "确认归档";
  get("next").textContent = busy ? "正在归档…" : ["下一步 →", nextLabel, "继续添加"][stage - 1];
  get("queue-count").textContent = files.length + " 份";
  get("upload-status").textContent = remaining.length
    ? remaining.length + " 份待归档"
    : files.length ? files.length + " 份已归档" : "尚未选择文件";
  for (const entry of files) {
    const locked = busy || !!entry.document;
    const fields = entry.row.querySelector("[data-fields]");
    fields.hidden = stage !== 2 || !!entry.document || !!versionTarget;
    for (const input of fields.querySelectorAll("input, select")) input.disabled = fields.hidden || locked;
    entry.row.querySelector("[data-remove]").hidden = !!entry.document;
    entry.row.querySelector("[data-remove]").disabled = busy;
    const status = entry.row.querySelector("[data-state]");
    status.hidden = !entry.document && !entry.uploading;
    status.textContent = entry.document ? "已归档" : "上传中";
    const error = entry.row.querySelector("[data-error]");
    error.hidden = !entry.error;
    error.textContent = entry.error ?? "";
  }
}

function addFiles(list) {
  if (!activeCase || stage !== 1 || busy) return;
  const rejected = [];
  message("upload-message");
  for (const file of list) {
    if (versionTarget && files.length) {
      message("upload-message", "每次为这份资料添加一个新版本。", true);
      break;
    }
    const accepted = uploadIssue?.graph_context?.requested_roles?.some(role =>
      analysisRoles[role].extensions.includes("." + extension(file.name))) ?? true;
    if (!file.name.includes(".") || !Object.hasOwn(formats, extension(file.name)) || !accepted || !file.size || file.size > maxBytes || file.name.length > 200) {
      rejected.push(file.name);
      continue;
    }
    if (files.some((entry) => entry.file.name === file.name &&
        entry.file.size === file.size && entry.file.lastModified === file.lastModified)) continue;
    const row = get("file-template").content.firstElementChild.cloneNode(true);
    const entry = { file, row };
    row.querySelector("[data-ext]").textContent = extension(file.name).toUpperCase();
    row.querySelector("[data-filename]").textContent = file.name;
    row.querySelector("[data-size]").textContent = readableSize(file.size);
    const type = row.querySelector('[data-field="type"]');
    for (const [value, label] of Object.entries(types)) type.add(new Option(label, value));
    type.value = inferredType(file.name);
    row.querySelector('[data-field="hospital"]').value = uploadIssue?.graph_context ? "" : activeCase.original_hospital;
    const preview = row.querySelector("[data-preview]");
    preview.setAttribute("aria-label", "预览 " + file.name);
    preview.addEventListener("click", () => void viewLocal(file));
    const remove = row.querySelector("[data-remove]");
    remove.setAttribute("aria-label", "移除 " + file.name);
    remove.addEventListener("click", () => {
      files = files.filter((item) => item !== entry);
      row.remove();
      if (!files.length) stage = 1;
      else if (files.every((item) => item.document)) finishBatch();
      renderFlow();
      if (stage === 3) get("done-heading").querySelector("h2").focus();
      const target = get("file-rows").querySelector("[data-remove]:not([hidden])") ?? get("choose-files");
      if (!target.closest("[hidden]")) target.focus();
    });
    files.push(entry);
    get("file-rows").append(row);
  }
  if (rejected.length) message("upload-message", "请检查格式、文件名和大小。未添加 " + rejected.join("、"), true);
  renderFlow();
}

async function submitFiles() {
  if (files.some((entry) => entry.uncertain) &&
      !window.confirm("有文件的归档结果尚未确认。请先核对下方清单，确认没有重复后再继续。")) return;
  const caseId = activeCase.id;
  const current = session;
  const extractAfterUpload = Boolean(uploadIssue?.graph_context);
  const pending = [];
  for (const entry of files.filter((item) => !item.document)) {
    const field = (name) => entry.row.querySelector('[data-field="' + name + '"]');
    if (!versionTarget && !field("hospital").value.trim()) {
      field("hospital").focus();
      message("upload-message", "请填写资料的来源医院。", true);
      return;
    }
    const data = new FormData();
    data.set("file", entry.file, entry.file.name);
    if (!versionTarget) {
      data.set("document_type", field("type").value);
      data.set("source_hospital", field("hospital").value.trim());
      if (field("date").value) data.set("examination_date", field("date").value);
      if (field("sample").value.trim()) data.set("sample_number", field("sample").value.trim());
    }
    if (uploadIssue) data.set("issue_id", uploadIssue.id);
    pending.push({ entry, data });
  }

  busy = true;
  message("upload-message");
  for (const { entry, data } of pending) {
    entry.error = "";
    entry.uncertain = false;
    entry.uploading = true;
    renderFlow();
    try {
      const path = "/cases/" + caseId + "/documents";
      const result = await api(versionTarget ? path + "/" + versionTarget.id + "/versions" : path, { method: "POST", data });
      entry.document = versionTarget ? { ...versionTarget, latest_version: result.version } : result;
      if (current !== session) return;
      documentNames.set(entry.document.id, entry.file.name);
      documents = [entry.document, ...documents.filter((item) => item.id !== entry.document.id)];
      renderArchive();
    } catch (error) {
      if (current !== session) return;
      const uncertain = error.connectionLost || error.status >= 500;
      entry.uncertain = uncertain;
      entry.error = uncertain ? "无法确认归档结果，请先返回病例资料核对，再决定是否重试。" : error.message;
      if (uncertain) break;
    } finally {
      entry.uploading = false;
    }
  }
  if (extractAfterUpload) {
    for (const { entry } of pending.filter(item => item.entry.document)) {
      if (current !== session) return;
      message("upload-message", "已归档，正在提取 " + entry.file.name + "…");
      entry.extractionPending = !await extractSupplement(caseId, {
        document_id: entry.document.id, version: entry.document.latest_version,
      }).catch(() => false);
    }
    message("upload-message");
  }
  busy = false;
  const failed = files.filter((entry) => !entry.document).length;
  if (failed) {
    message("upload-message", "还有 " + failed + " 份未确认归档。已归档的资料会保留。", true);
  } else {
    finishBatch();
  }
  renderFlow();
  if (stage === 3) get("done-heading").querySelector("h2").focus();
  await loadArchive();
  if (current === session && caseId === activeCase?.id) void refreshCaseReview();
}

function clearPreview() {
  previewRevision++;
  get("preview-title").textContent = "";
  get("preview-content").replaceChildren();
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = undefined;
}

function startPreview(name) {
  clearPreview();
  get("preview-title").textContent = name;
  get("preview-content").textContent = "正在读取文件…";
  if (!get("preview-dialog").open) get("preview-dialog").showModal();
  return previewRevision;
}

async function showPreview(blob, name, revision, locator, versionPath) {
  await renderFile(blob, name, get("preview-content"), () => revision === previewRevision,
    (url) => { previewUrl = url; }, locator, versionPath);
}

async function renderFile(blob, name, pane, isCurrent, rememberUrl, locator, versionPath) {
  if (!isCurrent()) return;
  const media = formats[extension(name)];
  const info = document.createElement("p");
  const origin = blob.slice(0, blob.size, media || "application/octet-stream");
  if (media === "text/csv") {
    const content = await blob.slice(0, 24 * 1024).text();
    if (!isCurrent()) return;
    const text = document.createElement("pre");
    text.textContent = content;
    info.textContent = blob.size > 24 * 1024 ? "CSV 内容摘录" : "CSV 文件内容";
    pane.replaceChildren(info, text);
    if (versionPath && !isPatientDemo) pane.prepend(originalDownload(versionPath, name));
    return;
  }

  const url = URL.createObjectURL(origin);
  rememberUrl(url);
  const link = versionPath && !isPatientDemo ? originalDownload(versionPath, name) : document.createElement("a");
  if (link.tagName === "A") {
    link.className = "button text";
    link.href = url;
    link.download = name;
    link.textContent = "下载原件";
  }
  if (media === "application/pdf") {
    const frame = document.createElement("iframe");
    frame.title = "PDF 预览";
    frame.src = url + (locator?.kind === "pdf_page" ? "#page=" + locator.page : "");
    pane.replaceChildren(link, frame);
  } else if (media?.startsWith("image/")) {
    const image = new Image();
    image.alt = name;
    image.src = url;
    pane.replaceChildren(link, image);
    if (locator?.bbox) markAnalysisImage(image, locator.bbox);
  } else {
    info.textContent = "Excel 表格 · " + readableSize(blob.size);
    pane.replaceChildren(info, link);
  }
}

async function viewLocal(file) {
  const revision = startPreview(file.name);
  try {
    await showPreview(file, file.name, revision);
  } catch {
    if (revision === previewRevision) get("preview-content").textContent = "无法读取该文件。";
  }
}

async function viewArchived(item) {
  const revision = startPreview(types[item.document_type]);
  try {
    const result = await loadArchivedFile(item, () => revision === previewRevision);
    if (!result || revision !== previewRevision) return;
    const { latest, file } = result;
    get("preview-title").textContent = latest.filename;
    const versionPath = casePath(item.case_id) + "/documents/" + item.id + "/versions/" + latest.version;
    await showPreview(file, latest.filename, revision, undefined, versionPath);
  } catch (error) {
    if (revision === previewRevision) get("preview-content").textContent = error.message;
  }
}

async function loadArchivedFile(item, isCurrent) {
  const path = "/cases/" + item.case_id + "/documents/" + item.id + "/versions";
  const [latest] = await api(path + "?limit=1");
  if (!isCurrent()) return;
  if (!latest) throw new Error("这份资料没有可查看的原件。");
  const file = await api(path + "/" + latest.version + "/file", { binary: true });
  return { latest, file };
}

function showPatientAccount(account) {
  get("identity").textContent = account.email;
  get("identity").hidden = false;
  get("logout").hidden = false;
  get("back-login").hidden = true;
  get("login-screen").hidden = true;
  get("workbench").hidden = false;
  get("login-form").reset();
  openDashboard("home");
}

async function restorePatientSession() {
  const saved = readWorkbenchSession();
  if (!saved) {
    if (session) signOut();
    return;
  }
  const button = get("login-form").querySelector("button");
  button.disabled = true;
  session = saved;
  try {
    const account = await api("/auth/me");
    if (account.role !== "patient") {
      window.location.replace("../index.html");
      return;
    }
    showPatientAccount(account);
  } catch (error) {
    signOut(error.message);
  } finally {
    button.disabled = false;
  }
}

window.addEventListener("DOMContentLoaded", () => void restorePatientSession());
window.addEventListener("pageshow", event => {
  if (event.persisted) void restorePatientSession();
});

get("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  message("login-error");
  try {
    const result = await request("/auth/login", { method: "POST", data: Object.fromEntries(new FormData(form)) });
    if (result.token_type !== "bearer") throw new Error("此入口需要 Bearer 会话。");
    session = result;
    saveWorkbenchSession(session);
    if (result.account.role === "patient") showPatientAccount(result.account);
    else window.location.replace("../index.html");
  } catch (error) {
    if (session) {
      await request("/auth/logout", { method: "POST", token: session.access_token }).catch(() => {});
      session = undefined;
      saveWorkbenchSession(null);
    }
    message("login-error", error.message);
  } finally {
    button.disabled = false;
  }
});

get("logout").addEventListener("click", () => {
  if (busy || !session) return;
  const token = session.access_token;
  signOut();
  void request("/auth/logout", { method: "POST", token }).catch(() => {});
});

get("new-case").addEventListener("click", () => openCaseForm());
get("cancel-case").addEventListener("click", () => get("case-dialog").close());
get("case-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('[type="submit"]');
  if (button.disabled) return;
  button.disabled = true;
  const cancel = get("cancel-case");
  cancel.disabled = true;
  try {
    const data = Object.fromEntries(new FormData(form));
    data.review_reason = data.review_reason.trim();
    data.original_hospital = data.original_hospital.trim();
    if (!data.review_reason || !data.original_hospital) throw new Error("请填写复核原因和原就诊医院。");
    const editing = form.dataset.caseId;
    const item = await api(editing ? "/cases/" + editing : "/cases", { method: editing ? "PUT" : "POST", data });
    if (!session) return;
    get("case-dialog").close();
    if (editing && activeCase?.id === item.id) {
      activeCase = item;
      renderCaseHeading();
    } else {
      void openCase(item.id, { openUpload: true, createdCase: item });
    }
  } catch (error) {
    message("case-error", error.message);
  } finally {
    button.disabled = false;
    cancel.disabled = false;
  }
});
get("case-dialog").addEventListener("cancel", (event) => {
  if (get("cancel-case").disabled) event.preventDefault();
});

get("choose-files").addEventListener("click", () => get("file-input").click());
get("file-input").addEventListener("change", (event) => {
  addFiles(event.target.files);
  event.target.value = "";
});
const dropzone = get("dropzone");
dropzone.addEventListener("dragover", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = activeCase ? "copy" : "none";
  dropzone.dataset.dragging = String(!!activeCase);
});
dropzone.addEventListener("dragleave", (event) => {
  if (!dropzone.contains(event.relatedTarget)) dropzone.dataset.dragging = "false";
});
dropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropzone.dataset.dragging = "false";
  addFiles(event.dataTransfer.files);
});
window.addEventListener("dragover", (event) => {
  if (event.dataTransfer.types.includes("Files")) event.preventDefault();
});
window.addEventListener("drop", (event) => {
  if (event.dataTransfer.files.length) event.preventDefault();
});

get("back").addEventListener("click", () => {
  stage = 1;
  message("upload-message");
  renderFlow();
  get("choose-files").focus();
});
get("upload-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy || !activeCase || get("next").disabled) return;
  if (stage === 2) {
    await submitFiles();
    return;
  }
  if (stage === 3) {
    files = [];
    get("file-rows").replaceChildren();
    stage = 1;
  } else {
    stage = 2;
  }
  message("upload-message");
  renderFlow();
  if (stage === 2) get("review-heading").querySelector("h2").focus();
  else get("choose-files").focus();
});

get("close-preview").addEventListener("click", () => get("preview-dialog").close());
get("preview-dialog").addEventListener("close", clearPreview);
