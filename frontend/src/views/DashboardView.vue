<template>
  <div class="dashboard">
    <div class="page-header">
      <h2>工作台</h2>
      <el-button type="primary" :icon="Plus" @click="newTask">新建分析任务</el-button>
    </div>

    <el-card class="flow-card">
      <template #header>
        当前分析任务: {{ store.currentTaskId || '无' }}
        <span v-if="currentTask" class="current-status">｜{{ statusLabel(currentTask.status) }}</span>
      </template>
      <el-steps :active="currentStep" align-center>
        <el-step title="导入数据" />
        <el-step title="数据检查" />
        <el-step title="分选识别" />
        <el-step title="结果确认" />
        <el-step title="生成快报" />
      </el-steps>
    </el-card>

    <el-row :gutter="16" style="margin-top:20px">
      <el-col :span="6" v-for="m in metrics" :key="m.label">
        <el-card><div class="metric-label">{{ m.label }}</div><div class="metric-value">{{ m.value }}</div></el-card>
      </el-col>
    </el-row>

    <el-card class="task-card">
      <template #header>
        <div class="task-card-header">
          <span>历史分析任务</span>
          <el-input
            v-model="keyword"
            placeholder="搜索任务名称"
            clearable
            size="small"
            class="task-search"
            @clear="fetchTasks"
            @keyup.enter="fetchTasks"
          />
        </div>
      </template>
      <el-table :data="recentTasks" stripe class="task-table">
        <el-table-column prop="task_id" label="分析编号" min-width="220" show-overflow-tooltip />
        <el-table-column prop="task_name" label="分析名称" min-width="220" show-overflow-tooltip />
        <el-table-column prop="task_time" label="时间" width="170">
          <template #default="{row}">{{ formatLocalTime(row.task_time) || '-' }}</template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{row}">
            <el-tag :type="statusType(row.status)">{{ statusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="数据文件" width="100">
          <template #default="{row}">
            <el-tag :type="row.has_standard_file ? 'success' : 'danger'">
              {{ row.has_standard_file ? '正常' : '缺失' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="300" fixed="right">
          <template #default="{row}">
            <el-button type="primary" link @click="selectTask(row)">设为当前</el-button>
            <el-button type="primary" link @click="viewTask(row)">数据</el-button>
            <el-button type="primary" link @click="runAnalysis(row)" :disabled="!canAnalyze(row)">分析</el-button>
            <el-button type="primary" link @click="viewResults(row)" :disabled="row.status !== 'completed'">结果</el-button>
            <el-button type="primary" link @click="viewReport(row)" :disabled="row.status !== 'completed'">快报</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination
        class="task-pagination"
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        :page-sizes="[5, 10, 20, 50]"
        layout="total, sizes, prev, pager, next"
        @size-change="fetchTasks"
        @current-change="fetchTasks"
      />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, onActivated } from 'vue'
import { useRouter } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { taskApi } from '@/api/tasks'
import { ElMessage } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { handleApiError } from '@/utils/error'
import { statusType, statusLabel } from '@/utils/format'

const store = useAppStore()
const router = useRouter()
const currentStep = ref(0)
const recentTasks = ref<any[]>([])
const keyword = ref('')
const page = ref(1)
const pageSize = ref(10)
const total = ref(0)

const metrics = reactive([
  { label: '历史任务数', value: '—' },
  { label: '已完成任务', value: '—' },
  { label: '分析中任务', value: '—' },
  { label: '当前任务', value: '—' },
])

const currentTask = computed(() => recentTasks.value.find((task: any) => task.task_id === store.currentTaskId))

async function fetchTasks() {
  try {
    const params: Record<string, any> = { page: page.value, page_size: pageSize.value }
    if (keyword.value) params.keyword = keyword.value
    const {data} = await taskApi.list(params)
    recentTasks.value = data.data
    total.value = data.pagination.total
    fetchSummary()
    updateMetrics()
  } catch (error) {
    handleApiError(error, '获取历史任务失败')
  }
}

function newTask() {
  store.clearCurrentTask()
  router.push('/create-task')
}

function viewTask(row: any) {
  store.setCurrentTask(row.task_id)
  router.push(`/create-task/${row.task_id}`)
}

function selectTask(row: any) {
  store.setCurrentTask(row.task_id)
  ElMessage.success(`当前任务已切换为 ${row.task_id}`)
  updateMetrics()
}

function runAnalysis(row: any) {
  store.setCurrentTask(row.task_id)
  router.push(`/analysis/${row.task_id}`)
}

function viewResults(row: any) {
  store.setCurrentTask(row.task_id)
  router.push(`/results/${row.task_id}`)
}

function viewReport(row: any) {
  store.setCurrentTask(row.task_id)
  router.push(`/reports/${row.task_id}`)
}

function canAnalyze(row: any) {
  return row.has_standard_file && ['data_imported', 'completed', 'failed'].includes(row.status)
}

async function fetchSummary() {
  try {
    const { data } = await taskApi.summary()
    metrics[0].value = String(data.total)
    metrics[1].value = String(data.completed)
    metrics[2].value = String(data.analyzing)
  } catch { /* 统计接口失败不影响主流程 */ }
}

function updateMetrics() {
  const selectedTask = currentTask.value
  metrics[3].value = selectedTask ? statusLabel(selectedTask.status) : (store.currentTaskId ? '已选择' : '未选择')
  currentStep.value = stepByStatus(selectedTask?.status)
}

function formatLocalTime(isoStr: string): string {
  if (!isoStr) return ''
  const normalized = /[+-]\d{2}:\d{2}$/.test(isoStr) || isoStr.endsWith('Z') ? isoStr : isoStr + 'Z'
  const d = new Date(normalized)
  if (isNaN(d.getTime())) return isoStr.slice(0, 16).replace('T', ' ')
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function stepByStatus(status?: string) {
  const m: Record<string, number> = {
    created: 0,
    data_imported: 1,
    preprocessing: 2,
    analyzing: 2,
    completed: 5,
    failed: 2,
    archived: 0,
  }
  return status ? (m[status] ?? 0) : 0
}

onActivated(fetchTasks)
</script>

<style scoped>
.dashboard h2 { margin:0;font-size:20px;color:#0F172A; }
.page-header { display:flex;justify-content:space-between;align-items:center;margin-bottom:20px; }
.task-card { margin-top:20px; }
.task-card-header { display:flex;justify-content:space-between;align-items:center;gap:12px; }
.task-search { width:260px; }
.task-table { width:100%; }
.task-pagination { margin-top:12px;justify-content:flex-end; }
.metric-label { font-size:13px;color:#64748B; }
.metric-value { font-size:28px;font-weight:600;color:#0F172A;margin-top:4px; }
.current-status { color:#64748B;font-size:13px;margin-left:4px; }
</style>
