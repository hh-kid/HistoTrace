"""Suggest the next document review action from checked fields and selected versions."""


ROLE_LABELS = {"report": "病理报告", "requisition": "送检单", "handover": "交接清单", "label": "切片标签"}
FIELD_LABELS = {"institution": "出具机构", "pathology_id": "病理号", "block_id": "蜡块号", "slide_id": "切片号"}


def document_review_advice(result: dict, sources: dict, incomplete: list[str], graph: dict | None = None) -> dict:
    if graph is not None:
        state = result["graph_verification"]
        if state in {"cross_hospital_confirmed", "same_hospital_confirmed"}:
            contains_internal_documents = any(
                source.get("source_provenance") == "internal_generated" for source in sources.values()
            )
            if contains_internal_documents:
                return {
                    "priority": "routine",
                    "title": "内部测试链路通过",
                    "action": "本结果使用内部构造的交接资料，仅用于系统流程验收，不证明真实医院间的交接关系。可沿路径查看资料和关系证据。",
                    "supplement_draft": None,
                }
            return {
                "priority": "routine",
                "title": "跨院证据链完整" if state == "cross_hospital_confirmed" else "同院关联完整",
                "action": "请沿切片、蜡块、样本、报告的顺序查看原件并完成复核。",
                "supplement_draft": None,
            }
        supplement = graph["supplement"]
        if state == "conflict":
            return {
                "priority": "high", "title": "优先处理证据冲突",
                "action": "打开图谱中标记冲突的关系核对原件。" + (supplement["draft"] if supplement else ""),
                "supplement_draft": None,
            }
        if incomplete:
            labels = "、".join(ROLE_LABELS[role] for role in incomplete)
            action = f"{labels}的字段提取尚未完成。请先查看提取状态及原件。"
        elif supplement:
            action = "请沿图谱查看断点，确认原件缺失或需更正后再发起补件。" + supplement["draft"]
        else:
            action = "请检查图谱断点及所用字段映射，核对原件中是否有明确的对应记录。"
        return {"priority": "pending", "title": "证据链待人工核对", "action": action, "supplement_draft": None}

    conflicts = [relation["field"] for relation in result["relations"] if relation["verification_status"] == "conflict"]
    missing = [label for role, label in ROLE_LABELS.items() if role not in sources]
    if conflicts:
        fields = "、".join(FIELD_LABELS[field] for field in conflicts)
        return {
            "priority": "high",
            "title": f"优先核对{fields}",
            "action": "打开下方冲突字段的原件，核对编号、出具机构及资料归属。",
            "supplement_draft": f"请核对本次复核资料中的{fields}。如原件有误或信息不全，请补交能确认相应字段的清晰资料，并注明更正内容。",
        }
    if missing:
        labels = "、".join(missing)
        return {
            "priority": "pending",
            "title": "补齐本次核验所选资料",
            "action": f"本次未选{labels}。请先从归档资料中选择相应版本。确认尚未归档时，可发起补件。",
            "supplement_draft": f"请补交本病例对应的{labels}，以便核对报告、交接登记与切片来源。",
        }
    if incomplete:
        labels = "、".join(ROLE_LABELS[role] for role in incomplete)
        return {
            "priority": "pending",
            "title": "先检查提取状态",
            "action": f"{labels}的字段提取尚未完成。请打开原件核对，或通知患者在病例资料页重新提取。",
            "supplement_draft": None,
        }
    if result["verification_status"] == "verified":
        return {
            "priority": "routine",
            "title": "按常规流程复核",
            "action": "本次所选版本的机构、病理号、蜡块号和切片号通过字段核验。请结合原件完成复核。",
            "supplement_draft": None,
        }
    return {
        "priority": "pending",
        "title": "人工核对缺少依据的字段",
        "action": "查看下方的字段依据和原件。确认原件信息缺失或识别不清时，再要求补交清晰版本。",
        "supplement_draft": None,
    }
