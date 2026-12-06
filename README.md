# 水文水资源监测系统

水文工程师、测站值守员和数据分析师共同管理水文测站的流量水位监测，记录水质采样数据和洪水预警，核验报汛数据后编制水资源公报。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/DrillSettlementView.vue 演练支出执行回执（失败恢复）
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/drill_settlement.py 演练支出执行回执专属接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/drill_settlement.py 演练支出幂等/冲突/恢复逻辑
│   ├── app/services/base.py     共享服务骨架
│   ├── app/store.py          内存数据仓库、跨模块事务与示例数据
│   └── scripts/drill_recovery_demo.py 失败恢复端到端演练脚本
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
| 测站登记 | `station_register` | 测站档案 | 测站编号、测站名称、所在流域 |
| 水位监测 | `water_level` | 水位数据 | 关联测站、水位值、警戒水位 |
| 流量监测 | `flow_rate` | 流量数据 | 关联测站、流量值、流速 |
| 雨量监测 | `rainfall_monitor` | 雨量数据 | 关联测站、时段雨量、日雨量 |
| 水质监测 | `water_quality` | 水质数据 | 采样断面、采样深度、水温 |
| 泥沙测验 | `sediment_test` | 泥沙数据 | 关联测站、含沙量、输沙率 |
| 洪水预警 | `flood_warning` | 预警信息 | 预警编号、影响流域、预警等级 |
| 报汛电报 | `report_telegram` | 报汛档案 | 发报测站、发报时间、水情要素 |
| 仪器校准 | `instrument_calib` | 校准记录 | 仪器名称、仪器编号、校准参数 |
| 地下水监测 | `groundwater_level` | 地下水位 | 监测井号、井位坐标、地下水埋深 |
| 水资源公报 | `water_resource` | 公报档案 | 公报年份、公报范围、水资源量 |
| 水库运行 | `reservoir_oper` | 调度档案 | 水库名称、库水位、库容 |
| 流域调查 | `basin_survey` | 调查报告 | 调查流域、调查内容、地貌特征 |
| 应急演练 | `emergency_drill` | 演练记录 | 演练方案、参与单位、演练科目 |
| 资料整编 | `hydrology_archive` | 整编档案 | 整编年度、整编项目、原始数据 |
| 污染事件 | `pollution_event` | 事件档案 | 事件编号、发生河段、污染物 |
| 经费预算 | `expend_budget` | 预算台账 | 预算项目、预算年度、预算金额 |
| 公众服务 | `public_service` | 服务记录 | 服务内容、服务对象、服务方式 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 演练支出执行回执（失败恢复）

针对「一场演练实耗 7 套器材、3 套实际退回、支出响应丢失、审计与退回两个窗口冲突」
的场景，提供独立的演练支出执行台账（内部模块 `drill_settlement`，不占用 18 个业务
模块、不出现在通用资源路由与运营概览计数中）。

前端入口为侧边栏「演练支出回执」，后端接口前缀 `/api/drill-settlement`，恢复链路：

1. **交付回执**：演练完成时交付领、用、退回执，建立执行台账，记录实耗/实退/留存套数
   与 7 套原结算金额（原金额全程保留，不被退回或重放改写，可随时重新打开核对）。
2. **支出提交（幂等）**：提交 7 套支出时即使客户端响应被撤销，服务端照常落账；
   幂等键绑定演练本身，响应丢失后的任意重放只返回首次付款回执，**7 套只核销一次**。
3. **退回登记（逐套去重）**：3 套实退凭据按「原领用单 + 实退凭据号」逐套登记，
   每张凭据只登记一次；清单外凭据被拒绝接续。
4. **审计门禁（防窗口冲突）**：仍有实退凭据未经预算确认时，另一经办人的审计确认
   会被拦截并记录拦截原因，避免在退回未齐时错误结案。
5. **恢复对账**：刷新后 `reconciliation` 区分三类项目——①已经付款的支出、
   ②已结的耗材（实际耗用 = 实耗 − 退回）、③仍未登记的退回（缺件接续清单）。
6. **结案回写**：审计通过后结案，预算台账回写本次队伍「已付 7 套 / 退回未结 3 套」
   各自数量。

所有写操作在单个 SQLite `BEGIN IMMEDIATE` 事务内跨「演练 + 预算 + 执行台账」三模块
一致提交（`app/store.py` 的事务 snapshot），并发窗口由事务串行化叠加状态门禁双重防护，
失败时整体回滚。

### 端到端演练脚本（供演练班复核）

```bash
cd backend
.venv/bin/python scripts/drill_recovery_demo.py
```

脚本使用独立临时库，逐步复现响应丢失、幂等重放、审计拦截、缺件接续到结案回写的
完整过程，并逐项断言「7 套已结与 3 套实退只登记一次」，输出 `37/37 项通过` 结论。
