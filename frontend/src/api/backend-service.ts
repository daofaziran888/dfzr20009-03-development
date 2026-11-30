import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ----------------------------- 评级证据看板 -----------------------------

export type BoardSubmission = {
  id: number
  assessment_id: number
  考核项目: string
  评分结果: string
  考评日期: string
  submitted_at: string
  state: string
  effective: boolean
  invalidate_reason: string | null
}

export type BoardRound = {
  id: number
  review_id: number
  apprentice_id: number
  sequence_no: number
  status: string
  evidence_broken: boolean
  effective_submission_id: number | null
  conclusion: string | null
  created_at: string
  accepted_at: string | null
  decided_at: string | null
  decided_snapshot: Record<string, string | number> | null
  submissions: BoardSubmission[]
}

export type BoardItem = {
  review: EntryRow
  apprentice: EntryRow | null
  candidate_assessments: EntryRow[]
  rounds: BoardRound[]
  decided_round: BoardRound | null
  can_submit: boolean
}

export type BoardResult = {
  cards: { label: string; value: number }[]
  items: BoardItem[]
}

export async function loadReviewBoard(): Promise<BoardResult> {
  const response = await request('/api/review-board')
  if (!response.ok) throw new Error('证据看板读取失败')
  return await response.json()
}

export async function submitReviewMaterial(
  reviewId: number,
  assessmentId: number,
): Promise<ActionResult> {
  const response = await request(`/api/review-board/reviews/${reviewId}/submissions`, {
    method: 'POST',
    body: JSON.stringify({ assessment_id: assessmentId }),
  })
  return await response.json()
}

export async function acceptReviewRound(roundId: number): Promise<ActionResult> {
  const response = await request(`/api/review-board/rounds/${roundId}/accept`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  return await response.json()
}

export async function decideReviewRound(
  roundId: number,
  conclusion: string,
): Promise<ActionResult> {
  const response = await request(`/api/review-board/rounds/${roundId}/decide`, {
    method: 'POST',
    body: JSON.stringify({ action: '签结论', remark: conclusion }),
  })
  return await response.json()
}
