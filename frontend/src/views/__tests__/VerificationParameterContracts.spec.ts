import { describe, expect, it } from 'vitest'

import cleanSource from '../verification/DataCleanVerifyView.vue?raw'
import recognitionSource from '../verification/RecognitionVerifyView.vue?raw'
import sortingSource from '../verification/SortingVerifyView.vue?raw'

describe('verification page parameter governance', () => {
  it.each([
    ['sorting', sortingSource],
    ['recognition', recognitionSource],
  ])('%s only exposes fields explicitly approved by manifest metadata', (_name, source) => {
    expect(source).toContain('param_schema')
    expect(source).toContain('meta.editable === true')
    expect(source).toContain('该算法未定义运行参数')
  })

  it('shows both cleaning thresholds and no owner-confirmation empty state', () => {
    expect(cleanSource).toContain('structureGapThreshold')
    expect(cleanSource).toContain('outlier_z_cutoff')
    expect(cleanSource).toContain('结构连续性阈值')
    expect(cleanSource).toContain('离群点 Z 阈值')
    expect(cleanSource).not.toContain('暂无经负责人确认可编辑')
  })

  it('does not enforce invented cleaning parameter ranges', () => {
    expect(cleanSource).not.toContain('min="0.0001"')
    expect(cleanSource).not.toContain('max="0.002"')
    expect(cleanSource).not.toContain('min="0"')
  })

  it('saves only editable fields while full defaults remain available to lab runs', () => {
    expect(sortingSource).toContain('editableParams')
    expect(recognitionSource).toContain('editableParams')
    expect(sortingSource).toContain("form.append('params', JSON.stringify(normalizeParams(paramsDraft.value)))")
    expect(recognitionSource).toContain("form.append('params', JSON.stringify(normalizeParams(paramsDraft.value)))")
    expect(cleanSource).toContain('Object.fromEntries(cleanEditableKeys.value')
  })

  it('keeps recognition path parameters governed by the schema and visible', () => {
    expect(recognitionSource).toContain('paramTypeFor')
    expect(recognitionSource).toContain('model_path')
    expect(recognitionSource).not.toContain('hideParamKey')
  })
})
