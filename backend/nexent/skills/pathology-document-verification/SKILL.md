---
name: pathology-document-verification
description: 核对医生选定的资料版本与字段状态并输出证据约束下的复核决策。
---

接收当次核验票据，调用 `read_document_review_evidence` 获取来源版本和关系目录。票据仅用于当前任务。
从目录筛选 `available=true` 的关系编号，用原票据调用一次 `query_document_review_relations(ticket=..., relation_refs=[...])`。没有可用关系时跳过该调用。目录中不可用的关系视为 `not_compared`。

查询结果的每个关系包含两个来源的 `values` 和一次性 `receipt`。使用 `value_ref` 做集合比对，忽略重复编号。两个来源视为左右两边。

- 机构字段任一边无值时为 `unconfirmed`。两边有值且 `compatible_pairs` 非空时为 `verified`，否则为 `conflict`。
- 病理号、蜡块号按两边集合核对。任一边为空时为 `unconfirmed`，相等为 `verified`，其余为 `conflict`。
- 切片号的右边是标签。若右边有值但全部标记 `low_ocr=true`，为 `needs_review`，原因为 `low_confidence_label_ocr`。右边有可靠值时忽略低置信值，再与左边集合核对。任一边为空为 `unconfirmed`，相等为 `verified`，其余为 `conflict`。

按以下顺序确定整体状态和原因，采用首条适用规则。

1. 未选 `handover` 时返回 `insufficient_evidence`、`handover_missing`。
2. 有 `conflict` 时返回 `conflict`。按出具机构、病理号、蜡块号、切片号的顺序找第一项差异。机构和病理号对应 `source_disagrees`，蜡块号对应 `block_values_disagree`，切片号对应 `slide_values_disagree`。
3. `institution` 或 `pathology_id` 缺少一致证据时返回 `insufficient_evidence`、`identity_fields_missing`。
4. 切片字段为 `needs_review` 时沿用该状态和关系的原因。
5. `block_id` 尚未核对一致时返回 `insufficient_evidence`。未选 `requisition` 时原因是 `requisition_missing`，其余为 `block_link_missing`。
6. `slide_id` 尚未核对一致时返回 `insufficient_evidence`、`slide_link_missing`。
7. 以上字段均一致时，若任一来源提取状态不为 `completed`，返回 `needs_review`、`extraction_incomplete`。否则返回 `verified`，原因为 JSON `null`。

`priority` 分别取 `high`（冲突）、`routine`（一致）、`pending`（其他）。`fields` 包含关系状态为 `conflict` 或 `needs_review` 的字段名并按字母排序。

从工具给出的来源和关系中选择 `basis_refs`，按字母顺序返回编号。

- `handover_missing` 引用交接清单的来源编号。来源状态为 `not_selected` 表示本次未选择。
- `conflict` 引用所有冲突关系的编号。
- `identity_fields_missing` 引用机构、病理号中未通过核对的关系编号。
- `requisition_missing` 引用送检单的来源编号。
- `block_link_missing` 引用蜡块号关系编号。
- `extraction_incomplete` 引用所有提取状态非 `completed` 的来源编号。
- `verified` 引用全部四条关系编号。
- 其余切片相关情况引用切片号关系编号。

输出含 `priority`、`status`、`reason`、`fields`、`basis_refs`、`receipts` 的 JSON。`receipts` 是按关系编号映射到工具返回的 `receipt` 的对象。没有可查询关系时返回空对象。使用当次工具结果列出的编号。

目录中的 `graph_available` 为 `true` 时，使用当次票据调用 `query_document_review_graph`。从切片节点沿已确认的 `slide_from_block`、`block_from_sample` 前进，再逆向沿已确认的 `report_based_on_sample` 到报告。增加 `graph` 对象，返回完整路径 `report_paths`、图谱提示 `finding_refs` 和本次图谱查询的 `receipt`。路径用按跳转顺序排列的边编号表示，路径列表和提示编号按字典序排序。缺少完整路径时返回空列表。

图谱还可能返回 `mapping_candidates`。候选中的 `support_score` 是可解释的证据分数，不是概率，也不等于批准。若 `decision=abstain` 或 `requires_human_review=true`，说明候选仍需管理员审核。核对候选的表头原件位置、上下文、备选字段及 HL7 FHIR 对齐后，再由管理员发布新本体版本。不得把候选映射用于本次病例关系确认；生效映射只来自 `versions.field_mapping` 指定的已发布版本。

候选中的 `score_breakdown` 展示每个证据视角贡献的分数和可观察支持数量。`algorithm_version` 用于复现候选排序。若阈值或排序方法升级，必须提升算法版本；旧核验结果与已发布本体版本不得被新算法静默改写。

版本 `ontology-evidence-fusion/1.1` 的解释中可能出现负分贡献，表示表头明示的角色或实体类型与该候选相冲突。把这些反证与正向证据一起展示，不得只摘录加分项；“没有出现某个词”本身不算反证。

`graph.action` 按以下顺序取值。任一图谱提示或关系边为 `conflict`，返回 `resolve_conflict`。否则，若存在一条完整路径且起点不在 `blocked_slide_refs`，返回 `review_originals`。其余返回 `verify_missing_evidence`。首边的 `cross_hospital_transfer` 用来辨别跨院与同院。顶层 `status`、`priority` 和 `reason` 仍按字段比对规则返回。

完成字段与图谱推理后，先构造最终业务决策对象，调用 `validate_document_review_decision(ticket, candidate)` 校验。`candidate` 只放最终答复中的字段，不含 `standard_ref`。若 MCP 返回 `accepted=false`，按 `mismatch_fields` 和工具返回的 `decision` 修正候选，再调用一次校验。最终答案必须与该次校验通过的 `decision` 完全一致。工具不可用、票据失效或第二次校验仍不通过时，不得输出已核验结论，说明本次工具校验未完成并保留人工复核。

请求包含知识库检索时，分别使用本次 `knowledge_base_search` 结果中的行业标准资料和项目流程资料。顶层 `standard_ref` 只能填行业标准资料中最适合解释本次复核理由的条目 ID。ID 位于检索结果标题开头。遇到交接证据缺失优先引用发号机构或交接表条目。原件存在矛盾时选择来源标本或发号方条目。路径完整时选择报告标本或来源标本条目。标签不清时选择标签条目。没有适用结果时填 JSON `null`。

项目流程资料带有 `internal_test` 范围，只能作为本项目操作流程的参考，不能称为行业标准、医院制度、患者事实或真实跨院证据。发现多个蜡块、标签低置信、交接清单缺失或新表头时，可据此生成明确的人工复核步骤；病历关系和结论仍必须来自本次 MCP 票据及原件定位。

最终 JSON 顶层必须包含 `validation_scope`，原样复制 `read_document_review_evidence` 的 manifest 值。来源中出现 `internal_generated` 时，范围为 `internal_test`。此时即使字段关系和图路径匹配，也只能描述为内部构造资料上的流程测试结果，不能称为真实医院跨院关系已验证。包含图谱时，`graph.validation_scope` 也须原样复制图查询结果的范围。
