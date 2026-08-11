<template>
  <div class="recognition-page-native">
    <section class="recognition-algorithm-switch" aria-label="识别算法切换">
      <AlgorithmSwitchPanel
        :items="recognitionSwitchItems"
        :model-value="selectedAlgorithmId"
        @update:model-value="selectAlgorithm"
      />
    </section>

    <main class="recognition-main">
      <div class="recognition-grid">
        <section class="recognition-config-cell">
          <div class="recognition-config-card">
            <div class="recognition-config-header"><h3>输入数据</h3></div>
            <div class="config-section input-section">
              <div class="file-input-row">
                <button class="file-input" type="button" style="flex:1" @click="fileInputRef?.click()">
                  <span class="file-name" :title="currentState.selectedFile?.name">{{ currentState.selectedFile ? currentState.selectedFile.name : '请选择 CSV 文件' }}</span>
                  <span class="file-action">选择</span>
                </button>
                <input ref="fileInputRef" type="file" accept=".csv" style="display:none" @change="handleFile" />
              </div>
              <div class="sorting-data-info"><span>脉冲数量: <strong>{{ currentState.inputPulseCount || '--' }}</strong></span></div>
            </div>

            <div class="config-section param-section">
              <h4>算法参数设置</h4>
              <div v-if="schoolKey(currentAlgorithm) === 'zhongshan'" class="config-row param-grid zhongshan-model-row">
                <div class="config-item model-item">
                  <label>模型权重</label>
                  <div class="file-input-row compact-file-row">
                    <button class="file-input" type="button" style="flex:1" @click="modelFileInputRef?.click()">
                      <span class="file-name" :title="currentState.modelFile?.name || String(currentState.paramsDraft.model_path || 'rbirnn_model.pt')">{{ currentState.modelFile ? currentState.modelFile.name : `内置 ${currentState.paramsDraft.model_path || 'rbirnn_model.pt'}` }}</span>
                      <span class="file-action">选择</span>
                    </button>
                    <input ref="modelFileInputRef" type="file" accept=".pth,.pt,.h5,.onnx,.bin,.pkl,*" style="display:none" @change="handleModelFile" />
                  </div>
                </div>
              </div>



              <div v-if="paramKeys.length" class="config-row param-grid">
                <div v-for="key in paramKeys" :key="key" class="config-item">
                  <label class="label-with-info">
                    <span>{{ displayParamLabel(key) }}</span>
                    <span class="param-info-icon" tabindex="0" role="img" :aria-label="`${displayParamLabel(key)}参数帮助`" :title="displayParamDesc(key)">?</span>
                  </label>
                  <el-switch v-if="paramTypeFor(key) === 'boolean'" v-model="currentState.paramsDraft[key]" />
                  <input
                    v-else
                    v-model="currentState.paramsDraft[key]"
                    :type="isNumericParam(key) ? 'number' : 'text'"
                    :min="currentAlgorithm?.param_schema?.[key]?.min"
                    :max="currentAlgorithm?.param_schema?.[key]?.max"
                    @focus="rememberInputValue"
                    @blur="validateParam(key, $event)"
                  />
                </div>
              </div>
              <el-empty v-else description="该算法未定义运行参数" :image-size="70" />
            </div>

            <div class="algo-actions">
              <button class="btn btn-primary" :disabled="!canRun && !currentState.running" @click="toggleRun">
                <span>{{ currentState.running ? '正在识别，点击停止' : '开始识别' }}</span>
              </button>
              <button v-if="currentState.running" class="btn btn-danger" @click="stopRun">
                <span>停止识别</span>
              </button>
              <button class="btn btn-secondary" :disabled="!currentAlgorithm || !paramKeys.length" @click="saveDefaults">
                <span>保存默认参数</span>
              </button>
              <button class="btn btn-secondary" :disabled="!currentState.currentRunId" @click="downloadResult">
                <span>下载完整结果</span>
              </button>
              <button class="btn btn-warning" :disabled="!currentAlgorithm || currentAlgorithm.is_default" @click="setDefaultAlgorithm"><span>设为默认算法</span></button>
            </div>

            <div v-if="currentState.running || currentState.runResponse" class="run-progress-card native-progress-card">
              <div class="run-progress-head">
                <span>{{ currentState.runText }}</span>
                <span v-if="currentState.running">已运行 {{ currentState.elapsedSeconds }} 秒</span>
              </div>
              <el-progress
                :percentage="currentState.running ? undefined : currentState.progress"
                :indeterminate="currentState.running"
                :status="currentState.progress >= 100 && !currentState.running ? (currentState.runResponse?.status === 'failed' ? 'exception' : 'success') : undefined"
              />
            </div>
          </div>
        </section>
      </div>

      <section class="results-panel">
        <div class="results-header">
          <div class="results-title">
            <h4>识别结果</h4>
            <span v-if="currentLibraryVersion" class="library-version-badge">型号库 v{{ currentLibraryVersion }}</span>
          </div>
          <div class="results-stats">
            <div class="result-stat verification-metric" v-for="stat in resultStats" :key="stat.label">
              <span class="label">{{ stat.label }}</span>
              <span class="value" :class="stat.highlight ? 'highlight green' : ''" :data-metric-state="stat.state">{{ stat.text }}</span>
            </div>
          </div>
        </div>
        <div class="results-table table-wrap">
          <el-table :key="'main_' + selectedAlgorithmId" :data="resultRows" height="430" stripe empty-text="暂无识别结果，请上传数据并运行算法">
            <el-table-column v-for="col in tableColumns" :key="col.prop" :prop="col.prop" :label="col.label" :min-width="col.minWidth || 120" show-overflow-tooltip>
              <template #default="scope">
                <el-tag v-if="col.kind === 'status'" :type="mappingStatusType(scope.row[col.prop])" size="small">
                  {{ mappingStatusText(scope.row[col.prop]) }}
                </el-tag>
                <span v-else-if="col.kind === 'version'">{{ formatLibraryVersion(scope.row[col.prop]) }}</span>
                <span v-else-if="col.kind === 'model'">{{ radarModelText(scope.row) }}</span>
                <span v-else>{{ formatCell(scope.row[col.prop], col.kind) }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </section>

    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, markRaw, onBeforeUnmount, onDeactivated, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import client from '@/api/client'
import { formatPercent, verificationMetric, type VerificationMetricDisplay } from '@/utils/format'
import AlgorithmSwitchPanel, { type AlgorithmSwitchItem } from '@/components/verification/AlgorithmSwitchPanel.vue'
import { type AlgorithmItem, type CsvRow } from '@/types'
import {
  parseCsv, splitCsvLine, csvEscape, normalizeParams,
  schoolKey as _schoolKey, schoolRank as _schoolRank, recognitionSchoolMeta as _recognitionSchoolMeta,
  SCHOOL_ORDER, previousInputNumber, rememberInputValue,
} from '@/composables/useSharedUtils'
// SCHOOL_ORDER / schoolKey / schoolRank / recognitionSchoolMeta 已导入，下方使用别名

type Row = CsvRow

interface RunState {
  running: boolean
  progress: number
  runText: string
  elapsedSeconds: number
  elapsedTimer: ReturnType<typeof setInterval> | undefined
  runGeneration: number
  runResponse: any | null
  currentRunId: string
  selectedFile: File | null
  modelFile: File | null
  inputPulseCount: number
  paramsDraft: Record<string, any>
}

const fileInputRef = ref<HTMLInputElement | null>(null)
const modelFileInputRef = ref<HTMLInputElement | null>(null)
const algorithms = ref<AlgorithmItem[]>([])
const selectedAlgorithmId = ref('')
const runStates = reactive<Record<string, RunState>>({})

const recognitionAlgorithms = computed(() => algorithms.value.filter(a => a.algorithm_type === 'recognition' && a.enabled !== false))
// SCHOOL_ORDER 已从 composable 导入
const displayRecognitionAlgorithms = computed(() => [...recognitionAlgorithms.value].sort((a, b) => schoolRank(a) - schoolRank(b)))
const recognitionSwitchItems = computed<AlgorithmSwitchItem[]>(() =>
  displayRecognitionAlgorithms.value.map(a => ({ id: a.algorithm_id, school: schoolMeta(a).name, name: schoolMeta(a).desc })),
)
const currentAlgorithm = computed(() => recognitionAlgorithms.value.find(a => a.algorithm_id === selectedAlgorithmId.value) || null)

function getState(algoId: string): RunState {
  if (!runStates[algoId]) {
    runStates[algoId] = {
      running: false, progress: 0, runText: '等待运行', elapsedSeconds: 0,
      elapsedTimer: undefined, runGeneration: 0, runResponse: null, currentRunId: '',
      selectedFile: null, modelFile: null, inputPulseCount: 0, paramsDraft: {},
    }
  }
  return runStates[algoId]
}

const currentState = computed(() => getState(selectedAlgorithmId.value))

const paramKeys = computed(() => {
  const algo = currentAlgorithm.value; if (!algo) return []
  return Object.entries(algo.param_schema || {})
    .filter(([name, meta]) => meta.editable === true && Object.prototype.hasOwnProperty.call(currentState.value.paramsDraft, name))
    .map(([name]) => name)
})
const canRun = computed(() => Boolean(currentAlgorithm.value && currentState.value.selectedFile && !currentState.value.running))
const resultRows = computed<Row[]>(() => currentState.value.runResponse?.result?.rows || [])
const currentLibraryVersion = computed(() => {
  const outputs = currentState.value.runResponse?.outputs || {}
  return outputs.radar_library_version || resultRows.value[0]?.radar_library_version || null
})
const resultStats = computed(() => {
  const metrics = currentState.value.runResponse?.metrics || {}
  const recognitionAccuracy = recognitionAccuracyMetric(metrics)
  return [
    { label: '识别数', highlight: true, ...verificationMetric(firstMetric(metrics, ['emitters_recognized', 'detected_source_count', 'preflight_detected_emitters'])) },
    { label: '识别准确率', highlight: true, ...verificationMetric(recognitionAccuracy, v => formatPercent(v), metrics.has_truth === false) },
    { label: '置信度', highlight: true, ...verificationMetric(metrics.mean_confidence, v => formatPercent(v)) },
  ]
})
const tableColumns = computed(() => {
  const base: { prop: string; label: string; minWidth: number; kind?: string }[] = [
    { prop: 'emitter_cluster_id', label: '分选簇', minWidth: 110 },
    { prop: 'predicted_radar_id', label: 'RadarID', minWidth: 90 },
    { prop: 'radar_model', label: '雷达型号', minWidth: 180, kind: 'model' },
    { prop: 'platform_type', label: '平台', minWidth: 90 },
    { prop: 'mapping_status', label: '映射状态', minWidth: 130, kind: 'status' },
    { prop: 'confidence', label: '置信度', minWidth: 100, kind: 'confidence' },
    { prop: 'radar_library_version', label: '型号库版本', minWidth: 110, kind: 'version' },
  ]
  return base
})
// schoolKey / schoolRank / schoolMeta 已从 composable 导入
const schoolKey = _schoolKey
const schoolRank = _schoolRank
const schoolMeta = _recognitionSchoolMeta
function displayParamLabel(key: string) {
  return currentAlgorithm.value?.param_schema?.[key]?.label || key
}
function displayParamDesc(key: string) {
  return currentAlgorithm.value?.param_schema?.[key]?.description || key
}
function paramTypeFor(key: string) { return currentAlgorithm.value?.param_schema?.[key]?.type || (typeof currentState.value.paramsDraft[key] === 'number' ? 'number' : typeof currentState.value.paramsDraft[key]) }
function isNumericParam(key: string) { return ['integer', 'number'].includes(paramTypeFor(key)) }

function validateParam(key: string, event?: FocusEvent) {
  const schema = currentAlgorithm.value?.param_schema?.[key]
  if (!schema) return
  const v = Number(currentState.value.paramsDraft[key])
  if (!Number.isFinite(v)) return
  const prev = previousInputNumber(event)
  const restore = Number.isFinite(prev) ? prev : schema.default
  if (schema.min !== undefined && v < schema.min) {
    ElMessage.warning(`${displayParamLabel(key)} 不能小于 ${schema.min}，已恢复`)
    currentState.value.paramsDraft[key] = restore
  }
  if (schema.max !== undefined && v > schema.max) {
    ElMessage.warning(`${displayParamLabel(key)} 不能大于 ${schema.max}，已恢复`)
    currentState.value.paramsDraft[key] = restore
  }
}

// ── State management ────────────────────────────────────────────
function selectAlgorithm(id: string) {
  selectedAlgorithmId.value = id
  const algo = recognitionAlgorithms.value.find(a => a.algorithm_id === id)
  const state = getState(id)
  if (algo && !Object.keys(state.paramsDraft).length) {
    state.paramsDraft = JSON.parse(JSON.stringify(algo.params || {}))
  }
}

async function fetchAlgorithms() {
  const { data } = await client.get('/algorithms')
  algorithms.value = data.algorithms || []
  const def = recognitionAlgorithms.value.find(a => a.is_default) || recognitionAlgorithms.value[0]
  if (def) selectAlgorithm(def.algorithm_id)
}

async function saveDefaults() {
  if (!currentAlgorithm.value || !paramKeys.value.length) return
  const state = currentState.value
  const editable = Object.fromEntries(paramKeys.value.map(k => [k, state.paramsDraft[k]]))
  await client.put(`/algorithms/${currentAlgorithm.value.algorithm_id}/params`, { params: normalizeParams(editable) })
  ElMessage.success('识别算法默认参数已保存')
  await fetchAlgorithms()
}

async function setDefaultAlgorithm() {
  if (!currentAlgorithm.value) return
  await client.put(`/admin/algorithms/${currentAlgorithm.value.algorithm_id}/default`, { is_default: true })
  ElMessage.success('默认识别算法已更新')
  await fetchAlgorithms()
}

function handleFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0] || null
  const s = currentState.value
  s.selectedFile = file
  if (!file) { s.inputPulseCount = 0; return }
  file.text().then(t => {
    const rows = parseCsv(t)
    s.inputPulseCount = rows.length
  })
}
function handleModelFile(event: Event) { const file = (event.target as HTMLInputElement).files?.[0] || null; if (file) currentState.value.modelFile = file }

function toggleRun() { currentState.value.running ? stopRun() : startRun() }

async function startRun() {
  const algo = currentAlgorithm.value; const state = currentState.value
  if (!algo || !state.selectedFile) return
  state.running = true; state.progress = 0; state.runText = '提交中...'; state.runResponse = null
  state.elapsedSeconds = 0; state.runGeneration++
  const runGen = state.runGeneration
  state.elapsedTimer = setInterval(() => { state.elapsedSeconds++ }, 1000)
  try {
    const form = new FormData()
    form.append('algorithm_id', algo.algorithm_id)
    form.append('params', JSON.stringify(normalizeParams(state.paramsDraft)))
    form.append('async_mode', 'true')
    form.append('file', state.selectedFile)
    if (state.modelFile) form.append('model_file', state.modelFile)
    const { data } = await client.post('/lab/runs', form, { timeout: 60000 })
    state.currentRunId = data.run_id; state.runText = '运行中'
    await pollRun(data.run_id, state, runGen)
  } catch (error: any) {
    state.progress = 100; state.runText = error.response?.data?.detail || error.message || '运行失败'
    ElMessage.error(state.runText)
  } finally {
    state.running = false
    if (state.elapsedTimer) { clearInterval(state.elapsedTimer); state.elapsedTimer = undefined }
  }
}

async function stopRun() {
  const state = currentState.value
  if (!state.currentRunId) return
  // 立即更新 UI，不等后端响应
  state.running = false; state.progress = 100; state.runText = '已停止'; state.runGeneration++
  if (state.elapsedTimer) { clearInterval(state.elapsedTimer); state.elapsedTimer = undefined }
  // 异步发 cancel 请求（不阻塞 UI）
  client.post(`/lab/runs/${state.currentRunId}/cancel`, {}, { timeout: 60000 }).catch(() => {})
}

const POLL_HARD_TIMEOUT_SECONDS = 1900
const POLL_SOFT_WARN_SECONDS = 120

async function pollRun(runId: string, state: RunState, runGen: number) {
  const pollStartedAt = Date.now()
  let warned = false
  for (;;) {
    await new Promise(resolve => setTimeout(resolve, 800))
    if (state.runGeneration !== runGen) return  // 已被停止/覆盖，退出轮询
    const { data } = await client.get(`/lab/runs/${runId}`, { timeout: 60000 })
    state.runResponse = markRaw(data)
    const status = String(data.status || '').toLowerCase()
    if (status === 'running' || status === 'queued') {
      const elapsed = (Date.now() - pollStartedAt) / 1000
      if (!warned && elapsed > POLL_SOFT_WARN_SECONDS) {
        warned = true
        state.runText = `运行中（已 ${state.elapsedSeconds}s，耗时较长，可点击"停止"后重试）`
      }
      if (elapsed > POLL_HARD_TIMEOUT_SECONDS) {
        client.post(`/lab/runs/${runId}/cancel`, {}, { timeout: 60000 }).catch(() => {})
        throw new Error(`识别运行超时（>${POLL_HARD_TIMEOUT_SECONDS}s），已自动取消。`)
      }
      continue
    }
    if (status === 'success') { state.runText = '识别完成'; state.progress = 100; ElMessage.success('识别完成'); return }
    if (status === 'failed') throw new Error(data.error || '识别失败')
    if (status === 'cancelled') { state.runText = '已停止'; state.progress = 100; return }
  }
}

// ── Utility ─────────────────────────────────────────────────────
function firstMetric(m: Record<string, any>, keys: string[]) { for (const k of keys) if (Object.prototype.hasOwnProperty.call(m, k)) return m[k]; return undefined }
function recognitionAccuracyMetric(m: Record<string, any>) {
  // 识别准确率只展示平台统一口径 recognition_accuracy，避免旧成电1把
  // 分选/分类准确率写入 recognition_rate 后被前端误当作识别准确率。
  if (Object.prototype.hasOwnProperty.call(m, 'recognition_accuracy')) return m.recognition_accuracy
  const correct = Number(m.correct_pulses)
  const total = Number(m.total_pulses)
  if (m.has_truth === true && Number.isFinite(correct) && Number.isFinite(total) && total > 0) {
    return correct / total
  }
  return undefined
}
function formatCell(value: any, kind?: string) { if (value === null || value === undefined || value === '') return '--'; if (kind === 'percent' || kind === 'confidence') { const n = Number(value); return Number.isFinite(n) ? `${(n * 100).toFixed(1)}%` : String(value) } return String(value) }
function radarModelText(row: Row) { return row.display_name || row.canonical_name || row.radar_type || '--' }
function mappingStatusText(status: unknown) {
  return ({
    mapped_by_id: 'RadarID 已验证',
    mapped_by_name: '名称已验证',
    unknown_label: '未知型号',
    disabled_model: '型号已停用',
    invalid_mapping: '映射冲突',
  } as Record<string, string>)[String(status || '')] || '未记录映射'
}
function mappingStatusType(status: unknown): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'mapped_by_id' || status === 'mapped_by_name') return 'success'
  if (status === 'invalid_mapping') return 'danger'
  if (status === 'unknown_label' || status === 'disabled_model') return 'warning'
  return 'info'
}
function formatLibraryVersion(value: unknown) { return value === null || value === undefined || value === '' ? '历史结果未记录版本' : `v${value}` }
// normalizeParams / parseCsv / splitCsvLine / csvEscape 已从 composable 导入
function downloadResult() { const rid = currentState.value.currentRunId; if (rid) window.open('/api/lab/runs/' + rid + '/download', '_blank') }

onMounted(() => { void fetchAlgorithms() })
onBeforeUnmount(() => { for (const s of Object.values(runStates)) { if (s.elapsedTimer) clearInterval(s.elapsedTimer) } })
</script>

<style scoped>
.recognition-page-native { --verify-control-height:36px; display:flex; flex-direction:column; gap:12px; min-width:0; min-height:100%; box-sizing:border-box; }
.recognition-algorithm-switch { width:100%; min-width:0; }
.recognition-main { width:100%; min-width:0; display:flex; flex-direction:column; gap:12px; }
.recognition-grid { display:grid; grid-template-columns:minmax(0, 1fr); grid-template-areas:'config'; gap:12px; }
.recognition-config-cell { grid-area:config; min-width:0; min-height:0; }
.recognition-config-card { height:100%; background:#fff; border:1px solid #E2E8F0; border-radius:12px; padding:16px; box-sizing:border-box; }
.recognition-config-header { display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:12px; flex-shrink:0; }
.recognition-config-header h3 { margin:0; font-size:16px; color:#0F172A; }
.file-input:focus-visible, .btn:focus-visible, .param-info-icon:focus-visible { outline:3px solid rgba(37,99,235,.28); outline-offset:2px; }
.algo-actions { display:flex; gap:8px; flex-wrap:wrap; margin-top:8px; }
.btn { min-height:var(--verify-control-height); border:0; border-radius:7px; padding:8px 12px; cursor:pointer; font-weight:600; font-size:13px; }
.btn:disabled { opacity:.55; cursor:not-allowed; }
.btn-primary { background:#2563EB; color:#fff; }
.btn-danger { background:#DC2626; color:#fff; }
.btn-secondary { background:#F1F5F9; color:#334155; }
.btn-warning { background:#F59E0B; color:#fff; }
.btn-warning:disabled { opacity:.55; cursor:not-allowed; }
.native-progress-card { margin-top:10px; padding:10px; border-radius:8px; background:#F8FAFC; border:1px solid #E2E8F0; }
.run-progress-head { display:flex; justify-content:space-between; gap:12px; color:#64748B; font-size:12px; margin-bottom:6px; }
.config-section { margin-bottom:12px; }
.config-section h4 { margin:0 0 8px; font-size:14px; color:#0F172A; }
.file-input-row { display:flex; gap:8px; align-items:center; }
.file-input { min-width:0; min-height:36px; border:1px solid #CBD5E1; border-radius:7px; padding:0 10px; background:#F8FAFC; display:flex; align-items:center; justify-content:space-between; gap:12px; cursor:pointer; color:#334155; font-size:13px; text-align:left; }
.file-name { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.file-action { flex-shrink:0; color:#1D4ED8; font-weight:600; }
.sorting-data-info { margin-top:6px; color:#64748B; font-size:12px; }
.info-strip { display:flex; gap:16px; flex-wrap:wrap; }
.param-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(170px, 1fr)); gap:12px; }
.config-item label { min-height:20px; display:flex; align-items:center; justify-content:space-between; gap:6px; color:#475569; font-size:12px; margin-bottom:5px; line-height:1.35; }
.param-info-icon { width:20px; height:20px; border-radius:50%; display:inline-flex; align-items:center; justify-content:center; background:#E2E8F0; color:#475569; font-size:12px; flex-shrink:0; cursor:help; }
.config-item input { width:100%; min-height:var(--verify-control-height); border:1px solid #CBD5E1; border-radius:7px; padding:0 10px; box-sizing:border-box; font-size:13px; }
.results-panel { background:#fff; border:1px solid #E2E8F0; border-radius:12px; padding:16px; }
.results-header { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:12px; flex-wrap:wrap; }
.results-header h4 { margin:0; font-size:14px; color:#0F172A; }
.results-title { display:flex; align-items:center; gap:8px; min-width:0; }
.library-version-badge { display:inline-flex; align-items:center; min-height:24px; padding:0 9px; border-radius:999px; background:#EFF6FF; border:1px solid #BFDBFE; color:#1D4ED8; font-size:12px; font-weight:600; }
.results-stats { display:flex; gap:16px; flex-wrap:wrap; color:#64748B; font-size:12px; }
.verification-metric .value[data-metric-state='value'] { color:#0F172A; }
.verification-metric .value[data-metric-state='missing'], .verification-metric .value[data-metric-state='unavailable'] { color:#64748B; }
.verification-metric .value[data-metric-state='invalid'] { color:#B91C1C; }
.value.green { color:#16A34A; font-weight:600; }
.table-wrap { min-width:0; }
@media (max-width:800px) {
  .param-grid { grid-template-columns:1fr; }
  .recognition-config-header { align-items:flex-start; flex-direction:column; }
}
</style>
