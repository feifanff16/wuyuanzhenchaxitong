import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import client from '@/api/client'
import ResultView from '../ResultView.vue'

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { taskId: 'TASK_001' } }),
}))

vi.mock('@/api/client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
}))

const verifiedRow = {
  result_id: 'REC_001',
  emitter_cluster_id: 'EC_004',
  predicted_radar_id: 4,
  canonical_name: 'DZKD-舰载1',
  display_name: '舰载一型',
  platform_type: '舰载',
  confidence: 0.96,
  is_unknown: false,
  radar_library_version: 1,
  mapping_status: 'mapped_by_id',
  is_confirmed: false,
}

describe('ResultView verified radar mapping', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(client.get).mockImplementation(async (url: string) => {
      if (url.includes('recognition-results')) {
        return { data: { data: [verifiedRow], pagination: { total: 1 } } }
      }
      return { data: { data: [], pagination: { total: 0 } } }
    })
    vi.mocked(client.post).mockResolvedValue({ data: { message: 'ok' } })
  })

  it('summarizes persisted mappings and never exposes a formal-model editor', async () => {
    const wrapper = mount(ResultView, {
      global: {
        stubs: {
          'el-row': true,
          'el-col': true,
          'el-card': true,
          'el-table': true,
          'el-table-column': true,
          'el-tag': true,
          'el-button': true,
          'el-empty': true,
          'el-pagination': true,
        },
      },
    })
    await flushPromises()

    const vm = wrapper.vm as any
    expect(vm.targets).toEqual([verifiedRow])
    expect(vm.metrics.map((metric: any) => [metric.label, metric.value])).toEqual([
      ['识别记录', '1'],
      ['已验证映射', '1'],
      ['未知/异常', '0'],
      ['平均置信度', '96.0%'],
      ['型号库版本', 'v1'],
      ['分选簇数', '1'],
    ])
    expect(vm.mappingStatusText('mapped_by_id')).toBe('RadarID 已验证')
    expect(vm.formatLibraryVersion(null)).toBe('历史结果未记录版本')
    expect(vm.startEdit).toBeUndefined()
    expect(vm.saveEdit).toBeUndefined()
    expect(client.post).not.toHaveBeenCalled()
  })
})
