import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, onMounted, watch, type PropType } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import SortingVerifyView from '../verification/SortingVerifyView.vue'
import client from '@/api/client'

vi.mock('@/api/client', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
}))

vi.mock('echarts/lib/component/dataZoom/history.js', () => ({ clear: vi.fn() }))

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

  setRange(id: string, range: [number, number]) {
    const item = this.zoom(id)
    item.startValue = range[0]
    item.endValue = range[1]
  }

  emit(event: string, payload: any = { type: event }) {
    this.handlers.get(event)?.(payload)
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

async function mountView() {
  const instances = new Map<string, FakeChart>()
  const VChartStub = defineComponent({
    name: 'VChart',
    inheritAttrs: false,
    props: { option: { type: Object as PropType<any>, required: true } },
    emits: ['init'],
    setup(props, { attrs, emit }) {
      const key = String(attrs['data-chart-key'])
      const instance = new FakeChart(props.option)
      instances.set(key, instance)
      onMounted(() => emit('init', instance))
      watch(() => props.option, option => instance.setOption(option))
      return () => h('div', { 'data-test-chart': key })
    },
  })

  const wrapper = mount(SortingVerifyView, {
    global: {
      stubs: {
        VChart: VChartStub,
        'v-chart': VChartStub,
        ECharts: VChartStub,
        echarts: VChartStub,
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
  return { wrapper, instances }
}

describe('SortingVerifyView ECharts visualization', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(client.get).mockResolvedValue({ data: { algorithms: [] } })
  })

  it('按列契约把 toa_s、toa_us 和 TOA 显式换算为毫秒并生成有限坐标', async () => {
    const { wrapper, instances } = await mountView()
    ;(wrapper.vm as any).inputRows = [
      { toa_s: 0.001, rf_MHz: 9000 },
      { toa_us: 2000, rf_MHz: 8000 },
      { TOA: 0.003, rf_MHz: 7000 },
    ]
    ;(wrapper.vm as any).runResponse = {
      result: { rows: [{ toa_s: 0.001, rf_MHz: 9000, emitter_cluster_id: 'EC_001' }] },
    }
    await nextTick()

    const beforeData = instances.get('sorting_before')!.option.series[0].data
    const afterData = instances.get('sorting_after')!.option.series.flatMap((series: any) => series.data)
    expect(beforeData).toEqual([[1, 9], [2, 8], [3, 7]])
    expect(afterData).toEqual([[1, 9]])
    expect([...beforeData, ...afterData].flat().every(Number.isFinite)).toBe(true)
    wrapper.unmount()
  })

  it('使用连续 value 轴与真实数据坐标，不把离群点夹到 SVG 边界', async () => {
    const { wrapper, instances } = await mountView()
    ;(wrapper.vm as any).inputRows = [
      { toa_s: 0.001, rf_MHz: 9000 },
      { toa_s: 1000, rf_MHz: 9000 },
    ]
    await nextTick()

    const chart = instances.get('sorting_before')!
    expect(chart.option.xAxis).toMatchObject({ type: 'value', name: 'TOA (ms)' })
    expect(chart.option.yAxis).toMatchObject({ type: 'value', name: 'RF (GHz)' })
    expect(chart.option.series[0].data).toEqual([[1, 9], [1_000_000, 9]])
    expect(wrapper.find('svg').exists()).toBe(false)
    wrapper.unmount()
  })

  it('以页面真实事件保持双轴缩放、连续平移、框选退出和单图还原相互独立', async () => {
    const { wrapper, instances } = await mountView()
    const before = instances.get('sorting_before')!
    const after = instances.get('sorting_after')!
    before.setRanges([10, 20], [30, 40])
    after.setRanges([50, 60], [70, 80])
    before.setOption.mockClear()
    after.setOption.mockClear()

    expect(before.on).toHaveBeenCalledWith('datazoom', expect.any(Function))
    expect(before.option.toolbox.feature.dataZoom).toMatchObject({ show: true, xAxisIndex: 0, yAxisIndex: 0 })
    before.emit('datazoom')
    after.emit('datazoom')

    // X 轴按钮只关闭 X，保留此前由 datazoom 事件捕获的 Y 范围。
    before.option.toolbox.feature.myZoomX.onclick()
    await nextTick()
    expect(before.zoom('xSlider')).toMatchObject({ startValue: 10, endValue: 20, disabled: true })
    expect(before.zoom('ySlider')).toMatchObject({ startValue: 30, endValue: 40, disabled: false })
    expect(before.option.toolbox.feature.dataZoom).toMatchObject({ xAxisIndex: false, yAxisIndex: 0 })
    expect(after.zoom('xSlider')).toMatchObject({ startValue: 50, endValue: 60, disabled: false })
    expect(after.zoom('ySlider')).toMatchObject({ startValue: 70, endValue: 80, disabled: false })

    // 再次触发 X 后两轴可同时激活，既有范围不丢失。
    before.option.toolbox.feature.myZoomX.onclick()
    await nextTick()
    expect(before.zoom('xInside')).toMatchObject({ startValue: 10, endValue: 20, disabled: false, moveOnMouseMove: true })
    expect(before.zoom('yInside')).toMatchObject({ startValue: 30, endValue: 40, disabled: false, moveOnMouseMove: true })
    expect(before.option.toolbox.feature.dataZoom).toMatchObject({ xAxisIndex: 0, yAxisIndex: 0 })

    // xInside 连续平移事件更新 X 范围，同时保留 Y。
    before.setRange('xInside', [11, 21])
    before.emit('datazoom')
    before.option.toolbox.feature.myZoomY.onclick()
    await nextTick()
    expect(before.zoom('xSlider')).toMatchObject({ startValue: 11, endValue: 21, disabled: false })
    expect(before.zoom('ySlider')).toMatchObject({ startValue: 30, endValue: 40, disabled: true })
    expect(before.option.toolbox.feature.dataZoom).toMatchObject({ xAxisIndex: 0, yAxisIndex: false })

    // 恢复 Y 后，yInside 连续平移事件更新 Y 范围，同时保留 X。
    before.option.toolbox.feature.myZoomY.onclick()
    await nextTick()
    before.setRange('yInside', [31, 41])
    before.emit('datazoom')
    before.option.toolbox.feature.myZoomX.onclick()
    await nextTick()
    expect(before.zoom('xSlider')).toMatchObject({ startValue: 11, endValue: 21, disabled: true })
    expect(before.zoom('ySlider')).toMatchObject({ startValue: 31, endValue: 41, disabled: false })
    expect(before.option.toolbox.feature.dataZoom).toMatchObject({ xAxisIndex: false, yAxisIndex: 0 })

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(before.dispatchAction).toHaveBeenLastCalledWith({
      type: 'takeGlobalCursor',
      key: 'dataZoomSelect',
      dataZoomSelectActive: false,
    })

    before.option.toolbox.feature.myRestore.onclick()
    expect(before.zoom('xSlider')).toMatchObject({ startValue: null, endValue: null, disabled: true })
    expect(before.zoom('ySlider')).toMatchObject({ startValue: null, endValue: null, disabled: false })
    expect(after.zoom('xSlider')).toMatchObject({ startValue: 50, endValue: 60 })
    expect(after.zoom('ySlider')).toMatchObject({ startValue: 70, endValue: 80 })
    wrapper.unmount()
  })
})
