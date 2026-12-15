const demoDate = "2026-12-03";
const demoTime = demoDate + "T04:00:00.000Z";
const demoCase = {
  id: "tcga-a8-a09e", original_hospital: "NCI GDC", visit_date: demoDate,
  review_reason: "TCGA-A8-A09E · 病理资料复核",
};
const demoCases = new Map();
let demoSequence = 0;
function newId() { return String(++demoSequence); }

function makeCase(item, submitted = false) {
  const entry = {
    item, docs: new Map(), grants: [], samples: [], evidence: [], handoffs: [], events: [],
    review: { status: submitted ? "submitted" : "draft", submitted_at: submitted ? demoTime : null,
      started_at: null, open_issue_count: 0, awaiting_submission_count: 0, evidence: [] },
  };
  demoCases.set(item.id, entry);
  return entry;
}
function addEvent(entry, event_type, fields = {}, occurred_at = new Date().toISOString()) {
  entry.events.unshift({ event_type, event_id: newId(), occurred_at, ...fields });
}
function addVersion(entry, file, document, created_at = new Date().toISOString()) {
  const version = { version: document.versions.length + 1, filename: file.name, created_at };
  document.versions.unshift({ meta: version, file });
  document.info.latest_version = version.version;
  addEvent(entry, "document_uploaded", { document_id: document.info.id, version: version.version, filename: file.name }, created_at);
  return version;
}
function addDocument(entry, file, fields, time) {
  const info = { id: newId(), case_id: entry.item.id, ...fields };
  const document = { info, versions: [] };
  addVersion(entry, file, document, time);
  entry.docs.set(info.id, document);
  return info;
}
function embeddedFile(name, type, encoded) {
  return new File([Uint8Array.from(atob(encoded), character => character.charCodeAt(0))], name, { type });
}
const original = makeCase(demoCase, true);
addEvent(original, "case_created", {}, demoTime);
original.samples.push({ id: newId(), source_hospital: "NCI GDC", sample_number: "TCGA-A8-A09E-01A" });
const source = { source_hospital: "NCI GDC", sample_number: "TCGA-A8-A09E-01A" };
addDocument(original, embeddedFile("病理报告 · TCGA-A8-A09E.pdf", "application/pdf", demoReportBase64),
  { ...source, document_type: "pathology_report" }, demoTime);
addDocument(original, embeddedFile("切片缩略图 · 01A-01-TS1.png", "image/png", demoSlideBase64),
  { ...source, document_type: "slide_image" }, demoTime);
addEvent(original, "review_submitted", {}, demoTime);

async function api(path, { method = "GET", data } = {}) {
  const url = new URL(path, "https://example.invalid");
  const [, group, id, section, itemId, action, versionNumber, suffix] = url.pathname.split("/");
  const offset = Number(url.searchParams.get("offset") || 0);
  const limit = Number(url.searchParams.get("limit") || 100);
  const page = array => array.slice(offset, offset + limit);

  if (group === "patient" && id === "workbench") {
    const status = url.searchParams.get("review_status");
    const cases = [...demoCases.values()].reverse().map(({ item, review }) => ({
      ...item, case_id: item.id, review_status: review.status, awaiting_submission_count: 0,
    })).filter(item => !status || item.review_status === status);
    return { cases: page(cases), case_count: cases.length, supplements: [], supplement_count: 0 };
  }
  if (group !== "cases") throw new Error("此操作需要连接项目服务。");
  if (!id && method === "POST") {
    const entry = makeCase({ ...data, id: newId() });
    addEvent(entry, "case_created");
    return { ...entry.item };
  }
  const entry = demoCases.get(id);
  if (!entry) throw new Error("找不到此病例。");
  if (!section) {
    if (method === "PUT") Object.assign(entry.item, data);
    return { ...entry.item };
  }
  if (section === "review") {
    if (itemId === "submit" && method === "POST" && entry.review.status === "draft") {
      entry.review.status = "submitted";
      entry.review.submitted_at = new Date().toISOString();
      addEvent(entry, "review_submitted");
    }
    return { ...entry.review };
  }
  if (section === "timeline") return page(entry.events);
  if (section === "issues" && method === "GET") return [];
  if (section === "doctor-grants") {
    if (method === "GET") return page(entry.grants);
    if (method === "POST") {
      if (data.email !== "doctor@example.test") throw new Error("演示请使用 doctor@example.test。");
      const existing = entry.grants.find(item => item.doctor_email === data.email);
      if (existing) return existing;
      const grant = { doctor_id: newId(), doctor_email: data.email, granted_at: new Date().toISOString() };
      entry.grants.push(grant);
      return grant;
    }
    if (method === "DELETE") {
      entry.grants = entry.grants.filter(grant => grant.doctor_id !== itemId);
      return null;
    }
  }
  if (section === "documents") {
    if (!itemId) {
      if (method === "POST") {
        const fields = Object.fromEntries(data);
        const file = fields.file;
        delete fields.file;
        return { ...addDocument(entry, file, fields) };
      }
      return page([...entry.docs.values()].reverse().map(document => ({ ...document.info })));
    }
    const document = entry.docs.get(itemId);
    if (!document) throw new Error("找不到此资料。");
    if (action === "versions" && method === "POST") return addVersion(entry, data.get("file"), document);
    if (action === "versions" && !versionNumber) return page(document.versions.map(version => version.meta));
    const version = document.versions.find(item => item.meta.version === Number(versionNumber));
    if (suffix === "file" && version) return version.file;
  }
  if (section === "samples") {
    if (!itemId) {
      if (method === "POST") {
        const sample = { ...data, id: newId() };
        entry.samples.push(sample);
        return sample;
      }
      return page(entry.samples);
    }
    const sample = entry.samples.find(item => item.id === itemId);
    if (!sample || action !== "evidence") throw new Error("找不到此样本。");
    if (method === "DELETE") {
      entry.evidence = entry.evidence.filter(item => item.link_id !== versionNumber);
      return null;
    }
    if (method === "POST") {
      const document = entry.docs.get(data.document_id);
      const version = document?.versions.find(item => item.meta.version === data.version);
      if (!version) throw new Error("找不到此版本的原件。");
      const item = { ...data, sample_id: sample.id, link_id: newId(), method: "manual", filename: version.meta.filename };
      entry.evidence.push(item);
      return item;
    }
    const manual = entry.evidence.filter(item => item.sample_id === sample.id);
    const unambiguous = entry.samples.filter(item => item.source_hospital === sample.source_hospital &&
      item.sample_number === sample.sample_number).length === 1;
    const matches = !unambiguous ? [] : [...entry.docs.values()].filter(document =>
      document.info.source_hospital === sample.source_hospital && document.info.sample_number === sample.sample_number &&
      !manual.some(item => item.document_id === document.info.id && item.version === document.info.latest_version)
    ).map(document => ({
      document_id: document.info.id, version: document.info.latest_version, filename: document.versions[0].meta.filename,
      locator: { kind: "file" }, method: "metadata_match",
    }));
    return page([...manual, ...matches]);
  }
  if (section === "handoffs") {
    if (itemId) {
      const item = entry.handoffs.find(record => record.version === Number(itemId));
      if (item) return item;
      throw new Error("找不到此清单。");
    }
    if (method === "POST") {
      const snapshot = {
        case: { ...entry.item }, review: { ...entry.review },
        documents: [...entry.docs.values()].map(document => ({
          ...document.info, file_version: document.versions[0].meta,
        })),
      };
      const item = { version: entry.handoffs.length + 1, created_at: new Date().toISOString(), snapshot };
      entry.handoffs.unshift(item);
      return item;
    }
    return page(entry.handoffs);
  }
  throw new Error("此操作需要连接项目服务。");
}
