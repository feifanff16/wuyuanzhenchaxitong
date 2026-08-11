<template>
  <div class="history-view">
    <h2>历史分析任务</h2>
    <el-alert
      v-if="errorMsg"
      class="history-error"
      type="error"
      :closable="false"
      show-icon
      :title="errorMsg"
    />
    <div class="search-bar">
      <el-input v-model="keyword" placeholder="搜索..." :prefix-icon="Search" clearable @clear="fetchTasks" @keyup.enter="fetchTasks" style="width:260px" />
      <el-select v-model="statusFilter" placeholder="状态" clearable @change="fetchTasks" style="width:120px;margin-left:12px">
        <el-option label="全部" value="" /><el-option label="已完成" value="completed" /><el-option label="分析中" value="analyzing" /><el-option label="已创建" value="created" /><el-option label="失败" value="failed" />
      </el-select>
      <el-button @click="fetchTasks" style="margin-left:12px">搜索</el-button>
      <div style="flex:1" />
      <el-button type="danger" @click="batchDelete" :disabled="!selected.length" size="small">
        批量清理 {{ selected.length ? '('+selected.length+')' : '' }}
      </el-button>
    </div>
    <el-alert class="delete-tip" type="info" :closable="false" show-icon title="删除任务时，将同步清理该任务的分选结果、识别结果和自动生成的目标库记录。" />
    <el-empty v-if="!loading && !tasks.length && !errorMsg" description="暂无历史任务" />
    <el-table :data="tasks" stripe style="margin-top:12px" v-loading="loading" @selection-change="onSelect">
      <el-table-column type="selection" width="40" :selectable="canSelect" />
      <el-table-column prop="task_id" label="分析编号" width="210" />
      <el-table-column prop="task_name" label="分析名称" />
      <el-table-column label="时间" width="150">
        <template #default="{row}">{{ formatLocalTime(row.task_time) || '-' }}</template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{row}">
          <el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="结果" width="150">
        <template #default="{row}">
          <span class="result-count">识别 {{ row.data_summary?.emitter_count || 0 }}</span>
          <span class="result-count">目标 {{ row.data_summary?.target_count || 0 }}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="210">
        <template #default="{row}">
          <el-button size="small" @click="viewTask(row)">回溯</el-button>
          <el-button size="small" type="primary" @click="viewResults(row)">结果</el-button>
          <el-button size="small" type="danger" @click="deleteOne(row)" :disabled="!canSelect(row)">清理</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="total>0" style="margin-top:12px;justify-content:flex-end"
      v-model:current-page="page" v-model:page-size="pageSize" :total="total"
      layout="total, prev, pager, next" @change="fetchTasks" />
  </div>
</template>

<script setup lang="ts">
import { ref, onActivated } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { useAppStore } from '@/stores/app'
import { taskApi } from '@/api/tasks'
import { statusType, statusLabel } from '@/utils/format'

const store = useAppStore()
const router = useRouter()
const keyword = ref(''); const statusFilter = ref('')
const tasks = ref<any[]>([]); const loading = ref(false)
const page = ref(1); const pageSize = ref(20); const total = ref(0)
const selected = ref<any[]>([])
const errorMsg = ref('')

function onSelect(rows: any[]) { selected.value = rows }
function formatLocalTime(isoStr: string): string {
  if (!isoStr) return ''
  const normalized = /[+-]\d{2}:\d{2}$/.test(isoStr) || isoStr.endsWith('Z') ? isoStr : isoStr + 'Z'
  const d = new Date(normalized)
  if (isNaN(d.getTime())) return isoStr.slice(0, 16).replace('T', ' ')
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function isRunning(row: any) { return ['preprocessing', 'analyzing'].includes(row.status) }
function canDelete(row: any) {
  const role = store.currentUser?.role
  return role === 'admin' || (!!store.currentUser?.user_id && row.created_by === store.currentUser.user_id)
}
function canSelect(row: any) { return !isRunning(row) && canDelete(row) }

async function fetchTasks() {
  loading.value = true
  errorMsg.value = ''
  try {
    const params: any = { page:page.value, page_size:pageSize.value }
    if (keyword.value) params.keyword = keyword.value
    if (statusFilter.value) params.status = statusFilter.value
    const {data} = await taskApi.list(params)
    tasks.value = data.data; total.value = data.pagination.total
  } catch (error: any) {
    tasks.value = []
    total.value = 0
    errorMsg.value = error.response?.data?.detail || error.message || '获取历史任务失败'
    ElMessage.error(errorMsg.value)
  } finally { loading.value = false }
}

function viewTask(row: any) {
  store.setCurrentTask(row.task_id)
  router.push({ path: '/create-task', query: { taskId: row.task_id, restore: '1' } })
}
function viewResults(row: any) { store.setCurrentTask(row.task_id); router.push(`/results/${row.task_id}`) }

async function deleteOne(row: any) {
  try {
    await ElMessageBox.confirm(
      `确定清理任务「${row.task_name || row.task_id}」及其全部分析结果？此操作不可恢复。`,
      '清理任务与识别结果',
      { type:'warning', confirmButtonText:'确认清理', cancelButtonText:'取消' },
    )
    const { data } = await taskApi.delete(row.task_id)
    const resultCount = (data.deleted?.recognition_results || 0) + (data.deleted?.sorting_results || 0)
    if (store.currentTaskId === row.task_id) store.clearCurrentTask()
    ElMessage.success(`已清理任务及 ${resultCount} 条分析结果`)
    await fetchTasks()
  } catch (error: any) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error.response?.data?.detail || '清理失败')
  }
}

async function batchDelete() {
  try {
    const resultCount = selected.value.reduce((sum, row) => sum + (row.data_summary?.emitter_count || 0), 0)
    await ElMessageBox.confirm(
      `确定清理选中的 ${selected.value.length} 个任务及约 ${resultCount} 条识别结果？此操作不可恢复。`,
      '批量清理任务与结果',
      { type:'warning', confirmButtonText:'确认清理', cancelButtonText:'取消' },
    )
    const taskIds = selected.value.map(row => row.task_id)
    const { data } = await taskApi.batchDelete(taskIds)
    if (store.currentTaskId && taskIds.includes(store.currentTaskId)) store.clearCurrentTask()
    ElMessage.success(`已清理 ${data.deleted_count} 个任务及其分析结果`)
    selected.value = []
    await fetchTasks()
  } catch (error: any) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error.response?.data?.detail || '批量清理失败')
  }
}

onActivated(fetchTasks)
</script>

<style scoped>
.history-view h2 { margin:0;font-size:20px;color:#0F172A; }
.history-error { margin-top:12px; }
.search-bar { display:flex;align-items:center;margin-top:16px; }
.delete-tip { margin-top:12px; }
.result-count { display:block;font-size:12px;color:#64748B;line-height:20px; }
</style>
