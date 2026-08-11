import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import SortingVerifyView from '../verification/SortingVerifyView.vue'
import client from '@/api/client'

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
  },
}))

vi.mock('element-plus', () => ({
  ElMessage: {
    success: vi.fn(),
    error: vi.fn(),
  },
}))

const SlotHost = defineComponent({
  setup(_props, { slots }) {
    return () => h('div', slots.default?.())
  },
})

describe('SortingVerifyView unified accuracy state', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(client.get).mockResolvedValue({ data: { algorithms: [] } })
  })

  it('真值缺失时不把 purity 显示为准确率', async () => {
    const wrapper = mount(SortingVerifyView, {
      global: {
        stubs: {
          VChart: true,
          'v-chart': true,
          ECharts: true,
          echarts: true,
          'el-empty': true,
          'el-progress': true,
          'el-button': true,
          'el-table': true,
          'el-table-column': true,
          'el-radio-group': SlotHost,
          'el-radio-button': SlotHost,
          'el-switch': true,
        },
      },
    })
    await flushPromises()

    ;(wrapper.vm as any).runResponse = {
      status: 'success',
      metrics: { has_truth: false, purity: 0.96 },
    }
    await wrapper.vm.$nextTick()

    const stats = wrapper.get('.results-stats-inline').text()
    expect(stats).toContain('准确率:无真值，无法计算')
    expect(stats).not.toContain('96%')
  })

  it('不把算法自报 pulse_utilization 当作平台利用率', async () => {
    const wrapper = mount(SortingVerifyView, {
      global: {
        stubs: {
          VChart: true,
          'v-chart': true,
          ECharts: true,
          echarts: true,
          'el-empty': true,
          'el-progress': true,
          'el-button': true,
          'el-table': true,
          'el-table-column': true,
          'el-radio-group': SlotHost,
          'el-radio-button': SlotHost,
          'el-switch': true,
        },
      },
    })
    await flushPromises()

    ;(wrapper.vm as any).runResponse = {
      status: 'success',
      metrics: { pulse_utilization: 1.2 },
    }
    await wrapper.vm.$nextTick()

    const stats = wrapper.get('.results-stats-inline').text()
    expect(stats).toContain('脉冲利用率:算法未提供')
    expect(stats).not.toContain('120%')
  })

  it('switches algorithms from the top panel without starting a run', async () => {
    vi.mocked(client.get).mockResolvedValue({
      data: {
        algorithms: [
          {
            algorithm_id: 'sorting_a',
            algorithm_name: '中山分选',
            algorithm_type: 'sorting',
            enabled: true,
            is_default: true,
            params: { cluster_threshold: 0.4 },
            param_schema: {
              cluster_threshold: { name: 'cluster_threshold', editable: true, type: 'number' },
            },
          },
          {
            algorithm_id: 'xidian_sorting_b',
            algorithm_name: '西电分选',
            algorithm_type: 'sorting',
            enabled: true,
            is_default: false,
            params: { device: 'cpu' },
            param_schema: {
              device: { name: 'device', editable: true, type: 'string' },
            },
          },
        ],
      },
    } as any)
    const wrapper = mount(SortingVerifyView, {
      global: {
        stubs: {
          VChart: true,
          'v-chart': true,
          ECharts: true,
          echarts: true,
          'el-empty': true,
          'el-progress': true,
          'el-button': true,
          'el-table': true,
          'el-table-column': true,
          'el-radio-group': SlotHost,
          'el-radio-button': SlotHost,
          'el-switch': true,
        },
      },
    })
    await flushPromises()

    const tabs = wrapper.findAll('[role=tab]')
    expect(tabs).toHaveLength(2)
    await tabs[1].trigger('click')
    await wrapper.vm.$nextTick()

    expect((wrapper.vm as any).selectedAlgorithmId).toBe('xidian_sorting_b')
    expect(wrapper.text()).toContain('device')
    expect((wrapper.vm as any).paramsDraft.device).toBe('cpu')
    expect(client.post).not.toHaveBeenCalled()
  })

  it('各学校分选算法卡片使用中文算法名称而不透传英文名称', async () => {
    vi.mocked(client.get).mockResolvedValue({
      data: {
        algorithms: [
          { algorithm_id: 'zhongshan_sorting', algorithm_name: 'Zhongshan temporal sorting', algorithm_type: 'sorting', enabled: true, is_default: true },
          { algorithm_id: 'xidian_sorting', algorithm_name: 'Xidian incremental clustering', algorithm_type: 'sorting', enabled: true },
          { algorithm_id: 'chengdian1_sorting', algorithm_name: 'UESTC pulse association', algorithm_type: 'sorting', enabled: true },
          { algorithm_id: 'chengdian2_sorting', algorithm_name: 'UESTC multidimensional clustering', algorithm_type: 'sorting', enabled: true },
        ],
      },
    } as any)

    const wrapper = mount(SortingVerifyView, {
      global: {
        stubs: {
          VChart: true,
          'v-chart': true,
          ECharts: true,
          echarts: true,
          'el-empty': true,
          'el-progress': true,
          'el-button': true,
          'el-table': true,
          'el-table-column': true,
          'el-radio-group': SlotHost,
          'el-radio-button': SlotHost,
          'el-switch': true,
        },
      },
    })
    await flushPromises()

    expect(wrapper.findAll('.algorithm-name').map(node => node.text())).toEqual([
      '基于时序特征的未知雷达辐射源分选算法',
      '基于扫描波束特征的增量数据流聚类分选算法',
      '脉冲动态关联分选算法',
      '基于多维参数聚簇分布的雷达辐射源分选算法',
    ])
    expect(wrapper.text()).not.toContain('Zhongshan temporal sorting')
  })
})
