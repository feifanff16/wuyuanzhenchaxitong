<template>
  <div class="training-page">
    <section class="training-header">
      <div>
        <h2>识别模型训练</h2>
        <p>面向辐射源识别模型的训练任务配置与模型版本管理。</p>
      </div>
      <el-tag type="success" effect="plain">本机训练</el-tag>
    </section>

    <section class="training-layout">
      <div class="training-main">
        <section class="panel">
          <div class="panel-head">
            <h3>训练配置</h3>
            <el-tag size="small" type="info">Recognition</el-tag>
          </div>

          <el-form label-position="top" class="training-form">
            <div class="form-grid">
              <el-form-item label="训练任务名称">
                <el-input v-model="form.jobName" placeholder="请输入训练任务名称" />
              </el-form-item>
              <el-form-item label="识别算法">
                <el-select v-model="form.algorithmId" placeholder="请选择识别算法">
                  <el-option label="中山识别模型" value="zhongshan_recognition_v1" />
                  <el-option label="西电 CNN-Transformer 识别模型" value="xidian_cnn_transformer_identify" />
                  <el-option label="成电 1 识别模型" value="chengdian1_recognition_v1" />
                </el-select>
              </el-form-item>
              <el-form-item label="模型名称">
                <el-input v-model="form.modelName" placeholder="例如：recognition_model_v2" />
              </el-form-item>
            </div>

            <div class="param-grid">
              <el-form-item label="训练轮数">
                <el-input-number v-model="form.epochs" :min="1" :max="500" controls-position="right" />
              </el-form-item>
              <el-form-item label="批大小">
                <el-input-number v-model="form.batchSize" :min="1" :max="512" controls-position="right" />
              </el-form-item>
              <el-form-item label="学习率">
                <el-input-number v-model="form.learningRate" :min="0.000001" :max="1" :step="0.0001" :precision="6" controls-position="right" />
              </el-form-item>
              <el-form-item label="早停轮数">
                <el-input-number v-model="form.patience" :min="0" :max="100" controls-position="right" />
              </el-form-item>
              <el-form-item label="训练设备">
                <el-select v-model="form.device">
                  <el-option label="显卡 CUDA" value="cuda" />
                  <el-option label="CPU" value="cpu" />
                </el-select>
              </el-form-item>
            </div>
          </el-form>
        </section>

        <section class="panel">
          <div class="panel-head">
            <h3>训练数据</h3>
            <span class="file-count">训练 {{ trainFiles.length }} / 测试 {{ testFiles.length }}</span>
          </div>
          <div class="dataset-grid">
            <div class="dataset-panel">
              <h4>训练集</h4>
              <div class="upload-pair">
                <el-upload
                  drag
                  multiple
                  :auto-upload="false"
                  accept=".csv"
                  :on-change="handleTrainDatasetChange"
                  :on-remove="handleTrainDatasetRemove"
                >
                  <el-icon class="upload-icon"><Upload /></el-icon>
                  <div class="upload-text">选择CSV文件</div>
                </el-upload>
                <el-upload
                  drag
                  multiple
                  :auto-upload="false"
                  accept=".csv"
                  directory
                  webkitdirectory
                  :on-change="handleTrainDatasetChange"
                  :on-remove="handleTrainDatasetRemove"
                >
                  <el-icon class="upload-icon"><FolderOpened /></el-icon>
                  <div class="upload-text">选择文件夹</div>
                </el-upload>
              </div>
            </div>
            <div class="dataset-panel">
              <h4>测试集</h4>
              <div class="upload-pair">
                <el-upload
                  drag
                  multiple
                  :auto-upload="false"
                  accept=".csv"
                  :on-change="handleTestDatasetChange"
                  :on-remove="handleTestDatasetRemove"
                >
                  <el-icon class="upload-icon"><Upload /></el-icon>
                  <div class="upload-text">选择CSV文件</div>
                </el-upload>
                <el-upload
                  drag
                  multiple
                  :auto-upload="false"
                  accept=".csv"
                  directory
                  webkitdirectory
                  :on-change="handleTestDatasetChange"
                  :on-remove="handleTestDatasetRemove"
                >
                  <el-icon class="upload-icon"><FolderOpened /></el-icon>
                  <div class="upload-text">选择文件夹</div>
                </el-upload>
              </div>
            </div>
          </div>
          <div class="upload-tip">支持选择多个 CSV 或整个文件夹；文件名建议使用 PDW_receiver*.csv 或 PDWnew_receiver*.csv。</div>
        </section>

        <section class="panel">
          <div class="panel-head">
            <h3>训练进度</h3>
            <el-tag :type="statusTagType" size="small">{{ statusText }}</el-tag>
          </div>
          <el-progress :percentage="progress" :status="progressStatus" />
          <div class="log-box">
            <div v-for="line in logs" :key="line" class="log-line">{{ line }}</div>
          </div>
        </section>
      </div>

      <aside class="training-side">
        <section class="panel side-panel">
          <h3>任务摘要</h3>
          <div class="summary-row">
            <span>算法</span>
            <strong>{{ currentAlgorithmLabel }}</strong>
          </div>
          <div class="summary-row">
            <span>Epoch</span>
            <strong>{{ form.epochs }}</strong>
          </div>
          <div class="summary-row">
            <span>训练集</span>
            <strong>{{ trainFiles.length }} 个</strong>
          </div>
          <div class="summary-row">
            <span>测试集</span>
            <strong>{{ testFiles.length }} 个</strong>
          </div>
          <div class="summary-row">
            <span>Batch</span>
            <strong>{{ form.batchSize }}</strong>
          </div>
          <div class="action-stack">
            <el-button type="primary" :icon="VideoPlay" :loading="running" @click="startTraining">开始训练</el-button>
            <el-button :icon="Finished" :loading="running" @click="validateCurrentModel">验证当前模型</el-button>
            <el-button v-if="currentJobId && running" type="danger" @click="cancelTraining">取消训练</el-button>
            <el-button :icon="Document" @click="saveDraft">保存草稿</el-button>
          </div>
        </section>

        <section class="panel side-panel">
          <h3>效果对比</h3>
          <div class="compare-box">
            <div class="compare-row">
              <span>当前模型</span>
              <strong>{{ formatPercentValue(comparison.currentAccuracy) }}</strong>
            </div>
            <div class="compare-row">
              <span>新训练模型</span>
              <strong>{{ formatPercentValue(comparison.trainedAccuracy) }}</strong>
            </div>
            <div class="compare-row">
              <span>变化</span>
              <strong :class="comparison.deltaAccuracy !== null && comparison.deltaAccuracy >= 0 ? 'positive' : 'negative'">{{ formatDelta(comparison.deltaAccuracy) }}</strong>
            </div>
            <div class="compare-row">
              <span>测试脉冲</span>
              <strong>{{ comparison.totalPulses || '--' }}</strong>
            </div>
            <div class="compare-note">{{ comparison.note }}</div>
          </div>
        </section>

        <section class="panel side-panel">
          <h3>模型版本</h3>
          <el-table :data="modelVersions" height="220" empty-text="暂无模型版本">
            <el-table-column prop="version" label="版本" min-width="80" />
            <el-table-column prop="model_name" label="模型" min-width="120" show-overflow-tooltip />
            <el-table-column label="状态" min-width="90">
              <template #default="scope">
                <el-tag :type="scope.row.is_active ? 'success' : 'info'" size="small">
                  {{ scope.row.is_active ? '当前' : '未启用' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="保存" min-width="150">
              <template #default="scope">
                <div class="model-actions">
                  <el-button size="small" @click="saveModel(scope.row, 'clone_algorithm')">另存</el-button>
                  <el-button size="small" type="warning" @click="saveModel(scope.row, 'overwrite_algorithm')">覆盖</el-button>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </section>
      </aside>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Document, Finished, FolderOpened, Upload, VideoPlay } from '@element-plus/icons-vue'
import client from '@/api/client'

const form = reactive({
  jobName: '识别模型训练任务',
  algorithmId: 'zhongshan_recognition_v1',
  modelName: 'recognition_model_v2',
  epochs: 50,
  batchSize: 32,
  learningRate: 0.001,
  patience: 10,
  device: 'cuda',
})

const trainFileNames = ref<string[]>([])
const testFileNames = ref<string[]>([])
const trainFiles = ref<File[]>([])
const testFiles = ref<File[]>([])
const progress = ref(0)
const statusText = ref('待配置')
const running = ref(false)
const currentJobId = ref('')
let pollTimer: ReturnType<typeof setInterval> | undefined
const logs = ref<string[]>([
  '等待选择训练数据和训练参数。',
  '训练启动后，将在此显示后端训练日志。',
])
const modelVersions = ref<any[]>([])
const comparison = reactive({
  currentAccuracy: null as number | null,
  trainedAccuracy: null as number | null,
  deltaAccuracy: null as number | null,
  totalPulses: 0,
  note: '上传测试集后，后续评估接口会用同一测试集对比当前模型和新模型。',
})

function resetComparison(note = comparison.note) {
  comparison.currentAccuracy = null
  comparison.trainedAccuracy = null
  comparison.deltaAccuracy = null
  comparison.totalPulses = 0
  comparison.note = note
}

function uploadFileKey(file: File) {
  return (file as any).webkitRelativePath || file.name
}

const algorithmLabels: Record<string, string> = {
  zhongshan_recognition_v1: '中山识别模型',
  xidian_cnn_transformer_identify: '西电 CNN-Transformer 识别模型',
  chengdian1_recognition_v1: '成电 1 识别模型',
}

const currentAlgorithmLabel = computed(() => algorithmLabels[form.algorithmId] || form.algorithmId)
const statusTagType = computed(() => running.value ? 'warning' : progress.value >= 100 ? 'success' : 'info')
const progressStatus = computed(() => progress.value >= 100 ? 'success' : undefined)

function handleTrainDatasetChange(uploadFile: any) {
  addDatasetFile(uploadFile, trainFileNames, trainFiles)
}

function handleTrainDatasetRemove(uploadFile: any) {
  removeDatasetFile(uploadFile, trainFileNames, trainFiles)
}

function handleTestDatasetChange(uploadFile: any) {
  addDatasetFile(uploadFile, testFileNames, testFiles)
}

function handleTestDatasetRemove(uploadFile: any) {
  removeDatasetFile(uploadFile, testFileNames, testFiles)
}

function addDatasetFile(uploadFile: any, namesRef: typeof trainFileNames, filesRef: typeof trainFiles) {
  const raw = uploadFile?.raw as File | undefined
  const name = raw ? uploadFileKey(raw) : uploadFile?.name
  if (name && !namesRef.value.includes(name)) namesRef.value.push(name)
  if (raw && !filesRef.value.some(file => uploadFileKey(file) === name)) filesRef.value.push(raw)
}

function removeDatasetFile(uploadFile: any, namesRef: typeof trainFileNames, filesRef: typeof trainFiles) {
  const raw = uploadFile?.raw as File | undefined
  const name = raw ? uploadFileKey(raw) : uploadFile?.name
  namesRef.value = namesRef.value.filter(item => item !== name)
  filesRef.value = filesRef.value.filter(item => uploadFileKey(item) !== name)
}

async function startTraining() {
  if (!trainFiles.value.length) {
    ElMessage.warning('请先选择训练集文件。')
    return
  }
  running.value = true
  resetComparison('训练完成后，将使用同一测试集对比当前模型和新训练模型。')
  progress.value = 1
  statusText.value = '创建训练任务'
  logs.value = ['正在创建训练任务...']
  try {
    const payload = {
      job_name: form.jobName,
      algorithm_id: form.algorithmId,
      model_name: form.modelName,
      params: {
        epochs: form.epochs,
        batch_size: form.batchSize,
        learning_rate: form.learningRate,
        patience: form.patience,
        device: form.device,
      },
    }
    const createResp = await client.post('/recognition-training/jobs', payload)
    currentJobId.value = createResp.data.job.job_id

    const body = new FormData()
    body.append('dataset_type', 'train')
    trainFiles.value.forEach(file => body.append('files', file, uploadFileKey(file).replace(/[\\/]+/g, '__')))
    statusText.value = '上传训练数据'
    await client.post(`/recognition-training/jobs/${currentJobId.value}/upload-dataset`, body, { timeout: 120000 })

    if (testFiles.value.length) {
      const testBody = new FormData()
      testBody.append('dataset_type', 'test')
      testFiles.value.forEach(file => testBody.append('files', file, uploadFileKey(file).replace(/[\\/]+/g, '__')))
      statusText.value = '上传测试数据'
      await client.post(`/recognition-training/jobs/${currentJobId.value}/upload-dataset`, testBody, { timeout: 120000 })
    }

    statusText.value = '提交训练'
    await client.post(`/recognition-training/jobs/${currentJobId.value}/start`, {}, { timeout: 60000 })
    ElMessage.success('训练任务已提交')
    startPolling()
  } catch (error: any) {
    running.value = false
    progress.value = 100
    statusText.value = '提交失败'
    logs.value = [error.response?.data?.detail || error.message || '训练任务提交失败']
    ElMessage.error(logs.value[0])
  }
}

async function validateCurrentModel() {
  if (!testFiles.value.length) {
    ElMessage.warning('请先选择测试集文件。')
    return
  }
  running.value = true
  resetComparison('正在验证当前模型性能。')
  progress.value = 1
  statusText.value = '创建验证任务'
  logs.value = ['正在创建当前模型验证任务...']
  try {
    const payload = {
      job_name: `${form.jobName}-当前模型验证`,
      algorithm_id: form.algorithmId,
      model_name: form.modelName,
      params: {
        seq_len: 512,
        device: 'cpu',
      },
    }
    const createResp = await client.post('/recognition-training/jobs', payload)
    currentJobId.value = createResp.data.job.job_id

    const testBody = new FormData()
    testBody.append('dataset_type', 'test')
    testFiles.value.forEach(file => testBody.append('files', file, uploadFileKey(file).replace(/[\\/]+/g, '__')))
    statusText.value = '上传测试数据'
    await client.post(`/recognition-training/jobs/${currentJobId.value}/upload-dataset`, testBody, { timeout: 120000 })

    statusText.value = '提交验证'
    await client.post(`/recognition-training/jobs/${currentJobId.value}/validate-current`, {}, { timeout: 60000 })
    ElMessage.success('当前模型验证任务已提交')
    startPolling()
  } catch (error: any) {
    running.value = false
    progress.value = 100
    statusText.value = '提交失败'
    logs.value = [error.response?.data?.detail || error.message || '当前模型验证任务提交失败']
    ElMessage.error(logs.value[0])
  }
}

async function cancelTraining() {
  if (!currentJobId.value) return
  await client.post(`/recognition-training/jobs/${currentJobId.value}/cancel`)
  running.value = false
  statusText.value = '已取消'
  progress.value = 100
  stopPolling()
}

function saveDraft() {
  ElMessage.success('训练配置已保留在当前页面。')
}

function startPolling() {
  stopPolling()
  pollTimer = setInterval(() => { void refreshCurrentJob() }, 1200)
  void refreshCurrentJob()
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = undefined
  }
}

async function refreshCurrentJob() {
  if (!currentJobId.value) return
  const [{ data: jobData }, { data: logData }] = await Promise.all([
    client.get(`/recognition-training/jobs/${currentJobId.value}`),
    client.get(`/recognition-training/jobs/${currentJobId.value}/logs`),
  ])
  const job = jobData.job
  progress.value = job.progress || 0
  statusText.value = statusLabel(job.status)
  logs.value = logData.log ? logData.log.split(/\r?\n/).filter(Boolean).slice(-120) : ['等待训练日志...']
  if (['success', 'failed', 'cancelled'].includes(job.status)) {
    running.value = false
    stopPolling()
    await fetchModels()
    const isValidation = !job.metrics?.evaluation?.trained_model
    if (job.status === 'success') ElMessage.success(isValidation ? '当前模型验证完成' : '训练完成')
    if (job.status === 'failed') ElMessage.error(job.error_message || (isValidation ? '验证失败' : '训练失败'))
    const evaluation = job.metrics?.evaluation
    if (evaluation) {
      comparison.currentAccuracy = evaluation.current_model?.accuracy ?? null
      comparison.trainedAccuracy = evaluation.trained_model?.accuracy ?? null
      comparison.deltaAccuracy = evaluation.delta_accuracy ?? null
      comparison.totalPulses = evaluation.trained_model?.total_pulses || evaluation.current_model?.total_pulses || 0
      comparison.note = evaluation.message || comparison.note
    }
  }
}

async function fetchModels() {
  const { data } = await client.get('/recognition-training/models')
  modelVersions.value = data.models || []
}

function algorithmIdFromModel(model: any) {
  const base = `${model.algorithm_id || 'recognition'}_${model.model_name || 'model'}_${model.version || Date.now()}`
  return base.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 64)
}

async function saveModel(model: any, mode: 'clone_algorithm' | 'overwrite_algorithm') {
  const payload: Record<string, any> = { mode }
  if (mode === 'clone_algorithm') {
    payload.algorithm_id = algorithmIdFromModel(model)
    payload.algorithm_name = `${model.model_name}（训练模型）`
  }
  try {
    const { data } = await client.post(`/recognition-training/models/${model.model_id}/save`, payload, { timeout: 120000 })
    ElMessage.success(data.message || '模型已保存')
    await fetchModels()
  } catch (error: any) {
    ElMessage.error(error.response?.data?.detail || error.message || '模型保存失败')
  }
}

function statusLabel(status: string) {
  return ({
    created: '待上传',
    data_uploaded: '已上传数据',
    queued: '排队中',
    running: '训练中',
    success: '训练完成',
    failed: '训练失败',
    cancelled: '已取消',
  } as Record<string, string>)[status] || status
}

function formatPercentValue(value: number | null) {
  return typeof value === 'number' && Number.isFinite(value) ? `${(value * 100).toFixed(2)}%` : '--'
}

function formatDelta(value: number | null) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--'
  const sign = value > 0 ? '+' : ''
  return `${sign}${(value * 100).toFixed(2)}%`
}

onMounted(() => { void fetchModels() })
onBeforeUnmount(() => { stopPolling() })
</script>

<style scoped>
.training-page { display:flex; flex-direction:column; gap:16px; min-width:0; }
.training-header { display:flex; align-items:center; justify-content:space-between; gap:16px; padding:18px 20px; background:#fff; border:1px solid #E2E8F0; border-radius:8px; }
.training-header h2 { margin:0; font-size:20px; color:#0F172A; }
.training-header p { margin:6px 0 0; color:#64748B; font-size:13px; }
.training-layout { display:grid; grid-template-columns:minmax(0, 1fr) 320px; gap:16px; align-items:start; }
.training-main { display:flex; flex-direction:column; gap:16px; min-width:0; }
.training-side { display:flex; flex-direction:column; gap:16px; min-width:0; }
.panel { background:#fff; border:1px solid #E2E8F0; border-radius:8px; padding:16px; min-width:0; }
.panel h3 { margin:0; font-size:15px; color:#0F172A; }
.panel-head { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:14px; }
.training-form :deep(.el-form-item) { margin-bottom:14px; }
.form-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:0 16px; }
.param-grid { display:grid; grid-template-columns:repeat(4, minmax(0, 1fr)); gap:0 12px; }
.file-count { color:#64748B; font-size:13px; }
.dataset-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:12px; }
.dataset-panel { min-width:0; }
.dataset-panel h4 { margin:0 0 8px; color:#334155; font-size:13px; }
.upload-pair { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:8px; }
.upload-pair :deep(.el-upload-dragger) { padding:14px 10px; }
.upload-icon { font-size:30px; color:#2563EB; }
.upload-text { color:#334155; font-size:14px; font-weight:600; }
.upload-tip { color:#64748B; font-size:12px; line-height:1.5; }
.log-box { margin-top:12px; min-height:130px; max-height:180px; overflow:auto; padding:12px; background:#0F172A; border-radius:8px; color:#D1E7FF; font-family:Consolas, monospace; font-size:12px; line-height:1.7; }
.log-line { white-space:pre-wrap; }
.side-panel { display:flex; flex-direction:column; gap:12px; }
.summary-row { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:9px 0; border-bottom:1px solid #E2E8F0; color:#64748B; font-size:13px; }
.summary-row strong { color:#0F172A; font-weight:600; text-align:right; }
.compare-box { display:flex; flex-direction:column; gap:8px; }
.compare-row { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:8px 0; border-bottom:1px solid #E2E8F0; color:#64748B; font-size:13px; }
.compare-row strong { color:#0F172A; font-weight:600; text-align:right; }
.compare-row strong.positive { color:#16A34A; }
.compare-row strong.negative { color:#DC2626; }
.compare-note { color:#64748B; font-size:12px; line-height:1.5; }
.action-stack { display:flex; flex-direction:column; gap:8px; margin-top:4px; }
.action-stack :deep(.el-button) { width:100%; margin-left:0; }
.model-actions { display:flex; gap:6px; flex-wrap:wrap; }
.model-actions :deep(.el-button) { margin-left:0; }
@media (max-width:1000px) {
  .training-layout { grid-template-columns:1fr; }
  .form-grid, .param-grid, .dataset-grid { grid-template-columns:1fr; }
}
@media (max-width:640px) {
  .upload-pair { grid-template-columns:1fr; }
}
</style>
