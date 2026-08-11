import { describe, expect, it } from 'vitest'
import { useIndependentAxisZoom } from '../useIndependentAxisZoom'

describe('useIndependentAxisZoom', () => {
  it('只切换指定轴并允许 X/Y 同时激活', () => {
    const zoom = useIndependentAxisZoom()

    expect(zoom.getState('rf_toa')).toMatchObject({
      x: { enabled: true },
      y: { enabled: true },
    })

    zoom.toggleAxis('rf_toa', 'x')
    expect(zoom.getState('rf_toa').x.enabled).toBe(false)
    expect(zoom.getState('rf_toa').y.enabled).toBe(true)

    zoom.toggleAxis('rf_toa', 'y')
    expect(zoom.getState('rf_toa').x.enabled).toBe(false)
    expect(zoom.getState('rf_toa').y.enabled).toBe(false)

    zoom.toggleAxis('rf_toa', 'x')
    zoom.toggleAxis('rf_toa', 'y')
    expect(zoom.getState('rf_toa').x.enabled).toBe(true)
    expect(zoom.getState('rf_toa').y.enabled).toBe(true)
  })

  it('切换 Y 轴时保留 X/Y 已形成的范围', () => {
    const zoom = useIndependentAxisZoom()
    zoom.captureRanges('rf_toa', [
      { id: 'xInside', startValue: 10, endValue: 20 },
      { id: 'yInside', startValue: 30, endValue: 40 },
    ])

    zoom.toggleAxis('rf_toa', 'y')

    expect(zoom.getState('rf_toa')).toEqual({
      x: { enabled: true, startValue: 10, endValue: 20 },
      y: { enabled: false, startValue: 30, endValue: 40 },
    })
  })

  it('一张图的切换和还原不影响其他图', () => {
    const zoom = useIndependentAxisZoom()
    zoom.captureRanges('rf_toa', [
      { id: 'xSlider', startValue: 10, endValue: 20 },
      { id: 'ySlider', startValue: 30, endValue: 40 },
    ])
    zoom.captureRanges('rf_pw', [
      { id: 'xSlider', startValue: 50, endValue: 60 },
    ])
    zoom.toggleAxis('rf_toa', 'x')
    zoom.resetChartZoom('rf_toa')

    expect(zoom.getState('rf_toa')).toEqual({
      x: { enabled: true },
      y: { enabled: true },
    })
    expect(zoom.getState('rf_pw').x).toEqual({
      enabled: true,
      startValue: 50,
      endValue: 60,
    })
  })

  it('生成四个稳定 id 的 dataZoom 并分别反映两轴开关', () => {
    const zoom = useIndependentAxisZoom()
    zoom.toggleAxis('rf_toa', 'x')

    const options = zoom.buildDataZoomOptions('rf_toa')
    expect(options.map(item => item.id)).toEqual([
      'xSlider',
      'xInside',
      'ySlider',
      'yInside',
    ])
    expect(options.filter(item => String(item.id).startsWith('x')))
      .toEqual(expect.arrayContaining([
        expect.objectContaining({ disabled: true }),
      ]))
    expect(options.filter(item => String(item.id).startsWith('y')))
      .toEqual(expect.arrayContaining([
        expect.objectContaining({ disabled: false }),
      ]))
  })

  it('轴开启时允许鼠标按住拖动平移，关闭时同步禁止平移', () => {
    const zoom = useIndependentAxisZoom()
    let options = zoom.buildDataZoomOptions('rf_toa')
    expect(options.find(item => item.id === 'xInside')).toMatchObject({
      moveOnMouseMove: true,
    })

    zoom.toggleAxis('rf_toa', 'x')
    options = zoom.buildDataZoomOptions('rf_toa')
    expect(options.find(item => item.id === 'xInside')).toMatchObject({
      moveOnMouseMove: false,
    })
  })

  it('忽略非法范围且不覆盖最近一次合法范围', () => {
    const zoom = useIndependentAxisZoom()
    expect(zoom.updateAxisRange('rf_toa', 'x', 10, 20)).toBe(true)
    expect(zoom.updateAxisRange('rf_toa', 'x', 30, 20)).toBe(false)
    expect(zoom.updateAxisRange('rf_toa', 'x', Number.NaN, 40)).toBe(false)
    expect(zoom.getState('rf_toa').x).toEqual({
      enabled: true,
      startValue: 10,
      endValue: 20,
    })
  })

  it('还原数值范围时保留两个轴的开关状态', () => {
    const zoom = useIndependentAxisZoom()
    zoom.updateAxisRange('rf_toa', 'x', 10, 20)
    zoom.updateAxisRange('rf_toa', 'y', 30, 40)
    zoom.toggleAxis('rf_toa', 'y')

    zoom.clearChartRanges('rf_toa')

    expect(zoom.getState('rf_toa')).toEqual({
      x: { enabled: true },
      y: { enabled: false },
    })
  })

  it('矩形框选不捕获已关闭轴的范围', () => {
    const zoom = useIndependentAxisZoom()
    zoom.toggleAxis('rf_toa', 'y')

    const changed = zoom.captureRanges('rf_toa', [
      { id: 'xSlider', startValue: 1, endValue: 2 },
      { id: 'ySlider', startValue: 3, endValue: 4 },
    ])

    expect(changed).toEqual(['x'])
    expect(zoom.getState('rf_toa')).toEqual({
      x: { enabled: true, startValue: 1, endValue: 2 },
      y: { enabled: false },
    })
  })
})
