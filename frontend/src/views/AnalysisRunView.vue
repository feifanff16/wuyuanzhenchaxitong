<template>
  <div class="analysis-run">
    <h2>一键分析</h2>

    <el-card class="status-card">
      <div class="status-line">
        <div class="task-info">
          <span class="task-name">{{ taskInfo?.task_name || taskId }}</span>
          <span v-if="taskInfo?.data_source" class="task-source">数据：{{ taskInfo.data_source }}</span>
          <span v-if="taskInfo?.created_at" class="task-time">{{ formatLocalTime(taskInfo.created_at) }}</span>
        </div>
        <div class="algo-selects">
          <el-select v-model="selectedSorting" placeholder="分选算法" size="small" style="width:200px" :disabled="running">
            <el-option v-for="algo in sortingAlgorithms" :key="algo.algorithm_id" :label="algoLabel(algo)" :value="algo.algorithm_id" />
          </el-select>
          <span class="algo-arrow">→</span>
          <el-select v-model="selectedRecognition" placeholder="识别算法" size="small" style="width:200px" :disabled="running">
            <el-option v-for="algo in recognitionAlgorithms" :key="algo.algorithm_id" :label="algoLabel(algo)" :value="algo.algorithm_id" />
          </el-select>
        </div>
        <el-tag :type="statusType(analysisStatus)">{{ statusLabel(analysisStatus) }}</el-tag>
      </div>
      <el-progress :percentage="progressPercent" :status="progressStatus" style="margin-top:12px" />
      <div class="status-tip">{{ statusTip }}</div>
    </el-card>

    <el-card style="margin-top:20px">
      <template #header>分析流程</template>
      <div class="analysis-flow-scroll">
        <div class="analysis-flow" role="list" aria-label="一键分析流程">
          <div v-for="s in steps" :key="s.key" class="step-row" role="listitem">
            <div class="step-icon">
              <el-icon :size="22" :color="s.color">
                <component :is="s.icon" :class="s.status==='running' ? 'is-loading' : ''" />
              </el-icon>
            </div>
            <span class="step-label" :style="{color:s.color,fontWeight:s.status==='running' ? '600' : '400'}">
              {{ s.label }}
            </span>
            <span class="step-dur">{{ stepText(s.status) }}</span>
          </div>
        </div>
      </div>
    </el-card>

    <div class="action-bar">
      <el-button type="primary" size="large" @click="startAnalysis" :loading="running" :disabled="running" :icon="VideoPlay">
        {{ running ? '分析中...' : startButtonText }}
      </el-button>
      <el-button v-if="running" type="danger" size="large" @click="cancelAnalysis" :icon="VideoPause">
        中断分析
      </el-button>
      <el-button v-if="analysisStatus==='completed'" type="success" size="large" @click="viewResults">
        查看结果
      </el-button>
      <el-button v-if="analysisStatus==='completed'" size="large" @click="viewReport">
        生成快报
      </el-button>
    </div>

    <el-card style="margin-top:20px;background:#1E293B">
      <template #header><span style="color:#94A3B8">运行日志</span></template>
      <div v-for="(log,i) in logs" :key="i" class="log-line" :style="{color:logColor(log)}">
        {{ log }}
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
 import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { CircleCheck, CircleClose, Loading, VideoPause, VideoPlay } from '@element-plus/icons-vue'
import client from '@/api/client'
import { useAppStore } from '@/stores/app'
import { handleApiError } from '@/utils/error'
import { statusType, statusLabel } from '@/utils/format'

type StepState = 'pending' | 'running' | 'done' | 'failed'

const route = useRoute()
const router = useRouter()
const store = useAppStore()
const taskId = computed(() => route.params.taskId as string)
const taskInfo = ref<any>(null)

const running = ref(false)
const loadingStatus = ref(false)
const analysisStatus = ref('pending')
const progressPercent = ref(0)
const logs = ref<string[]>(['系统就绪，点击“开始一键分析”启动流程。'])
const sortingAlgorithms = ref<any[]>([])
const recognitionAlgorithms = ref<any[]>([])
const selectedSorting = ref('')
const selectedRecognition = ref('')
let pollTimer: number | undefined
const isAdmin = computed(() => store.currentUser?.role === 'admin')

const steps = reactive([
  { key:'quality_check', label:'数据质量检查', status:'pending' as StepState, icon:CircleCheck, color:'#CBD5E1' },
  { key:'preprocess', label:'数据预处理', status:'pending' as StepState, icon:CircleCheck, color:'#CBD5E1' },
  { key:'sorting', label:'脉冲分选', status:'pending' as StepState, icon:Loading, color:'#CBD5E1' },
  { key:'recognition', label:'辐射源识别', status:'pending' as StepState, icon:CircleCheck, color:'#CBD5E1' },
  { key:'history_match', label:'历史目标比对', status:'pending' as StepState, icon:CircleCheck, color:'#CBD5E1' },
  { key:'persist', label:'结果入库', status:'pending' as StepState, icon:CircleCheck, color:'#CBD5E1' },
])

const progressStatus = computed(() => {
  if (analysisStatus.value === 'completed') return 'success'
  if (analysisStatus.value === 'failed') return 'exception'
  return undefined
})

const startButtonText = computed(() => {
  if (analysisStatus.value === 'completed' || analysisStatus.value === 'failed') return '重新分析'
  return '开始一键分析'
})

const statusTip = computed(() => {
  if (loadingStatus.value) return '正在读取任务状态...'
  if (analysisStatus.value === 'completed') return '分析已完成，结果已入库，可以查看分析结果或生成快报。'
  if (analysisStatus.value === 'failed') return '分析失败，请查看下方日志定位原因。'
  if (running.value) return '分析正在执行，页面会自动刷新进度。'
  return '点击开始后，平台会依次执行分选、识别、目标库更新和结果入库。'
})

function applyStepStatus(key: string, backendStatus: string) {
  const step = steps.find(item => item.key === key)
  if (!step) return
  if (backendStatus === 'completed') {
    step.status = 'done'
    step.color = '#22C55E'
    step.icon = CircleCheck
  } else if (backendStatus === 'running') {
    step.status = 'running'
    step.color = '#2563EB'
    step.icon = Loading
  } else if (backendStatus === 'failed') {
    step.status = 'failed'
    step.color = '#EF4444'
    step.icon = CircleClose
  } else if (backendStatus === 'cancelled') {
    step.status = 'failed'
    step.color = '#94A3B8'
    step.icon = CircleClose
  } else {
    step.status = 'pending'
    step.color = '#CBD5E1'
    step.icon = CircleCheck
  }
}

function resetSteps() {
  for (const step of steps) {
    step.status = 'pending'
    step.color = '#CBD5E1'
    step.icon = CircleCheck
  }
  steps[2].icon = Loading
}

function algoLabel(algo: any) {
  return algo.algorithm_name || algo.algorithm_id
}

function syncFromStatus(data: any) {
  analysisStatus.value = data.status || 'pending'
  progressPercent.value = Number(data.percent || 0)
  running.value = ['preprocessing', 'analyzing'].includes(analysisStatus.value)

  if (Array.isArray(data.steps) && data.steps.length) {
    for (const item of data.steps) {
      applyStepStatus(item.name, item.status)
    }
  } else if (analysisStatus.value === 'completed') {
    progressPercent.value = 100
    for (const step of steps) {
      step.status = 'done'
      step.color = '#22C55E'
      step.icon = CircleCheck
    }
  }
}

async function fetchStatus() {
  if (!taskId.value || taskId.value === 'new') return
  loadingStatus.value = true
  try {
    const {data} = await client.get(`/tasks/${taskId.value}/analysis/status`)
    syncFromStatus(data)
    await fetchLogs()
    if (running.value) startPolling()
  } catch (e: any) {
    logs.value.push(`[WARN] 状态读取失败：${e.response?.data?.detail || e.message || '未知错误'}`)
  } finally {
    loadingStatus.value = false
  }
}

async function fetchAlgorithms() {
  if (!taskId.value || taskId.value === 'new') return
  try {
    const {data} = await client.get(`/tasks/${taskId.value}/analysis/algorithms`)
    sortingAlgorithms.value = (data.algorithms || []).filter((item: any) => item.algorithm_type === 'sorting')
    recognitionAlgorithms.value = (data.algorithms || []).filter((item: any) => item.algorithm_type === 'recognition')
    const activeSorting = sortingAlgorithms.value.find((item: any) => item.is_active)
    const activeRecognition = recognitionAlgorithms.value.find((item: any) => item.is_active)
    if (!selectedSorting.value && activeSorting) selectedSorting.value = activeSorting.algorithm_id
    if (!selectedRecognition.value && activeRecognition) selectedRecognition.value = activeRecognition.algorithm_id
  } catch (e: any) {
    logs.value.push(`[WARN] 算法列表读取失败：${e.response?.data?.detail || e.message || '未知错误'}`)
  }
}

async function syncDefaultAlgorithm(type: 'sorting' | 'recognition') {
  const algorithmId = type === 'sorting' ? selectedSorting.value : selectedRecognition.value
  if (!algorithmId) {
    ElMessage.warning(`请先选择${type === 'sorting' ? '分选' : '识别'}算法`)
    return
  }
  try {
    await client.put(`/admin/algorithms/${algorithmId}/default`, { is_default: true })
    ElMessage.success('系统默认算法已更新')
    await fetchAlgorithms()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '更新默认算法失败')
  }
}

async function fetchLogs() {
  try {
    const {data} = await client.get(`/tasks/${taskId.value}/analysis/logs`, { params: { tail: 20 } })
    if (data.logs && data.logs.length) {
      logs.value = data.logs.map((l: any) => `[${l.time?.slice(11,19) || ''}] [${l.level}] ${l.message}`)
    }
  } catch (e) { handleApiError(e, '加载分析日志失败') }
}

let pollRetryCount = 0
const POLL_MAX_RETRIES = 10
const POLL_LOG_LIMIT = 500

function startPolling() {
  if (pollTimer) return
  pollRetryCount = 0
  schedulePoll()
}

function schedulePoll() {
  if (!running.value) return
  pollTimer = window.setTimeout(async () => {
    try {
      const {data} = await client.get(`/tasks/${taskId.value}/analysis/status`)
      syncFromStatus(data)
      await fetchLogs()
      pollRetryCount = 0
      if (data.status === 'completed' || data.status === 'failed') {
        stopPolling()
        running.value = false
        logs.value.push(data.status === 'completed' ? '[INFO] 分析完成。' : '[ERROR] 分析失败。')
        if (data.status === 'completed') ElMessage.success('分析完成，结果已入库')
        return
      }
    } catch {
      pollRetryCount++
      if (pollRetryCount > POLL_MAX_RETRIES) {
        stopPolling()
        running.value = false
        logs.value.push(`[ERROR] 连续 ${POLL_MAX_RETRIES} 次状态查询失败，已停止轮询。`)
        ElMessage.error('状态查询持续失败，请检查后端是否正常运行')
        return
      }
      logs.value.push(`[WARN] 状态查询失败（${pollRetryCount}/${POLL_MAX_RETRIES}），重试中...`)
    }
    if (logs.value.length > POLL_LOG_LIMIT) logs.value = logs.value.slice(-POLL_LOG_LIMIT)
    schedulePoll()
  }, 2000)
}

function stopPolling() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = undefined
  }
}

async function startAnalysis() {
  if (!taskId.value || taskId.value === 'new') {
    ElMessage.warning('请先在工作台选择一个分析任务')
    router.push('/dashboard')
    return
  }

  stopPolling()
  resetSteps()
  running.value = true
  analysisStatus.value = 'preprocessing'
  progressPercent.value = 5
  logs.value = ['[INFO] 提交分析任务...']

  try {
    const algorithm_ids: Record<string, string> = {}
    if (selectedSorting.value) algorithm_ids.sorting = selectedSorting.value
    if (selectedRecognition.value) algorithm_ids.recognition = selectedRecognition.value
    const payload = Object.keys(algorithm_ids).length ? { algorithm_ids } : {}
    await client.post(`/tasks/${taskId.value}/analysis/run`, payload, { timeout: 300000 })
    logs.value.push('[INFO] 分析已启动，开始监控进度...')
    ElMessage.success('分析已启动')
    await fetchStatus()
    startPolling()
  } catch (e: any) {
    logs.value.push(`[ERROR] ${e.response?.data?.detail || '启动失败'}`)
    ElMessage.error(e.response?.data?.detail || '启动失败')
    running.value = false
    await fetchStatus()
  }
}

async function cancelAnalysis() {
  try {
    await ElMessageBox.confirm('确定中断当前分析？已处理的数据将保留。', '确认', { type:'warning' })
  } catch { return }
  try {
    logs.value.push('[INFO] 正在发送中断请求...')
    await client.post(`/tasks/${taskId.value}/analysis/cancel`)
    stopPolling()
    running.value = false
    analysisStatus.value = 'failed'
    logs.value.push('[WARN] 用户手动中断分析，等待后端终止算法子进程')
    ElMessage.warning('分析已中断，正在终止算法进程')
    // 5秒后重新拉取状态，确认后端已处理取消
    setTimeout(async () => {
      try {
        const { data } = await client.get(`/tasks/${taskId.value}/analysis/status`)
        syncFromStatus(data)
        await fetchLogs()
      } catch {}
    }, 5000)
  } catch (e: any) {
    if (e?.response?.status === 409) {
      ElMessage.info('当前状态无法中断（分析可能已结束）')
    } else {
      ElMessage.error(e.response?.data?.detail || e.message || '中断请求失败')
    }
    stopPolling()
    running.value = false
    await fetchStatus()
  }
}

function viewResults() {
  router.push(`/results/${taskId.value}`)
}

function viewReport() {
  router.push(`/reports/${taskId.value}`)
}

function stepText(status: StepState) {
  const labels: Record<StepState,string> = {
    pending: '等待中',
    running: '运行中...',
    done: '已完成',
    failed: '失败',
  }
  return labels[status]
}

function formatLocalTime(isoStr: string): string {
  // 兼容无时区字符串（数据库存的是 naive datetime），默认视为 UTC
  const normalized = /[+-]\d{2}:\d{2}$/.test(isoStr) || isoStr.endsWith('Z') ? isoStr : isoStr + 'Z'
  const d = new Date(normalized)
  if (isNaN(d.getTime())) return isoStr.slice(0, 16).replace('T', ' ')
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function logColor(log: string) {
  if (log.includes('ERROR') || log.includes('失败')) return '#EF4444'
  if (log.includes('WARN') || log.includes('WARNING')) return '#F59E0B'
  return '#CBD5E1'
}

onMounted(() => { loadTask() })
onActivated(() => { loadTask(); if (running.value) startPolling() })
onDeactivated(() => { stopPolling() })
onBeforeUnmount(() => { stopPolling() })

async function loadTask() {
  const tid = taskId.value
  if (!tid || tid === 'new') return
  try {
    const { data } = await client.get(`/tasks/${tid}`)
    taskInfo.value = data
  } catch { /* 失败不影响主流程 */ }
  await fetchAlgorithms()
  await fetchStatus()
}

watch(taskId, () => {
  stopPolling()
  resetSteps()
  logs.value = ['系统就绪']
  analysisStatus.value = 'pending'
  progressPercent.value = 0
  running.value = false
  loadTask()
})
</script>

<style scoped>
.analysis-run h2 { margin:0;font-size:20px;color:#0F172A; }
.status-card { margin-top:20px; }
.status-line { display:flex;align-items:center;gap:12px;justify-content:space-between; }
.task-info { display:flex;align-items:center;gap:12px;flex-wrap:wrap; }
.task-name { font-size:16px;font-weight:600;color:#0F172A; }
.task-source { font-size:13px;color:#64748B; }
.task-time { font-size:12px;color:#94A3B8; }
.status-tip { margin-top:8px;font-size:13px;color:#64748B; }
.algo-selects { display:flex;align-items:center;gap:6px; }
.algo-arrow { color:#94A3B8;font-size:14px; }
.analysis-flow-scroll { width:100%;overflow-x:auto;padding:4px 0 8px; }
.analysis-flow { display:grid;grid-template-columns:repeat(6,minmax(120px,1fr));min-width:720px; }
.step-row { position:relative;display:flex;flex-direction:column;align-items:center;gap:6px;padding:4px 8px;text-align:center;font-size:14px; }
.step-row:not(:last-child)::after { content:'';position:absolute;z-index:0;top:15px;left:calc(50% + 18px);right:calc(-50% + 18px);height:2px;background:#E2E8F0; }
.step-icon { position:relative;z-index:1;display:flex;padding:0 6px;background:#FFF; }
.step-label { position:relative;z-index:1;min-height:20px;white-space:nowrap; }
.step-dur { position:relative;z-index:1;font-size:12px;color:#94A3B8;white-space:nowrap; }
.action-bar { text-align:center;margin-top:20px;display:flex;gap:12px;justify-content:center;flex-wrap:wrap; }
.log-line { font-family:monospace;font-size:12px;line-height:1.8; }
</style>
