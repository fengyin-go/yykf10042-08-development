"""当班派巡申请领域服务：同一班仅有一艘巡检船，凭复航回执安排这一个班次。

三种申请方式：
- ``auto`` 当班自动（班组未指定拆段或等待）：系统按最新复航回执/实时封闭判定，
  把当前确实开放的航段安排为一个班次；场景基准下开放的只有 N2，于是派 N2 单巡。
- ``segment`` 指定航段（占用不受限航段）：所选航段必须全部开放，否则说明哪个
  航段仍受限；单巡 N2 只覆盖 N2，不会为 N1 提前放行。
- ``wait_full`` 等待整条路线：为唯一巡检船登记「留船待航」，等 H11 撤回、
  N1 取得复航回执后再「安排出发」，一次巡完 N1+N2。

同一班组+班次内，巡检船只能有一个有效占用（待安排/已安排/留船待航），
不能把船同时排给两趟；办结或撤回后释放。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.reopening import (
    EVENT_KIND,
    ROUTE_CODE,
    SCENARIO_NOW,
    VESSEL_CODE,
    as_list,
    build_receipt,
    fmt_dt,
    next_code,
    next_id,
    parse_dt,
    route_evaluation,
    scenario_route,
    store,
)

PATROL_MODULE = "patrol"
ACTIVE_STATUSES = {"待安排", "已安排", "留船待航"}


def normalize_mode(values: dict[str, Any]) -> tuple[str, list[str]]:
    """把前端/接口传入的申请方式归一为 auto / segment / wait_full 与指定航段。"""
    raw_mode = str(values.get("mode") or "").strip().lower()
    raw_text = " ".join(str(values.get(key) or "") for key in ("申请方式", "方式", "request_type"))
    segments = as_list(values.get("segments") or values.get("指定航段") or values.get("申请航段"))
    if raw_mode in {"segment", "split", "segments"} or "指定" in raw_text or "拆段" in raw_text:
        return "segment", [s for s in segments if s]
    if raw_mode in {"wait", "wait_full", "waiting"} or "等待" in raw_text or "整条路线" in raw_text or "全路线" in raw_text:
        return "wait_full", segments
    # 未指定拆段或等待 -> 当班自动
    return "auto", segments


def shift_key_of(values: dict[str, Any]) -> tuple[str, str, str]:
    date = str(values.get("计划日期") or values.get("shift_date") or "2026-09-03")
    team = str(values.get("班组") or values.get("team") or "巡检一班")
    shift = str(values.get("班次") or values.get("shift") or "早班")
    return date, team, shift


def capacity_conflict(
    patrols: list[dict[str, Any]],
    shift_key: tuple[str, str, str],
    vessel_code: str = VESSEL_CODE,
    *,
    exclude_id: int | None = None,
) -> dict[str, Any] | None:
    date, team, shift = shift_key
    key = f"{date}|{team}|{shift}"
    for row in patrols:
        if exclude_id is not None and row.get("id") == exclude_id:
            continue
        if str(row.get("status")) not in ACTIVE_STATUSES:
            continue
        if str(row.get("shift_key") or ""):
            if str(row.get("shift_key")) != key:
                continue
        elif not (
            str(row.get("计划日期") or "") == date
            and str(row.get("船员班组") or "") == team
            and shift in str(row.get("计划班次") or "")
        ):
            continue
        if vessel_code and str(row.get("船舶编号") or "") not in {"", vessel_code}:
            continue
        return row
    return None


def basis_receipt(receipts: list[dict[str, Any]], route_code: str) -> dict[str, Any] | None:
    route_receipts = [r for r in receipts if str(r.get("路线编号") or "") == route_code]
    if not route_receipts:
        return None
    return sorted(route_receipts, key=lambda r: int(r.get("id", 0) or 0))[-1]


def ensure_basis_receipt(
    receipts: list[dict[str, Any]],
    route: dict[str, Any],
    notices: list[dict[str, Any]],
    values: dict[str, Any],
) -> dict[str, Any]:
    """派巡必须凭复航回执；台账为空时先补一张当前区段核对回执。"""
    route_code = str(route.get("路线编码") or ROUTE_CODE)
    existing = basis_receipt(receipts, route_code)
    if existing is not None:
        return existing
    as_of = values.get("as_of") or SCENARIO_NOW
    evaluation = route_evaluation(route, notices, as_of)
    transitions = [
        {
            "segment": view["code"],
            "before": view["state"],
            "after": view["state"],
            "text": f"{view['code']} 当前判定：{view['state']}（{view['chain_text']}），作为派巡安排依据",
        }
        for view in evaluation["segments"]
    ]
    receipt = build_receipt(
        receipts,
        kind=EVENT_KIND["patrol_basis"],
        event="patrol_basis",
        route_code=route_code,
        all_segments=[v["code"] for v in evaluation["segments"]],
        reopened=[],
        transitions=transitions,
        notice_codes=[],
        conclusion="派巡依据核对",
        message="派巡申请前自动核对航段开放状态并留痕，系统凭本回执安排班次。",
        operator=str(values.get("operator") or "调度员·林舟"),
        as_of=as_of,
        todo="派巡安排依据已生成",
    )
    receipts.append(receipt)
    return receipt


def make_patrol_row(
    patrols: list[dict[str, Any]],
    *,
    code: str,
    mode: str,
    values: dict[str, Any],
    shift_key: tuple[str, str, str],
    route: dict[str, Any],
    coverage: list[str],
    status: str,
    trip_type: str,
    result_text: str,
    vessel_hold: str,
    receipt_no: str,
    message: str,
) -> dict[str, Any]:
    date, team, shift = shift_key
    as_of = values.get("as_of") or SCENARIO_NOW
    vessel_name = str(values.get("船舶名称") or "巡标01（巡检一班唯一巡检船）")
    vessel_code = str(values.get("船舶编号") or VESSEL_CODE)
    requested = as_list(values.get("segments") or values.get("指定航段"))
    apply_text = {
        "auto": "当班自动（未指定拆段或等待，凭复航回执安排）",
        "segment": f"指定航段（占用不受限航段：{'、'.join(requested) or '未填'}）",
        "wait_full": "等待原路线全部可用（为整条路线留船）",
    }[mode]
    return {
        "id": next_id(patrols),
        "status": status,
        "pending": status == "待安排",
        "abnormal": False,
        "申请编号": code,
        "计划日期": date,
        "计划班次": shift,
        "船员班组": team,
        "巡检船舶": vessel_name,
        "路线编号": str(route.get("路线编码") or ROUTE_CODE),
        "申请方式": apply_text,
        "申请航段": "、".join(requested) if requested else ("未指定（按复航回执安排）" if mode == "auto" else "N1、N2"),
        "安排结果": result_text,
        "覆盖航段": "、".join(coverage),
        "船舶占用": vessel_hold,
        "依据回执": receipt_no,
        "登记编号": code,
        "负责人": str(values.get("operator") or "船长·周航"),
        "附注": message,
        "mode": mode,
        "segments": list(coverage),
        "requested_segments": requested,
        "shift_key": f"{date}|{team}|{shift}",
        "vessel_code": vessel_code,
        "trip_type": trip_type,
        "arranged_at": fmt_dt(as_of),
        "as_of": parse_dt(as_of).isoformat(),
    }


def mark_vessel(vessels: list[dict[str, Any]], patrol_row: dict[str, Any], *, occupied: bool) -> None:
    vessel = next(
        (v for v in vessels if str(v.get("船舶编号") or v.get("登记编号")) == patrol_row.get("vessel_code")),
        None,
    )
    if vessel is None:
        return
    vessel["当前班次占用"] = patrol_row["申请编号"] if occupied else f"留船待航（{patrol_row['申请编号']}）"
    vessel["船舶状态"] = "当班已派" if occupied else "留船待航"


def _closed_reason(evaluation: dict[str, Any], seg: str) -> str:
    for view in evaluation["segments"]:
        if view["code"] == seg:
            codes = "、".join(n["code"] for n in view["active_notices"]) or "未知通告"
            return f"{seg} 仍受 {codes} 封闭（{view['chain_text']}）"
    return f"{seg} 仍受限"


def apply_patrol(values: dict[str, Any] | None = None) -> dict[str, Any]:
    """提交一次当班派巡申请并立即完成班次安排（自定义调度接口）。"""
    values = values or {}
    mode, requested = normalize_mode(values)
    sk = shift_key_of(values)

    with store.edit_many(["patrol", "reopening", "notice", "route", "vessel"]) as (_, ws):
        patrols = ws["patrol"]
        receipts = ws["reopening"]
        notices = ws["notice"]
        routes = ws["route"]
        vessels = ws["vessel"]
        route = scenario_route(routes, values.get("route_code"))
        if route is None:
            return {"ok": False, "message": f"未找到路线 {values.get('route_code') or ROUTE_CODE}"}

        route_segs = [str(s) for s in (route.get("航段列表") or ["N1", "N2"])]
        evaluation = route_evaluation(route, notices, values.get("as_of") or SCENARIO_NOW)
        open_segs = evaluation["open_segments"]
        closed_segs = evaluation["closed_segments"]

        # 航段可行性先于船容量校验：请求本身落在封闭航段上时，
        # 无论船是否已被占用都应先得到「该航段仍受限」的业务结论。
        if mode == "segment":
            if not requested:
                return {"ok": False, "message": "指定航段方式需要选择至少一个不受限航段（如 N2）。"}
            invalid = [s for s in requested if s not in route_segs]
            if invalid:
                return {"ok": False, "message": f"所选航段 {'、'.join(invalid)} 不属于路线 {route.get('登记编号')}。"}
            blocked = [s for s in requested if s in closed_segs]
            if blocked:
                return {
                    "ok": False,
                    "message": (
                        f"所选航段 {'、'.join(blocked)} 此时仍受限："
                        + "；".join(_closed_reason(evaluation, s) for s in blocked)
                        + "。只能在确实开放的区段上派巡；N1 不能借 N2 单巡提前放行。"
                    ),
                }

        conflict = capacity_conflict(patrols, sk)
        if conflict is not None:
            return {
                "ok": False,
                "message": (
                    f"同一班仅有一艘巡检船，{conflict.get('申请编号')} 已处于「{conflict.get('status')}」"
                    f"（覆盖 {conflict.get('覆盖航段')}），不能把船同时排给两趟；"
                    "请先办结/撤回原申请，或改用其他班次（如下一趟）。"
                ),
            }

        basis = ensure_basis_receipt(receipts, route, notices, values)
        receipt_no = basis["回执编号"]
        date = sk[0]
        code = next_code(patrols, "申请编号", "PAT", date.replace("-", ""))

        if mode == "wait_full":
            if closed_segs:
                reason = "；".join(_closed_reason(evaluation, s) for s in closed_segs)
                message = (
                    f"已登记「等待原路线全部可用」派巡申请 {code}：{reason}，"
                    f"船保留给路线 {route.get('登记编号')} 整条 {'、'.join(route_segs)} 一次巡完，不先派 N2。"
                )
            else:
                message = (
                    f"已登记等待申请 {code}：路线全部航段已开放，可直接安排出发，"
                    f"巡标01 将一次巡完 {'、'.join(route_segs)}。"
                )
            row = make_patrol_row(
                patrols, code=code, mode=mode, values=values, shift_key=sk, route=route,
                coverage=route_segs, status="留船待航", trip_type="reserved_full",
                result_text=f"已为整条路线 {'、'.join(route_segs)} 预留巡标01，待全部航段开放后一次巡完",
                vessel_hold=f"留船：{values.get('船舶名称') or '巡标01'} 为本班整条路线预留，暂不出发",
                receipt_no=receipt_no, message=message,
            )
            patrols.append(row)
            mark_vessel(vessels, row, occupied=False)
            return {"ok": True, "message": message, "patrol": row, "evaluation": evaluation}

        if mode == "segment":
            # 航段合法性与封闭校验已在容量检查之前完成。
            coverage = requested
            message = (
                f"派巡申请 {code} 已安排：本班次单巡 {'、'.join(coverage)}，可让该段今天先办结；"
                f"依据复航回执 {receipt_no}。"
                + (f"未覆盖航段 {'、'.join(closed_segs)} 仍受限，本次不提前放行；" if closed_segs else "")
                + "巡标01 同一班仅一艘，本出发时段已占用，不再排第二趟。"
            )
            row = make_patrol_row(
                patrols, code=code, mode=mode, values=values, shift_key=sk, route=route,
                coverage=coverage, status="已安排", trip_type="segment_solo",
                result_text=f"本班次派巡 {'、'.join(coverage)} 单段作业（凭回执 {receipt_no}）",
                vessel_hold=f"已占用当班出发时段：巡标01 仅执行 {'、'.join(coverage)} 一趟",
                receipt_no=receipt_no, message=message,
            )
            patrols.append(row)
            mark_vessel(vessels, row, occupied=True)
            return {"ok": True, "message": message, "patrol": row, "evaluation": evaluation}

        # auto：未指定拆段或等待 —— 系统凭复航回执安排这一个班次
        if not open_segs:
            return {
                "ok": False,
                "message": "当前路线没有确实开放的航段，当班自动派巡无法安排；可改提「等待整条路线」申请留船。",
                "evaluation": evaluation,
            }
        if set(open_segs) == set(route_segs):
            message = (
                f"系统凭回执 {receipt_no} 安排当班派巡 {code}：路线全部航段开放，"
                f"巡标01 一次巡完 {'、'.join(route_segs)}。"
            )
            row = make_patrol_row(
                patrols, code=code, mode=mode, values=values, shift_key=sk, route=route,
                coverage=route_segs, status="已安排", trip_type="full_route",
                result_text=f"全部航段开放，本班次一次巡完 {'、'.join(route_segs)}（凭回执 {receipt_no}）",
                vessel_hold="已占用当班出发时段：巡标01 执行整条路线一趟",
                receipt_no=receipt_no, message=message,
            )
            patrols.append(row)
            mark_vessel(vessels, row, occupied=True)
            return {"ok": True, "message": message, "patrol": row, "evaluation": evaluation}

        coverage = open_segs
        notice_text = "；".join(_closed_reason(evaluation, s) for s in closed_segs)
        message = (
            f"班组未指定拆段或等待，系统凭复航回执 {receipt_no} 安排这一个班次（申请 {code}）："
            f"先派巡确实开放的 {'、'.join(coverage)}（可今天先办结）；{notice_text}。"
            f"单巡 {'、'.join(coverage)} 只覆盖该段，不为 {'、'.join(closed_segs)} 提前放行；"
            "同一班仅有巡标01 一艘船，本出发时段已排这一趟，不能同时排两趟。"
        )
        row = make_patrol_row(
            patrols, code=code, mode=mode, values=values, shift_key=sk, route=route,
            coverage=coverage, status="已安排", trip_type="segment_solo",
            result_text=f"当班自动安排：派 {'、'.join(coverage)} 单巡；{'、'.join(closed_segs)} 连续封闭不纳入",
            vessel_hold=f"已占用当班出发时段：巡标01 仅执行 {'、'.join(coverage)} 一趟",
            receipt_no=receipt_no, message=message,
        )
        patrols.append(row)
        mark_vessel(vessels, row, occupied=True)
        return {"ok": True, "message": message, "patrol": row, "evaluation": evaluation}


def promote_patrol_entry(entry: dict[str, Any], values: dict[str, Any] | None = None) -> tuple[bool, str]:
    """通用动作「安排出发」在 patrol 编辑事务内直接提升留船申请（不另开事务）。"""
    values = values or {}
    if str(entry.get("status")) != "留船待航":
        return False, f"申请 {entry.get('申请编号')} 当前状态为 {entry.get('status')}，无需安排出发"
    notices = store.rows("notice")
    receipts = store.rows("reopening")
    routes = store.rows("route")
    route = scenario_route(routes, entry.get("路线编号")) or {}
    evaluation = route_evaluation(route, notices, values.get("as_of") or SCENARIO_NOW)
    if evaluation["closed_segments"]:
        return False, (
            f"申请 {entry.get('申请编号')} 暂不能出发：{'、'.join(evaluation['closed_segments'])} "
            "仍连续封闭，留船状态保持；撤回 H11 并取得复航回执后再安排。"
        )
    basis = basis_receipt(receipts, str(route.get("路线编码") or ROUTE_CODE))
    receipt_no = basis["回执编号"] if basis else str(entry.get("依据回执") or "")
    route_segs = evaluation["open_segments"] or route.get("航段列表") or ["N1", "N2"]
    entry["status"] = "已安排"
    entry["pending"] = False
    entry["abnormal"] = False
    entry["segments"] = list(route_segs)
    entry["覆盖航段"] = "、".join(route_segs)
    entry["trip_type"] = "full_route"
    entry["安排结果"] = f"复航后安排出发：下一趟可派整条路线 {'、'.join(route_segs)} 一次巡完（依据回执 {receipt_no}）"
    entry["船舶占用"] = f"已占用下一趟出发时段：巡标01 执行整条路线 {'、'.join(route_segs)}"
    entry["依据回执"] = receipt_no
    entry["dispatched_at"] = fmt_dt(values.get("as_of") or SCENARIO_NOW)
    entry["附注"] = (
        f"H11 撤回后航段全部开放，凭新回执 {receipt_no} 安排下一趟：实际可派到 "
        f"{'、'.join(route_segs)}（原路线全段）；原排期依据仍为 H10。"
    )
    return True, entry["附注"]


def dispatch_patrol(patrol_id: int, values: dict[str, Any] | None = None) -> dict[str, Any]:
    """自定义调度接口：把「留船待航」申请安排出发（独立事务版本）。"""
    with store.edit_many(["patrol"]) as (_, ws):
        row = next((p for p in ws["patrol"] if int(p.get("id", 0)) == int(patrol_id)), None)
        if row is None:
            return {"ok": False, "message": f"派巡申请 {patrol_id} 不存在"}
        ok, message = promote_patrol_entry(row, values)
        if not ok:
            return {"ok": False, "message": message}
        return {"ok": True, "message": message, "patrol": row}


class PatrolService(BaseModuleService):
    MODULE = PATROL_MODULE
    ENTITY = "派巡申请"
    OPERATION_TERM = "安排班次"
    LIST_FIELDS = [
        "申请编号", "计划日期", "计划班次", "船员班组", "巡检船舶", "路线编号",
        "申请方式", "申请航段", "安排结果", "覆盖航段", "船舶占用", "依据回执",
        "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["申请编号", "船员班组", "申请方式"]
    STATUS_ORDER = ["待安排", "已安排", "留船待航", "已办结", "已驳回", "已撤回"]
    ACTION_RULES = {
        "安排班次": "已安排",
        "安排出发": "已安排",
        "办结班次": "已办结",
        "留船待航": "留船待航",
        "驳回申请": "已驳回",
        "撤回申请": "已撤回",
    }
    NEGATIVE_ACTIONS = ["驳回申请", "撤回申请"]

    def _run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        if action == "安排出发":
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            ok, message = promote_patrol_entry(entry, values or {})
            return (entry if ok else None), message
        return super()._run_action(entry_id, action, values)
