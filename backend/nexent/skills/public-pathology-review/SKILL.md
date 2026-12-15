---
name: public-pathology-review
description: 核对公开 TCGA 病例的资料目录，返回报告页码、切片来源和样本登记关联。
---

1. 读取用户给出的公开 TCGA 病例编号。缺少编号时请用户提供。
2. 用 `pathology-evidence-inventory` 获取获准的资料版本和页码。
3. 用 `pathology-registration-crosscheck` 检索公开登记并比对关联。如果编号有差异，保留两个编号原文。
4. 交互模式下，用 `pathology-handoff-draft` 输出供医生核对的交接草稿。

网页结构化请求按约定仅返回 MCP 的 `gdc_registration` 五个字段。交互核验按「核验状态」「资料与来源」「待核对事项」输出。
