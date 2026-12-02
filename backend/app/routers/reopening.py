"""航段复航调度台专用接口：看板、路线复航办理、通告事件、派巡安排、场景重置。

这些路径必须在通用资源路由 ``/api/{module}`` 之前注册（见 routers/__init__.py），
避免 ``/api/reopening/board`` 被 ``/api/{module}/{entry_id}`` 的整型路径抢先匹配。
业务判断全部在 app.services.reopening / app.services.patrol 中完成。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.patrol import apply_patrol, dispatch_patrol
from app.services.reopening import build_board, record_notice_event, reset_scenario, submit_reopening

router = APIRouter(prefix="/api", tags=["航段复航调度"])


class ReopenRequest(BaseModel):
    route_code: str | None = None
    as_of: str | None = None
    operator: str | None = None
    remark: str | None = None


class NoticeEventRequest(BaseModel):
    event: str  # expire（到期）/ accept（续发受理）/ withdraw（撤回）
    as_of: str | None = None
    operator: str | None = None
    remark: str | None = None


class PatrolApplyRequest(BaseModel):
    mode: str | None = None  # auto / segment / wait_full；缺省按 auto
    segments: list[str] = Field(default_factory=list)
    route_code: str | None = None
    班组: str | None = None
    班次: str | None = None
    计划日期: str | None = None
    船舶编号: str | None = None
    船舶名称: str | None = None
    operator: str | None = None
    as_of: str | None = None
    remark: str | None = None
    # 兼容中文申请方式
    申请方式: str | None = None
    指定航段: str | list[str] | None = None


class DispatchRequest(BaseModel):
    as_of: str | None = None
    operator: str | None = None
    remark: str | None = None


@router.get("/reopening/board")
def reopening_board(as_of: str | None = None) -> dict[str, Any]:
    """调度台全量看板：航段状态、相接通告链、路线待办、回执台账、派巡与船况。"""
    return build_board(as_of)


@router.post("/reopening/submit")
def reopening_submit(payload: ReopenRequest) -> dict[str, Any]:
    """调度员提交路线复航：只在确实开放的区段办理，出具航段复航办理回执。"""
    result = submit_reopening(payload.model_dump(exclude_none=True))
    return result


@router.post("/reopening/reset")
def reopening_reset() -> dict[str, Any]:
    """恢复 H10/H11/N1/N2 基准场景并清空运行期回执与派巡记录（验收/演示用）。"""
    return reset_scenario()


@router.post("/reopening/notices/{notice_code}/events")
def notice_event(notice_code: str, payload: NoticeEventRequest) -> dict[str, Any]:
    """通告到期 / 续发受理 / 撤回：驱动航段状态流转并生成回执。"""
    return record_notice_event(notice_code, payload.event.strip(), payload.model_dump(exclude_none=True))


@router.post("/patrol/apply")
def patrol_apply(payload: PatrolApplyRequest) -> dict[str, Any]:
    """从同一页提交当班派巡申请：自动安排 / 指定不受限航段 / 等待整条路线。"""
    return apply_patrol(payload.model_dump(exclude_none=True))


@router.post("/patrol/{patrol_id}/dispatch")
def patrol_dispatch(patrol_id: int, payload: DispatchRequest) -> dict[str, Any]:
    """把留船待航的整条路线申请在航段复航后安排出发。"""
    return dispatch_patrol(patrol_id, payload.model_dump(exclude_none=True))
