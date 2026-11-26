<template>
  <section class="decision-panel" data-testid="receipt-consumer-panel">
    <header class="panel-head">
      <div>
        <h3>领取单资格回执与送达决策</h3>
        <p class="panel-desc">
          消费可送达批次清单与已有内容回执，记录实际交付的独立批次，并保留被阻断的指纹依据。
        </p>
      </div>
      <button class="btn" data-testid="reload-decisions" type="button" @click="reload">
        刷新决策
      </button>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="decisions-error">{{ errorMessage }}</p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">独立交付批次</span>
        <strong class="stat-value" data-testid="delivered-count">{{ decisions?.独立交付批次数 ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">可送达批次</span>
        <strong class="stat-value">{{ decisions?.可送达批次.length ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">被阻断指纹</span>
        <strong class="stat-value" data-testid="blocked-count">{{ decisions?.被阻断指纹.length ?? 0 }}</strong>
      </article>
    </div>

    <h4>可送达批次的实际交付</h4>
    <table class="data-table">
      <thead>
        <tr><th>关联批次</th><th>碰撞类型</th><th>实际交付</th><th>资格回执</th></tr>
      </thead>
      <tbody>
        <tr v-for="batch in decisions?.可送达批次 ?? []" :key="batch.关联批次">
          <td>{{ batch.关联批次 }}</td>
          <td>
            <span :class="['collision-tag', batch.碰撞类型 === '结构相似' ? 'suspected' : 'clean']">
              {{ batch.碰撞类型 }}
            </span>
          </td>
          <td>{{ batch.已交付 ? batch.实际交付 : '未交付' }}</td>
          <td>{{ batch.资格回执.join('、') || '—' }}</td>
        </tr>
        <tr v-if="!decisions?.可送达批次.length">
          <td colspan="4" class="empty-state">暂无可送达批次</td>
        </tr>
      </tbody>
    </table>

    <h4>被阻断的指纹依据</h4>
    <table class="data-table">
      <thead>
        <tr><th>关联批次</th><th>指纹编号</th><th>指纹依据</th><th>阻断原因</th></tr>
      </thead>
      <tbody>
        <tr v-for="item in decisions?.被阻断指纹 ?? []" :key="item.指纹编号">
          <td>{{ item.关联批次 }}</td>
          <td>{{ item.指纹编号 }}</td>
          <td data-testid="blocked-fingerprint">{{ item.指纹依据 }}</td>
          <td>{{ item.阻断依据 }}</td>
        </tr>
        <tr v-if="!decisions?.被阻断指纹.length">
          <td colspan="4" class="empty-state">没有被阻断的指纹</td>
        </tr>
      </tbody>
    </table>

    <h4>已有内容回执（可在此页处理）</h4>
    <table class="data-table">
      <thead>
        <tr><th>回执编号</th><th>关联批次</th><th>碰撞类型</th><th>资格结论</th><th>状态</th><th>阻断依据</th></tr>
      </thead>
      <tbody>
        <tr v-for="receipt in decisions?.内容回执 ?? []" :key="receipt.回执编号">
          <td>{{ receipt.回执编号 }}</td>
          <td>{{ receipt.关联批次 }}</td>
          <td>{{ receipt.碰撞类型 }}</td>
          <td>{{ receipt.资格结论 }}</td>
          <td>{{ receipt.status }}</td>
          <td>{{ receipt.阻断依据 || '—' }}</td>
        </tr>
        <tr v-if="!decisions?.内容回执.length">
          <td colspan="6" class="empty-state">暂无内容回执</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { loadDecisions } from '@/api/delivery'
import type { DeliveryDecisions } from '@/api/delivery'

const decisions = ref<DeliveryDecisions | null>(null)
const errorMessage = ref('')

async function reload() {
  errorMessage.value = ''
  try {
    decisions.value = await loadDecisions()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '决策数据读取失败'
  }
}

onMounted(reload)
</script>
