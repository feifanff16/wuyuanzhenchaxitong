<template>
  <div class="sort-page-native">
    <section class="sorting-algorithm-switch" aria-label="分选算法选择">
      <AlgorithmSwitchPanel
        :items="sortingSwitchItems"
        :model-value="selectedAlgorithmId"
        @update:model-value="selectAlgorithm"
      />
    </section>

    <main class="sort-main main-area">
      <div class="sorting-grid">
        <section class="sorting-cell config-cell">
          <div class="panel">
            <div class="panel-header"><h3>输入数据</h3></div>
            <div class="config-section">
              <div class="file-input-row">
                <button class="file-input" type="button" style="flex:1" @click="fileInputRef?.click()">
                  <span class="file-name" :title="currentState.selectedFile?.name">{{ currentState.selectedFile ? currentState.selectedFile.name : '请选择 CSV 文件' }}</span>
                  <span class="file-action">选择</span>
                </button>
                <input ref="fileInputRef" type="file" accept=".csv" style="display:none" @change="handleFile" />
              </div>
              <div class="sorting-data-info">
                <span>脉冲数量: <strong>{{ currentState.inputPulseCount || '--' }}</strong></span>
              </div>
            </div>

            <div class="config-section">
              <h4>算法参数配置</h4>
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
                    step="any"
                    @focus="rememberInputValue"
                    @blur="validateParam(key, $event)"
                  />
                </div>
              </div>
              <el-empty v-else-if="!Object.keys(currentAlgorithm?.param_schema || {}).length" description="该算法未定义运行参数" :image-size="70" />
              <el-empty v-else description="暂无经负责人确认可编辑的参数" :image-size="70" />
            </div>

            <div class="sorting-actions">
              <button class="btn btn-primary" :disabled="!canRun" @click="startRun">
                <span>{{ currentState.running ? '运行中...' : '开始分选' }}</span>
              </button>
              <button v-if="currentState.running" class="btn btn-danger" @click="stopRun">
                <span>停止分选</span>
              </button>
              <button class="btn btn-secondary" :disabled="!currentAlgorithm || !paramKeys.length" @click="saveDefaults">
                <span>保存默认参数</span>
              </button>
              <button class="btn btn-secondary" :disabled="!currentState.currentRunId" @click="downloadResult">
                <span>下载完整结果</span>
              </button>
              <button class="btn btn-warning" :disabled="!currentAlgorithm || currentAlgorithm.is_default" @click="setDefaultAlgorithm">
                <span>设为默认算法</span>
              </button>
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

        <section class="sorting-cell pre-chart-cell">
          <div class="panel">
            <div class="panel-header">
              <h3>分选前数据可视化</h3>
              <div class="scatter-axis-selectors"><span>{{ preScatter.length }} 点预览</span></div>
            </div>
            <v-chart
              v-show="chartsVisible"
            :key="'pre_' + renderGeneration + '_' + selectedAlgorithmId"
              class="scatter-chart"
              :option="sortingChartOption('sorting_before')"
              :autoresize="true"
              data-chart-key="sorting_before"
              :update-options="{ notMerge: false }"
              @init="(instance: any) => onSortingChartInit('sorting_before', instance)"
            />
          </div>
        </section>

        <section class="sorting-cell result-cell">
          <div class="panel">
            <div class="panel-header">
              <h3>分选结果</h3>
              <div v-if="currentState.runResponse?.metrics?.metrics_status === 'partial'" class="metrics-warning">分选完成，部分评价指标生成失败</div>
              <div class="panel-actions">
                <div class="results-stats-inline">
                  <span v-for="stat in sortingStats" :key="stat.label" class="verification-metric">
                    <span class="label">{{ stat.label }}:</span>
                    <strong class="value" :data-metric-state="stat.state">{{ stat.text }}</strong>
                  </span>
                </div>
              </div>
            </div>
            <div class="results-table table-wrap">
              <el-table :key="'cluster_' + renderGeneration + '_' + selectedAlgorithmId" :data="clusterRows" height="320" stripe empty-text="暂无分选结果">
                <el-table-column prop="ID" label="簇ID" width="100" />
                <el-table-column prop="count" label="脉冲数" width="120" />
                <el-table-column prop="RF" label="RF均值 (MHz)" min-width="140" />
                <el-table-column prop="PW" label="PW均值 (μs)" min-width="140" />
                <el-table-column prop="DOA" label="DOA均值 (°)" min-width="140" />
              </el-table>
            </div>
          </div>
        </section>

        <section class="sorting-cell post-chart-cell">
          <div class="panel">
            <div class="panel-header">
              <h3>分选后数据可视化</h3>
              <div class="scatter-axis-selectors"><span>{{ postScatter.length }} 点预览</span></div>
            </div>
            <v-chart
              v-show="chartsVisible"
              :key="'post_' + renderGeneration + '_' + selectedAlgorithmId"
              class="scatter-chart"
              :option="sortingChartOption('sorting_after')"
              :autoresize="true"
              data-chart-key="sorting_after"
              :update-options="{ notMerge: false }"
              @init="(instance: any) => onSortingChartInit('sorting_after', instance)"
            />
            <div class="scatter-legend native-legend">
              <span v-for="item in legendItems" :key="item.id" class="scatter-legend-item">
                <span class="scatter-legend-dot" :style="{ background: item.color }"></span>簇 {{ item.id }}
              </span>
            </div>
          </div>
        </section>
      </div>

      <section class="panel detail-panel">
        <div class="panel-header">
          <h3>分选明细 / 运行信息</h3>
          <el-radio-group v-model="resultTab" size="small">
            <el-radio-button label="rows">脉冲明细</el-radio-button>
            <el-radio-button label="meta">运行信息</el-radio-button>
          </el-radio-group>
        </div>
        <el-table v-if="resultTab === 'rows'" :key="'detail_' + renderGeneration + '_' + selectedAlgorithmId" :data="displayRows" height="260" stripe empty-text="暂无分选结果">
          <el-table-column v-for="col in resultColumns" :key="col" :prop="col" :label="col" min-width="120" show-overflow-tooltip />
        </el-table>
        <pre v-else class="meta-json">{{ prettyMeta }}</pre>
      </section>
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, markRaw, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { use } from 'echarts/core'
import { ScatterChart } from 'echarts/charts'
import { DataZoomComponent, GridComponent, LegendComponent, ToolboxComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { clear as clearDataZoomHistory } from 'echarts/lib/component/dataZoom/history.js'
import VChart from 'vue-echarts'
import client from '@/api/client'
import { formatPercent, verificationMetric, type VerificationMetricDisplay } from '@/utils/format'
import { useIndependentAxisZoom, type AxisName, type DataZoomSnapshot } from '@/composables/useIndependentAxisZoom'
import AlgorithmSwitchPanel, { type AlgorithmSwitchItem } from '@/components/verification/AlgorithmSwitchPanel.vue'
import { type ParameterSchema, type AlgorithmItem, type CsvRow } from '@/types'
import {
  parseCsv, splitCsvLine, csvEscape, normalizeParams,
  schoolKey as _schoolKey, schoolRank as _schoolRank, sortingSchoolMeta as _sortingSchoolMeta,
  SCHOOL_ORDER,
  toaMs, rfGHz, finiteColumn, num, previousInputNumber, rememberInputValue,
} from '@/composables/useSharedUtils'

use([ScatterChart, GridComponent, TooltipComponent, DataZoomComponent, ToolboxComponent, LegendComponent, CanvasRenderer])

type Row = CsvRow
type SortingChartKey = 'sorting_before' | 'sorting_after'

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
  inputPulseCount: number
  inputScatter: [number, number][]
  paramsDraft: Record<string, any>
  axisZoom: ReturnType<typeof useIndependentAxisZoom>
}

const SORTING_CHART_KEYS: SortingChartKey[] = ['sorting_before', 'sorting_after']
const sortingChartInstances = new Map<string, any>()
const sortingChartDataZoomHandlers = new Map<string, () => void>()
function algoChartKey(algoId: string, key: SortingChartKey): string { return `${algoId}_${key}` }

const fileInputRef = ref<HTMLInputElement | null>(null)
const algorithms = ref<AlgorithmItem[]>([])
const selectedAlgorithmId = ref('')
const resultTab = ref<'rows' | 'meta'>('rows')
const renderGeneration = ref(0)
const chartsVisible = ref(true)
const runStates = reactive<Record<string, RunState>>({})

const sortingAlgorithms = computed(() => algorithms.value.filter(a => a.algorithm_type === 'sorting' && a.enabled !== false))
const SCHOOL_ORDER_LOCAL = SCHOOL_ORDER
const displaySortingAlgorithms = computed(() => [...sortingAlgorithms.value].sort((a, b) => schoolRank(a) - schoolRank(b)))
const sortingSwitchItems = computed<AlgorithmSwitchItem[]>(() =>
  displaySortingAlgorithms.value.map(a => ({
    id: a.algorithm_id,
    school: schoolMeta(a).name,
    name: schoolMeta(a).desc,
  })),
)
const currentAlgorithm = computed(() => sortingAlgorithms.value.find(a => a.algorithm_id === selectedAlgorithmId.value) || null)

function getState(algoId: string): RunState {
  if (!runStates[algoId]) {
    runStates[algoId] = {
      running: false, progress: 0, runText: '等待运行', elapsedSeconds: 0,
      elapsedTimer: undefined, runGeneration: 0, runResponse: null, currentRunId: '',
      selectedFile: null, inputPulseCount: 0, inputScatter: [], paramsDraft: {},
      axisZoom: useIndependentAxisZoom(),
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
const displayRows = computed<Row[]>(() => resultRows.value.slice(0, 1000))
const clusterRows = computed<Row[]>(() => currentState.value.runResponse?.clusters || buildClusters(resultRows.value))
const resultColumns = computed(() => Object.keys(resultRows.value[0] || {}))
const sortingStats = computed(() => {
  const metrics = currentState.value.runResponse?.metrics || {}
  const missingTruth = metrics.has_truth === false
  return [
    metricStat('簇数', verificationMetric(firstMetric(metrics, ['pred_cluster_count', 'cluster_count', 'clusters_found']))),
    metricStat('正确/总脉冲', pulsePair(metrics, missingTruth)),
    metricStat('准确率', verificationMetric(firstMetric(metrics, ['sorting_rate', 'accuracy']), v => formatPercent(v), missingTruth)),
    metricStat('脉冲利用率', verificationMetric(metrics.utilization, v => formatPercent(v))),
  ]
})
const prettyMeta = computed(() => resultTab.value === 'meta' ? JSON.stringify(currentState.value.runResponse || { message: '暂无运行信息' }, null, 2) : '')
const preScatter = computed(() => currentState.value.inputScatter)
const postScatter = computed<[number,number][]>(() => {
  const s = currentState.value.runResponse?.scatter?.points
  if (s?.length) return s
  return makeScatter(resultRows.value)
})
const legendItems = computed(() => clusterRows.value.slice(0, 24).map(row => ({ id: row.ID, color: colorFor(String(row.ID)) })))

// ── Algorithm metadata ──────────────────────────────────────────
function schoolKey(algo: AlgorithmItem | null) { return _schoolKey(algo) }
function schoolRank(algo: AlgorithmItem) { return _schoolRank(algo) }
function schoolMeta(algo: AlgorithmItem) { return _sortingSchoolMeta(algo) }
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
  renderGeneration.value++
  const algo = sortingAlgorithms.value.find(a => a.algorithm_id === id)
  const state = getState(id)
  if (algo && !Object.keys(state.paramsDraft).length) {
    state.paramsDraft = JSON.parse(JSON.stringify(algo.params || {}))
  }
  // 清理其他算法的死实例引用（v-chart 已通过 :key 销毁它们）
  for (const storedKey of Array.from(sortingChartInstances.keys())) {
    if (!storedKey.startsWith(id + '_')) {
      const h = sortingChartDataZoomHandlers.get(storedKey)
      const inst = sortingChartInstances.get(storedKey)
      if (h && inst) inst.off?.('datazoom', h)
      sortingChartDataZoomHandlers.delete(storedKey)
      sortingChartInstances.delete(storedKey)
    }
  }
}

async function fetchAlgorithms() {
  const { data } = await client.get('/algorithms')
  algorithms.value = data.algorithms || []
  const def = sortingAlgorithms.value.find(a => a.is_default) || sortingAlgorithms.value[0]
  if (def) selectAlgorithm(def.algorithm_id)
}

async function saveDefaults() {
  if (!currentAlgorithm.value || !paramKeys.value.length) return
  const state = currentState.value
  const editable = Object.fromEntries(paramKeys.value.map(k => [k, state.paramsDraft[k]]))
  await client.put(`/algorithms/${currentAlgorithm.value.algorithm_id}/params`, { params: normalizeParams(editable) })
  ElMessage.success('分选算法默认参数已保存')
  await fetchAlgorithms()
}

async function setDefaultAlgorithm() {
  if (!currentAlgorithm.value) return
  await client.put(`/admin/algorithms/${currentAlgorithm.value.algorithm_id}/default`, { is_default: true })
  ElMessage.success('默认分选算法已更新')
  await fetchAlgorithms()
}

async function handleFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0] || null
  const state = currentState.value
  state.selectedFile = file
  if (!file) { state.inputPulseCount = 0; state.inputScatter = []; return }
  // 流式解析 + 均匀采样：只保留脉冲总数和 ≤1000 个散点，避免 50 万行全量进响应式状态
  const MAX_SCATTER = 1000
  const rows = parseCsv(await file.text())
  state.inputPulseCount = rows.length
  state.inputScatter = sampleScatter(rows, MAX_SCATTER)
}

function sampleScatter(rows: Row[], maxPoints: number): [number, number][] {
  if (!rows.length) return []
  // 均匀采样：每隔 step 行取一个，保证时间轴覆盖完整
  const step = Math.max(1, Math.ceil(rows.length / maxPoints))
  const points: [number, number][] = []
  for (let i = 0; i < rows.length && points.length < maxPoints; i += step) {
    const toa = toaMs(rows[i]), rf = rfGHz(rows[i])
    if (Number.isFinite(toa) && Number.isFinite(rf)) points.push([toa, rf])
  }
  return points
}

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

// 客户端轮询超时：略长于后端 LAB_ALGORITHM_TIMEOUT_SECONDS（默认 1800s），
// 防止后端 watchdog 失效或网络中断时前端无限转圈。
// 软提示阈值：超过此时间后 UI 文案变为"运行时间较长，建议取消重试"。
const POLL_HARD_TIMEOUT_SECONDS = 1900
const POLL_SOFT_WARN_SECONDS = 120

async function pollRun(runId: string, state: RunState, runGen: number) {
  const pollStartedAt = Date.now()
  let warned = false
  for (;;) {
    await new Promise(resolve => setTimeout(resolve, 800))
    if (state.runGeneration !== runGen) return  // 该算法的 run 已被覆盖（停止/重跑），退出轮询
    const { data } = await client.get(`/lab/runs/${runId}`, { timeout: 60000 })
    state.runResponse = markRaw(data)
    // 进度信息：算法适配器写 progress.json，后端合并到响应中
    const progress = data.progress
    if (progress?.phase) {
      const phaseLabels: Record<string, string> = {
        preparing: '正在准备数据', compiling: '正在编译计算模块',
        clustering: `正在分选：${progress.processed_frames ?? '?'}/${progress.total_frames ?? '?'} 帧`,
        writing_result: '正在写入并校验结果', computing_metrics: '正在计算评价指标',
        completed: '分选完成',
      }
      state.runText = phaseLabels[progress.phase] || progress.phase
      if (progress.percent !== undefined && progress.percent > 0) {
        state.progress = Math.round(progress.percent)
      }
    }
    const status = String(data.status || '').toLowerCase()
    if (status === 'running' || status === 'queued') {
      const elapsed = (Date.now() - pollStartedAt) / 1000
      if (!warned && elapsed > POLL_SOFT_WARN_SECONDS) {
        warned = true
        state.runText = `运行中（已 ${state.elapsedSeconds}s，耗时较长，可点击"停止分选"后重试）`
      }
      if (elapsed > POLL_HARD_TIMEOUT_SECONDS) {
        // 硬超时：停止轮询并主动取消后端 run，避免空跑
        client.post(`/lab/runs/${runId}/cancel`, {}, { timeout: 60000 }).catch(() => {})
        throw new Error(`分选运行超时（>${POLL_HARD_TIMEOUT_SECONDS}s），已自动取消。请检查输入数据规模或算法参数。`)
      }
      continue
    }
    if (status === 'success') { state.runText = '分选完成'; state.progress = 100; ElMessage.success('分选完成'); return }
    if (status === 'failed') throw new Error(data.error || '分选失败')
    if (status === 'cancelled') { state.runText = '已停止'; state.progress = 100; return }
  }
}

// ── Utility ──────────────────────────────────────────────────────
function firstMetric(m: Record<string, any>, keys: string[]) { for (const k of keys) if (Object.prototype.hasOwnProperty.call(m, k)) return m[k]; return undefined }
function metricStat(label: string, display: VerificationMetricDisplay) { return { label, ...display } }
function pulsePair(metrics: Record<string, any>, missingTruth: boolean): VerificationMetricDisplay {
  if (missingTruth) return { state: 'missing', text: '无真值，无法计算' }
  const c = verificationMetric(metrics.correct_pulses), t = verificationMetric(metrics.total_pulses)
  if (c.state !== 'value') return c; if (t.state !== 'value') return t
  return { state: 'value', text: `${c.text} / ${t.text}` }
}
// normalizeParams / parseCsv / splitCsvLine / csvEscape / num / finiteColumn / toaMs / rfGHz
// 已从 @/composables/useSharedUtils 导入，下方不再重复定义
// parseCsv / splitCsvLine 已从 composable 导入
function buildClusters(rows: Row[]) { const map = new Map<string, any>(); rows.forEach(r => { const id = String(r.emitter_cluster_id ?? r.ID ?? '0'); if (isNoiseLabel(id)) return; const item = map.get(id) || { ID: id, count: 0, RF: 0, PW: 0, DOA: 0 }; item.count++; const rf = num(r.rf_MHz ?? r.RF), pw = num(r.pw_us ?? r.PW), doa = num(r.doa_deg ?? r.DOA); if (Number.isFinite(rf)) item.RF += rf; if (Number.isFinite(pw)) item.PW += pw; if (Number.isFinite(doa)) item.DOA += doa; map.set(id, item) }); return Array.from(map.values()).map(i => ({ ...i, RF: safeAvg(i.RF, i.count), PW: safeAvg(i.PW, i.count), DOA: safeAvg(i.DOA, i.count) })) }
function downloadResult() { const rid = currentState.value.currentRunId; if (rid) window.open('/api/lab/runs/' + rid + '/download', '_blank') }
function makeScatter(rows: Row[]): [number, number][] { return rows.map(r => [toaMs(r), rfGHz(r)] as const).filter(([toa, rf]) => Number.isFinite(toa) && Number.isFinite(rf)).slice(0, 1000).map(([toa, rf]) => [toa, rf]) }
// toaMs / rfGHz / finiteColumn / num 已从 composable 导入
function isNoiseLabel(v: string) {
  const text = String(v ?? '').trim().toLowerCase()
  if (!text || ['0', 'ec_0', 'ec_000', 'noise'].includes(text)) return true
  const digits = text.match(/\d+/)?.[0]
  return digits !== undefined && Number(digits) === 0
}
// num / csvEscape 已从 composable 导入
function safeAvg(sum: number, count: number) { return count ? Number((sum / count).toFixed(3)) : 0 }
function colorFor(k: string) { const colors = ['#2563EB', '#16A34A', '#DC2626', '#9333EA', '#EA580C', '#0891B2']; let h = 0; for (const c of k) h = (h * 31 + c.charCodeAt(0)) >>> 0; return colors[h % colors.length] }
// csvEscape 已从 composable 导入

// ── ECharts ──────────────────────────────────────────────────────
function sortingDataZoomSnapshots(instance: any): DataZoomSnapshot[] { try { return (instance.getOption()?.dataZoom || []).map((item: any) => ({ id: item.id, startValue: item.startValue, endValue: item.endValue })) } catch { return [] } }
function getZoom() { return currentState.value.axisZoom }
function captureSortingChartRanges(key: SortingChartKey, instance: any): AxisName[] { return getZoom().captureRanges(key, sortingDataZoomSnapshots(instance)) }
function applySortingChartZoom(key: SortingChartKey) { const chart = sortingChartInstances.get(algoChartKey(selectedAlgorithmId.value, key)); if (!chart) return; chart.setOption({ dataZoom: getZoom().buildDataZoomOptions(key) }, { notMerge: false, lazyUpdate: true }) }
function onSortingChartInit(key: SortingChartKey, instance: any) {
  const fullKey = algoChartKey(selectedAlgorithmId.value, key)
  const prev = sortingChartInstances.get(fullKey), prevH = sortingChartDataZoomHandlers.get(fullKey)
  if (prev && prevH) prev.off?.('datazoom', prevH)
  sortingChartInstances.set(fullKey, instance); getZoom().getState(key)
  const h = () => { captureSortingChartRanges(key, instance) }
  sortingChartDataZoomHandlers.set(fullKey, h); instance.on?.('datazoom', h)
  applySortingChartZoom(key)
}
function clearSortingRectangleHistory(key: SortingChartKey) { const m = sortingChartInstances.get(algoChartKey(selectedAlgorithmId.value, key))?.getModel?.(); if (m) clearDataZoomHistory(m) }
function toggleSortingZoom(key: SortingChartKey, axis: AxisName) { const c = sortingChartInstances.get(algoChartKey(selectedAlgorithmId.value, key)); if (c) captureSortingChartRanges(key, c); clearSortingRectangleHistory(key); getZoom().toggleAxis(key, axis); applySortingChartZoom(key) }
function exitSortingRectangleZoom(key: SortingChartKey) { sortingChartInstances.get(algoChartKey(selectedAlgorithmId.value, key))?.dispatchAction?.({ type: 'takeGlobalCursor', key: 'dataZoomSelect', dataZoomSelectActive: false }) }
function onSortingChartKeydown(e: KeyboardEvent) { if (e.key !== 'Escape') return; SORTING_CHART_KEYS.forEach(k => exitSortingRectangleZoom(k)) }
function restoreSortingChart(key: SortingChartKey) { exitSortingRectangleZoom(key); clearSortingRectangleHistory(key); getZoom().clearChartRanges(key); applySortingChartZoom(key) }
function sortingZoomButton(key: SortingChartKey, axis: AxisName) {
  const active = getZoom().getState(key)[axis].enabled, color = active ? '#2563EB' : '#94A3B8'
  const d = axis === 'x' ? 'M4,12h16M14,6l6,6-6,6M10,18l-6-6,6-6' : 'M12,4v16M6,8l6-6,6,6M18,16l-6,6-6-6'
  return { show: true, title: `${active ? '关闭' : '开启'}${axis === 'x' ? '横轴' : '纵轴'}缩放`, icon: `image://data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="${d}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`)}`, onclick: () => toggleSortingZoom(key, axis) }
}
function sortingRestoreButton(key: SortingChartKey) { return { show: true, title: '还原当前图表', icon: 'path://M4 4v6h6M5.5 9A8 8 0 1 1 6 18', onclick: () => restoreSortingChart(key) } }
function sortingRectangleZoomFeature(key: SortingChartKey) { const s = getZoom().getState(key); return { show: true, title: { zoom: '矩形框选放大', back: '撤销上次框选' }, xAxisIndex: s.x.enabled ? 0 : false, yAxisIndex: s.y.enabled ? 0 : false, brushStyle: { borderWidth: 1, color: 'rgba(37, 99, 235, 0.12)', borderColor: '#2563EB' } } }
function sortingChartSeries(key: SortingChartKey) {
  if (key === 'sorting_before') return [{ name: '原始数据', type: 'scatter', data: preScatter.value, large: true, largeThreshold: 500, symbolSize: 3, itemStyle: { color: '#2563EB', opacity: 0.5 } }]
  // 后分选散点：优先用后端全时域均匀采样（scatter），按簇着色
  const scatter = currentState.value.runResponse?.scatter
  if (scatter?.points?.length && scatter?.cluster_ids?.length) {
    const grouped = new Map<string, [number, number][]>()
    for (let i = 0; i < scatter.points.length; i++) {
      const cid = scatter.cluster_ids[i] || '0'
      if (isNoiseLabel(cid)) continue
      if (!grouped.has(cid)) grouped.set(cid, [])
      grouped.get(cid)!.push(scatter.points[i])
    }
    if (grouped.size) return [...grouped.entries()].map(([id, pts]) => ({ name: '簇 ' + id, type: 'scatter', data: pts, large: true, largeThreshold: 500, symbolSize: 3, itemStyle: { color: colorFor(id), opacity: 0.6 } }))
  }
  // 兜底：用 resultRows 构建
  const g2 = new Map<string, Row[]>()
  for (const row of resultRows.value) {
    const id = String(row.emitter_cluster_id ?? row.ID ?? '')
    if (isNoiseLabel(id)) continue
    if (!g2.has(id)) g2.set(id, [])
    g2.get(id)!.push(row)
  }
  return [...g2.entries()].map(([id, rows]) => ({ name: '簇 ' + id, type: 'scatter', data: makeScatter(rows), large: true, largeThreshold: 500, symbolSize: 3, itemStyle: { color: colorFor(id), opacity: 0.6 } }))
}
function sortingChartOption(key: SortingChartKey) {
  return { grid: { top: 40, right: 54, bottom: 60, left: 64 }, tooltip: { trigger: 'item', formatter: (p: any) => `TOA (ms): ${chartValue(p.value?.[0])}<br/>RF (GHz): ${chartValue(p.value?.[1])}` }, toolbox: { top: 2, right: 0, itemSize: 16, feature: { dataZoom: sortingRectangleZoomFeature(key), myZoomX: sortingZoomButton(key, 'x'), myZoomY: sortingZoomButton(key, 'y'), myRestore: sortingRestoreButton(key) } }, dataZoom: getZoom().buildDataZoomOptions(key), xAxis: { type: 'value', name: 'TOA (ms)', nameLocation: 'center', nameGap: 30, nameTextStyle: { fontSize: 12, color: '#64748B' }, scale: true, splitLine: { show: false } }, yAxis: { type: 'value', name: 'RF (GHz)', nameLocation: 'end', nameGap: 20, nameTextStyle: { fontSize: 12, color: '#64748B' }, scale: true, splitLine: { show: true, lineStyle: { color: '#F0F0F0' } } }, series: sortingChartSeries(key) }
}
function chartValue(v: unknown) { const n = Number(v); return Number.isFinite(n) ? n.toLocaleString(undefined, { maximumFractionDigits: 6 }) : '--' }

onMounted(() => { document.addEventListener('keydown', onSortingChartKeydown); void fetchAlgorithms() })
onDeactivated(() => { document.removeEventListener('keydown', onSortingChartKeydown); chartsVisible.value = false })
onActivated(() => { document.addEventListener('keydown', onSortingChartKeydown); nextTick(() => { chartsVisible.value = true }) })
onBeforeUnmount(() => { document.removeEventListener('keydown', onSortingChartKeydown); for (const [storedKey, i] of sortingChartInstances) { const h = sortingChartDataZoomHandlers.get(storedKey); if (h) i?.off?.('datazoom', h) } sortingChartDataZoomHandlers.clear(); sortingChartInstances.clear(); for (const s of Object.values(runStates)) { if (s.elapsedTimer) clearInterval(s.elapsedTimer) } })
</script>

<style scoped>
.sort-page-native { --verify-control-height:36px; display:flex; flex-direction:column; gap:12px; min-width:0; min-height:100%; box-sizing:border-box; }
.sorting-algorithm-switch { width:100%; min-width:0; }
.sort-main { width:100%; min-width:0; display:flex; flex-direction:column; gap:12px; }
.file-input:focus-visible, .btn:focus-visible, .param-info-icon:focus-visible { outline:3px solid rgba(37,99,235,.28); outline-offset:2px; }
.sorting-grid { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); grid-template-areas:'config config' 'pre post' 'result result'; gap:12px; }
.sorting-cell { min-width:0; min-height:0; }
.config-cell { grid-area:config; }
.pre-chart-cell { grid-area:pre; }
.post-chart-cell { grid-area:post; }
.result-cell { grid-area:result; }
.panel { height:100%; background:#fff; border:1px solid #E2E8F0; border-radius:12px; padding:16px; box-sizing:border-box; }
.panel-header { display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:12px; flex-shrink:0; }
.panel-header h3 { margin:0; font-size:16px; color:#0F172A; }
.metrics-warning { background:#FEF3C7; color:#92400E; border:1px solid #FCD34D; border-radius:6px; padding:6px 10px; font-size:12px; margin-bottom:8px; }
.config-section { margin-bottom:12px; }
.file-input-row { display:flex; gap:8px; align-items:center; }
.file-input { min-width:0; min-height:36px; border:1px solid #CBD5E1; border-radius:7px; padding:0 10px; background:#F8FAFC; display:flex; align-items:center; justify-content:space-between; gap:12px; cursor:pointer; color:#334155; font-size:13px; text-align:left; }
.file-name { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.file-action { flex-shrink:0; color:#1D4ED8; font-weight:600; }
.sorting-data-info { margin-top:6px; color:#64748B; font-size:12px; }
.config-section h4 { margin:0 0 8px; font-size:14px; color:#0F172A; }
.param-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(170px, 1fr)); gap:12px; }
.config-item label { min-height:20px; display:flex; align-items:center; justify-content:space-between; gap:6px; color:#475569; font-size:12px; margin-bottom:5px; line-height:1.35; }
.param-info-icon { width:20px; height:20px; border-radius:50%; display:inline-flex; align-items:center; justify-content:center; background:#E2E8F0; color:#475569; font-size:12px; flex-shrink:0; cursor:help; }
.config-item input { width:100%; min-height:var(--verify-control-height); border:1px solid #CBD5E1; border-radius:7px; padding:0 10px; box-sizing:border-box; font-size:13px; }
.sorting-actions { display:flex; gap:8px; flex-wrap:wrap; margin-top:8px; }
.btn { min-height:var(--verify-control-height); border:0; border-radius:7px; padding:8px 12px; cursor:pointer; font-weight:600; font-size:13px; }
.btn:disabled { opacity:.55; cursor:not-allowed; }
.btn-primary { background:#2563EB; color:#fff; }
.btn-danger { background:#DC2626; color:#fff; }
.btn-secondary { background:#F1F5F9; color:#334155; }
.btn-warning { background:#F59E0B; color:#fff; }
.btn-warning:disabled { opacity:.55; cursor:not-allowed; }
.native-progress-card { margin-top:10px; padding:10px; border-radius:8px; background:#F8FAFC; border:1px solid #E2E8F0; }
.run-progress-head { display:flex; justify-content:space-between; gap:12px; color:#64748B; font-size:12px; margin-bottom:6px; }
.default-action-row { margin-top:8px; }
.scatter-axis-selectors { color:#64748B; font-size:12px; }
.scatter-chart { width:100%; height:240px; min-height:240px; border-radius:8px; overflow:hidden; background:#F8FAFC; }
.results-stats-inline { display:flex; flex-wrap:wrap; gap:12px; color:#64748B; font-size:12px; }
.verification-metric .value[data-metric-state='value'] { color:#0F172A; }
.verification-metric .value[data-metric-state='missing'], .verification-metric .value[data-metric-state='unavailable'] { color:#64748B; }
.verification-metric .value[data-metric-state='invalid'] { color:#B91C1C; }
.table-wrap { min-width:0; }
.scatter-legend { max-height:84px; overflow-y:auto; display:flex; flex-wrap:wrap; gap:6px 10px; margin-top:8px; padding-right:4px; color:#64748B; font-size:12px; }
.scatter-legend-item { display:inline-flex; align-items:center; gap:2px; }
.scatter-legend-dot { width:7px; height:7px; border-radius:50%; display:inline-block; }
.detail-panel { flex-shrink:0; height:auto; }
.meta-json { margin:0; padding:12px; background:#0F172A; color:#D1E7FF; border-radius:8px; max-height:240px; overflow:auto; font-size:12px; }
@media (max-width:800px) {
  .sorting-grid { grid-template-columns:1fr; grid-template-areas:'config' 'pre' 'post' 'result'; }
  .param-grid { grid-template-columns:1fr; }
  .panel-header { align-items:flex-start; flex-direction:column; }
}
</style>
