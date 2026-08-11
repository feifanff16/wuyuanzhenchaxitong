import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import client from '@/api/client'
import AdminView from '../AdminView.vue'
import source from '../AdminView.vue?raw'

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}))

describe('AdminView structured audit logs', () => {
  beforeEach(() => vi.clearAllMocks())

  it('shows the required structured audit columns', () => {
    for (const label of ['操作时间', '操作人', '动作', '目标', '结果', '修改前', '修改后', '失败原因', 'IP地址']) {
      expect(source).toContain(`label="${label}"`)
    }
  })

  it('sends action, user and result filters with server-side pagination', () => {
    expect(source).toContain('v-model="logActionFilter"')
    expect(source).toContain('v-model="logUserFilter"')
    expect(source).toContain('v-model="logResultFilter"')
    expect(source).toContain('action: logActionFilter.value')
    expect(source).toContain('user: logUserFilter.value')
    expect(source).toContain('result: logResultFilter.value')
    expect(source).toContain('page: logPage.value')
    expect(source).toContain('page_size: logPageSize.value')
    expect(source).toContain('v-model:current-page="logPage"')
  })

  it('mounts fallback-shaped data and does not label an unknown result as cancelled', async () => {
    vi.mocked(client.get).mockImplementation(async (url: string) => {
      if (url === '/admin/algorithms') return { data: { algorithms: [] } }
      if (url === '/report-templates') return { data: { templates: [] } }
      if (url === '/admin/users') return { data: { data: [], pagination: { total: 0 } } }
      return {
        data: {
          logs: [{
            time: '2026-07-19 10:00:00', user: 'admin', action: 'legacy_action',
            target: 'system:legacy', result: undefined, source: 'file',
          }],
          pagination: { page: 1, page_size: 20, total: 1, total_pages: 1 },
          source: 'file_fallback',
        },
      }
    })
    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mount(AdminView, { global: { plugins: [pinia, ElementPlus] } })
    await flushPromises()
    const logTab = wrapper.findAll('.el-tabs__item').find(item => item.text().includes('系统日志'))
    expect(logTab).toBeTruthy()
    await logTab!.trigger('click')
    await flushPromises()

    expect(client.get).toHaveBeenCalledWith('/admin/logs', {
      params: { action: undefined, user: undefined, result: undefined, page: 1, page_size: 20 },
    })
    expect(wrapper.text()).toContain('未知')
    expect(wrapper.text()).not.toContain('已取消')
  })
})
