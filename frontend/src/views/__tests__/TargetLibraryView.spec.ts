import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import client from '@/api/client'
import { useAppStore } from '@/stores/app'
import TargetLibraryView from '../TargetLibraryView.vue'

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}))

describe('TargetLibraryView priority prior import', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
    const store = useAppStore()
    store.currentUser = {
      user_id: 'U_USER_A',
      username: 'user_a',
      display_name: '用户A',
      role: 'user',
    } as any
    vi.mocked(client.get).mockResolvedValue({
      data: { data: [], pagination: { page: 1, page_size: 50, total: 0, total_pages: 1 } },
    } as any)
    vi.mocked(client.post).mockResolvedValue({
      data: {
        created_count: 1,
        updated_count: 0,
        skipped_count: 0,
        warnings: [],
        items: [{ emitter_id: 'EM_IMPORT_001', emitter_name: '导入目标A', can_manage: true }],
      },
    } as any)
  })

  it('uploads selected priority prior file via multipart FormData', async () => {
    const wrapper = mount(TargetLibraryView, {
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()

    const file = new File(['label,CF(GHz),PW(us),PRI(us),Mode_Description\n1,1.95,1.7,16.67,TWS\n'], 'dataset24.csv', { type: 'text/csv' })
    const input = wrapper.get('[data-testid="import-targets-input"]')
    Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
    await input.trigger('change')
    await flushPromises()

    expect(client.post).toHaveBeenCalledWith('/emitters/priority-priors/import', expect.any(FormData), { timeout: 120000 })
    expect(client.get).toHaveBeenCalledWith('/emitters', { params: { page: 1, page_size: 50 } })
  })

  it('uploads target library csv via the dedicated entry', async () => {
    const wrapper = mount(TargetLibraryView, {
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()

    await wrapper.get('[data-testid="import-target-library"]').trigger('click')
    const file = new File(['目标ID,目标名称,PRI特征\nEM_1,目标A,固定\n'], 'targets.csv', { type: 'text/csv' })
    const input = wrapper.get('[data-testid="import-targets-input"]')
    Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
    await input.trigger('change')
    await flushPromises()

    expect(client.post).toHaveBeenCalledWith('/emitters/imports', expect.any(FormData), { timeout: 120000 })
  })
})
