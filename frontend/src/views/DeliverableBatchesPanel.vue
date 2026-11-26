<template>
  <section class="decision-panel" data-testid="deliverable-panel">
    <header class="panel-head">
      <div>
        <h3>可送达批次清单</h3>
        <p class="panel-desc">
          结构相同只列疑似，实际同一内容确认后才阻断重复送达；勾选批次后领办并提交派发。
        </p>
      </div>
      <div class="panel-actions">
        <label class="collision-filter">
          <span>碰撞类型</span>
          <select v-model="collisionType" data-testid="collision-filter" @change="reload">
            <option value="">全部</option>
            <option value="结构相似">结构相似</option>
            <option value="内容已收">内容已收</option>
            <option value="无碰撞">无碰撞</option>
          </select>
        </label>
        <button class="btn" data-testid="reload-deliverable" type="button" @click="reload">
          刷新清单
        </button>
      </div>
    </header>

    <form class="claim-lookup" @submit.prevent="locate(reopenNo)">
      <label>
        <span>重新打开领取单</span>
        <input
          v-model="reopenNo"
          data-testid="reopen-claim"
          placeholder="输入领取单编号，例如 CL-A-01"
        />
      </label>
      <button class="btn" data-testid="reopen-submit" type="submit">打开</button>
    </form>

    <p v-if="message" class="panel-message" data-testid="panel-message">{{ message }}</p>
    <p v-if="errorMessage" class="error-text" data-testid="panel-error">{{ errorMessage }}</p>

    <table class="data-table">
      <thead>
        <tr>
          <th>选中</th>
          <th>关联批次</th>
          <th>碰撞类型</th>
          <th>指纹编号</th>
          <th>重复判定</th>
          <th>资格说明</th>
          <th>领取单 / 写入</th>
          <th>既有凭据</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="item in items"
          :key="item.关联批次"
          :data-testid="`deliverable-${item.关联批次}`"
          :data-collision="item.碰撞类型"
        >
          <td>
            <input
              type="radio"
              name="deliverable-batch"
              :value="item.关联批次"
              :disabled="!item.可派发"
              :data-testid="`select-${item.关联批次}`"
              v-model="selectedBatch"
              @change="onSelect(item)"
            />
          </td>
          <td>{{ item.关联批次 }}</td>
          <td>
            <span :class="['collision-tag', collisionClass(item.碰撞类型)]">
              {{ item.碰撞类型 }}
            </span>
          </td>
          <td>{{ item.指纹编号 }}</td>
          <td>{{ item.重复判定 || '—' }}</td>
          <td>{{ item.资格说明 }}</td>
          <td>
            <span v-if="item.领取单编号">
              {{ item.领取单编号 }} / {{ item.写入申请状态 }}（{{ item.目标写入次数 }} 次）
            </span>
            <span v-else>—</span>
          </td>
          <td>
            <span v-if="item.送达凭据">{{ item.送达凭据 }} → {{ item.实际收件目标 }}</span>
            <span v-else>—</span>
          </td>
          <td class="row-actions">
            <button
              class="link"
              type="button"
              :data-testid="`dispatch-${item.关联批次}`"
              :disabled="!item.可派发"
              @click="dispatch(item)"
            >
              选中派发
            </button>
            <button
              v-if="item.领取单编号"
              class="link"
              type="button"
              :data-testid="`locate-${item.关联批次}`"
              @click="locate(item.领取单编号)"
            >
              定位原派发
            </button>
          </td>
        </tr>
        <tr v-if="!items.length">
          <td colspan="9" class="empty-state">当前碰撞类型下没有可送达批次</td>
        </tr>
      </tbody>
    </table>

    <section v-if="activeClaim" class="claim-box" data-testid="claim-box">
      <header class="claim-head">
        <h4>领取单 {{ activeClaim.原派发定位.领取单编号 }}</h4>
        <span>批次 {{ activeClaim.原派发定位.关联批次 }} → {{ activeClaim.原派发定位.目标位置 }}</span>
        <span class="claim-status">{{ activeClaim.当前状态 }}</span>
      </header>

      <dl class="claim-grid">
        <div>
          <dt>内容核验</dt>
          <dd data-testid="verify-state">{{ activeClaim.内容核验状态 }}</dd>
        </div>
        <div>
          <dt>写入申请</dt>
          <dd data-testid="write-state">{{ activeClaim.写入申请状态 }}</dd>
        </div>
        <div>
          <dt>写入是否发起</dt>
          <dd data-testid="write-started">
            {{ activeClaim.写入申请已发起 ? '已发起的写入' : '从未发起' }}
          </dd>
        </div>
        <div>
          <dt>目标写入次数</dt>
          <dd data-testid="write-count">{{ activeClaim.目标写入次数 }}</dd>
        </div>
        <div>
          <dt>目标答复</dt>
          <dd>{{ activeClaim.目标答复 || '—' }}</dd>
        </div>
        <div>
          <dt>派发结论</dt>
          <dd data-testid="dispatch-conclusion">{{ activeClaim.派发结论 }}</dd>
        </div>
      </dl>

      <p v-if="activeClaim.阻断依据" class="error-text" data-testid="blocked-basis">
        阻断依据：{{ activeClaim.阻断依据 }}
      </p>

      <div v-if="activeClaim.已发起的写入.length" class="write-list">
        <h5>已发起的写入（从未发起的写入不在此列）</h5>
        <ul>
          <li v-for="write in activeClaim.已发起的写入" :key="write.投递记录编号">
            {{ write.投递记录编号 }} · {{ write.状态 }} · {{ write.投递行数 }} 行 ·
            {{ write.投递结论 }}
          </li>
        </ul>
      </div>

      <div class="claim-actions">
        <button class="btn primary" data-testid="submit-claim" type="button" @click="submit">
          提交派发
        </button>
        <button class="btn" data-testid="retry-check" type="button" @click="retry">
          断线重试核对
        </button>
        <button class="btn" data-testid="mark-timeout" type="button" @click="timeout">
          登记相互超时
        </button>
        <button class="btn" data-testid="target-accept" type="button" @click="respond('接受')">
          目标接受
        </button>
        <button class="btn" data-testid="target-reject" type="button" @click="respond('拒绝')">
          目标拒绝
        </button>
      </div>

      <details v-if="activeClaim.处理轨迹.length" class="trace">
        <summary>处理轨迹（{{ activeClaim.处理轨迹.length }} 步）</summary>
        <ol>
          <li v-for="(step, index) in activeClaim.处理轨迹" :key="index">
            {{ step.动作 }}：{{ step.结果 || step.说明 || '' }}
          </li>
        </ol>
      </details>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  loadClaimDetail,
  listDeliverableBatches,
  markTimeout,
  openClaim,
  retryCheck,
  submitClaim,
  targetResponse,
} from '@/api/delivery'
import type { ClaimDetail, CollisionType, DeliverableBatch } from '@/api/delivery'

const items = ref<DeliverableBatch[]>([])
const collisionType = ref<'' | CollisionType>('')
const selectedBatch = ref('')
const selectedItem = ref<DeliverableBatch | null>(null)
const activeClaim = ref<ClaimDetail | null>(null)
const reopenNo = ref('')
const message = ref('')
const errorMessage = ref('')

function collisionClass(type: CollisionType) {
  if (type === '内容已收') return 'blocked'
  if (type === '结构相似') return 'suspected'
  return 'clean'
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listDeliverableBatches(collisionType.value)
    items.value = payload.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '清单读取失败'
  }
}

function onSelect(item: DeliverableBatch) {
  selectedItem.value = item
  if (item.领取单编号) void locate(item.领取单编号)
}

async function dispatch(item: DeliverableBatch) {
  errorMessage.value = ''
  message.value = ''
  try {
    // 派发目标用独立位置；既有送达凭据上的收件目标只作核对，不复用为写入目标。
    const targetPath = `/data/cooked/claim/${item.关联批次}/`
    const opened = await openClaim(
      `CL-${item.关联批次}`,
      item.关联批次,
      targetPath,
      item.回执编号,
    )
    if (!opened.ok) throw new Error(opened.message)
    message.value = opened.message
    const claim = (opened.entry ?? {}) as { 领取单编号?: string }
    const claimNo = String(claim.领取单编号 || `CL-${item.关联批次}`)
    await locate(claimNo)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '派发失败'
  }
}

async function locate(claimNo: string) {
  const normalized = (claimNo || '').trim()
  if (!normalized) return
  errorMessage.value = ''
  try {
    activeClaim.value = await loadClaimDetail(normalized)
    reopenNo.value = normalized
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '领取单详情读取失败'
  }
}

async function submit() {
  if (!activeClaim.value) return
  errorMessage.value = ''
  message.value = ''
  try {
    const result = await submitClaim(activeClaim.value.原派发定位.领取单编号)
    message.value = result.message
    await locate(activeClaim.value.原派发定位.领取单编号)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '提交失败'
  }
}

async function retry() {
  if (!activeClaim.value) return
  message.value = ''
  try {
    const result = await retryCheck(activeClaim.value.原派发定位.领取单编号)
    message.value = result.message
    await locate(activeClaim.value.原派发定位.领取单编号)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '重试核对失败'
  }
}

async function timeout() {
  if (!activeClaim.value) return
  message.value = ''
  try {
    const result = await markTimeout(activeClaim.value.原派发定位.领取单编号)
    message.value = result.message
    await locate(activeClaim.value.原派发定位.领取单编号)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记超时失败'
  }
}

async function respond(decision: '接受' | '拒绝') {
  if (!activeClaim.value) return
  message.value = ''
  try {
    const result = await targetResponse(activeClaim.value.原派发定位.领取单编号, decision)
    message.value = result.message
    await locate(activeClaim.value.原派发定位.领取单编号)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '目标答复登记失败'
  }
}

onMounted(reload)
</script>
