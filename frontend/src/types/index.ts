export interface PaginationInfo {
  page: number
  page_size: number
  total: number
  total_pages: number
}

export interface PaginatedResponse<T> {
  data: T[]
  pagination: PaginationInfo
}

export interface TaskListItem {
  task_id: string
  task_name: string
  task_time: string
  status: string
  has_standard_file?: boolean
  data_summary?: {
    total_pulses?: number
    emitter_count?: number
    target_count?: number
  }
  created_by?: string
  created_at: string
}

export interface TaskDetail extends TaskListItem {
  data_source?: string
  task_area?: string
  description?: string
  analysis_summary?: Record<string, any>
  updated_at: string
  archived_at?: string
}

export interface UserInfo {
  user_id: string
  username: string
  role: string
  display_name?: string
  /** 学校归属：chengdian1/chengdian2/xidian/zhongshan/dongnan；admin/无归属用户为 null */
  school?: string | null
}

/** A persisted recognition result after verification against a radar-library version. */
export interface RecognitionResult {
  result_id: string
  task_id?: string
  emitter_cluster_id?: string | null
  predicted_radar_id?: number | null
  canonical_name?: string | null
  display_name?: string | null
  /** Compatibility field retained for historical API consumers. */
  radar_type?: string | null
  platform_type?: string | null
  confidence?: number | null
  is_unknown?: boolean
  raw_class_index?: number | null
  raw_algorithm_label?: string | null
  radar_library_version?: number | null
  mapping_status?: string | null
  algorithm_id?: string | null
  rf_MHz?: number | null
  pw_us?: number | null
  doa_deg?: number | null
  is_confirmed?: boolean
  remark?: string | null
}

// ── Algorithm / Verification shared types ──────────────────────

/** Describes a single editable parameter in an algorithm's param_schema. */
export interface ParameterSchema {
  editable?: boolean
  type?: 'integer' | 'number' | 'boolean' | 'string' | 'null'
  label?: string
  description?: string
  default?: string | number | boolean | null
  min?: number
  max?: number
}

/** Algorithm metadata returned by the API. */
export interface AlgorithmItem {
  algorithm_id: string
  algorithm_name?: string
  algorithm_type: string
  is_default?: boolean
  params?: Record<string, any>
  param_schema?: Record<string, ParameterSchema>
  enabled?: boolean
}

/** Generic row type used in verification CSV previews. */
export type CsvRow = Record<string, any>
