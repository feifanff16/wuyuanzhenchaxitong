<template>
  <div class="radar-library-page">
    <header class="page-header">
      <div>
        <h1>雷达型号库</h1>
        <p>维护识别算法使用的标准型号、平台分类与统计特征。</p>
      </div>
      <div class="version-summary" v-if="publishedVersion">
        <span class="status-badge published">当前发布版本 v{{ publishedVersion.version_no }}</span>
        <span>{{ publishedVersion.model_count }} 个型号</span>
        <span>{{ publishedVersion.source_row_count.toLocaleString() }} 条真值数据</span>
      </div>
    </header>

    <section class="toolbar-card">
      <div class="version-picker">
        <label for="radar-version">查看版本</label>
        <select id="radar-version" data-testid="version-select" :value="selectedVersionId" @change="changeVersion">
          <option v-for="version in versions" :key="version.version_id" :value="version.version_id">
            v{{ version.version_no }} · {{ statusLabel(version.status) }} · {{ version.model_count }} 型号
          </option>
        </select>
        <span v-if="selectedVersion" class="status-badge" :class="selectedVersion.status">
          {{ statusLabel(selectedVersion.status) }}
        </span>
      </div>
      <div class="admin-actions" v-if="isAdmin">
        <button data-testid="create-draft" class="btn secondary" :disabled="hasDraft || loading" @click="createDraft">
          从当前版本创建草稿
        </button>
        <label class="btn secondary file-button" :class="{ disabled: hasDraft || loading }">
          导入真值 CSV
          <input type="file" accept=".csv,text/csv" :disabled="hasDraft || loading" @change="importCsv" />
        </label>
        <button v-if="selectedVersion?.status === 'draft'" data-testid="publish" class="btn primary" :disabled="loading" @click="publishDraft">
          发布此草稿
        </button>
        <button v-if="selectedVersion?.status === 'draft'" class="btn danger" :disabled="loading" @click="discardDraft">
          放弃草稿
        </button>
      </div>
    </section>

    <section v-if="selectedVersion" class="source-card">
      <div><span>数据来源</span><strong>{{ selectedVersion.source_filename || '人工维护' }}</strong></div>
      <div><span>数据行数</span><strong>{{ selectedVersion.source_row_count.toLocaleString() }}</strong></div>
      <div><span>型号数量</span><strong>{{ selectedVersion.model_count }}</strong></div>
      <div><span>创建时间</span><strong>{{ formatTime(selectedVersion.created_at) }}</strong></div>
      <div class="export-actions">
        <button class="link-button" @click="downloadExport('labels')">下载标签映射</button>
        <button class="link-button" @click="downloadExport('summary')">下载算法汇总</button>
        <button class="link-button" @click="downloadExport('modes')">下载模式兼容表</button>
      </div>
    </section>

    <section class="filters">
      <input data-testid="keyword" v-model.trim="filters.keyword" placeholder="搜索 RadarID 或型号名称" @keyup.enter="fetchModels" />
      <select v-model="filters.platform_type">
        <option value="">全部平台</option>
        <option value="地基">地基</option>
        <option value="舰载">舰载</option>
        <option value="机载">机载</option>
        <option value="其他">其他</option>
      </select>
      <select v-model="filters.enabled">
        <option value="">全部状态</option>
        <option value="true">启用</option>
        <option value="false">停用</option>
      </select>
      <button data-testid="search" class="btn primary" @click="fetchModels">查询</button>
      <button class="btn ghost" @click="resetFilters">重置</button>
    </section>

    <div class="content-grid">
      <section class="model-list-card">
        <div class="table-header">
          <span>ID</span><span>正式标签</span><span>平台</span><span>样本数</span><span>状态</span>
        </div>
        <button
          v-for="model in models"
          :key="model.entry_id"
          class="model-row"
          :class="{ active: activeModel?.radar_id === model.radar_id }"
          @click="selectModel(model)"
        >
          <span class="radar-id">{{ model.radar_id }}</span>
          <span class="model-name"><strong>{{ model.display_name }}</strong><small v-if="model.display_name !== model.canonical_name">{{ model.canonical_name }}</small></span>
          <span>{{ model.platform_type }}</span>
          <span>{{ model.sample_count.toLocaleString() }}</span>
          <span><i class="state-dot" :class="{ off: !model.is_enabled }" />{{ model.is_enabled ? '启用' : '停用' }}</span>
        </button>
        <div v-if="!loading && !models.length" class="empty-state">当前条件下没有型号记录</div>
        <div v-if="loading" class="empty-state">正在加载型号库……</div>
      </section>

      <aside v-if="activeModel" class="model-detail">
        <div class="detail-title">
          <div><span>RadarID {{ activeModel.radar_id }}</span><h2>{{ activeModel.display_name }}</h2></div>
          <button class="close-button" @click="activeModel = null">×</button>
        </div>
        <dl class="identity-grid">
          <div><dt>正式标签</dt><dd>{{ activeModel.canonical_name }}</dd></div>
          <div><dt>平台类型</dt><dd>{{ activeModel.platform_type }}</dd></div>
          <div><dt>型号序号</dt><dd>{{ activeModel.model_no ?? '—' }}</dd></div>
          <div><dt>样本数量</dt><dd>{{ activeModel.sample_count.toLocaleString() }}</dd></div>
        </dl>
        <h3>统计特征</h3>
        <div class="feature-table">
          <div class="feature-head"><span>参数</span><span>最小</span><span>P05</span><span>中位</span><span>P95</span><span>最大</span></div>
          <div v-for="(profile, key) in activeModel.features" :key="key" class="feature-row">
            <span>{{ featureLabel(key) }}</span>
            <span>{{ formatNumber(profile.min) }}</span>
            <span>{{ formatNumber(profile.p05) }}</span>
            <span>{{ formatNumber(profile.median) }}</span>
            <span>{{ formatNumber(profile.p95) }}</span>
            <span>{{ formatNumber(profile.max) }}</span>
          </div>
        </div>
        <div v-if="isAdmin && selectedVersion?.status === 'draft'" class="draft-editor">
          <h3>草稿维护</h3>
          <label>显示名称<input v-model.trim="editForm.display_name" /></label>
          <label>平台类型
            <select v-model="editForm.platform_type"><option v-for="item in ['地基','舰载','机载','其他']" :key="item">{{ item }}</option></select>
          </label>
          <label class="enabled-toggle">
            <input data-testid="model-enabled" v-model="editForm.is_enabled" type="checkbox" />
            启用此型号
          </label>
          <h3>特征统计维护</h3>
          <div class="feature-editor" v-for="key in editableFeatureKeys" :key="key">
            <strong>{{ featureLabel(key) }}</strong>
            <div class="feature-input-grid">
              <label v-for="stat in editableStatKeys" :key="stat">
                {{ statLabel(stat) }}
                <input
                  v-model.number="editForm.features[key][stat]"
                  type="number"
                  step="any"
                  :data-testid="`feature-${key}-${stat}`"
                />
              </label>
            </div>
            <label>
              8个分位支撑点（逗号分隔）
              <input v-model.trim="editForm.features[key].supportText" />
            </label>
          </div>
          <label>备注<textarea v-model="editForm.remark" rows="3" /></label>
          <div class="editor-actions">
            <button data-testid="save-model" class="btn primary" @click="saveModel">保存修改</button>
            <button v-if="activeModel.is_enabled" class="btn danger" @click="disableModel">停用型号</button>
          </div>
        </div>
        <p v-if="activeModel.remark" class="remark">备注：{{ activeModel.remark }}</p>
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onActivated, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import client from '@/api/client'
import { useAppStore } from '@/stores/app'

interface LibraryVersion {
  version_id: string
  version_no: number
  status: 'draft' | 'published' | 'archived'
  source_filename?: string
  source_path?: string
  source_sha256?: string
  source_row_count: number
  model_count: number
  created_at: string
  published_at?: string
}

interface RadarModel {
  entry_id: string
  version_id: string
  radar_id: number
  canonical_name: string
  display_name: string
  platform_type: string
  model_no?: number
  sample_count: number
  features: Record<string, Record<string, any>>
  is_enabled: boolean
  remark?: string | null
}

type FeatureKey = 'rf_MHz' | 'pw_us' | 'doa_deg' | 'pa_dBm' | 'pri_us'
type StatKey = 'min' | 'p05' | 'median' | 'p95' | 'max'
interface EditableFeature {
  unit: string
  min: number | null
  p05: number | null
  median: number | null
  p95: number | null
  max: number | null
  supportText: string
}

const editableFeatureKeys: FeatureKey[] = ['rf_MHz', 'pw_us', 'doa_deg', 'pa_dBm', 'pri_us']
const editableStatKeys: StatKey[] = ['min', 'p05', 'median', 'p95', 'max']
const featureUnits: Record<FeatureKey, string> = {
  rf_MHz: 'MHz', pw_us: 'us', doa_deg: 'deg', pa_dBm: 'dBm', pri_us: 'us',
}

function emptyEditableFeature(key: FeatureKey): EditableFeature {
  return { unit: featureUnits[key], min: null, p05: null, median: null, p95: null, max: null, supportText: '' }
}

const store = useAppStore()
const isAdmin = computed(() => store.currentUser?.role === 'admin')
const versions = ref<LibraryVersion[]>([])
const selectedVersionId = ref('')
const models = ref<RadarModel[]>([])
const activeModel = ref<RadarModel | null>(null)
const loading = ref(false)
const filters = reactive({ keyword: '', platform_type: '', enabled: '' })
const editForm = reactive({
  display_name: '',
  platform_type: '其他',
  remark: '',
  is_enabled: true,
  features: Object.fromEntries(
    editableFeatureKeys.map(key => [key, emptyEditableFeature(key)]),
  ) as Record<FeatureKey, EditableFeature>,
})

const publishedVersion = computed(() => versions.value.find(item => item.status === 'published'))
const selectedVersion = computed(() => versions.value.find(item => item.version_id === selectedVersionId.value))
const hasDraft = computed(() => versions.value.some(item => item.status === 'draft'))

function statusLabel(status: string) {
  return ({ draft: '未发布草稿', published: '当前发布', archived: '历史归档' } as Record<string, string>)[status] || status
}

function formatTime(value?: string) {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '—'
}

function featureLabel(key: string) {
  return ({ rf_MHz: 'RF (MHz)', pw_us: 'PW (μs)', doa_deg: 'DOA (°)', pa_dBm: 'PA (dBm)', pri_us: 'PRI (μs)' } as Record<string, string>)[key] || key
}

function statLabel(key: StatKey) {
  return ({ min: '最小', p05: 'P05', median: '中位', p95: 'P95', max: '最大' } as Record<StatKey, string>)[key]
}

function formatNumber(value: unknown) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  if (Math.abs(number) >= 1000) return number.toFixed(2)
  return number.toFixed(4).replace(/0+$/, '').replace(/\.$/, '')
}

async function loadVersions(preferredId = '') {
  loading.value = true
  try {
    const [{ data: versionRows }, currentResponse] = await Promise.all([
      client.get('/radar-library/versions'),
      client.get('/radar-library/current').catch(() => ({ data: null })),
    ])
    versions.value = versionRows || []
    const preferred = versions.value.find(item => item.version_id === preferredId)
    selectedVersionId.value = preferred?.version_id || currentResponse.data?.version_id || versions.value[0]?.version_id || ''
    activeModel.value = null
    await fetchModels()
  } catch (error: any) {
    ElMessage.error(error.response?.data?.detail || '加载雷达型号库失败')
  } finally {
    loading.value = false
  }
}

async function fetchModels() {
  if (!selectedVersionId.value) { models.value = []; return }
  loading.value = true
  try {
    const params: Record<string, any> = { page: 1, page_size: 100 }
    if (filters.keyword) params.keyword = filters.keyword
    if (filters.platform_type) params.platform_type = filters.platform_type
    if (filters.enabled) params.enabled = filters.enabled === 'true'
    const { data } = await client.get(`/radar-library/versions/${selectedVersionId.value}/models`, { params })
    models.value = data.data || []
  } catch (error: any) {
    ElMessage.error(error.response?.data?.detail || '加载型号列表失败')
  } finally {
    loading.value = false
  }
}

async function changeVersion(event: Event) {
  selectedVersionId.value = (event.target as HTMLSelectElement).value
  activeModel.value = null
  await fetchModels()
}

function selectModel(model: RadarModel) {
  activeModel.value = model
  editForm.display_name = model.display_name
  editForm.platform_type = model.platform_type
  editForm.remark = model.remark || ''
  editForm.is_enabled = model.is_enabled
  for (const key of editableFeatureKeys) {
    const profile = model.features[key] || {}
    editForm.features[key] = {
      unit: profile.unit || featureUnits[key],
      min: profile.min ?? null,
      p05: profile.p05 ?? null,
      median: profile.median ?? null,
      p95: profile.p95 ?? null,
      max: profile.max ?? null,
      supportText: Array.isArray(profile.support) ? profile.support.join(', ') : '',
    }
  }
}

function numberOrNull(value: number | string | null): number | null {
  if (value === null || value === '') return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function featurePayload() {
  return Object.fromEntries(editableFeatureKeys.map(key => {
    const profile = editForm.features[key]
    return [key, {
      unit: profile.unit,
      min: numberOrNull(profile.min),
      p05: numberOrNull(profile.p05),
      median: numberOrNull(profile.median),
      p95: numberOrNull(profile.p95),
      max: numberOrNull(profile.max),
      support: profile.supportText
        ? profile.supportText.split(',').map(value => Number(value.trim()))
        : [],
    }]
  }))
}

async function resetFilters() {
  filters.keyword = ''; filters.platform_type = ''; filters.enabled = ''
  await fetchModels()
}

async function createDraft() {
  try {
    const { data } = await client.post('/radar-library/drafts', {})
    ElMessage.success(`已创建 v${data.version_no} 草稿`)
    await loadVersions(data.version_id)
  } catch (error: any) { ElMessage.error(error.response?.data?.detail || '创建草稿失败') }
}

async function importCsv(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  const form = new FormData(); form.append('file', file)
  try {
    loading.value = true
    const { data } = await client.post('/radar-library/imports', form, { timeout: 120000 })
    ElMessage.success(`已从 ${file.name} 生成 v${data.version_no} 草稿`)
    await loadVersions(data.version_id)
  } catch (error: any) { ElMessage.error(error.response?.data?.detail || '导入真值数据失败') }
  finally { input.value = ''; loading.value = false }
}

async function publishDraft() {
  if (!selectedVersion.value) return
  try {
    await ElMessageBox.confirm(`发布 v${selectedVersion.value.version_no} 后，当前版本将归档。`, '确认发布')
    await client.post(`/radar-library/versions/${selectedVersion.value.version_id}/publish`)
    ElMessage.success('雷达型号库已发布')
    await loadVersions(selectedVersion.value.version_id)
  } catch (error: any) {
    if (error !== 'cancel') ElMessage.error(error.response?.data?.detail || '发布失败')
  }
}

async function discardDraft() {
  if (!selectedVersion.value) return
  try {
    await ElMessageBox.confirm('放弃后草稿修改无法恢复。', '确认放弃')
    await client.delete(`/radar-library/versions/${selectedVersion.value.version_id}`)
    ElMessage.success('草稿已放弃')
    await loadVersions()
  } catch (error: any) {
    if (error !== 'cancel') ElMessage.error(error.response?.data?.detail || '放弃草稿失败')
  }
}

async function saveModel() {
  if (!activeModel.value || !selectedVersion.value) return
  try {
    const { data } = await client.put(
      `/radar-library/versions/${selectedVersion.value.version_id}/models/${activeModel.value.radar_id}`,
      {
        display_name: editForm.display_name,
        platform_type: editForm.platform_type,
        remark: editForm.remark || null,
        is_enabled: editForm.is_enabled,
        features: featurePayload(),
      },
    )
    activeModel.value = data
    ElMessage.success('型号信息已保存')
    await fetchModels()
  } catch (error: any) { ElMessage.error(error.response?.data?.detail || '保存失败') }
}

async function disableModel() {
  if (!activeModel.value || !selectedVersion.value) return
  try {
    const { data } = await client.post(`/radar-library/versions/${selectedVersion.value.version_id}/models/${activeModel.value.radar_id}/disable`)
    activeModel.value = data
    ElMessage.success('型号已在草稿中停用')
    await fetchModels()
  } catch (error: any) { ElMessage.error(error.response?.data?.detail || '停用失败') }
}

async function downloadExport(format: 'labels' | 'summary' | 'modes') {
  if (!selectedVersion.value) return
  try {
    const { data } = await client.get(`/radar-library/versions/${selectedVersion.value.version_id}/export`, { params: { format }, responseType: 'blob' })
    const names = { labels: 'radar_model_labels.csv', summary: 'radar_library_summary.csv', modes: 'radar_library_modes.csv' }
    const url = URL.createObjectURL(data); const link = document.createElement('a')
    link.href = url; link.download = names[format]; link.click(); URL.revokeObjectURL(url)
  } catch (error: any) { ElMessage.error(error.response?.data?.detail || '导出失败') }
}

onMounted(() => loadVersions())
onActivated(() => { if (versions.value.length) loadVersions(selectedVersionId.value) })
</script>

<style scoped>
.radar-library-page { display:flex; flex-direction:column; gap:16px; color:#0f172a; }
.page-header { display:flex; justify-content:space-between; gap:24px; align-items:flex-start; }
.page-header h1 { margin:0 0 6px; font-size:24px; }
.page-header p { margin:0; color:#64748b; }
.version-summary { display:flex; align-items:center; gap:12px; flex-wrap:wrap; color:#475569; font-size:13px; }
.toolbar-card,.source-card,.model-list-card,.model-detail { background:#fff; border:1px solid #e2e8f0; border-radius:12px; }
.toolbar-card { padding:14px 16px; display:flex; justify-content:space-between; align-items:center; gap:16px; flex-wrap:wrap; }
.version-picker,.admin-actions,.filters,.export-actions,.editor-actions { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
label { color:#475569; font-size:13px; }
input,select,textarea { border:1px solid #cbd5e1; border-radius:7px; padding:8px 10px; box-sizing:border-box; background:#fff; color:#0f172a; }
.status-badge { border-radius:999px; padding:4px 9px; background:#f1f5f9; color:#475569; font-size:12px; font-weight:600; }
.status-badge.published { background:#dcfce7; color:#166534; }
.status-badge.draft { background:#fef3c7; color:#92400e; }
.status-badge.archived { background:#e2e8f0; color:#475569; }
.btn { border:0; border-radius:7px; padding:8px 12px; font-weight:600; cursor:pointer; }
.btn:disabled,.file-button.disabled { opacity:.5; cursor:not-allowed; }
.primary { background:#2563eb; color:#fff; }.secondary { background:#e0e7ff; color:#3730a3; }.danger { background:#fee2e2; color:#b91c1c; }.ghost { background:#f1f5f9; color:#475569; }
.file-button input { display:none; }
.source-card { display:grid; grid-template-columns:repeat(4,minmax(130px,1fr)) auto; gap:16px; padding:14px 16px; align-items:center; }
.source-card div:not(.export-actions) { display:flex; flex-direction:column; gap:4px; }.source-card span { color:#94a3b8; font-size:12px; }.source-card strong { font-size:13px; }
.link-button { border:0; background:transparent; color:#2563eb; cursor:pointer; padding:5px; }
.filters { background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; padding:12px; }.filters input { min-width:260px; }
.content-grid { display:grid; grid-template-columns:minmax(620px,1fr) minmax(380px,.55fr); gap:16px; align-items:start; }
.model-list-card { overflow:hidden; }.table-header,.model-row { display:grid; grid-template-columns:60px minmax(180px,1.5fr) 90px 100px 90px; gap:12px; align-items:center; text-align:left; }
.table-header { padding:10px 14px; background:#f8fafc; color:#64748b; font-size:12px; font-weight:600; }.model-row { width:100%; padding:12px 14px; border:0; border-top:1px solid #f1f5f9; background:#fff; cursor:pointer; color:#334155; }.model-row:hover,.model-row.active { background:#eff6ff; }.radar-id { color:#2563eb; font-weight:700; }.model-name { display:flex; flex-direction:column; gap:2px; }.model-name small { color:#94a3b8; }.state-dot { display:inline-block; width:7px; height:7px; border-radius:50%; background:#22c55e; margin-right:6px; }.state-dot.off { background:#94a3b8; }.empty-state { padding:40px; text-align:center; color:#94a3b8; }
.model-detail { padding:18px; position:sticky; top:0; }.detail-title { display:flex; justify-content:space-between; gap:12px; }.detail-title span { color:#2563eb; font-size:12px; font-weight:700; }.detail-title h2 { margin:4px 0 14px; font-size:20px; }.close-button { border:0; background:transparent; color:#94a3b8; font-size:24px; cursor:pointer; }
.identity-grid { display:grid; grid-template-columns:1fr 1fr; gap:10px; margin:0 0 16px; }.identity-grid div { background:#f8fafc; border-radius:8px; padding:10px; }.identity-grid dt { color:#94a3b8; font-size:11px; }.identity-grid dd { margin:4px 0 0; font-size:13px; font-weight:600; }.model-detail h3 { font-size:14px; margin:16px 0 8px; }
.feature-table { font-size:11px; overflow:auto; }.feature-head,.feature-row { display:grid; grid-template-columns:1.35fr repeat(5,1fr); gap:6px; padding:7px 4px; min-width:430px; }.feature-head { color:#64748b; background:#f8fafc; }.feature-row { border-top:1px solid #f1f5f9; }
.draft-editor { border-top:1px solid #e2e8f0; margin-top:16px; padding-top:1px; }.draft-editor label { display:flex; flex-direction:column; gap:5px; margin-top:9px; }.remark { color:#64748b; font-size:12px; }
.enabled-toggle { flex-direction:row !important; align-items:center; }.enabled-toggle input { width:auto; }
.feature-editor { border:1px solid #e2e8f0; border-radius:8px; padding:10px; margin-top:8px; }.feature-editor strong { font-size:12px; color:#334155; }.feature-input-grid { display:grid; grid-template-columns:repeat(5,minmax(70px,1fr)); gap:6px; }.feature-input-grid input { width:100%; padding:6px; }
@media (max-width:1100px) { .content-grid { grid-template-columns:1fr; }.model-detail { position:static; }.source-card { grid-template-columns:repeat(2,1fr); } }
</style>
