import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { defineComponent, h, nextTick, onMounted, shallowRef, watch, type PropType } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import CreateTaskView from '../CreateTaskView.vue'
import client from '@/api/client'
import { useAppStore } from '@/stores/app'
import { ElMessage } from 'element-plus'


vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
    put: vi.fn(),
  },
}))

vi.mock('element-plus', () => ({
  ElLoading: { service: vi.fn(() => ({ close: vi.fn() })) },
  ElMessage: {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
  },
  ElMessageBox: { confirm: vi.fn() },
}))

const CHART_KEYS = ['rf_toa', 'pw_toa', 'pa_toa', 'doa_toa', 'rf_pw', 'rf_doa', 'dtoa_pri']
const TOA_KEYS = ['rf_toa', 'pw_toa', 'pa_toa', 'doa_toa', 'dtoa_pri']

type ZoomItem = Record<string, any> & { id: string }

class FakeChart {
  option: any
  model = {}
  emitDataZoomBeforeApply = false
  emitDataZoom: ((event: { type: string }) => void) | undefined
  handlers = new Map<string, (...args: any[]) => void>()
  setOption = vi.fn((patch: any, options: any = {}) => {
    if (this.emitDataZoomBeforeApply && patch.dataZoom && !options.silent) {
      this.triggerDataZoom()
    }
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
  on = vi.fn((event: string, handler: (...args: any[]) => void) => {
    this.handlers.set(event, handler)
  })
  off = vi.fn((event: string, handler: (...args: any[]) => void) => {
    if (this.handlers.get(event) === handler) this.handlers.delete(event)
  })
  dispatchAction = vi.fn()
  getModel = vi.fn(() => this.model)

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

  triggerDataZoom() {
    this.emitDataZoom?.({ type: 'datazoom' })
  }

  zoom(id: string) {
    return (this.option.dataZoom || []).find((item: ZoomItem) => item.id === id)
  }
}

function successChartResponse(batchIndex = 0) {
  return {
    data: {
      rf_toa: [[10, 1000]],
      pw_toa: [[10, 2]],
      pa_toa: [[10, -30]],
      doa_toa: [[10, 45]],
      rf_pw: [[1000, 2]],
      rf_doa: [[1000, 45]],
      dtoa_pri: [[1, 5]],
      meta: {
        view_mode: 'batch',
        batch_index: batchIndex,
        batch_size: 50_000,
        total_batches: 3,
        start_offset: batchIndex * 50_000,
        end_offset: batchIndex * 50_000,
        has_previous: batchIndex > 0,
        has_next: batchIndex < 2,
        matched_points: 1,
        total_in_dataset: 150_000,
        toa_min: 10,
        toa_max: 10,
        toa_global_min: 0,
        toa_global_max: 100,
        truncated: false,
      },
    },
  }
}

async function mountView() {
  const instances = new Map<string, FakeChart>()
  const SlotHost = defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.header?.(), slots.default?.()])
    },
  })
  const VChartStub = defineComponent({
    name: 'VChart',
    inheritAttrs: false,
    props: {
      option: { type: Object as PropType<any>, required: true },
      updateOptions: { type: Object as PropType<any>, default: () => ({}) },
    },
    emits: ['datazoom', 'rendered'],
    setup(props, { attrs, emit, expose }) {
      const chartKey = String(attrs['data-chart-key'])
      const instance = new FakeChart(props.option)
      const chart = shallowRef(instance)
      instance.emitDataZoom = event => emit('datazoom', event)
      instances.set(chartKey, instance)
      expose({ chart })
      onMounted(() => emit('rendered', { elapsedTime: 0 }))
      watch(() => props.option, option => instance.setOption(option, props.updateOptions))
      return () => h('div', { 'data-test-chart': chartKey })
    },
  })

  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/create-task', component: CreateTaskView }],
  })
  await router.push('/create-task')
  await router.isReady()
  const store = useAppStore()
  store.setCurrentTask('task-1')

  const wrapper = mount(CreateTaskView, {
    global: {
      plugins: [pinia, router],
      stubs: {
        VChart: VChartStub,
        ECharts: VChartStub,
        Echarts: VChartStub,
        'v-chart': VChartStub,
        'el-card': SlotHost,
        'el-checkbox-group': SlotHost,
        'el-checkbox-button': SlotHost,
        'el-table': true,
        'el-table-column': true,
        'el-alert': true,
        'el-button': true,
        'el-progress': true,
        'el-input-number': true,
        'el-pagination': true,
      },
      directives: { loading: {} },
    },
  })
  ;(wrapper.vm as any).activeCharts = [...CHART_KEYS]
  await nextTick()
  await (wrapper.vm as any).loadChartData()
  await flushPromises()
  expect([...instances.keys()].sort()).toEqual([...CHART_KEYS].sort())
  return { wrapper, instances }
}

function lastDataZoomPatch(instance: FakeChart) {
  const calls = instance.setOption.mock.calls
  return calls[calls.length - 1][0].dataZoom as ZoomItem[]
}

function zoomFromPatch(patch: ZoomItem[], id: string) {
  return patch.find(item => item.id === id)!
}

describe('CreateTaskView independent axis zoom', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.clearAllMocks()
    vi.mocked(client.get).mockResolvedValue(successChartResponse())
  })

  afterEach(() => {
    vi.runOnlyPendingTimers()
    vi.useRealTimers()
  })

  it('依次切换 X/Y 时始终保留另一轴与自身既有范围', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    chart.setRanges([10, 20], [30, 40])

    chart.option.toolbox.feature.myZoomX.onclick()
    let patch = lastDataZoomPatch(chart)
    expect(zoomFromPatch(patch, 'ySlider')).toMatchObject({ startValue: 30, endValue: 40, disabled: false })
    expect(zoomFromPatch(patch, 'xSlider')).toMatchObject({ startValue: 10, endValue: 20, disabled: true })

    chart.option.toolbox.feature.myZoomY.onclick()
    patch = lastDataZoomPatch(chart)
    expect(zoomFromPatch(patch, 'xSlider')).toMatchObject({ startValue: 10, endValue: 20, disabled: true })
    expect(zoomFromPatch(patch, 'ySlider')).toMatchObject({ startValue: 30, endValue: 40, disabled: true })
    wrapper.unmount()
  })

  it('不依赖 init 事件，TOA datazoom 在 400 ms 后请求当前连续时间窗', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    vi.mocked(client.get).mockClear()

    chart.setRanges([12, 34])
    chart.triggerDataZoom()
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()

    expect(client.get).toHaveBeenCalledWith('/tasks/task-1/data/charts', {
      params: {
        view_mode: 'window',
        toa_min: 12,
        toa_max: 34,
        anchor_toa: 23,
        batch_size: 50_000,
      },
    })
    wrapper.unmount()
  })

  it('五个 TOA 横轴图的 X 缩放按连续时间窗请求数据', async () => {
    const { wrapper, instances } = await mountView()
    vi.mocked(client.get).mockClear()
    TOA_KEYS.forEach((key, index) => {
      const chart = instances.get(key)!
      chart.setRanges([10 + index, 20 + index])
      chart.triggerDataZoom()
    })

    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()

    expect(client.get).toHaveBeenCalledTimes(5)
    TOA_KEYS.forEach((key, index) => {
      expect(client.get).toHaveBeenCalledWith('/tasks/task-1/data/charts', {
        params: {
          view_mode: 'window',
          toa_min: 10 + index,
          toa_max: 20 + index,
          anchor_toa: 15 + index,
          batch_size: 50_000,
        },
      })
    })
    wrapper.unmount()
  })

  it('TOA 图使用全局时间轴边界，并以当前批次时间范围作为可平移基线', async () => {
    const { wrapper, instances } = await mountView()

    for (const key of TOA_KEYS) {
      const chart = instances.get(key)!
      expect(chart.option.xAxis).toMatchObject({ min: 0, max: 100 })
      expect(chart.zoom('xSlider')).toMatchObject({
        startValue: 10,
        endValue: 10,
      })
      expect(chart.zoom('xInside')).toMatchObject({
        moveOnMouseMove: true,
        startValue: 10,
        endValue: 10,
      })
    }
    for (const key of ['rf_pw', 'rf_doa']) {
      const chart = instances.get(key)!
      expect(chart.option.xAxis.min).toBeUndefined()
      expect(chart.option.xAxis.max).toBeUndefined()
    }
    wrapper.unmount()
  })

  it('非 TOA 横轴图的 X 缩放与全部图的 Y 缩放不请求后端', async () => {
    const { wrapper, instances } = await mountView()
    vi.mocked(client.get).mockClear()

    for (const key of ['rf_pw', 'rf_doa']) {
      const chart = instances.get(key)!
      chart.setRanges([100, 200])
      chart.triggerDataZoom()
    }
    for (const key of CHART_KEYS) {
      const chart = instances.get(key)!
      chart.setRanges(undefined, [30, 40])
      chart.triggerDataZoom()
    }

    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(client.get).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('远端数据替换后重新应用 X/Y 实际范围与开关状态', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    vi.mocked(client.get).mockClear()
    chart.setRanges([10, 20], [30, 40])
    chart.triggerDataZoom()
    chart.option.toolbox.feature.myZoomY.onclick()

    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()

    const patch = lastDataZoomPatch(chart)
    expect(zoomFromPatch(patch, 'xSlider')).toMatchObject({ startValue: 10, endValue: 20, disabled: false })
    expect(zoomFromPatch(patch, 'ySlider')).toMatchObject({ startValue: 30, endValue: 40, disabled: true })
    expect(chart.option.series[0].data).toEqual([[10, 1000]])
    expect(wrapper.text()).toContain('连续时间窗口')
    wrapper.unmount()
  })

  it('密集时间窗被截断时显示连续 50000 条提示', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    vi.mocked(client.get).mockClear()
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        ...successChartResponse().data,
        meta: {
          ...successChartResponse().data.meta,
          view_mode: 'window',
          batch_index: null,
          matched_points: 50_000,
          truncated: true,
        },
      },
    })
    chart.setRanges([10, 20])
    chart.triggerDataZoom()

    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()

    expect(ElMessage.warning).toHaveBeenCalledWith('当前窗口数据密集，已显示连续 50,000 条，可继续平移查看')
    wrapper.unmount()
  })

  it('同图连续缩放只接纳最新请求，旧响应不能覆盖新窗口', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    vi.mocked(client.get).mockClear()
    let resolveFirst!: (value: any) => void
    let resolveSecond!: (value: any) => void
    vi.mocked(client.get)
      .mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
      .mockImplementationOnce(() => new Promise(resolve => { resolveSecond = resolve }))

    chart.setRanges([10, 20])
    chart.triggerDataZoom()
    await vi.advanceTimersByTimeAsync(400)
    chart.setRanges([30, 40])
    chart.triggerDataZoom()
    await vi.advanceTimersByTimeAsync(400)
    expect(client.get).toHaveBeenCalledTimes(2)

    resolveSecond({ data: { ...successChartResponse().data, rf_toa: [[35, 2000]] } })
    await flushPromises()
    expect(chart.option.series[0].data).toEqual([[35, 2000]])
    resolveFirst({ data: { ...successChartResponse().data, rf_toa: [[15, 1000]] } })
    await flushPromises()
    expect(chart.option.series[0].data).toEqual([[35, 2000]])
    wrapper.unmount()
  })

  it('远端请求失败时保留范围与按钮状态并显示错误', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    vi.mocked(client.get).mockRejectedValueOnce(new Error('network failed'))
    chart.setRanges([10, 20], [30, 40])
    chart.triggerDataZoom()
    chart.option.toolbox.feature.myZoomY.onclick()

    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()

    expect(chart.zoom('xSlider')).toMatchObject({ startValue: 10, endValue: 20, disabled: false })
    expect(chart.zoom('ySlider')).toMatchObject({ startValue: 30, endValue: 40, disabled: true })
    expect(ElMessage.error).toHaveBeenCalledWith('加载失败')
    wrapper.unmount()
  })

  it('还原只清除当前图范围并恢复批次基线，同时保留双轴开关', async () => {
    const { wrapper, instances } = await mountView()
    const current = instances.get('rf_toa')!
    const other = instances.get('rf_pw')!
    current.setRanges([10, 20], [30, 40])
    other.setRanges([50, 60], [70, 80])
    current.triggerDataZoom()
    other.triggerDataZoom()
    current.option.toolbox.feature.myZoomX.onclick()
    current.getModel.mockClear()
    vi.mocked(client.get).mockClear()
    current.emitDataZoomBeforeApply = true

    current.option.toolbox.feature.myRestore.onclick()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()

    const patch = lastDataZoomPatch(current)
    expect(zoomFromPatch(patch, 'xSlider')).toMatchObject({ startValue: 10, endValue: 10, disabled: true })
    expect(zoomFromPatch(patch, 'ySlider')).toMatchObject({ startValue: null, endValue: null, disabled: false })
    expect(other.zoom('xSlider')).toMatchObject({ startValue: 50, endValue: 60 })
    expect(other.zoom('ySlider')).toMatchObject({ startValue: 70, endValue: 80 })
    expect(current.option.series[0].data).toEqual([[10, 1000]])
    expect(current.getModel).toHaveBeenCalledTimes(1)
    expect(client.get).not.toHaveBeenCalled()
    expect(current.setOption).toHaveBeenLastCalledWith(
      expect.objectContaining({ dataZoom: expect.any(Array) }),
      expect.objectContaining({ silent: true, lazyUpdate: false }),
    )
    wrapper.unmount()
  })

  it('每个图都接入真实 dataZoom 框选控制器，并按独立轴开关限制选择维度', async () => {
    const { wrapper, instances } = await mountView()
    const first = instances.get('rf_toa')!
    const second = instances.get('pw_toa')!
    first.dispatchAction.mockClear()
    second.dispatchAction.mockClear()

    expect(first.option.toolbox.feature.dataZoom).toMatchObject({
      show: true,
      xAxisIndex: 0,
      yAxisIndex: 0,
    })
    expect(second.option.toolbox.feature.dataZoom).toMatchObject({
      show: true,
      xAxisIndex: 0,
      yAxisIndex: 0,
    })

    first.option.toolbox.feature.myZoomX.onclick()
    await nextTick()
    expect(first.option.toolbox.feature.dataZoom.xAxisIndex).toBe(false)
    expect(first.option.toolbox.feature.dataZoom.yAxisIndex).toBe(0)
    expect(second.option.toolbox.feature.dataZoom.xAxisIndex).toBe(0)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(first.dispatchAction).toHaveBeenLastCalledWith({
      type: 'takeGlobalCursor',
      key: 'dataZoomSelect',
      dataZoomSelectActive: false,
    })
    expect(second.dispatchAction).toHaveBeenLastCalledWith({
      type: 'takeGlobalCursor',
      key: 'dataZoomSelect',
      dataZoomSelectActive: false,
    })
    wrapper.unmount()
  })

  it('上一批/下一批按整批切换并清除七图范围', async () => {
    const { wrapper, instances } = await mountView()
    expect(wrapper.text()).toContain('PDW 1–1 / 150,000')
    const current = instances.get('rf_toa')!
    current.setRanges([10, 20], [30, 40])
    current.triggerDataZoom()
    for (const chart of instances.values()) chart.getModel.mockClear()
    vi.mocked(client.get).mockClear()
    vi.mocked(client.get).mockResolvedValueOnce(successChartResponse(1))

    await (wrapper.vm as any).goToBatch(1)
    await flushPromises()

    expect(client.get).toHaveBeenCalledWith('/tasks/task-1/data/charts', {
      params: { view_mode: 'batch', batch_index: 1, batch_size: 50_000 },
    })
    const patch = lastDataZoomPatch(current)
    expect(zoomFromPatch(patch, 'xSlider')).toMatchObject({ startValue: 10, endValue: 10 })
    expect(zoomFromPatch(patch, 'ySlider')).toMatchObject({ startValue: null, endValue: null })
    for (const chart of instances.values()) expect(chart.getModel).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('批次请求在途时移除图表不使整批响应失效', async () => {
    const { wrapper, instances } = await mountView()
    const visibleChart = instances.get('pw_toa')!
    let resolveBatch!: (value: any) => void
    vi.mocked(client.get).mockClear()
    vi.mocked(client.get).mockImplementationOnce(() => new Promise(resolve => { resolveBatch = resolve }))
    vi.mocked(ElMessage.error).mockClear()

    const batchRequest = (wrapper.vm as any).goToBatch(1)
    expect(client.get).toHaveBeenCalledWith('/tasks/task-1/data/charts', {
      params: { view_mode: 'batch', batch_index: 1, batch_size: 50_000 },
    })
    expect((wrapper.vm as any).chartNavigator.loadingBatch.value).toBe(true)

    ;(wrapper.vm as any).activeCharts = CHART_KEYS.filter(key => key !== 'rf_toa')
    await nextTick()
    resolveBatch({
      data: {
        ...successChartResponse(1).data,
        pw_toa: [[60, 7]],
      },
    })
    await batchRequest
    await flushPromises()

    expect((wrapper.vm as any).chartNavigator.batchMeta.value.batch_index).toBe(1)
    expect((wrapper.vm as any).currentBatchNumber).toBe(2)
    expect(visibleChart.option.series[0].data).toEqual([[60, 7]])
    expect((wrapper.vm as any).chartNavigator.loadingBatch.value).toBe(false)
    expect(ElMessage.error).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('非法批次号不发请求并恢复当前批次号', async () => {
    const { wrapper } = await mountView()
    vi.mocked(client.get).mockClear()
    ;(wrapper.vm as any).batchNumberInput = 99

    await (wrapper.vm as any).goToEnteredBatch()

    expect(client.get).not.toHaveBeenCalled()
    expect(ElMessage.warning).toHaveBeenCalledWith('请输入 1 到 3 之间的批次号')
    expect((wrapper.vm as any).batchNumberInput).toBe(1)
    wrapper.unmount()
  })

  it('移除图表后使已发出的迟到窗口成功响应失效且不再提交或提示', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    let resolveWindow!: (value: any) => void
    vi.mocked(client.get).mockClear()
    vi.mocked(client.get).mockImplementationOnce(() => new Promise(resolve => { resolveWindow = resolve }))
    vi.mocked(ElMessage.success).mockClear()
    vi.mocked(ElMessage.warning).mockClear()
    vi.mocked(ElMessage.error).mockClear()

    chart.setRanges([10, 20])
    chart.triggerDataZoom()
    await vi.advanceTimersByTimeAsync(400)
    expect(client.get).toHaveBeenCalledTimes(1)

    ;(wrapper.vm as any).activeCharts = CHART_KEYS.filter(key => key !== 'rf_toa')
    await nextTick()
    chart.setOption.mockClear()
    resolveWindow({
      data: {
        ...successChartResponse().data,
        rf_toa: [[15, 2000]],
        meta: {
          ...successChartResponse().data.meta,
          view_mode: 'window',
          batch_index: null,
          matched_points: 50_000,
          truncated: true,
        },
      },
    })
    await flushPromises()

    expect((wrapper.vm as any).chartNavigator.chartModes.rf_toa).toBe('batch')
    expect((wrapper.vm as any).chartNavigator.windowMeta.rf_toa).toBeUndefined()
    expect((wrapper.vm as any).chartRawData.rf_toa).toEqual([[10, 1000]])
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(ElMessage.warning).not.toHaveBeenCalled()
    expect(ElMessage.error).not.toHaveBeenCalled()
    expect(chart.setOption).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('卸载后吞掉已发出窗口请求的迟到失败且不再提示', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    let rejectWindow!: (reason?: any) => void
    vi.mocked(client.get).mockClear()
    vi.mocked(client.get).mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectWindow = reject }))
    vi.mocked(ElMessage.success).mockClear()
    vi.mocked(ElMessage.warning).mockClear()
    vi.mocked(ElMessage.error).mockClear()

    chart.setRanges([10, 20])
    chart.triggerDataZoom()
    await vi.advanceTimersByTimeAsync(400)
    expect(client.get).toHaveBeenCalledTimes(1)

    wrapper.unmount()
    rejectWindow(new Error('late network failure'))
    await flushPromises()

    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(ElMessage.warning).not.toHaveBeenCalled()
    expect(ElMessage.error).not.toHaveBeenCalled()
  })

  it('图表被移除时清除该图的待执行防抖任务', async () => {
    const { wrapper, instances } = await mountView()
    const chart = instances.get('rf_toa')!
    chart.setRanges([10, 20])
    chart.triggerDataZoom()
    expect(vi.getTimerCount()).toBe(1)

    ;(wrapper.vm as any).activeCharts = CHART_KEYS.filter(key => key !== 'rf_toa')
    await nextTick()

    expect(vi.getTimerCount()).toBe(0)
    wrapper.unmount()
  })

  it('卸载时不手工解绑 datazoom handler，并清除防抖任务', async () => {
    const { wrapper, instances } = await mountView()
    for (const key of TOA_KEYS) {
      const chart = instances.get(key)!
      chart.setRanges([10, 20])
      chart.triggerDataZoom()
    }
    expect(vi.getTimerCount()).toBe(TOA_KEYS.length)

    wrapper.unmount()

    for (const chart of instances.values()) {
      expect(chart.on).not.toHaveBeenCalled()
      expect(chart.off).not.toHaveBeenCalled()
    }
    expect(vi.getTimerCount()).toBe(0)
  })
})
