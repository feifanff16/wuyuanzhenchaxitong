import { createRouter, createWebHistory, RouteRecordRaw } from 'vue-router'
import { authApi } from '@/api/auth'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/LoginView.vue'),
    meta: { title: '登录' },
  },
  {
    path: '/',
    component: () => import('@/layouts/AppLayout.vue'),
    redirect: '/dashboard',
    children: [
      {
        path: 'dashboard',
        name: 'Dashboard',
        component: () => import('@/views/DashboardView.vue'),
        meta: { title: '工作台' },
      },
      {
        path: 'create-task/:taskId?',
        name: 'CreateTask',
        component: () => import('@/views/CreateTaskView.vue'),
        meta: { title: '创建任务' },
      },
      {
        path: 'analysis/:taskId',
        name: 'AnalysisRun',
        component: () => import('@/views/AnalysisRunView.vue'),
        meta: { title: '一键分析' },
      },
      {
        path: 'results/:taskId',
        name: 'Results',
        component: () => import('@/views/ResultView.vue'),
        meta: { title: '分析结果' },
      },
      {
        path: 'targets',
        name: 'TargetLibrary',
        component: () => import('@/views/TargetLibraryView.vue'),
        meta: { title: '目标库' },
      },
      {
        path: 'targets/:targetId',
        name: 'TargetDetail',
        component: () => import('@/views/TargetLibraryView.vue'),
        meta: { title: '目标详情' },
      },
      {
        path: 'radar-library',
        name: 'RadarLibrary',
        component: () => import('@/views/RadarLibraryView.vue'),
        meta: { title: '雷达型号库' },
      },
      {
        path: 'reports/:taskId',
        name: 'ReportGenerate',
        component: () => import('@/views/ReportGenerateView.vue'),
        meta: { title: '快报生成' },
      },
      {
        path: 'history',
        name: 'History',
        component: () => import('@/views/HistoryView.vue'),
        meta: { title: '历史分析' },
      },
      {
        path: 'account',
        name: 'AccountSettings',
        component: () => import('@/views/AccountSettingsView.vue'),
        meta: { title: '账户设置' },
      },
      {
        path: 'admin',
        name: 'Admin',
        component: () => import('@/views/AdminView.vue'),
        meta: { title: '系统管理', requireAdmin: true },
      },
      {
        path: 'verification/clean',
        name: 'DataCleanVerify',
        component: () => import('@/views/verification/DataCleanVerifyView.vue'),
        meta: { title: '数据清洗' },
      },
      {
        path: 'verification/sorting',
        name: 'SortingVerify',
        component: () => import('@/views/verification/SortingVerifyView.vue'),
        meta: { title: '辐射源分选' },
      },
      {
        path: 'verification/recognition',
        name: 'RecognitionVerify',
        component: () => import('@/views/verification/RecognitionVerifyView.vue'),
        meta: { title: '辐射源识别' },
      },
      {
        path: 'verification/recognition-training',
        name: 'RecognitionTraining',
        component: () => import('@/views/RecognitionTrainingView.vue'),
        meta: { title: '识别模型训练' },
      },
    ],
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'NotFound',
    component: () => import('@/views/NotFoundView.vue'),
    meta: { title: '页面未找到' },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

// 缓存当前用户角色，避免每次路由切换都调 API
let cachedRole: string | null = null

router.beforeEach(async (to, _from, next) => {
  // 公开页面直接放行
  if (to.path === '/login') {
    // 如果已登录，重定向到工作台
    if (cachedRole) {
      next('/dashboard')
      return
    }
    next()
    return
  }

  // 已缓存角色 → 直接放行，不发网络请求（避免每次导航卡顿）
  if (cachedRole) {
    if (to.meta.requireAdmin && cachedRole !== 'admin') {
      next('/dashboard')
      return
    }
    next()
    return
  }

  // 首次访问受保护页面：通过 /api/auth/me 验证登录态并缓存角色
  try {
    const { data } = await authApi.me()
    cachedRole = data.role

    // 需要管理员权限
    if (to.meta.requireAdmin && data.role !== 'admin') {
      next('/dashboard')
      return
    }
    next()
  } catch {
    // 未登录，跳转登录页
    cachedRole = null
    next('/login')
  }
})

// 登出时清除角色缓存（由 store.logout 调用时不需要额外操作，因为会跳转到 /login）
export function clearAuthCache() {
  cachedRole = null
}

export default router
