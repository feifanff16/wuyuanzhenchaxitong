import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import RadarLibraryView from '../RadarLibraryView.vue'
import client from '@/api/client'
import { useAppStore } from '@/stores/app'

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { confirm: vi.fn().mockResolvedValue(true) },
}))

const versions = [
  { version_id: 'RLV_DRAFT', version_no: 2, status: 'draft', source_filename: 'new.csv', source_row_count: 20, model_count: 19, created_at: '2026-07-28T00:00:00Z' },
  { version_id: 'RLV_V1', version_no: 1, status: 'published', source_filename: 'PDW_receiver_1.csv', source_row_count: 472881, model_count: 19, created_at: '2026-07-27T00:00:00Z', published_at: '2026-07-27T01:00:00Z' },
]

const models = Array.from({ length: 19 }, (_, index) => ({
  entry_id: `RME_${index + 1}`,
  version_id: 'RLV_V1',
  radar_id: index + 1,
  canonical_name: index < 3 ? `DZKD-地基${index + 1}` : `DZKD-型号${index + 1}`,
  display_name: index < 3 ? `DZKD-地基${index + 1}` : `DZKD-型号${index + 1}`,
  platform_type: index < 3 ? '地基' : '其他',
  model_no: index + 1,
  sample_count: 100 + index,
  features: {
    rf_MHz: { unit: 'MHz', min: 100, p05: 101, median: 105, p95: 109, max: 110, support: [] },
  },
  is_enabled: true,
  remark: null,
  created_at: '2026-07-27T00:00:00Z',
  updated_at: '2026-07-27T00:00:00Z',
}))

function mockApi() {
  vi.mocked(client.get).mockImplementation(async (url: string) => {
    if (url === '/radar-library/versions') return { data: versions } as any
    if (url === '/radar-library/current') return { data: versions[1] } as any
    if (url.includes('/models')) return {
      data: { data: models, pagination: { page: 1, page_size: 100, total: 19, total_pages: 1 } },
    } as any
    return { data: {} } as any
  })
  vi.mocked(client.post).mockResolvedValue({ data: versions[0] } as any)
  vi.mocked(client.put).mockResolvedValue({ data: models[0] } as any)
  vi.mocked(client.delete).mockResolvedValue({ data: { message: 'ok' } } as any)
}

function mountLibrary(role: 'admin' | 'user') {
  setActivePinia(createPinia())
  const store = useAppStore()
  store.currentUser = {
    user_id: role === 'admin' ? 'U_ADMIN' : 'U_USER',
    username: role,
    display_name: role,
    role,
  } as any
  return mount(RadarLibraryView)
}

describe('RadarLibraryView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockApi()
  })

  it('loads the published version and renders all 19 radar models', async () => {
    const wrapper = mountLibrary('user')
    await flushPromises()

    expect(wrapper.text()).toContain('雷达型号库')
    expect(wrapper.text()).toContain('当前发布版本 v1')
    expect(wrapper.findAll('.model-row')).toHaveLength(19)
    expect(wrapper.find('.admin-actions').exists()).toBe(false)
  })

  it('filters through the API and clears stale detail when switching versions', async () => {
    const wrapper = mountLibrary('admin')
    await flushPromises()
    await wrapper.findAll('.model-row')[0].trigger('click')
    expect(wrapper.find('.model-detail').exists()).toBe(true)

    await wrapper.get('[data-testid="keyword"]').setValue('舰载')
    await wrapper.get('[data-testid="search"]').trigger('click')
    await flushPromises()
    expect(client.get).toHaveBeenCalledWith(
      '/radar-library/versions/RLV_V1/models',
      expect.objectContaining({ params: expect.objectContaining({ keyword: '舰载' }) }),
    )

    await wrapper.get('[data-testid="version-select"]').setValue('RLV_DRAFT')
    await flushPromises()
    expect(wrapper.find('.model-detail').exists()).toBe(false)
  })

  it('exposes draft and import actions only to administrators', async () => {
    vi.mocked(client.get).mockImplementation(async (url: string) => {
      if (url === '/radar-library/versions') return { data: [versions[1]] } as any
      if (url === '/radar-library/current') return { data: versions[1] } as any
      if (url.includes('/models')) return { data: { data: models, pagination: { total: 19 } } } as any
      return { data: {} } as any
    })
    const wrapper = mountLibrary('admin')
    await flushPromises()
    expect(wrapper.find('.admin-actions').exists()).toBe(true)

    await wrapper.get('[data-testid="create-draft"]').trigger('click')
    await flushPromises()
    expect(client.post).toHaveBeenCalledWith('/radar-library/drafts', {})

    const file = new File(['RadarID,TOA,DOA,CF,PW,PA,dakd ID'], 'truth.csv', { type: 'text/csv' })
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
    await input.trigger('change')
    await flushPromises()
    expect(client.post).toHaveBeenCalledWith('/radar-library/imports', expect.any(FormData), { timeout: 120000 })
  })

  it('publishes the selected draft through the review action', async () => {
    const wrapper = mountLibrary('admin')
    await flushPromises()

    await wrapper.get('[data-testid="version-select"]').setValue('RLV_DRAFT')
    await flushPromises()
    await wrapper.get('[data-testid="publish"]').trigger('click')
    await flushPromises()

    expect(client.post).toHaveBeenCalledWith('/radar-library/versions/RLV_DRAFT/publish')
  })

  it('lets an administrator edit feature statistics and enabled state in a draft', async () => {
    const wrapper = mountLibrary('admin')
    await flushPromises()
    await wrapper.get('[data-testid="version-select"]').setValue('RLV_DRAFT')
    await flushPromises()
    await wrapper.findAll('.model-row')[0].trigger('click')

    await wrapper.get('[data-testid="feature-rf_MHz-median"]').setValue('106.5')
    await wrapper.get('[data-testid="model-enabled"]').setValue(false)
    await wrapper.get('[data-testid="save-model"]').trigger('click')
    await flushPromises()

    expect(client.put).toHaveBeenCalledWith(
      '/radar-library/versions/RLV_DRAFT/models/1',
      expect.objectContaining({
        is_enabled: false,
        features: expect.objectContaining({
          rf_MHz: expect.objectContaining({ median: 106.5 }),
        }),
      }),
    )
  })
})
