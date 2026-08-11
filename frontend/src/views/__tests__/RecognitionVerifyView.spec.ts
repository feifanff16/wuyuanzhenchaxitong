import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import RecognitionVerifyView from '../verification/RecognitionVerifyView.vue'
import client from '@/api/client'

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
  },
}))

vi.mock('element-plus', () => ({
  ElMessage: {
    success: vi.fn(),
    error: vi.fn(),
  },
}))

const SlotHost = defineComponent({
  setup(_props, { slots }) {
    return () => h('div', slots.default?.())
  },
})

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

const algorithmsResponse = {
  data: {
    algorithms: [
      {
        algorithm_id: 'xidian_cnn_transformer_identify',
        algorithm_name: 'Xidian CNN-Transformer radar identification',
        algorithm_type: 'recognition',
        enabled: true,
        is_default: true,
        params: { confidence_threshold: 0.5 },
        param_schema: {
          confidence_threshold: { name: 'confidence_threshold', editable: true, type: 'number' },
        },
      },
      {
        algorithm_id: 'zhongshan_recognition_v1',
        algorithm_name: 'Zhongshan recognition',
        algorithm_type: 'recognition',
        enabled: true,
        is_default: false,
        params: { model_path: 'rbirnn.pt' },
        param_schema: {
          model_path: { name: 'model_path', label: '模型路径', editable: true, type: 'string' },
        },
      },
    ],
  },
}

function mountRecognition() {
  return mount(RecognitionVerifyView, {
    global: {
      stubs: {
        'el-empty': true,
        'el-progress': true,
        'el-table': true,
        'el-table-column': true,
        'el-radio-group': SlotHost,
        'el-radio-button': SlotHost,
        'el-switch': true,
      },
    },
  })
}

describe('RecognitionVerifyView algorithm list', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(client.get).mockResolvedValue(algorithmsResponse)
    vi.mocked(client.post).mockResolvedValue({ data: { run_id: 'RUN_RECOGNITION' } })
    vi.mocked(client.put).mockResolvedValue({ data: { message: 'ok' } })
  })
  afterEach(() => vi.useRealTimers())

  it('uses the sorting-style config card above recognition results without charts', async () => {
    const wrapper = mountRecognition()
    await flushPromises()

    expect(wrapper.find('.algo-page-header').exists()).toBe(false)
    const config = wrapper.get('.recognition-config-cell .recognition-config-card')
    expect(config.find('.algo-actions').exists()).toBe(true)

    ;(wrapper.vm as any).currentState.runResponse = { status: 'success' }
    await nextTick()

    expect(config.find('.native-progress-card').exists()).toBe(true)
    expect(wrapper.find('v-chart').exists()).toBe(false)
    const results = wrapper.get('.results-panel')
    expect(config.element.compareDocumentPosition(results.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('同一单位存在多个识别记录时只展示一个，并优先保留系统默认算法', async () => {
    const wrapper = mountRecognition()
    await flushPromises()

    const tabs = wrapper.findAll('[role=tab]')
    expect(tabs).toHaveLength(2)
    expect(tabs.filter(tab => tab.text().includes('西安电子科技大学'))).toHaveLength(1)
    expect((wrapper.vm as any).selectedAlgorithmId).toBe('xidian_cnn_transformer_identify')
  })

  it('各学校识别算法卡片使用中文算法名称而不透传英文名称', async () => {
    vi.mocked(client.get).mockResolvedValue({
      data: {
        algorithms: [
          { algorithm_id: 'zhongshan_recognition', algorithm_name: 'Zhongshan recurrent recognition', algorithm_type: 'recognition', enabled: true, is_default: true },
          { algorithm_id: 'xidian_recognition', algorithm_name: 'Xidian CNN Transformer recognition', algorithm_type: 'recognition', enabled: true },
          { algorithm_id: 'chengdian1_recognition', algorithm_name: 'UESTC expert recognition', algorithm_type: 'recognition', enabled: true },
          { algorithm_id: 'chengdian2_recognition', algorithm_name: 'UESTC multidimensional recognition', algorithm_type: 'recognition', enabled: true },
        ],
      },
    } as any)

    const wrapper = mountRecognition()
    await flushPromises()

    expect(wrapper.findAll('.algorithm-name').map(node => node.text())).toEqual([
      '基于重构双向循环神经网络的辐射源识别算法',
      '基于CNN-Transformer混合模型的雷达辐射源识别算法',
      '基于专家系统的雷达型号动态识别算法',
      '基于多维参数聚簇分布的雷达辐射源识别算法',
    ])
    expect(wrapper.text()).not.toContain('Zhongshan recurrent recognition')
  })

  it('uses one top recognition switch per school and exposes path parameters', async () => {
    const wrapper = mountRecognition()
    await flushPromises()
    expect(wrapper.findAll('[role=tab]')).toHaveLength(2)
    await wrapper.findAll('[role=tab]').find(tab => tab.text().includes('中山大学'))!.trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('模型路径')
    expect(wrapper.text()).not.toContain('选择识别算法')
  })

  it('switching school preserves input data and clears only algorithm-specific state', async () => {
    const wrapper = mountRecognition()
    await flushPromises()
    const vm = wrapper.vm as any
    vm.selectedFile = new File(['pulse_index,toa_us\n1,1'], 'input.csv', { type: 'text/csv' })
    vm.inputRows = [{ pulse_index: '1', toa_us: '1' }]
    vm.modelFile = new File(['model'], 'model.pth')
    vm.runResponse = { status: 'success' }
    await nextTick()

    await wrapper.findAll('[role=tab]').find(tab => tab.text().includes('中山大学'))!.trigger('click')
    await nextTick()

    expect(vm.selectedFile?.name).toBe('input.csv')
    expect(vm.inputRows).toHaveLength(1)
    expect(vm.modelFile).toBeNull()
    expect(vm.runResponse).toBeNull()
    expect(client.post).not.toHaveBeenCalled()
  })

  it('开始识别只提交 lab run，不修改默认算法或触发一键分析', async () => {
    vi.useFakeTimers()
    vi.mocked(client.get).mockImplementation(async (url: string) => (
      url === '/algorithms'
        ? algorithmsResponse
        : { data: { run_id: 'RUN_RECOGNITION', status: 'success', result: { rows: [] }, metrics: {} } }
    ))
    const wrapper = mountRecognition()
    await flushPromises()
    ;(wrapper.vm as any).selectedFile = new File(['pulse_index,toa_us\n1,1'], 'input.csv', { type: 'text/csv' })
    await nextTick()

    await wrapper.get('.run-action').trigger('click')
    await flushPromises()
    expect(client.post).toHaveBeenCalledTimes(1)
    expect(client.post).toHaveBeenCalledWith('/lab/runs', expect.any(FormData), { timeout: 60000 })
    expect(client.put).not.toHaveBeenCalled()
    expect(vi.mocked(client.post).mock.calls.some(([url]) => String(url).includes('/analysis/run'))).toBe(false)
    await vi.advanceTimersByTimeAsync(1200)
    await flushPromises()
  })

  it('保存默认参数只调用参数端点', async () => {
    const wrapper = mountRecognition()
    await flushPromises()
    const saveButton = wrapper.findAll('.algo-actions .btn-secondary')[0]
    expect(saveButton).toBeTruthy()
    await saveButton!.trigger('click')
    await flushPromises()

    expect(client.put).toHaveBeenCalledTimes(1)
    expect(client.put).toHaveBeenCalledWith('/algorithms/xidian_cnn_transformer_identify/params', {
      params: { confidence_threshold: 0.5 },
    })
    expect(client.post).not.toHaveBeenCalled()
    expect(vi.mocked(client.put).mock.calls.some(([url]) => String(url).includes('/default'))).toBe(false)
  })

  it('保存非默认算法参数后保持选择和算法专属运行状态', async () => {
    const wrapper = mountRecognition()
    await flushPromises()
    await wrapper.findAll('[role=tab]').find(tab => tab.text().includes('中山大学'))!.trigger('click')
    const vm = wrapper.vm as any
    vm.modelFile = new File(['model'], 'model.pth')
    vm.runResponse = { status: 'success' }
    vm.progress = 66
    vm.runText = '识别完成'
    await nextTick()
    vi.clearAllMocks()

    await wrapper.findAll('.algo-actions .btn-secondary')[0]!.trigger('click')
    await flushPromises()

    expect(vm.selectedAlgorithmId).toBe('zhongshan_recognition_v1')
    expect(vm.paramsDraft).toEqual({ model_path: 'rbirnn.pt' })
    expect(vm.modelFile?.name).toBe('model.pth')
    expect(vm.runResponse).toEqual({ status: 'success' })
    expect(vm.progress).toBe(66)
    expect(vm.runText).toBe('识别完成')
    expect(client.put).toHaveBeenCalledWith('/algorithms/zhongshan_recognition_v1/params', {
      params: { model_path: 'rbirnn.pt' },
    })
    expect(client.get).not.toHaveBeenCalled()
    expect(client.post).not.toHaveBeenCalled()
  })

  it('invalidates a pending start response after switching algorithms', async () => {
    const wrapper = mountRecognition()
    await flushPromises()
    const vm = wrapper.vm as any
    vm.selectedFile = new File(['pulse_index,toa_us\n1,1'], 'input.csv', { type: 'text/csv' })
    await nextTick()
    vi.clearAllMocks()
    const pendingPost = deferred<{ data: { run_id: string } }>()
    vi.mocked(client.post).mockImplementationOnce(() => pendingPost.promise as any)

    await wrapper.get('.run-action').trigger('click')
    await nextTick()
    await wrapper.findAll('[role=tab]').find(tab => tab.text().includes('中山大学'))!.trigger('click')
    pendingPost.resolve({ data: { run_id: 'RUN_A' } })
    await flushPromises()

    expect(vm.selectedAlgorithmId).toBe('zhongshan_recognition_v1')
    expect(vm.currentRunId).toBe('')
    expect(vm.runResponse).toBeNull()
    expect(vm.progress).toBe(0)
    expect(vm.runText).toBe('等待运行')
    expect(vm.running).toBe(false)
    expect(client.get).not.toHaveBeenCalled()
  })

  it('invalidates a pending poll response after switching algorithms', async () => {
    vi.useFakeTimers()
    const pendingPoll = deferred<{ data: Record<string, any> }>()
    const wrapper = mountRecognition()
    await flushPromises()
    const vm = wrapper.vm as any
    vm.selectedFile = new File(['pulse_index,toa_us\n1,1'], 'input.csv', { type: 'text/csv' })
    await nextTick()
    vi.clearAllMocks()
    vi.mocked(client.post).mockResolvedValueOnce({ data: { run_id: 'RUN_A' } })
    vi.mocked(client.get).mockImplementation(() => pendingPoll.promise as any)

    await wrapper.get('.run-action').trigger('click')
    await flushPromises()
    await vi.advanceTimersByTimeAsync(1200)
    await wrapper.findAll('[role=tab]').find(tab => tab.text().includes('中山大学'))!.trigger('click')
    pendingPoll.resolve({ data: { status: 'success', result: { rows: [{ radar_type: 'A' }] } } })
    await flushPromises()

    expect(vm.selectedAlgorithmId).toBe('zhongshan_recognition_v1')
    expect(vm.currentRunId).toBe('')
    expect(vm.runResponse).toBeNull()
    expect(vm.progress).toBe(0)
    expect(vm.runText).toBe('等待运行')
    expect(vm.running).toBe(false)
  })

  it('does not let a late cancel response overwrite a newly started algorithm run', async () => {
    const pendingCancel = deferred<{ data: Record<string, any> }>()
    const wrapper = mountRecognition()
    await flushPromises()
    const vm = wrapper.vm as any
    vm.selectedFile = new File(['pulse_index,toa_us\n1,1'], 'input.csv', { type: 'text/csv' })
    vm.running = true
    vm.currentRunId = 'RUN_A'
    vm.runResponse = { status: 'running' }
    vm.progress = 48
    vm.runText = '正在识别 A'
    await nextTick()
    vi.clearAllMocks()
    vi.mocked(client.post).mockImplementation((url: string) => (
      url === '/lab/runs/RUN_A/cancel'
        ? pendingCancel.promise as any
        : Promise.resolve({ data: { run_id: 'RUN_B' } }) as any
    ))

    await wrapper.get('.run-action').trigger('click')
    expect(client.post).toHaveBeenCalledWith('/lab/runs/RUN_A/cancel', {}, { timeout: 60000 })

    await wrapper.findAll('[role=tab]').find(tab => tab.text().includes('中山大学'))!.trigger('click')
    await nextTick()
    await wrapper.get('.run-action').trigger('click')
    await flushPromises()
    expect(vm.selectedAlgorithmId).toBe('zhongshan_recognition_v1')
    expect(vm.running).toBe(true)
    expect(vm.currentRunId).toBe('RUN_B')
    expect(vm.runResponse).toBeNull()
    expect(vm.progress).toBe(35)
    expect(vm.runText).toBe('识别算法运行中...')

    pendingCancel.resolve({ data: { status: 'cancelled', run_id: 'RUN_A' } })
    await flushPromises()

    expect(vm.selectedAlgorithmId).toBe('zhongshan_recognition_v1')
    expect(vm.running).toBe(true)
    expect(vm.currentRunId).toBe('RUN_B')
    expect(vm.runResponse).toBeNull()
    expect(vm.progress).toBe(35)
    expect(vm.runText).toBe('识别算法运行中...')
  })

  it('clears the native model input so the same file can be selected again', async () => {
    const wrapper = mountRecognition()
    await flushPromises()
    const zhongshanTab = wrapper.findAll('[role=tab]').find(tab => tab.text().includes('中山大学'))!
    await zhongshanTab.trigger('click')
    const model = new File(['model'], 'model.pth')
    const modelInput = wrapper.get('input[accept*=".pth"]')
    Object.defineProperty(modelInput.element, 'files', { configurable: true, value: [model] })
    await modelInput.trigger('change')
    expect((wrapper.vm as any).modelFile?.name).toBe('model.pth')

    await zhongshanTab.trigger('click')
    expect((wrapper.vm as any).modelFile).toBeNull()
    expect((modelInput.element as HTMLInputElement).value).toBe('')

    await modelInput.trigger('change')
    expect((wrapper.vm as any).modelFile?.name).toBe('model.pth')
  })
})
