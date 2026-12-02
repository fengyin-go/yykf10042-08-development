/** 航段复航调度台专用接口：看板、复航办理、通告事件、派巡安排、场景重置。 */
import { request } from './client'

/** 台账行允许携带后端返回的任意中文字段与结构化明细。 */
export type JsonRow = {
  id: number
  status: string
  pending?: boolean
  abnormal?: boolean
  [key: string]: any
}

export type ActiveNotice = {
  code: string
  status: string
  biz_state: string
  validity: string
  category: string
}

export type ChainAdjacency = {
  from: string
  to: string
  gap_seconds: number | null
  touching: boolean
}

export type ClosureChain = {
  segment: string
  notice_codes: string[]
  adjacent: boolean
  adjacency: ChainAdjacency[]
  continuous_closure: boolean
  text: string
}

export type SegmentView = {
  code: string
  state: string
  open: boolean
  active_notices: ActiveNotice[]
  chains: ClosureChain[]
  chain_text: string
  evaluated_at: string
}

export type NoticeView = JsonRow & {
  通告编号: string
  active_closure: boolean
  covers: string[]
  interval: { start?: string; end?: string }
}

export type RouteEvaluation = {
  route_code: string
  segments: SegmentView[]
  open_segments: string[]
  closed_segments: string[]
  can_confirm: boolean
}

export type Board = {
  ok: boolean
  clock: { scenario_now: string; as_of: string; iso: string }
  segments: SegmentView[]
  waterways: (JsonRow & { evaluation: SegmentView })[]
  notices: NoticeView[]
  route: JsonRow & { evaluation: RouteEvaluation }
  original_task: JsonRow
  team: JsonRow
  vessel: JsonRow
  receipts: JsonRow[]
  patrols: JsonRow[]
  shift: {
    team: string
    vessel_code: string
    vessel_name: string
    active_patrols: JsonRow[]
    capacity_free: boolean
  }
  latest_receipt: JsonRow | null
  summary: {
    n1_open: boolean
    n2_open: boolean
    route_confirmable: boolean
    receipt_count: number
    patrol_count: number
    active_shift_assignment: JsonRow | null
  }
}

export type ScenarioResult = {
  ok: boolean
  message: string
  receipt?: JsonRow
  patrol?: JsonRow
  notice?: JsonRow
  evaluation?: RouteEvaluation
  board?: Board
}

async function postJson<T>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const payload = (await response.json()) as T & { ok?: boolean; message?: string }
  if (!response.ok) {
    throw new Error(payload.message ?? `接口返回 ${response.status}`)
  }
  return payload
}

export function fetchBoard(asOf?: string): Promise<Board> {
  const query = asOf ? `?as_of=${encodeURIComponent(asOf)}` : ''
  return request(`/api/reopening/board${query}`).then(async (response) => {
    if (!response.ok) throw new Error(`复航看板读取失败（${response.status}）`)
    return (await response.json()) as Board
  })
}

export function submitReopening(body: Record<string, unknown> = {}): Promise<ScenarioResult> {
  return postJson<ScenarioResult>('/api/reopening/submit', body)
}

export function noticeEvent(
  noticeCode: string,
  event: 'expire' | 'accept' | 'withdraw',
  body: Record<string, unknown> = {},
): Promise<ScenarioResult> {
  return postJson<ScenarioResult>(`/api/reopening/notices/${encodeURIComponent(noticeCode)}/events`, {
    event,
    ...body,
  })
}

export function applyPatrol(body: Record<string, unknown>): Promise<ScenarioResult> {
  return postJson<ScenarioResult>('/api/patrol/apply', body)
}

export function dispatchPatrol(patrolId: number, body: Record<string, unknown> = {}): Promise<ScenarioResult> {
  return postJson<ScenarioResult>(`/api/patrol/${patrolId}/dispatch`, body)
}

export function resetScenario(): Promise<ScenarioResult & { board?: Board }> {
  return postJson<ScenarioResult & { board?: Board }>('/api/reopening/reset', {})
}
