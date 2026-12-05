// Scenario builder: goals per side (coalition-wide or per nation), with a
// "suggest" button backed by the setup advisor (sim/engine/advisor.py).
import { useState } from 'react';
import type { BuilderUnit, Objective, SideGoal } from '../types';

export type GoalDraft = Pick<SideGoal, 'type' | 'objective_id' | 'priority'> &
  Partial<Pick<SideGoal, 'ground_count' | 'air_count' | 'naval_count'>>;
export type GoalBook = Record<string, GoalDraft[]>;   // owner (side or nation id) → goals

const TYPES: SideGoal['type'][] = ['hold', 'capture', 'patrol', 'surveil', 'intercept', 'strike'];
const NEEDS_OBJ = new Set(['hold', 'capture', 'patrol', 'surveil', 'strike']);
const STANCES = ['defensive', 'balanced', 'offensive'] as const;

interface Props {
  side: 'blue' | 'red';
  goals: GoalBook;
  onChange: (g: GoalBook) => void;
  objectives: Objective[];
  coalitions: Record<string, 'blue' | 'red' | null>;
  units: BuilderUnit[];
  mapId: string;
  apiBase: string;
}

const sel: React.CSSProperties = {
  background: '#0d1628', border: '1px solid #2a3e5a', color: '#c8d8f0',
  fontFamily: '"Courier New", monospace', fontSize: 10, padding: '2px 3px',
};
const btn = (color: string): React.CSSProperties => ({
  background: 'transparent', border: `1px solid ${color}`, color, cursor: 'pointer',
  fontFamily: '"Courier New", monospace', fontSize: 10, padding: '2px 6px', letterSpacing: 1,
});

export function BuilderGoals({ side, goals, onChange, objectives, coalitions, units, mapId, apiBase }: Props) {
  const [stance, setStance] = useState<typeof STANCES[number]>('defensive');
  const [why, setWhy] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const members = Object.entries(coalitions).filter(([, s]) => s === side).map(([c]) => c);
  const unitNations = units.filter(u => u.side === side && u.nation).map(u => u.nation!) ;
  const owners = [side, ...[...new Set([...members, ...unitNations])].sort()];
  const isMine = (owner: string) => owners.includes(owner);
  const [addOwner, setAddOwner] = useState<string>(side);
  const [addType, setAddType] = useState<SideGoal['type']>('hold');
  const [addObj, setAddObj] = useState<string>('');
  const objName = (id: string | null) => (id ? objectives.find(o => o.id === id)?.name ?? id : '');

  const suggest = async () => {
    setBusy(true);
    try {
      const co = {
        blue: Object.entries(coalitions).filter(([, s]) => s === 'blue').map(([c]) => c),
        red: Object.entries(coalitions).filter(([, s]) => s === 'red').map(([c]) => c),
      };
      const res = await fetch(`${apiBase}/advisor/goals`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          side, stance, objectives, coalitions: co, map: mapId,
          units: units.map(u => ({ side: u.side, unit_type: u.unit_type, unit_class: u.unit_class, nation: u.nation })),
        }),
      }).then(r => r.json());
      // Replace this side's goals (coalition-wide + its nations); keep the other side's
      const kept = Object.fromEntries(Object.entries(goals).filter(([o]) => !isMine(o)));
      onChange({ ...kept, ...(res.goals ?? {}) });
      setWhy(res.rationale ?? []);
    } finally {
      setBusy(false);
    }
  };

  const remove = (owner: string, idx: number) => {
    const list = (goals[owner] ?? []).filter((_, i) => i !== idx).map((g, i) => ({ ...g, priority: i + 1 }));
    onChange({ ...goals, [owner]: list });
  };
  const add = () => {
    if (NEEDS_OBJ.has(addType) && !addObj) return;
    const list = goals[addOwner] ?? [];
    onChange({ ...goals, [addOwner]: [...list, { type: addType, objective_id: NEEDS_OBJ.has(addType) ? addObj : null, priority: list.length + 1 }] });
  };

  const mine = owners.flatMap(o => (goals[o] ?? []).map((g, i) => ({ owner: o, g, i })))
    .sort((a, b) => a.g.priority - b.g.priority);

  return (
    <div style={{ padding: '6px 12px', display: 'flex', flexDirection: 'column', gap: 5 }}>
      <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
        <select value={stance} onChange={e => setStance(e.target.value as typeof STANCES[number])} style={{ ...sel, flex: 1 }}>
          {STANCES.map(s => <option key={s} value={s}>{s.toUpperCase()}</option>)}
        </select>
        <button onClick={suggest} disabled={busy || objectives.length === 0} style={btn('#aa88ff')}>
          {busy ? '…' : '✦ SUGGEST'}
        </button>
      </div>
      {why.length > 0 && (
        <div style={{ fontSize: 9, color: '#6a7aaa', lineHeight: 1.4, borderLeft: '2px solid #3a2a6a', paddingLeft: 5 }}>
          {why.map((w, i) => <div key={i}>{w}</div>)}
        </div>
      )}
      {mine.length === 0 && (
        <div style={{ fontSize: 10, color: '#3a5a7a' }}>No goals for {side.toUpperCase()} — suggest or add below.</div>
      )}
      {mine.map(({ owner, g, i }) => (
        <div key={`${owner}-${i}`} style={{ display: 'flex', gap: 4, alignItems: 'center', fontSize: 10 }}>
          <span style={{ color: '#4a6a8a', minWidth: 20 }}>P{g.priority}</span>
          <span style={{ color: '#c8d8f0', minWidth: 58 }}>{g.type.toUpperCase()}</span>
          <span style={{ flex: 1, color: '#8aa8c8', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {objName(g.objective_id)}
          </span>
          <span style={{ color: '#4a6a8a', fontSize: 9 }}>{owner === side ? 'ALL' : owner.slice(0, 3).toUpperCase()}</span>
          <button onClick={() => remove(owner, i)} style={{ ...btn('#884444'), padding: '0 4px' }}>×</button>
        </div>
      ))}
      <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap' }}>
        <select value={addOwner} onChange={e => setAddOwner(e.target.value)} style={sel}>
          {owners.map(o => <option key={o} value={o}>{o === side ? 'COALITION' : o.toUpperCase()}</option>)}
        </select>
        <select value={addType} onChange={e => setAddType(e.target.value as SideGoal['type'])} style={sel}>
          {TYPES.map(t => <option key={t} value={t}>{t.toUpperCase()}</option>)}
        </select>
        {NEEDS_OBJ.has(addType) && (
          <select value={addObj} onChange={e => setAddObj(e.target.value)} style={{ ...sel, maxWidth: 110 }}>
            <option value="">— objective —</option>
            {objectives.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
          </select>
        )}
        <button onClick={add} style={btn('#22cc66')}>+</button>
      </div>
    </div>
  );
}
