import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import client from '@/api/client'
import ReportGenerateView from '@/views/ReportGenerateView.vue'
import reportSource from '@/views/ReportGenerateView.vue?raw'


vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { taskId: 'TASK_REPORT' } }),
}))

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
  },
}))

vi.mock('@/utils/error', () => ({ handleApiError: vi.fn() }))

vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<any>()
  return {
    ...actual,
    ElMessage: {
      success: vi.fn(),
      warning: vi.fn(),
      error: vi.fn(),
    },
  }
})


function arrangeGet({ directPdf = true, reason = '' }: { directPdf?: boolean; reason?: string }) {
  vi.mocked(client.get).mockImplementation(async (url: string) => {
    if (url === '/report-capabilities') {
      return { data: { direct_pdf: directPdf, browser_print: true, reason } } as any
    }
    if (url === '/tasks') {
      return { data: { data: [{ task_id: 'TASK_REPORT', task_name: '报告任务' }] } } as any
    }
    if (url === '/report-templates') {
      return { data: { templates: [{ template_id: 'template_default', template_name: '默认模板' }] } } as any
    }
    if (url.endsWith('/preview')) {
      return { data: { can_generate: true, issues: [], sections: [{ title: '预览', items: ['内容'] }] } } as any
    }
    if (url.endsWith('/reports')) return { data: { reports: [] } } as any
    throw new Error(`unexpected GET ${url}`)
  })
}


describe('ReportGenerateView', () => {
  beforeEach(() => vi.clearAllMocks())

  it('uses one viewport column with an internally scrolling preview', async () => {
    arrangeGet({})
    const wrapper = mount(ReportGenerateView, { global: { plugins: [ElementPlus] } })
    await flushPromises()

    expect(wrapper.find('.report-config-grid').exists()).toBe(true)
    expect(wrapper.find('.report-preview-card').exists()).toBe(true)
    expect(wrapper.find('.report-preview-scroll').exists()).toBe(true)
    expect(wrapper.find('.report-actions').exists()).toBe(true)
  })

  it('keeps page overflow hidden and assigns vertical scrolling to the preview', () => {
    expect(reportSource).toMatch(/\.report-view\s*\{[^}]*height:\s*100%[^}]*min-height:\s*0[^}]*overflow:\s*hidden/s)
    expect(reportSource).toMatch(/\.report-preview-scroll\s*\{[^}]*overflow-y:\s*auto/s)
  })

  it('wraps report actions instead of clipping them at narrow widths', () => {
    expect(reportSource).toMatch(/\.report-actions\s*\{[^}]*display:\s*flex[^}]*flex-wrap:\s*wrap[^}]*gap:\s*8px[^}]*justify-content:\s*flex-end/s)
  })

  it('caps exceptionally long feedback while preserving preview space', () => {
    expect(reportSource).toMatch(/\.report-feedback\s*\{[^}]*flex:\s*0\s+1\s+auto[^}]*min-height:\s*0[^}]*max-height:\s*min\([^}]*vh[^}]*\)[^}]*overflow-y:\s*auto/s)
    expect(reportSource).toMatch(/\.report-preview-card\s*\{[^}]*flex:\s*1\s+1\s+0[^}]*min-height:\s*160px/s)
  })

  it('PDF转换不可用时禁用直接下载并展示原因，保留浏览器打印', async () => {
    arrangeGet({ directPdf: false, reason: '缺少 Pango/Cairo 系统库' })
    const wrapper = mount(ReportGenerateView, { global: { plugins: [ElementPlus] } })
    await flushPromises()

    expect(wrapper.get('[data-test=direct-pdf]').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('缺少 Pango/Cairo 系统库')
    expect(wrapper.find('[data-test=browser-print]').exists()).toBe(true)
  })

  it('部分报告生成后显示缺失提醒并保留报告ID', async () => {
    arrangeGet({})
    vi.mocked(client.post).mockResolvedValue({
      data: {
        status: 'partial',
        message: '已输出不完整快报',
        issues: ['缺少识别结果'],
        report: { report_id: 'REPORT_PARTIAL', report_name: 'partial.docx' },
      },
    } as any)
    const wrapper = mount(ReportGenerateView, { global: { plugins: [ElementPlus] } })
    await flushPromises()

    await wrapper.get('[data-test=generate-report]').trigger('click')
    await flushPromises()

    expect(ElMessage.warning).toHaveBeenCalledWith('已输出不完整快报')
    expect(wrapper.text()).toContain('缺少识别结果')
    expect((wrapper.vm as any).latestReportId).toBe('REPORT_PARTIAL')
  })

  it('生成失败时显示服务端明确错误', async () => {
    arrangeGet({})
    vi.mocked(client.post).mockRejectedValue({ response: { data: { detail: '快报正文与不完整兜底均生成失败' } } })
    const wrapper = mount(ReportGenerateView, { global: { plugins: [ElementPlus] } })
    await flushPromises()

    await wrapper.get('[data-test=generate-report]').trigger('click')
    await flushPromises()

    expect(ElMessage.error).toHaveBeenCalledWith('快报正文与不完整兜底均生成失败')
  })

  it('点击浏览器打印时先同步打开窗口，再异步加载打印内容', async () => {
    arrangeGet({ directPdf: false, reason: '转换组件不可用' })
    vi.mocked(client.post).mockResolvedValue({
      data: {
        status: 'completed',
        message: '报告已生成',
        issues: [],
        report: { report_id: 'REPORT_PRINT', report_name: 'print.docx' },
      },
    } as any)
    const baseGet = vi.mocked(client.get).getMockImplementation()!
    let resolvePrint!: (value: any) => void
    vi.mocked(client.get).mockImplementation((url: string, ...args: any[]) => {
      if (url.endsWith('/print')) {
        return new Promise(resolve => { resolvePrint = resolve }) as any
      }
      return baseGet(url, ...args) as any
    })
    const printWindow = { opener: window, location: { href: '' }, close: vi.fn() }
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(printWindow as any)
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:print-report') })
    const wrapper = mount(ReportGenerateView, { global: { plugins: [ElementPlus] } })
    await flushPromises()
    await wrapper.get('[data-test=generate-report]').trigger('click')
    await flushPromises()

    const click = wrapper.get('[data-test=browser-print]').trigger('click')
    expect(openSpy).toHaveBeenCalledOnce()
    expect(resolvePrint).toBeTypeOf('function')
    resolvePrint({ data: '<html>report</html>' })
    await click
    await flushPromises()

    expect(printWindow.opener).toBeNull()
    expect(printWindow.location.href).toBe('blob:print-report')
    vi.unstubAllGlobals()
  })
})
