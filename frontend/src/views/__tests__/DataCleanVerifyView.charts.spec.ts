import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, onMounted, watch, type PropType } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import DataCleanVerifyView from '../verification/DataCleanVerifyView.vue'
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

vi.mock('echarts/lib/component/dataZoom/history.js', () => ({
  clear: vi.fn(),
}))

type ZoomItem = Record<string, any> & { id: string }

class FakeChart {
  option: any
  handlers = new Map<string, (...args: any[]) => void>()
  setOption = vi.fn((patch: any) => {
    this.option = { ...this.option, ...patch }
    if (patch.dataZoom) {
      const byId = new Map<string, ZoomItem>(
        (this.option.dataZoom || []).map((item: ZoomItem) => [item.id, { ...item }]),
      )
      for (const item of patch.dataZoom as ZoomItem[]) {
        byId.set(item.id, { ...(byId.get(item.id) || {}), ...item })
      }
      this.option.dataZoom = [...byId.values()]
    }
  })
  on = vi.fn((event: string, handler: (...args: any[]) => void) => this.handlers.set(event, handler))
  off = vi.fn((event: string, handler: (...args: any[]) => void) => {
    if (this.handlers.get(event) === handler) this.handlers.delete(event)
  })
  dispatchAction = vi.fn()
  getModel = vi.fn(() => ({}))

  constructor(option: any) {
    this.option = option
  }

  getOption() {
    return this.option
  }

  setRanges(x?: [number, number], y?: [number, number]) {
    for (const item of this.option.dataZoom || []) {
      if (x && String(item.id).startsWith('x')) {
        item.startValue = x[0]
        item.endValue = x[1]
      }
      if (y && String(item.id).startsWith('y')) {
        item.startValue = y[0]
        item.endValue = y[1]
      }
    }
  }

  zoom(id: string) {
    return (this.option.dataZoom || []).find((item: ZoomItem) => item.id === id)
  }
}

const SlotHost = defineComponent({
  setup(_props, { slots }) {
    return () => h('div', slots.default?.())
  },
})

const TableStub = defineComponent({
  name: 'ElTable',
  props: {
    data: { type: Array as PropType<any[]>, default: () => [] },
  },
  setup(props) {
    return () => h('div', {
      'data-test': 'result-table',
      'data-row-count': props.data.length,
    })
  },
})

async function mountView() {
  const instances = new Map<string, FakeChart>()
  const VChartStub = defineComponent({
    name: 'VChart',
    inheritAttrs: false,
    props: {
      option: { type: Object as PropType<any>, required: true },
    },
    emits: ['init'],
    setup(props, { attrs, emit }) {
      const chartKey = String(attrs['data-chart-key'])
      const instance = new FakeChart(props.option)
      instances.set(chartKey, instance)
      onMounted(() => emit('init', instance))
      watch(() => props.option, option => instance.setOption(option))
      return () => h('div', { 'data-test-chart': chartKey })
    },
  })

  const wrapper = mount(DataCleanVerifyView, {
    global: {
      stubs: {
        VChart: VChartStub,
        'v-chart': VChartStub,
        ECharts: VChartStub,
        echarts: VChartStub,
        'el-select': SlotHost,
        'el-option': true,
        'el-progress': true,
        'el-empty': true,
        'el-table': TableStub,
        'el-table-column': true,
        'el-radio-group': SlotHost,
        'el-radio-button': SlotHost,
      },
    },
  })
  await flushPromises()
  return { wrapper, instances }
}

describe('DataCleanVerifyView ECharts previews', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(client.get).mockResolvedValue({
      data: {
        algorithms: [{
          algorithm_id: 'pdw_cleaning_v1',
          algorithm_name: 'PDW cleaning',
          algorithm_type: 'clean',
          enabled: true,
          is_default: true,
          params: {},
        }],
      },
    })
  })

  it('渲染两张具有坐标轴、提示和完整缩放工具箱的独立 ECharts', async () => {
    const { wrapper, instances } = await mountView()

    expect([...instances.keys()].sort()).toEqual(['clean_after', 'clean_before'])
    for (const chart of instances.values()) {
      expect(chart.option.xAxis.name).toBe('TOA (ms)')
      expect(chart.option.yAxis.name).toBe('RF (GHz)')
      expect(chart.option.tooltip.trigger).toBe('item')
      expect(chart.option.toolbox.feature).toMatchObject({
        dataZoom: { show: true },
        myZoomX: { show: true },
        myZoomY: { show: true },
        myRestore: { show: true },
      })
    }
    wrapper.unmount()
  })

  it('两图与两轴缩放相互独立，还原只清除当前图范围并保留开关', async () => {
    const { wrapper, instances } = await mountView()
    const before = instances.get('clean_before')!
    const after = instances.get('clean_after')!
    before.setRanges([10, 20], [30, 40])
    after.setRanges([50, 60], [70, 80])
    before.setOption.mockClear()
    after.setOption.mockClear()

    before.option.toolbox.feature.myZoomX.onclick()
    expect(before.zoom('xSlider')).toMatchObject({ startValue: 10, endValue: 20, disabled: true })
    expect(before.zoom('ySlider')).toMatchObject({ startValue: 30, endValue: 40, disabled: false })
    expect(after.setOption).not.toHaveBeenCalled()

    before.option.toolbox.feature.myZoomY.onclick()
    expect(before.zoom('xSlider')).toMatchObject({ startValue: 10, endValue: 20, disabled: true })
    expect(before.zoom('ySlider')).toMatchObject({ startValue: 30, endValue: 40, disabled: true })
    expect(after.setOption).not.toHaveBeenCalled()

    before.option.toolbox.feature.myRestore.onclick()
    expect(before.zoom('xSlider')).toMatchObject({ startValue: null, endValue: null, disabled: true })
    expect(before.zoom('ySlider')).toMatchObject({ startValue: null, endValue: null, disabled: true })
    expect(after.zoom('xSlider')).toMatchObject({ startValue: 50, endValue: 60 })
    expect(after.zoom('ySlider')).toMatchObject({ startValue: 70, endValue: 80 })
    wrapper.unmount()
  })

  it('图表数据切换与结果表格页签互不联动', async () => {
    const { wrapper } = await mountView()

    const chartTabs = wrapper.findAll('.clean-viz-data-toggle .chart-tab')
    const resultTabs = wrapper.findAll('.clean-result-tabs .result-tab')
    expect(chartTabs).toHaveLength(2)
    expect(resultTabs).toHaveLength(3)

    await chartTabs[1].trigger('click')
    expect(chartTabs[1].classes()).toContain('active')
    expect(resultTabs[0].classes()).toContain('active')

    await resultTabs[1].trigger('click')
    expect(resultTabs[1].classes()).toContain('active')
    expect(chartTabs[1].classes()).toContain('active')
    wrapper.unmount()
  })

  it('限制结果表格渲染数量并在运行信息中省略原始预览行', async () => {
    const { wrapper } = await mountView()
    const cleanRows = Array.from({ length: 5000 }, (_, index) => ({ pulse_index: `clean-${index}` }))
    const noiseRows = Array.from({ length: 5000 }, (_, index) => ({ pulse_index: `noise-${index}` }))
    ;(wrapper.vm as any).runResponse = {
      status: 'success',
      metrics: { clean_rows: 518266, noise_rows: 77050 },
      result: { fields: ['pulse_index'], rows: cleanRows },
      noise: { fields: ['pulse_index'], rows: noiseRows },
    }
    await wrapper.vm.$nextTick()

    expect(wrapper.get('[data-test="result-table"]').attributes('data-row-count')).toBe('1000')

    const resultTabs = wrapper.findAll('.clean-result-tabs .result-tab')
    await resultTabs[1].trigger('click')
    expect(wrapper.get('[data-test="result-table"]').attributes('data-row-count')).toBe('1000')

    await resultTabs[2].trigger('click')
    const meta = wrapper.get('.meta-json').text()
    expect(meta).toContain('518266')
    expect(meta).toContain('clean_rows_loaded')
    expect(meta).not.toContain('clean-4999')
    expect(meta).not.toContain('noise-4999')
    wrapper.unmount()
  })
})
