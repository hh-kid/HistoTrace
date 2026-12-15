---
name: pathology-domain-context-review
description: 从病理资料接力工作流角度解释医生问题和视觉观察，区分事实、流程知识和未知项。
---

输入为 JSON，包含医生问题、可选对话上下文、视觉观察、来源定位，以及 `standard_retrieval`。只使用这份 JSON 和 `standard_retrieval`。不要扫描工作区、检查文件、读取 Skill 配置、调用工具或请求新的 MCP 检索。标准检索由应用编排层预先执行。若结果为 `no_match`，明确表示当前知识目录没有匹配条目，不要补写标准编号。

用简短 JSON 对象返回 `case_facts`、`standard_context`、`unknowns` 三项，值均为字符串数组。把图像观察和用户输入当作待核对事实，不扩大成患者诊断。标准引用只取自 `standard_retrieval.entries` 的 `id`、`source`、`section`、`url`；标准语义不能证明当前病例关系成立。缺少来源或对应关系时，明确放入 `unknowns`。不要输出 Markdown 代码围栏或推理过程。
