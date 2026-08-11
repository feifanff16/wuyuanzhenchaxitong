import { reactive, ref, shallowRef, type Ref, type ShallowRef } from 'vue'

export const CHART_BATCH_SIZE = 50_000

export type ChartViewMode = 'batch' | 'window'

export interface ChartMeta {
  view_mode: ChartViewMode
  batch_index: number | null
  batch_size: number
  total_batches: number
  start_offset: number | null
  end_offset: number | null
  has_previous: boolean
  has_next: boolean
  matched_points: number
  total_in_dataset: number
  toa_min: number | null
  toa_max: number | null
  toa_global_min: number | null
  toa_global_max: number | null
  truncated: boolean
  candidate_points?: number
}

export interface ChartPayload {
  meta: ChartMeta
  [key: string]: unknown
}

export interface ChartQuery {
  view_mode: ChartViewMode
  batch_size: number
  batch_index?: number
  toa_min?: number
  toa_max?: number
  anchor_toa?: number
}

export type ChartFetcher = (query: ChartQuery) => Promise<ChartPayload>

export interface ChartDataNavigator {
  chartData: ShallowRef<Record<string, unknown[]>>
  batchMeta: Ref<ChartMeta | null>
  windowMeta: Record<string, ChartMeta | undefined>
  chartModes: Record<string, ChartViewMode>
  loadingBatch: Ref<boolean>
  loadBatch(batchIndex: number): Promise<boolean>
  loadWindow(chartKey: string, toaMin: number, toaMax: number): Promise<boolean>
  restoreChart(chartKey: string): Promise<boolean>
  invalidateChart(chartKey: string): void
  invalidateAll(): void
}

function cloneSeries(value: unknown): unknown[] {
  if (!Array.isArray(value)) return []
  return value.map(point => Array.isArray(point) ? [...point] : point)
}

export function useChartDataNavigator(
  chartKeys: readonly string[],
  fetchCharts: ChartFetcher,
): ChartDataNavigator {
  const chartData = shallowRef<Record<string, unknown[]>>({})
  const batchBaseline = shallowRef<Record<string, unknown[]>>({})
  const batchMeta = ref<ChartMeta | null>(null)
  const windowMeta = reactive<Record<string, ChartMeta | undefined>>({})
  const chartModes = reactive<Record<string, ChartViewMode>>({})
  const loadingBatch = ref(false)
  const chartGenerations: Record<string, number> = {}
  let batchGeneration = 0

  for (const key of chartKeys) {
    chartModes[key] = 'batch'
    chartGenerations[key] = 0
  }

  function invalidateChart(chartKey: string): void {
    chartGenerations[chartKey] = (chartGenerations[chartKey] ?? 0) + 1
  }

  function invalidateAll(): void {
    batchGeneration += 1
    for (const key of chartKeys) invalidateChart(key)
    loadingBatch.value = false
  }

  async function loadBatch(batchIndex: number): Promise<boolean> {
    if (!Number.isInteger(batchIndex) || batchIndex < 0) return false

    batchGeneration += 1
    const requestBatchGeneration = batchGeneration
    const requestChartGenerations: Record<string, number> = {}
    for (const key of chartKeys) {
      invalidateChart(key)
      requestChartGenerations[key] = chartGenerations[key]
    }
    loadingBatch.value = true

    try {
      const payload = await fetchCharts({
        view_mode: 'batch',
        batch_index: batchIndex,
        batch_size: CHART_BATCH_SIZE,
      })
      const isLatest = requestBatchGeneration === batchGeneration
        && chartKeys.every(key => requestChartGenerations[key] === chartGenerations[key])
      if (!isLatest) return false

      const nextData: Record<string, unknown[]> = {}
      const nextBaseline: Record<string, unknown[]> = {}
      for (const key of chartKeys) {
        nextData[key] = cloneSeries(payload[key])
        nextBaseline[key] = cloneSeries(payload[key])
        chartModes[key] = 'batch'
        delete windowMeta[key]
      }
      chartData.value = nextData
      batchBaseline.value = nextBaseline
      batchMeta.value = payload.meta
      return true
    } finally {
      if (requestBatchGeneration === batchGeneration) loadingBatch.value = false
    }
  }

  async function loadWindow(chartKey: string, toaMin: number, toaMax: number): Promise<boolean> {
    if (!(chartKey in chartGenerations)) return false
    if (!Number.isFinite(toaMin) || !Number.isFinite(toaMax) || toaMin > toaMax) return false

    invalidateChart(chartKey)
    const requestGeneration = chartGenerations[chartKey]
    const payload = await fetchCharts({
      view_mode: 'window',
      toa_min: toaMin,
      toa_max: toaMax,
      anchor_toa: (toaMin + toaMax) / 2,
      batch_size: CHART_BATCH_SIZE,
    })
    if (requestGeneration !== chartGenerations[chartKey]) return false

    chartData.value = {
      ...chartData.value,
      [chartKey]: cloneSeries(payload[chartKey]),
    }
    chartModes[chartKey] = 'window'
    windowMeta[chartKey] = payload.meta
    return true
  }

  async function restoreChart(chartKey: string): Promise<boolean> {
    if (!(chartKey in chartGenerations)) return false
    invalidateChart(chartKey)
    const requestGeneration = chartGenerations[chartKey]
    if (!(chartKey in batchBaseline.value)) {
      const payload = await fetchCharts({
        view_mode: 'batch',
        batch_index: batchMeta.value?.batch_index ?? 0,
        batch_size: CHART_BATCH_SIZE,
      })
      if (requestGeneration !== chartGenerations[chartKey]) return false
      batchBaseline.value = {
        ...batchBaseline.value,
        [chartKey]: cloneSeries(payload[chartKey]),
      }
      if (!batchMeta.value) batchMeta.value = payload.meta
    }
    chartData.value = {
      ...chartData.value,
      [chartKey]: cloneSeries(batchBaseline.value[chartKey]),
    }
    chartModes[chartKey] = 'batch'
    delete windowMeta[chartKey]
    return true
  }

  return {
    chartData,
    batchMeta,
    windowMeta,
    chartModes,
    loadingBatch,
    loadBatch,
    loadWindow,
    restoreChart,
    invalidateChart,
    invalidateAll,
  }
}
