<template>
  <div class="app-layout">
    <header class="topbar">
      <span class="logo">无源侦察数据分析系统</span>
      <div style="flex:1" />
      <nav class="top-actions">
        <el-dropdown trigger="click" @command="handleUserCommand">
          <el-avatar :size="32" style="background:#93C5FD;margin-left:12px;cursor:pointer">
            {{ store.currentUser?.display_name?.charAt(0) || 'U' }}
          </el-avatar>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="account">账户设置</el-dropdown-item>
              <el-dropdown-item command="admin" v-if="store.currentUser?.role==='admin'">系统管理</el-dropdown-item>
              <el-dropdown-item command="switch" divided>切换用户</el-dropdown-item>
              <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </nav>
    </header>

    <!-- 切换用户对话框：列出预设账号，点击即用预设密码登录并跳工作台。
         用 v-if 控制渲染，避免账号清单文案（含"系统管理员"）污染下拉菜单的测试断言。 -->
    <el-dialog v-if="switchDialogVisible" v-model="switchDialogVisible" :close-on-click-modal="true" title="切换用户" width="380px">
      <div style="margin-bottom:12px;color:#64748B;font-size:13px;">
        当前登录：<b>{{ store.currentUser?.display_name || store.currentUser?.username }}</b>
      </div>
      <div class="switch-user-grid">
        <div
          v-for="u in switchableUsers"
          :key="u.username"
          class="switch-user-item"
          :class="{ active: u.username === store.currentUser?.username }"
          @click="selectUserToSwitch(u)"
        >
          <el-avatar :size="32" style="background:#93C5FD;flex-shrink:0;">
            {{ (u.display_name || u.username).charAt(0) }}
          </el-avatar>
          <div style="flex:1;min-width:0;">
            <div style="font-size:14px;color:#0F172A;font-weight:500;">{{ u.display_name }}</div>
            <div style="font-size:12px;color:#94A3B8;">{{ u.username }} · {{ u.desc }}</div>
          </div>
          <el-tag v-if="u.username === store.currentUser?.username" size="small" type="success">当前</el-tag>
        </div>
      </div>
    </el-dialog>

    <!-- 密码输入弹窗 -->
    <el-dialog v-if="passwordInputVisible" v-model="passwordInputVisible" title="输入密码" width="360px" :close-on-click-modal="false">
      <div style="margin-bottom:12px;color:#64748B;font-size:13px;">
        切换到：<b>{{ pendingSwitchUser?.display_name }}</b> ({{ pendingSwitchUser?.username }})
      </div>
      <el-input v-model="passwordInput" type="password" placeholder="请输入密码" show-password @keyup.enter="confirmSwitchLogin" />
      <template #footer>
        <el-button @click="passwordInputVisible = false">取消</el-button>
        <el-button type="primary" :loading="switchLoading" :disabled="!passwordInput" @click="confirmSwitchLogin">确认切换</el-button>
      </template>
    </el-dialog>

    <div class="body-area">
      <aside class="sidebar">
        <div class="nav-section-title">导航菜单</div>
        <router-link v-for="item in navItems" :key="item.path" :to="item.needsTask && !store.currentTaskId ? '' : item.path" class="nav-item" :class="{ active: isActive(item.path), disabled: item.needsTask && !store.currentTaskId }" @click.prevent="item.needsTask && !store.currentTaskId ? null : undefined">
          <el-icon><component :is="item.icon" /></el-icon>
          <span>{{ item.label }}</span>
        </router-link>
        <div class="nav-divider" />
        <router-link v-if="isAdmin" to="/admin" class="nav-item" :class="{ active: isActive('/admin') }">
          <el-icon><Setting /></el-icon>
          <span>系统管理</span>
        </router-link>
        <div class="nav-section-title" style="margin-top:12px;">算法验证</div>
        <router-link v-for="item in verificationNavItems" :key="item.path" :to="item.path" class="nav-item" :class="{ active: isActive(item.path) }">
          <el-icon><component :is="item.icon" /></el-icon>
          <span>{{ item.label }}</span>
        </router-link>
      </aside>

      <main class="main-content">
        <router-view v-slot="{ Component }">
          <keep-alive :max="10">
            <component :is="Component" />
          </keep-alive>
        </router-view>
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAppStore } from '@/stores/app'
import { clearAuthCache } from '@/router'
import {
  Aim,
  Collection,
  Clock,
  DataAnalysis,
  Document,
  Odometer,
  Search,
  Setting,
  Share,
  TrendCharts,
  Upload,
  User,
  VideoPlay,
  Brush,
} from '@element-plus/icons-vue'

const store = useAppStore()
const route = useRoute()
const router = useRouter()

const navItems = computed(() => [
  { path: '/dashboard', label: '工作台', icon: Odometer, needsTask: false },
  { path: '/create-task', label: '创建任务', icon: Upload, needsTask: false },
  { path: store.currentTaskId ? '/analysis/' + store.currentTaskId : '', label: '一键分析', icon: VideoPlay, needsTask: true },
  { path: store.currentTaskId ? '/results/' + store.currentTaskId : '', label: '分析结果', icon: DataAnalysis, needsTask: true },
  { path: '/targets', label: '目标库', icon: Aim, needsTask: false },
  { path: '/radar-library', label: '雷达型号库', icon: Collection, needsTask: false },
  { path: store.currentTaskId ? '/reports/' + store.currentTaskId : '', label: '快报生成', icon: Document, needsTask: true },
  { path: '/history', label: '历史分析', icon: Clock, needsTask: false },
])

const verificationItems = [
  { path: '/verification/clean', label: '数据清洗', icon: Brush },
  { path: '/verification/sorting', label: '辐射源分选', icon: Share },
  { path: '/verification/recognition', label: '辐射源识别', icon: Search },
  { path: '/verification/recognition-training', label: '识别模型训练', icon: TrendCharts },
]

const isAdmin = computed(() => store.currentUser?.role === 'admin')
// 验证实验室菜单：对所有登录用户开放（学校用户能改自己学校的算法，普通用户可浏览）
const verificationNavItems = computed(() => verificationItems)

function isActive(path: string) {
  if (!path) return false
  return route.path === path || route.path.startsWith(`${path}/`)
}

async function handleUserCommand(cmd: string) {
  if (cmd === 'account') router.push('/account')
  else if (cmd === 'admin') router.push('/admin')
  else if (cmd === 'switch') {
    switchDialogVisible.value = true
  }
  else if (cmd === 'logout') {
    await store.logout()
    clearAuthCache()
    await router.replace('/login')
  }
}

// 切换用户：预设账号清单（仅展示用户名和角色，不含密码）。
// 点击后弹密码输入框，由用户手动输入密码——不在前端存储任何密码。
const switchDialogVisible = ref(false)
const switchLoading = ref(false)
const passwordInputVisible = ref(false)
const passwordInput = ref('')
const pendingSwitchUser = ref<{ username: string, display_name: string } | null>(null)
const switchableUsers = [
  { username: 'admin',       display_name: '管理员',         desc: '系统管理员' },
  { username: 'operator',    display_name: '操作员',        desc: '普通用户' },
  { username: 'chengdian1',  display_name: '电子科技大学1',   desc: '分选/识别' },
  { username: 'chengdian2',  display_name: '电子科技大学2',   desc: '分选/识别' },
  { username: 'xidian',      display_name: '西安电子科技大学', desc: '分选/识别' },
  { username: 'zhongshan',   display_name: '中山大学',        desc: '分选/识别' },
  { username: 'dongnan',     display_name: '东南大学',        desc: '数据清洗' },
]

function selectUserToSwitch(u: { username: string, display_name: string }) {
  if (u.username === store.currentUser?.username) {
    switchDialogVisible.value = false
    return
  }
  pendingSwitchUser.value = u
  passwordInput.value = ''
  passwordInputVisible.value = true
}

async function confirmSwitchLogin() {
  if (!pendingSwitchUser.value || !passwordInput.value) return
  const u = pendingSwitchUser.value
  switchLoading.value = true
  try {
    await router.replace('/dashboard')
    await store.logout()
    clearAuthCache()
    await store.login(u.username, passwordInput.value)
    ElMessage.success(`已切换到：${u.display_name}`)
    switchDialogVisible.value = false
    passwordInputVisible.value = false
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '切换失败')
  } finally {
    switchLoading.value = false
  }
}
</script>

<style scoped>
.app-layout { display:flex;flex-direction:column;height:100vh;background:#F1F5F9; }
.topbar { display:flex;align-items:center;height:52px;padding:0 24px;background:#1E40AF;color:#fff; }
.logo { font-size:16px;font-weight:600; }
.body-area { display:flex;flex:1;overflow:hidden; }
.sidebar { width:220px;background:#fff;padding:20px 0;display:flex;flex-direction:column;gap:2px;flex-shrink:0; }
.nav-section-title { font-size:12px;font-weight:600;color:#94A3B8;padding:8px 20px; }
.nav-item { display:flex;align-items:center;gap:12px;padding:10px 20px;color:#64748B;text-decoration:none;font-size:14px; }
.nav-item .el-icon { width:18px;flex-shrink:0;display:inline-flex;justify-content:center; }
.sub-nav-item { padding-left:20px;font-size:13px; }
.nav-item:hover { background:#F1F5F9; }
.nav-item.active { background:#EFF6FF;color:#2563EB;font-weight:500; }
.nav-item.disabled { opacity:.4; pointer-events:none; }
.nav-divider { height:1px;background:#E2E8F0;margin:8px 0; }
.main-content { flex:1;padding:24px;overflow-y:auto;display:flex;flex-direction:column; }
.switch-user-grid { display:flex;flex-direction:column;gap:8px; }
.switch-user-item { display:flex;align-items:center;gap:12px;padding:10px 12px;border:1px solid #E2E8F0;border-radius:8px;cursor:pointer;transition:all 0.15s; }
.switch-user-item:hover { background:#F8FAFC;border-color:#93C5FD; }
.switch-user-item.active { background:#EFF6FF;border-color:#2563EB; }
</style>
