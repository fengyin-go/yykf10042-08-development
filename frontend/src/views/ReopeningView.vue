<template>
  <section class="page rv-page" data-testid="reopening-page">
    <header class="page-head">
      <div>
        <h2>航段复航办理回执 · 复航调度台</h2>
        <p class="page-desc">
          按封闭航段与续发通告办理路线复航：通告到期、续发、撤回的航段状态流转逐笔出具回执，
          结论同步路线待办；同一班唯一巡检船凭回执安排单段派巡或整条路线留船。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="btn-refresh-board" type="button" :disabled="loading" @click="reload()">
          {{ loading ? '读取中…' : '刷新看板' }}
        </button>
        <button class="btn ghost" data-testid="btn-reset-scenario" type="button" :disabled="busyKey === 'reset'" @click="doReset">
          重置演示场景
        </button>
      </div>
    </header>

    <p v-if="message" :class="['rv-message', message.kind]" role="status" data-testid="reopening-message">
      {{ message.text }}
    </p>

    <div v-if="!board && loading" class="rv-loading" role="status">正在读取复航调度台…</div>
    <div v-else-if="!board" class="rv-loading" role="alert">
      复航看板暂时无法读取，请确认后端服务已启动后
      <button class="link" type="button" @click="reload()">重试</button>
    </div>

    <template v-else>
      <div class="stat-row">
        <article class="stat-card rv-stat" :data-testid="'stat-segment-N1'">
          <span class="stat-label">航段 N1（H10/H11 封闭）</span>
          <strong class="stat-value">
            <span :class="['rv-badge', board.summary.n1_open ? 'open' : 'closed']">
              {{ board.summary.n1_open ? '开放' : '封闭 · 受限' }}
            </span>
          </strong>
        </article>
        <article class="stat-card rv-stat" data-testid="stat-segment-N2">
          <span class="stat-label">航段 N2（不受通告封闭）</span>
          <strong class="stat-value">
            <span :class="['rv-badge', board.summary.n2_open ? 'open' : 'closed']">
              {{ board.summary.n2_open ? '开放 · 可单独派巡' : '封闭' }}
            </span>
          </strong>
        </article>
        <article class="stat-card rv-stat" data-testid="stat-receipt-count">
          <span class="stat-label">复航办理回执</span>
          <strong class="stat-value">{{ board.summary.receipt_count }} 份</strong>
        </article>
        <article class="stat-card rv-stat" data-testid="stat-shift-vessel">
          <span class="stat-label">巡检一班 · 巡标01（唯一船）</span>
          <strong class="stat-value rv-vessel-state">
            {{ vesselStateText }}
          </strong>
        </article>
      </div>

      <div class="rv-grid">
        <!-- ① 通告与相接链 -->
        <section class="rv-card" data-testid="notice-panel">
          <h3>① 封闭通告与相接续发链</h3>
          <p class="rv-card-hint">
            场景时刻 {{ board.clock.as_of }}：H10 正到期，H11 同一时刻即时接着生效；
            两份通告覆盖同一航段 N1 且时间首尾相接（间隙 0 分钟），连续封闭不得复航。
          </p>

          <div class="rv-timeline" data-testid="closure-timeline">
            <div class="rv-timeline-track">
              <div class="rv-bar rv-bar-n2" :style="barStyle('2026-09-03T00:00:00', '2026-09-03T24:00:00')">N2 全程不受限</div>
              <div
                v-for="n in board.notices"
                :key="n.id"
                :class="['rv-bar', n.通告编号 === 'H10' ? 'rv-bar-h10' : 'rv-bar-h11', { 'is-withdrawn': n.status === '已撤回' }]"
                :style="barStyle(n.interval?.start, n.interval?.end)"
                :data-testid="`timeline-${n.通告编号}`"
              >
                {{ n.通告编号 }} 封 N1{{ n.status === '已撤回' ? '（已撤回）' : '' }}
              </div>
            </div>
            <div class="rv-timeline-scale"><span>00:00</span><span>08:00 交接</span><span>16:00</span><span>24:00</span></div>
          </div>

          <div class="rv-notice-list">
            <article
              v-for="n in board.notices"
              :key="n.id"
              class="rv-notice"
              :data-testid="`notice-${n.通告编号}`"
              :data-status="n.status"
            >
              <div class="rv-notice-head">
                <strong>{{ n.通告编号 }}</strong>
                <span class="rv-badge" :class="n.active_closure ? 'closed' : 'muted'">
                  {{ n.status }} / {{ n['业务状态'] || '生效中' }}
                </span>
                <span class="rv-cat">{{ n['通告类别'] }}</span>
              </div>
              <dl class="rv-meta">
                <dt>有效期限</dt><dd>{{ n['有效期限'] }}</dd>
                <dt>封闭航段</dt><dd><span v-for="s in n.covers" :key="s" class="rv-chip">{{ s }}</span></dd>
                <dt>相接关系</dt>
                <dd>{{ n['续发编号'] ? `续发 → ${n['续发编号']}` : `续接 ← ${n['续接编号'] || '—'}` }}（{{ n['衔接方式'] || '—' }}）</dd>
              </dl>
              <div class="rv-actions">
                <button
                  v-if="n.通告编号 === 'H10'"
                  class="btn"
                  type="button"
                  data-testid="btn-h10-expire"
                  :disabled="busyKey === 'h10-expire' || n.status === '已到期'"
                  @click="doNoticeEvent('H10', 'expire', 'h10-expire')"
                >
                  {{ n.status === '已到期' ? 'H10 已到期' : '办理 H10 到期' }}
                </button>
                <button
                  v-if="n.通告编号 === 'H11'"
                  class="btn"
                  type="button"
                  data-testid="btn-h11-accept"
                  :disabled="busyKey === 'h11-accept' || n.status === '已确认' && n['业务状态'] === '生效中'"
                  @click="doNoticeEvent('H11', 'accept', 'h11-accept')"
                >
                  受理 H11 续发
                </button>
                <button
                  v-if="n.通告编号 === 'H11'"
                  class="btn danger"
                  type="button"
                  data-testid="btn-h11-withdraw"
                  :disabled="busyKey === 'h11-withdraw' || n.status === '已撤回'"
                  @click="doNoticeEvent('H11', 'withdraw', 'h11-withdraw')"
                >
                  {{ n.status === '已撤回' ? 'H11 已撤回' : '撤回 H11' }}
                </button>
              </div>
            </article>
          </div>

          <div class="rv-segment-grid">
            <article
              v-for="s in board.segments"
              :key="s.code"
              class="rv-segment"
              :data-testid="`segment-${s.code}`"
              :data-state="s.state"
            >
              <div class="rv-segment-head">
                <strong>航段 {{ s.code }}</strong>
                <span :class="['rv-badge', s.open ? 'open' : 'closed']">{{ s.state }}</span>
              </div>
              <p class="rv-chain">{{ s.chain_text }}</p>
              <p class="rv-muted">当前有效封闭依据：{{ s.active_notices.map((x) => x.code).join('、') || '无' }}</p>
            </article>
          </div>
        </section>

        <!-- ② 路线复航办理 -->
        <section class="rv-card" data-testid="route-panel">
          <h3>② 路线复航办理与恢复确认</h3>
          <dl class="rv-meta rv-meta-block">
            <dt>巡检路线</dt>
            <dd>{{ board.route['路线名称'] }}（编号 {{ board.route['路线编码'] || board.route['登记编号'] }}）</dd>
            <dt>包含航段</dt>
            <dd>
              <span v-for="s in board.route.evaluation?.segments || []" :key="s.code" class="rv-chip" :class="s.open ? 'chip-open' : 'chip-closed'">
                {{ s.code }}·{{ s.state }}
              </span>
            </dd>
            <dt>出航通告编号</dt>
            <dd>
              <span class="rv-badge basis" data-testid="route-basis-notice">
                {{ board.route['出航通告编号'] || board.route['原排期依据'] || 'H10' }}
              </span>
              <span class="rv-muted">原路线任务出航时采用，重新确认与新回执均不改写该排期依据</span>
            </dd>
            <dt>路线待办</dt>
            <dd class="rv-todo" data-testid="route-todo">{{ board.route['复航待办'] }}</dd>
            <dt>最近回执</dt>
            <dd data-testid="route-latest-receipt">
              {{ board.route['最新复航回执'] || board.route['确认依据回执'] || '暂无（请先提交路线复航）' }}
            </dd>
          </dl>
          <div class="rv-actions rv-actions-wide">
            <button
              class="btn primary"
              type="button"
              data-testid="btn-submit-reopening"
              :disabled="busyKey === 'submit-reopen'"
              @click="doSubmitReopen"
            >
              {{ busyKey === 'submit-reopen' ? '办理中…' : '提交路线复航' }}
            </button>
            <button
              class="btn"
              type="button"
              data-testid="btn-route-reconfirm"
              :disabled="busyKey === 'route-confirm'"
              @click="doRouteConfirm"
            >
              按原路线重新确认
            </button>
          </div>
          <p class="rv-card-hint">
            规则：复航只影响实际解除封闭的区段；N1 被 H10→H11 相接链连续封闭时，
            提交复航不会把 N1 列入复航范围，路线重新确认也会被回执闸门拦截。
          </p>
        </section>

        <!-- ③ 派巡申请 -->
        <section class="rv-card" data-testid="patrol-panel">
          <h3>③ 同一页提交当班派巡申请</h3>
          <p class="rv-card-hint">
            巡检一班仅有一艘巡检船「{{ board.shift.vessel_name }}」：先独立巡完 N2 可让该段今天办结，
            但会占用本出发时段；也可以选择等原路线全部可用、把船留给整条路线一次巡完。
          </p>

          <form class="rv-patrol-form" @submit.prevent="doApplyPatrol">
            <fieldset class="rv-mode-group">
              <legend>申请方式（不指定拆段或等待时，系统凭复航回执自动安排这一个班次）</legend>
              <label :class="['rv-radio', { active: mode === 'auto' }]">
                <input v-model="mode" type="radio" value="auto" data-testid="mode-auto" />
                <span>当班自动安排<small>未指定拆段/等待，按回执派当前开放区段</small></span>
              </label>
              <label :class="['rv-radio', { active: mode === 'segment' }]">
                <input v-model="mode" type="radio" value="segment" data-testid="mode-segment" />
                <span>占用不受限航段<small>指定 N2 等确实开放的区段单独派巡</small></span>
              </label>
              <label :class="['rv-radio', { active: mode === 'wait_full' }]">
                <input v-model="mode" type="radio" value="wait_full" data-testid="mode-wait" />
                <span>等原路线全部可用<small>为整条 N1+N2 留船，复航后一次巡完</small></span>
              </label>
            </fieldset>

            <div v-if="mode === 'segment'" class="rv-seg-pick" data-testid="segment-picker">
              <label v-for="s in board.segments" :key="s.code" class="rv-check">
                <input v-model="selectedSegs" type="checkbox" :value="s.code" :data-testid="`pick-seg-${s.code}`" />
                <span>{{ s.code }}（{{ s.state }}）</span>
              </label>
              <span class="rv-muted">勾选封闭航段提交会被系统拒绝：不能为 N1 提前放行。</span>
            </div>

            <div class="rv-form-row">
              <label class="rv-field">
                <span>班次（同一班船容量按班次核对）</span>
                <select v-model="shift" data-testid="patrol-shift">
                  <option value="早班">早班（当前当班）</option>
                  <option value="中班">中班（下一趟出发时段）</option>
                  <option value="晚班">晚班</option>
                </select>
              </label>
              <label class="rv-field rv-field-operator">
                <span>调度/申请人</span>
                <input v-model="operator" data-testid="patrol-operator" />
              </label>
            </div>

            <p class="rv-reach-hint" data-testid="patrol-reach-hint">
              核对当时能接续到：
              <strong>N2 {{ board.summary.n2_open ? '可单独派巡' : '受限' }}</strong>；
              <strong>N1 {{ board.summary.n1_open ? '已复航可纳入' : '一直仍受限（H11 连续封闭）' }}</strong>。
            </p>

            <button class="btn primary" type="submit" data-testid="btn-submit-patrol" :disabled="busyKey === 'patrol-apply'">
              {{ busyKey === 'patrol-apply' ? '安排中…' : '提交派巡申请' }}
            </button>
          </form>
        </section>

        <!-- ④ 派巡台账 -->
        <section class="rv-card rv-card-wide" data-testid="patrol-ledger">
          <h3>④ 班次安排核对（这一班已派 N2，还是给整条路线留船）</h3>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr>
                  <th>申请编号</th><th>班次/班组</th><th>申请方式</th><th>覆盖航段</th><th>状态</th>
                  <th>船舶占用</th><th>依据回执</th><th>操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="p in board.patrols" :key="String(p.id)" :data-testid="`patrol-row-${p.id}`" :data-status="String(p.status)">
                  <td>{{ p['申请编号'] }}</td>
                  <td>{{ p['计划班次'] }}／{{ p['船员班组'] }}</td>
                  <td>{{ p['申请方式'] }}</td>
                  <td><strong>{{ p['覆盖航段'] }}</strong></td>
                  <td><span :class="['rv-badge', patrolStatusClass(String(p.status))]">{{ p.status }}</span></td>
                  <td class="rv-wrap-cell">{{ p['船舶占用'] }}</td>
                  <td>{{ p['依据回执'] || '—' }}</td>
                  <td class="row-actions">
                    <button
                      v-if="p.status === '留船待航'"
                      class="link"
                      type="button"
                      :data-testid="`btn-dispatch-${p.id}`"
                      :disabled="busyKey === `dispatch-${p.id}`"
                      @click="doDispatch(p)"
                    >安排出发</button>
                    <button
                      v-if="p.status === '已安排'"
                      class="link"
                      type="button"
                      :data-testid="`btn-finish-${p.id}`"
                      :disabled="busyKey === `finish-${p.id}`"
                      @click="doFinish(p)"
                    >办结班次</button>
                  </td>
                </tr>
                <tr v-if="!board.patrols.length">
                  <td colspan="8" class="empty-state">暂无派巡申请；可在上方提交自动安排、指定 N2 或等待整条路线。</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- ⑤ 回执台账 -->
        <section class="rv-card rv-card-wide" data-testid="receipt-ledger">
          <h3>⑤ 航段复航办理回执台账（到期 / 续发 / 撤回的状态流转）</h3>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr>
                  <th>回执编号</th><th>办理类型</th><th>路线</th><th>航段范围</th><th>复航范围</th>
                  <th>触发通告</th><th>办理结论</th><th>状态流转明细</th><th>办理时间</th><th>调度员</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in board.receipts" :key="String(r.id)" :data-testid="`receipt-row-${r.id}`" :data-conclusion="String(r['办理结论'])">
                  <td><strong>{{ r['回执编号'] }}</strong></td>
                  <td>{{ r['办理类型'] }}</td>
                  <td>{{ r['路线编号'] }}</td>
                  <td>{{ r['航段范围'] }}</td>
                  <td><span :class="['rv-badge', r['复航范围'] === '无' ? 'muted' : 'open']">{{ r['复航范围'] }}</span></td>
                  <td>{{ r['触发通告'] }}</td>
                  <td>{{ r['办理结论'] }}</td>
                  <td>
                    <ul class="rv-flow">
                      <li v-for="(t, i) in (r.segment_transitions || [])" :key="i">{{ t.text }}</li>
                      <li v-if="!r.segment_transitions?.length">{{ r['状态流转'] }}</li>
                    </ul>
                  </td>
                  <td>{{ r['办理时间'] }}</td>
                  <td>{{ r['调度员'] }}</td>
                </tr>
                <tr v-if="!board.receipts.length">
                  <td colspan="10" class="empty-state">
                    暂无回执。提交路线复航、办理 H10 到期 / H11 续发 / 撤回后，这里会逐笔记录航段状态流转。
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- ⑥ 操作指引 -->
        <section class="rv-card rv-card-wide rv-guide" data-testid="scenario-guide">
          <h3>⑥ 验收叙事操作顺序（与业务口径一一对应）</h3>
          <ol>
            <li><strong>基准态：</strong>H10 只封 N1 且 08:00 到期，H11 与 H10 首尾相接、即时续封 N1；N2 不受限。看板显示 N1 封闭、N2 开放、路线不可整体确认。</li>
            <li><strong>提交路线复航：</strong>两处同时操作时，系统只在确实开放的区段办理——N1 因相接连续封闭不予复航，回执复航范围为「无」，结论同步路线待办；此时「按原路线重新确认」被拦截。</li>
            <li><strong>派巡分支一（默认）：</strong>班组未指定拆段或等待时提交一次当班派巡，系统凭回执把本班排给开放的 N2 单巡；N1 不提前放行，巡标01 不并排两趟。</li>
            <li><strong>派巡分支二（等待）：</strong>选择「等原路线全部可用」，申请变为留船待航，船留给 N1+N2 整条一次巡完；H11 未撤回前「安排出发」被拒。</li>
            <li><strong>撤回 H11：</strong>撤回事件生成新回执，载明实际复航范围 N1（若 H10 仍生效则 N1 继续受限、回执如实记录）。</li>
            <li><strong>恢复确认：</strong>撤回后点「按原路线重新确认」，路线凭新回执恢复确认；回看原排期依据仍为 H10，出航通告编号始终保留。</li>
            <li><strong>下一趟：</strong>改用「中班」提交自动派巡，此时 N1、N2 均开放，实际可派整条路线一次巡完。需要重走整条叙事时点「重置演示场景」。</li>
          </ol>
        </section>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { runAction } from '@/api/backend-service'
import {
  applyPatrol,
  dispatchPatrol,
  fetchBoard,
  noticeEvent,
  resetScenario,
  submitReopening,
  type Board,
} from '@/api/reopening'

type MessageKind = 'ok' | 'error'
const message = ref<{ kind: MessageKind; text: string } | null>(null)
const board = ref<Board | null>(null)
const loading = ref(false)
const busyKey = ref('')

const mode = ref<'auto' | 'segment' | 'wait_full'>('auto')
const selectedSegs = ref<string[]>(['N2'])
const shift = ref('早班')
const operator = ref('调度员·林舟')

const vesselStateText = computed(() => {
  const b = board.value
  if (!b) return '—'
  const active = b.shift.active_patrols?.[0] || b.summary.active_shift_assignment
  if (!active) return '当班空闲'
  if (String(active.status) === '留船待航') return `留船待航（${active['申请编号']}）`
  return `已派 ${active['覆盖航段']}（${active['申请编号']}）`
})

function patrolStatusClass(status: string): 'closed' | 'open' | 'muted' | 'warn' {
  if (status === '已安排' || status === '已办结') return 'open'
  if (status === '留船待航' || status === '待安排') return 'warn'
  if (status === '已驳回' || status === '已撤回') return 'closed'
  return 'muted'
}

function hm(value?: string): number | null {
  if (!value) return null
  const matched = String(value).match(/(\d{1,2}):(\d{2})/)
  if (!matched) return null
  return Number(matched[1]) * 60 + Number(matched[2])
}

function barStyle(start?: string, end?: string): Record<string, string> {
  const startMin = hm(start) ?? 0
  const endMin = hm(end) ?? 1440
  const left = Math.max(0, Math.min(100, (startMin / 1440) * 100))
  const width = Math.max(1.5, ((endMin - startMin) / 1440) * 100)
  return { left: `${left}%`, width: `${Math.min(100 - left, width)}%` }
}

async function reload(): Promise<void> {
  loading.value = true
  try {
    board.value = await fetchBoard()
  } catch (error) {
    message.value = { kind: 'error', text: error instanceof Error ? error.message : '看板读取失败' }
  } finally {
    loading.value = false
  }
}

function flash(kind: MessageKind, text: string): void {
  message.value = { kind, text }
}

async function runWithBusy(key: string, task: () => Promise<{ ok?: boolean; message?: string }>): Promise<void> {
  busyKey.value = key
  try {
    const result = await task()
    if (result.ok === false) {
      flash('error', result.message || '操作未通过业务核验')
    } else {
      flash('ok', result.message || '操作已完成')
      await reload()
    }
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '操作失败，请稍后重试')
  } finally {
    busyKey.value = ''
  }
}

function doSubmitReopen(): void {
  void runWithBusy('submit-reopen', () => submitReopening({ operator: operator.value }))
}

function doNoticeEvent(code: string, event: 'expire' | 'accept' | 'withdraw', key: string): void {
  void runWithBusy(key, () => noticeEvent(code, event, { operator: operator.value }))
}

function doRouteConfirm(): void {
  const routeId = board.value?.route?.id
  if (!routeId) {
    flash('error', '看板中缺少路线记录，无法重新确认')
    return
  }
  void runWithBusy('route-confirm', async () => {
    const result = await runAction('route', Number(routeId), '确认路线', {})
    return { ok: result.ok, message: result.message }
  })
}

function doApplyPatrol(): void {
  const body: Record<string, unknown> = {
    mode: mode.value,
    班次: shift.value,
    operator: operator.value,
  }
  if (mode.value === 'segment') {
    body.segments = selectedSegs.value
  }
  void runWithBusy('patrol-apply', () => applyPatrol(body))
}

function doDispatch(patrol: { id: number }): void {
  void runWithBusy(`dispatch-${patrol.id}`, () => dispatchPatrol(patrol.id))
}

function doFinish(patrol: { id: number }): void {
  void runWithBusy(`finish-${patrol.id}`, async () => {
    const result = await runAction('patrol', patrol.id, '办结班次', {})
    return { ok: result.ok, message: result.message }
  })
}

function doReset(): void {
  void runWithBusy('reset', async () => {
    const result = await resetScenario()
    return { ok: result.ok, message: result.message }
  })
}

onMounted(reload)
</script>

<style scoped>
.rv-page {
  --rv-closed: #b42318;
  --rv-open: #15803d;
  --rv-warn: #b45309;
  --rv-line: #cfdbd5;
}
.rv-message {
  border-radius: 8px;
  padding: 10px 14px;
  margin: 10px 0 14px;
  font-size: 13px;
  border: 1px solid transparent;
  white-space: pre-wrap;
}
.rv-message.ok {
  background: #eaf6ec;
  border-color: #b7dfc0;
  color: #166534;
}
.rv-message.error {
  background: #fdeceb;
  border-color: #f3c2bd;
  color: #b42318;
}
.rv-loading {
  background: #fff;
  border: 1px solid var(--rv-line);
  border-radius: 10px;
  padding: 28px;
  text-align: center;
  color: var(--muted);
  font-size: 14px;
}
.rv-stat .stat-value {
  font-size: 18px;
}
.rv-vessel-state {
  font-size: 15px !important;
  line-height: 1.4;
}
.rv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  align-items: start;
}
.rv-card {
  background: #fff;
  border: 1px solid var(--rv-line);
  border-radius: 12px;
  padding: 16px 18px;
  min-width: 0;
}
.rv-card-wide {
  grid-column: 1 / -1;
}
.rv-card h3 {
  margin: 0 0 6px;
  font-size: 16px;
  color: #173c32;
}
.rv-card-hint {
  margin: 0 0 12px;
  font-size: 12.5px;
  color: var(--muted);
  line-height: 1.7;
}
.rv-badge {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  background: #eef2f0;
  color: #475569;
}
.rv-badge.open {
  background: #e7f5ec;
  color: var(--rv-open);
}
.rv-badge.closed {
  background: #fdeceb;
  color: var(--rv-closed);
}
.rv-badge.warn {
  background: #fdf3e3;
  color: var(--rv-warn);
}
.rv-badge.muted {
  background: #eef2f0;
  color: #64748b;
}
.rv-badge.basis {
  background: #e8f0fe;
  color: #1d4ed8;
  font-size: 13px;
}
.rv-muted {
  color: var(--muted);
  font-size: 12px;
}
.rv-chip {
  display: inline-block;
  margin: 0 4px 2px 0;
  padding: 1px 8px;
  border-radius: 6px;
  border: 1px solid var(--rv-line);
  background: #f6f8f7;
  font-size: 12px;
}
.rv-chip.chip-open {
  border-color: #b7dfc0;
  background: #eaf6ec;
  color: var(--rv-open);
}
.rv-chip.chip-closed {
  border-color: #f3c2bd;
  background: #fdeceb;
  color: var(--rv-closed);
}
.rv-meta {
  display: grid;
  grid-template-columns: 96px 1fr;
  gap: 6px 12px;
  margin: 8px 0 12px;
  font-size: 13px;
}
.rv-meta dt {
  color: var(--muted);
  font-size: 12px;
}
.rv-meta dd {
  margin: 0;
  line-height: 1.6;
}
.rv-meta-block {
  grid-template-columns: 96px 1fr;
}
.rv-todo {
  background: #f8faf9;
  border-left: 3px solid #708c70;
  padding: 6px 10px;
  border-radius: 0 6px 6px 0;
}
.rv-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}
.rv-actions-wide {
  margin-top: 14px;
}
.btn.danger {
  border-color: #e3a39d;
  color: var(--rv-closed);
  background: #fff;
}
.btn.danger:hover:not(:disabled) {
  background: #fdeceb;
}
/* 时间条 */
.rv-timeline {
  margin: 6px 0 14px;
}
.rv-timeline-track {
  position: relative;
  height: 58px;
  background: repeating-linear-gradient(90deg, #f0f3f1 0 1px, transparent 1px 25%);
  border: 1px solid var(--rv-line);
  border-radius: 8px;
  overflow: hidden;
}
.rv-bar {
  position: absolute;
  top: 6px;
  height: 22px;
  border-radius: 5px;
  font-size: 11px;
  line-height: 22px;
  padding: 0 8px;
  color: #fff;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.rv-bar-n2 {
  top: 32px;
  background: #5b9d72;
}
.rv-bar-h10 {
  background: #c25450;
}
.rv-bar-h11 {
  background: #d97706;
}
.rv-bar.is-withdrawn {
  opacity: 0.45;
  text-decoration: line-through;
}
.rv-timeline-scale {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: var(--muted);
  margin-top: 4px;
}
/* 通告卡片 */
.rv-notice-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 12px;
}
.rv-notice {
  border: 1px solid var(--rv-line);
  border-radius: 10px;
  padding: 10px 12px;
  background: #fcfdfc;
}
.rv-notice-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}
.rv-notice-head strong {
  font-size: 15px;
  font-family: 'IBM Plex Mono', monospace;
}
.rv-cat {
  font-size: 12px;
  color: var(--muted);
}
.rv-notice .rv-meta {
  margin: 4px 0 6px;
}
.rv-segment-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.rv-segment {
  border: 1px solid var(--rv-line);
  border-radius: 10px;
  padding: 10px 12px;
}
.rv-segment[data-state='封闭'] {
  border-color: #f3c2bd;
  background: #fff8f7;
}
.rv-segment[data-state='开放'] {
  border-color: #b7dfc0;
  background: #f6fbf7;
}
.rv-segment-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 4px;
}
.rv-chain {
  margin: 4px 0;
  font-size: 12.5px;
  line-height: 1.6;
}
/* 派巡表单 */
.rv-patrol-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.rv-mode-group {
  border: 1px solid var(--rv-line);
  border-radius: 10px;
  padding: 10px 12px;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rv-mode-group legend {
  font-size: 12.5px;
  color: var(--muted);
  padding: 0 6px;
}
.rv-radio {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  border: 1px solid var(--rv-line);
  border-radius: 8px;
  padding: 8px 10px;
  cursor: pointer;
  font-size: 13px;
}
.rv-radio.active {
  border-color: #708c70;
  background: #f1f6f2;
}
.rv-radio small {
  display: block;
  color: var(--muted);
  font-size: 11.5px;
  margin-top: 2px;
}
.rv-seg-pick {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8faf9;
}
.rv-check {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 13px;
  cursor: pointer;
}
.rv-form-row {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}
.rv-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
  flex: 1;
  min-width: 160px;
}
.rv-field input,
.rv-field select {
  font: inherit;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px;
  color: #192e27;
  background: #fff;
}
.rv-field-operator {
  max-width: 200px;
}
.rv-reach-hint {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.8;
  background: #f8faf9;
  border-radius: 8px;
  padding: 8px 10px;
}
.rv-wrap-cell {
  min-width: 180px;
  font-size: 12px;
  line-height: 1.5;
}
.rv-flow {
  margin: 0;
  padding-left: 16px;
  max-width: 360px;
  font-size: 12px;
  line-height: 1.6;
  color: #334155;
}
.rv-guide ol {
  margin: 0;
  padding-left: 22px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
  line-height: 1.7;
}
@media (max-width: 1100px) {
  .rv-grid {
    grid-template-columns: 1fr;
  }
}
</style>
