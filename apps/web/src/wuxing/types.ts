// O6-S7b：apps/gateway 五行 HTTP 契约 TS 类型镜像（与 core/contracts/wuxing.py 卡口 v1.0.0 / HTTP 契约 v0.2 逐字段对齐）。
// 仅类型，无运行时依赖；advisory_only 在所有输出类型上为 true（硬边界）。

export type WuxingKey = 'wood' | 'fire' | 'earth' | 'metal' | 'water'
export type CertaintyLevel = 'exact' | 'approx' | 'unknown'
export type DayBoundary = 'zi_chu' | 'midnight'
export type Gender = 'male' | 'female' | 'unknown'
export type AdviceTier = 'gentle_disperse' | 'harmonize_pivot' | 'heavy_assault_compound'
export type WuxingModule = 'natal' | 'transit' | 'effective' | 'diagnosis' | 'advice'

export interface PillarSlot {
  gan_zhi: string
  index0: number
}

export interface Pillars {
  year: PillarSlot
  month: PillarSlot
  day: PillarSlot
  hour: PillarSlot
}

export interface DayMaster {
  stem: string
  element: WuxingKey
  yin_yang: 'yin' | 'yang'
}

export interface YinYangVector {
  polarity: number
  temperature: number
  density: number
  velocity: number
}

export type WuxingScores = Record<WuxingKey, number>

export interface Certainty {
  level: CertaintyLevel
  reasons: string[]
  tz_assumed: boolean
}

export interface Provenance {
  engine_id: string
  engine_version: string
  contract_version: string
  algorithm_version?: string
  day_boundary?: DayBoundary
  t04_fixture?: string
  computed_at?: string
  input_hash?: string
  output_hash?: string
  calendar_table_version?: string
  calendar_table_sha256?: string
  doctrine_version?: string
  doctrine_sha256?: string
}

export interface NatalChart {
  natal_chart_id: string
  pillars: Pillars
  day_master: DayMaster
  natal_wuxing_scores: WuxingScores
  yin_yang_vector: YinYangVector
  certainty: Certainty
  provenance: Provenance
  ten_gods_profile?: Record<string, number>
  congenital_tendency?: string
  transcendence_alpha?: number
  advisory_only: true
}

export interface TransitState {
  at_local_iso: string
  day_pillar: PillarSlot
  flow: Record<WuxingKey, number>
  certainty: Certainty
  provenance: Provenance
  da_yun?: string
  liu_nian?: string
  advisory_only: true
}

export interface RevisionRequest {
  reason: string
  proposed_delta: Partial<Record<WuxingKey, number>>
}

export interface EffectiveChart {
  natal_chart_id: string
  revision: number
  effective_wuxing_scores: Record<WuxingKey, number>
  approval_receipt_ref?: string
  advisory_only: true
}

export interface WuxingDiagnosis {
  labels: string[]
  scores: Record<WuxingKey, number>
  certainty: Certainty
}

export interface SoftAdvice {
  advice_id: string
  text: string
  rank: number
  tiers: AdviceTier[]
  advisory_only: true
}

// ---- 请求体 ----
export interface BirthInputRequest {
  birth_local_iso: string
  time_zone?: string
  longitude?: number
  gender?: Gender
  day_boundary?: DayBoundary
  modules?: WuxingModule[]
}

export interface TransitRequest {
  natal: NatalChart
  at_local_iso: string
}

export interface ProposeEffectiveRequest {
  natal: NatalChart
  request: RevisionRequest
}

export interface DiagnoseRequest {
  natal: NatalChart
  effective?: EffectiveChart
}

export interface AdviseRequest {
  natal: NatalChart
  question: string
  context?: Record<string, unknown>
}

// ---- 响应信封 ----
export interface ErrorEnvelope {
  error: {
    code: string
    message: string
    field?: string
    request_id: string
  }
}

export interface CapabilitiesResponse {
  engine_id: string
  engine_version: string
  contract_version: string
  modules?: string[]
  deterministic?: boolean
  network?: boolean
  writes?: boolean
  enabled?: boolean
}

export interface ConformanceResponse {
  t04: { passed: number; total: number; golden_sha256?: string }
  determinism?: boolean
  contract_version?: string
}

export type GatewayErrorCode =
  | 'BAD_REQUEST'
  | 'UNAUTHENTICATED'
  | 'FORBIDDEN'
  | 'NOT_FOUND'
  | 'CONTRACT_VERSION_MISMATCH'
  | 'WUXING_CONTRACT_ERROR'
  | 'RATE_LIMITED'
  | 'INTERNAL_ERROR'
  | 'ADVISORY_BOUNDARY_VIOLATION'
  | 'ENGINE_UNAVAILABLE'
