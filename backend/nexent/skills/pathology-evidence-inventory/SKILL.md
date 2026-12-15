---
name: pathology-evidence-inventory
description: 读取授权公开病例的病理报告、切片资产版本与证据位置。
---

输入完整 TCGA 病例编号。调用 `lookup_public_pathology_evidence(case_code=...)`，保留工具返回的病例号、状态和 `documents`。
用病理报告的 `report_pages` 定位原件页码。对切片按 `source_kind` 区分缩略图与局部图。
按原样引用 `source_url` 和版本。返回范围外或证据不可用时，请说明无法继续核验。
