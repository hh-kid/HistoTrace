from functools import lru_cache
from io import BytesIO
import os
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING
from unicodedata import category
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont, TTFError
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate

from app.case_evidence import FileLocator, Locator, PageLocator

if TYPE_CHECKING:
    from app.case_handoffs import HandoffInfo


font_name = "HandoffChinese"
render_lock = Lock()

review_status_labels = {
    "draft": "待提交",
    "submitted": "待复核",
    "in_review": "复核中",
    "awaiting_supplement": "待补件",
    "completed": "已完成",
}
issue_status_labels = {
    "awaiting_submission": "待补件",
    "awaiting_confirmation": "待确认",
    "closed": "已关闭",
}
document_type_labels = {
    "pathology_report": "病理报告",
    "imaging_report": "影像报告",
    "lab_result": "检验结果",
    "discharge_summary": "出院记录",
    "slide_image": "切片图像",
    "other": "其他资料",
}
source_provenance_labels = {
    "internal_generated": "内部构造资料（流程测试）",
    "gdc_public_original": "GDC 公开原始资料",
    "gdc_public_preview": "GDC 公开切片预览",
    "user_uploaded_unclassified": "用户上传资料（来源未独立核验）",
}
extraction_provenance_labels = {
    "system_extraction": "系统提取",
    "internal_fixture_fields_not_ocr": "内部验收字段（非 OCR 识别）",
    "not_analyzed": "未分析",
    "not_extracted": "未提取",
}


class HandoffFontUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def get_font() -> TTFont:
    configured = os.getenv("PATHOLOGY_HANDOFF_PDF_FONT")
    windows_fonts = Path(os.getenv("WINDIR") or "C:/Windows") / "Fonts"
    paths = [Path(configured)] if configured else [
        windows_fonts / "Deng.ttf",
        windows_fonts / "NotoSansSC-VF.ttf",
        windows_fonts / "msyh.ttc",
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    ]
    for path in paths:
        if not path.is_file():
            continue
        try:
            font = TTFont(font_name, str(path))
        except (OSError, TTFError):
            continue
        if all(font.face.charToGlyph.get(ord(character)) for character in "病例交接清单"):
            pdfmetrics.registerFont(font)
            return font
    raise HandoffFontUnavailable


def describe_locator(locator: Locator) -> str:
    if isinstance(locator, FileLocator):
        return "整份原件"
    if isinstance(locator, PageLocator):
        return f"PDF 第 {locator.page} 页"
    return f"工作表「{locator.sheet}」第 {locator.row} 行" if locator.sheet else f"表格第 {locator.row} 行"


def render_handoff_pdf(handoff: "HandoffInfo") -> bytes:
    # ReportLab keeps a shared registry for embedded TrueType fonts.
    with render_lock:
        return build_pdf(handoff, get_font())


def build_pdf(handoff: "HandoffInfo", font: TTFont) -> bytes:
    body = ParagraphStyle(
        "HandoffBody", fontName=font_name, fontSize=10.5, leading=16,
        textColor=colors.HexColor("#23344A"), spaceAfter=6, wordWrap="CJK",
    )
    heading = ParagraphStyle(
        "HandoffHeading", parent=body, fontSize=13, leading=19, keepWithNext=True,
        spaceBefore=13, textColor=colors.HexColor("#075A70"),
    )
    title = ParagraphStyle(
        "HandoffTitle", parent=body, fontSize=22, leading=30, keepWithNext=True,
        textColor=colors.HexColor("#152A43"),
    )
    glyphs = font.face.charToGlyph
    story = []

    def add(text: str, style: ParagraphStyle = body, *, keep_together: bool = False) -> None:
        text = text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
        printable = "".join(
            char if char == "\n" or glyphs.get(ord(char))
            else " " if category(char) in {"Cc", "Cf", "Cs"}
            else f"[U+{ord(char):04X}]"
            for char in text
        )
        paragraph = Paragraph(escape(printable).replace("\n", "<br/>"), style)
        story.append(KeepTogether([paragraph]) if keep_together else paragraph)

    snapshot = handoff.snapshot
    case = snapshot.case
    review = snapshot.review
    add("病例交接清单", title)
    add(f"清单第 {handoff.version} 版｜生成时间 {handoff.created_at:%Y-%m-%d %H:%M UTC}")
    source_classes = {document.source_provenance for document in snapshot.documents}
    if "internal_generated" in source_classes or snapshot.validation_scope == "internal_test":
        add("来源范围提醒", heading)
        add("本清单含内部构造资料，仅用于系统流程测试，不证明真实医院间的交接关系。")
    if source_classes & {"gdc_public_original", "gdc_public_preview"}:
        add("公开资料说明", heading)
        add("GDC 公开病例登记和切片预览可用于核对公开资料关联，不包含真实医院间的交接清单或交接原件。")
    if "user_uploaded_unclassified" in source_classes:
        add("来源核验说明", heading)
        add("用户上传资料及填写的来源机构尚未由系统独立认证。请以原件及授权来源核对为准。")
    add("病例概况", heading)
    add(f"病例编号 {handoff.case_id}")
    add(f"原就诊医院 {case.original_hospital}｜就诊日期 {case.visit_date or '未提供'}")
    add(f"复核事由\n{case.review_reason}")

    add("样本", heading)
    if not snapshot.samples:
        add("暂无样本记录")
    for sample in snapshot.samples:
        date = sample.collection_date or "未登记"
        add(f"样本 {sample.sample_number}｜来源 {sample.source_hospital}｜取材日期 {date}")

    add("交接资料", heading)
    if not snapshot.documents:
        add("暂无资料")
    documents = {document.id: document for document in snapshot.documents}
    for document in snapshot.documents:
        file = document.file_version
        label = f"{file.filename}｜{document_type_labels[document.document_type]}｜第 {file.version} 版"
        provenance = source_provenance_labels.get(
            document.source_provenance, f"未分类资料（{document.source_provenance}）"
        )
        extraction = extraction_provenance_labels.get(
            document.extraction_provenance, f"提取记录 {document.extraction_provenance}"
        )
        details = [f"资料编号 {document.id}", f"登记来源 {document.source_hospital}", f"来源类别 {provenance}"]
        details.append(f"处理方式 {extraction} · 状态 {document.analysis_status}")
        if document.sample_number:
            details.append(f"样本 {document.sample_number}")
        if document.examination_date:
            details.append(f"检查日期 {document.examination_date}")
        add(label + "\n" + "｜".join(details), keep_together=True)

    add("补件记录", heading)
    if not snapshot.issues:
        add("暂无补件待办")
    for issue in snapshot.issues:
        add(f"{issue_status_labels[issue.status]}｜已补交 {issue.submission_count} 份\n{issue.description}")
        if issue.close_note:
            add(f"确认意见\n{issue.close_note}")

    add("医生复核", heading)
    progress = f"复核状态 {review_status_labels[review.status]}"
    if review.completed_at:
        progress += f"｜完成时间 {review.completed_at:%Y-%m-%d %H:%M UTC}"
    add(progress)
    if review.note:
        add(review.note)
    if review.evidence:
        add("引用资料", heading)
    for evidence in review.evidence:
        document = documents.get(evidence.document_id)
        filename = ""
        if document is not None and document.file_version.version == evidence.version:
            filename = f"{document.file_version.filename}｜"
        add(f"{filename}第 {evidence.version} 版｜{describe_locator(evidence.locator)}\n"
            f"资料编号 {evidence.document_id}")

    def footer(canvas: Canvas, template: SimpleDocTemplate) -> None:
        width = template.pagesize[0]
        canvas.setStrokeColor(colors.HexColor("#D3DEE8"))
        canvas.line(template.leftMargin, 38, width - template.rightMargin, 38)
        canvas.setFillColor(colors.HexColor("#51667B"))
        canvas.setFont(font_name, 9)
        canvas.drawString(template.leftMargin, 24, f"病例交接清单  第 {handoff.version} 版")
        canvas.drawRightString(width - template.rightMargin, 24, f"第 {template.page} 页")

    output = BytesIO()
    template = SimpleDocTemplate(
        output, pagesize=A4, leftMargin=46, rightMargin=46, topMargin=44, bottomMargin=56,
        title="病例交接清单",
    )
    template.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()
