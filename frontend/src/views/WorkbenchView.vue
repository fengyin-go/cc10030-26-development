<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <TariffOverlapPanel v-if="meta.key === 'tariff'" />

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column" :class="{ 'payable-cell': column === '应付结果' && row[column] }">
            <template v-if="column === '应付结果' && row[column]">
              <span class="payable-result" :data-testid="`payable-${row.id}`">{{ row[column] }}</span>
            </template>
            <template v-else>{{ row[column] ?? '—' }}</template>
          </td>
          <td>
            <span class="status-badge" :class="statusClass(String(row.status))">{{ row.status }}</span>
          </td>
          <td class="row-actions">
            <button
              v-for="action in availableActions(row)"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <span v-if="!availableActions(row).length" class="muted-text">无</span>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in createFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            :type="isDateField(field) ? 'date' : 'text'"
            :required="isRequired(field)"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="proofPrompt.open" class="modal-backdrop" data-testid="proof-modal">
      <form class="modal" @submit.prevent="confirmProof">
        <h3>补交合同证明</h3>
        <p class="page-desc">登记合同补给证明编号后提交核实；原票结算结果暂不变更，核实通过后差额另办。</p>
        <label class="create-field">
          <span>合同补给证明编号</span>
          <input v-model="proofPrompt.no" data-testid="proof-no" placeholder="如 HT-DG-20261208-07" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="closeProof">取消</button>
          <button class="btn primary" data-testid="proof-submit" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '提交证明' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
      <span v-else-if="lastMessage" class="ok-text">{{ lastMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import TariffOverlapPanel from '@/views/TariffOverlapPanel.vue'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const lastMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const proofPrompt = ref<{ open: boolean; id: number | null; no: string }>({ open: false, id: null, no: '' })

// 登记时仅后端必填字段强制 required，其余业务字段可留空走领域默认值
const REQUIRED_BY_MODULE: Record<string, string[]> = {
  tariff: ['服务项目', '适用港口', '计费单位', '标准费率', '生效日期', '失效日期'],
  fuel_log: ['船舶编号', '加油港口', '燃料类型'],
}
const requiredFields = REQUIRED_BY_MODULE[meta.key] ?? meta.fields.slice(0, 3)

// 系统经办字段只能由结算/证明动作回写，登记时不开放手工录入
const SYSTEM_FIELDS_BY_MODULE: Record<string, string[]> = {
  fuel_log: ['单价', '合同证明编号', '适用费率编号', '结算金额', '应付结果'],
}
const createFields = computed(() =>
  meta.fields.filter((field) => !(SYSTEM_FIELDS_BY_MODULE[meta.key] ?? []).includes(field)),
)

function isDateField(field: string): boolean {
  return field.endsWith('日期') || field.endsWith('时间')
}

// 动作与状态的适配关系：只在业务允许的状态下展示办理入口
const ACTION_VISIBILITY: Record<string, (row: EntryRow) => boolean> = {
  提交结算: (row) => String(row.status) === '已核验',
  核验燃料: (row) => ['草稿', '待核验'].includes(String(row.status)),
  退回修正: (row) => String(row.status) !== '草稿' && String(row.status) !== '已结算',
  补交合同证明: (row) => String(row['合同来源']) === '待核合同来源',
  核实合同证明: (row) => String(row['合同来源']) === '已提交待核实',
}

const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => String(row.status) === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function isRequired(field: string): boolean {
  return requiredFields.includes(field)
}

function availableActions(row: EntryRow): string[] {
  return meta.actions.filter((action) => {
    const guard = ACTION_VISIBILITY[action]
    return guard ? guard(row) : true
  })
}

function statusClass(status: string): string {
  if (status === '已结算' || status === '已审定' || status === '已核验') return 'status-done'
  if (status === '草稿') return 'status-draft'
  return 'status-wait'
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(createFields.value.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function closeProof() {
  proofPrompt.value = { open: false, id: null, no: '' }
}

async function confirmProof() {
  if (proofPrompt.value.id === null) return
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, proofPrompt.value.id, '补交合同证明', proofPrompt.value.no.trim())
    if (!result.ok) throw new Error(result.message)
    lastMessage.value = result.message
    closeProof()
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '合同证明提交失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  if (action === '补交合同证明') {
    proofPrompt.value = { open: true, id: Number(row.id), no: '' }
    return
  }
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    lastMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
