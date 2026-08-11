/**
 * 把数值格式化为固定小数位字符串。非数值（null/undefined/NaN/非数字字符串）统一返回 fallback（默认 '-'）。
 */
export function formatDecimal(value: unknown, digits = 4, fallback = '-'): string {
  const n = Number(value)
  if (!Number.isFinite(n)) return fallback
  return n.toFixed(digits)
}

/**
 * 把比率格式化为百分比字符串。
 * 约定：metrics 里的比率字段统一用小数表示（0.96 表示 96%）。
 * - 输入 0.96 → "96.0%"
 * - 输入 1.0  → "100.0%"
 * - 输入 1.5  → "150.0%"（>1 视为已经是小数比率，不除以 100，避免误判）
 * - 输入 96   → "96.0%"（整数且 ≥ 1 视为已经是百分数）
 * 这个约定在所有验证页统一：metrics 字段尽量用小数比率（0-1），少量历史字段用整数百分比也能正确显示。
 */
export function formatPercent(value: unknown, digits = 1, fallback = '--'): string {
  // null/undefined/空字符串直接返回 fallback（Number(null)===0 会误判）
  if (value === null || value === undefined || value === '') return fallback
  const n = Number(value)
  if (!Number.isFinite(n)) return fallback
  // 约定：metrics 比率字段用小数（0-1）。整数 ≥ 2（如 96）才视为已经是百分数；
  // 0 和 1 视为比率（0% 和 100%），避免 1.0 被误判为 1%。
  const isIntegerPercent = Number.isInteger(n) && Math.abs(n) >= 2
  const percent = isIntegerPercent ? n : n * 100
  return `${percent.toFixed(digits)}%`
}

/**
 * 格式化 [min, max] 区间字符串。
 */
export function formatRange(min: unknown, max: unknown, digits = 4, fallback = '--'): string {
  const lo = Number(min), hi = Number(max)
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return fallback
  return `${lo.toFixed(digits)} ~ ${hi.toFixed(digits)}`
}

/**
 * 格式化置信度（0-1 的小数，显示为百分比）。
 */
export function formatConfidence(value: unknown, digits = 2, fallback = '--'): string {
  return formatPercent(value, digits, fallback)
}

export type VerificationMetricState = 'value' | 'unavailable' | 'missing' | 'invalid'

export interface VerificationMetricDisplay {
  state: VerificationMetricState
  text: string
}

/**
 * 验证页指标统一四态。undefined 表示算法未提供；missing 由调用方在缺真值时显式给出；
 * null、空串、非有限数及非 number/string 类型表示算法提供了不可用值。
 */
export function verificationMetric(
  value: unknown,
  formatter: (value: number) => string = value => String(value),
  missing = false,
): VerificationMetricDisplay {
  if (missing) return { state: 'missing', text: '无真值，无法计算' }
  if (value === undefined) return { state: 'unavailable', text: '算法未提供' }
  if (value === null) return { state: 'invalid', text: '指标值无效' }
  let number: number
  if (typeof value === 'number') {
    number = value
  } else if (typeof value === 'string' && value.trim() !== '') {
    number = Number(value)
  } else {
    return { state: 'invalid', text: '指标值无效' }
  }
  if (!Number.isFinite(number)) return { state: 'invalid', text: '指标值无效' }
  return { state: 'value', text: formatter(number) }
}

/** 任务/分析状态 → Element Plus el-tag type */
export function statusType(status: string): 'success' | 'warning' | 'danger' | 'info' {
  switch (status) {
    case 'completed': return 'success'
    case 'analyzing':
    case 'preprocessing': return 'warning'
    case 'failed': return 'danger'
    case 'cancelled': return 'info'
    default: return 'info'
  }
}

/** 任务/分析状态 → 中文标签 */
export function statusLabel(status: string): string {
  const map: Record<string, string> = {
    created: '已创建',
    data_imported: '数据已导入',
    preprocessing: '预处理中',
    analyzing: '分析中',
    completed: '已完成',
    failed: '失败',
    archived: '已归档',
    running: '运行中',
    success: '成功',
    cancelled: '已取消',
    pending: '等待中',
  }
  return map[status] || status
}
