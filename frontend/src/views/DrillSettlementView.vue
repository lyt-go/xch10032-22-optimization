<template>
  <section class="page settlement-page">
    <header class="page-head">
      <div>
        <h2>演练支出执行回执</h2>
        <p class="page-desc">
          覆盖应急演练耗材支出的失败恢复：响应丢失可幂等重放、退回未登记时审计拦截、
          刷新后区分已付款支出、已结耗材与仍未登记退回。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-handoff" type="button" @click="openHandoff">
          交付演练回执
        </button>
        <button class="btn" type="button" @click="reload">刷新恢复现场</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">执行台账</span>
        <strong class="stat-value">{{ cases.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已付款支出</span>
        <strong class="stat-value">{{ paidCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">退回待登记</span>
        <strong class="stat-value">{{ pendingReturnCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已结案</span>
        <strong class="stat-value">{{ closedCount }}</strong>
      </article>
    </div>

    <p v-if="errorMessage" class="error-text banner" data-testid="error-banner">
      {{ errorMessage }}
    </p>
    <p v-else-if="infoMessage" class="info-text banner" data-testid="info-banner">
      {{ infoMessage }}
    </p>

    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>台账编号</th>
            <th>演练</th>
            <th>原领用单</th>
            <th>实耗/实退/留存</th>
            <th>原结算金额</th>
            <th>付款回执</th>
            <th>退回登记</th>
            <th>当前状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in cases"
            :key="row.id"
            :data-testid="`case-row-${row.id}`"
            :data-status="row.status"
            :class="{ abnormal: row.abnormal }"
          >
            <td>{{ row.case_no }}</td>
            <td>{{ row.drill_name }}<br /><small>#{{ row.drill_id }} · {{ row.drill_date }}</small></td>
            <td>{{ row.requisition_no }}</td>
            <td>{{ row.used_sets }} / {{ row.returned_sets }} / {{ row.retained_sets }} 套</td>
            <td>¥{{ row.original_amount.toFixed(2) }}</td>
            <td>
              <template v-if="row.expense.paid">
                <span class="tag tag-paid">{{ row.expense.receipt_no }}</span>
                <small v-if="row.expense.response_lost" class="warn-text">（响应曾丢失）</small>
              </template>
              <span v-else class="muted">未付款</span>
            </td>
            <td>
              <span
                class="tag"
                :class="registeredAll(row) ? 'tag-ok' : 'tag-pending'"
              >
                {{ registeredCount(row) }}/{{ row.return_receipts.length }}
              </span>
            </td>
            <td>
              <span class="tag" :class="statusClass(row.status)">{{ row.status }}</span>
            </td>
            <td class="row-actions">
              <button class="link" type="button" @click="viewDetail(row)">恢复对账</button>
            </td>
          </tr>
          <tr v-if="!cases.length">
            <td colspan="9" class="empty-state">暂无演练支出执行台账，先交付一场演练的领、用、退回执</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 交付回执弹窗 -->
    <div v-if="showHandoff" class="modal-backdrop" data-testid="handoff-modal">
      <form class="modal" @submit.prevent="submitHandoff">
        <h3>交付演练领、用、退回执</h3>
        <label class="create-field">
          <span>演练记录</span>
          <select v-model.number="handoffForm.drill_id" data-testid="handoff-drill" required>
            <option v-for="d in drills" :key="d.id" :value="Number(d.id)">
              #{{ d.id }} {{ d.演练方案 }}（{{ d.演练日期 }}）
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>原领用单号</span>
          <input v-model="handoffForm.requisition_no" data-testid="handoff-requisition" required />
        </label>
        <div class="form-grid">
          <label class="create-field">
            <span>实耗器材（套）</span>
            <input v-model.number="handoffForm.used_sets" type="number" min="1" required />
          </label>
          <label class="create-field">
            <span>实际退回（套）</span>
            <input v-model.number="handoffForm.returned_sets" type="number" min="0" required />
          </label>
          <label class="create-field">
            <span>单套金额</span>
            <input v-model.number="handoffForm.unit_amount" type="number" min="0" step="0.01" required />
          </label>
        </div>
        <label class="create-field">
          <span>交付人</span>
          <input v-model="handoffForm.delivered_by" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showHandoff = false">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting">
            {{ submitting ? '提交中…' : '确认交付' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 恢复对账抽屉 -->
    <div v-if="activeCase" class="modal-backdrop" data-testid="detail-modal" @click.self="activeCase = null">
      <div class="modal modal-wide">
        <div class="detail-head">
          <h3>{{ activeCase.case_no }} · 支出执行恢复对账</h3>
          <button class="btn ghost" type="button" @click="activeCase = null">关闭</button>
        </div>

        <div v-if="recon" class="recon-grid">
          <article class="recon-card">
            <h4>① 已经付款的支出</h4>
            <template v-if="recon.paid_expense.paid">
              <p>付款回执：<strong>{{ recon.paid_expense.receipt_no }}</strong></p>
              <p>已付 {{ recon.paid_expense.paid_sets }} 套 / ¥{{ recon.paid_expense.paid_amount.toFixed(2) }}</p>
              <p>付款时间：{{ recon.paid_expense.paid_at }}</p>
              <p>提交次数：{{ recon.paid_expense.attempts }}（核销计数 {{ recon.guards.expense_writeoff_count }}）</p>
              <p v-if="recon.paid_expense.response_lost" class="warn-text">该支出提交时客户端响应丢失，服务端已落账</p>
            </template>
            <p v-else class="muted">尚未付款</p>
          </article>

          <article class="recon-card">
            <h4>② 已结的耗材（实际耗用）</h4>
            <p>实耗 {{ recon.settled_material.used_sets }} 套，退回后留存
              <strong>{{ recon.settled_material.settled_sets }}</strong> 套</p>
            <p>已结金额：¥{{ recon.settled_material.settled_amount.toFixed(2) }}</p>
            <p>原结算金额（7套）：¥{{ recon.original_amount.toFixed(2) }}</p>
          </article>

          <article class="recon-card">
            <h4>③ 仍未登记的退回项目</h4>
            <p>实退共 {{ recon.unregistered_returns.total_return_sets }} 套，
              待登记 <strong :class="{ 'warn-text': recon.unregistered_returns.pending_sets > 0 }">
                {{ recon.unregistered_returns.pending_sets }}
              </strong> 套</p>
            <ul v-if="recon.unregistered_returns.pending_receipts.length" class="receipt-list">
              <li v-for="p in recon.unregistered_returns.pending_receipts" :key="p.receipt_no">
                <span>{{ p.receipt_no }}（原领用单 {{ p.requisition_no }}）</span>
                <button class="link" type="button" @click="quickRegister(p.receipt_no)">接续登记</button>
              </li>
            </ul>
            <p v-else class="ok-text">全部实退凭据均已登记，各只登记一次</p>
          </article>
        </div>

        <!-- 流程操作区 -->
        <div class="action-board">
          <div class="action-group">
            <h4>支出提交（失败恢复）</h4>
            <button
              class="btn primary"
              type="button"
              :disabled="activeCase.expense.paid || busy"
              @click="doSubmitExpense(false)"
            >提交支出（正常）</button>
            <button
              class="btn"
              type="button"
              :disabled="activeCase.expense.paid || busy"
              @click="doSubmitExpense(true)"
            >提交并模拟响应丢失</button>
            <button
              class="btn ghost"
              type="button"
              :disabled="!activeCase.expense.paid || busy"
              @click="doReplayExpense"
            >响应丢失后重放（幂等）</button>
          </div>

          <div class="action-group">
            <h4>退回凭据登记</h4>
            <select v-model="returnReceiptNo" :disabled="!pendingReceiptOptions.length">
              <option v-for="r in pendingReceiptOptions" :key="r" :value="r">{{ r }}</option>
            </select>
            <button class="btn primary" type="button" :disabled="!pendingReceiptOptions.length || busy"
              @click="doRegisterReturn">登记所选实退凭据</button>
          </div>

          <div class="action-group">
            <h4>审计与结案</h4>
            <button class="btn" type="button" :disabled="activeCase.audit.confirmed || busy"
              @click="doAudit">审计确认</button>
            <button class="btn primary" type="button"
              :disabled="!activeCase.audit.confirmed || activeCase.closeout.closed || busy"
              @click="doCloseout">结案回写预算</button>
            <button class="btn ghost" type="button" :disabled="busy" @click="doReopen">重新打开核对金额</button>
          </div>
        </div>

        <!-- 事件流水（回执链） -->
        <div class="timeline">
          <h4>执行回执事件流水</h4>
          <ul>
            <li v-for="(ev, idx) in activeCase.events" :key="idx" :class="`ev-${ev.type}`">
              <span class="ev-time">{{ ev.at }}</span>
              <span class="ev-type">{{ ev.type }}</span>
              <span class="ev-msg">{{ ev.message }}</span>
              <span class="ev-by">{{ ev.by }}</span>
            </li>
          </ul>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ cases.length }} 个演练支出执行台账</span>
      <span>同一演练的耗材支出只核销一次，退回凭据逐套只登记一次</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  closeout,
  confirmAudit,
  getReconciliation,
  handoff,
  listSettlementCases,
  registerReturn,
  reopenCase,
  submitExpense,
} from '@/api/drill-settlement'
import { listEntries } from '@/api/backend-service'
import type {
  ActionResult,
  DrillSettlementCase,
  EntryRow,
  Reconciliation,
} from '@/data/types'

const cases = ref<DrillSettlementCase[]>([])
const drills = ref<EntryRow[]>([])
const errorMessage = ref('')
const infoMessage = ref('')
const busy = ref(false)
const submitting = ref(false)

const showHandoff = ref(false)
const handoffForm = ref({
  drill_id: 0,
  requisition_no: '',
  used_sets: 7,
  returned_sets: 3,
  unit_amount: 120,
  delivered_by: '',
})

const activeCase = ref<DrillSettlementCase | null>(null)
const recon = ref<Reconciliation | null>(null)
const returnReceiptNo = ref('')

const paidCount = computed(() => cases.value.filter((c) => c.expense.paid).length)
const pendingReturnCount = computed(
  () => cases.value.filter((c) => c.return_receipts.some((r) => !r.registered)).length,
)
const closedCount = computed(() => cases.value.filter((c) => c.closeout.closed).length)

const pendingReceiptOptions = computed(() =>
  activeCase.value
    ? activeCase.value.return_receipts.filter((r) => !r.registered).map((r) => r.receipt_no)
    : [],
)

function registeredCount(row: DrillSettlementCase): number {
  return row.return_receipts.filter((r) => r.registered).length
}

function registeredAll(row: DrillSettlementCase): boolean {
  return row.return_receipts.every((r) => r.registered)
}

function statusClass(status: string): string {
  if (status === '已结案') return 'tag-ok'
  if (status === '退回待登记') return 'tag-pending'
  if (status === '审计已确认' || status === '退回已登记') return 'tag-info'
  return 'tag-pending'
}

function flash(result: ActionResult, successPrefix: string) {
  if (result.ok) {
    infoMessage.value = result.message || successPrefix
    errorMessage.value = ''
  } else {
    errorMessage.value = result.message || '操作失败'
    infoMessage.value = ''
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const [caseList, drillPage] = await Promise.all([
      listSettlementCases(),
      listEntries('emergency_drill'),
    ])
    cases.value = caseList.items
    drills.value = drillPage.items
    if (activeCase.value) {
      const refreshed = caseList.items.find((c) => c.id === activeCase.value?.id)
      if (refreshed) {
        activeCase.value = refreshed
        recon.value = await getReconciliation(refreshed.id)
        returnReceiptNo.value = pendingReceiptOptions.value[0] ?? ''
      } else {
        activeCase.value = null
        recon.value = null
      }
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '恢复现场失败'
  }
}

function openHandoff() {
  handoffForm.value = {
    drill_id: drills.value.length ? Number(drills.value[0].id) : 0,
    requisition_no: '',
    used_sets: 7,
    returned_sets: 3,
    unit_amount: 120,
    delivered_by: '',
  }
  showHandoff.value = true
}

async function submitHandoff() {
  submitting.value = true
  try {
    const result = await handoff({ ...handoffForm.value })
    flash(result, '回执已交付')
    if (result.ok) {
      showHandoff.value = false
      await reload()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交付失败'
  } finally {
    submitting.value = false
  }
}

async function viewDetail(row: DrillSettlementCase) {
  activeCase.value = row
  try {
    recon.value = await getReconciliation(row.id)
    returnReceiptNo.value = pendingReceiptOptions.value[0] ?? ''
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '对账数据读取失败'
  }
}

async function guardActive(): Promise<number | null> {
  if (!activeCase.value) return null
  busy.value = true
  return activeCase.value.id
}

async function doSubmitExpense(simulateLost: boolean) {
  const id = await guardActive()
  if (id === null) return
  try {
    const result = await submitExpense(id, {
      operator: '执行人-张财务',
      simulate_lost_response: simulateLost,
    })
    if (simulateLost && result.ok && result.response_delivered === false) {
      infoMessage.value = '服务端已落账，但客户端响应被撤销（按丢失处理），可安全重放'
      errorMessage.value = ''
    } else {
      flash(result, '支出已提交')
    }
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '支出提交失败'
  } finally {
    busy.value = false
  }
}

async function doReplayExpense() {
  const id = await guardActive()
  if (id === null) return
  try {
    const result = await submitExpense(id, {
      operator: '执行人-张财务',
      simulate_lost_response: false,
    })
    flash(result, '重放完成')
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '重放失败'
  } finally {
    busy.value = false
  }
}

async function doRegisterReturn() {
  const id = await guardActive()
  if (id === null || !returnReceiptNo.value) return
  try {
    const result = await registerReturn(id, {
      receipt_no: returnReceiptNo.value,
      operator: '预算值守-王财务',
    })
    flash(result, '退回凭据已登记')
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '退回登记失败'
  } finally {
    busy.value = false
  }
}

async function quickRegister(receiptNo: string) {
  const id = await guardActive()
  if (id === null) return
  try {
    const result = await registerReturn(id, {
      receipt_no: receiptNo,
      operator: '预算值守-王财务',
    })
    flash(result, '退回凭据已登记')
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '退回登记失败'
  } finally {
    busy.value = false
  }
}

async function doAudit() {
  const id = await guardActive()
  if (id === null) return
  try {
    const result = await confirmAudit(id, { auditor: '审计员-李审计' })
    flash(result, '审计确认完成')
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '审计确认失败'
  } finally {
    busy.value = false
  }
}

async function doCloseout() {
  const id = await guardActive()
  if (id === null) return
  try {
    const result = await closeout(id)
    flash(result, '已结案回写')
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '结案失败'
  } finally {
    busy.value = false
  }
}

async function doReopen() {
  const id = await guardActive()
  if (id === null) return
  try {
    const result = await reopenCase(id, { operator: '执行人-张财务' })
    flash(result, '已重新打开')
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '重新打开失败'
  } finally {
    busy.value = false
  }
}

onMounted(reload)
</script>

<style scoped>
.settlement-page .banner {
  padding: 8px 12px;
  border-radius: 6px;
  margin: 8px 0;
}
.info-text {
  color: #065f46;
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
}
.warn-text {
  color: #b45309;
}
.ok-text {
  color: #047857;
}
.muted {
  color: var(--muted);
}
.abnormal td {
  background: #fef3f2;
}
.tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 12px;
  white-space: nowrap;
}
.tag-paid {
  background: #dbeafe;
  color: #1d4ed8;
}
.tag-ok {
  background: #d1fae5;
  color: #047857;
}
.tag-pending {
  background: #fef3c7;
  color: #b45309;
}
.tag-info {
  background: #e0e7ff;
  color: #4338ca;
}
.modal-wide {
  width: min(920px, 96vw);
  max-height: 92vh;
  overflow: auto;
}
.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
}
.recon-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  margin: 12px 0;
}
.recon-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  background: #fafbfc;
}
.recon-card h4 {
  margin: 0 0 8px;
  font-size: 14px;
}
.recon-card p {
  margin: 4px 0;
  font-size: 13px;
}
.receipt-list {
  list-style: none;
  padding: 0;
  margin: 6px 0 0;
  font-size: 13px;
}
.receipt-list li {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 4px 0;
  border-bottom: 1px dashed var(--border);
}
.action-board {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  margin: 12px 0;
}
.action-group {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.action-group h4 {
  margin: 0 0 4px;
  font-size: 13px;
}
.action-group select {
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
}
.timeline {
  border-top: 1px solid var(--border);
  padding-top: 10px;
}
.timeline ul {
  list-style: none;
  padding: 0;
  margin: 0;
  max-height: 220px;
  overflow-y: auto;
}
.timeline li {
  display: grid;
  grid-template-columns: 150px 80px 1fr 90px;
  gap: 8px;
  padding: 5px 0;
  border-bottom: 1px solid #f0f2f5;
  font-size: 12px;
}
.ev-time {
  color: var(--muted);
  font-family: monospace;
}
.ev-type {
  font-weight: 600;
}
.ev-审计拦截 {
  color: #b42318;
}
.ev-支出重放 {
  color: #b45309;
}
.ev-by {
  color: var(--muted);
  text-align: right;
}
@media (max-width: 900px) {
  .recon-grid,
  .action-board,
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
