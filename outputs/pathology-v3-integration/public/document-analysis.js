"use strict";

const analysisRoles = {
  report: { label: "病理报告", extensions: [".pdf"] },
  requisition: { label: "送检单", extensions: [".pdf"] },
  handover: { label: "交接清单", extensions: [".xlsx"] },
  label: { label: "切片标签", extensions: [".jpg", ".jpeg", ".png"] },
};
const analysisFields = {
  institution: "出具机构", pathology_id: "病理号", block_id: "蜡块号", slide_id: "切片号",
  specimen: "标本", specimen_name: "标本名称", collection_date: "采样日期", report_date: "报告日期",
  patient_name: "患者姓名", diagnosis: "诊断记录", case_id: "病例编号", patient_id: "患者编号",
  sample_type: "样本类型", sample_id: "样本号", file: "整份资料",
};
const analysisStatuses = {
  verified: "一致", conflict: "存在冲突", insufficient_evidence: "证据不足",
  needs_review: "待人工核对", unconfirmed: "未确认", evidence_checked: "已找到原文",
  completed: "提取完成", partial: "部分字段可读", failed: "提取失败",
  not_analyzed: "待提取", unreadable: "原件无法识别",
};
const verificationReasons = {
  handover_missing: "请选择交接清单并确认对应版本已经提取。",
  source_disagrees: "报告与交接清单的出具机构或病理号不一致。",
  block_values_disagree: "送检单与交接清单的蜡块号不一致。",
  slide_values_disagree: "交接清单与标签图片的切片号不一致。",
  identity_fields_missing: "缺少能够确认机构和病理号的证据。",
  low_confidence_label_ocr: "标签文字识别置信度较低，请查看原图。",
  slide_not_confirmed: "切片对应关系待人工核对。",
  requisition_missing: "缺少送检单。",
  block_link_missing: "缺少能够确认蜡块对应关系的信息。",
  slide_link_missing: "缺少能够确认切片对应关系的信息。",
  extraction_incomplete: "有资料版本的提取未完成。",
  multiple_evidence_values: "同一资料角色中出现多个不同候选值，系统保留候选并转人工核对。",
  graph_conflict: "完整路径暂无法确认。请打开图谱中冲突关系的原件。",
  graph_evidence_missing: "请查看图谱中的断点和对应补件要求。",
};
const graphVerificationLabels = {
  cross_hospital_confirmed: "系统识别到跨院路径（待医生复核）",
  same_hospital_confirmed: "同院证据链完整",
  conflict: "证据链存在冲突",
  needs_review: "证据链待核对",
};
const sourceProvenanceLabels = {
  gdc_public_original: "GDC 公开原件",
  gdc_public_preview: "GDC 公开切片预览",
  internal_generated: "内部构造测试资料",
  user_uploaded_unclassified: "用户上传，来源未经系统核验",
};
const extractionProvenanceLabels = {
  internal_fixture_fields_not_ocr: "字段为内部测试预置，非 OCR/模型提取",
  not_analyzed: "未分析",
  not_extracted: "尚无提取结果",
  system_extraction: "系统提取结果",
};
const reviewPriorityLabels = { high: "优先复核", pending: "待补齐证据", routine: "常规复核" };
const graphActionLabels = {
  resolve_conflict: "优先处理冲突", review_originals: "按路径核对原件", verify_missing_evidence: "先核对证据缺口",
};

function analysisNode(tag, label, css) {
  const element = document.createElement(tag);
  if (label != null) element.textContent = label;
  if (css) element.className = css;
  return element;
}

function analysisButton(label, css = "btn") {
  const control = analysisNode("button", label, css);
  control.type = "button";
  return control;
}

function analysisLocator(item) {
  if (item.locator) return item.locator;
  const row = item.cell_range?.match(/^[A-Z]+([1-9][0-9]*)/);
  if (item.sheet && row) return { kind: "table_row", row: Number(row[1]), sheet: item.sheet };
  if (item.page) return { kind: "pdf_page", page: item.page };
  return { kind: "file" };
}

function analysisLocationText(item) {
  const location = analysisLocator(item);
  if (item.cell_range) return [item.sheet, item.cell_range].filter(Boolean).join(" · ");
  if (location.kind === "table_row") return location.sheet + " · 第 " + location.row + " 行";
  if (location.kind === "pdf_page") return "第 " + location.page + " 页";
  return "原件";
}

function renderAnalysisEvidence(item, source, openSource) {
  const row = analysisNode("div", null, "analysis-evidence");
  const value = analysisNode("div");
  value.append(analysisNode("strong", item.value ?? "—"),
    analysisNode("small", [source.filename, "版本 " + source.version,
      sourceProvenanceLabels[source.source_provenance] ?? "资料来源待确认",
      extractionProvenanceLabels[source.extraction_provenance] ?? "提取方式未标记",
      analysisLocationText(item)]
      .filter(Boolean).join(" · ")));
  const open = analysisButton("查看依据", "btn text");
  open.addEventListener("click", () => openSource(source, { ...analysisLocator(item), bbox: item.bbox }));
  row.append(value, open);
  return row;
}

function renderExtraction(result, source, openSource) {
  const fragment = document.createDocumentFragment();
  const { analysis } = result;
  fragment.append(analysisNode("p", analysisStatuses[analysis.status] ?? analysis.status, "analysis-badge"));
  const modelLabel = { completed: "大模型提取已完成", partial: "大模型部分字段可用", failed: "大模型调用失败，已使用规则结果" };
  if (analysis.model && modelLabel[analysis.llm_status]) {
    fragment.append(analysisNode("p", modelLabel[analysis.llm_status] + " · " + analysis.model, "analysis-hint"));
  }
  const fields = Object.entries(analysis.fields ?? {}).filter(([, field]) => field?.candidates?.length);
  if (!fields.length) fragment.append(analysisNode("p", "此版本暂未提取到可展示的字段。", "analysis-hint"));
  for (const [key, field] of fields) {
    fragment.append(analysisNode("h4", analysisFields[key] ?? key));
    for (const candidate of field.candidates) fragment.append(renderAnalysisEvidence(candidate, source, openSource));
  }
  return fragment;
}

function renderVerification(result, sources, openSource, onSupplement) {
  const fragment = document.createDocumentFragment();
  const status = result.verification_status;
  const advice = result.recommendation;
  const internalTest = result.validation_scope === "internal_test" ||
    result.case_graph?.evidence_provenance?.contains_internal_generated_documents === true;
  if (internalTest) {
    fragment.append(analysisNode("div",
      "内部测试资料 · 本次核验包含项目组构造的交接材料，结果仅用于验证系统流程，不代表真实跨院交接。",
      "analysis-provenance-notice"));
  }
  if (result.nexent) {
    const trace = result.nexent;
    const state = { checked: "Nexent 核验通过", unverified: "Nexent 输出未通过校验", unavailable: "Nexent 核验暂不可用" };
    const details = analysisNode("details", null, "analysis-nexent");
    details.append(analysisNode("summary", state[trace.status]));
    if (trace.conversation_id) details.append(analysisNode("p", "Nexent 会话 " + trace.conversation_id));
    if (trace.tools.length) details.append(analysisNode("p", "实际工具调用 · " + trace.tools.join("、")));
    if (trace.graph_action) details.append(analysisNode("p", "跨院复核建议 · " + graphActionLabels[trace.graph_action]));
    if (trace.status === "checked" && trace.tools.includes("query_document_review_relations")) {
      details.append(analysisNode("p", "先读取资料版本，再查询字段比对证据。关系结果和引用已由后端复核。"));
    }
    if (trace.status !== "checked") details.append(analysisNode("p", "下方复核建议与证据由后端核验生成。"));
    if (result.evidence_path && trace.basis_refs?.length) {
      const path = analysisNode("div", null, "analysis-decision-path");
      path.append(analysisNode("h4", trace.status === "checked" ? "已校验的决策依据" : "后端决策依据"));
      for (const ref of trace.basis_refs) {
        const source = result.evidence_path.sources.find(item => item.ref === ref);
        if (source) {
          const state = source.version ? "v" + source.version + " · " +
            (analysisStatuses[source.analysis_status] ?? source.analysis_status) : "本次未选择";
          path.append(analysisNode("p", ref + " · " + analysisRoles[source.role].label + " · " + state));
        }
        const relation = result.evidence_path.relations.find(item => item.ref === ref);
        if (!relation) continue;
        const labels = relation.roles.map(role => {
          const used = result.evidence_path.sources.find(item => item.role === role);
          return analysisRoles[role].label + (used?.version ? " v" + used.version : "（未选择）");
        });
        path.append(analysisNode("p", ref + " · " + analysisFields[relation.field] + " · " +
          labels.join(" ↔ ") + " · " + (analysisStatuses[relation.status] ?? "未核验")));
        for (const evidence of relation.evidence) {
          const original = result.sources.find(item => item.role === evidence.role);
          if (original) path.append(renderAnalysisEvidence(evidence, original, openSource));
        }
      }
      details.append(path);
    }
    fragment.append(details);
  }
  if (advice) {
    const panel = analysisNode("section", null, "analysis-recommendation");
    panel.dataset.priority = advice.priority;
    const header = analysisNode("div", null, "analysis-recommendation-heading");
    header.append(analysisNode("h3", advice.title), analysisNode("span", reviewPriorityLabels[advice.priority]));
    panel.append(header, analysisNode("p", advice.action));
    if (result.sources.some(source => source.is_latest === false)) {
      panel.append(analysisNode("p", "本次核验包含历史版本。请切换到最新版后再发起补件。", "analysis-hint"));
    } else if (onSupplement && advice.supplement_draft) {
      const action = analysisButton("填写补件草稿");
      action.addEventListener("click", () => onSupplement(advice.supplement_draft));
      panel.append(action);
    }
    fragment.append(panel);
  }
  const graphLabel = internalTest && result.graph_verification === "cross_hospital_confirmed"
    ? "内部测试路径匹配"
    : graphVerificationLabels[result.graph_verification];
  fragment.append(analysisNode("h3", graphLabel ??
    analysisStatuses[status] ?? status, "analysis-badge " + status));
  if (result.reason) fragment.append(analysisNode("p", verificationReasons[result.reason] ?? "请查看下面的核验依据。"));
  if (result.decision_method) {
    const method = result.decision_method;
    const details = analysisNode("details", null, "analysis-method");
    details.append(analysisNode("summary", "决策规则与版本 · " + method.algorithm_version));
    const rules = analysisNode("ul", null, "analysis-method-list");
    rules.append(
      analysisNode("li", "机构核对要求规范化后的完整名称一致，不按名称包含关系自动合并。"),
      analysisNode("li", "编号按本次选定资料中的原始字段逐项核对，并保留来源坐标。"),
      analysisNode("li", `切片标签 OCR 置信度低于 ${Math.round(method.low_confidence_label_threshold * 100)}% 时转人工核对。`),
      analysisNode("li", "缺失、歧义或冲突证据不会自动确认，最终复核由医生完成。"),
    );
    details.append(rules);
    fragment.append(details);
  }
  if (result.incomplete_sources.length) {
    fragment.append(analysisNode("p", "提取待完成 · " + result.incomplete_sources.map(role => analysisRoles[role].label).join("、"), "analysis-hint"));
  }
  if (result.field_verification && result.relations.length) {
    fragment.append(analysisNode("h4", "字段比对明细"));
  }
  for (const relation of result.relations) {
    const card = analysisNode("div", null, "analysis-relation");
    card.append(analysisNode("h4", (analysisFields[relation.field] ?? relation.field) + " · "
      + (analysisStatuses[relation.verification_status] ?? relation.verification_status)));
    for (const evidence of relation.evidence) {
      const source = sources.find(item => item.role === evidence.role);
      if (source) card.append(renderAnalysisEvidence(evidence, source, openSource));
    }
    if (!relation.evidence.length) card.append(analysisNode("p", "当前版本缺少对应字段的原文依据。", "analysis-hint"));
    fragment.append(card);
  }
  return fragment;
}

function renderVerificationComparison(before, after, openSource) {
  const section = analysisNode("section", null, "analysis-comparison");
  section.append(analysisNode("h3", "核验版本对比"));
  const sourceChanges = analysisNode("ul", null, "analysis-version-changes");
  const sourceName = source => source ? source.filename + " · v" + source.version : "未选择";
  for (const [role, { label }] of Object.entries(analysisRoles)) {
    const oldSource = before.sources.find(item => item.role === role);
    const newSource = after.sources.find(item => item.role === role);
    if (oldSource?.document_id === newSource?.document_id && oldSource?.version === newSource?.version) continue;
    sourceChanges.append(analysisNode("li", label + " · " + sourceName(oldSource) + " → " + sourceName(newSource)));
  }
  if (sourceChanges.childElementCount) section.append(sourceChanges);
  const summaries = analysisNode("div", null, "analysis-comparison-columns");
  for (const [label, check] of [["对照结果", before], ["当前核验", after]]) {
    const cell = analysisNode("div");
    const advice = check.recommendation;
    cell.append(analysisNode("small", label), analysisNode("strong", reviewPriorityLabels[advice?.priority] ??
      analysisStatuses[check.verification_status]), analysisNode("p", advice?.title));
    summaries.append(cell);
  }
  section.append(summaries);

  // Coordinates are displayed with each side's own source version. Compare field values by role.
  const relationKey = item => item?.relation_type;
  const signature = relation => JSON.stringify([
    relation?.verification_status, relation?.reason,
    [...new Set((relation?.evidence ?? []).map(item => JSON.stringify([item.role, item.value])))].sort(),
  ]);
  const keys = new Set([...before.relations, ...after.relations].map(relationKey));
  let changed = false;
  for (const key of keys) {
    const previous = before.relations.find(item => relationKey(item) === key);
    const current = after.relations.find(item => relationKey(item) === key);
    if (signature(previous) === signature(current)) continue;
    changed = true;
    const field = (current ?? previous).field;
    const row = analysisNode("div", null, "analysis-comparison-relation");
    row.append(analysisNode("h4", analysisFields[field] ?? field));
    const columns = analysisNode("div", null, "analysis-comparison-columns");
    for (const [label, relation, check] of [["对照结果", previous, before], ["当前核验", current, after]]) {
      const cell = analysisNode("div");
      cell.append(analysisNode("small", label), analysisNode("strong",
        analysisStatuses[relation?.verification_status] ?? "本次未核验"));
      for (const evidence of relation?.evidence ?? []) {
        const source = check.sources.find(item => item.role === evidence.role);
        if (source) cell.append(renderAnalysisEvidence(evidence, source, openSource));
      }
      columns.append(cell);
    }
    row.append(columns);
    section.append(row);
  }
  if (!changed) section.append(analysisNode("p", "两次核验所比对的字段及结果一致。", "analysis-hint"));
  return section;
}

const graphStages = [
  ["slide", "切片", "slide_from_block", "切片 → 蜡块"],
  ["block", "蜡块", "block_from_sample", "蜡块 → 样本"],
  ["sample", "样本", "report_based_on_sample", "样本 → 报告"],
  ["report", "病理报告"],
];
const graphKinds = Object.fromEntries(graphStages.map(([kind, title]) => [kind, title]));
const graphRelationLabels = {
  slide_from_block: "切片关联", block_from_sample: "取材对应", report_based_on_sample: "报告关联",
};
const graphStatuses = { confirmed: "已证实", needs_review: "待核对", conflict: "存在冲突" };
const graphReasons = {
  cross_handover_alias_conflict: "同一交接字段有两个不一致的值，请核对原表。",
  cross_handover_row_unconfirmed: "未找到同时匹配接收机构、接收病理号和切片号的完整交接行。",
  cross_handover_receiving_org_unmatched: "切片标签与候选交接行的接收机构不一致。",
  cross_handover_receiving_accession_unmatched: "切片标签与候选交接行的接收病理号不一致。",
  cross_handover_receiving_slide_unmatched: "切片标签与候选交接行的接收切片号不一致。",
  origin_requisition_mismatch: "交接登记的原院蜡块与所选送检单对应不上。请核对原机构、原病理号和蜡块号。",
  origin_report_sample_mismatch: "送检单上的样本与所选报告记录的样本对应不上。请核对原院、原病理号和样本号。",
  source_not_selected: "本次核验未选择所需资料。",
  cross_handover_parent_conflict: "同一接收院切片对应多个原院蜡块，请核对交接记录。",
  handover_scope_conflict: "交接记录中的原院或病理号与所选原院资料不一致。",
  label_issuer_scope_unconfirmed: "缺少接收院切片与原院蜡块的对应证据。",
  original_slide_not_matched: "补交资料对应的切片与原标签不同，仍待核对。",
  label_number_conflict: "交接清单与切片标签的编号不一致。",
  multiple_explicit_parents: "同一资料对应多个来源，请逐项核对原件。",
  report_number_conflict: "报告与交接记录中的报告编号冲突。",
  evidence_conflict: "现有原件之间存在冲突，请逐项核对。",
  missing_evidence: "此步骤缺少可定位的原件证据。",
  missing_matching_report_item: "交接记录缺少对应的报告原件。",
  missing_report_item_scope: "交接记录缺少应交报告的编号范围。",
  missing_unambiguous_handover_row: "交接清单缺少可确认对应关系的一整行记录。",
  missing_unambiguous_page_evidence: "所选资料缺少可确认对应关系的页码及字段。",
  explicit_sample_block_pair_missing: "送检单未找到明确的样本与蜡块对应记录。",
  missing_block_issuing_scope: "缺少蜡块出具机构或病理号。",
  missing_transfer_reference: "缺少该跨院对应的正式交接记录。",
  missing_block_number: "交接记录未提供蜡块号。",
  missing_sample_number: "送检资料未提供样本号。",
  missing_report_number: "缺少对应的报告编号。",
  extraction_incomplete: "所选资料有版本尚未完成字段提取。",
  unverified_candidates: "这一步的对应关系仍待核对。",
};
const graphFieldLabels = {
  origin_org: "原院", origin_accession: "原病理号", origin_block: "原蜡块号",
  receiving_org: "接收院", receiving_accession: "接收病理号", receiving_slide: "接收切片号",
  transfer_ref: "交接单号", slide_no: "切片号", block_no: "蜡块号", sample_no: "样本号",
  block_org: "原院", block_scope: "原病理号", report_no: "报告编号",
};
const graphItems = value => Array.isArray(value) ? value : value ? [value] : [];

function graphState(status) {
  return status === "confirmed" || status === "verified" ? "confirmed"
    : status === "conflict" ? "conflict" : "needs_review";
}

function graphNodeNumber(node) {
  if (node.kind !== "report") return node.display_number ?? node.number ?? "编号待识别";
  const number = node.display_number || node.number;
  if (number && !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(number)) return number;
  return node.scope || "编号待识别";
}

function graphEvidenceFacts(item) {
  if (item.cells?.length) return item.cells.map(cell => [cell.header, cell.value]);
  const fieldLabel = key => graphFieldLabels[key] ?? analysisFields[key];
  const details = Object.entries(item.field_evidence ?? {}).flatMap(([key, field]) =>
    graphItems(field).map(value => [fieldLabel(key), value.value]));
  if (!details.length) {
    for (const [key, field] of Object.entries(item.fields ?? {})) {
      if (field.header !== "report_document_id") details.push([fieldLabel(key), field.raw]);
    }
  }
  if (item.value != null) details.push([fieldLabel(item.field) ?? "识别值", item.value]);
  return details.filter(([label, value]) => label && value != null && String(value).trim());
}

function graphEvidenceCards(items, sources, openSource) {
  const groups = new Map();
  for (const item of items) {
    const ref = item.ref ?? item;
    const version = Number(ref.version);
    if (!ref.document_id || !Number.isInteger(version) || version < 1) continue;
    const locator = { ...(ref.locator ?? { kind: "file" }) };
    const key = JSON.stringify([ref.document_id, version, locator.kind, locator.sheet, locator.row, locator.page]);
    const found = sources.find(source => source.document_id === ref.document_id && Number(source.version) === version);
    const group = groups.get(key) ?? {
      locator, source: { ...found, document_id: ref.document_id, version },
      role: found?.role ?? item.role ?? item.template, facts: new Map(), excerpts: new Set(),
    };
    const slideField = graphItems(item.field_evidence?.slide_id).find(value => value.bbox_xywh_normalized);
    const bbox = slideField?.bbox_xywh_normalized ?? item.bbox_xywh_normalized ?? item.bbox;
    if (["file", "whole_file"].includes(locator.kind) && Array.isArray(bbox) && bbox.length === 4 && bbox.every(Number.isFinite)) {
      group.locator.bbox ??= bbox;
    }
    for (const [label, value] of graphEvidenceFacts(item)) {
      group.facts.set(JSON.stringify([label, value]), [label, value]);
    }
    if (item.evidence_text && !item.value) group.excerpts.add(item.evidence_text);
    groups.set(key, group);
  }
  const list = analysisNode("ul", null, "kg-evidence-list");
  for (const { locator, source, role, facts, excerpts } of groups.values()) {
    const title = analysisRoles[role]?.label ?? "资料原件";
    const position = locator.kind === "table_row"
      ? [locator.sheet, `第 ${locator.row} 行`].filter(Boolean).join(" · ")
      : analysisLocationText({ locator });
    const card = analysisNode("li", null, "kg-evidence");
    card.append(analysisNode("strong", source.filename ?? title),
      analysisNode("small", [`v${source.version}`, position].join(" · ")));
    const rows = analysisNode("dl", null, "kg-evidence-facts");
    for (const [label, value] of facts.values()) {
      rows.append(analysisNode("dt", label), analysisNode("dd", value));
    }
    if (rows.childElementCount) card.append(rows);
    for (const excerpt of excerpts) card.append(analysisNode("p", excerpt));
    const suffix = locator.kind === "table_row" ? `第 ${locator.row} 行`
      : locator.kind === "pdf_page" ? `第 ${locator.page} 页` : role === "label" ? "原图" : "原件";
    const control = analysisButton(`查看${title} · ${suffix}`, "btn kg-open-evidence");
    if (openSource) control.addEventListener("click", () => openSource(source, locator, control));
    else control.disabled = true;
    card.append(control);
    list.append(card);
  }
  return list;
}

class EvidenceGraphViewport extends HTMLElement {
  connectedCallback() {
    if (!this.arrange) return;
    this.observer = new ResizeObserver(this.arrange);
    this.observer.observe(this);
    this.arrange();
  }

  disconnectedCallback() {
    this.observer?.disconnect();
  }
}
customElements.define("evidence-graph-viewport", EvidenceGraphViewport);

function renderEvidenceGraphCanvas(vertices, links) {
  const section = analysisNode("div", null, "kg-explorer");
  const toolbar = analysisNode("div", null, "kg-toolbar");
  const hint = analysisNode("p", "拖动节点 · 点击节点或关系查看证据");
  const reset = analysisButton("重置布局");
  toolbar.append(hint, reset);
  const viewport = analysisNode("evidence-graph-viewport", null, "kg-viewport");
  viewport.setAttribute("role", "group");
  viewport.setAttribute("aria-label", "可拖动的病例关系图");
  const board = analysisNode("div", null, "kg-board");
  const surface = analysisNode("canvas", null, "kg-edges");
  surface.setAttribute("aria-hidden", "true");
  viewport.append(board);
  board.append(surface);
  section.append(toolbar, viewport);

  const layers = new Map();
  const positions = new Map();
  const moved = new Map();
  const nodeOrder = new Map(vertices.map(({ id }, index) => [id, index]));
  const parallel = new Map();
  for (const { id, layer } of vertices) {
    if (!layers.has(layer)) layers.set(layer, []);
    layers.get(layer).push(id);
  }
  for (const link of links) {
    const start = nodeOrder.get(link.from);
    const end = nodeOrder.get(link.to);
    const key = start < end ? `${start}:${end}` : `${end}:${start}`;
    if (!parallel.has(key)) parallel.set(key, []);
    parallel.get(key).push(link);
  }
  const positionsInGroup = new Map();
  for (const group of parallel.values()) {
    group.forEach((link, index) => {
      const sign = nodeOrder.get(link.from) <= nodeOrder.get(link.to) ? 1 : -1;
      positionsInGroup.set(link, (index - (group.length - 1) / 2) * 62 * sign);
    });
  }

  let width = 0;
  let height = 0;
  let vertical = false;
  let pixelRatio = 1;
  const lineColors = { confirmed: "#8270ad", needs_review: "#a46a21", conflict: "#b24758" };
  const context = surface.getContext("2d");
  const place = (element, x, y) => {
    element.style.left = x + "px";
    element.style.top = y + "px";
  };
  function paint() {
    if (!width) return;
    context?.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    context?.clearRect(0, 0, width, height);
    for (const link of links) {
      const a = positions.get(link.from);
      const b = positions.get(link.to);
      if (link.from === link.to) {
        place(link.control, a.x, a.y - 48);
        if (context) {
          context.beginPath();
          context.strokeStyle = lineColors[link.state];
          context.lineWidth = 2;
          context.setLineDash(link.state === "confirmed" ? [] : [5, 4]);
          context.arc(a.x, a.y - 25, 19, 0, Math.PI * 2);
          context.stroke();
        }
        continue;
      }
      const distance = Math.hypot(b.x - a.x, b.y - a.y);
      const dx = (b.x - a.x) / (distance || 1);
      const dy = (b.y - a.y) / (distance || 1);
      const bend = positionsInGroup.get(link);
      const cx = (a.x + b.x) / 2 - dy * bend;
      const cy = (a.y + b.y) / 2 + dx * bend;
      const labelX = (a.x + 2 * cx + b.x) / 4;
      const labelY = (a.y + 2 * cy + b.y) / 4;
      place(link.control, labelX, labelY);
      if (!context || distance < 32) continue;
      const start = Math.atan2(cy - a.y, cx - a.x);
      const end = Math.atan2(b.y - cy, b.x - cx);
      const edgeX = b.x - Math.cos(end) * 15;
      const edgeY = b.y - Math.sin(end) * 15;
      const selected = link.control.getAttribute("aria-pressed") === "true";
      context.strokeStyle = lineColors[link.state];
      context.lineWidth = selected ? 3 : link.primary ? 2 : 1.5;
      context.setLineDash(link.state === "confirmed" ? [] : link.state === "conflict" ? [9, 4, 2, 4] : [5, 5]);
      context.beginPath();
      context.moveTo(a.x + Math.cos(start) * 15, a.y + Math.sin(start) * 15);
      context.quadraticCurveTo(cx, cy, edgeX, edgeY);
      context.stroke();
      context.setLineDash([]);
      context.beginPath();
      context.moveTo(edgeX - Math.cos(end - .54) * 7, edgeY - Math.sin(end - .54) * 7);
      context.lineTo(edgeX, edgeY);
      context.lineTo(edgeX - Math.cos(end + .54) * 7, edgeY - Math.sin(end + .54) * 7);
      context.stroke();
    }
    for (const { id, control } of vertices) {
      const { x, y } = positions.get(id);
      place(control, x, y);
    }
  }

  const insideBoard = (x, y) => ({
    x: Math.max(66, Math.min(width - 66, x)),
    y: Math.max(50, Math.min(height - 63, y)),
  });
  const sortedLayers = [...layers.keys()].sort((a, b) => a - b);
  const spread = Math.max(...[...layers.values()].map(layer => Math.ceil((layer.length - 1) / 2)));
  viewport.arrange = () => {
    const available = viewport.clientWidth;
    if (!available) return;
    vertical = available < 590;
    width = vertical ? Math.max(available, 218 + 196 * spread) : available;
    height = vertical ? Math.max(340, 130 * sortedLayers.length - 14) : Math.max(378, 286 + 176 * spread);
    pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
    board.style.width = width + "px";
    board.style.height = height + "px";
    if (surface.width !== Math.round(width * pixelRatio) || surface.height !== Math.round(height * pixelRatio)) {
      surface.width = Math.round(width * pixelRatio);
      surface.height = Math.round(height * pixelRatio);
    }
    sortedLayers.forEach((layer, index) => {
      const fraction = sortedLayers.length === 1 ? .5 : index / (sortedLayers.length - 1);
      layers.get(layer).forEach((id, lane) => {
        const saved = moved.get(id);
        const branch = Math.ceil(lane / 2) * (lane % 2 ? -1 : 1);
        const x = vertical ? width / 2 + (index % 2 ? 44 : -44) + branch * 94
          : 75 + (width - 150) * fraction;
        const y = vertical ? 65 + (height - 150) * fraction
          : height / 2 + 132 * (.5 - fraction) + branch * 84;
        positions.set(id, insideBoard(saved ? width * saved.x : x, saved ? height * saved.y : y));
      });
    });
    paint();
  };
  function move(id, x, y) {
    const position = insideBoard(x, y);
    positions.set(id, position);
    moved.set(id, { x: position.x / width, y: position.y / height });
    paint();
  }

  for (const link of links) {
    link.control.addEventListener("click", paint);
    board.append(link.control);
  }
  const arrows = { ArrowLeft: [-1, 0], ArrowUp: [0, -1], ArrowRight: [1, 0], ArrowDown: [0, 1] };
  for (const { id, control, draggable } of vertices) {
    board.append(control);
    if (!draggable) continue;
    let drag;
    let ignorePointerClick = false;
    control.setAttribute("aria-keyshortcuts", "ArrowLeft ArrowUp ArrowRight ArrowDown");
    control.addEventListener("pointerdown", event => {
      if (event.button !== 0 || !event.isPrimary || !positions.has(id)) return;
      ignorePointerClick = false;
      const { x, y } = positions.get(id);
      const bounds = board.getBoundingClientRect();
      drag = { pointer: event.pointerId, dx: event.clientX - bounds.left - x,
        dy: event.clientY - bounds.top - y, startX: event.clientX, startY: event.clientY };
      control.setPointerCapture(event.pointerId);
    });
    control.addEventListener("pointermove", event => {
      if (drag?.pointer !== event.pointerId) return;
      if (!ignorePointerClick && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 5) return;
      ignorePointerClick = true;
      control.classList.add("kg-dragging");
      const bounds = board.getBoundingClientRect();
      move(id, event.clientX - bounds.left - drag.dx, event.clientY - bounds.top - drag.dy);
    });
    control.addEventListener("lostpointercapture", () => {
      drag = undefined;
      control.classList.remove("kg-dragging");
    });
    control.addEventListener("click", event => {
      if (ignorePointerClick && event.detail) event.stopImmediatePropagation();
    }, { capture: true });
    control.addEventListener("click", paint);
    control.addEventListener("keydown", event => {
      const direction = arrows[event.key];
      if (!direction || !positions.has(id)) return;
      event.preventDefault();
      const { x, y } = positions.get(id);
      move(id, x + direction[0] * 12, y + direction[1] * 12);
    });
  }
  reset.addEventListener("click", () => {
    moved.clear();
    viewport.arrange();
    viewport.scrollTo(0, 0);
  });
  return section;
}

function renderCrossHospitalEvidence(result, openSource) {
  const graph = result.case_graph ?? {};
  const sources = graphItems(result.sources ?? graph.sources);
  const nodes = new Map(graphItems(graph.nodes).map(node => [node.id, node]));
  const edges = new Map(graphItems(graph.edges).map(edge => [edge.id, edge]));
  const traces = graphItems(graph.traces);
  const findings = new Map();
  for (const finding of [...graphItems(graph.findings), ...graphItems(graph.relay_findings)]) {
    const key = finding.id ?? JSON.stringify([finding.reason, finding.anchor, finding.roles]);
    findings.set(key, finding);
  }
  const matchesEdge = (edge, from, to, relation) => edge?.relation === relation &&
    (relation === "report_based_on_sample"
      ? edge.source === to && edge.target === from
      : edge.source === from && edge.target === to);
  const paths = new Map();
  const addPaths = (entries, cross) => {
    for (const path of graphItems(entries)) {
      const ids = path.node_ids ?? [];
      if (ids.length !== graphStages.length || path.edge_ids?.length !== graphStages.length - 1) continue;
      if (!ids.every((id, index) => nodes.get(id)?.kind === graphStages[index][0])) continue;
      if (!path.edge_ids.every((id, index) => graphState(edges.get(id)?.status) === "confirmed" &&
        matchesEdge(edges.get(id), ids[index], ids[index + 1], graphStages[index][2]))) continue;
      const key = JSON.stringify([ids, path.edge_ids]);
      if (!paths.has(key)) paths.set(key, { ...path, cross });
    }
  };
  if (result.status !== "needs_review") {
    addPaths(graph.cross_hospital_paths ?? graph.paths, true);
    traces.filter(trace => !trace.breakpoints?.length).forEach(trace => addPaths(trace.report_paths, false));
  }
  const choices = [...paths.values()];
  const breaks = traces.flatMap(trace => graphItems(trace.breakpoints));
  const resolveFindings = point => graphItems(point.finding_ids).map(id => findings.get(id)).filter(Boolean);
  const candidateEdges = point => graphItems(point.candidate_edge_ids).map(id => edges.get(id)).filter(Boolean);
  const conflict = [...breaks, ...findings.values(), ...edges.values()].some(item => graphState(item.status) === "conflict");
  const panel = analysisNode("section", null, "kg-panel cross-hospital-evidence");
  panel.setAttribute("aria-label", "病例证据图谱");

  const heading = analysisNode("header", null, "kg-heading");
  const title = analysisNode("div");
  title.append(analysisNode("h3", "病例证据图谱"));
  const verification = result.field_verification?.status ?? graph.document_verification?.status ??
    result.verification_status;
  if (verification) {
    title.append(analysisNode("p", "资料字段核验 · " + (analysisStatuses[verification] ?? "查看核验结果")));
  }
  const statusPill = (label, state) => {
    const tone = analysisNode("span", label, "kg-status");
    tone.dataset.state = state;
    return tone;
  };
  const pathStatus = analysisNode("div", null, "kg-heading-status");
  heading.append(title, pathStatus);
  panel.append(heading);
  if (graph.review_action) panel.append(analysisNode("p", graphActionLabels[graph.review_action], "kg-notice"));

  const versions = analysisNode("ul", null, "kg-versions");
  versions.setAttribute("aria-label", "本次资料版本");
  for (const source of sources) {
    if (source.version) {
      versions.append(analysisNode("li", `${analysisRoles[source.role]?.label ?? source.filename ?? "资料"} · v${source.version}`));
    }
  }
  if (graph.versions?.field_mapping) {
    versions.append(analysisNode("li", "映射 · " + graph.versions.field_mapping));
  }
  if (versions.childElementCount) panel.append(versions);

  if (result.recheck_reason) {
    panel.append(analysisNode("p", graphReasons[result.recheck_reason] ?? "补交资料仍待人工核对。", "kg-notice"));
  }
  if (result.incomplete_sources?.length) {
    panel.append(analysisNode("p", "字段提取待完成 · " + result.incomplete_sources.map(role => analysisRoles[role]?.label ?? role).join("、"), "kg-notice"));
  }
  const layout = analysisNode("div", null, "kg-layout");
  const canvas = analysisNode("div", null, "kg-canvas");
  const details = analysisNode("section", null, "kg-detail");
  details.setAttribute("aria-label", "证据详情");
  details.setAttribute("aria-live", "polite");
  layout.append(canvas, details);
  panel.append(layout);
  const flow = analysisNode("div");
  const extra = analysisNode("div", null, "kg-extra");
  const checkList = analysisNode("div", null, "kg-checks");

  let active;
  function pick(control, { title: label, note, evidence = [], state }) {
    active?.setAttribute("aria-pressed", "false");
    active = control;
    control?.setAttribute("aria-pressed", "true");
    details.replaceChildren(analysisNode("h4", label));
    if (state) details.append(statusPill(graphStatuses[state], state));
    if (note) details.append(analysisNode("p", note));
    const cards = graphEvidenceCards(evidence, sources, openSource);
    details.append(cards.childElementCount ? cards : analysisNode("p", "当前步骤没有可打开的原件证据。", "kg-muted"));
  }

  const selectables = new Map();
  function controlFor(label, css, info) {
    const control = analysisButton(label, css);
    control.setAttribute("aria-pressed", "false");
    control.addEventListener("click", () => pick(control, info));
    selectables.set(control, info);
    return control;
  }

  function nodeControl(node) {
    const kind = graphKinds[node.kind] ?? "病例资料";
    const number = graphNodeNumber(node);
    const title = kind + " " + number;
    const related = [...edges.values()].filter(edge => edge.source === node.id || edge.target === node.id);
    const evidence = [...graphItems(node.observations), ...related.flatMap(edge => graphItems(edge.evidence))];
    const note = [node.issuing_org ?? "机构待确认", node.scope ? "病理号 " + node.scope : null].filter(Boolean).join(" · ");
    const control = controlFor(null, "kg-node", { title, note, evidence });
    control.dataset.kind = node.kind;
    control.setAttribute("aria-label", [title, node.issuing_org ?? "机构待确认"].join(" "));
    control.append(graphNodeDecoration(kind, number));
    return control;
  }

  function graphNodeDecoration(kind, number) {
    const decoration = analysisNode("span", null, "kg-node-marker");
    decoration.setAttribute("aria-hidden", "true");
    const label = analysisNode("span", null, "kg-node-label");
    label.append(analysisNode("strong", number), analysisNode("small", kind));
    decoration.append(analysisNode("span", null, "kg-node-dot"), label);
    return decoration;
  }

  function relationControl(label, state, title, note, evidence) {
    const control = controlFor(label, "kg-link", { title, state, note, evidence });
    control.dataset.state = state;
    control.setAttribute("aria-label", `${title.replace(" · ", "，")}，${graphStatuses[state]}`);
    if (state !== "confirmed") control.append(analysisNode("small", graphStatuses[state]));
    return control;
  }

  function edgeControl(index, edge, from, to, cross) {
    const [, , relation, transition] = graphStages[index];
    const point = breaks.find(item => item.relation === relation &&
      (!from || !item.node_ids?.length || item.node_ids.at(-1) === from));
    const attached = point ? resolveFindings(point) : [...findings.values()].filter(item =>
      item.relation === relation && (!item.anchor || item.anchor === from));
    const candidates = point ? candidateEdges(point) : [];
    const originalMismatch = index === 0 && result.recheck_reason === "original_slide_not_matched";
    const state = originalMismatch ? "needs_review" : graphState(edge?.status ?? point?.status ?? attached[0]?.status);
    const fromNode = nodes.get(from);
    const toNode = nodes.get(to);
    const crossEdge = index === 0 && (cross || fromNode?.issuing_org && toNode?.issuing_org && fromNode.issuing_org !== toNode.issuing_org);
    const name = crossEdge ? "跨院交接" : graphRelationLabels[relation];
    const label = edge ? name : point || attached.length ? `${name}断点` : `待核对${name}`;
    const reason = originalMismatch ? result.recheck_reason
      : attached.find(item => item.reason)?.reason ?? edge?.reason ?? point?.reason;
    const note = state === "confirmed" ? undefined : graphReasons[reason] ?? graphReasons.missing_evidence;
    const evidence = [...graphItems(edge?.evidence), ...attached.flatMap(item => graphItems(item.evidence)),
      ...candidates.flatMap(item => graphItems(item.evidence))];
    return relationControl(label, state, `${transition} · ${label}`, note, evidence);
  }

  const finds = [...findings.values()].filter(item => item.status !== "confirmed");
  if (finds.length) {
    checkList.append(analysisNode("h4", "待核对事项"));
    for (const item of finds) {
      const roles = graphItems(item.roles).map(role => analysisRoles[role]?.label ?? role).join("、");
      const state = graphState(item.status);
      const reason = graphReasons[item.reason] ?? verificationReasons[item.reason] ?? "对应关系待人工核对。";
      const control = controlFor(null, "kg-check", { title: roles || "核对证据", state, note: reason,
        evidence: graphItems(item.evidence) });
      control.append(statusPill(graphStatuses[state], state), analysisNode("span", [roles, reason].filter(Boolean).join(" · ")));
      checkList.append(control);
    }
  }
  const fixedSelections = new Map(selectables);

  function renderPath(path) {
    flow.replaceChildren();
    extra.replaceChildren();
    selectables.clear();
    for (const [control, info] of fixedSelections) selectables.set(control, info);
    const state = path ? "confirmed" : conflict ? "conflict" : "needs_review";
    pathStatus.replaceChildren(statusPill(path
      ? (path.cross ? "跨院路径已证实" : "同院路径已证实")
      : conflict ? "关系冲突" : "链路待核对", state));

    const seed = breaks.filter(item => item.node_ids?.length)
      .sort((first, second) => second.node_ids.length - first.node_ids.length)[0]?.node_ids ?? [];
    const picks = graphStages.map(([kind], index) => {
      if (path) return nodes.get(path.node_ids[index]);
      const matchingSeed = seed.map(id => nodes.get(id)).find(node => node?.kind === kind);
      return matchingSeed ?? [...nodes.values()].find(node => node.kind === kind);
    });
    let initial;
    let firstBreak;
    const vertices = [];
    const links = [];
    const usedNodes = new Set(picks.filter(Boolean).map(node => node.id));
    const usedEdges = new Set();
    const stageIds = picks.map((node, index) => node?.id ?? Symbol(graphStages[index][0]));
    if (nodes.size) {
      picks.forEach((node, index) => {
        if (index) {
          const from = picks[index - 1]?.id;
          const to = node?.id;
          const relation = graphStages[index - 1][2];
          const edge = path ? edges.get(path.edge_ids[index - 1])
            : [...edges.values()].find(item => matchesEdge(item, from, to, relation));
          if (edge) usedEdges.add(edge.id);
          const control = edgeControl(index - 1, edge, from, to, path?.cross);
          if (control.dataset.state !== "confirmed") firstBreak ??= control;
          links.push({ from: stageIds[index - 1], to: stageIds[index],
            control, state: control.dataset.state, primary: true });
        }
        if (node) {
          const control = nodeControl(node);
          vertices.push({ id: node.id, layer: index, control, draggable: true });
          initial ??= control;
        } else {
          const empty = analysisNode("div", null, "kg-node kg-node-empty");
          empty.setAttribute("aria-label", `${graphStages[index][1]}待确认`);
          empty.append(graphNodeDecoration(graphStages[index][1], "待确认"));
          vertices.push({ id: stageIds[index], layer: index, control: empty });
        }
      });
      for (const node of nodes.values()) {
        if (usedNodes.has(node.id)) continue;
        const stage = graphStages.findIndex(([kind]) => node.kind === kind);
        vertices.push({ id: node.id, layer: stage < 0 ? graphStages.length : stage,
          control: nodeControl(node), draggable: true });
      }
    } else {
      flow.append(analysisNode("p", "当前资料未生成可展示的节点。请查看核对事项或选择对应资料版本。", "kg-empty"));
    }
    const unresolved = [];
    for (const edge of edges.values()) {
      if (usedEdges.has(edge.id)) continue;
      const state = graphState(edge.status);
      const origin = nodes.get(edge.source);
      const target = nodes.get(edge.target);
      const label = graphRelationLabels[edge.relation] ?? "资料关联";
      const title = [origin, target].map(node =>
        node ? `${graphKinds[node.kind] ?? "资料"} ${graphNodeNumber(node)}` : "资料待识别").join(" → ");
      const note = graphReasons[edge.reason];
      const evidence = graphItems(edge.evidence);
      if (origin && target) {
        const control = relationControl(label, state, `${title} · ${label}`, note, evidence);
        links.push({ from: edge.source, to: edge.target, control, state });
      } else {
        const control = controlFor(null, "kg-check", { title, state, evidence, note });
        control.append(statusPill(graphStatuses[state], state), analysisNode("span", title));
        unresolved.push(control);
      }
    }
    if (vertices.length) flow.append(renderEvidenceGraphCanvas(vertices, links));
    if (unresolved.length) extra.append(analysisNode("h4", "未定位节点的关系"), ...unresolved);
    initial = (!path && firstBreak) || initial || checkList.querySelector("button") || extra.querySelector("button");
    if (initial) pick(initial, selectables.get(initial));
    else pick(null, { title: "等待资料", note: "补充带有对应编号和原件位置的资料，再重新核验。" });
  }

  if (choices.length > 1) {
    const picker = analysisNode("label", "追溯路径", "kg-path-picker");
    const select = analysisNode("select");
    choices.forEach((path, index) => {
      const from = nodes.get(path.node_ids[0]);
      const to = nodes.get(path.node_ids.at(-1));
      select.append(new Option(`${graphNodeNumber(from)} → ${graphNodeNumber(to)}${path.cross ? "（跨院）" : ""}`, index));
    });
    select.addEventListener("change", () => renderPath(choices[Number(select.value)]));
    picker.append(select);
    canvas.append(picker);
  }
  canvas.append(flow, extra, checkList);
  if (graph.supplement?.requested?.length) {
    const suggestions = analysisNode("div", null, "kg-suggestions");
    suggestions.append(analysisNode("h4", graph.supplement.title ?? "补充证据"));
    for (const item of graph.supplement.requested) suggestions.append(analysisNode("p", item.instruction));
    panel.append(suggestions);
  }
  for (const standard of result.nexent?.standards ?? []) {
    const citation = analysisNode("details", null, "analysis-standard-citation");
    citation.append(analysisNode("summary", "规范依据 · " + standard.title),
      analysisNode("p", standard.source + " · " + standard.section),
      analysisNode("p", standard.interpretation),
      analysisNode("p", "本系统复核规则 · " + standard.application));
    const link = analysisNode("a", "查看原始出处", "btn text");
    link.href = standard.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    citation.append(link);
    panel.append(citation);
  }
  if (!paths.length) {
    panel.append(analysisNode("p", result.recheck_reason === "original_slide_not_matched"
      ? "补交资料对应的切片与原标签不同，仍待核对。"
      : "仍待核对。需要能把接收院切片追溯到原院蜡块、样本和报告的证据。"));
  }
  renderPath(choices[0]);
  return panel;
}

function renderPublicRegistrationGraph(evidence, report, slide) {
  const claims = evidence.claims;
  const panel = analysisNode("section", null, "kg-panel");
  panel.setAttribute("aria-label", "GDC 公开登记图谱");
  panel.append(analysisNode("h3", "GDC 公开登记图谱"));
  const details = analysisNode("section", null, "kg-detail");
  details.setAttribute("aria-live", "polite");
  details.setAttribute("aria-label", "GDC 登记证据");
  const citation = () => {
    const link = analysisNode("a", "查看 GDC 原始登记", "btn text");
    link.href = evidence.registration_source;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  };
  let selected;
  const select = (control, title, description, actions = []) => {
    selected?.setAttribute("aria-pressed", "false");
    selected = control;
    selected.setAttribute("aria-pressed", "true");
    details.replaceChildren(analysisNode("h4", title), analysisNode("p", description), ...actions, citation());
  };
  const entries = [
    ["report", "病理报告", claims.case_code, "已归档 GDC 的报告 PDF。", report,
      claims.report_pages.map(page => [`查看报告 · 第 ${page} 页`, { kind: "pdf_page", page }])],
    ["sample", "共享样本", claims.sample_code, "报告和切片在 GDC 登记中关联到同一样本。"],
    ["portion", "组织材料", claims.portion_code, "这是 GDC 的组织材料编号。"],
    ["slide", "数字切片", claims.slide_code, "预览为 GDC 提供的已归档切片图。", slide,
      [["查看切片原图", { kind: "whole_file" }]]],
  ];
  const vertices = entries.map(([id, label, number, description, source, files = []], layer) => {
    const control = analysisButton(null, "kg-node");
    control.dataset.kind = id;
    control.title = number;
    control.setAttribute("aria-label", label + " " + number);
    control.setAttribute("aria-pressed", "false");
    const marker = analysisNode("span", null, "kg-node-marker");
    marker.append(analysisNode("span", null, "kg-node-dot"));
    const caption = analysisNode("span", null, "kg-node-label");
    const shortNumber = number.startsWith(claims.case_code + "-") ? number.slice(claims.case_code.length + 1) : number;
    caption.append(analysisNode("strong", shortNumber), analysisNode("small", label));
    control.append(marker, caption);
    control.addEventListener("click", () => {
      const actions = files.map(([text, locator]) => {
        const open = analysisButton(text);
        open.addEventListener("click", () => openDoctorGraphSource(source, locator, open));
        return open;
      });
      select(control, label + " · " + number, description, actions);
    });
    return { id, layer, control, draggable: true };
  });
  const status = evidence.barcode_status === "conflict" ? "conflict" : "confirmed";
  const relations = [
    ["report", "sample", "报告登记", "报告文件在 GDC 中登记关联此样本。", "confirmed"],
    ["sample", "portion", "材料登记", "该组织材料列在此样本下。", "confirmed"],
    ["portion", "slide", "切片登记", status === "conflict"
      ? "GDC 登记了这对材料和切片，但两者编号的对应段有差异，需要核对原件。"
      : "GDC 登记了这对材料和切片，编号对应段一致。", status],
  ];
  const links = relations.map(([from, to, label, description, state]) => {
    const control = analysisButton(label, "kg-link");
    control.dataset.state = state;
    control.setAttribute("aria-pressed", "false");
    if (state === "conflict") control.append(analysisNode("small", "编号有差异"));
    control.addEventListener("click", () => select(control, label, description));
    return { from, to, control, state, primary: true };
  });
  panel.append(renderEvidenceGraphCanvas(vertices, links), details);
  if (status === "conflict") links.at(-1).control.click();
  else vertices[0].control.click();
  return panel;
}

function renderOntologyImpact(impact, title) {
  const panel = analysisNode("section", null, "analysis-recommendation");
  panel.append(analysisNode("h4", title));
  panel.append(analysisNode("p", "同一批原件与提取版本 · " + impact.before.relay_input_sha256.slice(0, 12), "analysis-hint"));
  panel.append(analysisNode("p", `${graphActionLabels[impact.before_action]} → ${graphActionLabels[impact.after_action]}`));
  panel.append(analysisNode("p", `完整路径 ${impact.before_path_count} → ${impact.after_path_count} · 新增关系 ${impact.added.length} · 移除关系 ${impact.removed.length} · 变更关系 ${impact.changed.length}`));
  return panel;
}

function documentAnalysisPanel(path, { request, list, openSource, canExtract, documentLabel, loadNames,
  onSupplement, onGraphSupplement, canCompare = false, canUseNexent = false }) {
  const section = analysisNode("section", null, "panel surface detail-surface analysis-panel");
  section.append(analysisNode("h2", "资料核验"),
    analysisNode("p", "选择要核对的资料版本，查看出具机构、病理号、蜡块号和切片号，以及它们在原件中的位置。", "analysis-hint"));
  const setup = analysisButton("选择资料");
  const config = analysisNode("div");
  config.setAttribute("aria-live", "polite");
  section.append(setup, config);
  setup.addEventListener("click", async () => {
    setup.disabled = true;
    config.textContent = "正在读取归档资料…";
    try {
      const documents = await list(path + "/documents");
      if (!documents.length) {
        config.textContent = "病例还没有归档资料。";
        return;
      }
      const names = loadNames ? await loadNames(documents) : new Map();
      const form = analysisNode("form", null, "analysis-form");
      const selections = analysisNode("div", null, "analysis-grid");
      const result = analysisNode("div", null, "analysis-result");
      result.setAttribute("aria-live", "polite");
      const submit = analysisNode("button", "核验所选资料", "btn primary");
      submit.type = "submit";
      const language = analysisNode("select");
      language.append(new Option("中英文混排", "ch"), new Option("英文", "en"));
      const languageLabel = analysisNode("label", "识别语言");
      languageLabel.append(language);
      const controls = analysisNode("div", null, "analysis-actions");
      const mappingVersion = analysisNode("input");
      mappingVersion.placeholder = "留空使用当前版本";
      mappingVersion.maxLength = 80;
      if (canExtract) controls.append(languageLabel);
      controls.append(submit);
      if (canUseNexent) {
        const ai = analysisNode("button", "用 Nexent 核验", "btn");
        ai.type = "submit";
        ai.dataset.nexent = "true";
        controls.append(ai);
        const versionLabel = analysisNode("label", "映射版本 ");
        versionLabel.append(mappingVersion);
        controls.append(versionLabel);
      }
      const compareControls = analysisNode("div", null, "analysis-actions");
      const pin = analysisButton("设为对照");
      const clear = analysisButton("清除对照", "btn text");
      const compareStatus = analysisNode("p", null, "analysis-hint");
      compareStatus.setAttribute("role", "status");
      compareControls.append(pin, clear, compareStatus);
      let baseline;
      let currentResult;
      function updateComparisonControls() {
        pin.hidden = !currentResult || currentResult === baseline;
        clear.hidden = !baseline;
        compareStatus.textContent = baseline ? "已设为对照。调整资料或版本后重新核验即可比较。" : "";
      }
      function invalidateResult() {
        currentResult = undefined;
        result.replaceChildren();
        updateComparisonControls();
      }
      function displayVerification(data, sources) {
        currentResult = data;
        result.replaceChildren(renderVerification(data, sources, openSource, onSupplement));
        if (data.case_graph) {
          const graphPanel = renderCrossHospitalEvidence(data, openSource);
          const versions = data.case_graph.versions;
          const partialMapping = data.case_graph.mapping_candidates?.some(item => item.status === "proposed");
          if (onGraphSupplement && !mappingVersion.value.trim() && data.case_graph.supplement && !data.sources.some(source => source.is_latest === false)) {
            const action = analysisButton("发起跨院补件", "btn primary");
            action.addEventListener("click", () => onGraphSupplement(action, data.sources));
            graphPanel.append(action);
          }
          result.prepend(graphPanel);
          if (canUseNexent) {
            graphPanel.append(analysisNode("p", "映射版本 · " + versions.field_mapping, "analysis-hint"));
            if (data.mapping_diff && data.mapping_diff.before.field_mapping !== versions.field_mapping) {
              graphPanel.append(renderOntologyImpact(data.mapping_diff, "发布版本对比"));
            }
            for (const candidate of data.case_graph.mapping_candidates ?? []) {
              const block = analysisNode("div", null, "analysis-evidence");
              const details = analysisNode("div");
              const field = {origin_org: "来源机构", origin_accession: "原病理号", origin_block: "原蜡块号",
                receiving_org: "接收机构", receiving_accession: "接收病理号",
                receiving_slide: "接收切片号", transfer_ref: "交接单号"}[candidate.suggested_field];
              details.append(analysisNode("strong", candidate.header + " → " + field),
                analysisNode("small", [candidate.status === "proposed" ? "待审核" : "已发布",
                  candidate.standard?.element].filter(Boolean).join(" · ")));
              for (const ref of candidate.evidence) {
                const original = data.sources.find(item => item.document_id === ref.document_id);
                const open = analysisButton("查看表头 · " + ref.cell, "btn text");
                open.addEventListener("click", () => openSource(original, ref.locator));
                details.append(open);
              }
              block.append(details);
              if (candidate.status === "proposed") {
                const preview = analysisButton("预演映射影响");
                preview.addEventListener("click", async () => {
                  preview.disabled = true;
                  try {
                    const check = await request(path + "/document-verifications", {method: "POST",
                      body: {sources: data.sources.map(({role, document_id, version}) => ({role, document_id, version}))}},
                      {mapping_version: versions.field_mapping, preview_header: candidate.header});
                    if (block.isConnected) details.append(renderOntologyImpact(check.mapping_preview, "审核前预演"));
                  } catch (error) {
                    details.append(analysisNode("p", error.message, "analysis-hint"));
                  } finally {
                    preview.remove();
                  }
                });
                block.append(preview);
              }
              graphPanel.append(block);
            }
            if (partialMapping) graphPanel.append(analysisNode("p", "如缺口来自新表头，可预演后交由管理员审核。", "analysis-hint"));
          }
        }
        if (baseline && baseline !== data) result.prepend(renderVerificationComparison(baseline, data, openSource));
        updateComparisonControls();
      }
      pin.addEventListener("click", () => {
        if (!currentResult) return;
        baseline = currentResult;
        displayVerification(currentResult, currentResult.sources);
      });
      mappingVersion.addEventListener("input", invalidateResult);
      clear.addEventListener("click", () => {
        baseline = undefined;
        if (currentResult) displayVerification(currentResult, currentResult.sources);
        else updateComparisonControls();
      });
      updateComparisonControls();
      const slots = [];
      const versions = new Map();
      for (const [role, definition] of Object.entries(analysisRoles)) {
        const card = analysisNode("section", null, "analysis-source");
        const docSelect = analysisNode("select");
        docSelect.setAttribute("aria-label", definition.label + "资料");
        docSelect.append(new Option("请选择 " + definition.extensions.join(" / "), ""));
        for (const doc of documents) {
          const label = [names.get(doc.id) ?? documentLabel(doc), doc.source_hospital, doc.sample_number, doc.examination_date].filter(Boolean).join(" · ");
          docSelect.append(new Option(label, doc.id));
        }
        const versionSelect = analysisNode("select");
        versionSelect.setAttribute("aria-label", definition.label + "版本");
        versionSelect.disabled = true;
        const read = analysisButton("查看提取结果");
        const extract = analysisButton("提取字段");
        read.disabled = extract.disabled = true;
        const feedback = analysisNode("p", null, "analysis-hint");
        feedback.setAttribute("role", "status");
        const slot = { role, docSelect, versionSelect, loading: false };
        slots.push(slot);
        const row = analysisNode("div", null, "analysis-actions");
        row.append(read);
        if (canExtract) row.append(extract);
        card.append(analysisNode("h3", definition.label), docSelect, versionSelect, row, feedback);
        selections.append(card);

        function chosen() {
          return { role, document_id: docSelect.value, version: Number(versionSelect.value),
            filename: versionSelect.selectedOptions[0]?.dataset.filename };
        }
        slot.chosen = chosen;
        docSelect.addEventListener("change", async () => {
          const id = docSelect.value;
          const revision = Symbol();
          slot.revision = revision;
          slot.loading = Boolean(id);
          invalidateResult();
          versionSelect.replaceChildren();
          versionSelect.disabled = read.disabled = extract.disabled = true;
          feedback.textContent = "";
          if (!id) return;
          feedback.textContent = "正在读取版本…";
          if (!versions.has(id)) {
            versions.set(id, list(path + "/documents/" + id + "/versions").catch(error => {
              versions.delete(id);
              throw error;
            }));
          }
          try {
            const items = await versions.get(id);
            if (slot.revision !== revision) return;
            for (const item of items.filter(item => definition.extensions.some(ext => item.filename.toLowerCase().endsWith(ext)))
                .sort((left, right) => right.version - left.version)) {
              const option = new Option("v" + item.version + " · " + item.filename, item.version);
              option.dataset.filename = item.filename;
              versionSelect.append(option);
            }
            const available = versionSelect.options.length > 0;
            versionSelect.disabled = read.disabled = extract.disabled = !available;
            feedback.textContent = available ? "" : "此资料没有适用版本。";
          } catch (error) {
            if (slot.revision === revision) {
              feedback.textContent = error.message;
              docSelect.value = "";
            }
          } finally {
            if (slot.revision === revision) slot.loading = false;
          }
        });
        versionSelect.addEventListener("change", () => { invalidateResult(); feedback.textContent = ""; });

        async function extraction(method) {
          if (form.dataset.busy === "true") return;
          form.dataset.busy = "true";
          submit.disabled = true;
          const source = chosen();
          docSelect.disabled = versionSelect.disabled = read.disabled = extract.disabled = true;
          feedback.textContent = method === "POST" ? "正在提取，请等待…" : "正在读取…";
          invalidateResult();
          try {
            const endpoint = path + "/documents/" + source.document_id + "/versions/" + source.version + "/extraction";
            const data = await request(endpoint, method === "POST" ? { method, body: { language: language.value } } : undefined);
            feedback.textContent = "已读取版本 " + source.version + " 的结果。";
            result.replaceChildren(analysisNode("h3", source.filename), renderExtraction(data, source, openSource));
          } catch (error) {
            feedback.textContent = error.status === 404 && method === "GET" ? "此版本尚未提取或已无权访问。" : error.message;
          } finally {
            docSelect.disabled = versionSelect.disabled = read.disabled = extract.disabled = false;
            submit.disabled = false;
            delete form.dataset.busy;
          }
        }
        read.addEventListener("click", () => void extraction("GET"));
        extract.addEventListener("click", () => void extraction("POST"));
      }
      form.append(selections, controls);
      if (canCompare) form.append(compareControls);
      form.append(result);
      config.replaceChildren(form);
      setup.remove();
      form.addEventListener("submit", async event => {
        event.preventDefault();
        const sources = slots.map(slot => slot.chosen()).filter(item => item.version);
        if (!sources.length || slots.some(slot => slot.loading || (slot.docSelect.value && !slot.versionSelect.value))) {
          result.textContent = "请选择适用的资料及版本，再开始核验。";
          return;
        }
        if (new Set(sources.map(item => item.document_id)).size !== sources.length) {
          result.textContent = "同一份资料只能用于一个核验角色。";
          return;
        }
        // Preserve the exact set of versions shown with this response.
        const fieldset = [...form.querySelectorAll("input, select, button")].filter(element => !element.disabled);
        fieldset.forEach(element => { element.disabled = true; });
        invalidateResult();
        const useNexent = event.submitter?.dataset.nexent === "true";
        result.textContent = useNexent ? "Nexent 正在查询核验依据…" : "正在核验所选版本…";
        try {
          const body = { sources: sources.map(({ role, document_id, version }) => ({ role, document_id, version })) };
          const query = { include_graph: true };
          if (mappingVersion.value.trim()) query.mapping_version = mappingVersion.value.trim();
          else if (canUseNexent) query.compare_mappings = true;
          const data = await request(path + "/document-verifications" + (useNexent ? "/agent" : ""),
            { method: "POST", body }, query);
          displayVerification(data, sources);
        } catch (error) {
          result.textContent = typeof error.detail === "string" ? error.detail : error.message;
        } finally {
          fieldset.forEach(element => { element.disabled = false; });
        }
      });
    } catch (error) {
      config.textContent = error.message;
    } finally {
      setup.disabled = false;
    }
  });
  return section;
}

function slideQualityPanel(path, { request, list, openSource, documentLabel, loadNames }) {
  const section = analysisNode("section", null, "panel surface detail-surface analysis-panel slide-quality-panel");
  section.append(analysisNode("h2", "切片图像质检"),
    analysisNode("p", "检查已归档 PNG/JPG 局部图中的组织覆盖和疑似失焦区域。结果用于资料质量核对，不判断疾病。", "analysis-hint"));
  const setup = analysisButton("选择切片图像");
  const config = analysisNode("div");
  config.setAttribute("aria-live", "polite");
  section.append(setup, config);
  const artifacts = new Set();
  const releaseArtifacts = () => {
    for (const url of artifacts) URL.revokeObjectURL(url);
    artifacts.clear();
  };
  const observer = new MutationObserver(() => {
    if (section.isConnected) return;
    releaseArtifacts();
    observer.disconnect();
  });
  observer.observe(document.body, { childList: true, subtree: true });
  setup.addEventListener("click", async () => {
    setup.disabled = true;
    config.textContent = "正在读取病例中的切片图像…";
    try {
      const documents = await list(path + "/documents");
      const displayNames = loadNames ? await loadNames(documents) : new Map();
      const candidates = documents.filter(item => item.document_type === "slide_image");
      if (!candidates.length) {
        config.textContent = "病例中还没有归档切片图像。请先上传 PNG/JPG 局部图。";
        return;
      }
      const form = analysisNode("div", null, "slide-quality-form");
      const documentSelect = analysisNode("select");
      documentSelect.setAttribute("aria-label", "选择切片图像");
      documentSelect.append(new Option("请选择 PNG/JPG 切片图", ""));
      for (const item of candidates) {
        documentSelect.append(new Option([displayNames.get(item.id) ?? documentLabel(item), item.source_hospital,
          item.sample_number].filter(Boolean).join(" · "), item.id));
      }
      const versionSelect = analysisNode("select");
      versionSelect.setAttribute("aria-label", "选择资料版本");
      versionSelect.disabled = true;
      const scaleSelect = analysisNode("select");
      scaleSelect.setAttribute("aria-label", "图像分辨率来源");
      scaleSelect.append(new Option("分辨率来源未知", "unknown"),
        new Option("原始分辨率局部图", "original"), new Option("由原图缩小", "downsampled"));
      const run = analysisButton("执行图像质检", "btn primary");
      const status = analysisNode("p", null, "analysis-hint");
      status.setAttribute("role", "status");
      const result = analysisNode("div", null, "slide-quality-result");
      form.append(documentSelect, versionSelect, scaleSelect, run, status, result);
      config.replaceChildren(form);
      const versionsByDocument = new Map();
      let revision = 0;
      documentSelect.addEventListener("change", async () => {
        const current = ++revision;
        versionSelect.replaceChildren();
        versionSelect.disabled = true;
        run.disabled = true;
        status.textContent = "";
        result.replaceChildren();
        const selected = candidates.find(item => item.id === documentSelect.value);
        if (!selected) return;
        const extension = name => /\.(png|jpe?g)$/i.test(name);
        status.textContent = "正在读取图像版本…";
        try {
          if (!versionsByDocument.has(selected.id)) {
            versionsByDocument.set(selected.id, list(path + "/documents/" + encodeURIComponent(selected.id) + "/versions"));
          }
          const versions = await versionsByDocument.get(selected.id);
          if (current !== revision) return;
          for (const item of versions.filter(item => extension(item.filename)).sort((a, b) => b.version - a.version)) {
            versionSelect.append(new Option(`v${item.version} · ${item.filename}`, String(item.version)));
          }
          versionSelect.disabled = versionSelect.options.length === 0;
          run.disabled = versionSelect.disabled;
          status.textContent = versionSelect.disabled ? "没有可质检的 PNG/JPG 版本。" : "请选择分辨率来源后执行质检。";
        } catch (error) {
          if (current === revision) status.textContent = error.message;
        }
      });
      run.disabled = true;
      run.addEventListener("click", async () => {
        const selected = candidates.find(item => item.id === documentSelect.value);
        const version = Number(versionSelect.value);
        if (!selected || !version || run.disabled) return;
        const selectedRevision = ++revision;
        const currentScale = scaleSelect.value;
        const endpoint = `${path}/documents/${encodeURIComponent(selected.id)}/versions/${version}/slide-quality`;
        run.disabled = documentSelect.disabled = versionSelect.disabled = scaleSelect.disabled = true;
        result.replaceChildren();
        status.textContent = "正在检查组织覆盖和局部清晰度…";
        releaseArtifacts();
        try {
          const data = await request(endpoint, { method: "POST" }, { scale: currentScale });
          if (!section.isConnected || selectedRevision !== revision) return;
          renderSlideQualityResult(data, source => openSource(source, { kind: "whole_file" }),
            async artifact => {
              const blob = await request(endpoint + "/artifacts/" + artifact, { binary: true }, { scale: currentScale });
              if (!section.isConnected || selectedRevision !== revision) return null;
              const url = URL.createObjectURL(blob);
              artifacts.add(url);
              return url;
            }, result, status, {
              document_id: selected.id, version, filename: versionSelect.selectedOptions[0]?.textContent,
            });
        } catch (error) {
          if (section.isConnected && selectedRevision === revision) status.textContent = error.message;
        } finally {
          if (section.isConnected && selectedRevision === revision) {
            run.disabled = documentSelect.disabled = versionSelect.disabled = scaleSelect.disabled = false;
          }
        }
      });
    } catch (error) {
      config.textContent = error.message;
    } finally {
      setup.disabled = false;
    }
  });
  return section;
}

async function renderSlideQualityResult(data, openSource, loadArtifact, root, status, source) {
  const labels = {
    ok: "未发现超过当前阈值的质量问题", suspected_blank: "疑似空白或近乎空白",
    insufficient_resolution: "图像分辨率不足以评估清晰度", insufficient_tissue_coverage: "组织覆盖范围偏少",
    insufficient_effective_tissue: "可判定的组织不足", suspected_defocus: "发现疑似失焦区域",
    read_failed: "图像无法读取", version_mismatch: "文件版本校验失败",
  };
  const formatPercent = value => Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "未计算";
  root.replaceChildren();
  status.textContent = `${labels[data.status] ?? data.status} · ${data.width ?? "—"} × ${data.height ?? "—"} px · 分辨率来源 ${data.source_scale}`;
  const summary = analysisNode("div", null, "slide-quality-summary");
  for (const [label, value] of [
    ["组织覆盖", formatPercent(data.tissue_fraction)],
    ["可评估组织", formatPercent(data.checked_tissue_fraction)],
    ["疑似失焦", formatPercent(data.suspected_defocus_fraction)],
  ]) {
    const metric = analysisNode("div", null, "slide-quality-metric");
    metric.append(analysisNode("span", label), analysisNode("strong", value));
    summary.append(metric);
  }
  root.append(summary);
  if (data.findings?.length) {
    const findings = analysisNode("ul", null, "slide-quality-findings");
    for (const finding of data.findings) findings.append(analysisNode("li", finding.recommendation));
    root.append(findings);
  }
  const images = analysisNode("div", null, "slide-quality-images");
  root.append(images);
  const names = ["overlay", "focus_score_map"];
  for (const [artifact, title] of [["overlay", "组织与疑似失焦标记"], ["focus_score_map", "局部清晰度分布"]]) {
    if (!data.artifacts?.[artifact]) continue;
    try {
      const url = await loadArtifact(artifact);
      if (!url || !root.isConnected) continue;
      const figure = analysisNode("figure", null, "slide-quality-artifact");
      const image = new Image();
      image.src = url;
      image.alt = title;
      const caption = analysisNode("figcaption", title);
      const open = analysisButton("打开原图", "btn text");
      open.addEventListener("click", () => openSource(source));
      figure.append(image, caption, open);
      images.append(figure);
    } catch {
      if (root.isConnected) images.append(analysisNode("p", `${title}暂时无法读取。`, "analysis-hint"));
    }
  }
  if (!names.some(name => data.artifacts?.[name])) root.append(analysisNode("p", "本次没有生成可展示的质检图。", "analysis-hint"));
}

function markAnalysisImage(image, bbox) {
  if (!Array.isArray(bbox) || bbox.length !== 4 || bbox.some(value => !Number.isFinite(value))) return;
  const [x, y, width, height] = bbox;
  const [left, top, right, bottom] = [x, y, x + width, y + height].map(value => Math.max(0, Math.min(1, value)));
  if (right <= left || bottom <= top) return;
  const wrap = analysisNode("div", null, "analysis-image");
  const mark = analysisNode("span", null, "analysis-image-mark");
  mark.setAttribute("aria-hidden", "true");
  mark.style.left = left * 100 + "%";
  mark.style.top = top * 100 + "%";
  mark.style.width = (right - left) * 100 + "%";
  mark.style.height = (bottom - top) * 100 + "%";
  image.replaceWith(wrap);
  wrap.append(image, mark);
}
