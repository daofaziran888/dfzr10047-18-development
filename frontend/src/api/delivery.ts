/** 送达决策接口：可送达批次清单、资格回执、领取单提交与接手核对。 */
import { request } from './client'

export type CollisionType = '结构相似' | '内容已收' | '无碰撞'

export type DeliverableBatch = {
  指纹编号: string
  关联批次: string
  碰撞类型: CollisionType
  重复判定: string
  去重处置: string
  命中重复批次: string
  内容指纹: string
  迟到内容指纹: string
  结构指纹: string
  核销状态: string
  送达凭据: string
  实际收件目标: string
  回执编号: string
  回执状态: string
  领取单编号: string
  写入申请状态: string
  目标写入次数: string
  可派发: boolean
  资格说明: string
}

export type EligibilityReceipt = {
  id?: number
  status: string
  pending?: boolean
  abnormal?: boolean
  回执编号: string
  关联批次: string
  指纹编号: string
  目标位置: string
  碰撞类型: CollisionType
  资格结论: string
  阻断依据: string
  内容指纹?: string
  领取单编号: string
  出具时间: string
}

export type ClaimDetail = {
  原派发定位: {
    领取单编号: string
    关联批次: string
    目标位置: string
    资格回执: string
    指纹编号: string
    领取时间: string
    领取人: string
  }
  内容核验状态: string
  写入申请状态: string
  写入申请已发起: boolean
  写入从未发起: boolean
  目标写入次数: string
  目标答复: string
  派发结论: string
  阻断依据: string
  已发起的写入: {
    投递记录编号: string
    状态: string
    目标位置: string
    投递行数: string
    写入申请时间: string
    目标答复: string
    投递结论: string
  }[]
  处理轨迹: Record<string, string>[]
  当前状态: string
}

export type DeliveryDecisions = {
  独立交付批次数: number
  可送达批次: {
    关联批次: string
    碰撞类型: CollisionType
    实际交付: string
    已交付: boolean
    资格回执: string[]
  }[]
  被阻断指纹: { 关联批次: string; 指纹编号: string; 指纹依据: string; 阻断依据: string }[]
  内容回执: EligibilityReceipt[]
}

type ActionResult = { ok: boolean; message: string; entry?: Record<string, unknown> }

export async function listDeliverableBatches(
  collisionType = '',
): Promise<{ items: DeliverableBatch[]; total: number }> {
  const query = collisionType
    ? `?collision_type=${encodeURIComponent(collisionType)}`
    : ''
  const response = await request(`/api/delivery/eligible-batches${query}`)
  if (!response.ok) throw new Error('可送达批次清单读取失败')
  return await response.json()
}

export async function issueReceipt(
  intakeBatch: string,
  targetPath: string,
): Promise<ActionResult> {
  const response = await request('/api/delivery/receipts', {
    method: 'POST',
    body: JSON.stringify({ intake_batch: intakeBatch, target_path: targetPath }),
  })
  return await response.json()
}

export async function openClaim(
  claimNo: string,
  intakeBatch: string,
  targetPath: string,
  receiptNo = '',
): Promise<ActionResult> {
  const response = await request('/api/delivery/claims', {
    method: 'POST',
    body: JSON.stringify({
      claim_no: claimNo,
      intake_batch: intakeBatch,
      target_path: targetPath,
      receipt_no: receiptNo,
      actor: '值班员',
    }),
  })
  return await response.json()
}

export async function submitClaim(claimNo: string): Promise<ActionResult> {
  const response = await request(`/api/delivery/claims/${claimNo}/submit`, {
    method: 'POST',
    body: JSON.stringify({ actor: '值班员' }),
  })
  return await response.json()
}

export async function retryCheck(claimNo: string): Promise<ActionResult> {
  const response = await request(`/api/delivery/claims/${claimNo}/retry-check`, {
    method: 'POST',
  })
  return await response.json()
}

export async function markTimeout(claimNo: string, stage = 'both'): Promise<ActionResult> {
  const response = await request(`/api/delivery/claims/${claimNo}/timeout`, {
    method: 'POST',
    body: JSON.stringify({ stage }),
  })
  return await response.json()
}

export async function targetResponse(
  claimNo: string,
  decision: '接受' | '拒绝',
  detail = '',
): Promise<ActionResult> {
  const response = await request(`/api/delivery/claims/${claimNo}/target-response`, {
    method: 'POST',
    body: JSON.stringify({ decision, detail }),
  })
  return await response.json()
}

export async function loadClaimDetail(claimNo: string): Promise<ClaimDetail> {
  const response = await request(`/api/delivery/claims/${claimNo}/detail`)
  if (!response.ok) throw new Error(`领取单 ${claimNo} 详情读取失败`)
  return await response.json()
}

export async function loadDecisions(targetPath = ''): Promise<DeliveryDecisions> {
  const query = targetPath ? `?target_path=${encodeURIComponent(targetPath)}` : ''
  const response = await request(`/api/delivery/decisions${query}`)
  if (!response.ok) throw new Error('结果投递决策数据读取失败')
  return await response.json()
}
