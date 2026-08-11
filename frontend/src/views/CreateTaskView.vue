<template>
  <div class="create-task">

    <el-alert
      v-if="restoredTask"
      type="success"
      show-icon
      :closable="false"
      style="margin-top:6px"
    >
      <template #title>
        <div class="restore-banner">
          <span>已回溯任务：{{ restoredTask.task_id }}｜{{ restoredTaskLabel }}</span>
          <div class="restore-actions">
            <el-button size="small" type="primary" @click="goAnalysis">继续一键分析</el-button>
            <el-button size="small" @click="goResults">查看结果</el-button>
            <el-button size="small" @click="clearRestoreTask">退出回溯</el-button>
          </div>
        </div>
      </template>
    </el-alert>

    <el-card class="import-card" style="margin-top:6px">
      <div class="import-row">
        <div class="import-left">
          <el-button type="primary" :icon="UploadFilled" @click="fileInputRef?.click()" :disabled="uploading" style="width:100%">
            {{ fileName || '选择 PDW 数据文件' }}
          </el-button>
          <input ref="fileInputRef" type="file" accept=".csv,.xlsx,.xls" style="display:none" @change="onFileChangeRaw" />
          <el-progress v-if="uploading || uploadProgress > 0" :percentage="uploadProgress" :status="imported ? 'success' : undefined" style="margin-top:4px" />
          <div class="action-row">
            <el-button @click="applyFilter" size="small" :disabled="!imported">筛选</el-button>
            <el-button @click="resetFilter" size="small" :disabled="!imported">重置</el-button>
            <el-button type="primary" @click="confirmImport" :disabled="imported || uploading || !fileName" :loading="uploading" size="small">
              {{ imported ? '已导入' : uploading ? '导入中' : '确认导入' }}
            </el-button>
            <el-button v-if="imported" type="success" @click="goAnalysis" size="small">开始分析</el-button>
            <el-button v-if="imported" type="warning" @click="confirmClearData" :disabled="uploading" size="small">清除数据</el-button>
          </div>
          <div class="filter-divider"></div>
          <div class="filter-grid">
            <div class="filter-item">
              <div class="filter-label">TOA (ms)</div>
              <div class="filter-range">
                <el-input-number v-model="filters.toa_min" :min="0" controls-position="right" size="small" placeholder="最小" />
                <span>~</span>
                <el-input-number v-model="filters.toa_max" :min="0" controls-position="right" size="small" placeholder="最大" />
              </div>
            </div>
            <div class="filter-item">
              <div class="filter-label">RF (MHz)</div>
              <div class="filter-range">
                <el-input-number v-model="filters.rf_min" :min="0" controls-position="right" size="small" placeholder="最小" />
                <span>~</span>
                <el-input-number v-model="filters.rf_max" :min="0" controls-position="right" size="small" placeholder="最大" />
              </div>
            </div>
            <div class="filter-item">
              <div class="filter-label">PW (μs)</div>
              <div class="filter-range">
                <el-input-number v-model="filters.pw_min" :min="0" :step="0.01" :precision="3" controls-position="right" size="small" placeholder="最小" />
                <span>~</span>
                <el-input-number v-model="filters.pw_max" :min="0" :step="0.01" :precision="3" controls-position="right" size="small" placeholder="最大" />
              </div>
            </div>
            <div class="filter-item">
              <div class="filter-label">DOA (°)</div>
              <div class="filter-range">
                <el-input-number v-model="filters.doa_min" controls-position="right" size="small" placeholder="最小" />
                <span>~</span>
                <el-input-number v-model="filters.doa_max" controls-position="right" size="small" placeholder="最大" />
              </div>
            </div>
            <div class="filter-item">
              <div class="filter-label">PA (dBm)</div>
              <div class="filter-range">
                <el-input-number v-model="filters.pa_min" controls-position="right" size="small" placeholder="最小" />
                <span>~</span>
                <el-input-number v-model="filters.pa_max" controls-position="right" size="small" placeholder="最大" />
              </div>
            </div>
          </div>
        </div>
        <div class="import-right">
          <div class="table-wrap">
            <el-table :data="tableData" stripe height="280" v-loading="loading" size="small" empty-text="暂未导入数据">
          <el-table-column prop="pulse_index" label="#" width="55" />
          <el-table-column prop="toa_s" label="TOA(ms)" width="110">
            <template #default="{row}">{{ formatDecimal(row.toa_s) }}</template>
          </el-table-column>
          <el-table-column prop="rf_MHz" label="RF(GHz)" width="110">
            <template #default="{row}">{{ formatDecimal(row.rf_MHz) }}</template>
          </el-table-column>
          <el-table-column prop="pw_us" label="PW(μs)" width="110">
            <template #default="{row}">{{ formatDecimal(row.pw_us) }}</template>
          </el-table-column>
          <el-table-column prop="pa_dBm" label="PA(dBm)" width="110">
            <template #default="{row}">{{ formatDecimal(row.pa_dBm) }}</template>
          </el-table-column>
          <el-table-column prop="doa_deg" label="DOA(°)" width="110">
            <template #default="{row}">{{ formatDecimal(row.doa_deg) }}</template>
          </el-table-column>
          <el-table-column prop="doa_deg" label="DOA(°)" width="100">
            <template #default="{row}">{{ formatDecimal(row.doa_deg) }}</template>
          </el-table-column>
          <el-table-column prop="amplitude" label="幅度" width="100">
            <template #default="{row}">{{ formatDecimal(row.amplitude) }}</template>
          </el-table-column>
          <el-table-column prop="emitter_id" label="辐射源" width="95" />
        </el-table>
        <el-pagination v-if="totalCount>0" style="margin-top:8px;justify-content:flex-end" small
          v-model:current-page="page" v-model:page-size="pageSize"
          :page-sizes="[50,100,200,500]" :total="totalCount"
          layout="total, sizes, prev, pager, next"
          @size-change="() => loadData()" @current-change="() => loadData()" />
          </div>
        </div>
      </div>
    </el-card>

    <el-card style="margin-top:8px" class="chart-card">
        <template #header>
          <div class="chart-header">
            <div class="chart-header-row">
              <span>图表</span>
            <el-checkbox-group v-model="activeCharts" size="small">
              <el-checkbox-button label="rf_toa">RF-TOA</el-checkbox-button>
              <el-checkbox-button label="pw_toa">PW-TOA</el-checkbox-button>
              <el-checkbox-button label="pa_toa">PA-TOA</el-checkbox-button>
              <el-checkbox-button label="doa_toa">DOA-TOA</el-checkbox-button>
              <el-checkbox-button label="rf_pw">RF-PW</el-checkbox-button>
              <el-checkbox-button label="rf_doa">RF-DOA</el-checkbox-button>
              <el-checkbox-button label="dtoa_pri">DTOA/PRI</el-checkbox-button>
            </el-checkbox-group>
            </div>
            <div class="batch-nav">
              <el-button data-testid="previous-batch" size="small" :disabled="!batchMeta?.has_previous || loadingBatch" @click="goToPreviousBatch">上一批</el-button>
              <span class="batch-summary">第 {{ currentBatchNumber }} / {{ totalBatches }} 批</span>
              <el-input-number v-model="batchNumberInput" size="small" :min="1" :max="Math.max(totalBatches, 1)" :step="1" :precision="0" controls-position="right" :disabled="loadingBatch" @keyup.enter="goToEnteredBatch" @blur="goToEnteredBatch" />
              <el-button data-testid="jump-batch" size="small" :disabled="loadingBatch || totalBatches < 1" @click="goToEnteredBatch">跳转</el-button>
              <el-button data-testid="next-batch" size="small" :disabled="!batchMeta?.has_next || loadingBatch" @click="goToNextBatch">下一批</el-button>
              <span v-if="batchMeta" class="batch-detail">{{ batchRangeText }}</span>
            </div>
          </div>
        </template>
        <div v-if="!activeCharts.length" class="chart-placeholder">勾选上方维度显示图表</div>
        <div class="chart-grid" v-else>
          <div v-for="c in activeCharts" :key="c" class="chart-cell">
            <div class="chart-title">
              {{ chartLabels[c] }}（{{ chartRawData[c]?.length?.toLocaleString() }} 点）
              <span v-if="chartNavigator.chartModes[c] === 'window'" class="window-mode-badge">连续时间窗口</span>
            </div>
            <div class="chart-body">
              <v-chart :ref="chartComponentRef(c)" :option="chartOption(c)" :autoresize="true" :key="c" :data-chart-key="c"
                :update-options="{ notMerge: false, lazyUpdate: false, silent: true, replaceMerge: ['dataZoom'] }"
                @rendered="registerChartInstance(c)"
                @datazoom="onChartDataZoom(c)" />
            </div>
          </div>
        </div>
      </el-card>
    </div>
  </template>

<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, reactive, ref, unref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElLoading, ElMessage, ElMessageBox } from 'element-plus'
import { UploadFilled } from '@element-plus/icons-vue'
import { use } from 'echarts/core'
import { ScatterChart, BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, DataZoomComponent, ToolboxComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { clear as clearDataZoomHistory } from 'echarts/lib/component/dataZoom/history.js'
import VChart from 'vue-echarts'
import { useAppStore } from '@/stores/app'
import client from '@/api/client'
import { taskApi } from '@/api/tasks'
import { formatDecimal, formatRange } from '@/utils/format'
import { handleApiError } from '@/utils/error'
import { useIndependentAxisZoom, type AxisName, type DataZoomSnapshot } from '@/composables/useIndependentAxisZoom'
import { useChartDataNavigator, type ChartPayload } from '@/composables/useChartDataNavigator'

use([ScatterChart, BarChart, GridComponent, TooltipComponent, DataZoomComponent, ToolboxComponent, CanvasRenderer])

const store = useAppStore()
const route = useRoute()
const router = useRouter()
const fileName = ref('')
const fileInputRef = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const imported = ref(false)
const importedTaskId = ref<string | null>(null)
const uploading = ref(false)
const uploadProgress = ref(0)
const restoredTask = ref<any | null>(null)
const restoredTaskId = computed(() => String(route.query.taskId || ''))
const restoredTaskLabel = computed(() => {
  if (!restoredTask.value) return ''
  return restoredTask.value.task_name || restoredTask.value.data_source || restoredTask.value.task_id
})
const FIELD_MAP: Record<string,string> = { pulse_index:'#', toa_s:'TOA(ms)', rf_MHz:'RF(GHz)', pw_us:'PW(μs)', pa_dBm:'PA(dBm)', doa_deg:'DOA(°)', amplitude:'幅度', emitter_id:'辐射源', dzkd_id:'型号' }
const mappings = ref<{src:string,dst:string,ok:boolean}[]>([])

const loading = ref(false)
const stats = ref([{ label:'总脉冲', value:'—' },{ label:'有效脉冲', value:'—' },{ label:'RF(MHz)', value:'—' },{ label:'PW(μs)', value:'—' },{ label:'DOA(°)', value:'—' },{ label:'PA(dBm)', value:'—' }])

const activeCharts = ref<string[]>(['rf_toa', 'pw_toa'])
const CHART_KEYS = ['rf_toa', 'pw_toa', 'pa_toa', 'doa_toa', 'rf_pw', 'rf_doa', 'dtoa_pri'] as const
const TOA_X_CHARTS = new Set<string>(['rf_toa', 'pw_toa', 'pa_toa', 'doa_toa', 'dtoa_pri'])
const chartLabels: Record<string,string> = { rf_toa:'RF-TOA', pw_toa:'PW-TOA', pa_toa:'PA-TOA', doa_toa:'DOA-TOA', rf_pw:'RF-PW 散点', rf_doa:'RF-DOA 散点', dtoa_pri:'DTOA/PRI 直方图' }
const axisZoom = useIndependentAxisZoom()
CHART_KEYS.forEach(key => axisZoom.getState(key))
const chartTaskId = ref('')
const chartNavigator = useChartDataNavigator(CHART_KEYS, async (params) => {
  const id = chartTaskId.value || store.currentTaskId
  if (!id) throw new Error('尚未选择任务')
  const { data } = await client.get(`/tasks/${id}/data/charts`, { params })
  return data as ChartPayload
})
const chartRawData = chartNavigator.chartData
const batchMeta = chartNavigator.batchMeta
const loadingBatch = chartNavigator.loadingBatch
const batchNumberInput = ref(1)
const currentBatchNumber = computed(() => (batchMeta.value?.batch_index ?? 0) + 1)
const totalBatches = computed(() => batchMeta.value?.total_batches ?? 0)
const batchRangeText = computed(() => {
  const meta = batchMeta.value
  if (!meta || meta.start_offset === null || meta.end_offset === null) {
    return `PDW — / ${Number(meta?.total_in_dataset ?? 0).toLocaleString()}`
  }
  return `PDW ${(meta.start_offset + 1).toLocaleString()}–${(meta.end_offset + 1).toLocaleString()} / ${meta.total_in_dataset.toLocaleString()}`
})
watch(currentBatchNumber, value => { batchNumberInput.value = value })
const filters = reactive({ toa_min:null as number|null, toa_max:null as number|null, rf_min:null as number|null, rf_max:null as number|null, pw_min:null as number|null, pw_max:null as number|null, doa_min:null as number|null, doa_max:null as number|null, pa_min:null as number|null, pa_max:null as number|null })
const filtersActive = ref(false)
const taskDataFiltered = ref(false)
const tableData = ref<any[]>([])
const page = ref(1); const pageSize = ref(100); const totalCount = ref(0)


function onFileChangeRaw(event: Event) {
  const input = event.target as HTMLInputElement
  const rawFile = input.files?.[0]
  if (!rawFile) return
  onFileChange({ raw: rawFile })
}

function onFileChange(file: any) {
  const rawFile = file.raw as File | undefined
  if (!rawFile) {
    ElMessage.error('无法读取所选文件')
    return
  }
  const extension = rawFile.name.slice(rawFile.name.lastIndexOf('.')).toLowerCase()
  if (!['.csv', '.xlsx', '.xls'].includes(extension)) {
    ElMessage.error('仅支持 CSV、XLSX 和 XLS 文件')
    clearData()
    return
  }
  if (rawFile.size <= 0) {
    ElMessage.error('所选文件为空')
    clearData()
    return
  }
  if (rawFile.size > 2 * 1024 * 1024 * 1024) {
    ElMessage.error('文件不能超过 2GB')
    clearData()
    return
  }

  selectedFile.value = rawFile
  resetAllChartZoom()
  fileName.value = rawFile.name
  imported.value = false
  importedTaskId.value = null
  uploadProgress.value = 0
  mappings.value = [{ src: '等待上传', dst: '上传后识别真实字段', ok: false }]
  tableData.value = []
  totalCount.value = 0
  chartRawData.value = {}
  stats.value.forEach(s => s.value = '—')
}

function clearRestoreTask() {
  restoredTask.value = null
  if (restoredTaskId.value) {
    router.replace({ path: '/create-task' })
  }
}

async function confirmClearData() {
  try {
    await ElMessageBox.confirm('确定要清除当前所有数据吗？此操作不可恢复。', '确认', { type: 'warning' })
  } catch {
    return
  }
  clearData()
}

function clearData() {
  resetAllChartZoom()
  imported.value = false; fileName.value = ''; selectedFile.value = null
  uploading.value = false; uploadProgress.value = 0
  mappings.value = []
  tableData.value = []; totalCount.value = 0; chartRawData.value = {}
  stats.value.forEach(s => s.value = '—')
  filtersActive.value = false
  taskDataFiltered.value = false
  Object.assign(filters, { toa_min:null, toa_max:null, rf_min:null, rf_max:null, pw_min:null, pw_max:null, doa_min:null, doa_max:null, pa_min:null, pa_max:null })
}

async function restoreTaskById(taskId: string) {
  if (!taskId) return
  if (restoredTask.value?.task_id === taskId && imported.value && fileName.value) return
  resetAllChartZoom()
  try {
    const { data } = await taskApi.get(taskId)
    restoredTask.value = data
    store.setCurrentTask(taskId)
    importedTaskId.value = taskId
    selectedFile.value = null
    fileName.value = `${data.task_name || taskId}（历史回溯）`
    imported.value = true
    uploading.value = false
    uploadProgress.value = 100
    mappings.value = [
      { src: '历史任务', dst: data.data_source || '原始数据集', ok: true },
    ]
    page.value = 1
    filtersActive.value = false
    taskDataFiltered.value = false
    await loadStats(taskId)
    await Promise.all([loadData(taskId), loadChartData(taskId)])
  } catch (error) {
    console.error('restoreTaskById failed', error)
    ElMessage.error('历史任务回溯失败，请检查任务是否存在')
  }
}

function goAnalysis() {
  const tid = importedTaskId.value || store.currentTaskId
  if (!tid) {
    ElMessage.warning('请先导入数据')
    return
  }
  store.setCurrentTask(tid)
  router.push(`/analysis/${tid}`)
}

function goResults() {
  if (!store.currentTaskId) {
    ElMessage.warning('请先回溯或导入任务数据')
    return
  }
  router.push(`/results/${store.currentTaskId}`)
}

async function confirmImport() {
  if (!selectedFile.value) {
    ElMessage.warning('请先选择要导入的数据文件')
    return
  }
  const sourceFile = selectedFile.value
  uploading.value = true
  uploadProgress.value = 0
  try {
    const { data } = await client.post('/tasks', {
      task_name: sourceFile.name.replace(/\.[^.]+$/, '') || undefined,
      data_source: sourceFile.name,
    })
    const tid = data.task_id
    store.setCurrentTask(tid as string)
    importedTaskId.value = tid as string
    resetAllChartZoom()
    const taskId = tid as string

    const { data: initData } = await client.post(`/tasks/${taskId}/upload/init`, {
      file_name: sourceFile.name,
      file_size: sourceFile.size,
    })

    const chunkSize = initData.chunk_size as number
    const totalChunks = initData.total_chunks as number
    // 并发上传（4 worker），比串行快 3~4 倍
    const CONCURRENCY = 4
    let uploadCursor = 0
    let uploadedCount = 0
    async function uploadWorker() {
      while (uploadCursor < totalChunks) {
        const index = uploadCursor++
        const start = index * chunkSize
        const end = Math.min(sourceFile.size, start + chunkSize)
        const formData = new FormData()
        formData.append('file', sourceFile.slice(start, end), sourceFile.name)
        await client.post(`/tasks/${taskId}/upload/${initData.upload_id}/chunk`, formData, {
          params: { index },
        })
        uploadedCount++
        uploadProgress.value = Math.round((uploadedCount / totalChunks) * 90)
      }
    }
    await Promise.all(Array.from({ length: Math.min(CONCURRENCY, totalChunks) }, uploadWorker))

    const { data: completed } = await client.post(`/tasks/${taskId}/upload/${initData.upload_id}/complete`)
    imported.value = true
    uploadProgress.value = 100
    page.value = 1
    filtersActive.value = false
    taskDataFiltered.value = false
    Object.assign(filters, { toa_min:null, toa_max:null, rf_min:null, rf_max:null, pw_min:null, pw_max:null, doa_min:null, doa_max:null, pa_min:null, pa_max:null })
    // 后处理并行：loadStats 先执行（需初始化 filters），然后 loadData + loadChartData 并行
    await loadStats(taskId)
    await Promise.all([loadData(taskId), loadChartData(taskId)])
    ElMessage.success(`导入完成，共 ${completed.record_count.toLocaleString()} 条有效记录`)
  } catch (e: any) {
    uploadProgress.value = 0
    ElMessage.error(e.response?.data?.detail || '导入失败，请检查文件格式后重试')
  } finally {
    uploading.value = false
  }
}

async function loadData(_tid?: string) {
  const id = _tid || store.currentTaskId
  if (!id) return
  loading.value = true
  try {
    const p: any = { page:page.value, page_size:pageSize.value }
    if (filtersActive.value) {
      if (filters.toa_min!==null) p.toa_min=filters.toa_min; if (filters.toa_max!==null) p.toa_max=filters.toa_max
      if (filters.rf_min!==null) p.rf_min=filters.rf_min; if (filters.rf_max!==null) p.rf_max=filters.rf_max
      if (filters.pw_min!==null) p.pw_min=filters.pw_min; if (filters.pw_max!==null) p.pw_max=filters.pw_max
      if (filters.doa_min!==null) p.doa_min=filters.doa_min; if (filters.doa_max!==null) p.doa_max=filters.doa_max
      if (filters.pa_min!==null) p.pa_min=filters.pa_min; if (filters.pa_max!==null) p.pa_max=filters.pa_max
    }
    const {data} = await client.get(`/tasks/${id}/data/preview`, { params:p })
    tableData.value = data.data||[]; totalCount.value = data.pagination?.total||0
  } catch (e) { handleApiError(e, '加载数据失败') } finally { loading.value = false }
}

function filterParams() {
  const params: Record<string,number> = {}
  if (filters.toa_min!==null) params.toa_min=filters.toa_min; if (filters.toa_max!==null) params.toa_max=filters.toa_max
  if (filters.rf_min!==null) params.rf_min=filters.rf_min; if (filters.rf_max!==null) params.rf_max=filters.rf_max
  if (filters.pw_min!==null) params.pw_min=filters.pw_min; if (filters.pw_max!==null) params.pw_max=filters.pw_max
  if (filters.doa_min!==null) params.doa_min=filters.doa_min; if (filters.doa_max!==null) params.doa_max=filters.doa_max
  if (filters.pa_min!==null) params.pa_min=filters.pa_min; if (filters.pa_max!==null) params.pa_max=filters.pa_max
  return params
}

function defaultChartParams() {
  return {}
}

async function loadStats(tid?: string, initializeFilters = true) {
  const id = tid || store.currentTaskId
  if (!id) return
  try {
    const params = !initializeFilters && filtersActive.value ? filterParams() : undefined
    const {data} = await client.get(`/tasks/${id}/data/statistics`, { params })
    stats.value[0].value = data.total_pulses?.toLocaleString()||'—'; stats.value[1].value = data.valid_pulses?.toLocaleString()||'—'
    stats.value[2].value = data.total_pulses ? formatRange(data.rf_range_MHz?.[0], data.rf_range_MHz?.[1]) : '—'
    stats.value[3].value = data.total_pulses ? formatRange(data.pw_range_us?.[0], data.pw_range_us?.[1]) : '—'
    stats.value[4].value = data.total_pulses ? formatRange(data.doa_range_deg?.[0], data.doa_range_deg?.[1]) : '—'
    stats.value[5].value = data.total_pulses ? formatRange(data.pa_range_dBm?.[0], data.pa_range_dBm?.[1]) : '—'
    if (initializeFilters) {
      if (filters.rf_min===null) filters.rf_min=data.rf_range_MHz[0]; if (filters.rf_max===null) filters.rf_max=data.rf_range_MHz[1]
      if (filters.pw_min===null) filters.pw_min=data.pw_range_us[0]; if (filters.pw_max===null) filters.pw_max=data.pw_range_us[1]
      if (filters.doa_min===null) filters.doa_min=data.doa_range_deg[0]; if (filters.doa_max===null) filters.doa_max=data.doa_range_deg[1]
      if (filters.pa_min===null) filters.pa_min=data.pa_range_dBm[0]; if (filters.pa_max===null) filters.pa_max=data.pa_range_dBm[1]
      if (filters.toa_min===null) filters.toa_min=data.time_span_s[0]; if (filters.toa_max===null) filters.toa_max=data.time_span_s[1]
    }
  } catch (e) { handleApiError(e, '加载数据统计失败') }
}

async function loadChartData(_tid?: string) {
  const id = _tid || store.currentTaskId
  if (!id) return
  chartTaskId.value = id
  const chartLoading = ElLoading.service({
    lock: true,
    text: '正在加载第 1 批可视化数据，请稍候...',
    background: 'rgba(15, 23, 42, 0.25)',
  })
  const startedAt = performance.now()
  try {
    const loaded = await chartNavigator.loadBatch(0)
    if (!loaded) return
    resetAllChartRanges()
    const pointCount = batchMeta.value?.matched_points ?? 0
    const elapsed = ((performance.now() - startedAt) / 1000).toFixed(1)
    ElMessage.success(`已加载第 1 批 ${Number(pointCount).toLocaleString()} 条原始 PDW，用时 ${elapsed}s`)
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '可视化加载失败')
  } finally {
    chartLoading.close()
  }
}

async function goToBatch(batchIndex: number) {
  const id = store.currentTaskId
  const maxIndex = Math.max((batchMeta.value?.total_batches ?? 1) - 1, 0)
  if (!id || loadingBatch.value) return
  if (!Number.isInteger(batchIndex) || batchIndex < 0 || batchIndex > maxIndex) {
    batchNumberInput.value = currentBatchNumber.value
    ElMessage.warning(`请输入 1 到 ${maxIndex + 1} 之间的批次号`)
    return
  }
  const target = batchIndex
  chartTaskId.value = id
  const chartLoading = ElLoading.service({
    lock: true,
    text: `正在加载第 ${target + 1} 批可视化数据，请稍候...`,
    background: 'rgba(15, 23, 42, 0.25)',
  })
  try {
    const loaded = await chartNavigator.loadBatch(target)
    if (!loaded) return
    resetAllChartRanges()
    await nextTick()
    CHART_KEYS.forEach(key => applyChartZoom(key))
    ElMessage.success(`已切换到第 ${target + 1} 批，共 ${Number(batchMeta.value?.matched_points ?? 0).toLocaleString()} 条原始 PDW`)
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '批次加载失败')
  } finally {
    chartLoading.close()
  }
}

function goToPreviousBatch() {
  return goToBatch((batchMeta.value?.batch_index ?? 0) - 1)
}

function goToNextBatch() {
  return goToBatch((batchMeta.value?.batch_index ?? 0) + 1)
}

function goToEnteredBatch() {
  return goToBatch(Number(batchNumberInput.value) - 1)
}

// 拖动 TOA-X 图的 X 轴后，按移动后的实际时间窗请求最多 50000 条连续 PDW。
async function loadChartDataByRange(key: string, toaMin: number, toaMax: number) {
  if (!store.currentTaskId) return
  const lifecycleGeneration = chartLifecycleGenerations.get(key) ?? 0
  if (!isChartLifecycleCurrent(key, lifecycleGeneration)) return
  try {
    const loaded = await chartNavigator.loadWindow(key, toaMin, toaMax)
    if (!loaded || !isChartLifecycleCurrent(key, lifecycleGeneration)) return
    await nextTick()
    if (!isChartLifecycleCurrent(key, lifecycleGeneration)) return
    applyChartZoom(key)
    if (!isChartLifecycleCurrent(key, lifecycleGeneration)) return
    const meta = chartNavigator.windowMeta[key]
    const pointCount = meta?.matched_points ?? chartRawData.value[key]?.length ?? 0
    if (!isChartLifecycleCurrent(key, lifecycleGeneration)) return
    if (meta?.truncated) {
      ElMessage.warning('当前窗口数据密集，已显示连续 50,000 条，可继续平移查看')
    } else {
      ElMessage.success(`已加载 ${Number(pointCount).toLocaleString()} 个点（TOA ${toaMin.toFixed(1)}~${toaMax.toFixed(1)} ms）`)
    }
  } catch (e: any) {
    if (!isChartLifecycleCurrent(key, lifecycleGeneration)) return
    const detail = e.response?.data?.detail
    if (detail) ElMessage.warning(detail)
    else ElMessage.error('加载失败')
  }
}

async function applyFilter() {
  filtersActive.value = true
  page.value=1
  const id = store.currentTaskId
  if (id) {
    const filterSaving = ElLoading.service({
      lock: true,
      text: '正在保存筛选后的任务数据，请稍候...',
      background: 'rgba(15, 23, 42, 0.25)',
    })
    try {
      const {data} = await client.post(`/tasks/${id}/data/filter`, null, { params: filterParams(), timeout: 300000 })
      ElMessage.success(`筛选后的数据已设为当前任务对象，共 ${Number(data.record_count || 0).toLocaleString()} 条脉冲`)
      taskDataFiltered.value = true
      filtersActive.value = false
    } catch (e: any) {
      filtersActive.value = false
      ElMessage.error(e.response?.data?.detail || '保存筛选数据失败')
      return
    } finally {
      filterSaving.close()
    }
  }
  await Promise.all([loadData(), loadStats(undefined, false), loadChartData()])
}
async function resetFilter() {
  filtersActive.value = false
  taskDataFiltered.value = false
  const id = store.currentTaskId
  if (id) {
    try {
      await client.delete(`/tasks/${id}/data/filter`)
      ElMessage.success('已恢复使用全量任务数据')
    } catch (e: any) {
      ElMessage.error(e.response?.data?.detail || '恢复全量数据失败')
    }
  }
  Object.assign(filters,{toa_min:null,toa_max:null,rf_min:null,rf_max:null,pw_min:null,pw_max:null,doa_min:null,doa_max:null,pa_min:null,pa_max:null})
  page.value=1
  await loadStats(undefined, true)
  await Promise.all([loadData(), loadChartData()])
}

const axisLabels: Record<string, [string, string]> = {
  rf_toa: ['TOA (ms)', 'RF (GHz)'],
  pw_toa: ['TOA (ms)', 'PW (μs)'],
  pa_toa: ['TOA (ms)', 'PA (dBm)'],
  doa_toa: ['TOA (ms)', 'DOA (°)'],
  rf_pw: ['RF (GHz)', 'PW (μs)'],
  rf_doa: ['RF (GHz)', 'DOA (°)'],
  dtoa_pri: ['TOA (ms)', 'DTOA (ms)'],
}

type ChartComponentPublicInstance = { chart?: any }

const chartComponentRefs = new Map<string, ChartComponentPublicInstance>()
const chartComponentRefSetters = new Map<string, (component: unknown) => void>()
const chartInstances = new Map<string, any>()
const chartLifecycleGenerations = new Map<string, number>(CHART_KEYS.map(key => [key, 0]))
const _dataZoomDebounces = new Map<string, number>()
let chartViewActive = true

function clearChartRegistration(key: string) {
  chartLifecycleGenerations.set(key, (chartLifecycleGenerations.get(key) ?? 0) + 1)
  if (!loadingBatch.value) chartNavigator.invalidateChart(key)
  chartComponentRefs.delete(key)
  chartInstances.delete(key)
  clearTimeout(_dataZoomDebounces.get(key))
  _dataZoomDebounces.delete(key)
}

function isChartLifecycleCurrent(key: string, generation: number) {
  return chartViewActive
    && chartLifecycleGenerations.get(key) === generation
    && chartComponentRefs.has(key)
    && chartInstances.has(key)
}

function setChartComponentRef(key: string, component: unknown) {
  if (!component) {
    clearChartRegistration(key)
    return
  }
  chartComponentRefs.set(key, component as ChartComponentPublicInstance)
  registerChartInstance(key)
}

function chartComponentRef(key: string) {
  let setter = chartComponentRefSetters.get(key)
  if (!setter) {
    setter = component => setChartComponentRef(key, component)
    chartComponentRefSetters.set(key, setter)
  }
  return setter
}

function registerChartInstance(key: string) {
  const instance = unref(chartComponentRefs.get(key)?.chart)
  if (!instance) return undefined
  if (chartInstances.get(key) === instance) return instance
  chartInstances.set(key, instance)
  axisZoom.getState(key)
  applyChartZoom(key)
  return instance
}

function onChartDataZoom(key: string) {
  const instance = registerChartInstance(key)
  if (!instance) return
  const changedAxes = captureInstanceRanges(key, instance)
  if (!changedAxes.includes('x') || !TOA_X_CHARTS.has(key)) return
  const xState = axisZoom.getState(key).x
  if (xState.startValue === undefined || xState.endValue === undefined) return
  clearTimeout(_dataZoomDebounces.get(key))
  _dataZoomDebounces.set(key, window.setTimeout(() => {
    void loadChartDataByRange(key, xState.startValue!, xState.endValue!)
  }, 400))
}

function dataZoomSnapshots(instance: any): DataZoomSnapshot[] {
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

function captureInstanceRanges(key: string, instance: any): AxisName[] {
  return axisZoom.captureRanges(key, dataZoomSnapshots(instance))
}

function applyChartZoom(key: string) {
  const chart = chartInstances.get(key)
  if (!chart) return
  chart.setOption(
    { dataZoom: axisZoom.buildDataZoomOptions(key) },
    {
      notMerge: false,
      lazyUpdate: false,
      silent: true,
      replaceMerge: ['dataZoom'],
    },
  )
}

function restoreAxisRangesToBatch(key: string) {
  axisZoom.clearChartRanges(key)
  const meta = batchMeta.value
  if (
    TOA_X_CHARTS.has(key)
    && Number.isFinite(meta?.toa_min)
    && Number.isFinite(meta?.toa_max)
  ) {
    axisZoom.updateAxisRange(key, 'x', Number(meta!.toa_min), Number(meta!.toa_max))
  }
}

function clearRectangleHistory(key: string) {
  const chart = chartInstances.get(key)
  const model = chart?.getModel?.()
  if (model) clearDataZoomHistory(model)
}

function toggleZoom(key: string, axis: AxisName) {
  const chart = chartInstances.get(key)
  if (chart) captureInstanceRanges(key, chart)
  clearRectangleHistory(key)
  axisZoom.toggleAxis(key, axis)
  applyChartZoom(key)
}

function exitRectangleZoom(key: string) {
  chartInstances.get(key)?.dispatchAction({
    type: 'takeGlobalCursor',
    key: 'dataZoomSelect',
    dataZoomSelectActive: false,
  })
}

function onChartKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape') return
  CHART_KEYS.forEach(key => exitRectangleZoom(key))
}

async function restoreCurrentChart(key: string) {
  clearTimeout(_dataZoomDebounces.get(key))
  _dataZoomDebounces.delete(key)
  exitRectangleZoom(key)
  clearRectangleHistory(key)
  try {
    const restored = await chartNavigator.restoreChart(key)
    if (!restored) return
    restoreAxisRangesToBatch(key)
    await nextTick()
    applyChartZoom(key)
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '还原当前图表失败')
  }
}

function resetAllChartRanges() {
  CHART_KEYS.forEach(key => {
    clearTimeout(_dataZoomDebounces.get(key))
    _dataZoomDebounces.delete(key)
    exitRectangleZoom(key)
    clearRectangleHistory(key)
    restoreAxisRangesToBatch(key)
    applyChartZoom(key)
  })
}

function resetAllChartZoom() {
  chartNavigator.invalidateAll()
  CHART_KEYS.forEach(key => {
    clearTimeout(_dataZoomDebounces.get(key))
    _dataZoomDebounces.delete(key)
    exitRectangleZoom(key)
    clearRectangleHistory(key)
    axisZoom.resetChartZoom(key)
    applyChartZoom(key)
  })
}

function _zoomBtn(key: string, axis: AxisName) {
  const xIcon = 'M4,12h16M14,6l6,6-6,6M10,18l-6-6,6-6'
  const yIcon = 'M12,4v16M6,8l6-6,6,6M18,16l-6,6-6-6'
  const pathData = axis === 'x' ? xIcon : yIcon
  const active = axisZoom.getState(key)[axis].enabled
  const color = active ? '#2563EB' : '#94A3B8'
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="${pathData}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`
  return {
    show: true,
    title: `${active ? '关闭' : '开启'}${axis === 'x' ? '横轴' : '纵轴'}缩放`,
    icon: `image://data:image/svg+xml,${encodeURIComponent(svg)}`,
    onclick: () => toggleZoom(key, axis),
  }
}

function _restoreBtn(key: string) {
  return {
    show: true,
    title: '还原当前图表',
    icon: 'path://M4 4v6h6M5.5 9A8 8 0 1 1 6 18',
    onclick: () => { void restoreCurrentChart(key) },
  }
}

function _rectangleDataZoomFeature(key: string) {
  const state = axisZoom.getState(key)
  return {
    show: true,
    title: { zoom: '矩形框选放大', back: '撤销上次框选' },
    xAxisIndex: state.x.enabled ? 0 : false,
    yAxisIndex: state.y.enabled ? 0 : false,
    brushStyle: { borderWidth: 1, color: 'rgba(37, 99, 235, 0.12)', borderColor: '#2563EB' },
  }
}

function chartValue(value: number) {
  return formatDecimal(value)
}

function chartOption(key: string) {
  const data = chartRawData.value[key] || []
  const toaGlobalMin = TOA_X_CHARTS.has(key) && Number.isFinite(batchMeta.value?.toa_global_min)
    ? Number(batchMeta.value!.toa_global_min)
    : undefined
  const toaGlobalMax = TOA_X_CHARTS.has(key) && Number.isFinite(batchMeta.value?.toa_global_max)
    ? Number(batchMeta.value!.toa_global_max)
    : undefined

  return {
    grid: { top: 40, right: 54, bottom: 60, left: 64 },
    tooltip: {
      trigger: 'item',
      formatter: (p: any) =>
        `${axisLabels[key][0]}: ${chartValue(p.value[0])}<br/>${axisLabels[key][1]}: ${chartValue(p.value[1])}`,
    },
    toolbox: {
      top: 2,
      right: 0,
      itemSize: 16,
      feature: {
        dataZoom: _rectangleDataZoomFeature(key),
        myZoomX: _zoomBtn(key, 'x'),
        myZoomY: _zoomBtn(key, 'y'),
        myRestore: _restoreBtn(key),
      },
    },
    dataZoom: axisZoom.buildDataZoomOptions(key),
    xAxis: {
      type: 'value',
      min: toaGlobalMin,
      max: toaGlobalMax,
      name: axisLabels[key][0],
      nameLocation: 'center',
      nameGap: 30,
      nameTextStyle: { fontSize: 12, color: '#64748B' },
      scale: true,
      splitLine: { show: false },
    },
    yAxis: {
      type: 'value',
      name: axisLabels[key][1],
      nameLocation: 'end',
      nameGap: 20,
      nameTextStyle: { fontSize: 12, color: '#64748B' },
      scale: true,
      splitLine: { show: true, lineStyle: { color: '#f0f0f0' } },
    },
    series: [
      {
        type: 'scatter',
        data,
        large: true,
        largeThreshold: 500,
        symbolSize: 2,
        itemStyle: { color: '#2563EB', opacity: 0.4 },
      },
    ],
  }
}

watch(restoredTaskId, (taskId) => {
  if (taskId) void restoreTaskById(taskId)
})

watch(() => store.currentTaskId, (taskId, previousTaskId) => {
  if (taskId !== previousTaskId) resetAllChartZoom()
})

onMounted(() => {
  document.addEventListener('keydown', onChartKeydown)
  if (restoredTaskId.value) void restoreTaskById(restoredTaskId.value)
})

onActivated(() => {
  if (restoredTaskId.value) void restoreTaskById(restoredTaskId.value)
})

onBeforeUnmount(() => {
  chartViewActive = false
  document.removeEventListener('keydown', onChartKeydown)
  CHART_KEYS.forEach(key => clearChartRegistration(key))
  chartComponentRefSetters.clear()
  chartComponentRefs.clear()
  chartInstances.clear()
  for (const timer of _dataZoomDebounces.values()) clearTimeout(timer)
  _dataZoomDebounces.clear()
  chartNavigator.invalidateAll()
})

</script>

<style scoped>
.create-task { display:flex;flex-direction:column;height:100%;min-height:0; }
.create-task h2 { margin:0;font-size:16px;color:#0F172A; }
.upload-box { display:flex;flex-direction:column;align-items:flex-start; }
.import-card :deep(.el-card__body) { padding:12px 14px; }
.import-row { display:flex; gap:16px; align-items:stretch; }
.import-left { flex:1; min-width:0; display:flex; flex-direction:column; }
.import-right { flex:1; min-width:0; border-left:1px solid #E2E8F0; padding-left:16px; }
.upload-box { margin-bottom:4px; }
.filter-title { font-size:13px; font-weight:600; color:#0F172A; margin-bottom:8px; }
.filter-grid { display:grid;grid-template-columns:repeat(3,1fr);gap:10px 6px;flex:1;align-content:space-evenly; }
.filter-label { font-size:11px;color:#64748B;margin-bottom:2px; }
.filter-range { display:flex;align-items:center;gap:3px;width:100%; }
.filter-range span { color:#94A3B8;font-size:11px;flex-shrink:0; }
.filter-range .el-input-number { flex:1;min-width:0; }
.filter-range .el-input-number :deep(.el-input__inner) { height:36px; line-height:36px; }
.action-row { display:flex; align-items:center; gap:6px; margin-top:8px; }
.action-row .el-button { height:36px; }
.filter-divider { height:1px; background:linear-gradient(90deg,transparent,#E2E8F0,transparent); margin:10px 0; }
.chart-placeholder { height:60px;display:flex;align-items:center;justify-content:center;color:#94A3B8;font-size:14px; }
.chart-card { flex:1; min-height:0; display:flex; flex-direction:column; }
.chart-card :deep(.el-card__header) { padding:8px 14px; flex-shrink:0; }
.chart-card :deep(.el-card__body) { padding:10px 14px; flex:1; min-height:0; display:flex; flex-direction:column; }
.chart-header { display:flex; flex-direction:column; gap:7px; }
.chart-header-row { display:flex; align-items:center; justify-content:space-between; gap:12px; }
.batch-nav { display:flex; align-items:center; gap:7px; flex-wrap:wrap; color:#475569; font-size:12px; }
.batch-nav :deep(.el-input-number) { width:105px; }
.batch-summary { min-width:78px; text-align:center; font-weight:600; color:#334155; }
.batch-detail { color:#64748B; margin-left:4px; }
.chart-grid { display:grid; grid-template-columns:1fr 1fr; grid-auto-rows:minmax(0,1fr); gap:10px; flex:1; min-height:0; overflow-y:auto; }
.chart-cell { min-width:0; min-height:0; display:flex; flex-direction:column; }
.chart-body { position:relative; width:100%; flex:1; min-height:0; }
.chart-body > * { position:absolute; inset:0; width:100% !important; height:100% !important; }
.chart-title { font-size:11px;color:#94A3B8;text-align:center;margin-bottom:2px; }
.window-mode-badge { display:inline-flex; margin-left:6px; padding:1px 6px; border-radius:999px; color:#1D4ED8; background:#DBEAFE; font-size:10px; line-height:16px; }
.restore-banner { display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;width:100%; }
.restore-actions { display:flex;align-items:center;gap:6px;flex-wrap:wrap; }
.chart-card :deep(.el-card__header) { padding:8px 14px; }
.chart-card :deep(.el-card__body) { padding:10px 14px; }
</style>
