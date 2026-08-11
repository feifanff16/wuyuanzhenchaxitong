<template>
  <div class="target-view">
    <div class="page-header">
      <h2>目标库</h2>
      <div class="header-actions">
        <el-button data-testid="import-priority-priors" :icon="UploadFilled" :loading="importing && importMode === 'priority'" @click="openPriorityPriorImport">上传重点目标先验信息</el-button>
        <el-button data-testid="import-target-library" :icon="UploadFilled" :loading="importing && importMode === 'library'" @click="openTargetLibraryImport">导入目标库CSV</el-button>
        <el-button type="primary" :icon="Plus" @click="openCreateDialog">新增目标</el-button>
        <input ref="importInputRef" data-testid="import-targets-input" type="file" accept=".csv,.xlsx,.xls,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" style="display:none" @change="importPriorityPriors" />
      </div>
    </div>
    <div class="target-body">
      <el-card class="target-list-card">
        <template #header><el-input v-model="keyword" placeholder="搜索目标..." :prefix-icon="Search" clearable size="small" @clear="resetSearch" @keyup.enter="searchTargets" /></template>
        <div v-for="t in targets" :key="t.emitter_id" class="target-list-item" :class="{active: t.emitter_id===activeId}" @click="selectTarget(t)">
          <div class="tl-name">{{ t.emitter_name || t.emitter_id }}</div><div class="tl-info">{{ t.emitter_type || '未知类型' }} · 出现 {{ t.appear_count || 0 }} 次</div>
        </div>
        <el-empty v-if="!targets.length" description="暂无目标" />
        <el-pagination
          v-if="total>0"
          class="target-pagination"
          small
          layout="total, prev, pager, next"
          v-model:current-page="page"
          :page-size="pageSize"
          :total="total"
          @current-change="fetchTargets"
        />
      </el-card>
      <el-card class="target-detail-card">
        <template #header><span v-if="activeTarget">{{ activeTarget.emitter_name || activeTarget.emitter_id }}</span><span v-else>选择一个目标查看详情</span></template>
        <template v-if="activeTarget">
          <el-descriptions :column="2" border>
            <el-descriptions-item label="目标ID">{{ activeTarget.emitter_id }}</el-descriptions-item>
            <el-descriptions-item label="名称">{{ activeTarget.emitter_name || '-' }}</el-descriptions-item>
            <el-descriptions-item label="类型">{{ activeTarget.emitter_type || '-' }}</el-descriptions-item>
            <el-descriptions-item label="雷达体制">{{ activeTarget.radar_type || '-' }}</el-descriptions-item>
            <el-descriptions-item label="平台">{{ activeTarget.platform_type || '-' }}</el-descriptions-item>
            <el-descriptions-item label="工作模式">{{ activeTarget.work_mode || '-' }}</el-descriptions-item>
            <el-descriptions-item label="扫描方式">{{ activeTarget.scan_type || '-' }}</el-descriptions-item>
            <el-descriptions-item label="目标优先级">{{ activeTarget.priority || '-' }}</el-descriptions-item>
            <el-descriptions-item label="频率范围(MHz)">{{ activeTarget.frequency_range_MHz || '-' }}</el-descriptions-item>
            <el-descriptions-item label="脉宽范围(μs)">{{ activeTarget.pw_range_us || '-' }}</el-descriptions-item>
            <el-descriptions-item label="PRI范围(μs)">{{ activeTarget.pri_range_us || '-' }}</el-descriptions-item>
            <el-descriptions-item label="PRI特征">{{ activeTarget.pri_feature || '-' }}</el-descriptions-item>
            <el-descriptions-item label="确认状态">
              <el-tag :type="activeTarget.is_confirmed_target?'success':'warning'">{{ activeTarget.is_confirmed_target ? '已确认' : '未确认' }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="出现次数">{{ activeTarget.appear_count || 0 }}</el-descriptions-item>
            <el-descriptions-item label="首次发现">{{ activeTarget.first_seen_at || '-' }}</el-descriptions-item>
            <el-descriptions-item label="最后出现">{{ activeTarget.last_seen_at || '-' }}</el-descriptions-item>
            <el-descriptions-item label="备注">{{ activeTarget.description || '-' }}</el-descriptions-item>
          </el-descriptions>
          <div class="detail-actions"><el-button v-if="canManage(activeTarget)" type="primary" @click="openEditDialog(activeTarget)">编辑</el-button><el-button v-if="canManage(activeTarget)" type="danger" @click="deleteTarget(activeTarget)">删除</el-button></div>
        </template>
        <el-empty v-else description="请从左侧列表选择目标" />
      </el-card>
    </div>

    <!-- Dialog -->
    <el-dialog v-model="dialogVisible" :title="editingTarget ? '编辑目标' : '新增目标'" width="520px">
      <el-form :model="form" :rules="rules" ref="formRef" label-width="110px">
        <el-form-item label="目标名称" prop="emitter_name"><el-input v-model="form.emitter_name" placeholder="如：目标A" /></el-form-item>
        <el-form-item label="辐射源类型" prop="emitter_type">
          <el-select v-model="form.emitter_type" placeholder="选择类型" clearable filterable allow-create>
            <el-option v-for="o in EMITTER_TYPES" :key="o" :label="o" :value="o" />
          </el-select>
        </el-form-item>
        <el-form-item label="雷达体制" prop="radar_type">
          <el-select v-model="form.radar_type" placeholder="选择雷达体制" clearable filterable allow-create>
            <el-option v-for="o in RADAR_TYPES" :key="o" :label="o" :value="o" />
          </el-select>
        </el-form-item>
        <el-form-item label="平台类型" prop="platform_type">
          <el-select v-model="form.platform_type" placeholder="选择平台" clearable filterable allow-create>
            <el-option v-for="o in PLATFORM_TYPES" :key="o" :label="o" :value="o" />
          </el-select>
        </el-form-item>
        <el-form-item label="工作模式" prop="work_mode">
          <el-select v-model="form.work_mode" placeholder="选择工作模式" clearable filterable allow-create>
            <el-option v-for="o in WORK_MODES" :key="o" :label="o" :value="o" />
          </el-select>
        </el-form-item>
        <el-form-item label="扫描方式" prop="scan_type">
          <el-input v-model="form.scan_type" placeholder="如：扫描速率=6；扫描范围=7" />
        </el-form-item>
        <el-form-item label="目标优先级" prop="priority">
          <el-input-number v-model="form.priority" :min="1" :max="5" :step="1" />
        </el-form-item>
        <el-form-item label="频率范围(MHz)" prop="frequency_range_MHz">
          <el-input v-model="form.frequency_range_MHz" placeholder="如：8500.0,8700.0" />
        </el-form-item>
        <el-form-item label="脉宽范围(μs)" prop="pw_range_us">
          <el-input v-model="form.pw_range_us" placeholder="如：0.8,2.0" />
        </el-form-item>
        <el-form-item label="PRI范围(μs)" prop="pri_range_us">
          <el-input v-model="form.pri_range_us" placeholder="如：10.0,20.0" />
        </el-form-item>
        <el-form-item label="PRI特征" prop="pri_feature">
          <el-select v-model="form.pri_feature" placeholder="选择PRI特征" clearable filterable allow-create>
            <el-option v-for="o in PRI_FEATURES" :key="o" :label="o" :value="o" />
          </el-select>
        </el-form-item>
        <el-form-item label="DOA范围(°)" prop="doa_range_deg">
          <el-input v-model="form.doa_range_deg" placeholder="如：60.0,70.0" />
        </el-form-item>
        <el-form-item label="备注"><el-input v-model="form.description" type="textarea" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="dialogVisible=false">取消</el-button><el-button type="primary" @click="saveTarget" :loading="saving">保存</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { Plus, Search, UploadFilled } from '@element-plus/icons-vue'
import client from '@/api/client'
import { handleApiError } from '@/utils/error'
import { useAppStore } from '@/stores/app'

const appStore = useAppStore()
// 目标库的"新增"对所有登录用户开放；"编辑/删除"按归属控制：
// 创建者本人或管理员可改，其他人不能改（后端返回 can_manage 字段，前端按此显隐）。
const isAdmin = computed(() => appStore.currentUser?.role === 'admin')
// 单个目标是否能由当前用户管理（用后端返回的 can_manage 字段，含归属判断）
function canManage(t: any): boolean {
  if (isAdmin.value) return true
  return Boolean(t?.can_manage)
}

const EMITTER_TYPES = ['搜索雷达','火控雷达','导航雷达','预警雷达','制导雷达','跟踪雷达','合成孔径雷达','电子对抗','高度表','通信','数据链','敌我识别']
const RADAR_TYPES = ['机载搜索雷达','地面搜索雷达','舰载搜索雷达','地面火控雷达','空中预警雷达','相控阵跟踪雷达','机载SAR','舰载导航雷达','导弹制导雷达','无线电高度表','干扰机']
const PLATFORM_TYPES = ['空中平台','地面平台','舰载平台','弹载平台','星载平台']
const WORK_MODES = ['搜索','跟踪','导航','预警','制导','成像','干扰','测高','通信']
const PRI_FEATURES = ['固定','抖动','参差','滑变','脉组捷变','脉间捷变']

const activeId = ref('')
const keyword = ref('')
const targets = ref<any[]>([])
const page = ref(1)
const pageSize = ref(50)
const total = ref(0)
const activeTarget = ref<any>(null)
const dialogVisible = ref(false)
const editingTarget = ref<any>(null)
const saving = ref(false)
const importing = ref(false)
const importMode = ref<'priority' | 'library'>('priority')
const importInputRef = ref<HTMLInputElement | null>(null)
const formRef = ref<FormInstance>()
const form = ref<Record<string, any>>({
  emitter_name:'', emitter_type:'', radar_type:'', platform_type:'', work_mode:'', scan_type:'', priority: 3,
  frequency_range_MHz:'', pw_range_us:'', pri_range_us:'', pri_feature:'', doa_range_deg:'', description:''
})

const rangePattern = /^(-?\d+(\.\d+)?),(-?\d+(\.\d+)?)$/
const validateRange = (_rule: any, value: string, cb: any) => {
  if (!value) return cb()
  if (!rangePattern.test(value)) return cb(new Error('格式应为: 最小值,最大值 (如: 8500.0,8700.0)'))
  const parts = value.split(',')
  if (parseFloat(parts[0]) > parseFloat(parts[1])) return cb(new Error('最小值不能大于最大值'))
  cb()
}

const rules: FormRules = {
  emitter_name: [{ required: true, message: '请输入目标名称', trigger:'blur' }],
  frequency_range_MHz: [{ validator: validateRange, trigger:'blur' }],
  pw_range_us: [{ validator: validateRange, trigger:'blur' }],
  pri_range_us: [{ validator: validateRange, trigger:'blur' }],
  doa_range_deg: [{ validator: validateRange, trigger:'blur' }],
}

async function fetchTargets() {
  try {
    const params: any = { page: page.value, page_size: pageSize.value }
    if (keyword.value) params.keyword = keyword.value
    const {data} = await client.get('/emitters',{params})
    targets.value = data.data
    total.value = data.pagination?.total || targets.value.length
    if (activeId.value) activeTarget.value = targets.value.find(t => t.emitter_id===activeId.value)||activeTarget.value
  } catch (e) { handleApiError(e, '加载目标列表失败') }
}
function searchTargets() { page.value = 1; fetchTargets() }
function resetSearch() { keyword.value = ''; page.value = 1; fetchTargets() }
function selectTarget(t: any) { activeId.value = t.emitter_id; activeTarget.value = t }
function openCreateDialog() {
  editingTarget.value = null; form.value = { emitter_name:'',emitter_type:'',radar_type:'',platform_type:'',work_mode:'',scan_type:'',priority:3,frequency_range_MHz:'',pw_range_us:'',pri_range_us:'',pri_feature:'',doa_range_deg:'',description:'' }; dialogVisible.value = true
}
function openEditDialog(t: any) {
  editingTarget.value = t
  form.value = { emitter_name:t.emitter_name||'',emitter_type:t.emitter_type||'',radar_type:t.radar_type||'',platform_type:t.platform_type||'',work_mode:t.work_mode||'',scan_type:t.scan_type||'',priority:t.priority||3,frequency_range_MHz:t.frequency_range_MHz||'',pw_range_us:t.pw_range_us||'',pri_range_us:t.pri_range_us||'',pri_feature:t.pri_feature||'',doa_range_deg:t.doa_range_deg||'',description:t.description||'' }
  dialogVisible.value = true
}
async function saveTarget() {
  if (!formRef.value) return
  try { await formRef.value.validate() } catch { return }
  saving.value = true
  try {
    const payload = { ...form.value, priority: form.value.priority ? Number(form.value.priority) : undefined }
    if (editingTarget.value) { await client.put(`/emitters/${editingTarget.value.emitter_id}`,payload); ElMessage.success('已更新') }
    else { await client.post('/emitters',payload); ElMessage.success('已创建') }
    dialogVisible.value = false; fetchTargets()
  } catch (e: any) { ElMessage.error(e.response?.data?.detail||'操作失败') }
  finally { saving.value = false }
}
async function importPriorityPriors(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  if (file.name.startsWith('.~')) {
    ElMessage.warning('请不要上传 Excel 临时文件，请选择正式的 dataset24 文件')
    input.value = ''
    return
  }
  if (importMode.value === 'library' && !/\.csv$/i.test(file.name)) {
    ElMessage.warning('目标库 CSV 导入仅支持 CSV 文件')
    input.value = ''
    return
  }
  if (importMode.value === 'priority' && !/\.(csv|xlsx|xls)$/i.test(file.name)) {
    ElMessage.warning('请上传 CSV、XLSX 或 XLS 文件')
    input.value = ''
    return
  }
  importing.value = true
  try {
    const formData = new FormData()
    formData.append('file', file)
    const url = importMode.value === 'library' ? '/emitters/imports' : '/emitters/priority-priors/import'
    const { data } = await client.post(url, formData, { timeout: 120000 })
    const created = data.created_count || 0
    const updated = data.updated_count || 0
    const skipped = data.skipped_count || 0
    ElMessage.success(
      importMode.value === 'library'
        ? `目标库 CSV 导入完成：新增 ${created} 条，更新 ${updated} 条，跳过 ${skipped} 条`
        : `重点目标先验信息导入完成：新增 ${created} 条，更新 ${updated} 条，跳过 ${skipped} 条`,
    )
    if (Array.isArray(data.warnings) && data.warnings.length) {
      ElMessage.warning(data.warnings.slice(0, 3).join('；'))
    }
    page.value = 1
    await fetchTargets()
    if (Array.isArray(data.items) && data.items.length) selectTarget(data.items[0])
  } catch (e) {
    handleApiError(e, importMode.value === 'library' ? '目标库 CSV 导入失败' : '重点目标先验信息导入失败')
  } finally {
    importing.value = false
    input.value = ''
  }
}

function openPriorityPriorImport() {
  importMode.value = 'priority'
  importInputRef.value?.click()
}

function openTargetLibraryImport() {
  importMode.value = 'library'
  importInputRef.value?.click()
}
async function deleteTarget(t: any) {
  try { await ElMessageBox.confirm(`确定删除「${t.emitter_name||t.emitter_id}」？`,'确认',{type:'warning'}); await client.delete(`/emitters/${t.emitter_id}`); ElMessage.success('已删除'); if (activeId.value===t.emitter_id){activeId.value='';activeTarget.value=null}; fetchTargets() } catch {}
}
onMounted(fetchTargets)
</script>

<style scoped>
.target-view h2 { margin:0;font-size:20px;color:#0F172A; }
.page-header { display:flex;justify-content:space-between;align-items:center;margin-bottom:20px; }
.header-actions { display:flex;align-items:center;gap:8px; }
.target-body { display:flex;gap:16px;height:calc(100vh - 140px); }
.target-list-card { width:300px;overflow-y:auto;flex-shrink:0; }
.target-pagination { margin-top:10px;justify-content:center; }
.target-list-item { padding:12px;border-radius:6px;cursor:pointer;margin-bottom:4px; }
.target-list-item:hover { background:#F1F5F9; }
.target-list-item.active { background:#EFF6FF; }
.tl-name { font-size:14px;font-weight:500;color:#0F172A; }
.tl-info { font-size:12px;color:#64748B;margin-top:2px; }
.target-detail-card { flex:1;overflow-y:auto; }
.detail-actions { margin-top:16px;display:flex;gap:8px; }
</style>
