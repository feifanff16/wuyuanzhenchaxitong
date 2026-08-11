import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AppLayout from '@/layouts/AppLayout.vue'
import { useAppStore } from '@/stores/app'
import { authApi } from '@/api/auth'
import AccountSettingsView from '@/views/AccountSettingsView.vue'
import { clearAuthCache } from '@/router'


vi.mock('@/api/auth', () => ({
  authApi: {
    login: vi.fn(),
    logout: vi.fn(),
    me: vi.fn(),
    changePassword: vi.fn(),
  },
}))

vi.mock('@/router', () => ({
  clearAuthCache: vi.fn(),
}))

const SlotHost = defineComponent({
  setup(_props, { slots }) {
    return () => h('div', [slots.default?.(), slots.dropdown?.()])
  },
})

describe('AccountSettingsView password change', () => {
  beforeEach(() => vi.clearAllMocks())

  it('提交旧密码和新密码，并在成功后清空表单', async () => {
    vi.mocked(authApi.changePassword).mockResolvedValue({ data: { message: '密码修改成功' } } as any)
    const wrapper = mount(AccountSettingsView, {
      global: { plugins: [ElementPlus] },
    })

    await wrapper.get('[data-test=old-password]').setValue('Old1234')
    await wrapper.get('[data-test=new-password]').setValue('New1234')
    await wrapper.get('[data-test=confirm-password]').setValue('New1234')
    await wrapper.get('[data-test=change-password]').trigger('click')
    await flushPromises()

    expect(authApi.changePassword).toHaveBeenCalledWith({
      old_password: 'Old1234',
      new_password: 'New1234',
    })
    expect((wrapper.get('[data-test=old-password]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.get('[data-test=new-password]').element as HTMLInputElement).value).toBe('')
  })

  it('确认密码不一致时不发送请求', async () => {
    const wrapper = mount(AccountSettingsView, {
      global: { plugins: [ElementPlus] },
    })

    await wrapper.get('[data-test=old-password]').setValue('Old1234')
    await wrapper.get('[data-test=new-password]').setValue('New1234')
    await wrapper.get('[data-test=confirm-password]').setValue('Different1234')
    await wrapper.get('[data-test=change-password]').trigger('click')
    await flushPromises()

    expect(authApi.changePassword).not.toHaveBeenCalled()
  })

  it('快速重复点击时只发送一次修改密码请求', async () => {
    let resolveRequest!: (value: any) => void
    vi.mocked(authApi.changePassword).mockImplementation(() => new Promise(resolve => {
      resolveRequest = resolve
    }) as any)
    const wrapper = mount(AccountSettingsView, {
      global: { plugins: [ElementPlus] },
    })

    await wrapper.get('[data-test=old-password]').setValue('Old1234')
    await wrapper.get('[data-test=new-password]').setValue('New1234')
    await wrapper.get('[data-test=confirm-password]').setValue('New1234')
    const button = wrapper.get('[data-test=change-password]')
    await Promise.all([button.trigger('click'), button.trigger('click')])
    await flushPromises()

    expect(authApi.changePassword).toHaveBeenCalledTimes(1)
    resolveRequest({ data: { message: '密码修改成功' } })
    await flushPromises()
  })
})

async function mountLayout(role: 'admin' | 'user') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/dashboard', component: { template: '<div>dashboard</div>' } },
      { path: '/login', component: { template: '<div>login</div>' } },
      { path: '/account', component: { template: '<div>account</div>' } },
      { path: '/admin', component: { template: '<div>admin</div>' } },
      { path: '/:pathMatch(.*)*', component: { template: '<div>other</div>' } },
    ],
  })
  await router.push('/dashboard')
  await router.isReady()

  const store = useAppStore()
  store.currentUser = {
    user_id: role === 'admin' ? 'U_ADMIN' : 'U_USER_A',
    username: role === 'admin' ? 'admin_test' : 'user_a_test',
    display_name: role === 'admin' ? '测试管理员' : '测试用户 A',
    role,
  }

  const wrapper = mount(AppLayout, {
    global: {
      plugins: [pinia, router],
      stubs: {
        'el-dropdown': SlotHost,
        'el-dropdown-menu': SlotHost,
        'el-dropdown-item': SlotHost,
        'el-avatar': SlotHost,
        'el-icon': SlotHost,
        'router-view': true,
      },
    },
  })
  return { wrapper, router, store }
}


describe('AppLayout account menu permissions', () => {
  beforeEach(() => vi.clearAllMocks())

  it('普通用户看到账户设置但看不到系统管理，并能进入账户页面', async () => {
    const { wrapper, router } = await mountLayout('user')

    expect(wrapper.text()).toContain('账户设置')
    // 切换用户对话框默认不渲染（v-if），不会污染整页文本断言
    expect(wrapper.text()).not.toContain('系统管理')

    await (wrapper.vm as any).handleUserCommand('account')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/account')
  })

  it('管理员同时看到账户设置和系统管理', async () => {
    const { wrapper } = await mountLayout('admin')

    expect(wrapper.text()).toContain('账户设置')
    expect(wrapper.text()).toContain('系统管理')
  })

  it('退出时等待服务端退出、清除角色缓存后再进入登录页', async () => {
    const { wrapper, router, store } = await mountLayout('user')
    let resolveLogout!: () => void
    vi.spyOn(store, 'logout').mockImplementation(() => new Promise<void>(resolve => {
      resolveLogout = resolve
    }))

    const logoutPromise = (wrapper.vm as any).handleUserCommand('logout')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/dashboard')

    resolveLogout()
    await logoutPromise
    await flushPromises()
    expect(clearAuthCache).toHaveBeenCalledOnce()
    expect(router.currentRoute.value.path).toBe('/login')
  })
})
