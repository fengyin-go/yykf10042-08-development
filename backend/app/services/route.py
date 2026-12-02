"""巡检路线领域服务：状态流转骨架复用基类，恢复确认必须通过复航回执闸门。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.reopening import apply_route_confirmed, route_confirm_gate


class RouteService(BaseModuleService):
    MODULE = "route"
    ENTITY = "巡检路线"
    OPERATION_TERM = "确认路线"
    ACTION_HOLD = None
    LIST_FIELDS = ["路线名称", "包含航段", "巡检周期", "优先级", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["路线名称", "包含航段", "巡检周期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认路线": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        if action == "确认路线":
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            allowed, payload = route_confirm_gate(entry, values or {})
            if not allowed:
                # 连续封闭未解除 / 缺少回执：保持原状态，路线待办由回执流程同步。
                return None, payload
            entry, message = super()._run_action(entry_id, action, values)
            if entry is not None:
                apply_route_confirmed(entry, payload)
                message = f"{message}，凭复航回执 {payload['回执编号']} 恢复确认（原排期依据 H10 保留）"
            return entry, message
        return super()._run_action(entry_id, action, values)
