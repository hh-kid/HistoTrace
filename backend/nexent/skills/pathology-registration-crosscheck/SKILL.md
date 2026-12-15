---
name: pathology-registration-crosscheck
description: 将 MCP 资料与知识库登记对照，核对公开病例报告、样本、组织材料和切片的关联。
---

按完整病例编号调用 `knowledge_base_search`。仅使用与 MCP 相同病例的登记。报告、样本、组织材料和切片须使用各自的标识。
核对组织材料号与切片号时，以 MCP 的 `gdc_registration.portion_code` 和 `gdc_registration.slide_code` 原文为准。编号段差异以 `portion_slide_barcode_status` 为依据。切片登记关联与报告正文的直接对应关系须分别核对。
需要返回结构化结果时，逐字段复制 MCP 的 `gdc_registration` 对象。知识库摘要只用于比对。遇到两源差异时保留原始证据，说明需要人工核对。
