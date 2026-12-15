"use strict";

function evidencePicker({ documents, path, getVersions, getJson, label, apply }) {
  const form = document.createElement("form");
  form.className = "evidence-picker detail-form";
  const makeField = (tag, title) => {
    const field = document.createElement(tag);
    field.setAttribute("aria-label", title);
    const wrapper = document.createElement("label");
    wrapper.append(title, field);
    form.append(wrapper);
    return field;
  };
  const documentSelect = makeField("select", "资料");
  const versionSelect = makeField("select", "原件版本");
  const kind = makeField("select", "引用位置");
  const sheet = makeField("select", "工作表");
  const number = makeField("input", "页码或行号");
  const save = document.createElement("button");
  save.type = "submit";
  save.className = "btn button";
  save.textContent = "添加引用";
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  form.append(save, status);

  documentSelect.append(new Option("选择资料", ""));
  for (const item of documents) documentSelect.append(new Option(label(item), item.id));
  number.type = "number";
  number.min = "1";
  number.step = "1";
  let revision = 0;
  let versions = [];

  function showPosition() {
    const row = kind.value === "table_row";
    const version = versions.find(item => String(item.version) === versionSelect.value);
    sheet.parentElement.hidden = !row || !version?.media_type.includes("spreadsheetml");
    sheet.required = !sheet.parentElement.hidden;
    number.parentElement.hidden = kind.value === "file";
    number.required = !number.parentElement.hidden;
    number.max = row ? "100000" : "";
    number.placeholder = row ? "行号" : "页码";
  }

  async function changeVersion() {
    const current = ++revision;
    status.textContent = "";
    const version = versions.find(item => String(item.version) === versionSelect.value);
    kind.replaceChildren(new Option("整份原件", "file"));
    sheet.replaceChildren();
    number.value = "";
    const media = version?.media_type ?? "";
    if (media === "application/pdf") kind.append(new Option("PDF 页码", "pdf_page"));
    if (media === "text/csv") kind.append(new Option("CSV 行号", "table_row"));
    const xlsx = media.includes("spreadsheetml");
    kind.disabled = !version;
    save.disabled = !version;
    showPosition();
    if (!xlsx) return;
    try {
      const result = await getJson(path + "/documents/" + documentSelect.value + "/versions/" + version.version + "/rows?limit=1");
      if (current !== revision) return;
      for (const name of (result.sheet_names ?? [])) sheet.append(new Option(name, name));
      if (sheet.options.length) kind.append(new Option("Excel 工作表和行号", "table_row"));
    } catch (error) {
      if (current === revision) status.textContent = error.message;
    }
  }

  async function changeDocument() {
    const current = ++revision;
    versions = [];
    versionSelect.replaceChildren();
    save.disabled = kind.disabled = versionSelect.disabled = true;
    showPosition();
    if (!documentSelect.value) {
      status.textContent = "";
      return;
    }
    status.textContent = "正在读取原件版本…";
    try {
      const entries = await getVersions(path + "/documents/" + documentSelect.value + "/versions");
      if (current !== revision) return;
      versions = entries.sort((first, second) => second.version - first.version);
      for (const version of versions) versionSelect.append(new Option("v" + version.version + " · " + version.filename, version.version));
      versionSelect.disabled = !versions.length;
      void changeVersion();
    } catch (error) {
      if (current === revision) status.textContent = error.message;
    }
  }

  form.addEventListener("submit", async event => {
    event.preventDefault();
    event.stopPropagation();
    if (save.disabled) return;
    const version = versions.find(item => String(item.version) === versionSelect.value);
    if (!version) return;
    const locator = { kind: kind.value };
    if (locator.kind === "pdf_page") locator.page = Number(number.value);
    if (locator.kind === "table_row") {
      locator.row = Number(number.value);
      if (!sheet.parentElement.hidden) locator.sheet = sheet.value;
    }
    save.disabled = true;
    status.textContent = "";
    try {
      await apply({ document_id: documentSelect.value, version: version.version, locator }, version.filename);
    } catch (error) {
      status.textContent = error.message;
    } finally {
      save.disabled = !versionSelect.value;
    }
  });
  documentSelect.addEventListener("change", () => void changeDocument());
  versionSelect.addEventListener("change", () => void changeVersion());
  kind.addEventListener("change", showPosition);
  void changeDocument();
  return form;
}

function evidencePosition(locator) {
  if (locator.kind === "pdf_page") return "第 " + locator.page + " 页";
  if (locator.kind === "table_row") return [locator.sheet, "第 " + locator.row + " 行"].filter(Boolean).join(" · ");
  return "整份原件";
}
