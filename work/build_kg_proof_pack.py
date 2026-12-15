"""Build a source-linked knowledge-graph evidence package from existing artifacts."""

from __future__ import annotations

import csv
import hashlib
import html
import importlib.util
import json
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/知识图谱成果证明"
GRAPH_EVAL_DIR = ROOT / "outputs/跨院本体映射评测"
GRAPH_FIXTURE = GRAPH_EVAL_DIR / "fixtures.json"
GRAPH_RESULTS = GRAPH_EVAL_DIR / "results.json"
GRAPH_BEFORE = GRAPH_EVAL_DIR / "results-before.json"
RELEASE_RESULT = ROOT / "work/ontology-evolution-result.json"
RELEASE_LOG = ROOT / "work/ontology-evolution-replay.log"
CASE_DIR = ROOT / "outputs/跨院完整链路内部验收"
CASE_OUTER = json.loads((CASE_DIR / "case-graph-result.json").read_text(encoding="utf-8"))
CASE_RESULT = CASE_OUTER["result"]
CASE_GRAPH = CASE_RESULT["case_graph"]
FHIR = "https://hl7.org/fhir/R4/"

pdfmetrics.registerFont(TTFont("KgProofChinese", "C:/Windows/Fonts/msyh.ttc", subfontIndex=0))


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate_published_alias(fixture, release):
    spec = importlib.util.spec_from_file_location("relay_mapping_eval", GRAPH_EVAL_DIR / "evaluate.py")
    evaluator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(evaluator)
    candidate = release["candidate"]
    old = evaluator.ReviewedMapping(release["before"]["version"])
    new = evaluator.ReviewedMapping(release["after"]["version"], {
        evaluator.header_key(candidate["header"]): {"field": candidate["suggested_field"]},
    })
    rows = []
    for case in fixture["synthetic_cases"]:
        blocks = evaluator.table_blocks(case)
        case_id = evaluator.document_id(1000 + int(case["id"][1:]))
        assets = evaluator.extraction_inputs(case, evaluator.capture_handover_rows(blocks))
        expected = evaluator.expected_paths(case)
        before = evaluator.build_relay_graph(case_id, assets, mapping=old)
        after = evaluator.build_relay_graph(case_id, assets, mapping=new)
        comparison = evaluator.graph_score(before, expected), evaluator.graph_score(after, expected)
        assert comparison[0]["extraction_sha256"] == comparison[1]["extraction_sha256"]
        rows.append({"id": case["id"], "expected": sorted(expected), "before": comparison[0], "after": comparison[1]})
    return {
        "scope": "fixed_internal_fixture_inputs_current_rules_recorded_alias_only",
        "exact_path_set_matches": {stage: sum(row[stage]["fp"] == row[stage]["fn"] == 0 for row in rows)
                                   for stage in ("before", "after")},
        "case_count": len(rows),
        "cases": rows,
    }


def build_standard_map() -> list[dict]:
    rows = [
        {"category": "节点", "local_concept": "切片 Slide", "local_meaning": "接收侧病理切片标签所标识的切片", "fhir_resource": "Specimen", "fhir_element": "Specimen.identifier", "mapping_type": "语义对齐", "status": "映射", "source": FHIR + "specimen-definitions.html#Specimen.identifier"},
        {"category": "节点", "local_concept": "蜡块 Block", "local_meaning": "原院石蜡包埋组织块", "fhir_resource": "Specimen", "fhir_element": "Specimen.identifier", "mapping_type": "语义对齐", "status": "映射", "source": FHIR + "specimen-definitions.html#Specimen.identifier"},
        {"category": "节点", "local_concept": "样本 Sample", "local_meaning": "原院送检/采集的组织样本", "fhir_resource": "Specimen", "fhir_element": "Specimen.identifier", "mapping_type": "语义对齐", "status": "映射", "source": FHIR + "specimen-definitions.html#Specimen.identifier"},
        {"category": "节点", "local_concept": "病理报告 Report", "local_meaning": "记录病理结论并引用样本的诊断报告", "fhir_resource": "DiagnosticReport", "fhir_element": "DiagnosticReport", "mapping_type": "资源类型映射", "status": "映射", "source": FHIR + "diagnosticreport.html"},
        {"category": "关系", "local_concept": "slide_from_block 切片来源于蜡块", "local_meaning": "切片可追溯至制片所用原院蜡块", "fhir_resource": "Specimen", "fhir_element": "Specimen.parent", "mapping_type": "关系语义映射", "status": "映射", "source": FHIR + "specimen-definitions.html#Specimen.parent"},
        {"category": "关系", "local_concept": "block_from_sample 蜡块来源于样本", "local_meaning": "蜡块属于原院样本的派生组织材料", "fhir_resource": "Specimen", "fhir_element": "Specimen.parent", "mapping_type": "关系语义映射", "status": "映射", "source": FHIR + "specimen-definitions.html#Specimen.parent"},
        {"category": "关系", "local_concept": "report_based_on_sample 报告依据样本", "local_meaning": "病理报告记录所依据的样本", "fhir_resource": "DiagnosticReport", "fhir_element": "DiagnosticReport.specimen", "mapping_type": "关系语义映射", "status": "映射", "source": FHIR + "diagnosticreport-definitions.html#DiagnosticReport.specimen"},
        {"category": "字段", "local_concept": "origin_accession / receiving_accession", "local_meaning": "发号机构命名空间内的病理受理号", "fhir_resource": "Specimen", "fhir_element": "Specimen.accessionIdentifier", "mapping_type": "字段语义映射", "status": "映射", "source": FHIR + "specimen-definitions.html#Specimen.accessionIdentifier"},
        {"category": "字段", "local_concept": "origin_block / receiving_slide", "local_meaning": "来源机构作用域内的蜡块/切片标识", "fhir_resource": "Specimen", "fhir_element": "Specimen.identifier", "mapping_type": "字段语义映射", "status": "映射", "source": FHIR + "specimen-definitions.html#Specimen.identifier"},
        {"category": "约束", "local_concept": "issuing_org + scope + identifier", "local_meaning": "编号在发号机构和受理号作用域内唯一解释", "fhir_resource": "Specimen.identifier", "fhir_element": "Identifier.system + Identifier.value", "mapping_type": "实现约束", "status": "本地约束，FHIR 无单字段等价物", "source": FHIR + "datatypes.html#Identifier"},
        {"category": "约束", "local_concept": "transfer_ref 交接凭证号", "local_meaning": "证明跨机构移交关系的业务凭证", "fhir_resource": "无直接等价核心元素", "fhir_element": "扩展/业务来源证据", "mapping_type": "不强行映射", "status": "保持本地证据字段", "source": FHIR + "extensibility.html"},
    ]
    header_fields = {
        "来源机构": ("origin_org", "FHIR Identifier.system / assigning organization context", "FHIR Identifier"),
        "送检机构": ("origin_org", "FHIR Identifier.system / assigning organization context", "FHIR Identifier"),
        "原机构": ("origin_org", "FHIR Identifier.system / assigning organization context", "FHIR Identifier"),
        "原病理号": ("origin_accession", "Specimen.accessionIdentifier", "FHIR Specimen"),
        "接收病理号": ("receiving_accession", "Specimen.accessionIdentifier", "FHIR Specimen"),
        "原蜡块号": ("origin_block", "Specimen.identifier", "FHIR Specimen"),
        "原蜡块编号": ("origin_block", "Specimen.identifier", "FHIR Specimen"),
        "接收切片号": ("receiving_slide", "Specimen.identifier", "FHIR Specimen"),
        "接收切片": ("receiving_slide", "Specimen.identifier", "FHIR Specimen"),
        "原发号机构": ("origin_org", "FHIR Identifier.system / assigning organization context", "FHIR Identifier"),
        "原院病理号": ("origin_accession", "Specimen.accessionIdentifier", "FHIR Specimen"),
        "原院蜡块号": ("origin_block", "Specimen.identifier", "FHIR Specimen"),
        "接收方机构": ("receiving_org", "FHIR Identifier.system / assigning organization context", "FHIR Identifier"),
        "接收方登记号": ("receiving_accession", "Specimen.accessionIdentifier", "FHIR Specimen"),
        "接收方切片号": ("receiving_slide", "Specimen.identifier", "FHIR Specimen"),
        "交接登记号": ("transfer_ref", "No direct core-element mapping", "Local provenance field"),
    }
    aliases = {"原发号机构", "原院病理号", "原院蜡块号", "接收方机构", "接收方登记号", "接收方切片号", "交接登记号"}
    for header, (field_name, element, resource) in header_fields.items():
        if element == "Specimen.accessionIdentifier":
            url = FHIR + "specimen-definitions.html#Specimen.accessionIdentifier"
        elif element == "Specimen.identifier":
            url = FHIR + "specimen-definitions.html#Specimen.identifier"
        elif "Identifier" in element:
            url = FHIR + "datatypes.html#Identifier"
        else:
            url = FHIR + "extensibility.html"
        is_alias = header in aliases
        rows.append({
            "category": "扩展表头" if is_alias else "内置表头",
            "local_concept": header,
            "local_meaning": f"映射至本地字段 `{field_name}`，编号仍按出具机构及范围解释",
            "fhir_resource": resource,
            "fhir_element": element,
            "mapping_type": "候选/审核别名" if is_alias else "已发布精确别名",
            "status": "须经审核发布后才可使用" if is_alias else "当前本地映射词表",
            "source": url,
        })
    return rows


def save_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def svg_text(x, y, content, *, size=18, fill="#172b4d", weight=400, anchor="start"):
    return (f'<text x="{x}" y="{y}" font-family="Microsoft YaHei, sans-serif" '
            f'font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}">'
            f'{html.escape(str(content))}</text>')


def build_ontology_svg(path: Path) -> None:
    chunks = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" viewBox="0 0 1600 900">',
        '<rect width="1600" height="900" fill="#f6f8fc"/>',
        svg_text(70, 70, "跨院病理资料接力图谱本体", size=34, weight=700),
        svg_text(70, 108, "实体以发号机构 + 受理范围 + 局部编号定界，关系由带来源定位的证据边支撑。", size=17, fill="#52627a"),
        '<defs><marker id="arrow" markerWidth="12" markerHeight="12" refX="10" refY="6" orient="auto"><path d="M0,0 L12,6 L0,12 z" fill="#5274a8"/></marker></defs>',
    ]
    nodes = [
        (70, 235, 280, 150, "接收侧切片", "Slide", "切片号 · 接收机构 · 接收病理号", "FHIR Specimen.identifier"),
        (455, 235, 280, 150, "原院蜡块", "Block", "蜡块号 · 原院机构 · 原病理号", "FHIR Specimen.identifier"),
        (840, 235, 280, 150, "原院样本", "Sample", "样本号 · 原院机构 · 受理范围", "FHIR Specimen.identifier"),
        (1225, 235, 300, 150, "病理报告", "Report", "文件标识 · 原院机构 · 原病理号", "FHIR DiagnosticReport"),
    ]
    for x, y, w, h, title, kind, detail, standard in nodes:
        chunks.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="#fff" stroke="#7890b4" stroke-width="2"/>')
        chunks.extend([svg_text(x + 18, y + 35, title, size=21, weight=700),
                       svg_text(x + 18, y + 67, f"实体类型 · {kind}", size=15, fill="#52627a"),
                       svg_text(x + 18, y + 99, detail, size=14),
                       svg_text(x + 18, y + 128, standard, size=13, fill="#385c91")])
    edges = [
        (350, 305, 455, "slide_from_block", "切片到蜡块", False),
        (735, 305, 840, "block_from_sample", "蜡块到样本", False),
        (1120, 305, 1225, "report_based_on_sample", "报告到样本", True),
    ]
    for x1, y, x2, relation, label, reverse in edges:
        start, end = (x2 - 5, x1 + 10) if reverse else (x1 + 5, x2 - 10)
        chunks.append(f'<line x1="{start}" y1="{y}" x2="{end}" y2="{y}" stroke="#5274a8" stroke-width="4" marker-end="url(#arrow)"/>')
        chunks.append(svg_text((x1 + x2) / 2, 200, relation, size=15, fill="#284b7a", weight=700, anchor="middle"))
        chunks.append(svg_text((x1 + x2) / 2, y + 30, label, size=14, fill="#284b7a", anchor="middle"))
    # Evidence layer cards.
    cards = [
        (70, 470, 440, "关系证据", "交接清单行 / PDF 页 / 标签 OCR 框", "证据引用资料版本与位置。核验记录保存哈希"),
        (580, 470, 440, "关系状态", "confirmed · needs_review · conflict", "仅 confirmed 边参与完整路径遍历"),
        (1090, 470, 440, "断点与审计", "缺字段、冲突、多父节点、低置信标签", "缺证据时产生断点，不补造关系"),
    ]
    for x, y, w, title, line1, line2 in cards:
        chunks.append(f'<rect x="{x}" y="{y}" width="{w}" height="130" rx="14" fill="#edf3fb" stroke="#c2d0e2"/>')
        chunks.extend([svg_text(x + 18, y + 34, title, size=19, weight=700),
                       svg_text(x + 18, y + 68, line1, size=15),
                       svg_text(x + 18, y + 100, line2, size=14, fill="#52627a")])
    chunks.extend([
        '<rect x="70" y="675" width="1460" height="150" rx="18" fill="#fff8e8" stroke="#d9ad56" stroke-width="2"/>',
        svg_text(95, 716, "证据与版本控制", size=21, fill="#694b16", weight=700),
        svg_text(95, 755, "本体映射版本固定表头 → 领域字段 → FHIR 语义元素；新表头先成为待审核候选。", size=17, fill="#694b16"),
        svg_text(95, 790, "发布时记录审核人、依据、映射版本和指纹；对比版本时固定原件与提取结果，只计算图关系和复核动作差异。", size=16, fill="#694b16"),
        svg_text(70, 870, "FHIR R4 是语义对齐参考。机构命名空间、跨院交接凭证和证据坐标由本系统本体约束。", size=15, fill="#52627a"),
        '</svg>',
    ])
    path.write_text("\n".join(chunks), encoding="utf-8")


def build_mapping_change_svg(path: Path, old_result: dict, new_result: dict) -> None:
    old_builtin = old_result["path_summary"]["built_in"]
    old_tp = old_builtin["tp"]
    old_tn = old_builtin["negative_cases"] - old_builtin["negative_cases_with_fp"]
    old = {"tp": old_tp, "tn": old_tn, "fp": old_builtin["fp"], "fn": old_builtin["fn"],
           "accuracy": (old_tp + old_tn) / (old_tp + old_tn + old_builtin["fp"] + old_builtin["fn"])}
    new = new_result["path_decision_classification"]["accept_all"]
    chunks = ['<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="520" viewBox="0 0 1100 520">',
              '<rect width="1100" height="520" fill="#fff"/>',
              svg_text(48, 50, "图谱更新前后的路径分类指标", size=28, weight=700),
              svg_text(48, 82, "22 例内部受控病例 · 同一冻结输入 · 11 个正例 + 11 个负例", size=16, fill="#52627a")]
    columns = (300, 460, 610, 760, 940)
    for x, label in zip(columns, ("正确确认", "漏确认", "误确认", "正确拒绝", "整例准确率"), strict=True):
        chunks.append(svg_text(x, 155, label, size=17, weight=700, anchor="middle"))
    matrices = [
        (old["tp"], old["fp"], old["fn"], old["tn"]),
        (new["tp"], new["fp"], new["fn"], new["tn"]),
    ]
    for row_idx, (tp, fp, fn, tn) in enumerate(matrices):
        y = 210 + row_idx * 84
        chunks.append(f'<rect x="48" y="{y-32}" width="1004" height="58" rx="8" fill="#edf3fb"/>')
        chunks.append(svg_text(65, y + 5, ("内置映射", "语境候选")[row_idx], size=19, weight=700))
        for x, value in zip(columns, (tp, fn, fp, tn, f"{(tp+tn)/22:.2%}"), strict=True):
            chunks.append(svg_text(x, y + 5, value, size=21, weight=700, anchor="middle"))
    chunks.extend([
        '<rect x="48" y="400" width="1004" height="90" rx="8" fill="#fff3dc"/>',
        svg_text(62, 428, "对照同一冻结集上的内置字段映射与语境候选策略，路径决策为 TP / FN / FP / TN。", size=13, fill="#704f18"),
        svg_text(62, 454, "当前候选规则拒绝历史编号并保留人工审核。结果仅覆盖 22 例内部受控病例。", size=13, fill="#704f18"),
        svg_text(62, 478, "所有受控集指标来自项目组构造病例，不能解释为真实临床或真实跨院准确率。", size=13, fill="#704f18"),
        '</svg>',
    ])
    path.write_text("\n".join(chunks), encoding="utf-8")


def wrap_text(text: str, font_name: str, font_size: float, max_width: float) -> list[str]:
    words = list(text)
    lines, current = [], ""
    for char in words:
        candidate = current + char
        if current and pdfmetrics.stringWidth(candidate, font_name, font_size) > max_width:
            lines.append(current)
            current = char
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def draw_wrapped(canvas: Canvas, text: str, x: float, y: float, width: float, *, size=9, leading=12,
                 color=colors.HexColor("#25354b"), font="KgProofChinese") -> float:
    canvas.setFont(font, size)
    canvas.setFillColor(color)
    for line in wrap_text(text, font, size, width):
        canvas.drawString(x, y, line)
        y -= leading
    return y


def build_case_pdf(path: Path) -> None:
    page_w, page_h = landscape(A4)
    canvas = Canvas(str(path), pagesize=(page_w, page_h))
    canvas.setTitle("切片到报告完整证据链案例 · 内部测试资料")
    canvas.setAuthor("Pathology Relay internal evidence package")
    canvas.setFillColor(colors.HexColor("#F5F7FB"))
    canvas.rect(0, 0, page_w, page_h, fill=1, stroke=0)
    margin = 30
    canvas.setFillColor(colors.HexColor("#183454"))
    canvas.roundRect(margin, page_h - 78, page_w - 2 * margin, 54, 12, fill=1, stroke=0)
    canvas.setFillColor(colors.white)
    canvas.setFont("KgProofChinese", 20)
    canvas.drawString(margin + 20, page_h - 54, "切片 → 蜡块 → 样本 → 报告｜完整证据链案例")
    canvas.setFont("KgProofChinese", 9)
    canvas.drawRightString(page_w - margin - 18, page_h - 54, "内部验收 · 合成病例")

    # Provenance banner.
    banner_y = page_h - 113
    canvas.setFillColor(colors.HexColor("#FFF1D6"))
    canvas.roundRect(margin, banner_y, page_w - 2 * margin, 24, 7, fill=1, stroke=0)
    canvas.setFillColor(colors.HexColor("#6E4E17"))
    canvas.setFont("KgProofChinese", 9)
    canvas.drawString(margin + 12, banner_y + 8, "项目组构造的内部测试资料。验收覆盖患者补交交接清单、医生重新核验及逐跳回看资料。")

    path_record = CASE_GRAPH["cross_hospital_paths"][0]
    nodes_by_id = {item["id"]: item for item in CASE_GRAPH["nodes"]}
    edges_by_id = {item["id"]: item for item in CASE_GRAPH["edges"]}
    nodes = [nodes_by_id[node_id] for node_id in path_record["node_ids"]]
    edge_records = [edges_by_id[edge_id] for edge_id in path_record["edge_ids"]]
    assert [item["status"] for item in edge_records] == ["confirmed"] * 3
    xs = [margin + 8, margin + 205, margin + 402, margin + 599]
    box_y, box_w, box_h = page_h - 251, 164, 105
    kind_labels = {"slide": "接收院切片", "block": "原院蜡块", "sample": "原院样本", "report": "原院报告"}
    node_color = ["#EAF2FF", "#F0ECFF", "#EAF7F1", "#FFF2E7"]
    for idx, (node, x) in enumerate(zip(nodes, xs)):
        canvas.setFillColor(colors.white)
        canvas.setStrokeColor(colors.HexColor("#A8B8CC"))
        canvas.roundRect(x, box_y, box_w, box_h, 10, fill=1, stroke=1)
        canvas.setFillColor(colors.HexColor(node_color[idx]))
        canvas.roundRect(x, box_y + box_h - 32, box_w, 32, 10, fill=1, stroke=0)
        canvas.rect(x, box_y + box_h - 32, box_w, 10, fill=1, stroke=0)
        canvas.setFillColor(colors.HexColor("#1E3858"))
        canvas.setFont("KgProofChinese", 12)
        canvas.drawString(x + 10, box_y + box_h - 21, kind_labels[node["kind"]])
        display_number = node.get("scope") if node["kind"] == "report" else node["number"]
        draw_wrapped(canvas, display_number, x + 10, box_y + 51, box_w - 20, size=12, leading=13,
                     color=colors.HexColor("#182941"))
        issuer = node.get("issuing_org") or "—"
        scope = node.get("scope") or "—"
        draw_wrapped(canvas, f"发号机构：{issuer}", x + 10, box_y + 30, box_w - 20, size=7.3, leading=9,
                     color=colors.HexColor("#52627A"))
        draw_wrapped(canvas, f"编号作用域：{scope}", x + 10, box_y + 18, box_w - 20, size=7.3, leading=9,
                     color=colors.HexColor("#52627A"))
        if idx < len(edge_records):
            start_x = x + box_w + 4
            end_x = xs[idx + 1] - 5
            arrow_y = box_y + box_h / 2 + 8
            canvas.setStrokeColor(colors.HexColor("#38785B"))
            canvas.setFillColor(colors.HexColor("#38785B"))
            canvas.setLineWidth(2.5)
            canvas.line(start_x, arrow_y, end_x, arrow_y)
            canvas.line(end_x - 7, arrow_y + 5, end_x, arrow_y)
            canvas.line(end_x - 7, arrow_y - 5, end_x, arrow_y)
            canvas.setFont("KgProofChinese", 9)
            canvas.drawCentredString((start_x + end_x) / 2, arrow_y + 13, str(idx + 1))

    # Evidence card row.
    panel_y = 65
    panel_h = 181
    canvas.setFillColor(colors.white)
    canvas.setStrokeColor(colors.HexColor("#D6DEE9"))
    canvas.roundRect(margin, panel_y, page_w - 2 * margin, panel_h, 10, fill=1, stroke=1)
    canvas.setFillColor(colors.HexColor("#1E3858"))
    canvas.setFont("KgProofChinese", 12)
    canvas.drawString(margin + 14, panel_y + panel_h - 22, "三条关系的原件依据")
    rows_y = panel_y + panel_h - 48
    evidence_labels = [
        ("① 切片 → 蜡块", "交接清单第 8 行（含切片号、蜡块号、交接凭证）+ 接收标签 OCR", "SYN-SL-001 对应 B1 · SYN-TR-2026-001"),
        ("② 蜡块 → 样本", "原院送检单 PDF 第 1 页", "B1 对应 SYN-SP-001"),
        ("③ 样本 → 报告", "原院病理报告 PDF 第 1 页", "SYN-SP-001 对应 SYN-A-2026-001"),
    ]
    col_widths = [138, 302, 265]
    for index, (relation, locator, identifiers) in enumerate(evidence_labels):
        y = rows_y - index * 34
        canvas.setStrokeColor(colors.HexColor("#EDF1F6"))
        canvas.line(margin + 12, y - 10, page_w - margin - 12, y - 10)
        canvas.setFillColor(colors.HexColor("#274D78"))
        canvas.setFont("KgProofChinese", 8.2)
        canvas.drawString(margin + 14, y, relation)
        draw_wrapped(canvas, locator, margin + 14 + col_widths[0], y, col_widths[1] - 10, size=8, leading=9)
        draw_wrapped(canvas, identifiers, margin + 14 + col_widths[0] + col_widths[1], y,
                     col_widths[2] - 10, size=8, leading=9, color=colors.HexColor("#1B5D48"))

    y = panel_y + 30
    canvas.setFillColor(colors.HexColor("#66758B"))
    canvas.setFont("KgProofChinese", 7)
    canvas.drawString(margin + 14, y, "补交前缺交接清单，完整路径为 0 条。重核验形成 1 条完整路径，医生可逐跳核对依据。")
    canvas.drawString(margin + 14, y - 13, "图中箭头表示追溯方向。图谱底层存储的末跳关系为报告基于样本。")
    canvas.save()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    current = json.loads(GRAPH_RESULTS.read_text(encoding="utf-8"))
    before = json.loads(GRAPH_BEFORE.read_text(encoding="utf-8"))
    fixture = json.loads(GRAPH_FIXTURE.read_text(encoding="utf-8"))
    release = json.loads(RELEASE_RESULT.read_text(encoding="utf-8"))
    assert before["fixture_sha256"] == current["fixture_sha256"] == sha256(GRAPH_FIXTURE)
    published_alias = evaluate_published_alias(fixture, release)
    standard_map = build_standard_map()
    save_csv(OUT / "标准术语映射表.csv", standard_map)

    write_json(OUT / "本体结构.json", {
        "version": "case-graph/2",
        "evidence_rule_version": "evidence-rules/3",
        "node_kinds": [
            {"kind": "slide", "identifier": "slide_no", "issuer_scope": "接收机构 + 接收病理号"},
            {"kind": "block", "identifier": "block_no", "issuer_scope": "原院机构 + 原病理号"},
            {"kind": "sample", "identifier": "sample_no", "issuer_scope": "原院机构 + 原病理号"},
            {"kind": "report", "identifier": "report_no", "issuer_scope": "原院机构 + 原病理号 + 报告文件身份"},
        ],
        "relations": [
            {"relation": "slide_from_block", "source": "slide", "target": "block", "semantics": "切片制自蜡块", "evidence": "标签 + 同一交接清单记录"},
            {"relation": "block_from_sample", "source": "block", "target": "sample", "semantics": "蜡块源于样本", "evidence": "送检单明确样本—蜡块对应"},
            {"relation": "report_based_on_sample", "source": "report", "target": "sample", "semantics": "报告基于样本", "evidence": "病理报告中的样本标识"},
        ],
        "evidence": ["document_id", "version", "sha256", "locator", "field_evidence", "issuing_org", "scope"],
        "edge_status": ["confirmed", "needs_review", "conflict"],
        "path_policy": "只遍历 confirmed 边；缺失、冲突、低置信度、多个父节点会产生断点或冲突，不确认完整路径。",
        "standards": {"system": "HL7 FHIR", "version": "4.0.1", "mapping": "outputs/知识图谱成果证明/标准术语映射表.csv"},
    })
    build_ontology_svg(OUT / "本体结构图.svg")
    build_mapping_change_svg(OUT / "图谱更新前后准确率对比.svg", before, current)

    synthetic_cases = {case["id"]: case for case in fixture["synthetic_cases"]}
    old_case = next(item for item in before["synthetic_cases"] if item["id"] == "S03")
    new_case = next(item for item in current["synthetic_cases"] if item["id"] == "S03")
    header_candidate = next(item for item in new_case["proposals"] if item["suggested_field"] == "receiving_accession")
    candidate_row = {
        "case_id": "S03",
        "provenance": "internal controlled fixture",
        "header": header_candidate["header"],
        "gold_field": next(column["gold"] for column in synthetic_cases["S03"]["columns"]
                           if column["header"] == header_candidate["header"]),
        "before_mapping": None,
        "before_candidate_status": next((item["status"] for item in old_case["proposals"]
                                          if item["header"] == header_candidate["header"]), "not_proposed"),
        "after_candidate_status": header_candidate["status"],
        "candidate_field": header_candidate["suggested_field"],
        "evidence_locator": header_candidate["evidence"][0],
        "before_path_tp_fp_fn": {k: old_case["paths"]["built_in"][k] for k in ("tp", "fp", "fn")},
        "after_candidate_accepted_tp_fp_fn": {k: new_case["paths"]["accept_all"][k] for k in ("tp", "fp", "fn")},
        "review_note": "候选需要管理员审核。冻结集上的自动采纳结果不能证明外部模板泛化，不应跳过本体审核发布。",
    }
    write_json(OUT / "新表头审核前后对比.json", candidate_row)

    release_candidate = {
        "header": release["candidate"]["header"],
        "field": release["candidate"]["suggested_field"],
        "before": {"status": "proposed", "in_published_mapping": False,
                   "mapping_version": release["before"]["version"], "complete_paths": release["before"]["paths"]},
        "after": {"status": "reviewed_and_published", "in_published_mapping": True,
                  "mapping_version": release["after"]["version"], "complete_paths": release["after"]["paths"]},
        "evidence_locator": release["candidate"]["evidence"][0],
        "standard": release["candidate"]["standard"],
        "fixed_input_sha256": release["input_hash"],
        "added_relations": release["added_relations"],
        "data_provenance": "internal synthetic case; authenticated browser/admin workflow replay",
        "audit_log": "work/ontology-evolution-replay.log",
    }
    write_json(OUT / "表头审核发布前后对比.json", release_candidate)

    version_record = {
        "provenance": "internal controlled fixture replay",
        "compiled_on": "2026-12-10",
        "previous_version": "relay-phase12/2",
        "released_version": "case-ontology/1",
        "mapping_change": {"header": release["candidate"]["header"], "field": release["candidate"]["suggested_field"],
                           "state_before_release": "proposed", "state_after_release": "reviewed and published"},
        "reference": release["candidate"]["standard"],
        "source_locator": release["candidate"]["evidence"][0],
        "fixed_input_sha256": release["input_hash"],
        "before": release["before"], "after": release["after"],
        "graph_diff": {"added_relations": release["added_relations"],
                       "removed_relations": release["removed_relations"],
                       "changed_relations": release["changed_relations"]},
        "audit_evidence": "work/ontology-evolution-replay.log and work/ontology-evolution-result.json",
        "deployment_scope": "isolated_test_schema",
        "audit_log_sha256": sha256(RELEASE_LOG),
    }
    write_json(OUT / "本体版本更新记录.json", version_record)
    with (OUT / "本体版本更新记录.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["整理日期", "旧版本", "新版本", "变化", "审核状态", "依据定位", "前路径", "后路径", "输入哈希"])
        writer.writerow([version_record["compiled_on"], version_record["previous_version"],
                         version_record["released_version"],
                         f"{version_record['mapping_change']['header']} → {version_record['mapping_change']['field']}",
                         "审核后发布", "交接清单第 7 行 F7", release["before"]["paths"], release["after"]["paths"], release["input_hash"]])

    summary = {
        "data_provenance": "internal controlled fixtures, not real cross-hospital records",
        "fixture_version": current["fixture_version"],
        "fixture_sha256": current["fixture_sha256"],
        "mapping_metrics": current["field_summary"]["synthetic"],
        "public_template_metrics": current["field_summary"]["public"],
        "handover_row_match": current["handover_row_match"],
        "mapping_metrics_before_and_after_rule_fix": {
            "scope": "built_in_mapping_on_the_same_22_internal_controlled_cases",
            "before": {
                "tp": before["path_summary"]["built_in"]["tp"],
                "fp": before["path_summary"]["built_in"]["fp"],
                "fn": before["path_summary"]["built_in"]["fn"],
                "tn": 11 - before["path_summary"]["built_in"]["negative_cases_with_fp"],
                "accuracy": (before["path_summary"]["built_in"]["tp"]
                             + 11 - before["path_summary"]["built_in"]["negative_cases_with_fp"]) / 22,
            },
            "after": {
                "tp": current["path_summary"]["built_in"]["tp"],
                "fp": current["path_summary"]["built_in"]["fp"],
                "fn": current["path_summary"]["built_in"]["fn"],
                "tn": 11 - current["path_summary"]["built_in"]["negative_cases_with_fp"],
                "accuracy": current["path_decision_classification"]["built_in"]["accuracy"],
            },
        },
        "path_metrics": current["path_decision_classification"],
        "published_alias_replay": published_alias,
        "graph_update_single_case_replay": {"before_paths": release["before"]["paths"],
                                             "after_paths": release["after"]["paths"],
                                             "before_action": release["before"]["action"],
                                             "after_action": release["after"]["action"]},
        "interpretation": "Rule-fix comparison measures the previous-to-current graph logic on the same fixtures. The separate one-case ontology release replay measures a mapping version change on fixed inputs. Candidate acceptance metrics are a third comparison. None is a real cross-hospital clinical benchmark.",
    }
    write_json(OUT / "图谱更新指标.json", summary)

    build_case_pdf(OUT / "切片到报告完整路径案例.pdf")
    case_info = {
        "page_type": "one_page_internal_acceptance_case",
        "data_provenance": "synthetic internal test fixture",
        "status": CASE_RESULT["verification_status"],
        "auto_confirm": CASE_RESULT["auto_confirm"],
        "complete_path_count": len(CASE_GRAPH["cross_hospital_paths"]),
        "path_nodes": [{"kind": node["kind"], "identifier": node["number"], "issuing_org": node.get("issuing_org"), "scope": node.get("scope")}
                       for node in [{item["id"]: item for item in CASE_GRAPH["nodes"]}[node_id]
                                    for node_id in CASE_GRAPH["cross_hospital_paths"][0]["node_ids"]]],
        "edge_evidence": [{"relation": edge["relation"], "status": edge["status"],
                           "locators": [evidence["ref"]["locator"] for evidence in edge["evidence"]]}
                          for edge in [{item["id"]: item for item in CASE_GRAPH["edges"]}[edge_id]
                                       for edge_id in CASE_GRAPH["cross_hospital_paths"][0]["edge_ids"]]],
        "source_files_sha256": {
            path.name: sha256(path)
            for path in (CASE_DIR / "原件").iterdir() if path.is_file() and path.suffix.lower() in {".pdf", ".png", ".xlsx"}
        },
        "disclaimer": "This page demonstrates a system path over internally generated test documents and is not a real patient or hospital transfer case.",
    }
    write_json(OUT / "完整路径案例证据.json", case_info)

    readme = """# 知识图谱成果证明包

本包整理图谱本体、FHIR R4 语义映射、未识别表头审核、版本演进和路径评测。内容中的图谱测试与单页案例来自项目组内部受控资料，不能称作真实跨院病历或真实医院交接。

## 文件

- `本体结构图.svg` 与 `本体结构.json` 展示节点、关系、关系状态、证据定位和路径策略。
- `标准术语映射表.csv` 列出本地节点/关系/字段与 HL7 FHIR R4 的语义对应。FHIR 语义对应不是医院身份或跨院交接的外部证明。交接凭证号没有被强行映射到 FHIR 核心元素。
- `新表头审核前后对比.json` 展示内部用例 S03 的未识别表头候选、证据单元格、目标字段和采纳候选后的单例路径变化。
- `表头审核发布前后对比.json` 来自真实登录、管理员审核发布和历史版本回放日志。它记录「受理病理编号（院内）」由候选到已发布的完整改变。
- `本体版本更新记录.json` 与 `.csv` 记录一次固定原件和提取输入的内部审核运行。版本从 `relay-phase12/2` 到 `case-ontology/1`，加入一条 `slide_from_block` 关系。
- `图谱更新前后准确率对比.svg` 对比内置映射与语境候选策略在同一 22 例冻结集上的完整路径分类准确率和混淆矩阵。`图谱更新指标.json` 另行列出映射发布回放、外部空白表单候选及单元格定位结果。候选策略仍须人工审核，内部结果不能替代真实医院验证。
- `切片到报告完整路径案例.pdf` 是一页端到端内部验收案例，提供三个节点关系和原件定位。

## 指标边界

映射评测使用内部构造病例。FHIR 映射是标准语义对齐，不代表术语/机构身份已通过外部临床审定。单病例版本回放证明本体变更能影响路径和决策，不是临床准确率。完整路径 PDF 使用合成医院、编号和内部构造原件。真实 GDC 数据单独在 `../gdc-pathology-public/registration-evaluation.md` 中评估，其 GDC portion 不是医院蜡块，且 GDC 没有跨院交接记录。

数据与指标来源见包内 JSON，以及 `outputs/跨院本体映射评测/评测报告.md`、`outputs/跨院交接本体更新_调研与验收.md` 和 `outputs/跨院完整链路内部验收/验收说明.md`。
"""
    (OUT / "README.md").write_text(readme, encoding="utf-8")

    counts = published_alias["exact_path_set_matches"]
    total = published_alias["case_count"]
    built_in = current["path_decision_classification"]["built_in"]
    candidate_metrics = current["path_decision_classification"]["accept_all"]
    public_metrics = current["field_summary"]["public"]["suggestions"]
    report = f"""# 病例知识图谱成果说明

## 本体结构与标准术语

图谱以「病例、实体类型、发号机构、受理号、对象编号」区分节点，避免把不同医院的同号切片或蜡块合并。报告节点使用文件标识，病理受理号提供编号范围。关系保留原件版本与证据位置，支持定位到 PDF 页、交接表行或标签 OCR 框。遇到证据缺口或冲突，系统保留待核对状态。

![本体结构图](本体结构图.svg)

| 系统概念 | HL7 FHIR R4 语义参照 | 依据 |
| --- | --- | --- |
| 切片、蜡块、样本 | `Specimen` | [Specimen](https://hl7.org/fhir/R4/specimen.html) |
| 切片号、蜡块号 | `Specimen.identifier` | [Identifier](https://hl7.org/fhir/R4/specimen-definitions.html#Specimen.identifier) |
| 原院病理号、接收院病理号 | `Specimen.accessionIdentifier` | [Accession identifier](https://hl7.org/fhir/R4/specimen-definitions.html#Specimen.accessionIdentifier) |
| 切片来自蜡块、蜡块来自样本 | `Specimen.parent` | [Parent](https://hl7.org/fhir/R4/specimen-definitions.html#Specimen.parent) |
| 病理报告及其样本引用 | `DiagnosticReport`、`DiagnosticReport.specimen` | [Specimen reference](https://hl7.org/fhir/R4/diagnosticreport-definitions.html#DiagnosticReport.specimen) |
| 交接凭证号与证据坐标 | 项目本地证据字段 | [完整映射表](标准术语映射表.csv) |

以上为字段与关系语义对齐。当前成果范围为本地知识图谱，FHIR 资源交换未纳入本轮验证。

## 新表头审核与版本发布

系统从内部测试交接表 F7 提出「受理病理编号（院内）」映射至接收病理号的候选。医生可先预演，管理员审核并发布后，系统按指定版本重算同一组原件与提取结果。

| 核验项 | 发布前 | 发布后 |
| --- | --- | --- |
| 字段映射版本 | `relay-phase12/2` | `case-ontology/1` |
| 表头状态 | 待审核，可预演 | 已审核发布 |
| 完整路径 | 0 条 | 1 条，新增切片到蜡块的关系 |
| 系统建议 | 先核对证据缺口 | 按证据路径核对资料 |

发布发生于隔离测试环境。版本回放固定输入指纹 `{release['input_hash'][:12]}…`。候选来源为 F7，关系证据为交接表第 8 行与切片标签。[发布前截图](../../work/ontology-before-review.png) · [管理员发布截图](../../work/ontology-admin-release.png) · [发布后截图](../../work/ontology-after-release.png) · [版本记录](本体版本更新记录.json) · [验收日志](../../work/ontology-evolution-replay.log)

候选推断使用字段语义、结构语境和时间范围拒判。孤立的 `block#` 不映射；在 `Tissue Preparation / Paraffin` 语境下提出原蜡块号候选，`Frozen` 下同名字段拒判。“历史”病理号和切片号不会被建议为本次交接字段。候选保留表头与语境证据，等待管理员审核，不直接参与路径确认。

## 更新前后评测

准确率按整例比较完整路径集合，四个节点身份均须匹配，负例须保持无完整跨院路径。22 例内部冻结集有 11 个正例和 11 个负例。

| 策略 | 完整路径准确率 | 正例命中 | 负例误确认 |
| --- | ---: | ---: | --- |
| 内置映射 | {built_in['accuracy']:.2%} | {built_in['tp']}/11 | {built_in['fp']}/11 |
| 语境候选，假设全部采纳 | {candidate_metrics['accuracy']:.2%} | {candidate_metrics['tp']}/11 | {candidate_metrics['fp']}/11 |

候选评测在 22 例内部冻结集上进行，假设采纳全部候选时命中 {candidate_metrics['tp']}/11 个正例、误确认 {candidate_metrics['fp']} 例。该结果不替代人工审核，也不证明真实跨院业务准确率。[前后对比图](图谱更新前后准确率对比.svg) · [逐例结果与输入指纹](图谱更新指标.json)

外部模板检查使用 Yale 发布的两份空白会诊表单。上下文候选命中 GTD 表单 Paraffin 分区的唯一明确正例，并对其余 {public_metrics['tn']} 个字段拒判。外部正例仅 1 个，结果不足以说明模板泛化。

## 完整证据链案例

内部测试病例的完整路径为 `SYN-SL-001 → B1 → SYN-SP-001 → SYN-A-2026-001`。交接清单第 8 行与标签 OCR 支撑第一跳，送检单第 1 页支撑第二跳，病理报告第 1 页支撑最后一跳。[单页案例](切片到报告完整路径案例.pdf) · [逐跳证据](完整路径案例证据.json) · [工作台截图](../跨院完整链路内部验收/complete-path.png) · [资料及哈希清单](../跨院完整链路内部验收/SHA256.json)

目前可报告内部冻结集的路径表现和测试工作流的证据回溯能力。真实跨院业务准确率待取得授权的同病例交接资料后评估。[GDC 公开登记核验](../gdc-pathology-public/registration-evaluation.md)
"""
    (OUT / "成果说明.md").write_text(report, encoding="utf-8")

    print(json.dumps({"output": str(OUT), "files": sorted(path.name for path in OUT.iterdir())},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
