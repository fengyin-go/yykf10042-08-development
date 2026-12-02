"""航段复航办理回执领域服务与复航编排引擎。

业务背景（S11 场景）：
- 航段 N1 同时被两份首尾相接的封闭通告覆盖：H10 在场景基准时刻到期，
  续发通告 H11 同一时刻即时生效，因此 N1 处于「连续封闭」，不能办理复航。
- N2 不受任何通告封闭，可单独派巡。
- 调度员提交路线复航时，系统只对「确实开放 / 实际解除封闭」的航段出具复航范围；
  通告到期、续发受理、撤回三类事件都会生成流转回执，记录航段状态前后变化。
- 原路线任务（SCHE-R1-01）出航时采用的通告编号 H10 作为排期依据永久保留，
  路线只能凭最新复航回执恢复确认。

跨模块写入统一走 ``store.edit_many``（自定义路由）或活动事务连接
（通用资源动作钩子），状态判断全部集中在本文件，路由层不做业务判断。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# ---- 场景基准常量 ---------------------------------------------------------
SCENARIO_DATE = "2026-09-03"
SCENARIO_NOW = "2026-09-03T08:00:00"  # H10 到期时刻 == H11 生效时刻
ROUTE_CODE = "R-N1N2"
TEAM_CODE = "TEAM-1"
VESSEL_CODE = "VES-PATROL-01"
SHIFT_DATE = SCENARIO_DATE
SHIFT_NAME = "早班"
SCENARIO_NOTICE_CODES = {"H10", "H11"}
SCENARIO_SEGMENTS = ["N1", "N2"]

RECEIPT_MODULE = "reopening"
PATROL_MODULE = "patrol"

# 通告通用动作 -> 复航事件
NOTICE_ACTION_EVENT = {
    "通告到期": "expire",
    "受理续发": "accept",
    "确认通告": "accept",
    "撤回记录": "withdraw",
}
EVENT_KIND = {
    "route_submit": "路线复航办理",
    "notice_expire": "通告到期流转",
    "notice_accept": "续发受理流转",
    "notice_withdraw": "通告撤回复航",
    "patrol_basis": "派巡依据核对",
}


# ---- 基础工具 -------------------------------------------------------------
def parse_dt(value: Any) -> datetime:
    """把种子里的多种时间写法解析为 datetime；缺省回到场景基准时刻。"""
    if isinstance(value, datetime):
        return value
    if value is None or str(value).strip() == "":
        return datetime.fromisoformat(SCENARIO_NOW)
    text = str(value).strip().replace("Z", "")
    if text.lower() == "now":
        return datetime.now()
    for fmt in (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M",
        "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return datetime.fromisoformat(SCENARIO_NOW)


def fmt_dt(value: Any) -> str:
    return parse_dt(value).strftime("%Y-%m-%d %H:%M")


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def next_code(rows: list[dict[str, Any]], field: str, prefix: str, date_compact: str) -> str:
    """生成 ``前缀-日期-序号`` 形式的业务编号，序号按台账现有编号取最大值。"""
    seq = 0
    pattern = re.compile(r"(\d+)\s*$")
    for row in rows:
        match = pattern.search(str(row.get(field) or row.get("登记编号") or ""))
        if match:
            seq = max(seq, int(match.group(1)))
    return f"{prefix}-{date_compact}-{seq + 1:02d}"


def as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if value is None:
        return []
    parts = re.split(r"[、,，;/\s]+", str(value))
    return [part.strip() for part in parts if part.strip()]


def route_segments(route: dict[str, Any]) -> list[str]:
    segs = as_list(route.get("航段列表"))
    if segs:
        return segs
    segs = [s for s in as_list(route.get("包含航段")) if re.fullmatch(r"N\d+", s)]
    return segs or list(SCENARIO_SEGMENTS)


def notice_segments(notice: dict[str, Any]) -> list[str]:
    segs = as_list(notice.get("封闭航段"))
    if segs:
        return segs
    return as_list(notice.get("影响范围"))


def find_by_code(rows: list[dict[str, Any]], code: str | None, fields: tuple[str, ...]) -> dict[str, Any] | None:
    if not code:
        return None
    for row in rows:
        for field in fields:
            if str(row.get(field) or "") == str(code):
                return row
    return None


def scenario_route(routes: list[dict[str, Any]], code: str | None = None) -> dict[str, Any] | None:
    route = find_by_code(routes, code or ROUTE_CODE, ("路线编码", "登记编号"))
    if route is not None:
        return route
    return next((r for r in routes if r.get("路线编码") == ROUTE_CODE), None)


# ---- 封闭状态与相接链 ------------------------------------------------------
def notice_is_active(notice: dict[str, Any]) -> bool:
    """通告当前是否构成有效封闭依据。

    工作流状态（status）与业务状态（业务状态）任一表明撤回/到期/待受理即失效；
    种子里 H10/H11 均为 已确认 + 生效中。
    """
    if str(notice.get("status") or "") == "已撤回":
        return False
    biz = str(notice.get("业务状态") or "")
    if biz in {"已撤回", "已到期", "待受理", "草稿", "作废"}:
        return False
    return True


def active_closures(notices: list[dict[str, Any]], seg: str) -> list[dict[str, Any]]:
    return [
        notice
        for notice in notices
        if seg in notice_segments(notice) and notice_is_active(notice)
    ]


def _interval(notice: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    start = notice.get("生效起")
    end = notice.get("生效止")
    return (parse_dt(start) if start else None, parse_dt(end) if end else None)


def build_chain_summary(notices: list[dict[str, Any]], seg: str) -> list[dict[str, Any]]:
    """把覆盖同一航段、时间首尾相接（容差 1 小时）的通告串成封闭链。"""
    related = [n for n in notices if seg in notice_segments(n)]
    related.sort(key=lambda n: (_interval(n)[0] or datetime.max))
    chains: list[list[dict[str, Any]]] = []
    used: set[int] = set()
    for seed in related:
        if seed["id"] in used:
            continue
        chain = [seed]
        used.add(seed["id"])
        growing = True
        while growing:
            growing = False
            for candidate in related:
                if candidate["id"] in used:
                    continue
                for member in chain:
                    _, member_end = _interval(member)
                    cand_start, _ = _interval(candidate)
                    if member_end and cand_start and abs(
                        (cand_start - member_end).total_seconds()
                    ) <= 3600:
                        chain.append(candidate)
                        used.add(candidate["id"])
                        growing = True
                        break
        chains.append(chain)

    summaries = []
    for chain in chains:
        codes = [str(n.get("通告编号")) for n in chain]
        adjacent = len(chain) > 1
        adjacency_detail = []
        for left, right in zip(chain, chain[1:]):
            _, left_end = _interval(left)
            right_start, _ = _interval(right)
            gap = (right_start - left_end).total_seconds() if (left_end and right_start) else None
            adjacency_detail.append(
                {
                    "from": str(left.get("通告编号")),
                    "to": str(right.get("通告编号")),
                    "gap_seconds": gap,
                    "touching": gap is not None and abs(gap) <= 3600,
                }
            )
        summaries.append(
            {
                "segment": seg,
                "notice_codes": codes,
                "adjacent": adjacent,
                "adjacency": adjacency_detail,
                "continuous_closure": adjacent and all(item["touching"] for item in adjacency_detail),
                "text": "、".join(codes)
                + (" 首尾相接，连续封闭" if adjacent and all(i["touching"] for i in adjacency_detail) else ""),
            }
        )
    return summaries


def segment_view(seg: str, notices: list[dict[str, Any]], as_of: Any = None) -> dict[str, Any]:
    active = active_closures(notices, seg)
    chains = build_chain_summary(notices, seg)
    t = parse_dt(as_of)
    covering_now = [
        n
        for n in active
        if (not _interval(n)[0] or _interval(n)[0] <= t)
        and (not _interval(n)[1] or t <= _interval(n)[1] or str(n.get("业务状态")) == "生效中")
    ]
    closed = bool(active)
    return {
        "code": seg,
        "state": "封闭" if closed else "开放",
        "open": not closed,
        "active_notices": [
            {
                "code": str(n.get("通告编号")),
                "status": n.get("status"),
                "biz_state": n.get("业务状态") or "生效中",
                "validity": n.get("有效期限") or "",
                "category": n.get("通告类别") or "",
            }
            for n in active
        ],
        "chains": chains,
        "chain_text": "；".join(c["text"] for c in chains) or "无封闭通告链",
        "evaluated_at": fmt_dt(t),
    }


def route_evaluation(route: dict[str, Any], notices: list[dict[str, Any]], as_of: Any = None) -> dict[str, Any]:
    segs = route_segments(route)
    views = [segment_view(seg, notices, as_of) for seg in segs]
    open_segments = [v["code"] for v in views if v["open"]]
    closed_segments = [v["code"] for v in views if not v["open"]]
    return {
        "route_code": str(route.get("路线编码") or route.get("登记编号") or ROUTE_CODE),
        "segments": views,
        "open_segments": open_segments,
        "closed_segments": closed_segments,
        "can_confirm": not closed_segments,
    }


# ---- 回执构造 -------------------------------------------------------------
def build_receipt(
    receipts: list[dict[str, Any]],
    *,
    kind: str,
    event: str,
    route_code: str,
    all_segments: list[str],
    reopened: list[str],
    transitions: list[dict[str, Any]],
    notice_codes: list[str],
    conclusion: str,
    message: str,
    operator: str,
    as_of: Any,
    todo: str,
) -> dict[str, Any]:
    moment = parse_dt(as_of)
    receipt_no = next_code(receipts, "回执编号", "FH", moment.strftime("%Y%m%d"))
    receipt = {
        "id": next_id(receipts),
        "status": "已回执",
        "pending": False,
        "abnormal": False,
        "回执编号": receipt_no,
        "办理类型": kind,
        "路线编号": route_code,
        "航段范围": "、".join(all_segments) or "—",
        "复航范围": "、".join(reopened) if reopened else "无",
        "触发通告": "、".join(notice_codes) if notice_codes else "—",
        "状态流转": "；".join(t["text"] for t in transitions),
        "办理结论": conclusion,
        "办理时间": fmt_dt(moment),
        "调度员": operator,
        "同步待办": todo,
        "附注": message,
        # 结构化明细，供调度台与外部核对
        "event": event,
        "reopened_segments": list(reopened),
        "segment_transitions": transitions,
        "notice_codes": list(notice_codes),
        "operator": operator,
        "as_of": moment.isoformat(),
    }
    return receipt


def _transition(seg: str, before: str, after: str, text: str, **extra: Any) -> dict[str, Any]:
    return {"segment": seg, "before": before, "after": after, "text": text, **extra}


def sync_waterway_cache(water_rows: list[dict[str, Any]], notices: list[dict[str, Any]], segs: list[str]) -> None:
    """把航段台账上的通航状态缓存刷新为引擎判定结果。"""
    for row in water_rows:
        code = str(row.get("航段编码") or row.get("登记编号") or "")
        if code not in segs:
            continue
        view = segment_view(code, notices)
        row["通航状态"] = view["state"]
        if view["open"]:
            row["受限原因"] = ""
        else:
            row["受限原因"] = "；".join(n["code"] for n in view["active_notices"]) or "封闭"


def sync_route_todo(
    route: dict[str, Any],
    evaluation: dict[str, Any],
    receipt: dict[str, Any],
    *,
    confirmed: bool = False,
) -> None:
    route["最新复航回执"] = receipt["回执编号"]
    if confirmed:
        route["status"] = "已确认"
        route["pending"] = False
        route["路线状态"] = "已恢复确认"
        route["确认依据回执"] = receipt["回执编号"]
        basis = route.get("出航通告编号") or route.get("原排期依据") or "H10"
        route["复航待办"] = (
            f"已凭航段复航办理回执 {receipt['回执编号']} 恢复确认，复航范围：{receipt['复航范围']}；"
            f"原路线任务出航依据 {basis} 保持不变。"
        )
        return
    if evaluation["closed_segments"]:
        route["路线状态"] = "待复航确认"
        route["复航待办"] = (
            f"回执 {receipt['回执编号']} 结论：航段 {'、'.join(evaluation['closed_segments'])} 仍连续封闭，"
            f"整条路线暂不能恢复确认；开放区段 {'、'.join(evaluation['open_segments']) or '无'} 可单独派巡。"
        )
    else:
        route["路线状态"] = "可恢复确认"
        route["复航待办"] = (
            f"回执 {receipt['回执编号']} 确认全部航段开放（复航范围：{receipt['复航范围']}），"
            "可按原路线重新确认；原排期依据保持 H10。"
        )


# ---- 路线复航办理（调度员提交入口） ---------------------------------------
def submit_reopening(values: dict[str, Any] | None = None) -> dict[str, Any]:
    values = values or {}
    as_of = values.get("as_of") or SCENARIO_NOW
    operator = str(values.get("operator") or "调度员·林舟")
    route_code = values.get("route_code") or ROUTE_CODE

    with store.edit_many(
        ["reopening", "route", "waterway", "notice"]
    ) as (_, ws):
        receipts = ws["reopening"]
        routes = ws["route"]
        waters = ws["waterway"]
        notices = ws["notice"]
        route = scenario_route(routes, route_code)
        if route is None:
            return {"ok": False, "message": f"未找到路线 {route_code}，无法办理复航"}

        evaluation = route_evaluation(route, notices, as_of)
        transitions: list[dict[str, Any]] = []
        reopened: list[str] = []
        notice_codes: list[str] = []
        for view in evaluation["segments"]:
            seg = view["code"]
            codes = [n["code"] for n in view["active_notices"]]
            notice_codes.extend(codes)
            if not view["open"]:
                chain_text = view["chain_text"]
                transitions.append(
                    _transition(
                        seg, "封闭", "封闭",
                        f"{seg}：{chain_text}，提交复航时仍无确实开放窗口，不予复航",
                        decision="不予复航",
                        chain=view["chains"],
                    )
                )
            else:
                had_closure = any(seg in notice_segments(n) for n in notices)
                if had_closure:
                    reopened.append(seg)
                    transitions.append(
                        _transition(
                            seg, "封闭", "开放",
                            f"{seg}：封闭已实际解除，本次复航范围包含 {seg}",
                            decision="准予复航",
                        )
                    )
                else:
                    transitions.append(
                        _transition(
                            seg, "开放", "开放",
                            f"{seg}：无封闭通告覆盖，本就不受限，不在本次解除范围",
                            decision="无需办理",
                        )
                    )

        notice_codes = list(dict.fromkeys(notice_codes))
        blocked = evaluation["closed_segments"]
        if reopened and blocked:
            conclusion = "部分复航"
        elif reopened:
            conclusion = "准予复航"
        elif blocked:
            conclusion = "不予复航（连续封闭）"
        else:
            conclusion = "无需复航（区段均开放）"

        if blocked:
            message = (
                f"路线 {evaluation['route_code']} 复航办理完成：{'、'.join(blocked)} "
                "受相接通告连续封闭，只能在确实开放的区段办理，本次未将其列入复航范围；"
                f"开放区段 {'、'.join(evaluation['open_segments']) or '无'} 不受影响。"
            )
        elif reopened:
            message = (
                f"路线 {evaluation['route_code']} 复航办理完成，实际解除封闭区段："
                f"{'、'.join(reopened)}，已出具回执并同步路线待办。"
            )
        else:
            message = f"路线 {evaluation['route_code']} 全部航段本就开放，无实际解除封闭的区段，回执已留痕。"

        todo = f"路线待办已同步：{conclusion}；{message}"
        receipt = build_receipt(
            receipts,
            kind=EVENT_KIND["route_submit"],
            event="route_submit",
            route_code=evaluation["route_code"],
            all_segments=[view["code"] for view in evaluation["segments"]],
            reopened=reopened,
            transitions=transitions,
            notice_codes=notice_codes,
            conclusion=conclusion,
            message=message,
            operator=operator,
            as_of=as_of,
            todo=todo,
        )
        receipts.append(receipt)
        sync_waterway_cache(waters, notices, [v["code"] for v in evaluation["segments"]])
        sync_route_todo(route, evaluation, receipt)

    board = build_board(as_of)
    return {"ok": True, "message": message, "receipt": receipt, "evaluation": evaluation, "board": board}


# ---- 通告事件（到期 / 续发受理 / 撤回） -----------------------------------
def _apply_notice_lifecycle(notice: dict[str, Any], event: str) -> None:
    if event == "expire":
        notice["status"] = "已到期"
        notice["pending"] = False
        notice["abnormal"] = False
        notice["业务状态"] = "已到期"
        notice["事件状态"] = "已到期"
    elif event == "accept":
        notice["status"] = "已确认"
        notice["pending"] = False
        notice["abnormal"] = False
        notice["业务状态"] = "生效中"
        notice["事件状态"] = "续发生效"
    elif event == "withdraw":
        notice["status"] = "已撤回"
        notice["pending"] = False
        notice["abnormal"] = True
        notice["业务状态"] = "已撤回"
        notice["事件状态"] = "已撤回"


def record_notice_event(code: str, event: str, values: dict[str, Any] | None = None) -> dict[str, Any]:
    values = values or {}
    as_of = values.get("as_of") or SCENARIO_NOW
    operator = str(values.get("operator") or "调度员·林舟")
    if event not in {"expire", "accept", "withdraw"}:
        return {"ok": False, "message": f"不支持的通告事件：{event}"}

    with store.edit_many(["notice", "reopening", "waterway", "route"]) as (_, ws):
        notices = ws["notice"]
        receipts = ws["reopening"]
        waters = ws["waterway"]
        routes = ws["route"]
        notice = find_by_code(notices, str(code), ("通告编号", "登记编号"))
        if notice is None:
            return {"ok": False, "message": f"未找到通告 {code}"}

        _apply_notice_lifecycle(notice, event)
        seg_codes = notice_segments(notice) or SCENARIO_SEGMENTS
        route = scenario_route(routes)
        route_code = str(route.get("路线编码") or ROUTE_CODE) if route else ROUTE_CODE

        transitions: list[dict[str, Any]] = []
        reopened: list[str] = []
        for seg in seg_codes:
            remaining = active_closures(notices, seg)
            remaining_codes = [str(n.get("通告编号")) for n in remaining if n["id"] != notice["id"]]
            if event == "expire":
                successor = [n for n in remaining if str(n.get("通告编号")) == notice.get("续发编号")]
                successor_codes = [str(n.get("通告编号")) for n in successor] or remaining_codes
                transitions.append(
                    _transition(
                        seg, "封闭", "封闭",
                        f"{seg}：{notice.get('通告编号')} 到期，封闭依据交接给相接续发通告 "
                        f"{'、'.join(successor_codes) or '（无）'}；连续封闭未中断，航段仍不可复航",
                        decision="连续封闭",
                    )
                )
            elif event == "accept":
                predecessor = notice.get("续接编号") or ""
                transitions.append(
                    _transition(
                        seg, "封闭", "封闭",
                        f"{seg}：续发通告 {notice.get('通告编号')} 受理并即时生效"
                        + (f"，与 {predecessor} 到期时刻首尾相接" if predecessor else "")
                        + "，航段继续封闭",
                        decision="续发连续封闭",
                    )
                )
            else:  # withdraw
                if remaining:
                    transitions.append(
                        _transition(
                            seg, "封闭", "封闭",
                            f"{seg}：{notice.get('通告编号')} 撤回，但仍有 "
                            f"{'、'.join(remaining_codes)} 封闭，航段保持受限",
                            decision="仍受限",
                        )
                    )
                else:
                    reopened.append(seg)
                    transitions.append(
                        _transition(
                            seg, "封闭", "开放",
                            f"{seg}：{notice.get('通告编号')} 撤回后已无有效封闭依据，"
                            "航段实际解除封闭，纳入本次复航范围",
                            decision="准予复航",
                        )
                    )

        if event == "expire":
            conclusion = "流转记录（到期·连续封闭）"
            message = f"通告 {code} 到期：相接续发链仍覆盖 { '、'.join(seg_codes) }，航段状态保持封闭。"
            kind = EVENT_KIND["notice_expire"]
            event_name = "notice_expire"
            todo = "路线待办：H10 已到期，H11 相接续封 N1，整条路线仍不能恢复确认"
        elif event == "accept":
            conclusion = "流转记录（续发生效）"
            message = f"续发通告 {code} 已受理生效，继续封闭 { '、'.join(seg_codes) }，相接链完整。"
            kind = EVENT_KIND["notice_accept"]
            event_name = "notice_accept"
            todo = "路线待办：H11 续发生效，N1 连续封闭，仅 N2 可单独派巡"
        else:  # withdraw：回执类型固定为撤回复航，结论按是否实际解除区分
            kind = EVENT_KIND["notice_withdraw"]
            event_name = "notice_withdraw"
            if reopened:
                conclusion = "准予复航"
                message = (
                    f"通告 {code} 已撤回：{'、'.join(reopened)} 实际解除封闭，"
                    "新回执记录复航具体范围；路线可凭本回执重新确认（原排期依据仍为 H10）。"
                )
                todo = f"路线待办：{ '、'.join(reopened) } 已复航，可凭回执重新确认原路线（依据 H10 不变）"
            else:
                still = sorted({
                    str(n.get("通告编号"))
                    for seg in seg_codes
                    for n in active_closures(notices, seg)
                })
                conclusion = "流转记录（撤回后仍受限）"
                message = (
                    f"通告 {code} 已撤回，但航段 {'、'.join(seg_codes)} 仍受 "
                    f"{'、'.join(still) or '其他通告'} 封闭，本次未产生复航范围。"
                )
                todo = f"路线待办：{code} 已撤回，仍有 {'、'.join(still) or '封闭通告'} 生效，路线继续等待"

        receipt = build_receipt(
            receipts,
            kind=kind,
            event=event_name,
            route_code=route_code,
            all_segments=seg_codes,
            reopened=reopened,
            transitions=transitions,
            notice_codes=[str(notice.get("通告编号"))],
            conclusion=conclusion,
            message=message,
            operator=operator,
            as_of=as_of,
            todo=todo,
        )
        receipts.append(receipt)
        sync_waterway_cache(waters, notices, SCENARIO_SEGMENTS)
        if route is not None:
            evaluation = route_evaluation(route, notices, as_of)
            sync_route_todo(route, evaluation, receipt)

    board = build_board(as_of)
    return {"ok": True, "message": message, "receipt": receipt, "notice": notice, "board": board}


def hook_notice_action(entry: dict[str, Any], action: str, values: dict[str, Any] | None = None):
    """通用资源动作（/api/notice/{id}/actions）的跨模块回执钩子。

    运行在 ``store.edit('notice')`` 事务内：当前通告记录已由基类改好状态，
    其余台账通过同一连接直接读改写，随外层事务一起提交。
    """
    event = NOTICE_ACTION_EVENT.get(action)
    code = str(entry.get("通告编号") or "")
    if event is None or code not in SCENARIO_NOTICE_CODES:
        return None
    values = values or {}
    db = store.active_connection()
    if db is None:  # 理论上不会发生，兜底走独立事务
        result = record_notice_event(code, event, values)
        return result.get("receipt") if result.get("ok") else None

    _apply_notice_lifecycle(entry, event)
    notice_rows = store.rows("notice")  # 活动事务内的 live 列表（含基类已改状态）
    receipts = store.read_module(db, RECEIPT_MODULE)
    waters = store.read_module(db, "waterway")
    routes = store.read_module(db, "route")

    seg_codes = notice_segments(entry) or SCENARIO_SEGMENTS
    route = scenario_route(routes)
    route_code = str(route.get("路线编码") or ROUTE_CODE) if route else ROUTE_CODE
    as_of = values.get("as_of") or SCENARIO_NOW
    operator = str(values.get("operator") or entry.get("负责人") or "调度员·林舟")

    transitions: list[dict[str, Any]] = []
    reopened: list[str] = []
    for seg in seg_codes:
        remaining = active_closures(notice_rows, seg)
        remaining_codes = [str(n.get("通告编号")) for n in remaining if n.get("id") != entry.get("id")]
        if event == "withdraw":
            if remaining:
                transitions.append(_transition(seg, "封闭", "封闭",
                    f"{seg}：{code} 撤回但仍有 {'、'.join(remaining_codes)} 封闭，保持受限", decision="仍受限"))
            else:
                reopened.append(seg)
                transitions.append(_transition(seg, "封闭", "开放",
                    f"{seg}：{code} 撤回后无有效封闭依据，实际复航", decision="准予复航"))
        elif event == "expire":
            transitions.append(_transition(seg, "封闭", "封闭",
                f"{seg}：{code} 到期，与续发通告相接，连续封闭未中断", decision="连续封闭"))
        else:
            transitions.append(_transition(seg, "封闭", "封闭",
                f"{seg}：续发通告 {code} 受理生效，相接连续封闭", decision="续发连续封闭"))

    if event == "expire":
        kind, event_name, conclusion = EVENT_KIND["notice_expire"], "notice_expire", "流转记录（到期·连续封闭）"
        message = f"通告 {code} 到期，相接续发链仍封闭 N1。"
        todo = "路线待办：H10 到期、H11 续封 N1，路线暂不能恢复确认"
    elif event == "accept":
        kind, event_name, conclusion = EVENT_KIND["notice_accept"], "notice_accept", "流转记录（续发生效）"
        message = f"续发通告 {code} 受理生效，N1 继续封闭。"
        todo = "路线待办：H11 续发生效，仅 N2 可单独派巡"
    else:  # withdraw
        kind, event_name = EVENT_KIND["notice_withdraw"], "notice_withdraw"
        if reopened:
            conclusion = "准予复航"
            message = f"通告 {code} 已撤回：{'、'.join(reopened)} 实际解除封闭，新回执说明复航范围。"
            todo = f"路线待办：{'、'.join(reopened)} 已复航，可凭回执重新确认（原排期依据 H10 不变）"
        else:
            still = sorted({
                str(n.get("通告编号"))
                for seg in seg_codes
                for n in active_closures(notice_rows, seg)
            })
            conclusion = "流转记录（撤回后仍受限）"
            message = f"通告 {code} 已撤回，但 {'、'.join(seg_codes)} 仍受 {'、'.join(still) or '其他通告'} 封闭。"
            todo = f"路线待办：{code} 已撤回，仍有 {'、'.join(still) or '封闭通告'} 生效，路线继续等待"

    receipt = build_receipt(
        receipts, kind=kind, event=event_name, route_code=route_code,
        all_segments=seg_codes, reopened=reopened, transitions=transitions,
        notice_codes=[code], conclusion=conclusion, message=message,
        operator=operator, as_of=as_of, todo=todo,
    )
    receipts.append(receipt)
    store.write_module(db, RECEIPT_MODULE, receipts)
    sync_waterway_cache(waters, notice_rows, SCENARIO_SEGMENTS)
    store.write_module(db, "waterway", waters)
    if route is not None:
        evaluation = route_evaluation(route, notice_rows, as_of)
        sync_route_todo(route, evaluation, receipt)
        store.write_module(db, "route", routes)
    return receipt


# ---- 路线恢复确认闸门 -------------------------------------------------------
def route_confirm_gate(entry: dict[str, Any], values: dict[str, Any] | None = None) -> tuple[bool, Any]:
    """确认路线前的业务核验：全部航段确实开放，且有复航回执为据；H10 依据不改写。"""
    values = values or {}
    as_of = values.get("as_of") or SCENARIO_NOW
    db = store.active_connection()
    if db is not None:
        notices = store.rows("notice")  # 路线动作事务内的活动连接读取
        receipts = store.read_module(db, RECEIPT_MODULE)
    else:
        notices = store.rows("notice")
        receipts = store.rows(RECEIPT_MODULE)

    route_code = str(entry.get("路线编码") or entry.get("登记编号") or ROUTE_CODE)
    segs = route_segments(entry)
    evaluation = route_evaluation(entry, notices, as_of)
    if evaluation["closed_segments"]:
        reasons = []
        for view in evaluation["segments"]:
            if not view["open"]:
                reasons.append(f"{view['code']}（{view['chain_text']}）")
        return False, (
            f"路线 {route_code} 暂不能恢复确认：{'；'.join(reasons)}。"
            "两份通告相接时连续封闭航段不能变成可复航，请待 H11 撤回并取得载明实际复航范围的新回执后再确认。"
        )

    route_receipts = [
        r for r in receipts
        if str(r.get("路线编号") or "") == route_code
        or set(segs) & set(as_list(r.get("航段范围")))
    ]
    if not route_receipts:
        return False, f"路线 {route_code} 恢复确认须凭航段复航办理回执：当前台账中没有对应回执，请先提交路线复航。"

    latest = sorted(route_receipts, key=lambda r: int(r.get("id", 0) or 0))[-1]
    return True, latest


def apply_route_confirmed(entry: dict[str, Any], receipt: dict[str, Any]) -> None:
    """基类把路线状态置为已确认后，补齐回执依据并同步原排期任务（保留 H10）。"""
    basis = entry.get("出航通告编号") or entry.get("原排期依据") or "H10"
    entry["确认依据回执"] = receipt["回执编号"]
    entry["路线状态"] = "已恢复确认"
    entry["复航待办"] = (
        f"已凭航段复航办理回执 {receipt['回执编号']} 恢复确认，本次复航范围：{receipt['复航范围']}；"
        f"原路线任务出航时采用的通告编号 {basis} 保留为原排期依据，未被续发通告或新回执改写。"
    )
    db = store.active_connection()
    if db is None:
        return
    schedules = store.read_module(db, "schedule")
    changed = False
    for task in schedules:
        if str(task.get("路线编码") or task.get("登记编号")) == ROUTE_CODE or str(task.get("登记编号")) == "SCHE-R1-01":
            task["复航确认依据"] = receipt["回执编号"]
            task["任务状态"] = "已凭复航回执恢复确认"
            # 关键审计不变量：出航通告编号 / 原排期依据始终是 H10
            task["出航通告编号"] = task.get("出航通告编号") or "H10"
            task["原排期依据"] = task.get("原排期依据") or "H10"
            changed = True
    if changed:
        store.write_module(db, "schedule", schedules)


# ---- 调度台看板 ------------------------------------------------------------
def build_board(as_of: Any = None) -> dict[str, Any]:
    as_of = as_of or SCENARIO_NOW
    notices = store.rows("notice")
    waters = store.rows("waterway")
    routes = store.rows("route")
    schedules = store.rows("schedule")
    crews = store.rows("crew")
    vessels = store.rows("vessel")
    receipts = store.rows(RECEIPT_MODULE)
    patrols = store.rows(PATROL_MODULE)

    route = scenario_route(routes) or {}
    evaluation = route_evaluation(route, notices, as_of) if route else None
    notice_views = []
    for notice in notices:
        if str(notice.get("通告编号") or "") not in SCENARIO_NOTICE_CODES:
            continue
        segs = notice_segments(notice)
        notice_views.append(
            {
                **notice,
                "active_closure": notice_is_active(notice),
                "covers": segs,
                "interval": {"start": notice.get("生效起"), "end": notice.get("生效止")},
            }
        )
    water_views = []
    for water in waters:
        code = str(water.get("航段编码") or water.get("登记编号") or "")
        if code in SCENARIO_SEGMENTS:
            view = segment_view(code, notices, as_of)
            water_views.append({**water, "evaluation": view})

    team = find_by_code(crews, TEAM_CODE, ("班组编码", "登记编号")) or {}
    vessel = find_by_code(vessels, VESSEL_CODE, ("船舶编号", "登记编号")) or {}
    original_task = find_by_code(schedules, "SCHE-R1-01", ("登记编号",)) or {}

    active_patrols = [
        p for p in patrols
        if str(p.get("status")) in {"待安排", "已安排", "留船待航"}
    ]
    latest_receipt = sorted(receipts, key=lambda r: int(r.get("id", 0) or 0))[-1] if receipts else None

    return {
        "ok": True,
        "clock": {"scenario_now": SCENARIO_NOW, "as_of": fmt_dt(as_of), "iso": parse_dt(as_of).isoformat()},
        "segments": evaluation["segments"] if evaluation else [],
        "waterways": water_views,
        "notices": notice_views,
        "route": {**route, "evaluation": evaluation},
        "original_task": original_task,
        "team": team,
        "vessel": vessel,
        "receipts": list(reversed(receipts)),
        "patrols": list(reversed(patrols)),
        "shift": {
            "team": "巡检一班",
            "vessel_code": VESSEL_CODE,
            "vessel_name": vessel.get("船舶名称") or "巡标01",
            "active_patrols": active_patrols,
            "capacity_free": not active_patrols,
        },
        "latest_receipt": latest_receipt,
        "summary": {
            "n1_open": evaluation is not None and "N1" in evaluation["open_segments"],
            "n2_open": evaluation is not None and "N2" in evaluation["open_segments"],
            "route_confirmable": bool(evaluation and evaluation["can_confirm"]),
            "receipt_count": len(receipts),
            "patrol_count": len(patrols),
            "active_shift_assignment": active_patrols[0] if active_patrols else None,
        },
    }


def reset_scenario() -> dict[str, Any]:
    """把 S11 场景恢复到种子基准：重灌场景相关模块、清空回执与派巡台账。"""
    from app.seed import SEED_ROWS

    modules = ["waterway", "notice", "route", "schedule", "crew", "vessel", RECEIPT_MODULE, PATROL_MODULE]
    with store.edit_many(modules) as (_, ws):
        for module in modules:
            ws[module] = [dict(row) for row in SEED_ROWS.get(module, [])]
    return {"ok": True, "message": "场景已重置为 H10 正到期、H11 即时续封 N1 的基准状态，回执与派巡记录已清空。", "board": build_board()}


# ---- 通用资源模块服务（/api/reopening 标准台账接口） ------------------------
class ReopeningService(BaseModuleService):
    MODULE = RECEIPT_MODULE
    ENTITY = "航段复航办理回执"
    OPERATION_TERM = "出具回执"
    LIST_FIELDS = [
        "回执编号", "办理类型", "路线编号", "航段范围", "复航范围", "触发通告",
        "状态流转", "办理结论", "办理时间", "调度员", "同步待办", "附注",
    ]
    REQUIRED_FIELDS = ["回执编号", "办理类型", "路线编号"]
    STATUS_ORDER = ["待办理", "已回执", "已撤回"]
    ACTION_RULES = {"出具回执": "已回执", "撤回回执": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回回执"]
