<template>
  <div class="report-view">
    <h2>快报生成</h2>
    <div class="report-config-grid">
      <el-card class="report-config-card">
        <div class="sel-label">选择任务</div>
        <el-select v-model="selectedTaskId" filterable placeholder="请选择分析任务" style="width:100%;margin-top:6px" @change="fetchReports">
          <el-option v-for="t in tasks" :key="t.task_id" :label="t.task_id + ' ' + t.task_name" :value="t.task_id" />
        </el-select>
      </el-card>
      <el-card class="report-config-card">
        <div class="sel-label">选择模板</div>
        <el-select v-model="selectedTemplate" placeholder="请选择模板" style="width:100%;margin-top:6px">
          <el-option v-for="tpl in templates" :key="tpl.template_id" :label="tpl.template_name + (tpl.is_default ? '（默认）' : '')" :value="tpl.template_id" />
        </el-select>
      </el-card>
    </div>
    <el-card class="report-preview-card">
      <template #header>快报内容预览</template>
      <div class="report-preview-scroll">
        <el-alert
          v-if="previewLoaded && reportIssues.length"
          type="warning"
          show-icon
          :closable="false"
          title="当前快报存在不完整或缺失内容，系统仍可生成带缺失项说明的不完整快报。"
          style="margin-bottom:12px"
        />
        <ul v-if="reportIssues.length" class="issue-list">
          <li v-for="issue in reportIssues" :key="issue">{{ issue }}</li>
        </ul>
        <div v-if="!previewSections.length" class="preview-section">请选择已完成分析的任务查看快报预览。</div>
        <div v-for="section in previewSections" :key="section.title" class="preview-block">
          <div class="preview-title">{{ section.title }}</div>
          <div v-for="item in section.items" :key="item" class="preview-section">{{ item }}</div>
        </div>
      </div>
    </el-card>
    <div class="report-feedback">
      <div v-if="generatedMsg" class="gen-msg">{{ generatedMsg }}</div>
    </div>
    <div class="report-actions">
      <el-button data-test="generate-report" type="primary" :icon="Document" @click="generateReport" :loading="generating" :disabled="!selectedTaskId || previewLoading">
        生成 Word 快报
      </el-button>
      <el-button type="primary" plain :icon="Edit" @click="openReportEditor">
        下载前编辑
      </el-button>
      <el-button type="success" :icon="Download" @click="downloadReport">
        下载快报(Word)
      </el-button>
      <el-button data-test="browser-print" type="warning" :icon="Printer" @click="printReportAsPdf">
        浏览器打印
      </el-button>
    </div>

    <el-dialog v-model="reportEditVisible" title="编辑快报正文" width="860px">
      <el-alert
        type="info"
        show-icon
        :closable="false"
        title="保存后将覆盖当前待下载 Word 快报。表格可按“单元格 | 单元格”格式编辑；空行表示段落分隔。"
        style="margin-bottom:12px"
      />
      <el-input
        v-model="reportEditContent"
        type="textarea"
        :rows="22"
        resize="vertical"
        placeholder="请先生成快报后再编辑正文"
      />
      <template #footer>
        <el-button @click="reportEditVisible=false">取消</el-button>
        <el-button type="primary" :loading="savingReportEdit" @click="saveReportEditor">保存修改</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onActivated, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Document, Download, Edit, Printer } from '@element-plus/icons-vue'
import client from '@/api/client'
import { handleApiError } from '@/utils/error'

const route = useRoute()
const taskIdFromRoute = computed(() => route.params.taskId as string)

const tasks = ref<any[]>([])
const templates = ref<any[]>([])
const selectedTaskId = ref('')
const selectedTemplate = ref('template_default')
const generating = ref(false)
const generatedMsg = ref('')
const latestReportId = ref('')
const latestReportName = ref('')
const previewSections = ref<any[]>([])
const previewLoaded = ref(false)
const previewLoading = ref(false)
const canGenerate = ref(false)
const reportIssues = ref<string[]>([])
const reportEditVisible = ref(false)
const reportEditContent = ref('')
const savingReportEdit = ref(false)

async function fetchTasks() {
  try {
    const {data} = await client.get('/tasks', { params: { page_size: 100 } })
    tasks.value = data.data
    if (taskIdFromRoute.value && taskIdFromRoute.value !== 'new') {
      selectedTaskId.value = taskIdFromRoute.value
    } else if (!selectedTaskId.value && tasks.value.length) {
      selectedTaskId.value = tasks.value[0].task_id
    }
    await fetchReports()
  } catch (e) { handleApiError(e, '加载任务列表失败') }
}

async function fetchTemplates() {
  try {
    const {data} = await client.get('/report-templates')
    templates.value = data.templates
    const defaultTemplate = templates.value.find((tpl: any) => tpl.is_default)
    if (defaultTemplate) selectedTemplate.value = defaultTemplate.template_id
    else if (templates.value.length) selectedTemplate.value = templates.value[0].template_id
  } catch (e) { handleApiError(e, '加载模板列表失败') }
}

async function fetchReports() {
  if (!selectedTaskId.value) return
  latestReportId.value = ''
  latestReportName.value = ''
  await fetchPreview()
  try {
    const {data} = await client.get(`/tasks/${selectedTaskId.value}/reports`)
    if (data.reports && data.reports.length) {
      latestReportId.value = data.reports[0].report_id
      latestReportName.value = data.reports[0].report_name || ''
    }
  } catch (e) { handleApiError(e, '加载报告列表失败') }
}

async function fetchPreview() {
  if (!selectedTaskId.value) return
  previewLoading.value = true
  previewLoaded.value = false
  previewSections.value = []
  canGenerate.value = false
  reportIssues.value = []
  try {
    const {data} = await client.get(`/tasks/${selectedTaskId.value}/reports/preview`)
    previewSections.value = data.sections || []
    canGenerate.value = !!data.can_generate
    reportIssues.value = data.issues || []
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '快报预览加载失败')
  } finally {
    previewLoaded.value = true
    previewLoading.value = false
  }
}

async function generateReport() {
  if (!selectedTaskId.value) { ElMessage.warning('请先选择任务'); return }
  if (!previewLoaded.value && !previewLoading.value) {
    await fetchPreview()
  }
  generating.value = true
  generatedMsg.value = ''
  try {
    const {data} = await client.post(`/tasks/${selectedTaskId.value}/reports/generate`, {
      template_id: selectedTemplate.value,
      include_figures: true,
      include_tables: true,
    })
    latestReportId.value = data.report?.report_id || ''
    latestReportName.value = data.report?.report_name || ''
    reportIssues.value = data.issues || reportIssues.value
    generatedMsg.value = data.report?.report_name ? `${data.message || '报告已生成'}：${data.report.report_name}` : (data.message || '报告已生成')
    if (data.status === 'partial') {
      ElMessage.warning(data.message || '已输出不完整快报')
    } else {
      ElMessage.success('报告生成完成')
    }
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || e.response?.data?.error?.message || '生成失败，未能取得不完整快报')
  } finally { generating.value = false }
}

async function downloadReport() {
  if (!latestReportId.value) { ElMessage.warning('暂无报告可下载'); return }
  try {
    const {data} = await client.get(`/reports/${latestReportId.value}/download`, { responseType: 'blob' })
    const url = URL.createObjectURL(data)
    const link = document.createElement('a')
    link.href = url
    link.download = latestReportName.value || '侦察快报.docx'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '下载失败')
  }
}

async function openReportEditor() {
  if (!latestReportId.value) { ElMessage.warning('请先生成快报'); return }
  try {
    const { data } = await client.get(`/reports/${latestReportId.value}/editable`)
    reportEditContent.value = data.content || ''
    reportEditVisible.value = true
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '快报内容加载失败')
  }
}

async function saveReportEditor() {
  if (!latestReportId.value) return
  if (!reportEditContent.value.trim()) {
    ElMessage.warning('快报正文不能为空')
    return
  }
  savingReportEdit.value = true
  try {
    await client.put(`/reports/${latestReportId.value}/editable`, { content: reportEditContent.value })
    ElMessage.success('快报修改已保存，可继续下载')
    reportEditVisible.value = false
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '快报保存失败')
  } finally {
    savingReportEdit.value = false
  }
}

async function printReportAsPdf() {
  if (!latestReportId.value) { ElMessage.warning('请先生成快报'); return }
  // 必须在点击事件的同步阶段开窗，否则 await 后会丢失用户激活并被弹窗策略拦截。
  const w = window.open('', '_blank')
  if (!w) { ElMessage.error('浏览器拦截了新窗口，请允许弹窗后重试'); return }
  w.opener = null
  // 用带 JWT 的请求拉 HTML，再写入已同步打开的窗口，避免直接 window.open 接口导致 401。
  try {
    const {data} = await client.get(`/reports/${latestReportId.value}/print`, { responseType: 'text' })
    const blob = new Blob([data], { type: 'text/html' })
    w.location.href = URL.createObjectURL(blob)
  } catch (e: any) {
    w.close()
    ElMessage.error(e.response?.data?.detail || '打印页打开失败')
  }
}

function loadData() { fetchTasks(); fetchTemplates() }

watch(taskIdFromRoute, () => { if (taskIdFromRoute.value) loadData() })
onActivated(() => { if (taskIdFromRoute.value) loadData() })
loadData()
</script>

<style scoped>
.report-view {
  height: 100%;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.report-view > h2 { flex: 0 0 auto; margin: 0; font-size:20px;color:#0F172A; }
.report-config-grid {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.report-preview-card {
  flex: 1 1 0;
  min-height: 160px;
  overflow: hidden;
}
.report-preview-card :deep(.el-card__body) {
  height: 100%;
  min-height: 0;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
}
.report-preview-scroll {
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
}
.report-feedback {
  flex: 0 1 auto;
  min-height: 0;
  max-height: min(22vh, 180px);
  overflow-y: auto;
}
.report-actions {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}
.sel-label { font-size:13px;color:#64748B; }
.preview-block { margin-bottom:12px; }
.preview-title { font-weight:600;color:#0F172A;margin:6px 0; }
.preview-section { font-size:14px;color:#0F172A;padding:4px 0; }
.issue-list { margin:0 0 12px 18px;color:#B45309;font-size:13px;line-height:1.8; }
.gen-msg { text-align:center;margin-top:12px;color:#2563EB;font-size:14px; }
@media (max-width: 900px) {
  .report-config-grid { grid-template-columns: 1fr; }
}
</style>
