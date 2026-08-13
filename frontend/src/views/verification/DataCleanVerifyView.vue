<template>
  <div class="clean-page-native content-with-sidebar">
    <aside class="clean-sidebar sidebar">
      <h4>数据上传</h4>
      <input ref="fileInputRef" type="file" accept=".csv" multiple style="display:none" @change="handleFiles" />
      <button class="clean-upload-area" type="button" aria-label="选择或拖拽 CSV 数据文件" @click="fileInputRef?.click()" @dragover.prevent="dragOver = true" @dragleave="dragOver = false" @drop.prevent="handleDrop" :class="{ dragover: dragOver }">
        <span class="upload-icon" aria-hidden="true">CSV</span>
        <span>点击或拖拽CSV文件到此处</span>
        <small>支持同时上传多个文件</small>
      </button>
      <div class="clean-upload-summary">{{ uploadSummary }}</div>

      <div class="sidebar-divider"></div>

      <h4>阈值参数</h4>
      <div class="config-section clean-param-section">
        <div class="config-item">
          <label class="label-with-info"><span>清洗算法</span></label>
          <div class="clean-algo-name">{{ currentAlgorithm?.algorithm_name || 'PDW结构间隙离群点清洗' }}</div>
        </div>
        <div class="config-item">
          <label class="label-with-info"><span>结构连续性阈值（秒）</span><span class="param-info-icon" tabindex="0" role="img" aria-label="结构连续性阈值帮助" title="相邻脉冲允许的最大时间间隔">?</span></label>
          <div class="threshold-slider-row">
            <input type="number" v-model.number="structureGapThreshold" step="any" @focus="rememberInputValue" @blur="validateCleanParam('structureGapThreshold', structureGapThreshold, 0, 0.01, $event)" />
            <span class="threshold-value">{{ thresholdText }}</span>
          </div>
        </div>
        <div class="config-item">
          <label class="label-with-info"><span>离群点 Z 阈值</span></label>
          <input type="number" v-model.number="outlierCutoff" step="any" @focus="rememberInputValue" @blur="validateCleanParam('outlier_z_cutoff', outlierCutoff, 1, 100, $event)" />
        </div>
      </div>

      <div class="sidebar-actions">
        <button id="cleanRunBtn" class="btn btn-primary btn-block" :disabled="!canRun && !running" @click="running ? stopRun() : startRun()">
          <span>{{ running ? '停止清洗' : '开始清洗' }}</span>
        </button>
        <button class="btn btn-secondary btn-block" :disabled="!currentAlgorithm || !cleanEditableKeys.length" @click="saveDefaults">
          <span>保存算法默认参数</span>
        </button>
      </div>

      <div class="sidebar-divider"></div>

      <h4>清洗结果输出</h4>
      <div class="clean-output-section">
        <p v-if="!runResponse" class="clean-output-empty">运行清洗后将在此显示结果文件</p>
        <template v-else>
          <div class="clean-output-item">
            <div class="clean-output-icon success">✓</div>
            <div class="clean-output-info"><span class="clean-output-name">清洗后数据</span><span class="clean-output-meta">{{ metricCleanRows ?? '--' }} 条脉冲</span></div>
            <button class="btn-icon" type="button" aria-label="下载清洗后数据" title="下载清洗后数据" :disabled="!runId" @click="downloadCleanResult('result')">下载</button>
          </div>
          <div class="clean-output-item">
            <div class="clean-output-icon danger">×</div>
            <div class="clean-output-info"><span class="clean-output-name">噪声数据</span><span class="clean-output-meta">{{ metricNoiseRows ?? '--' }} 条脉冲</span></div>
            <button class="btn-icon" type="button" aria-label="下载噪声数据" title="下载噪声数据" :disabled="!runId" @click="downloadCleanResult('noise')">下载</button>
          </div>
        </template>
      </div>
    </aside>

    <main class="clean-main main-area">
      <div class="clean-chart-grid">
        <section class="panel clean-viz-panel clean-chart-card">
          <div class="panel-header">
            <div class="panel-title-block"><h3>清洗前数据可视化</h3></div>
          </div>
          <v-chart
            v-show="chartsVisible"
            :key="'pre_' + selectedAlgorithmId"
            class="clean-chart-body"
            :option="cleanChartOption('clean_before')"
            :autoresize="true"
            data-chart-key="clean_before"
            :update-options="{ notMerge: false }"
            @init="(instance: any) => onCleanChartInit('clean_before', instance)"
          />
          <div class="clean-data-stats"><span>脉冲数: <strong>{{ totalInputRows }}</strong></span></div>
        </section>

        <section class="panel clean-viz-panel clean-chart-card">
          <div class="panel-header">
            <div class="panel-title-block"><h3>清洗后数据可视化</h3></div>
            <div class="panel-actions">
              <div class="clean-viz-data-toggle">
                <button type="button" class="chart-tab" :class="{ active: chartDataTab === 'clean' }" @click="chartDataTab = 'clean'">清洗后数据</button>
                <button type="button" class="chart-tab" :class="{ active: chartDataTab === 'noise' }" @click="chartDataTab = 'noise'">噪声数据</button>
              </div>
            </div>
          </div>
          <v-chart
            v-show="chartsVisible"
            :key="'post_' + selectedAlgorithmId"
            class="clean-chart-body"
            :option="cleanChartOption('clean_after')"
            :autoresize="true"
            data-chart-key="clean_after"
            :update-options="{ notMerge: false }"
            @init="(instance: any) => onCleanChartInit('clean_after', instance)"
          />
          <div class="clean-data-stats">
            <span>清洗后脉冲数: <strong>{{ metricCleanRows ?? '--' }}</strong></span>
            <span>噪声脉冲数: <strong>{{ metricNoiseRows ?? '--' }}</strong></span>
            <span>噪声清洗率: <strong>{{ cleanRate }}</strong></span>
            <span>真实数据保留率: <strong>{{ keepRate }}</strong></span>
          </div>
        </section>
      </div>

      <section class="panel result-panel clean-results-card">
        <div class="panel-header">
          <h3>结果表格</h3>
          <div class="clean-result-tabs" role="tablist" aria-label="清洗结果视图">
            <button type="button" role="tab" class="result-tab" :class="{ active: resultTab === 'clean' }" :aria-selected="resultTab === 'clean'" @click="resultTab = 'clean'">清洗后</button>
            <button type="button" role="tab" class="result-tab" :class="{ active: resultTab === 'noise' }" :aria-selected="resultTab === 'noise'" @click="resultTab = 'noise'">噪声</button>
            <button type="button" role="tab" class="result-tab" :class="{ active: resultTab === 'meta' }" :aria-selected="resultTab === 'meta'" @click="resultTab = 'meta'">运行信息</button>
          </div>
        </div>
        <el-progress :percentage="progress" :status="progressStatus" />
        <div class="run-text">{{ runText }}</div>
        <el-table v-if="resultTab !== 'meta'" class="clean-results-table" :data="resultTableRows" height="100%" stripe empty-text="暂无数据">
          <el-table-column v-for="col in columns" :key="col" :prop="col" :label="col" min-width="120" show-overflow-tooltip />
        </el-table>
        <pre v-else class="meta-json">{{ prettyMeta }}</pre>
      </section>
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, markRaw, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { use } from 'echarts/core'
import { ScatterChart } from 'echarts/charts'
import { DataZoomComponent, GridComponent, ToolboxComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { clear as clearDataZoomHistory } from 'echarts/lib/component/dataZoom/history.js'
import VChart from 'vue-echarts'
import client from '@/api/client'
import { useIndependentAxisZoom, type AxisName, type DataZoomSnapshot } from '@/composables/useIndependentAxisZoom'

import { type AlgorithmItem, type CsvRow } from '@/types'
import { splitCsvLine, csvEscape, previousInputNumber, rememberInputValue } from '@/composables/useSharedUtils'

use([ScatterChart, GridComponent, TooltipComponent, DataZoomComponent, ToolboxComponent, CanvasRenderer])

type Row = CsvRow
type CleanChartKey = 'clean_before' | 'clean_after'

const CLEAN_CHART_KEYS: CleanChartKey[] = ['clean_before', 'clean_after']
const cleanAxisZoom = useIndependentAxisZoom()
const cleanChartInstances = new Map<string, any>()
const cleanChartDataZoomHandlers = new Map<string, () => void>()
function cleanAlgoChartKey(algoId: string, key: CleanChartKey): string { return `${algoId}_${key}` }

const fileInputRef = ref<HTMLInputElement | null>(null)
const files = ref<File[]>([])
const fileRows = ref<Record<string, Row[]>>({})
const algorithms = ref<AlgorithmItem[]>([])
const selectedAlgorithmId = ref('')
const loadingAlgorithms = ref(false)
const structureGapThreshold = ref(0.00055)
const outlierCutoff = ref(8.0)
const dragOver = ref(false)
const running = ref(false)
const progress = ref(0)
const runText = ref('等待运行')
const runResponse = ref<any | null>(null)
const runId = ref('')
const chartDataTab = ref<'clean' | 'noise'>('clean')
const resultTab = ref<'clean' | 'noise' | 'meta'>('clean')
const chartsVisible = ref(true)

const cleanAlgorithms = computed(() => algorithms.value.filter(a => a.algorithm_type === 'clean' && a.enabled !== false))
const currentAlgorithm = computed(() => cleanAlgorithms.value.find(a => a.algorithm_id === selectedAlgorithmId.value) || null)
const cleanEditableKeys = computed(() => Object.entries(currentAlgorithm.value?.param_schema || {})
  .filter(([, meta]) => meta.editable === true)
  .map(([name]) => name))
const allRows = computed(() => Object.values(fileRows.value).flat())
const totalInputRows = computed(() => allRows.value.length || '--')
const uploadSummary = computed(() => files.value.length ? `已上传 ${files.value.length} 个文件，共 ${allRows.value.length} 条脉冲` : '未上传文件')
const cleanRows = computed<Row[]>(() => runResponse.value?.result?.rows || [])
const noiseRows = computed<Row[]>(() => runResponse.value?.noise?.rows || [])
const activeResultRows = computed(() => resultTab.value === 'noise' ? noiseRows.value : cleanRows.value)
const RESULT_TABLE_PREVIEW_LIMIT = 1000
const resultTableRows = computed(() => activeResultRows.value.slice(0, RESULT_TABLE_PREVIEW_LIMIT))
const columns = computed(() => Object.keys(activeResultRows.value[0] || allRows.value[0] || {}))
const thresholdText = computed(() => `${Math.round(structureGapThreshold.value * 1_000_000)} μs`)
const progressStatus = computed<'' | 'success' | 'exception' | undefined>(() => progress.value >= 100 ? (runResponse.value?.status === 'failed' ? 'exception' : 'success') : undefined)
const cleanRate = computed(() => { const rate = runResponse.value?.metrics?.noise_cleaning_rate; if (Number.isFinite(Number(rate))) return `${(Number(rate) * 100).toFixed(1)}%`; const total = (metricCleanRows.value || 0) + (metricNoiseRows.value || 0); return total ? `${((metricNoiseRows.value || 0) / total * 100).toFixed(1)}%` : '--' })
const keepRate = computed(() => { const rate = runResponse.value?.metrics?.real_data_retention_rate; if (Number.isFinite(Number(rate))) return `${(Number(rate) * 100).toFixed(1)}%`; const total = (metricCleanRows.value || 0) + (metricNoiseRows.value || 0); return total ? `${((metricCleanRows.value || 0) / total * 100).toFixed(1)}%` : '--' })
// 优先用后端 metrics 的真实数字（total_rows 可能几十万），而非预览行数（仅 5000）
const metricCleanRows = computed(() => { const m = runResponse.value?.metrics; if (m && Number.isFinite(Number(m.clean_rows))) return Number(m.clean_rows); return cleanRows.value.length || null })
const metricNoiseRows = computed(() => { const m = runResponse.value?.metrics; if (m && Number.isFinite(Number(m.noise_rows))) return Number(m.noise_rows); return noiseRows.value.length || null })
const prettyMeta = computed(() => {
  if (!runResponse.value) return JSON.stringify({ message: '暂无运行信息' }, null, 2)
  const { result: _result, noise: _noise, ...runInfo } = runResponse.value
  return JSON.stringify({
    ...runInfo,
    preview_summary: {
      clean_rows_loaded: cleanRows.value.length,
      noise_rows_loaded: noiseRows.value.length,
    },
  }, null, 2)
})
const preChartData = computed(() => makeChartSeries(allRows.value))
const postChartData = computed(() => makeChartSeries(chartDataTab.value === 'noise' ? noiseRows.value : cleanRows.value))
const canRun = computed(() => Boolean(currentAlgorithm.value && files.value.length && !running.value))

function cleanRequestParams() {
  return {
    structureGapThreshold: structureGapThreshold.value,
    outlier_z_cutoff: outlierCutoff.value,
  }
}

onMounted(() => {
  document.addEventListener('keydown', onCleanChartKeydown)
  void fetchAlgorithms()
})
onDeactivated(() => { chartsVisible.value = false })
onActivated(() => { nextTick(() => { chartsVisible.value = true }) })
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onCleanChartKeydown)
  for (const [key, instance] of cleanChartInstances) {
    const handler = cleanChartDataZoomHandlers.get(key)
    if (handler) instance?.off?.('datazoom', handler)
  }
  cleanChartDataZoomHandlers.clear()
  cleanChartInstances.clear()
})

function cleanDataZoomSnapshots(instance: any): DataZoomSnapshot[] {
  try {
    return (instance.getOption()?.dataZoom || []).map((item: any) => ({
      id: item.id,
      startValue: item.startValue,
      endValue: item.endValue,
    }))
  } catch {
    return []
  }
}

function captureCleanChartRanges(key: CleanChartKey, instance: any): AxisName[] {
  return cleanAxisZoom.captureRanges(key, cleanDataZoomSnapshots(instance))
}

function applyCleanChartZoom(key: CleanChartKey) {
  const chart = cleanChartInstances.get(cleanAlgoChartKey(selectedAlgorithmId.value, key))
  if (!chart) return
  chart.setOption(
    { dataZoom: cleanAxisZoom.buildDataZoomOptions(key) },
    { notMerge: false, lazyUpdate: true },
  )
}

function onCleanChartInit(key: CleanChartKey, instance: any) {
  const fullKey = cleanAlgoChartKey(selectedAlgorithmId.value, key)
  const previous = cleanChartInstances.get(fullKey)
  const previousHandler = cleanChartDataZoomHandlers.get(fullKey)
  if (previous && previousHandler) previous.off?.('datazoom', previousHandler)
  cleanChartInstances.set(fullKey, instance)
  cleanAxisZoom.getState(key)
  const handler = () => { captureCleanChartRanges(key, instance) }
  cleanChartDataZoomHandlers.set(fullKey, handler)
  instance.on?.('datazoom', handler)
  applyCleanChartZoom(key)
}

function clearCleanRectangleHistory(key: CleanChartKey) {
  const model = cleanChartInstances.get(cleanAlgoChartKey(selectedAlgorithmId.value, key))?.getModel?.()
  if (model) clearDataZoomHistory(model)
}

function toggleCleanZoom(key: CleanChartKey, axis: AxisName) {
  const chart = cleanChartInstances.get(cleanAlgoChartKey(selectedAlgorithmId.value, key))
  if (chart) captureCleanChartRanges(key, chart)
  clearCleanRectangleHistory(key)
  cleanAxisZoom.toggleAxis(key, axis)
  applyCleanChartZoom(key)
}

function exitCleanRectangleZoom(key: CleanChartKey) {
  cleanChartInstances.get(cleanAlgoChartKey(selectedAlgorithmId.value, key))?.dispatchAction?.({
    type: 'takeGlobalCursor',
    key: 'dataZoomSelect',
    dataZoomSelectActive: false,
  })
}

function onCleanChartKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape') return
  CLEAN_CHART_KEYS.forEach(key => exitCleanRectangleZoom(key))
}

function restoreCleanChart(key: CleanChartKey) {
  exitCleanRectangleZoom(key)
  clearCleanRectangleHistory(key)
  cleanAxisZoom.clearChartRanges(key)
  applyCleanChartZoom(key)
}

function cleanZoomButton(key: CleanChartKey, axis: AxisName) {
  const xIcon = 'M4,12h16M14,6l6,6-6,6M10,18l-6-6,6-6'
  const yIcon = 'M12,4v16M6,8l6-6,6,6M18,16l-6,6-6-6'
  const active = cleanAxisZoom.getState(key)[axis].enabled
  const color = active ? '#2563EB' : '#94A3B8'
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="${axis === 'x' ? xIcon : yIcon}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`
  return {
    show: true,
    title: `${active ? '关闭' : '开启'}${axis === 'x' ? '横轴' : '纵轴'}缩放`,
    icon: `image://data:image/svg+xml,${encodeURIComponent(svg)}`,
    onclick: () => toggleCleanZoom(key, axis),
  }
}

function cleanRestoreButton(key: CleanChartKey) {
  return {
    show: true,
    title: '还原当前图表',
    icon: 'path://M4 4v6h6M5.5 9A8 8 0 1 1 6 18',
    onclick: () => restoreCleanChart(key),
  }
}

function cleanRectangleZoomFeature(key: CleanChartKey) {
  const state = cleanAxisZoom.getState(key)
  return {
    show: true,
    title: { zoom: '矩形框选放大', back: '撤销上次框选' },
    xAxisIndex: state.x.enabled ? 0 : false,
    yAxisIndex: state.y.enabled ? 0 : false,
    brushStyle: { borderWidth: 1, color: 'rgba(37, 99, 235, 0.12)', borderColor: '#2563EB' },
  }
}

function chartValue(value: unknown) {
  const number = Number(value)
  return Number.isFinite(number)
    ? number.toLocaleString(undefined, { maximumFractionDigits: 6 })
    : '--'
}

function cleanChartOption(key: CleanChartKey) {
  const data = key === 'clean_before' ? preChartData.value : postChartData.value
  return {
    grid: { top: 40, right: 54, bottom: 60, left: 64 },
    tooltip: {
      trigger: 'item',
      formatter: (point: any) => `TOA (ms): ${chartValue(point.value?.[0])}<br/>RF (GHz): ${chartValue(point.value?.[1])}`,
    },
    toolbox: {
      top: 2,
      right: 0,
      itemSize: 16,
      feature: {
        dataZoom: cleanRectangleZoomFeature(key),
        myZoomX: cleanZoomButton(key, 'x'),
        myZoomY: cleanZoomButton(key, 'y'),
        myRestore: cleanRestoreButton(key),
      },
    },
    dataZoom: cleanAxisZoom.buildDataZoomOptions(key),
    xAxis: {
      type: 'value',
      name: 'TOA (ms)',
      nameLocation: 'center',
      nameGap: 30,
      nameTextStyle: { fontSize: 12, color: '#64748B' },
      scale: true,
      splitLine: { show: false },
    },
    yAxis: {
      type: 'value',
      name: 'RF (GHz)',
      nameLocation: 'end',
      nameGap: 20,
      nameTextStyle: { fontSize: 12, color: '#64748B' },
      scale: true,
      splitLine: { show: true, lineStyle: { color: '#F0F0F0' } },
    },
    series: [{
      type: 'scatter',
      data,
      large: true,
      largeThreshold: 500,
      symbolSize: 2,
      itemStyle: { color: '#2563EB', opacity: 0.4 },
    }],
  }
}

function algoLabel(algo: AlgorithmItem) { return `${algo.is_default ? '默认 · ' : ''}${algo.algorithm_name || algo.algorithm_id}` }
async function fetchAlgorithms() { loadingAlgorithms.value = true; try { const { data } = await client.get('/algorithms'); algorithms.value = data.algorithms || []; const def = cleanAlgorithms.value.find(a => a.is_default) || cleanAlgorithms.value[0]; selectedAlgorithmId.value = def?.algorithm_id || ''; structureGapThreshold.value = Number(def?.params?.structureGapThreshold ?? def?.params?.structure_gap_threshold ?? 0.00055); outlierCutoff.value = Number(def?.params?.outlier_z_cutoff ?? def?.params?.threshold ?? 8.0) } finally { loadingAlgorithms.value = false } }
function resetParams() { const p = currentAlgorithm.value?.params || {}; structureGapThreshold.value = Number(p.structureGapThreshold ?? p.structure_gap_threshold ?? 0.00055); outlierCutoff.value = Number(p.outlier_z_cutoff ?? p.threshold ?? 8.0); nextTick(() => { for (const [storedKey, instance] of cleanChartInstances) { if (storedKey.startsWith(selectedAlgorithmId.value + '_')) { try { instance.setOption(cleanChartOption(storedKey.endsWith('_clean_after') ? 'clean_after' : 'clean_before'), { notMerge: false }) } catch {} } } }) }

function refreshAllCleanCharts() {}
async function handleFiles(event: Event) { const selected = Array.from((event.target as HTMLInputElement).files || []); files.value = selected; fileRows.value = {}; for (const file of selected) fileRows.value[file.name] = parseCsv(await file.text()) }
async function handleDrop(event: DragEvent) { dragOver.value = false; const dropped = Array.from(event.dataTransfer?.files || []).filter(file => file.name.toLowerCase().endsWith('.csv')); files.value = dropped; fileRows.value = {}; for (const file of dropped) fileRows.value[file.name] = parseCsv(await file.text()) }
function stopRun() {
  if (!runId.value) return
  running.value = false; progress.value = 100; runText.value = '已停止'
  client.post(`/lab/runs/${runId.value}/cancel`, {}, { timeout: 60000 }).catch(() => {})
}
async function saveDefaults() {
  if (!currentAlgorithm.value) return
  const params = cleanRequestParams()
  await client.put(`/algorithms/${currentAlgorithm.value.algorithm_id}/params`, { params })
  ElMessage.success('清洗算法默认参数已保存')
  await fetchAlgorithms()
}
async function startRun() {
  if (!currentAlgorithm.value || !files.value.length) return
  running.value = true; progress.value = 10; runText.value = '正在提交清洗任务...'; runResponse.value = null
  try {
    const input = new File([toCsv(allRows.value)], 'clean_input.csv', { type: 'text/csv' })
    const form = new FormData()
    form.append('algorithm_id', currentAlgorithm.value.algorithm_id)
    form.append('params', JSON.stringify(cleanRequestParams()))
    form.append('async_mode', 'true')
    form.append('file', input)
    const { data } = await client.post('/lab/runs', form, { timeout: 60000 })
    runId.value = data.run_id; progress.value = 35; runText.value = '清洗算法运行中...'; await pollRun(data.run_id)
  } catch (error: any) {
    progress.value = 100; runText.value = error.response?.data?.detail || error.message || '运行失败'; ElMessage.error(runText.value)
  } finally { running.value = false }
}
const POLL_HARD_TIMEOUT_SECONDS = 1900
async function pollRun(runId: string) { const pollStartedAt = Date.now(); for (;;) { await new Promise(resolve => setTimeout(resolve, 1200)); const { data } = await client.get(`/lab/runs/${runId}`, { timeout: 60000 }); runResponse.value = markRaw(data); const status = String(data.status || '').toLowerCase(); if (status === 'running' || status === 'queued') { progress.value = Math.min(90, progress.value + 8); if ((Date.now() - pollStartedAt) / 1000 > POLL_HARD_TIMEOUT_SECONDS) { client.post(`/lab/runs/${runId}/cancel`, {}, { timeout: 60000 }).catch(() => {}); throw new Error(`清洗运行超时（>${POLL_HARD_TIMEOUT_SECONDS}s），已自动取消。`) } continue } if (status === 'success') { progress.value = 100; runText.value = '清洗完成'; ElMessage.success('清洗完成'); return } if (status === 'failed') throw new Error(data.error || '清洗失败'); if (status === 'cancelled') { progress.value = 100; runText.value = '运行已停止'; return } } }
function parseCsv(text: string): Row[] { const lines = text.replace(/^\ufeff/, '').split(/\r?\n/).filter(Boolean); if (!lines.length) return []; const headers = splitCsvLine(lines[0]); return lines.slice(1).map(line => { const cells = splitCsvLine(line); const row: Row = {}; headers.forEach((h, i) => row[h] = cells[i] ?? ''); return normalizeRow(row) }) }
// splitCsvLine 已从 composable 导入
function normalizeRow(row: Row) {
  const pick = (...keys: string[]) => keys.map(k => row[k]).find(v => v !== undefined && v !== '')
  const noise = pick('is_noise', 'noise', 'noise_flag', 'noise_label', 'isNoise')
  const rawToaS = pick('toa_s', 'TOA', 'toa', '到达时间')
  const rawToaUs = pick('toa_us')
  const toaS = rawToaS !== undefined ? toNumber(rawToaS) : convertUsToSeconds(rawToaUs)
  return { pulse_index: pick('pulse_index', 'PulseIndex', '序号', 'ID') ?? '', toa_s: toaS, toa_us: rawToaUs !== undefined ? toNumber(rawToaUs) : toNumber(rawToaS), rf_MHz: toNumber(pick('rf_MHz', 'RF', 'CF', 'rf', '载频')), pw_us: toNumber(pick('pw_us', 'PW', 'pw', '脉宽')), pa_dBm: toNumber(pick('pa_dBm', 'PA', 'pa', '幅度')), doa_deg: toNumber(pick('doa_deg', 'DOA', 'doa', '方位')), is_noise: noise !== undefined && noise !== '' ? noise : '', ...row }
}
function toCsv(rows: Row[]) { const headers = ['pulse_index', 'toa_s', 'rf_MHz', 'pw_us', 'pa_dBm', 'doa_deg', 'is_noise']; return [headers.join(',')].concat(rows.map(r => headers.map(h => csvEscape(r[h])).join(','))).join('\n') }
function downloadCleanResult(type: string) { const r = runId.value; if (r) window.open('/api/lab/runs/' + r + '/download' + (type === 'noise' ? '?type=noise' : ''), '_blank') }
// csvEscape 已从 composable 导入
function toNumber(value: any) { const n = Number(value); return Number.isFinite(n) ? n : value }
function convertUsToSeconds(value: any) { const n = Number(value); return Number.isFinite(n) ? n / 1_000_000 : value }
function validateCleanParam(_key: string, val: number, min: number | undefined, max: number | undefined, event?: FocusEvent) {
  const prev = previousInputNumber(event)
  const restore = Number.isFinite(prev) ? prev : val
  if (min !== undefined && val < min) {
    ElMessage.warning(`不能小于 ${min}，已恢复`)
    if (_key === 'structureGapThreshold') structureGapThreshold.value = restore
    else if (_key === 'outlier_z_cutoff') outlierCutoff.value = restore
    return
  }
  if (max !== undefined && val > max) {
    ElMessage.warning(`不能大于 ${max}，已恢复`)
    if (_key === 'structureGapThreshold') structureGapThreshold.value = restore
    else if (_key === 'outlier_z_cutoff') outlierCutoff.value = restore
  }
}

function num(value: any) { const n = Number(value); return Number.isFinite(n) ? n : NaN }
function makeChartSeries(rows: Row[]): [number, number][] {
  return rows
    .map(row => {
      const toaS = num(row.toa_s)
      const toaUs = num(row.toa_us)
      const toaRaw = num(row.TOA)
      const rfMHz = num(row.rf_MHz ?? row.RF ?? row.CF)
      if (!Number.isFinite(rfMHz)) return null
      // 横轴标注为 TOA (ms)：toa_s 是秒需 ×1000，toa_us 是微秒需 ÷1000
      let toaMs: number
      if (Number.isFinite(toaS)) {
        toaMs = toaS * 1000
      } else if (Number.isFinite(toaUs)) {
        toaMs = toaUs / 1000
      } else if (Number.isFinite(toaRaw)) {
        toaMs = toaRaw * 1000
      } else {
        return null
      }
      // 纵轴标注为 RF (GHz)：rf_MHz 需 ÷1000
      return [toaMs, rfMHz / 1000] as [number, number]
    })
    .filter((v): v is [number, number] => v !== null)
    .slice(0, 1000)
}
</script>

<style scoped>
.clean-page-native { --verify-control-height:36px; display:grid; grid-template-columns:280px minmax(0, 1fr); align-items:stretch; gap:16px; height:100%; min-height:0; overflow:hidden; box-sizing:border-box; }
.clean-sidebar { position:static; align-self:stretch; min-height:0; overflow-y:auto; display:flex; flex-direction:column; gap:12px; background:#fff; border:1px solid #E2E8F0; border-radius:12px; padding:16px; box-sizing:border-box; }
.clean-sidebar h4 { margin:0; font-size:14px; font-weight:600; color:#0F172A; }
.clean-upload-area { width:100%; min-height:96px; border:1px dashed #CBD5E1; border-radius:10px; background:#F8FAFC; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:6px; padding:12px; cursor:pointer; color:#334155; font-size:13px; }
.clean-upload-area.dragover, .clean-upload-area:hover { border-color:#2563EB; background:#EFF6FF; }
.clean-upload-area:focus-visible, .btn:focus-visible, .btn-icon:focus-visible, .chart-tab:focus-visible, .result-tab:focus-visible, .param-info-icon:focus-visible { outline:3px solid rgba(37,99,235,.28); outline-offset:2px; }
.upload-icon { min-width:44px; min-height:28px; padding:4px 8px; border-radius:6px; display:inline-flex; align-items:center; justify-content:center; background:#DBEAFE; color:#1D4ED8; font-size:12px; font-weight:700; letter-spacing:.04em; }
.clean-upload-area small { color:#64748B; font-size:12px; }
.clean-upload-summary { padding:8px 10px; border-radius:6px; background:#F8FAFC; color:#64748B; font-size:12px; line-height:1.45; overflow-wrap:anywhere; }
.sidebar-divider { height:1px; background:#E2E8F0; }
.config-section { margin-bottom:0; } .config-item { margin-bottom:8px; }
.label-with-info { display:flex; justify-content:space-between; align-items:center; color:#475569; font-size:12px; margin-bottom:4px; }
.param-info-icon { width:20px; height:20px; border-radius:50%; background:#E2E8F0; color:#475569; display:inline-flex; align-items:center; justify-content:center; font-size:12px; cursor:help; flex-shrink:0; }
.threshold-slider-row { display:flex; align-items:center; gap:8px; } .threshold-slider-row input[type='range'] { flex:1; }
.threshold-value { min-width:50px; color:#2563EB; font-weight:600; font-size:12px; }
.config-item input[type='number'] { width:100%; min-height:var(--verify-control-height); border:1px solid #CBD5E1; border-radius:7px; padding:0 10px; box-sizing:border-box; font-size:13px; }
.clean-algo-name { padding:8px 10px; background:#F1F5F9; border:1px solid #E2E8F0; border-radius:7px; color:#0F172A; font-size:13px; font-weight:600; }
.clean-param-hint { display:flex; flex-direction:column; gap:6px; color:#64748B; font-size:12px; line-height:1.45; background:#F8FAFC; border-radius:8px; padding:10px; }
.hint-default { color:#2563EB; margin-top:2px; padding-top:4px; border-top:1px solid #E2E8F0; }
.sidebar-actions { display:flex; flex-direction:column; gap:6px; }
.btn { min-height:var(--verify-control-height); border:0; border-radius:7px; padding:8px 12px; cursor:pointer; font-weight:600; font-size:13px; } .btn:disabled { opacity:.55; cursor:not-allowed; } .btn-block { width:100%; }
.btn-primary { background:#2563EB; color:#fff; } .btn-secondary { background:#F1F5F9; color:#334155; }
.clean-output-empty { color:#94A3B8; font-size:12px; padding:8px; background:#F8FAFC; border-radius:6px; }
.clean-output-item { display:flex; align-items:center; gap:8px; padding:8px; border:1px solid #E2E8F0; border-radius:8px; margin-bottom:6px; }
.clean-output-icon { width:24px; height:24px; border-radius:50%; display:flex; align-items:center; justify-content:center; font-weight:700; font-size:12px; }
.clean-output-icon.success { background:#ECFDF5; color:#047857; } .clean-output-icon.danger { background:#FEF2F2; color:#B91C1C; }
.clean-output-info { min-width:0; flex:1; display:flex; flex-direction:column; gap:2px; } .clean-output-name { color:#0F172A; font-weight:600; font-size:13px; } .clean-output-meta { color:#64748B; font-size:12px; }
.btn-icon { min-width:44px; min-height:36px; border:0; border-radius:6px; background:#EFF6FF; color:#1D4ED8; cursor:pointer; font-size:12px; font-weight:600; }
.btn-icon:disabled { opacity:.5; cursor:not-allowed; }
.clean-main { min-width:0; min-height:0; overflow:hidden; display:flex; flex-direction:column; gap:12px; }
.clean-chart-grid { flex:0 0 min(320px, 40vh); min-height:240px; display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:12px; }
.panel { background:#fff; border:1px solid #E2E8F0; border-radius:12px; padding:14px; box-sizing:border-box; }
.clean-viz-panel { display:flex; flex-direction:column; min-height:0; flex-shrink:0; }
.clean-chart-card, .clean-chart-card .echarts { min-height:0; height:100%; }
.panel-header { display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:10px; flex-shrink:0; }
.panel-header h3 { margin:0; font-size:16px; font-weight:600; color:#0F172A; } .panel-header p { margin:3px 0 0; color:#64748B; font-size:12px; line-height:1.4; }
.panel-actions { display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
.panel-title-block { min-width:0; }
.chart-tab, .result-tab { min-height:32px; border:1px solid #CBD5E1; background:#fff; color:#475569; border-radius:6px; padding:4px 10px; cursor:pointer; font-size:12px; }
.chart-tab.active, .result-tab.active { background:#2563EB; color:#fff; border-color:#2563EB; }
.clean-viz-data-toggle { display:flex; gap:0; background:#F8FAFC; border-radius:6px; padding:2px; }
.clean-viz-data-toggle .chart-tab { min-height:32px; padding:4px 10px; font-size:12px; border-radius:5px; min-width:auto; }
.clean-result-tabs { display:flex; gap:2px; padding:2px; border-radius:7px; background:#F8FAFC; }
.clean-chart-body { width:100%; flex:1 1 0; min-height:0; }
.clean-data-stats { display:flex; flex-wrap:wrap; gap:10px; color:#64748B; font-size:12px; padding:6px 0 0; flex-shrink:0; }
.clean-data-stats strong { color:#2563EB; font-family:'JetBrains Mono', monospace; }
.run-text { color:#64748B; font-size:12px; margin:4px 0 8px; }
.meta-json { margin:0; padding:10px; background:#0F172A; color:#D1E7FF; border-radius:8px; max-height:280px; overflow:auto; font-size:12px; }
.clean-results-card { flex:1 1 0; min-height:0; overflow:hidden; display:flex; flex-direction:column; }
.clean-results-table { flex:1 1 0; min-height:0; }
@media (max-width:1200px) { .clean-page-native { grid-template-columns:1fr; height:auto; overflow:visible; } .clean-sidebar { overflow:visible; } }
@media (max-width:900px) { .clean-chart-grid { grid-template-columns:1fr; } }
</style>
