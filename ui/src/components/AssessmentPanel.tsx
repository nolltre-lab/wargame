// Indicators & warnings: each side's read of each enemy nation's intent,
// built only from that side's own intel picture (engine/intent.py).
import { useState } from 'react';
import { useSimStore } from '../store/simStore';
import type { Side, ThreatAssessment } from '../types';

const LEVEL_COLOR: Record<string, string> = {
  LOW: '#4a6a8a', ELEVATED: '#ddcc44', HIGH: '#ff8833', IMMINENT: '#ff3333',
};
const SIDE_COLOR: Record<Side, string> = { blue: '#4488ff', red: '#ff4444' };

function Row({ a, side }: { a: ThreatAssessment; side: Side }) {
  const objectives = useSimStore(s => s.objectives);
  const target = a.likely_target ? objectives.find(o => o.id === a.likely_target)?.name ?? a.likely_target : null;
  return (
    <div style={{ padding: '5px 10px', borderBottom: '1px solid #111e30' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <span style={{ color: SIDE_COLOR[side], fontSize: 10 }}>{side.toUpperCase()} on</span>
        <span style={{ flex: 1, color: '#c8d8f0', fontSize: 11, letterSpacing: 1 }}>{a.about.toUpperCase()}</span>
        <span style={{
          color: '#081018', background: LEVEL_COLOR[a.level] ?? '#888', fontSize: 10,
          padding: '1px 5px', letterSpacing: 1, fontWeight: 'bold',
        }}>{a.level}</span>
        <span style={{ color: '#4a6a8a', fontSize: 10, minWidth: 26, textAlign: 'right' }}>{a.score.toFixed(1)}</span>
      </div>
      {target && <div style={{ color: '#ddaa44', fontSize: 10, marginTop: 2 }}>likely target: {target}</div>}
      {a.indicators.slice(0, 3).map((i, k) => (
        <div key={k} style={{ color: '#6a8aaa', fontSize: 10, marginTop: 1 }}>· {i.detail}</div>
      ))}
    </div>
  );
}

export function AssessmentPanel() {
  const assessments = useSimStore(s => s.assessments);
  const perspective = useSimStore(s => s.perspective);
  const [open, setOpen] = useState(true);
  const sides: Side[] = perspective === 'god' ? ['blue', 'red'] : [perspective];
  const rows = sides.flatMap(side => (assessments[side] ?? []).map(a => ({ side, a })));
  if (rows.length === 0) return null;
  return (
    <div style={{
      position: 'absolute', top: 16, right: 56, width: 300, zIndex: 10,
      background: 'rgba(8,12,22,0.92)', border: '1px solid #1e2e4a',
      fontFamily: '"Courier New", monospace', color: '#8aaac8',
    }}>
      <div onClick={() => setOpen(o => !o)} style={{
        padding: '6px 10px', borderBottom: open ? '1px solid #1e2e4a' : 'none',
        color: '#c8ddf0', letterSpacing: 1, fontSize: 11, cursor: 'pointer', display: 'flex', justifyContent: 'space-between',
      }}>
        <span>INTEL ASSESSMENT</span><span style={{ color: '#4a6a8a' }}>{open ? '▾' : '▸'}</span>
      </div>
      {open && rows.map(({ side, a }) => <Row key={`${side}-${a.about}`} a={a} side={side} />)}
    </div>
  );
}
