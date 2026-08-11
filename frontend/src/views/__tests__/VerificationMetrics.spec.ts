import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import SortingVerifyView from '../verification/SortingVerifyView.vue'
import RecognitionVerifyView from '../verification/RecognitionVerifyView.vue'
import client from '@/api/client'
import { verificationMetric } from '@/utils/format'

vi.mock('@/api/client', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}))

vi.mock('echarts/lib/component/dataZoom/history.js', () => ({ clear: vi.fn() }))

const SlotHost = defineComponent({
  setup(_props, { slots }) {
    return () => h('div', slots.default?.())
  },
})

async function mountMetrics(component: any, algorithms: any[]) {
  vi.mocked(client.get).mockResolvedValue({ data: { algorithms } })
  const wrapper = mount(component, {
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
  return wrapper
}

function metric(wrapper: VueWrapper, label: string) {
  const item = wrapper.findAll('.verification-metric').find(node => node.find('.label').text().replace(/:$/, '') === label)
  expect(item, `metric ${label}`).toBeDefined()
  return item!.get('.value')
}

describe('verification metric states', () => {
  beforeEach(() => vi.clearAllMocks())

  it('分选统一展示四项 value 指标且保留零值', async () => {
    const wrapper = await mountMetrics(SortingVerifyView, [])
    ;(wrapper.vm as any).runResponse = {
      metrics: {
        pred_cluster_count: 0,
        correct_pulses: 0,
        total_pulses: 0,
        accuracy: 0,
        utilization: 0,
        has_truth: true,
      },
    }
    await wrapper.vm.$nextTick()

    expect(metric(wrapper, '簇数').attributes('data-metric-state')).toBe('value')
    expect(metric(wrapper, '簇数').text()).toBe('0')
    expect(metric(wrapper, '正确/总脉冲').text()).toBe('0 / 0')
    expect(metric(wrapper, '准确率').text()).toBe('0.0%')
    expect(metric(wrapper, '脉冲利用率').text()).toBe('0.0%')
    wrapper.unmount()
  })

  it('分选把无真值、未提供和非法值渲染为不同状态', async () => {
    const wrapper = await mountMetrics(SortingVerifyView, [])
    ;(wrapper.vm as any).runResponse = {
      metrics: { has_truth: false, pred_cluster_count: 2, accuracy: null, utilization: 'bad' },
    }
    await wrapper.vm.$nextTick()

    expect(metric(wrapper, '正确/总脉冲').attributes('data-metric-state')).toBe('missing')
    expect(metric(wrapper, '正确/总脉冲').text()).toBe('无真值，无法计算')
    expect(metric(wrapper, '准确率').attributes('data-metric-state')).toBe('missing')
    expect(metric(wrapper, '准确率').text()).toBe('无真值，无法计算')
    expect(metric(wrapper, '脉冲利用率').attributes('data-metric-state')).toBe('invalid')
    expect(metric(wrapper, '脉冲利用率').text()).toBe('指标值无效')

    ;(wrapper.vm as any).runResponse = { metrics: { has_truth: true } }
    await wrapper.vm.$nextTick()
    expect(metric(wrapper, '簇数').attributes('data-metric-state')).toBe('unavailable')
    expect(metric(wrapper, '簇数').text()).toBe('算法未提供')
    wrapper.unmount()
  })

  it('识别统一展示识别数、置信度和分类率，并区分四态', async () => {
    const wrapper = await mountMetrics(RecognitionVerifyView, [{
      algorithm_id: 'zhongshan_recognition_v1',
      algorithm_name: 'Zhongshan recognition',
      algorithm_type: 'recognition',
      enabled: true,
      is_default: true,
      params: {},
    }])
    ;(wrapper.vm as any).runResponse = {
      metrics: {
        emitters_recognized: 3,
        mean_confidence: 0.8,
        classification_rate: 0.75,
        has_truth: true,
      },
    }
    await wrapper.vm.$nextTick()

    expect(metric(wrapper, '识别数').text()).toBe('3')
    expect(metric(wrapper, '置信度').text()).toBe('80.0%')
    expect(metric(wrapper, '分类率').text()).toBe('75.0%')

    ;(wrapper.vm as any).runResponse = {
      metrics: { emitters_recognized: undefined, mean_confidence: 'bad', classification_rate: null, has_truth: false },
    }
    await wrapper.vm.$nextTick()
    expect(metric(wrapper, '识别数').attributes('data-metric-state')).toBe('unavailable')
    expect(metric(wrapper, '识别数').text()).toBe('算法未提供')
    expect(metric(wrapper, '置信度').attributes('data-metric-state')).toBe('invalid')
    expect(metric(wrapper, '置信度').text()).toBe('指标值无效')
    expect(metric(wrapper, '分类率').attributes('data-metric-state')).toBe('missing')
    expect(metric(wrapper, '分类率').text()).toBe('无真值，无法计算')
    wrapper.unmount()
  })

  it.each([
    ['空白字符串', '   '],
    ['制表符字符串', '\t'],
    ['布尔真', true],
    ['布尔假', false],
    ['空数组', []],
    ['非空数组', [1]],
    ['空对象', {}],
  ])('把%s判为 invalid，而不是强转为合法数值', (_name, value) => {
    expect(verificationMetric(value)).toEqual({ state: 'invalid', text: '指标值无效' })
  })

  it.each([0, -0, '0', ' 0 ', 1.25, '-2.5'])('接受真正数值或非空可解析数字字符串 %j', value => {
    expect(verificationMetric(value).state).toBe('value')
  })
})
