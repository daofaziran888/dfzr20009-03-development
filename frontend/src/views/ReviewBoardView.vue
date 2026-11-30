<template>
  <section class="page" data-module="review-board">
    <header class="page-head">
      <div>
        <h2>评级申报证据看板</h2>
        <p class="page-desc">
          申报人在此查看待送审对象的考评并送交指定材料；评议席按轮次受理、签结论。关联考评撤回会退回未受理轮次，须补送新材料并重新受理。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="board-reload" type="button" @click="reload">刷新看板</button>
        <RouterLink class="btn" to="/review">返回评级申报</RouterLink>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>

    <div class="stat-row">
      <article v-for="card in cards" :key="card.label" class="stat-card">
        <span class="stat-label">{{ card.label }}</span><strong class="stat-value">{{ card.value }}</strong>
      </article>
    </div>

    <p v-if="state === 'loading'" class="page-desc">正在读取证据看板…</p>

    <div v-for="item in items" :key="String(item.review.id)" class="board-card" :data-testid="`board-review-${item.review.id}`">
      <div class="board-card-head">
        <div>
          <h3 class="board-title">
            申报 #{{ item.review.id }} · {{ item.review['申报级别'] }}
            <span class="status-badge" :class="statusClass(String(item.review.status))">{{ item.review.status }}</span>
            <span v-if="item.review.material_broken" class="status-badge status-withdrawn" data-testid="material-broken">材料失效待补</span>
          </h3>
          <p class="page-desc">
            学员：{{ item.apprentice ? item.apprentice['学员姓名'] : '未关联' }}（ID:{{ item.review.apprentice_id ?? '—' }}）
            ｜ 技艺：{{ item.review['技艺类别'] }} ｜ 推荐单位：{{ item.review['推荐单位'] }}
          </p>
        </div>
      </div>

      <div class="board-grid">
        <div class="board-col">
          <h4 class="board-col-title">可用指定考评（本学员通过且未撤回）</h4>
          <div v-if="!item.candidate_assessments.length" class="board-empty">暂无可送审考评</div>
          <ul v-else class="candidate-list">
            <li v-for="assessment in item.candidate_assessments" :key="Number(assessment.id)" class="candidate-item">
              <div>
                <strong>{{ assessment['考核项目'] }}</strong>
                <span class="page-desc">｜{{ assessment['评分结果'] }}｜{{ assessment['考评日期'] }}</span>
              </div>
              <button
                class="btn primary"
                type="button"
                :data-testid="`submit-${item.review.id}-${assessment.id}`"
                :disabled="busy || locked(item)"
                @click="submitMaterial(item, Number(assessment.id))"
              >送交评议席</button>
            </li>
          </ul>
        </div>

        <div class="board-col">
          <h4 class="board-col-title">评议轮次与送审材料</h4>
          <div v-if="!item.rounds.length" class="board-empty">尚未开轮，送交材料后自动生成第一轮</div>
          <article v-for="rnd in item.rounds" :key="rnd.id" class="round-card" :data-testid="`round-${rnd.id}`">
            <div class="round-head">
              <span>第 {{ rnd.sequence_no }} 轮</span>
              <span class="status-badge" :class="roundStatusClass(rnd.status)">{{ rnd.status }}</span>
              <span v-if="rnd.evidence_broken" class="status-badge status-withdrawn">依据撤回</span>
            </div>
            <table class="data-table round-table">
              <thead><tr><th>考评</th><th>评分结果</th><th>送审日</th><th>材料状态</th></tr></thead>
              <tbody>
                <tr v-for="sub in rnd.submissions" :key="sub.id">
                  <td>{{ sub['考核项目'] }}</td>
                  <td>{{ sub['评分结果'] }}</td>
                  <td>{{ sub.submitted_at }}</td>
                  <td>
                    <span class="status-badge" :class="sub.state === '有效' ? 'status-confirmed' : 'status-withdrawn'">{{ sub.state }}</span>
                    <span v-if="sub.effective" class="status-badge status-pending">定案依据</span>
                  </td>
                </tr>
              </tbody>
            </table>
            <div v-if="rnd.decided_snapshot" class="snapshot-box" :data-testid="`snapshot-${rnd.id}`">
              <strong>定案评分快照（实际使用）：</strong>
              {{ rnd.decided_snapshot['考核项目'] }} ｜ {{ rnd.decided_snapshot['评分结果'] }} ｜
              考评 {{ rnd.decided_snapshot['考评日期'] }} ｜ 结论：{{ rnd.conclusion }}
            </div>
            <div v-else class="round-actions">
              <button
                v-if="rnd.status === '待受理'"
                class="btn"
                type="button"
                :data-testid="`accept-${rnd.id}`"
                :disabled="busy || rnd.evidence_broken"
                @click="acceptRound(rnd.id)"
              >{{ rnd.evidence_broken ? '待补材料后重新受理' : '受理本轮' }}</button>
              <button
                v-if="rnd.status === '已受理'"
                class="btn primary"
                type="button"
                :data-testid="`open-decide-${rnd.id}`"
                :disabled="busy"
                @click="openDecide(rnd)"
              >签结论</button>
              <span v-if="rnd.status === '待受理' && rnd.evidence_broken" class="error-text">
                监考人已撤回依据考评，申请人补送新材料后可恢复送审资格
              </span>
            </div>
          </article>
        </div>
      </div>
    </div>

    <div v-if="decideTarget" class="modal-backdrop" data-testid="decide-modal">
      <form class="modal" @submit.prevent="confirmDecide">
        <h3>第 {{ decideTarget.sequence_no }} 轮签结论</h3>
        <p class="page-desc">服务端将复检本轮有效材料的考评仍为「已确认 + 通过」，撤回成绩无法定案。</p>
        <label class="create-field">
          <span>评议结论</span>
          <textarea v-model="conclusion" data-testid="conclusion-input" rows="4" required></textarea>
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="decideTarget = null">取消</button>
          <button class="btn primary" data-testid="confirm-decide" type="submit" :disabled="busy">
            {{ busy ? '提交中…' : '确认定案' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import {
  acceptReviewRound,
  decideReviewRound,
  loadReviewBoard,
  submitReviewMaterial,
} from '@/api/backend-service'
import type { BoardItem, BoardResult, BoardRound } from '@/api/backend-service'

const cards = ref<BoardResult['cards']>([])
const items = ref<BoardItem[]>([])
const state = ref<'loading' | 'ready'>('loading')
const errorMessage = ref('')
const busy = ref(false)
const decideTarget = ref<BoardRound | null>(null)
const conclusion = ref('')

function locked(item: BoardItem): boolean {
  const status = String(item.review.status)
  return status === '已定案' || status === '已撤回'
}

function statusClass(status: string): string {
  const map: Record<string, string> = {
    已定案: 'status-confirmed',
    评议中: 'status-pending',
    待送审: 'status-pending',
    待补材料: 'status-withdrawn',
    已撤回: 'status-withdrawn',
    草稿: 'status-draft',
  }
  return map[status] ?? ''
}

function roundStatusClass(status: string): string {
  const map: Record<string, string> = {
    已定案: 'status-confirmed',
    已受理: 'status-pending',
    待受理: 'status-draft',
  }
  return map[status] ?? ''
}

async function reload() {
  state.value = 'loading'
  errorMessage.value = ''
  try {
    const payload = await loadReviewBoard()
    cards.value = payload.cards
    items.value = payload.items
    state.value = 'ready'
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '证据看板读取失败'
  }
}

async function submitMaterial(item: BoardItem, assessmentId: number) {
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await submitReviewMaterial(Number(item.review.id), assessmentId)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '送交材料失败'
  } finally {
    busy.value = false
  }
}

async function acceptRound(roundId: number) {
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await acceptReviewRound(roundId)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '受理失败'
  } finally {
    busy.value = false
  }
}

function openDecide(rnd: BoardRound) {
  decideTarget.value = rnd
  conclusion.value = ''
}

async function confirmDecide() {
  if (!decideTarget.value) return
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await decideReviewRound(decideTarget.value.id, conclusion.value.trim())
    if (!result.ok) throw new Error(result.message)
    decideTarget.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '签结论失败'
  } finally {
    busy.value = false
  }
}

onMounted(reload)
</script>

<style scoped>
.board-card { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 18px; }
.board-card-head { margin-bottom: 12px; }
.board-title { font-size: 17px; margin: 0 0 6px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.board-grid { display: grid; grid-template-columns: minmax(280px, 1fr) minmax(360px, 1.4fr); gap: 16px; }
.board-col-title { font-size: 14px; margin: 0 0 8px; color: var(--muted); }
.board-empty { color: var(--muted); font-size: 13px; padding: 12px; border: 1px dashed var(--border); border-radius: 8px; }
.candidate-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.candidate-item { display: flex; justify-content: space-between; align-items: center; gap: 10px; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; background: #fafbfc; }
.round-card { border: 1px solid var(--border); border-radius: 8px; padding: 12px; margin-bottom: 12px; background: #fafbfc; }
.round-head { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; font-weight: 600; }
.round-table { font-size: 12px; }
.round-table th, .round-table td { padding: 6px 8px; }
.round-actions { display: flex; gap: 10px; align-items: center; margin-top: 10px; flex-wrap: wrap; }
.snapshot-box { margin-top: 10px; padding: 10px 12px; border-left: 4px solid #2e7d32; background: #e6f7e6; border-radius: 4px; font-size: 13px; }
.status-badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: .8rem; font-weight: 500; }
.status-confirmed { background: #e6f7e6; color: #2e7d32; }
.status-pending { background: #fff3e0; color: #e65100; }
.status-withdrawn { background: #fce4ec; color: #c62828; }
.status-draft { background: #e3f2fd; color: #1565c0; }
.create-field textarea { width: 100%; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; }
@media (max-width: 900px) { .board-grid { grid-template-columns: 1fr; } }
</style>
