"""航行通告领域服务：字段、状态和动作来自业务配置，场景事件额外生成复航流转回执。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.reopening import hook_notice_action


class NoticeService(BaseModuleService):
    MODULE = "notice"
    ENTITY = "航行通告"
    OPERATION_TERM = "确认通告"
    ACTION_HOLD = None
    LIST_FIELDS = ["通告编号", "发布单位", "发布时间", "有效期限", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["通告编号", "发布单位", "发布时间"]
    # 「已到期」是有效期届满的事件状态，位于已确认之后、已撤回之前。
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已到期", "已撤回"]
    ACTION_RULES = {
        "确认通告": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "通告到期": "已到期",
        "受理续发": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        entry, message = super()._run_action(entry_id, action, values)
        if entry is not None:
            # H10/H11 的到期、续发受理、撤回都会留下航段状态流转回执，
            # 并同步航段缓存与路线待办（跨模块写入在同一事务内完成）。
            hook_notice_action(entry, action, values or {})
        return entry, message
