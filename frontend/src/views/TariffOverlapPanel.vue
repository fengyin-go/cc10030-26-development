<template>
  <section class="overlap-panel" data-testid="tariff-overlap-panel">
    <header class="overlap-head">
      <div>
        <h3>同港重叠费率查询</h3>
        <p class="page-desc">按实际补给日检索同港当天同时生效的已审定费率，港代据此取得适用费率凭据后再确认油单结算。</p>
      </div>
    </header>
    <form class="overlap-form" @submit.prevent="search">
      <label class="filter-item">
        <span>加油港口</span>
        <input v-model="port" data-testid="overlap-port" placeholder="如 东港" required />
      </label>
      <label class="filter-item">
        <span>实际补给日</span>
        <input v-model="supplyDay" data-testid="overlap-day" type="date" required />
      </label>
      <button class="btn primary" data-testid="overlap-query" type="submit" :disabled="loading">
        {{ loading ? '查询中…' : '查询同港费率' }}
      </button>
      <button class="btn ghost" type="button" @click="reset">重置</button>
    </form>

    <p v-if="message" class="overlap-message" :class="{ warn: result && result.overlap }" data-testid="overlap-message">
      {{ message }}
    </p>

    <table v-if="result && result.items.length" class="data-table overlap-table">
      <thead>
        <tr>
          <th>凭据编号</th>
          <th>服务项目</th>
          <th>适用来源</th>
          <th>计费单位</th>
          <th>标准费率</th>
          <th>生效日期</th>
          <th>失效日期</th>
          <th>适用说明</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in result.items" :key="String(row.id)" :data-testid="`overlap-row-${row.id}`">
          <td>#{{ row.id }}</td>
          <td>{{ row['服务项目'] }}</td>
          <td>
            <span class="source-badge" :class="sourceClass(String(row['适用来源']))">
              {{ row['适用来源'] }}
            </span>
          </td>
          <td>{{ row['计费单位'] }}</td>
          <td>{{ row['标准费率'] }} {{ row['计费单位'] }}</td>
          <td>{{ row['生效日期'] }}</td>
          <td>{{ row['失效日期'] }}</td>
          <td class="overlap-note">{{ row['备注说明'] }}</td>
        </tr>
      </tbody>
    </table>
    <p v-else-if="searched" class="empty-state">该港口在补给日没有已审定且生效的费率凭据</p>

    <ul class="overlap-rules">
      <li>合同货费率只能用于持有合同补给证明且已核实的油单；证明未到时，待核合同来源油单先按现场采购价结算。</li>
      <li>计费单位不同的费率不能计算同一张油单；结算前须核对岸单数量与实际报账金额。</li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { queryOverlapTariffs, type OverlapResult } from '@/api/backend-service'

const port = ref('东港')
const supplyDay = ref('2026-12-08')
const loading = ref(false)
const searched = ref(false)
const result = ref<OverlapResult | null>(null)
const message = ref('')

function sourceClass(source: string): string {
  if (source === '合同货') return 'source-contract'
  if (source === '现场采购') return 'source-spot'
  return 'source-any'
}

async function search() {
  loading.value = true
  message.value = ''
  try {
    const payload = await queryOverlapTariffs(port.value.trim(), supplyDay.value)
    result.value = payload
    searched.value = true
    message.value = payload.message
  } catch (error) {
    message.value = error instanceof Error ? error.message : '同港重叠费率查询失败'
  } finally {
    loading.value = false
  }
}

function reset() {
  port.value = ''
  supplyDay.value = ''
  result.value = null
  message.value = ''
  searched.value = false
}

// 进入费率核算页即按默认场景查询，经办人可直接看到东港12月8日的同港重叠费率
onMounted(() => {
  void search()
})
</script>
