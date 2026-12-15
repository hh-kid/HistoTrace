"""Combine reproducible ML and graph benchmark outputs with their evidence limits."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "outputs/gdc-ml-evaluation"
GRAPH = ROOT / "outputs/跨院本体映射评测/results.json"


def pct(value):
    return "N/A" if value is None else f"{value * 100:.2f}%"


def main() -> None:
    ocr = json.loads((EVAL / "report-ocr-metrics.json").read_text(encoding="utf-8"))
    slide = json.loads((EVAL / "slide-quality-metrics.json").read_text(encoding="utf-8"))
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    synthetic = graph["field_summary"]["synthetic"]["suggestions"]
    public_forms = graph["field_summary"]["public"]["suggestions"]
    row_match = graph["handover_row_match"]
    path_decisions = graph["path_decision_classification"]
    suite = {
        "created_at": "2026-12-09",
        "ocr_public_report_identifier_fields": ocr,
        "slide_quality_single_wsi_pilot": slide,
        "handover_mapping_internal_controlled_fixtures": {
            "field_metrics": synthetic,
            "public_blank_form_metrics": public_forms,
            "row_cell_linkage": row_match,
            "path_decisions": path_decisions,
            "source_report": "outputs/跨院本体映射评测/评测报告.md",
        },
        "human_review_time": {
            "participants": 0,
            "status": "not_measured",
            "instrument": "outputs/跨院本体映射评测/review-study.html",
        },
        "metrics_not_supported_by_available_gold": [
            "Chinese hospital-issued slide-label OCR field accuracy/recall",
            "pixel-level tissue segmentation Dice/IoU",
            "focus/blur sensitivity, specificity, or region localization accuracy",
            "real cross-hospital handover-row accuracy and false-confirmation rate",
            "doctor review-time reduction",
        ],
    }
    (EVAL / "评测汇总.json").write_text(json.dumps(suite, ensure_ascii=False, indent=2), encoding="utf-8")

    sample = ocr["field_metrics"]["sample_barcode"]
    report_uuid = ocr["field_metrics"]["report_uuid"]
    blank = slide["blank_detection"]
    tissue = slide["tissue_presence"]
    blank_errors = slide["blank_detection_errors"]
    built_in = path_decisions["built_in"]
    accept_all = path_decisions["accept_all"]
    review_ceiling = path_decisions["correct_candidates_only"]
    text = f'''# ML 与证据链独立评测汇总

生成日期：2026-12-09

本报告把真实公开资料评测、内部结构化测试集和尚无真值的指标分开展示。内部构造数据不会被当作真实医院跨院记录。

## OCR 标识字段

使用 GDC 公开病理报告 60 份，渲染为 120 dpi 页面后运行 PaddleOCR PP-OCRv6 英文模型。只对原 PDF 文字层中确实出现且与 GDC 样本注册一致的样本条码计召回。报告 UUID 在文字层中没有可确认的真值样本，因此不计算其准确率或召回率。

| 字段 | 精确率 | 召回率 | 完全命中例数 | TP / FP / FN |
| --- | ---: | ---: | ---: | ---: |
| GDC 样本条码 | {pct(sample['precision'])} | {pct(sample['recall'])} | {sample['true_positive']}/{sample['reference_instances']} 个有可核对真值的报告 | {sample['true_positive']} / {sample['false_positive']} / {sample['false_negative']} |
| 报告 UUID | {pct(report_uuid['precision'])} | {pct(report_uuid['recall'])} | 真值样本 {report_uuid['reference_instances']} 例 | 未计算 |

样本条码结果是 6 份真值可核对报告上的子集指标。其余 54 份报告不能用 GDC 的病例关联直接推断报告正文确实印有该样本码，因此不计入召回分母或精确率分母。该子集的 100% 不能外推到全部 GDC 报告。这也不是病理号、蜡块号等临床字段抽取准确率，也不代表中文接收标签 OCR。GDC 公共批次没有真实接收院标签，无法从现有资料计算该项。

## 交接表头、单元格关联和路径判断

| 指标 | 结果 | 数据范围 |
| --- | ---: | --- |
| 表头映射准确率 | {pct(synthetic['accuracy'])} | 22 例内部受控表单，149 个表头位置，含正确留空 |
| 表头映射精确率 / 召回率 / F1 | {pct(synthetic['precision'])} / {pct(synthetic['recall'])} / {pct(synthetic['f1'])} | 同上 |
| 行内单元格关联精确率 / 召回率 / F1 | {pct(row_match['precision'])} / {pct(row_match['recall'])} / {pct(row_match['f1'])} | 21 例结构化表格文本块，OCR 之前的行列定位 |
| 单元格关联整例完全匹配 | {row_match['exact_case_match'] * 100:.2f}%（{round(row_match['exact_case_match'] * row_match['tested_cases'])}/{row_match['tested_cases']}） | 同上 |
| 内置映射路径准确率 | {pct(built_in['accuracy'])}，召回率 {pct(built_in['recall'])} | 11 正例、11 负例内部受控病例 |
| 假设全部采纳候选时路径判断准确率 | {pct(accept_all['accuracy'])}，精确率 {pct(accept_all['precision'])}，召回率 {pct(accept_all['recall'])} | 同上 |
| 只采纳正确候选时路径判断准确率 | {pct(review_ceiling['accuracy'])}，审核理想上界 | 同上 |
| 内置映射误确认 | {built_in['fp']} / 11 个负例 | 同上 |
| 假设全部采纳候选时误确认 | {accept_all['fp']} / 11 个负例 | 风险上界情景 |
| 只采纳正确候选时误确认 | {review_ceiling['fp']} / 11 个负例 | 人工审核理想上界，不是实测审核表现 |

22 例交接表和病例链均为项目组受控测试资料。Yale 两份公开空白会诊表单共 14 个字段，其中唯一应映射字段仍为 0/1 命中，说明外部模板泛化尚未达标。上述数值不能描述真实医院间交接准确率。

## 数字切片质检

使用一张 GDC 开放访问的 COAD 原始 SVS，提取 12 个原始分辨率 512×512 局部图，由一名评测者按可见组织有无作人工标签。

| 指标 | 结果 |
| --- | ---: |
| 空白检测精确率 | {pct(blank['precision'])}（{blank['tp']} / {blank['tp'] + blank['fp']}） |
| 空白检测召回率 | {pct(blank['recall'])}（{blank['tp']} / {blank['tp'] + blank['fn']}） |
| 空白检测特异度 | {pct(blank['specificity'])} |
| 组织存在检测精确率 / 召回率 / F1 | {pct(tissue['precision'])} / {pct(tissue['recall'])} / {pct(tissue['f1'])} |
| 组织存在分类混淆矩阵 | TP {tissue['tp']}、TN {tissue['tn']}、FP {tissue['fp']}、FN {tissue['fn']} |
| 可计算焦点评分的局部图 | {slide['focus_evidence_sufficient_count']}/{slide['patch_count']} |

空白误判为组织的切片局部图为 `{', '.join(blank_errors['tissue_misclassified_as_blank']) or '无'}`。该切片单病例、单评测者的小样本只作探索性检查。像素级组织掩膜未标注，不能报告 Dice 或 IoU。焦点结果没有独立清晰/失焦标签，不能报告清晰度准确率、召回率或失焦定位准确率。完整结果和每块图像的哈希、预测见 `slide-quality-metrics.json`。

## 医生审核耗时

计时页面和评分脚本已存在，但当前有效参与者为 0，因此医生人工审核耗时、系统辅助节时和医生冲突复核准确率均未测量。网页自动化提交不计为参与者。

## 尚未达到正式临床评测的项目

- GDC 公开资料没有真实跨院交接单、院方蜡块记录和接收院标签。跨院行匹配和误确认率只能用内部受控病例做算法回归。
- 中文标签 OCR 缺少真实标签及独立字段标注。当前英文 GDC 报告条码指标不能替代该任务。
- 组织检测缺像素级真值，清晰度检测缺多标注者的焦点质量标签。
- 医生耗时需要真实参与者完成随机化的计时任务，目前尚无数据。

## 复跑

```powershell
$env:PADDLE_PDX_CACHE_HOME = './.paddle-cache'
& './backend/.venv/Scripts/python.exe' './work/evaluate_gdc_report_ocr.py'
& './backend/.venv/Scripts/python.exe' './work/evaluate_gdc_slide_quality.py'
& './backend/.venv/Scripts/python.exe' -X utf8 './outputs/跨院本体映射评测/evaluate.py'
```

逐例 OCR 结果见 `report-ocr-metrics.json`，切片局部图评测见 `slide-quality-metrics.json`。映射与路径逐例结果见 `../跨院本体映射评测/results.json`。
'''
    (EVAL / "评测汇总.md").write_text(text, encoding="utf-8")
    print(EVAL / "评测汇总.md")


if __name__ == "__main__":
    main()
