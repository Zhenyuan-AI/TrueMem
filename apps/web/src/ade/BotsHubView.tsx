import { useState } from 'react'
import { type AdeBotItem, type AdeTeamItem } from './adeApi'
import { BotDirectoryView } from './BotDirectoryView'
import { PersonasLedgerView, type PersonaLedgerRow } from './PersonasLedgerView'
import { TeamSquadView } from './TeamSquadView'

export function BotsHubView({
  bots,
  teams,
  initialPersonas,
  initialPersonasTotal,
  initialDepartments,
  onSelectBot,
  onRefresh,
}: {
  bots: AdeBotItem[]
  teams: AdeTeamItem[]
  initialPersonas?: PersonaLedgerRow[]
  initialPersonasTotal?: number
  initialDepartments?: { id: string; name: string; function_tags?: string[]; members?: string[] }[]
  onSelectBot: (name: string) => void
  onRefresh: () => void
}) {
  const [sub, setSub] = useState<'fleet' | 'personas' | 'teams'>('fleet')

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div className="ade-subbar-strip">
        <button className={`ade-pill ${sub === 'fleet' ? 'active' : ''}`} onClick={() => setSub('fleet')}>
          全舰工位 ({bots.length})
        </button>
        <button className={`ade-pill ${sub === 'personas' ? 'active' : ''}`} onClick={() => setSub('personas')}>
          独立画像与信用账本 / 部门 / 退场档案
        </button>
        <button className={`ade-pill ${sub === 'teams' ? 'active' : ''}`} onClick={() => setSub('teams')}>
          团队群组 ({teams.length})
        </button>
      </div>
      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        {sub === 'fleet' && (
          <BotDirectoryView bots={bots} teams={teams} onSelectBot={onSelectBot} onRefresh={onRefresh} />
        )}
        {sub === 'personas' && (
          <PersonasLedgerView
            initialPersonas={initialPersonas}
            initialTotal={initialPersonasTotal}
            initialDepartments={initialDepartments}
          />
        )}
        {sub === 'teams' && <TeamSquadView bots={bots} teams={teams} onRefresh={onRefresh} />}
      </div>
    </div>
  )
}
