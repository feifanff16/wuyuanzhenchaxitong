<template>
  <div class="result-view">
    <h2>识别结果</h2>
    <el-row :gutter="16" style="margin-top:20px">
      <el-col :span="6" v-for="m in metrics" :key="m.label">
        <el-card><div class="metric-label">{{ m.label }}</div><div class="metric-value">{{ m.value }}</div></el-card>
      </el-col>
    </el-row>
    <el-card style="margin-top:20px">
      <template #header>
        <div class="recognition-card-header">
          <span>型号识别结果</span>
          <span class="mapping-note">正式型号由识别时锁定的雷达型号库校验，不支持在结果页直接改写</span>
        </div>
      </template>
      <template v-if="targets.length">
        <el-table :data="targets" stripe max-height="520">
          <el-table-column prop="emitter_cluster_id" label="分选簇" width="105">
            <template #default="{row}">{{ row.emitter_cluster_id || '-' }}</template>
          </el-table-column>
          <el-table-column prop="predicted_radar_id" label="RadarID" width="90">
            <template #default="{row}">{{ row.predicted_radar_id ?? '-' }}</template>
          </el-table-column>
          <el-table-column prop="canonical_name" label="正式型号" min-width="145">
            <template #default="{row}">{{ row.canonical_name || '-' }}</template>
          </el-table-column>
          <el-table-column prop="display_name" label="显示名称" min-width="145">
            <template #default="{row}">{{ displayRadarName(row) }}</template>
          </el-table-column>
          <el-table-column prop="platform_type" label="平台" width="80">
            <template #default="{row}">{{ row.platform_type || '-' }}</template>
          </el-table-column>
          <el-table-column prop="mapping_status" label="映射状态" width="130">
            <template #default="{row}">
              <el-tag :type="mappingStatusType(row.mapping_status)" size="small">
                {{ mappingStatusText(row.mapping_status) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="confidence" label="置信度" width="90">
            <template #default="{row}">{{ formatPercent(row.confidence) }}</template>
          </el-table-column>
          <el-table-column prop="radar_library_version" label="型号库版本" min-width="150">
            <template #default="{row}">{{ formatLibraryVersion(row.radar_library_version) }}</template>
          </el-table-column>
          <el-table-column prop="is_confirmed" label="状态" width="80">
            <template #default="{row}">
              <el-tag :type="row.is_confirmed ? 'success' : 'warning'" size="small">{{ row.is_confirmed ? '已确认' : '待确认' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="80" fixed="right">
            <template #default="{row}">
              <el-button type="primary" link size="small" :disabled="row.is_confirmed" @click="confirmResult(row)">确认</el-button>
            </template>
          </el-table-column>
        </el-table>
      </template>
      <el-empty v-else description="暂无识别结果" />
    </el-card>
    <el-card style="margin-top:20px">
      <template #header>分选识别结果</template>
      <el-table :data="sortingResults" stripe max-height="400">
        <el-table-column prop="result_id" label="结果ID" width="100" />
        <el-table-column prop="emitter_cluster_id" label="辐射源" width="100" />
        <el-table-column prop="rf_MHz" label="RF(MHz)" width="110">
          <template #default="{row}">{{ formatDecimal(row.rf_MHz) }}</template>
        </el-table-column>
        <el-table-column prop="pw_us" label="PW(μs)" width="110">
          <template #default="{row}">{{ formatDecimal(row.pw_us) }}</template>
        </el-table-column>
        <el-table-column prop="doa_deg" label="DOA(°)" width="100">
          <template #default="{row}">{{ formatDecimal(row.doa_deg) }}</template>
        </el-table-column>
        <el-table-column prop="confidence" label="置信度" width="110">
          <template #default="{row}">{{ formatPercent(row.confidence) }}</template>
        </el-table-column>
        <el-table-column prop="is_confirmed" label="状态" width="80">
          <template #default="{row}">
            <el-tag :type="row.is_confirmed?'success':'warning'">{{ row.is_confirmed?'已确认':'待确认' }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-if="sortingTotal > 0"
        style="margin-top:12px;justify-content:flex-end"
        v-model:current-page="sortingPage"
        :total="sortingTotal"
        layout="total, prev, pager, next"
        @change="fetchSortingResults"
      />
      <el-empty v-if="!sortingResults.length" description="暂无结果" />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onActivated, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import client from '@/api/client'
import type { RecognitionResult } from '@/types'
import { formatDecimal, formatPercent } from '@/utils/format'
import { handleApiError } from '@/utils/error'

const route = useRoute()
const taskId = computed(() => route.params.taskId as string)

const metrics = reactive([
  { label:'识别记录', value:'—' },
  { label:'已验证映射', value:'—' },
  { label:'未知/异常', value:'—' },
  { label:'平均置信度', value:'—' },
  { label:'型号库版本', value:'—' },
  { label:'分选簇数', value:'—' },
])
const targets = ref<RecognitionResult[]>([])
const sortingResults = ref<any[]>([])
const sortingPage = ref(1)
const sortingTotal = ref(0)

async function fetchRecognition() {
  try {
    const {data} = await client.get(`/tasks/${taskId.value}/recognition-results`, { params: { page_size: 100 } })
    targets.value = data.data
    updateRecognitionMetrics(data.data)
  } catch (error) {
    handleApiError(error, '获取识别结果失败')
  }
}
async function fetchSortingResults() {
  try {
    const {data} = await client.get(`/tasks/${taskId.value}/sorting-results`, { params: { page: sortingPage.value, page_size: 50 } })
    sortingResults.value = data.data
    sortingTotal.value = data.pagination.total
  } catch (error) {
    handleApiError(error, '获取分选结果失败')
  }
}

function updateRecognitionMetrics(rows: RecognitionResult[]) {
  const mappedStatuses = new Set(['mapped_by_id', 'mapped_by_name'])
  const mappedRows = rows.filter(row => mappedStatuses.has(String(row.mapping_status || '')) && !row.is_unknown)
  const unknownRows = rows.filter(row => row.is_unknown || !mappedStatuses.has(String(row.mapping_status || '')))
  const clusterIds = new Set(rows.map(row => row.emitter_cluster_id).filter(Boolean).map(String))
  const versions = [...new Set(rows.map(row => row.radar_library_version).filter(value => value !== null && value !== undefined))]
  metrics[0].value = String(rows.length)
  metrics[1].value = String(mappedRows.length)
  metrics[2].value = String(unknownRows.length)
  metrics[3].value = averagePercent(rows.map(row => row.confidence))
  metrics[4].value = versions.length === 1 ? `v${versions[0]}` : versions.length > 1 ? '多版本' : '未记录'
  metrics[5].value = String(clusterIds.size)
}

function averagePercent(values: any[]) {
  const nums = values.map(Number).filter(Number.isFinite)
  if (!nums.length) return '—'
  const avg = nums.reduce((sum, value) => sum + value, 0) / nums.length
  return formatPercent(avg)
}

function displayRadarName(row: RecognitionResult) {
  return row.display_name || row.radar_type || '-'
}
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
function formatLibraryVersion(value: unknown) {
  return value === null || value === undefined || value === '' ? '历史结果未记录版本' : `v${value}`
}

async function confirmResult(row: RecognitionResult) {
  try {
    await client.post(`/results/${row.result_id}/confirm`, { confirmed: true })
    row.is_confirmed = true
    ElMessage.success('已确认')
  } catch { ElMessage.error('确认失败') }
}

function loadData() {
  sortingPage.value = 1
  fetchRecognition()
  fetchSortingResults()
}

watch(taskId, () => { if (taskId.value) loadData() })
onActivated(() => { if (taskId.value) loadData() })
loadData()
</script>

<style scoped>
.result-view h2 { margin:0;font-size:20px;color:#0F172A; }
.recognition-card-header { display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap; }
.mapping-note { color:#64748B; font-size:12px; font-weight:400; }
.metric-label { font-size:13px;color:#64748B; }
.metric-value { font-size:24px;font-weight:600;color:#0F172A;margin-top:4px; }
</style>
