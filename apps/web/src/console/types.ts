// O6-Orca 控制台：数据类型（与 apps/gateway/relay_store.py WorkerRecord.to_public 及
// plugins/wuxing_diagnosis/engine/bot_ecology_driver.py compute_bot_live_profile 字段对齐）。
// 所有五行相关字段均为 advisory_only 展示，不构成决策依据，也不提供孤立算命表单。

export interface RelayWorker {
  workerId: string
  organ: string
  capabilities: string[]
  mode: string
  status: string
  online: boolean
  heartbeatAgeSec: number | null
}

export interface DailyStance {
  archetype: string
  decisionBias: string
  preferredTasks: string
  watchout: string
}

export interface PeerPick {
  bot: string
  relation: string
  score: number | null
}

export interface BotLiveProfile {
  bot: string
  birthLocalIso: string
  birthSource: string
  todayDayPillar: string
  dayMasterZh: string
  dominantElement: string
  dominantElementZh: string
  weakElementZh: string
  liveScores: Record<string, number>
  stance: DailyStance
  advisoryOnly: boolean
  handoffPeers: PeerPick[]
  reviewPeers: PeerPick[]
}

export const ELEMENT_ORDER = ['wood', 'fire', 'earth', 'metal', 'water'] as const

export const ELEMENT_ZH: Record<string, string> = {
  wood: '木',
  fire: '火',
  earth: '土',
  metal: '金',
  water: '水',
}
