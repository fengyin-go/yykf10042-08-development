# 航标巡检调度中心

接收巡检任务请求，分配可过期的航道巡检租约并核对完成回执与设备状态上报。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/ReopeningView.vue       航段复航办理回执调度台（S11 场景专用页）
│   ├── src/data/modules.ts              22个业务模块配置
│   ├── src/api/              统一请求封装（含 reopening.ts 场景接口）
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/reopening.py 复航调度台专用接口（看板/复航/通告事件/派巡/重置）
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/reopening.py 复航引擎：封闭判定、相接链、流转回执、确认闸门
│   ├── app/services/patrol.py   当班派巡：自动/指定航段/等待整条路线与单船容量
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          SQLite JSON 台账仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 航标登记 | `beacon` | 航标 | 航标编号、航标类型、安装位置 |
| 航段划分 | `waterway` | 航段 | 航段名称、起点坐标、终点坐标 |
| 巡检路线 | `route` | 巡检路线 | 路线名称、包含航段、巡检周期 |
| 巡检排期 | `schedule` | 巡检排期 | 计划日期、巡检路线、船员班组 |
| 船员档案 | `crew` | 船员 | 船员姓名、技术等级、证书编号 |
| 巡检报告 | `inspection` | 巡检报告 | 报告日期、巡检路线、巡检结果 |
| 维修记录 | `maintenance` | 维修记录 | 维修日期、维修内容、更换部件 |
| 故障上报 | `fault` | 故障上报 | 故障时间、故障现象、影响范围 |
| 备件管理 | `sparepart` | 备件 | 备件名称、规格型号、现有数量 |
| 气象记录 | `weather` | 气象记录 | 记录日期、风速风向、浪高等级 |
| 船舶轨迹 | `vessel` | 船舶轨迹 | 船舶名称、轨迹时间、途经航段 |
| 航行通告 | `notice` | 航行通告 | 通告编号、发布单位、发布时间 |
| 灯光检测 | `light` | 灯光检测 | 检测日期、光强读数、闪烁频率 |
| 电源状态 | `power` | 电源状态 | 航标编号、电池电压、太阳能板功率 |
| 信号测试 | `signal` | 信号测试 | 测试时间、信号频率、信号强度 |
| 浮标定位 | `position` | 浮标定位 | 浮标编号、当前经度、当前纬度 |
| 塔台巡检 | `tower` | 塔台巡检 | 塔台编号、结构评估、防腐状态 |
| 电池日志 | `battery` | 电池日志 | 电池编号、安装日期、预期寿命 |
| 太阳能板 | `panel` | 太阳能板 | 板体编号、额定功率、清洁日期 |
| 通信检查 | `commcheck` | 通信检查 | 检查时间、通信设备、信号质量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 航段复航办理回执（S11 调度场景）

导航栏「航段复航回执」（路由 `/reopening`，页面 `frontend/src/views/ReopeningView.vue`）
是按封闭航段与续发通告办理路线复航的专用入口；后端新增两个台账模块：

| 模块 key | 名称 | 说明 |
| --- | --- | --- |
| `reopening` | 航段复航办理回执 | 通告到期 / 续发受理 / 撤回 / 路线复航办理 / 派巡依据核对生成的流转回执 |
| `patrol` | 当班派巡申请 | 同一班唯一巡检船的自动安排、指定航段单巡、整条路线留船 |

### 内置基准场景（种子数据）

- 航段 `N1`：被 `H10`（2026-09-03 00:00–08:00，只封 N1）与续发通告 `H11`
  （2026-09-03 08:00–20:00，只封 N1，`续接编号=H10`）首尾相接连续封闭。
- 航段 `N2`：两份通告均不覆盖，全程开放，可单独派巡。
- 路线 `R-N1N2`（江北双通道，航段 N1+N2），原路线任务 `SCHE-R1-01`（巡检一班）
  出航时采用的通告编号固定为 `H10`，任何复航确认都不改写该排期依据。
- 班组 `TEAM-1`（巡检一班，船长周航）只有一艘巡检船 `VES-PATROL-01`（巡标01）。
- 场景基准时刻 `2026-09-03T08:00:00`（H10 到期点 = H11 生效点），可用请求参数 `as_of` 覆盖。

### 业务规则（实现在 `app/services/reopening.py`、`app/services/patrol.py`）

1. 提交路线复航时逐航段判定有效封闭依据与相接链：两份通告时间首尾相接且覆盖同一航段时，
   该航段保持「封闭」，不得列入复航范围（只能在确实开放的区段办理）。
2. 回执记录每个航段的前后状态与决策；`复航范围` 只包含本次实际解除封闭的航段，
   本就开放的航段标记「无需办理」，不冒充复航。
3. 通告 `到期 / 受理续发 / 撤回` 事件都会生成流转回执并同步航段台账与路线待办；
   通用资源动作 `POST /api/notice/{id}/actions`（`通告到期` / `受理续发` / `撤回记录`）
   同样触发回执钩子。
4. 路线 `确认路线` 有回执闸门：仍有封闭航段或没有任何复航回执时返回 `ok:false` 并说明原因；
   全部开放且有回执后才置为「已确认」，并写入 `确认依据回执`，
   而 `出航通告编号 / 原排期依据` 始终保留 `H10`；原排期任务同步回执依据。
5. 派巡三种方式：
   - `auto`（未指定拆段或等待）：凭最新回执把当前开放航段安排为一个班次
     （基准下即 N2 单巡），明确不覆盖、不提前放行 N1；
   - `segment`：所选航段必须全部开放，选 N1 会被拒绝；
   - `wait_full`：登记 `留船待航`，为整条 N1+N2 预留唯一船，
     复航后用 `安排出发` 升为整条路线一趟。
   同一 `日期|班组|班次` 内巡检船只能有一个有效占用，重复申请返回业务错误；
   `办结班次` / 撤回后释放。不同班次（如中班「下一趟」）在 H11 撤回、N1 复航后
   可派整条 N1+N2。

### 专用接口（均在通用资源路由之前注册）

```bash
# 看板：航段状态、相接链、通告、路线待办、回执台账、派巡与船况
curl http://127.0.0.1:8000/api/reopening/board

# 调度员提交路线复航（生成回执、同步路线待办）
curl -X POST http://127.0.0.1:8000/api/reopening/submit \
  -H 'Content-Type: application/json' -d '{"operator":"调度员·林舟"}'

# 通告事件：expire=H10到期  accept=H11续发受理  withdraw=撤回
curl -X POST http://127.0.0.1:8000/api/reopening/notices/H10/events \
  -H 'Content-Type: application/json' -d '{"event":"expire"}'
curl -X POST http://127.0.0.1:8000/api/reopening/notices/H11/events \
  -H 'Content-Type: application/json' -d '{"event":"withdraw"}'

# 派巡申请：auto / segment+segments / wait_full，可带 班次
curl -X POST http://127.0.0.1:8000/api/patrol/apply \
  -H 'Content-Type: application/json' \
  -d '{"mode":"auto","班次":"早班"}'
curl -X POST http://127.0.0.1:8000/api/patrol/apply \
  -H 'Content-Type: application/json' \
  -d '{"mode":"segment","segments":["N2"],"班次":"早班"}'
curl -X POST http://127.0.0.1:8000/api/patrol/apply \
  -H 'Content-Type: application/json' \
  -d '{"mode":"wait_full","班次":"早班"}'

# 留船申请复航后安排出发（id 为派巡记录 id）
curl -X POST http://127.0.0.1:8000/api/patrol/1/dispatch -H 'Content-Type: application/json' -d '{}'

# 路线凭回执重新确认（也可走通用动作 POST /api/route/4/actions）
curl -X POST http://127.0.0.1:8000/api/route/4/actions \
  -H 'Content-Type: application/json' -d '{"action":"确认路线","values":{}}'

# 恢复基准场景、清空运行期回执与派巡（演示/验收重复执行用）
curl -X POST http://127.0.0.1:8000/api/reopening/reset
```

标准台账接口同样可用：`GET/POST /api/reopening`、`POST /api/reopening/{id}/actions`
（`出具回执` / `撤回回执`），`GET/POST /api/patrol`、
`POST /api/patrol/{id}/actions`（`安排出发` / `办结班次` 等）。
页面上每个操作按钮与每行记录都带稳定的 `data-testid`（如
`btn-submit-reopening`、`btn-h11-withdraw`、`btn-submit-patrol`、
`receipt-row-{id}`、`patrol-row-{id}`）。

### 推荐验收顺序

1. 打开 `/reopening`，确认 N1 封闭（H10→H11 相接）、N2 开放、路线依据 H10。
2. 点「办理 H10 到期」再点「提交路线复航」：首份回执复航范围为「无」，N1 决策不予复航。
3. 点「按原路线重新确认」：被闸门拦截并提示 N1/H11 连续封闭。
4. 派巡选「占用不受限航段」勾选 N2 提交：本班已派 N2；勾选 N1 提交被拒；
   同班再提自动申请会因唯一船容量被拒。
5. 点「撤回 H11」：新回执复航范围 N1；再点「按原路线重新确认」成功，
   路线与原任务的出航依据仍为 H10，确认依据指向新回执。
6. 派巡班次改「中班」提交自动申请：下一趟可派整条 N1+N2。
7. 或先提交「等待原路线全部可用」：申请为留船待航，撤回 H11 后「安排出发」派全路线。
8. 点「重置演示场景」可重复整条叙事。
