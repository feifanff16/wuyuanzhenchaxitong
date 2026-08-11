import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import client from '@/api/client'
import RecognitionVerifyView from '../verification/RecognitionVerifyView.vue'

vi.mock('@/api/client', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

describe('RecognitionVerifyView verified radar mapping', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(client.get).mockResolvedValue({
      data: {
        algorithms: [{
          algorithm_id: 'xidian_cnn_transformer_identify',
          algorithm_name: 'Xidian CNN Transformer',
          algorithm_type: 'recognition',
          enabled: true,
          is_default: true,
          params: {},
          param_schema: {},
        }],
      },
    })
  })

  it('uses fixed verified columns and shows the locked library version', async () => {
    const wrapper = mount(RecognitionVerifyView, {
      global: {
        stubs: {
          'el-empty': true,
          'el-progress': true,
          'el-table': true,
          'el-table-column': true,
          'el-tag': true,
          'el-radio-group': true,
          'el-radio-button': true,
          'el-switch': true,
        },
      },
    })
    await flushPromises()
    const vm = wrapper.vm as any
    vm.currentState.runResponse = {
      status: 'success',
      outputs: { radar_library_version: 1 },
      result: {
        rows: [{
          emitter_cluster_id: 'EC_004',
          predicted_radar_id: 4,
          canonical_name: 'DZKD-舰载1',
          display_name: '舰载一型',
          platform_type: '舰载',
          mapping_status: 'mapped_by_id',
          radar_library_version: 1,
          confidence: 0.96,
        }],
      },
      metrics: {},
    }
    await nextTick()

    expect(wrapper.get('.library-version-badge').text()).toBe('型号库 v1')
    expect(vm.tableColumns.map((column: any) => column.label)).toEqual([
      '分选簇', 'RadarID', '雷达型号', '平台', '映射状态', '置信度', '型号库版本',
    ])
    expect(wrapper.find('.detail-panel').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('算法原始证据 / 运行信息')
    expect(vm.radarModelText(vm.resultRows[0])).toBe('舰载一型')
    expect(vm.radarModelText({ canonical_name: 'DZKD-舰载1', radar_type: '旧型号' })).toBe('DZKD-舰载1')
    expect(vm.radarModelText({ radar_type: '兼容型号' })).toBe('兼容型号')
    expect(vm.radarModelText({})).toBe('--')
    expect(vm.mappingStatusText('mapped_by_id')).toBe('RadarID 已验证')
    expect(vm.mappingStatusText('unknown_label')).toBe('未知型号')
    expect(vm.mappingStatusText('invalid_mapping')).toBe('映射冲突')
  })

  it('shows numeric recognition accuracy when truth metrics are available', async () => {
    const wrapper = mount(RecognitionVerifyView, {
      global: {
        stubs: {
          'el-empty': true,
          'el-progress': true,
          'el-table': true,
          'el-table-column': true,
          'el-tag': true,
          'el-switch': true,
        },
      },
    })
    await flushPromises()
    const vm = wrapper.vm as any
    vm.currentState.runResponse = {
      status: 'success',
      result: { rows: [] },
      metrics: { recognition_accuracy: 0.875, has_truth: true },
    }
    await nextTick()

    const accuracy = vm.resultStats.find((stat: any) => stat.label === '识别准确率')
    expect(accuracy).toMatchObject({ text: '87.5%', state: 'value' })
  })
})
