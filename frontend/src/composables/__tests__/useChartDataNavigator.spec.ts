import { describe, expect, it, vi } from 'vitest'

import {
  useChartDataNavigator,
  type ChartPayload,
} from '../useChartDataNavigator'

const CHART_KEYS = ['rf_toa', 'pw_toa', 'rf_pw'] as const

function payload(batchIndex = 0): ChartPayload {
  return {
    rf_toa: [[10 + batchIndex, 1000]],
    pw_toa: [[10 + batchIndex, 2]],
    rf_pw: [[1000, 2]],
    meta: {
      view_mode: 'batch',
      batch_index: batchIndex,
      batch_size: 50_000,
      total_batches: 3,
      start_offset: batchIndex * 50_000,
      end_offset: batchIndex * 50_000 + 49_999,
      has_previous: batchIndex > 0,
      has_next: batchIndex < 2,
      matched_points: 50_000,
      total_in_dataset: 150_000,
      toa_min: 10,
      toa_max: 20,
      toa_global_min: 0,
      toa_global_max: 30,
      truncated: false,
    },
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('useChartDataNavigator', () => {
  it('加载整批后同步替换全部图，并保存可供单图还原的批次基线', async () => {
    const fetchCharts = vi.fn().mockResolvedValue(payload(1))
    const navigator = useChartDataNavigator(CHART_KEYS, fetchCharts)

    await expect(navigator.loadBatch(1)).resolves.toBe(true)

    expect(fetchCharts).toHaveBeenCalledWith({
      view_mode: 'batch',
      batch_index: 1,
      batch_size: 50_000,
    })
    expect(navigator.chartData.value.rf_toa).toEqual([[11, 1000]])
    expect(navigator.chartData.value.pw_toa).toEqual([[11, 2]])
    expect(navigator.batchMeta.value?.batch_index).toBe(1)
    expect(navigator.chartModes.rf_toa).toBe('batch')
  })

  it('整批请求失败时保留此前的图表数据和批次元数据', async () => {
    const fetchCharts = vi.fn()
      .mockResolvedValueOnce(payload(0))
      .mockRejectedValueOnce(new Error('network failed'))
    const navigator = useChartDataNavigator(CHART_KEYS, fetchCharts)
    await navigator.loadBatch(0)

    await expect(navigator.loadBatch(1)).rejects.toThrow('network failed')

    expect(navigator.chartData.value.rf_toa).toEqual([[10, 1000]])
    expect(navigator.batchMeta.value?.batch_index).toBe(0)
  })

  it('显式失效在途批次请求时立即解除 loading，旧响应不能重新提交', async () => {
    const pending = deferred<ChartPayload>()
    const fetchCharts = vi.fn().mockImplementation(() => pending.promise)
    const navigator = useChartDataNavigator(CHART_KEYS, fetchCharts)

    const request = navigator.loadBatch(0)
    expect(navigator.loadingBatch.value).toBe(true)
    navigator.invalidateAll()
    expect(navigator.loadingBatch.value).toBe(false)

    pending.resolve(payload(0))
    await expect(request).resolves.toBe(false)
    expect(navigator.chartData.value).toEqual({})
    expect(navigator.loadingBatch.value).toBe(false)
  })

  it('同图连续时间窗请求只接纳最新响应，且不替换其他图', async () => {
    const first = deferred<ChartPayload>()
    const second = deferred<ChartPayload>()
    const fetchCharts = vi.fn()
      .mockResolvedValueOnce(payload(0))
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise)
    const navigator = useChartDataNavigator(CHART_KEYS, fetchCharts)
    await navigator.loadBatch(0)

    const oldRequest = navigator.loadWindow('rf_toa', 10, 20)
    const newRequest = navigator.loadWindow('rf_toa', 30, 40)
    second.resolve({
      ...payload(0),
      rf_toa: [[35, 2000]],
      pw_toa: [[35, 99]],
      meta: { ...payload(0).meta, view_mode: 'window', batch_index: null },
    })
    await expect(newRequest).resolves.toBe(true)
    first.resolve({
      ...payload(0),
      rf_toa: [[15, 1500]],
      meta: { ...payload(0).meta, view_mode: 'window', batch_index: null },
    })
    await expect(oldRequest).resolves.toBe(false)

    expect(fetchCharts).toHaveBeenNthCalledWith(2, {
      view_mode: 'window',
      toa_min: 10,
      toa_max: 20,
      anchor_toa: 15,
      batch_size: 50_000,
    })
    expect(navigator.chartData.value.rf_toa).toEqual([[35, 2000]])
    expect(navigator.chartData.value.pw_toa).toEqual([[10, 2]])
    expect(navigator.chartModes.rf_toa).toBe('window')
  })

  it('还原只恢复目标图的当前批次基线，不发请求也不改变轴开关之外的状态', async () => {
    const fetchCharts = vi.fn().mockResolvedValueOnce(payload(0)).mockResolvedValueOnce({
      ...payload(0),
      rf_toa: [[15, 1500]],
      meta: { ...payload(0).meta, view_mode: 'window', batch_index: null },
    })
    const navigator = useChartDataNavigator(CHART_KEYS, fetchCharts)
    await navigator.loadBatch(0)
    await navigator.loadWindow('rf_toa', 10, 20)
    const callsBeforeRestore = fetchCharts.mock.calls.length

    await expect(navigator.restoreChart('rf_toa')).resolves.toBe(true)

    expect(fetchCharts).toHaveBeenCalledTimes(callsBeforeRestore)
    expect(navigator.chartData.value.rf_toa).toEqual([[10, 1000]])
    expect(navigator.chartData.value.pw_toa).toEqual([[10, 2]])
    expect(navigator.chartModes.rf_toa).toBe('batch')
  })

  it('批次基线缺失时重新获取当前批次但只恢复目标图', async () => {
    const fetchCharts = vi.fn().mockResolvedValue(payload(0))
    const navigator = useChartDataNavigator(CHART_KEYS, fetchCharts)

    await expect(navigator.restoreChart('rf_toa')).resolves.toBe(true)

    expect(fetchCharts).toHaveBeenCalledWith({
      view_mode: 'batch',
      batch_index: 0,
      batch_size: 50_000,
    })
    expect(navigator.chartData.value).toEqual({ rf_toa: [[10, 1000]] })
    expect(navigator.batchMeta.value?.batch_index).toBe(0)
    expect(navigator.chartModes.rf_toa).toBe('batch')
  })
})
