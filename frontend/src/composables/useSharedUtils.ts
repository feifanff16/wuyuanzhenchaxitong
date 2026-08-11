/**
 * 三个验证页面（分选/识别/清洗）共享的工具函数。
 * 从 SortingVerifyView / RecognitionVerifyView / DataCleanVerifyView 提取，
 * 消除三份重复实现。
 */

import type { AlgorithmItem } from '@/types'

// ── CSV 解析 ────────────────────────────────────────────────────
type Row = Record<string, any>

export function parseCsv(text: string): Row[] {
  const lines = text.replace(/^\ufeff/, '').split(/\r?\n/).filter(Boolean)
  if (!lines.length) return []
  const headers = splitCsvLine(lines[0])
  return lines.slice(1).map(line => {
    const cells = splitCsvLine(line)
    const row: Row = {}
    headers.forEach((h, i) => row[h] = cells[i] ?? '')
    return row
  })
}

export function splitCsvLine(line: string): string[] {
  const out: string[] = []
  let cur = '', q = false
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]
    if (ch === '"' && line[i + 1] === '"') { cur += '"'; i++ }
    else if (ch === '"') q = !q
    else if (ch === ',' && !q) { out.push(cur); cur = '' }
    else cur += ch
  }
  out.push(cur)
  return out
}

export function csvEscape(v: any): string {
  const s = String(v ?? '')
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}

// ── 参数格式化 ──────────────────────────────────────────────────
export function normalizeParams(value: Record<string, any>): Record<string, any> {
  const r: Record<string, any> = {}
  Object.entries(value || {}).forEach(([k, v]) => {
    if (typeof v === 'boolean') r[k] = v
    else if (v === 'true') r[k] = true
    else if (v === 'false') r[k] = false
    else if (v === '' || v === null || v === undefined) r[k] = null
    else if (!Number.isNaN(Number(v)) && String(v).trim() !== '') r[k] = Number(v)
    else r[k] = v
  })
  return r
}

// ── 算法标签 ────────────────────────────────────────────────────
export function algoLabel(algo: AlgorithmItem): string {
  return `${algo.is_default ? '默认 · ' : ''}${algo.algorithm_name || algo.algorithm_id}`
}

// ── 学校元数据 ──────────────────────────────────────────────────
export const SCHOOL_ORDER = ['zhongshan', 'xidian', 'chengdian1', 'chengdian2']

export function schoolKey(algo: AlgorithmItem | null): string {
  if (!algo) return 'other'
  const id = `${algo.algorithm_id} ${algo.algorithm_name || ''}`.toLowerCase()
  if (id.includes('xidian') || id.includes('西安') || id.includes('西电')) return 'xidian'
  if (id.includes('chengdian1') || id.includes('电子科技大学1') || id.includes('成电1')) return 'chengdian1'
  if (id.includes('chengdian2') || id.includes('电子科技大学2') || id.includes('成电2')) return 'chengdian2'
  if (id.includes('zhongshan') || id.includes('中山')) return 'zhongshan'
  return 'other'
}

export function schoolRank(algo: AlgorithmItem): number {
  const i = SCHOOL_ORDER.indexOf(schoolKey(algo))
  return i >= 0 ? i : 99
}

interface SchoolMeta {
  badge: string
  name: string
  color: string
  desc: string
}

// 分选算法的学校描述
export function sortingSchoolMeta(algo: AlgorithmItem | null): SchoolMeta {
  if (!algo) return { badge: '', name: '--', color: '#64748B', desc: '' }
  const key = schoolKey(algo)
  const map: Record<string, SchoolMeta> = {
    zhongshan: { badge: '中山', name: '中山大学', color: '#007AFF', desc: '基于时序特征的未知雷达辐射源分选算法' },
    xidian: { badge: '西电', name: '西安电子科技大学', color: '#34C759', desc: '基于扫描波束特征的增量数据流聚类分选算法' },
    chengdian1: { badge: '成电1', name: '电子科技大学1', color: '#FF9500', desc: '脉冲动态关联分选算法' },
    chengdian2: { badge: '成电2', name: '电子科技大学2', color: '#AF52DE', desc: '基于多维参数聚簇分布的雷达辐射源分选算法' },
  }
  return map[key] || { badge: '算法', name: algo.algorithm_name || algo.algorithm_id, color: '#64748B', desc: algo.algorithm_id }
}

// 识别算法的学校描述（含按 algorithm_id 精确匹配）
const RECOGNITION_DESC_BY_ID: Record<string, string> = {
  zhongshan_recognition_v1: '基于重构双向循环神经网络的辐射源识别算法',
  xidian_cnn_transformer_identify: '基于CNN-Transformer混合模型的雷达辐射源识别算法',
  chengdian1_recognition_v1: '基于专家系统的雷达型号动态识别算法',
  chengdian2_recognition_v1: '基于多维参数聚族分布的雷达辐射源识别算法',
}

export function recognitionSchoolMeta(algo: AlgorithmItem | null): SchoolMeta {
  if (!algo) return { badge: '', name: '--', color: '#64748B', desc: '' }
  const key = schoolKey(algo)
  const base: SchoolMeta = sortingSchoolMeta(algo)
  // 识别页面用精确匹配的描述覆盖
  const preciseDesc = algo.algorithm_id ? RECOGNITION_DESC_BY_ID[algo.algorithm_id] : undefined
  return preciseDesc ? { ...base, desc: preciseDesc } : base
}

// ── 散点图数值提取 ──────────────────────────────────────────────
export function num(v: any): number {
  const n = Number(v)
  return Number.isFinite(n) ? n : NaN
}

export function finiteColumn(row: Row, key: string): number {
  const v = row[key]
  if (v === undefined || v === null || v === '') return NaN
  return num(v)
}

export function toaMs(row: Row): number {
  const s = finiteColumn(row, 'toa_s'); if (Number.isFinite(s)) return s * 1000
  const us = finiteColumn(row, 'toa_us'); if (Number.isFinite(us)) return us / 1000
  const toa = finiteColumn(row, 'TOA')
  if (Number.isFinite(toa)) return Math.abs(toa) < 1 ? toa * 1000 : toa / 1000
  return NaN
}

export function rfGHz(row: Row): number {
  const mhz = finiteColumn(row, 'rf_MHz'); if (Number.isFinite(mhz)) return mhz / 1000
  const rf = finiteColumn(row, 'RF'); if (Number.isFinite(rf)) return rf / 1000
  const cf = finiteColumn(row, 'CF')
  if (Number.isFinite(cf)) {
    const abs = Math.abs(cf)
    if (abs >= 1e6) return cf / 1e9
    if (abs < 100) return cf
    return cf / 1000
  }
  return NaN
}

// ── 参数输入回退值 ──────────────────────────────────────────────
type PreviousValueInput = HTMLInputElement & { _previousValue?: string }

export function rememberInputValue(event: Event): void {
  const target = event.target
  if (target instanceof HTMLInputElement) {
    (target as PreviousValueInput)._previousValue = target.value
  }
}

export function previousInputNumber(event?: Event): number {
  const target = event?.target
  if (!(target instanceof HTMLInputElement)) return Number.NaN
  return Number((target as PreviousValueInput)._previousValue)
}
