import type { WeaponInfo } from '../types';
import { useSimStore } from '../store/simStore';

interface Props {
  weapons: WeaponInfo[];
  simMode: boolean;  // true → show ammo counts, disable exhausted weapons
}

function shortName(label: string): string {
  // Strip parenthetical suffix: "9M317ME (Buk-M3)" → "9M317ME"
  const noParens = label.replace(/\s*\([^)]+\)/g, '').trim();
  // Stop before slash: "SM-6 / RIM-174 ERAM" → "SM-6"
  const noSlash = noParens.split(' / ')[0].trim();
  const words = noSlash.split(' ');
  if (words.length <= 2) return noSlash;
  return words.slice(0, 2).join(' ');
}

export function WeaponChips({ weapons, simMode }: Props) {
  const selectedWeaponKey = useSimStore(s => s.selectedWeaponKey);
  const setSelectedWeapon = useSimStore(s => s.setSelectedWeapon);

  if (!weapons.length) return null;

  return (
    <div style={{ marginTop: 8 }}>
      <div style={{
        fontFamily: '"Courier New", monospace',
        fontSize: 9, letterSpacing: 1, color: '#4a6a8a', marginBottom: 4,
      }}>
        WEAPON RING
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 3 }}>
        {weapons.map(w => {
          const exhausted = simMode && w.count === 0;
          const selected = selectedWeaponKey === w.key;
          return (
            <button
              key={w.key}
              disabled={exhausted}
              onClick={() => {
                if (selected) {
                  setSelectedWeapon(null, null);
                } else {
                  setSelectedWeapon(w.key, w.range_km);
                }
              }}
              title={`${w.label} — ${w.range_km} km${simMode ? ` (${w.count} rounds)` : ''}`}
              style={{
                background: selected ? '#0e2040' : 'transparent',
                border: `1px solid ${exhausted ? '#1a2334' : selected ? '#3366aa' : '#1e3347'}`,
                color: exhausted ? '#2a3848' : selected ? '#88aaff' : '#5a8aaa',
                fontFamily: '"Courier New", monospace',
                fontSize: 9, letterSpacing: 0.4,
                padding: '2px 6px',
                cursor: exhausted ? 'not-allowed' : 'pointer',
                textDecoration: exhausted ? 'line-through' : 'none',
                lineHeight: 1.5,
                whiteSpace: 'nowrap',
              }}
            >
              {shortName(w.label)}&nbsp;
              <span style={{ opacity: 0.65 }}>{w.range_km}km</span>
              {simMode && (
                <span style={{ opacity: 0.45, marginLeft: 2 }}>×{w.count}</span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
