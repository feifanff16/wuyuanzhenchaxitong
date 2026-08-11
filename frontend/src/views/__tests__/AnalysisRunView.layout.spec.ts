import { describe, expect, it } from 'vitest'

import source from '../AnalysisRunView.vue?raw'

describe('AnalysisRunView horizontal flow layout', () => {
  it('lays out all analysis steps in one horizontally scrollable row', () => {
    expect(source).toContain('class="analysis-flow-scroll"')
    expect(source).toContain('class="analysis-flow"')
    expect(source).toContain('role="list"')
    expect(source).toContain('role="listitem"')
    expect(source).toMatch(/\.analysis-flow-scroll\s*\{[^}]*overflow-x:auto/)
    expect(source).toMatch(/\.analysis-flow\s*\{[^}]*display:grid[^}]*grid-template-columns:repeat\(6,minmax\(120px,1fr\)\)[^}]*min-width:720px/)
    expect(source).toMatch(/\.step-row\s*\{[^}]*flex-direction:column[^}]*align-items:center/)
    expect(source).toContain('.step-row:not(:last-child)::after')
  })
})
