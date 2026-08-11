<template>
  <div class="admin-view">
    <h2>系统管理</h2>
    <el-alert
      type="info"
      show-icon
      :closable="false"
      title="权限说明：普通用户仅可登录、退出并在“账户设置”中修改自己的密码；管理员在此基础上可使用算法、模板、用户和日志管理功能。"
      style="margin: 16px 0 20px"
    />
    <el-tabs v-model="activeTab" style="margin-top:20px">
      <el-tab-pane label="算法管理" name="algorithms" />
      <el-tab-pane label="模板管理" name="templates" />
      <el-tab-pane label="用户管理" name="users" />
      <el-tab-pane label="系统日志" name="logs" />
    </el-tabs>

    <el-card v-if="activeTab==='algorithms'">
      <div class="tab-header">
        <span class="tab-title">算法管理</span>
        <div>
          <el-button :icon="Connection" @click="openRemoteAlgorithmDialog">注册远程算法</el-button>
          <el-button type="primary" :icon="Upload" @click="openAlgorithmUpload">上传算法</el-button>
        </div>
      </div>
      <el-alert
        type="info"
        show-icon
        :closable="false"
        title="上传算法包需要是 zip 文件，包内必须包含 manifest.json 和入口 main.py。设为默认后，一键分析会调用该算法。"
        style="margin-bottom:12px"
      />
      <el-table :data="algorithms" stripe>
        <el-table-column prop="algorithm_id" label="算法ID" min-width="190" />
        <el-table-column prop="algorithm_name" label="算法名称" min-width="180" />
        <el-table-column prop="algorithm_type" label="类型" width="90">
          <template #default="{row}">{{ algorithmTypeLabel(row.algorithm_type) }}</template>
        </el-table-column>
        <el-table-column prop="runtime" label="运行方式" width="110">
          <template #default="{row}">
            <el-tag :type="row.runtime === 'remote_agent' ? 'warning' : 'success'">
              {{ row.runtime === 'remote_agent' ? '远程节点' : '本地插件' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="agent_url" label="远程节点" min-width="180" show-overflow-tooltip />
        <el-table-column prop="version" label="版本" width="90" />
        <el-table-column label="状态" width="90">
          <template #default="{row}">
            <el-tag :type="row.enabled ? 'success' : 'info'">{{ row.enabled ? '已启用' : '已禁用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="默认" width="80">
          <template #default="{row}">
            <el-tag v-if="row.is_default" type="warning">默认</el-tag>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="说明" min-width="220" show-overflow-tooltip />
        <el-table-column label="操作" width="330" fixed="right">
          <template #default="{row}">
            <el-button size="small" @click="testAlgorithm(row)">检查</el-button>
            <el-button size="small" @click="openParamsDialog(row)">参数</el-button>
            <el-button size="small" @click="toggleAlgo(row)">{{ row.enabled ? '禁用' : '启用' }}</el-button>
            <el-button size="small" type="warning" @click="setDefault(row)" :disabled="row.is_default || !row.enabled">
              设为默认
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!algorithms.length" description="暂无算法" />
    </el-card>

    <el-card v-if="activeTab==='templates'">
      <div class="tab-header">
        <span class="tab-title">模板管理</span>
        <el-button type="primary" :icon="Plus" @click="openTemplateUpload">创建模板</el-button>
      </div>
      <el-table :data="templates" stripe>
        <el-table-column prop="template_id" label="模板ID" min-width="200" />
        <el-table-column prop="template_name" label="模板名称" min-width="180" />
        <el-table-column prop="description" label="说明" min-width="220" show-overflow-tooltip />
        <el-table-column label="默认" width="90">
          <template #default="{row}">
            <el-tag v-if="row.is_default" type="success">默认</el-tag>
            <el-tag v-else type="info">可选</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="90">
          <template #default="{row}">{{ row.system_default ? '系统默认' : (row.builtin ? '内置' : '上传') }}</template>
        </el-table-column>
        <el-table-column label="占位符数量" width="120">
          <template #default="{row}">{{ row.placeholders?.length || 0 }}</template>
        </el-table-column>
        <el-table-column label="操作" width="300">
          <template #default="{row}">
            <el-button size="small" @click="previewTemplate(row)">预览</el-button>
            <el-button size="small" @click="openTemplateEdit(row)">编辑</el-button>
            <el-button size="small" @click="downloadTemplate(row)">下载</el-button>
            <el-button size="small" type="primary" :disabled="row.is_default" @click="setDefaultTemplate(row)">设为默认</el-button>
            <el-button size="small" type="danger" @click="deleteTemplate(row)">
              {{ row.system_default ? '恢复默认' : '删除' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!templates.length" description="暂无模板" />
    </el-card>

    <el-card v-if="activeTab==='users'">
      <div class="tab-header">
        <span class="tab-title">用户管理</span>
        <div class="user-actions">
          <el-input v-model="userKeyword" clearable placeholder="查找用户名/显示名" style="width:200px" @keyup.enter="fetchUsers" @clear="fetchUsers" />
          <el-select v-model="userRoleFilter" clearable placeholder="角色" style="width:130px" @change="fetchUsers">
            <el-option label="普通用户" value="user" />
            <el-option label="管理员" value="admin" />
          </el-select>
          <el-select v-model="userActiveFilter" clearable placeholder="状态" style="width:110px" @change="fetchUsers">
            <el-option label="启用" :value="true" />
            <el-option label="禁用" :value="false" />
          </el-select>
          <el-button @click="fetchUsers">查询</el-button>
          <el-button type="primary" :icon="Plus" @click="openUserDialog()">新增用户</el-button>
        </div>
      </div>
      <el-alert
        type="info"
        show-icon
        :closable="false"
        title="该页仅管理员可见；用户增删改查指管理员对用户账号进行新增、删除、修改和查找，删除/停用操作需要二次确认并写入系统日志。"
        style="margin-bottom:12px"
      />
      <el-table :data="users" stripe>
        <el-table-column prop="username" label="用户名" />
        <el-table-column prop="display_name" label="显示名" />
        <el-table-column prop="role" label="角色" width="130">
          <template #default="{row}">
            <el-tag :type="row.role==='admin' ? 'danger' : 'info'">
              {{ roleMap[row.role] || row.role }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{row}">
            <el-switch
              v-model="row.is_active"
              :disabled="row.user_id===currentUserId"
              active-text="启用"
              inactive-text="禁用"
              inline-prompt
              @change="toggleUserActive(row)"
            />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="300">
          <template #default="{row}">
            <el-button size="small" @click="openUserDialog(row)">编辑</el-button>
            <el-button size="small" type="warning" @click="openPasswordDialog(row)">重置密码</el-button>
            <el-button size="small" type="danger" @click="deleteUser(row)" :disabled="row.user_id===currentUserId">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="pagination-bar">
        <el-pagination
          layout="total, prev, pager, next"
          :total="userTotal"
          :page-size="userPageSize"
          v-model:current-page="userPage"
          @current-change="fetchUsers"
        />
      </div>
    </el-card>

    <el-card v-if="activeTab==='logs'">
      <div class="tab-header">
        <span class="tab-title">系统日志</span>
        <div class="log-filters">
          <el-input v-model="logActionFilter" clearable placeholder="动作，如 create_user" style="width:190px" @keyup.enter="searchLogs" />
          <el-input v-model="logUserFilter" clearable placeholder="操作人/用户名" style="width:150px" @keyup.enter="searchLogs" />
          <el-select v-model="logResultFilter" clearable placeholder="结果" style="width:120px" @change="searchLogs">
            <el-option label="成功" value="success" />
            <el-option label="失败" value="failed" />
            <el-option label="已取消" value="cancelled" />
          </el-select>
          <el-button type="primary" @click="searchLogs">查询</el-button>
        </div>
      </div>
      <el-table :data="logs" stripe border empty-text="暂无审计日志">
        <el-table-column prop="created_at" label="操作时间" min-width="175" />
        <el-table-column prop="user" label="操作人" min-width="120" />
        <el-table-column prop="action" label="动作" min-width="170" show-overflow-tooltip />
        <el-table-column prop="target" label="目标" min-width="190" show-overflow-tooltip />
        <el-table-column label="结果" width="90">
          <template #default="{row}">
            <el-tag :type="logResultType(row.result)">
              {{ logResultLabel(row.result) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="before_value" label="修改前" min-width="180" show-overflow-tooltip />
        <el-table-column prop="after_value" label="修改后" min-width="180" show-overflow-tooltip />
        <el-table-column prop="error_message" label="失败原因" min-width="180" show-overflow-tooltip />
        <el-table-column prop="ip" label="IP地址" min-width="120" />
      </el-table>
      <div class="pagination-bar">
        <el-pagination
          layout="total, prev, pager, next"
          :total="logTotal"
          :page-size="logPageSize"
          v-model:current-page="logPage"
          @current-change="fetchLogs"
        />
      </div>
    </el-card>

    <el-dialog v-model="uploadAlgoVisible" title="上传算法包" width="560px">
      <el-alert
        type="warning"
        show-icon
        :closable="false"
        title="算法包必须包含 manifest.json；入口文件默认 main.py，入口函数需要能被后端插件机制调用。"
        style="margin-bottom:12px"
      />
      <el-upload drag :auto-upload="false" :limit="1" accept=".zip" :on-change="onAlgorithmFileChange" :on-remove="clearAlgorithmFile">
        <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        <div class="el-upload__text">拖拽 zip 到这里，或点击选择文件</div>
      </el-upload>
      <div v-if="selectedAlgorithmFile" class="file-tip">已选择：{{ selectedAlgorithmFile.name }}</div>
      <template #footer>
        <el-button @click="uploadAlgoVisible=false">取消</el-button>
        <el-button type="primary" :loading="uploadingAlgorithm" :disabled="!selectedAlgorithmFile" @click="uploadAlgorithm">上传并注册</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="remoteAlgoVisible" title="注册远程算法" width="640px">
      <el-alert
        type="info"
        show-icon
        :closable="false"
        title="用于麒麟主平台调用 Windows/MATLAB 算法节点。远程节点需要提供 /agent/run 接口。"
        style="margin-bottom:12px"
      />
      <el-form :model="remoteAlgoForm" label-width="110px">
        <el-form-item label="算法ID"><el-input v-model="remoteAlgoForm.algorithm_id" placeholder="matlab_sorting_v1" /></el-form-item>
        <el-form-item label="算法名称"><el-input v-model="remoteAlgoForm.algorithm_name" placeholder="MATLAB 分选算法" /></el-form-item>
        <el-form-item label="算法类型">
          <el-select v-model="remoteAlgoForm.algorithm_type">
            <el-option label="数据清洗" value="clean" />
            <el-option label="辐射源分选" value="sorting" />
            <el-option label="辐射源识别" value="recognition" />
          </el-select>
        </el-form-item>
        <el-form-item label="节点地址"><el-input v-model="remoteAlgoForm.agent_url" placeholder="http://192.168.1.50:9000" /></el-form-item>
        <el-form-item label="远程入口"><el-input v-model="remoteAlgoForm.remote_entry" placeholder="matlab_sorting" /></el-form-item>
        <el-form-item label="版本"><el-input v-model="remoteAlgoForm.version" /></el-form-item>
        <el-form-item label="说明"><el-input v-model="remoteAlgoForm.description" type="textarea" /></el-form-item>
        <el-form-item label="默认参数JSON">
          <el-input v-model="remoteAlgoParamsText" type="textarea" :rows="7" placeholder='{"theta":0.4,"pri_min":0}' />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="remoteAlgoVisible=false">取消</el-button>
        <el-button type="primary" :loading="savingRemoteAlgo" @click="saveRemoteAlgorithm">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="paramsDialogVisible" title="算法参数方案" width="640px">
      <el-alert
        type="info"
        show-icon
        :closable="false"
        title="这里保存的是算法默认参数/调参方案，不保存本次验证运行结果。正式分析会读取这里的默认参数。"
        style="margin-bottom:12px"
      />
      <div v-if="editingAlgorithm" class="file-tip">
        当前算法：{{ editingAlgorithm.algorithm_name }}（{{ editingAlgorithm.algorithm_id }}）
      </div>
      <el-alert
        type="info"
        :closable="false"
        title="参数上下限来自各算法 manifest；保存时前端和后端都会按已定义范围校验。"
        style="margin:12px 0"
      />
      <el-empty v-if="!paramSchemaItems.length" description="暂无经负责人确认可编辑的参数" :image-size="72" />
      <el-form v-else label-position="top" class="parameter-form">
        <el-form-item v-for="meta in paramSchemaItems" :key="meta.name">
          <template #label>
            <span>{{ meta.label }}</span>
            <span class="parameter-name">{{ meta.name }} · {{ meta.type }}</span>
          </template>
          <el-switch
            v-if="meta.type === 'boolean'"
            v-model="paramsDraft[meta.name]"
            :disabled="!meta.editable"
          />
          <el-input-number
            v-else-if="meta.type === 'integer' || meta.type === 'number'"
            v-model="paramsDraft[meta.name]"
            :min="meta.min"
            :max="meta.max"
            :precision="meta.type === 'integer' ? 0 : undefined"
            :controls="false"
            :disabled="!meta.editable"
            style="width:100%"
          />
          <el-input
            v-else
            v-model="paramsDraft[meta.name]"
            :disabled="!meta.editable"
            :placeholder="meta.default === null ? '空值' : String(meta.default)"
          />
          <div class="parameter-description">
            {{ meta.description }}
            <span v-if="paramRangeText(meta)" class="parameter-range">范围：{{ paramRangeText(meta) }}</span>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="paramsDialogVisible=false">取消</el-button>
        <el-button type="primary" :loading="savingParams" :disabled="!paramSchemaItems.length" @click="saveAlgorithmParams">保存参数</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="templatePreviewVisible" title="快报模板预览" width="720px">
      <div v-if="previewingTemplate">
        <h3 class="dialog-title">{{ previewingTemplate.template_name }}</h3>
        <p class="dialog-desc">{{ previewingTemplate.description || '暂无说明' }}</p>
        <el-descriptions :column="1" border style="margin-bottom:16px">
          <el-descriptions-item label="模板ID">{{ previewingTemplate.template_id }}</el-descriptions-item>
          <el-descriptions-item label="文件路径">{{ previewingTemplate.file_path || '内置动态模板' }}</el-descriptions-item>
          <el-descriptions-item label="占位符数量">{{ previewingTemplate.placeholders?.length || 0 }}</el-descriptions-item>
        </el-descriptions>
        <div class="preview-title">模板章节</div>
        <ol class="section-list">
          <li>任务基本情况</li>
          <li>数据处理情况</li>
          <li>辐射源识别结果</li>
          <li>目标库更新情况</li>
          <li>综合判断结论</li>
        </ol>
        <div class="preview-title">占位符</div>
        <div class="placeholder-list">
          <el-tag v-for="item in previewingTemplate.placeholders || []" :key="item" class="placeholder-tag">
            {{ item }}
          </el-tag>
        </div>
      </div>
    </el-dialog>

    <el-dialog v-model="uploadTemplateVisible" :title="editingTemplate ? '在线编辑快报模板' : '在线创建快报模板'" width="760px">
      <el-alert
        type="info"
        show-icon
        :closable="false"
        title="模板中可使用 {{分析名称}}、{{分析编号}}、{{识别结果统计表}}、{{综合判断结论}} 等占位符，生成快报时自动替换。"
        style="margin-bottom:12px"
      />
      <el-form label-width="90px">
        <el-form-item label="模板名称">
          <el-input v-model="templateUploadForm.template_name" maxlength="80" show-word-limit placeholder="例如：单位标准快报模板" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="templateUploadForm.description" type="textarea" :rows="2" maxlength="200" show-word-limit placeholder="可选，说明模板适用场景" />
        </el-form-item>
        <el-form-item label="模板正文">
          <el-input
            v-model="templateEditContent"
            type="textarea"
            :rows="18"
            resize="vertical"
            placeholder="正在加载模板正文..."
          />
          <div class="file-tip">表格可按“单元格 | 单元格”格式编辑；空行表示段落分隔。</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="uploadTemplateVisible=false">取消</el-button>
        <el-button type="primary" :loading="uploadingTemplate" :disabled="templateSaveDisabled" @click="saveTemplate">
          {{ editingTemplate ? '保存在线修改' : '创建模板' }}
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="userDialogVisible" :title="editingUser ? '编辑用户' : '新增用户'" width="500px">
      <el-form :model="userForm" label-width="80px">
        <el-form-item label="用户名">
          <el-input v-model="userForm.username" :disabled="!!editingUser" />
        </el-form-item>
        <el-form-item label="显示名">
          <el-input v-model="userForm.display_name" />
        </el-form-item>
        <el-form-item v-if="!editingUser" label="密码">
          <el-input v-model="userForm.password" type="password" show-password placeholder="至少 6 位" />
        </el-form-item>
        <el-form-item v-if="!editingUser" label="确认密码">
          <el-input v-model="userForm.confirm_password" type="password" show-password placeholder="再次输入密码" />
        </el-form-item>
        <el-form-item label="角色">
          <el-select v-model="userForm.role">
            <el-option label="普通用户" value="user" />
            <el-option label="管理员" value="admin" />
          </el-select>
        </el-form-item>
        <el-form-item label="状态">
          <el-switch v-model="userForm.is_active" active-text="启用" inactive-text="禁用" :disabled="editingUser?.user_id===currentUserId" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="userDialogVisible=false">取消</el-button>
        <el-button type="primary" @click="saveUser" :loading="savingUser">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="passwordDialogVisible" title="重置用户密码" width="440px">
      <el-alert
        type="warning"
        show-icon
        :closable="false"
        title="重置密码属于敏感操作，将写入系统日志。请将新密码通过安全渠道告知用户。"
        style="margin-bottom:12px"
      />
      <el-form label-width="90px">
        <el-form-item label="用户">{{ passwordUser?.username }}</el-form-item>
        <el-form-item label="新密码">
          <el-input v-model="passwordForm.password" type="password" show-password placeholder="至少 6 位" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="passwordDialogVisible=false">取消</el-button>
        <el-button type="primary" :loading="savingPassword" @click="resetPassword">确认重置</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Connection, Plus, Upload } from '@element-plus/icons-vue'
import client from '@/api/client'
import { useAppStore } from '@/stores/app'

const store = useAppStore()
const currentUserId = computed(() => store.currentUser?.user_id)

const activeTab = ref('algorithms')

const roleMap: Record<string,string> = { user:'普通用户', admin:'管理员' }

const algorithms = ref<any[]>([])
const uploadAlgoVisible = ref(false)
const uploadingAlgorithm = ref(false)
const selectedAlgorithmFile = ref<File | null>(null)
const remoteAlgoVisible = ref(false)
const savingRemoteAlgo = ref(false)
const remoteAlgoParamsText = ref('{}')
const remoteAlgoForm = ref({
  algorithm_id: '',
  algorithm_name: '',
  algorithm_type: 'sorting',
  agent_url: '',
  remote_entry: '',
  version: 'remote',
  description: '',
})
const paramsDialogVisible = ref(false)
const savingParams = ref(false)
const editingAlgorithm = ref<any>(null)
const paramsDraft = ref<Record<string, any>>({})
const paramSchemaItems = computed(() => (
  Object.values(editingAlgorithm.value?.param_schema || {}) as any[]
).filter((meta: any) => meta.editable === true))

function paramRangeText(meta: any) {
  const hasMin = meta?.min !== undefined
  const hasMax = meta?.max !== undefined
  if (hasMin && hasMax) return `${meta.min} ~ ${meta.max}`
  if (hasMin) return `>= ${meta.min}`
  if (hasMax) return `<= ${meta.max}`
  return ''
}

function validateParamsDraft() {
  for (const meta of paramSchemaItems.value as any[]) {
    const hasMin = meta.min !== undefined
    const hasMax = meta.max !== undefined
    if (!hasMin && !hasMax) continue
    const value = paramsDraft.value[meta.name]
    if (value === null || value === undefined || value === '') continue
    const numeric = Number(value)
    if (!Number.isFinite(numeric)) {
      ElMessage.warning(`${meta.label || meta.name} 必须是数值`)
      return false
    }
    if (hasMin && numeric < Number(meta.min)) {
      ElMessage.warning(`${meta.label || meta.name} 不能小于 ${meta.min}`)
      return false
    }
    if (hasMax && numeric > Number(meta.max)) {
      ElMessage.warning(`${meta.label || meta.name} 不能大于 ${meta.max}`)
      return false
    }
  }
  return true
}

function algorithmTypeLabel(type: string) {
  if (type === 'clean') return '清洗'
  if (type === 'sorting') return '分选'
  if (type === 'recognition') return '识别'
  return type || '-'
}

async function fetchAlgorithms() {
  try {
    const {data} = await client.get('/admin/algorithms')
    algorithms.value = data.algorithms || []
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '算法列表加载失败')
  }
}

function openAlgorithmUpload() {
  selectedAlgorithmFile.value = null
  uploadAlgoVisible.value = true
}

function onAlgorithmFileChange(uploadFile: any) {
  selectedAlgorithmFile.value = uploadFile.raw || null
}

function clearAlgorithmFile() {
  selectedAlgorithmFile.value = null
}

function openRemoteAlgorithmDialog() {
  remoteAlgoForm.value = {
    algorithm_id: '',
    algorithm_name: '',
    algorithm_type: 'sorting',
    agent_url: '',
    remote_entry: '',
    version: 'remote',
    description: '',
  }
  remoteAlgoParamsText.value = '{}'
  remoteAlgoVisible.value = true
}

function parseJsonObject(text: string) {
  try {
    const value = JSON.parse(text || '{}')
    if (!value || Array.isArray(value) || typeof value !== 'object') throw new Error('not object')
    return value
  } catch {
    ElMessage.error('参数必须是合法 JSON 对象')
    return null
  }
}

async function saveRemoteAlgorithm() {
  const params = parseJsonObject(remoteAlgoParamsText.value)
  if (!params) return
  if (!remoteAlgoForm.value.algorithm_id || !remoteAlgoForm.value.algorithm_name || !remoteAlgoForm.value.agent_url) {
    ElMessage.warning('请填写算法ID、算法名称和节点地址')
    return
  }
  savingRemoteAlgo.value = true
  try {
    await client.post('/admin/algorithms/remote', { ...remoteAlgoForm.value, params })
    ElMessage.success('远程算法已注册')
    remoteAlgoVisible.value = false
    fetchAlgorithms()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '远程算法注册失败')
  } finally {
    savingRemoteAlgo.value = false
  }
}

async function uploadAlgorithm() {
  if (!selectedAlgorithmFile.value) {
    ElMessage.warning('请先选择 zip 算法包')
    return
  }
  const form = new FormData()
  form.append('file', selectedAlgorithmFile.value)
  uploadingAlgorithm.value = true
  try {
    await client.post('/admin/algorithms/upload', form, { headers: { 'Content-Type': 'multipart/form-data' } })
    ElMessage.success('算法已上传并注册')
    uploadAlgoVisible.value = false
    fetchAlgorithms()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '算法上传失败')
  } finally {
    uploadingAlgorithm.value = false
  }
}

async function testAlgorithm(row: any) {
  try {
    const {data} = await client.post(`/admin/algorithms/${row.algorithm_id}/test`)
    if (data.output_valid) {
      ElMessage.success(data.log || '算法检查通过')
    } else {
      ElMessage.warning(data.log || '算法检查未通过')
    }
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '算法检查失败')
  }
}

function openParamsDialog(row: any) {
  editingAlgorithm.value = row
  paramsDraft.value = { ...(row.params || {}) }
  paramsDialogVisible.value = true
}

async function saveAlgorithmParams() {
  if (!editingAlgorithm.value) return
  if (!validateParamsDraft()) return
  const params = Object.fromEntries(
    paramSchemaItems.value.map((meta: any) => [meta.name, paramsDraft.value[meta.name]]),
  )
  savingParams.value = true
  try {
    await client.put(`/admin/algorithms/${editingAlgorithm.value.algorithm_id}/params`, { params })
    ElMessage.success('算法参数已保存')
    paramsDialogVisible.value = false
    fetchAlgorithms()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '参数保存失败')
  } finally {
    savingParams.value = false
  }
}

async function toggleAlgo(row: any) {
  try {
    await ElMessageBox.confirm(
      `确定${row.enabled ? '禁用' : '启用'}算法「${row.algorithm_name || row.algorithm_id}」？`,
      '确认操作',
      { type: 'warning' },
    )
    await client.put(`/admin/algorithms/${row.algorithm_id}/enable`, { enabled: !row.enabled })
    ElMessage.success(!row.enabled ? '已启用' : '已禁用')
    fetchAlgorithms()
  } catch (e: any) {
    if (e !== 'cancel' && e !== 'close') {
      ElMessage.error(e.response?.data?.detail || '操作失败')
    }
  }
}

async function setDefault(row: any) {
  try {
    await ElMessageBox.confirm(
      `确定将算法「${row.algorithm_name || row.algorithm_id}」设为默认？`,
      '确认操作',
      { type: 'warning' },
    )
    await client.put(`/admin/algorithms/${row.algorithm_id}/default`, { is_default: true })
    ElMessage.success('已设为默认算法')
    fetchAlgorithms()
  } catch (e: any) {
    if (e !== 'cancel' && e !== 'close') {
      ElMessage.error(e.response?.data?.detail || '操作失败')
    }
  }
}

const templates = ref<any[]>([])
const templatePreviewVisible = ref(false)
const previewingTemplate = ref<any>(null)
const uploadTemplateVisible = ref(false)
const uploadingTemplate = ref(false)
const templateUploadForm = ref({ template_name: '', description: '' })
const editingTemplate = ref<any>(null)
const templateEditContent = ref('')
const templateSaveDisabled = computed(() => (
  uploadingTemplate.value
  || !templateUploadForm.value.template_name.trim()
  || !templateEditContent.value.trim()
))

async function fetchTemplates() {
  try {
    const {data} = await client.get('/report-templates')
    templates.value = data.templates || []
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '模板列表加载失败')
  }
}

function previewTemplate(row: any) {
  previewingTemplate.value = row
  templatePreviewVisible.value = true
}

async function openTemplateUpload() {
  editingTemplate.value = null
  uploadTemplateVisible.value = true
  templateUploadForm.value = { template_name: '新建快报模板', description: '基于默认模板在线创建' }
  templateEditContent.value = ''
  try {
    const { data } = await client.get('/report-templates/template_default/editable')
    templateEditContent.value = data.content || ''
  } catch (e: any) {
    templateEditContent.value = ''
    ElMessage.error(e.response?.data?.detail || '默认模板内容加载失败')
  }
}

async function openTemplateEdit(row: any) {
  editingTemplate.value = row
  templateUploadForm.value = {
    template_name: row.template_name || '',
    description: row.description || '',
  }
  uploadTemplateVisible.value = true
  templateEditContent.value = ''
  try {
    const { data } = await client.get(`/report-templates/${row.template_id}/editable`)
    templateUploadForm.value = {
      template_name: data.template_name || row.template_name || '',
      description: data.description || row.description || '',
    }
    templateEditContent.value = data.content || ''
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '模板正文加载失败')
  }
}

async function saveTemplate() {
  if (!templateUploadForm.value.template_name.trim()) {
    ElMessage.warning('请输入模板名称')
    return
  }
  if (!templateEditContent.value.trim()) {
    ElMessage.warning('模板正文不能为空')
    return
  }
  uploadingTemplate.value = true
  try {
    if (editingTemplate.value) {
      await client.put(`/report-templates/${editingTemplate.value.template_id}/editable`, {
        template_name: templateUploadForm.value.template_name.trim(),
        description: templateUploadForm.value.description.trim(),
        content: templateEditContent.value,
      })
      ElMessage.success('快报模板已更新')
    } else {
      const form = new FormData()
      form.append('template_name', templateUploadForm.value.template_name.trim())
      form.append('description', templateUploadForm.value.description.trim())
      form.append('content', templateEditContent.value)
      await client.post('/report-templates', form, { headers: { 'Content-Type': 'multipart/form-data' } })
      ElMessage.success('快报模板已创建')
    }
    uploadTemplateVisible.value = false
    fetchTemplates()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '模板保存失败')
  } finally {
    uploadingTemplate.value = false
  }
}

async function setDefaultTemplate(row: any) {
  try {
    await client.put(`/report-templates/${row.template_id}/default`)
    ElMessage.success('已设为默认模板')
    fetchTemplates()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '设置默认模板失败')
  }
}

async function deleteTemplate(row: any) {
  try {
    const isSystemDefault = !!row.system_default
    await ElMessageBox.confirm(
      isSystemDefault
        ? `确定恢复默认模板「${row.template_name || row.template_id}」为系统初始版本？`
        : `确定删除模板「${row.template_name || row.template_id}」？该操作不可恢复。`,
      isSystemDefault ? '确认恢复默认模板' : '确认删除模板',
      { type: 'warning', confirmButtonText: isSystemDefault ? '确认恢复' : '确认删除', cancelButtonText: '取消' },
    )
    await client.delete(`/report-templates/${row.template_id}`)
    ElMessage.success(isSystemDefault ? '默认模板已恢复' : '模板已删除')
    fetchTemplates()
  } catch (e: any) {
    if (e !== 'cancel' && e !== 'close') {
      ElMessage.error(e.response?.data?.detail || (row.system_default ? '恢复默认模板失败' : '删除模板失败'))
    }
  }
}

async function downloadTemplate(row: any) {
  try {
    const { data } = await client.get(`/report-templates/${row.template_id}/download`, { responseType: 'blob' })
    const url = URL.createObjectURL(data)
    const link = document.createElement('a')
    link.href = url
    link.download = `${row.template_name || row.template_id}.docx`
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '模板下载失败')
  }
}

const users = ref<any[]>([])
const userKeyword = ref('')
const userRoleFilter = ref('')
const userActiveFilter = ref<boolean | ''>('')
const userPage = ref(1)
const userPageSize = ref(20)
const userTotal = ref(0)
async function fetchUsers() {
  try {
    const params: Record<string, any> = {
      page: userPage.value,
      page_size: userPageSize.value,
    }
    if (userKeyword.value.trim()) params.keyword = userKeyword.value.trim()
    if (userRoleFilter.value) params.role = userRoleFilter.value
    if (userActiveFilter.value !== '') params.is_active = userActiveFilter.value
    const {data} = await client.get('/admin/users', { params })
    users.value = data.data || []
    userTotal.value = data.pagination?.total || users.value.length
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '用户列表加载失败')
  }
}

const userDialogVisible = ref(false)
const editingUser = ref<any>(null)
const savingUser = ref(false)
const userForm = ref({ username:'', display_name:'', password:'', confirm_password:'', role:'user', is_active:true })

function openUserDialog(row?: any) {
  editingUser.value = row || null
  if (row) {
    userForm.value = { username: row.username, display_name: row.display_name, password: '', confirm_password:'', role: row.role, is_active: row.is_active }
  } else {
    userForm.value = { username:'', display_name:'', password:'', confirm_password:'', role:'user', is_active:true }
  }
  userDialogVisible.value = true
}

async function saveUser() {
  if (!userForm.value.username.trim()) {
    ElMessage.warning('请输入用户名')
    return
  }
  if (!editingUser.value) {
    if (userForm.value.password.length < 6) {
      ElMessage.warning('密码长度至少 6 位')
      return
    }
    if (userForm.value.password !== userForm.value.confirm_password) {
      ElMessage.warning('两次输入的密码不一致')
      return
    }
  }
  savingUser.value = true
  try {
    if (editingUser.value) {
      await client.put(`/admin/users/${editingUser.value.user_id}`, {
        role: userForm.value.role,
        display_name: userForm.value.display_name,
        is_active: userForm.value.is_active,
      })
      ElMessage.success('用户已更新')
    } else {
      await client.post('/admin/users', {
        username: userForm.value.username,
        password: userForm.value.password,
        display_name: userForm.value.display_name,
        role: userForm.value.role,
      })
      ElMessage.success('用户已创建')
    }
    userDialogVisible.value = false
    fetchUsers()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '操作失败')
  } finally {
    savingUser.value = false
  }
}

async function toggleUserActive(row: any) {
  try {
    await client.put(`/admin/users/${row.user_id}`, { is_active: row.is_active })
    ElMessage.success(row.is_active ? '用户已启用' : '用户已禁用')
  } catch (e: any) {
    row.is_active = !row.is_active
    ElMessage.error(e.response?.data?.detail || '状态更新失败')
  }
}

const passwordDialogVisible = ref(false)
const passwordUser = ref<any>(null)
const passwordForm = ref({ password: '' })
const savingPassword = ref(false)

function openPasswordDialog(row: any) {
  passwordUser.value = row
  passwordForm.value = { password: '' }
  passwordDialogVisible.value = true
}

async function resetPassword() {
  if (!passwordUser.value) return
  if (passwordForm.value.password.length < 6) {
    ElMessage.warning('密码长度至少 6 位')
    return
  }
  savingPassword.value = true
  try {
    await client.put(`/admin/users/${passwordUser.value.user_id}/password`, { password: passwordForm.value.password })
    ElMessage.success('密码已重置')
    passwordDialogVisible.value = false
    fetchLogs()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '密码重置失败')
  } finally {
    savingPassword.value = false
  }
}

async function deleteUser(row: any) {
  try {
    await ElMessageBox.confirm(
      `确定删除用户 ${row.username}？该操作需要管理员权限，删除记录将写入系统日志，且不可恢复。`,
      '确认删除用户',
      { type:'warning', confirmButtonText:'确认删除', cancelButtonText:'取消' },
    )
    await client.delete(`/admin/users/${row.user_id}`)
    ElMessage.success('已删除')
    fetchUsers()
    fetchLogs()
  } catch (e: any) {
    if (e !== 'cancel' && e !== 'close') {
      ElMessage.error(e.response?.data?.detail || '删除失败')
    }
  }
}

const logs = ref<any[]>([])
const logActionFilter = ref('')
const logUserFilter = ref('')
const logResultFilter = ref('')
const logPage = ref(1)
const logPageSize = ref(20)
const logTotal = ref(0)

function logResultLabel(result: string | undefined) {
  return ({ success: '成功', failed: '失败', cancelled: '已取消' } as Record<string, string>)[result || ''] || '未知'
}

function logResultType(result: string | undefined) {
  if (result === 'success') return 'success'
  if (result === 'failed') return 'danger'
  return result === 'cancelled' ? 'warning' : 'info'
}

function searchLogs() {
  logPage.value = 1
  fetchLogs()
}

async function fetchLogs() {
  try {
    const params = {
      action: logActionFilter.value || undefined,
      user: logUserFilter.value || undefined,
      result: logResultFilter.value || undefined,
      page: logPage.value,
      page_size: logPageSize.value,
    }
    const {data} = await client.get('/admin/logs', { params })
    logs.value = data.logs || []
    logTotal.value = data.pagination?.total || logs.value.length
  } catch {
    logs.value = []
    logTotal.value = 0
    ElMessage.error('审计日志加载失败')
  }
}

onMounted(() => { fetchAlgorithms(); fetchTemplates(); fetchUsers(); fetchLogs() })
</script>

<style scoped>
.admin-view h2 { margin:0;font-size:20px;color:#0F172A; }
.tab-header { display:flex;justify-content:space-between;align-items:center;margin-bottom:16px; }
.tab-title { font-size:16px;font-weight:600; }
.user-actions { display:flex;gap:8px;align-items:center;flex-wrap:wrap;justify-content:flex-end; }
.pagination-bar { display:flex;justify-content:flex-end;margin-top:14px; }
.file-tip { margin-top:10px;color:#475569;font-size:13px; }
.dialog-title { margin:0 0 8px;color:#0F172A;font-size:18px; }
.dialog-desc { margin:0 0 16px;color:#64748B; }
.preview-title { font-weight:600;margin:14px 0 8px;color:#0F172A; }
.section-list { margin:0 0 10px 18px;padding:0;color:#334155;line-height:1.9; }
.placeholder-list { display:flex;gap:8px;flex-wrap:wrap; }
.placeholder-tag { margin-bottom:4px; }
.log-filters { display:flex;gap:8px;align-items:center;flex-wrap:wrap;justify-content:flex-end; }
.parameter-form { max-height:520px;overflow-y:auto;padding-right:6px; }
.parameter-name { margin-left:8px;color:#94A3B8;font-size:12px;font-weight:400; }
.parameter-description { margin-top:4px;color:#64748B;font-size:12px;line-height:1.5; }
.parameter-range { display:block;color:#0F766E;font-weight:600; }
</style>
