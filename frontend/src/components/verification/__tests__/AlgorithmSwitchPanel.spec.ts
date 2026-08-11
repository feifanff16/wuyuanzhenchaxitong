import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AlgorithmSwitchPanel from '../AlgorithmSwitchPanel.vue'
import componentSource from '../AlgorithmSwitchPanel.vue?raw'

const items = [
  { id: 'zhongshan', school: '中山大学', name: '分选算法' },
  { id: 'xidian', school: '西安电子科技大学', name: 'CNN-Transformer' },
]

describe('AlgorithmSwitchPanel', () => {
  it('renders an accessible selected tab and emits the clicked id', async () => {
    const wrapper = mount(AlgorithmSwitchPanel, {
      props: { items, modelValue: 'zhongshan' },
    })
    const tabs = wrapper.findAll('[role=tab]')
    expect(tabs).toHaveLength(2)
    expect(tabs[0].attributes('aria-selected')).toBe('true')
    expect(tabs[0].text()).toContain('当前')
    await tabs[1].trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['xidian'])
  })

  it('uses focusable native buttons for the algorithm tabs', () => {
    const wrapper = mount(AlgorithmSwitchPanel, {
      props: { items, modelValue: 'xidian' },
      attachTo: document.body,
    })
    const tabs = wrapper.findAll('[role=tab]')
    expect(tabs).toHaveLength(2)
    tabs.forEach(tab => {
      expect(tab.element.tagName).toBe('BUTTON')
      expect(tab.attributes('type')).toBe('button')
      expect(tab.attributes('tabindex')).not.toBe('-1')
    })
    const secondTab = tabs[1].element as HTMLButtonElement
    secondTab.focus()
    expect(document.activeElement).toBe(secondTab)
    expect(wrapper.get('[role=tablist]').attributes('aria-label')).toBe('算法切换')
  })

  it('uses a grid track that can shrink below the preferred 180px width', () => {
    expect(componentSource).toContain('minmax(min(180px, 100%), 1fr)')
  })
})
