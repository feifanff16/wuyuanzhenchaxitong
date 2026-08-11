import { describe, expect, it } from 'vitest'

import layout from '@/layouts/AppLayout.vue?raw'
import router from '@/router/index.ts?raw'

describe('radar library navigation', () => {
  it('uses a separate route and menu without replacing the target library', () => {
    expect(layout).toContain("path: '/targets', label: '目标库'")
    expect(layout).toContain("path: '/radar-library', label: '雷达型号库'")
    expect(router).toContain("path: 'radar-library'")
    expect(router).toContain("name: 'RadarLibrary'")
    expect(router).toContain("@/views/RadarLibraryView.vue")
  })
})
