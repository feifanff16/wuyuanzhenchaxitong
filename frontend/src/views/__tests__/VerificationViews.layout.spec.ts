import { describe, expect, it } from 'vitest'

import clean from '../verification/DataCleanVerifyView.vue?raw'
import sorting from '../verification/SortingVerifyView.vue?raw'
import recognition from '../verification/RecognitionVerifyView.vue?raw'

describe('verification views layout contracts', () => {
  it('keeps form copy and controls at readable desktop sizes', () => {
    for (const source of [clean, sorting, recognition]) {
      expect(source).not.toMatch(/font-size:\s*(9|10)px/)
      expect(source).not.toContain('height:26px')
    }
    expect(sorting).toContain('min-height:36px')
    expect(recognition).toContain('min-height:36px')
  })

  it('uses one scroll owner instead of clipping fixed-height result tables', () => {
    expect(sorting).not.toContain('.sort-sidebar, .sort-main { min-height:0; overflow:auto; }')
    expect(recognition).not.toContain('.recognition-sidebar, .recognition-main { min-height:0; overflow:auto; }')
    expect(sorting).not.toMatch(/\.table-wrap\s*\{[^}]*max-height:/)
    expect(recognition).not.toMatch(/\.table-wrap\s*\{[^}]*max-height:/)
  })

  it('exposes accessible file and download controls with selected filenames', () => {
    expect(clean).toContain('aria-label="下载清洗后数据"')
    expect(clean).toContain('aria-label="下载噪声数据"')
    for (const source of [sorting, recognition]) {
      expect(source).toMatch(/<button[^>]*class="file-input"/)
      expect(source).toContain('selectedFile.name')
    }
    expect(recognition).toContain('modelFile.name')
  })

  it('makes execution the primary recognition action and export secondary', () => {
    expect(recognition).toContain('class="btn btn-primary"')
    expect(recognition).toContain('class="btn btn-secondary" :disabled="!resultRows.length" @click="exportRows"')
  })

  it('uses the shared top switch panel and removes the recognition selector sidebar', () => {
    expect(recognition).toContain('AlgorithmSwitchPanel')
    expect(recognition).toContain(':items="recognitionSwitchItems"')
    expect(recognition).not.toContain('选择识别算法')
    expect(recognition).not.toContain('class="recognition-sidebar"')
    expect(recognition).toContain('class="recognition-algorithm-switch"')
    expect(recognition).not.toContain('.school-algo-list')
  })

  it('uses the shared top switch panel and removes the sorting selector sidebar', () => {
    expect(sorting).toContain('AlgorithmSwitchPanel')
    expect(sorting).toContain(':items="sortingSwitchItems"')
    expect(sorting).not.toContain('选择分选算法')
    expect(sorting).not.toContain('class="sort-sidebar"')
    expect(sorting).toContain('class="sorting-algorithm-switch"')
  })

  it('places the two data-cleaning ECharts in a responsive two-column grid', () => {
    expect(clean).toContain('class="clean-chart-grid"')
    expect(clean.match(/<v-chart/g)).toHaveLength(2)
    expect(clean).toContain('data-chart-key="clean_before"')
    expect(clean).toContain('data-chart-key="clean_after"')
    expect(clean).toMatch(/\.clean-chart-grid\s*\{[^}]*grid-template-columns:repeat\(2, minmax\(0, 1fr\)\)/)
    expect(clean).toMatch(/@media \(max-width:900px\)[\s\S]*\.clean-chart-grid\s*\{[^}]*grid-template-columns:1fr/)
  })

  it('contains the cleaning page in the viewport and gives result rows the scroll', () => {
    expect(clean).toMatch(/\.clean-page-native\s*\{[^}]*height:100%[^}]*min-height:0[^}]*overflow:hidden/)
    expect(clean).toMatch(/\.clean-sidebar\s*\{[^}]*align-self:stretch/)
    expect(clean).toMatch(/\.clean-main\s*\{[^}]*min-height:0[^}]*overflow:hidden/)
    expect(clean).toMatch(/\.clean-results-card\s*\{[^}]*flex:1[^}]*min-height:0/)
    expect(clean).not.toContain('height="300"')
  })

  it('removes explanatory and duplicate cleaning chart copy', () => {
    expect(clean).not.toContain('上传CSV文件')
    expect(clean).not.toContain('最多展示前 1,000 个有效点')
    expect(clean).not.toContain('图表 A ·')
    expect(clean).not.toContain('图表 B ·')
  })
})
