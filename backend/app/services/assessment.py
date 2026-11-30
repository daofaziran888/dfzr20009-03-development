"""考核评估领域服务：确认考评后联动更新学徒状态，校验学徒已确认。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class AssessmentService(BaseModuleService):
    MODULE = "assessment"
    ENTITY = "考核记录"
    OPERATION_TERM = "确认考评"
    ACTION_HOLD = None
    LIST_FIELDS = ["考核项目", "参评学员", "评分结果", "考评日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["考核项目", "参评学员", "评分结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认考评": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 校验参评学员是否存在且已确认
        apprentice_id = values.get("apprentice_id")
        if apprentice_id is not None:
            aid = int(apprentice_id) if not isinstance(apprentice_id, int) else apprentice_id
            apprentice = store.find("apprentice", aid)
            if apprentice is None:
                return None, [f"参评学员ID {apprentice_id} 不存在"]
            if apprentice.get("status") != "已确认":
                return None, [f"参评学员 {apprentice.get('学员姓名', '')} 状态为 {apprentice.get('status', '')}，须先确认学徒"]
            # 自动填充学员姓名
            values["参评学员"] = apprentice.get("学员姓名", values.get("参评学员", ""))

        entry, missing = super()._create_entry(values)
        if entry is not None and apprentice_id is not None:
            # 持久化学员关联，供证据看板按 apprentice_id 隔离同名学员的考评。
            entry["apprentice_id"] = aid
        return entry, missing

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            result = self._run_action(entry_id, action)
            if result[0] is None:
                return result
        # 撤回与评级指定材料关联的考评：失效送审材料并退回未签结论的轮次，
        # 使服务端能够阻止无依据的评议定案。
        if action == "撤回记录":
            from app.services.review import ReviewService
            ReviewService().invalidate_for_assessment(entry_id)
        return result

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["passed"] = sum(1 for r in rows if r.get("result") == "pass")
        base["failed"] = sum(1 for r in rows if r.get("result") == "fail")
        return base