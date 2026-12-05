// Pending decisions for human sides (engine/decisions.py) and the delegation
// settings that decide what the player is asked about in the clash phase.
import { useSimStore } from '../store/simStore';
import type { Side } from '../types';

const API = 'http://localhost:8000';
const MONO = { fontFamily: '"Courier New", monospace' } as const;
const SIDE_COLOR: Record<Side, string> = { blue: '#4488ff', red: '#ff4444' };
const LEVEL_LABEL: Record<string, string> = {
  ask: 'ASK', ask_major: 'ASK IF MAJOR', inform: 'INFORM', auto: 'AUTO',
};

/** Cards for decisions waiting on the player; resumes the sim when the queue it paused for is empty. */
export function DecisionPanel() {
  const decisions = useSimStore(s => s.decisions);
  const pending = decisions?.pending ?? [];
  if (pending.length === 0) return null;

  const answer = async (id: string, option: string) => {
    await fetch(`${API}/decisions/${id}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ option }),
    });
    if (pending.length === 1 && decisions.paused_for_decision) {
      await fetch(`${API}/sim/start`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    }
  };

  return (
    <div style={{
      position: 'absolute', top: 16, left: '50%', transform: 'translateX(-50%)', width: 420, zIndex: 20,
      display: 'flex', flexDirection: 'column', gap: 8, ...MONO,
    }}>
      {pending.map(d => (
        <div key={d.id} style={{
          background: 'rgba(14,10,4,0.96)', border: `1px solid ${SIDE_COLOR[d.side]}`,
          boxShadow: '0 0 18px rgba(255,170,60,0.25)', padding: '10px 12px',
        }}>
          <div style={{ color: '#ddaa44', fontSize: 10, letterSpacing: 2, marginBottom: 4 }}>
            DECISION REQUIRED · <span style={{ color: SIDE_COLOR[d.side] }}>{d.side.toUpperCase()}</span>
            {decisions.paused_for_decision && <span style={{ color: '#dd7744' }}> · SIM PAUSED</span>}
          </div>
          <div style={{ color: '#e8e0c8', fontSize: 12, marginBottom: 4 }}>{d.title}</div>
          {d.detail && <div style={{ color: '#8a8a6a', fontSize: 10, marginBottom: 8 }}>{d.detail}</div>}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {d.options.map(o => {
              const rec = o.id === d.recommended;
              return (
                <button key={o.id} onClick={() => answer(d.id, o.id)} style={{
                  textAlign: 'left', background: rec ? '#2a1e08' : 'transparent',
                  border: `1px solid ${rec ? '#ddaa44' : '#3a3a2a'}`, color: '#e8e0c8',
                  ...MONO, fontSize: 11, padding: '5px 8px', cursor: 'pointer',
                }}>
                  {o.label}{rec && <span style={{ color: '#ddaa44' }}> · recommended</span>}
                  {o.effect && <div style={{ color: '#8a8a6a', fontSize: 10 }}>{o.effect}</div>}
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

/** Delegation settings: which sides are human and what the AI may decide alone. */
export function DelegationPanel() {
  const decisions = useSimStore(s => s.decisions);
  if (!decisions?.policy) return null;

  const set = (side: Side, body: object) =>
    fetch(`${API}/delegation/${side}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
  const selStyle: React.CSSProperties = {
    background: '#0a1020', border: '1px solid #1e3050', color: '#8aaac8', ...MONO, fontSize: 10, padding: '2px 4px',
  };

  return (
    <div style={{
      position: 'absolute', top: 16, left: 660, width: 330, zIndex: 10,
      background: 'rgba(8,12,22,0.94)', border: '1px solid #1e2e4a', ...MONO, fontSize: 11, color: '#8aaac8',
    }}>
      <div style={{ padding: '8px 12px', borderBottom: '1px solid #1e2e4a', color: '#c8ddf0', letterSpacing: 1 }}>
        DELEGATION
      </div>
      {(['blue', 'red'] as Side[]).map(side => {
        const p = decisions.policy[side];
        return (
          <div key={side} style={{ padding: '8px 12px', borderBottom: '1px solid #111e30' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
              <span style={{ color: SIDE_COLOR[side], flex: 1, letterSpacing: 1 }}>{side.toUpperCase()}</span>
              <label style={{ fontSize: 10, cursor: 'pointer' }}>
                <input type="checkbox" checked={p.human} onChange={e => set(side, { human: e.target.checked })} /> HUMAN
              </label>
              <label style={{ fontSize: 10, cursor: p.human ? 'pointer' : 'default', opacity: p.human ? 1 : 0.4 }}>
                <input type="checkbox" checked={p.auto_pause} disabled={!p.human}
                  onChange={e => set(side, { auto_pause: e.target.checked })} /> AUTO-PAUSE
              </label>
            </div>
            {!p.human && <div style={{ fontSize: 10, color: '#3a5a7a' }}>AI side: decides everything itself.</div>}
            {p.human && Object.entries(decisions.categories).map(([cat, label]) => (
              <div key={cat} style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 3 }}>
                <span style={{ flex: 1, fontSize: 10, color: label.includes('reserved') ? '#3a5a7a' : '#8aaac8' }}>{label}</span>
                <select value={p.levels[cat] ?? 'auto'} style={selStyle}
                  onChange={e => set(side, { levels: { [cat]: e.target.value } })}>
                  {decisions.levels.map(l => <option key={l} value={l}>{LEVEL_LABEL[l] ?? l}</option>)}
                </select>
              </div>
            ))}
          </div>
        );
      })}
    </div>
  );
}
