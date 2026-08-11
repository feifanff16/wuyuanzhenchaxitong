import { describe, expect, it } from 'vitest'

import source from '../AdminView.vue?raw'

describe('AdminView manifest parameter contracts', () => {
  it('renders editable controls from manifest metadata with declared min/max limits', () => {
    expect(source).toContain('paramSchemaItems')
    expect(source).toContain('meta.editable === true')
    expect(source).toContain('暂无经负责人确认可编辑的参数')
    expect(source).toContain('meta.editable')
    expect(source).toContain("meta.type === 'boolean'")
    expect(source).toContain('meta.label')
    expect(source).toContain('meta.description')
    expect(source).toContain(':min="meta.min"')
    expect(source).toContain(':max="meta.max"')
    expect(source).toContain('validateParamsDraft')
  })
})
