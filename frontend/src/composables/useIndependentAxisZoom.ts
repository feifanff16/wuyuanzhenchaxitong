import { reactive } from 'vue'

export type AxisName = 'x' | 'y'

export interface AxisZoomState {
  enabled: boolean
  startValue?: number
  endValue?: number
}

export interface ChartZoomState {
  x: AxisZoomState
  y: AxisZoomState
}

export interface DataZoomSnapshot {
  id?: string
  startValue?: number
  endValue?: number
}

export interface IndependentAxisZoomController {
  getState(chartKey: string): ChartZoomState
  toggleAxis(chartKey: string, axis: AxisName): void
  captureRanges(chartKey: string, snapshots: DataZoomSnapshot[]): AxisName[]
  updateAxisRange(
    chartKey: string,
    axis: AxisName,
    startValue: number,
    endValue: number,
  ): boolean
  clearChartRanges(chartKey: string): void
  resetChartZoom(chartKey: string): void
  buildDataZoomOptions(chartKey: string): Record<string, unknown>[]
}

function defaultChartState(): ChartZoomState {
  return {
    x: { enabled: true },
    y: { enabled: true },
  }
}

function rangeOptions(axis: AxisZoomState) {
  return {
    startValue: axis.startValue ?? null,
    endValue: axis.endValue ?? null,
  }
}

export function useIndependentAxisZoom(): IndependentAxisZoomController {
  const states = reactive<Record<string, ChartZoomState>>({})

  function getState(chartKey: string): ChartZoomState {
    if (!states[chartKey]) states[chartKey] = defaultChartState()
    return states[chartKey]
  }

  function toggleAxis(chartKey: string, axis: AxisName): void {
    const state = getState(chartKey)
    state[axis].enabled = !state[axis].enabled
  }

  function updateAxisRange(
    chartKey: string,
    axis: AxisName,
    startValue: number,
    endValue: number,
  ): boolean {
    if (!Number.isFinite(startValue) || !Number.isFinite(endValue) || startValue > endValue) {
      return false
    }
    const axisState = getState(chartKey)[axis]
    if (axisState.startValue === startValue && axisState.endValue === endValue) {
      return false
    }
    axisState.startValue = startValue
    axisState.endValue = endValue
    return true
  }

  function captureRanges(chartKey: string, snapshots: DataZoomSnapshot[]): AxisName[] {
    const changed = new Set<AxisName>()
    for (const snapshot of snapshots) {
      const axis: AxisName | undefined = snapshot.id?.startsWith('x')
        ? 'x'
        : snapshot.id?.startsWith('y')
          ? 'y'
          : undefined
      if (
        axis
        && getState(chartKey)[axis].enabled
        && typeof snapshot.startValue === 'number'
        && typeof snapshot.endValue === 'number'
        && updateAxisRange(chartKey, axis, snapshot.startValue, snapshot.endValue)
      ) {
        changed.add(axis)
      }
    }
    return [...changed]
  }

  function clearChartRanges(chartKey: string): void {
    const state = getState(chartKey)
    delete state.x.startValue
    delete state.x.endValue
    delete state.y.startValue
    delete state.y.endValue
  }

  function resetChartZoom(chartKey: string): void {
    states[chartKey] = defaultChartState()
  }

  function buildDataZoomOptions(chartKey: string): Record<string, unknown>[] {
    const state = getState(chartKey)
    const xRange = rangeOptions(state.x)
    const yRange = rangeOptions(state.y)
    return [
      {
        id: 'xSlider',
        type: 'slider',
        xAxisIndex: 0,
        bottom: 14,
        height: 16,
        handleSize: 14,
        show: state.x.enabled,
        disabled: !state.x.enabled,
        zoomOnMouseWheel: state.x.enabled,
        ...xRange,
      },
      {
        id: 'xInside',
        type: 'inside',
        xAxisIndex: 0,
        disabled: !state.x.enabled,
        zoomOnMouseWheel: state.x.enabled,
        moveOnMouseMove: state.x.enabled,
        ...xRange,
      },
      {
        id: 'ySlider',
        type: 'slider',
        yAxisIndex: 0,
        right: 10,
        width: 16,
        handleSize: 14,
        show: state.y.enabled,
        disabled: !state.y.enabled,
        zoomOnMouseWheel: state.y.enabled,
        ...yRange,
      },
      {
        id: 'yInside',
        type: 'inside',
        yAxisIndex: 0,
        disabled: !state.y.enabled,
        zoomOnMouseWheel: state.y.enabled,
        moveOnMouseMove: state.y.enabled,
        ...yRange,
      },
    ]
  }

  return {
    getState,
    toggleAxis,
    captureRanges,
    updateAxisRange,
    clearChartRanges,
    resetChartZoom,
    buildDataZoomOptions,
  }
}
