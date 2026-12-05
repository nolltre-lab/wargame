import type { BuilderUnit, BuilderMission, MissionType, UnitTypeInfo, Objective, WeaponInfo } from '../types';
import { WeaponChips } from './WeaponChips';
import { useSimStore } from '../store/simStore';
import { unitCost, fmtMusd } from '../lib/costs';

const SIDE_COLOR = { blue: '#4488ff', red: '#ff4444' };

const MISSION_OPTS: { value: MissionType | ''; label: string }[] = [
  { value: '',            label: '— none —' },
  { value: 'secure',      label: 'SECURE (objective)' },
  { value: 'defend',      label: 'DEFEND (objective)' },
  { value: 'patrol',      label: 'PATROL (objective)' },
  { value: 'area_patrol', label: 'PATROL (area — at spawn)' },
  { value: 'intercept',   label: 'INTERCEPT (nearest)' },
  { value: 'escort',      label: 'ESCORT (unit)' },
];

type WeaponLibEntry = { label: string; range_km: number; target_classes: string[]; category: string; cost_musd?: number };

interface Props {
  unit: BuilderUnit;
  typeInfo: UnitTypeInfo;
  weaponLib: Record<string, WeaponLibEntry>;
  objectives: Objective[];
  allUnits: BuilderUnit[];
  nationOptions: string[];                       // coalition members for this unit's side
  onNationChange: (nation: string | null) => void;
  onLoadoutChange: (loadout: string) => void;
  onAirborneChange: (val: boolean) => void;
  onMissionChange: (mission: BuilderMission | null) => void;
  onDelete: () => void;
  onClose: () => void;
}

function Bar({ value, max, color, label, suffix = '' }: {
  value: number; max: number; color: string; label: string; suffix?: string;
}) {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
  return (
    <div style={{ marginBottom: 6 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', color: '#4a6a8a', fontSize: 10, marginBottom: 2 }}>
        <span>{label}</span>
        <span style={{ color }}>{Math.round(value)}{suffix} / {Math.round(max)}{suffix}</span>
      </div>
      <div style={{ background: '#0d1628', border: '1px solid #1e2e4a', height: 5 }}>
        <div style={{ width: `${pct}%`, height: '100%', background: color }} />
      </div>
    </div>
  );
}

export function BuilderUnitPanel({
  unit, typeInfo, weaponLib, objectives, allUnits,
  nationOptions, onNationChange,
  onLoadoutChange, onAirborneChange, onMissionChange, onDelete, onClose,
}: Props) {
  const setSelectedWeapon = useSimStore(s => s.setSelectedWeapon);

  const presets = typeInfo?.loadout_presets ?? {};
  const presetKeys = Object.keys(presets);
  const activeLoadout = unit.loadout || presetKeys[0] || '';
  const preset = presets[activeLoadout];

  const maxHp = typeInfo?.default_hp ?? 100;
  // Ground-based intercept units (SAM batteries) start in passive EMCON mode
  const startEmcon = !((typeInfo as unknown as Record<string, unknown>)?.intercept_capable && unit.unit_class === 'ground');

  const magEntries = Object.entries(preset?.magazines ?? {}).filter(([, v]) => v !== undefined && v !== null);
  const weapons: WeaponInfo[] = magEntries
    .filter(([wname]) => wname in weaponLib)
    .map(([wname, count]) => ({
      key: wname,
      label: weaponLib[wname].label,
      range_km: weaponLib[wname].range_km,
      count: count as number,
      category: weaponLib[wname].category,
      target_classes: weaponLib[wname].target_classes,
    }))
    .sort((a, b) => b.range_km - a.range_km);

  const mission = unit.initial_mission;
  const needsObj  = ['secure', 'defend', 'patrol'].includes(mission?.type ?? '');
  const needsUnit = mission?.type === 'escort';

  const selectStyle: React.CSSProperties = {
    width: '100%',
    background: '#0d1628',
    border: '1px solid #2a3e5a',
    color: '#c8d8f0',
    fontFamily: '"Courier New", monospace',
    fontSize: 12,
    padding: '4px 6px',
    marginBottom: 3,
  };

  return (
    <div style={{
      position: 'absolute', top: 16, right: 16, zIndex: 10,
      background: 'rgba(8, 12, 22, 0.93)',
      border: '1px solid #1e2e4a',
      color: '#c8d8f0',
      fontFamily: '"Courier New", monospace',
      fontSize: 12,
      padding: '10px 14px',
      minWidth: 260,
      maxWidth: 300,
      userSelect: 'none',
    }}>
      {/* Header */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <div style={{ color: '#4a6a8a', letterSpacing: 2, fontSize: 10 }}>
          SCENARIO BUILDER  ·  UNIT CONFIG
        </div>
        <button
          onClick={onClose}
          style={{
            background: 'transparent', border: 'none', color: '#4a6a8a',
            cursor: 'pointer', fontSize: 14, padding: '0 2px', lineHeight: 1,
          }}
        >×</button>
      </div>

      {/* Unit name */}
      <div style={{ color: SIDE_COLOR[unit.side], fontWeight: 'bold', marginBottom: 6 }}>
        [{unit.side.toUpperCase()}] {unit.name}
      </div>

      {/* Nation — empty = inferred at load (territory under the unit, else nearest friendly objective) */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <span style={{ color: '#4a6a8a', fontSize: 10 }}>NATION</span>
        <select
          value={unit.nation ?? ''}
          onChange={e => onNationChange(e.target.value || null)}
          style={{ ...selectStyle, flex: 1, width: 'auto' }}
        >
          <option value="">— auto —</option>
          {[...new Set([...nationOptions, ...(unit.nation ? [unit.nation] : [])])].map(n => (
            <option key={n} value={n}>{n.replace(/_/g, ' ').toUpperCase()}</option>
          ))}
        </select>
      </div>

      {/* Bars */}
      {/* Procurement cost estimate: formation (unit_size) + current loadout */}
      {typeInfo.unit_cost_musd !== undefined && (() => {
        const c = unitCost(typeInfo, unit.loadout, weaponLib);
        return (
          <div style={{ fontSize: 10, color: '#6a8aaa', marginBottom: 8 }}
            title={typeInfo.cost_note ? `Estimate: ${typeInfo.cost_note}` : 'Estimate'}>
            {typeInfo.unit_size?.label ?? 'unit'} · {fmtMusd(c.platform)}
            {c.loadout > 0 && <> + loadout {fmtMusd(c.loadout)}</>}
            <span style={{ color: '#88bbee' }}> = {fmtMusd(c.total)}</span>
          </div>
        );
      })()}

      <Bar value={maxHp} max={maxHp} color="#22cc66" label="INTEGRITY" />
      <Bar value={100} max={100} color="#22cc66" label="FUEL" suffix="%" />

      {/* Munitions */}
      {magEntries.length > 0 && (
        <div style={{ marginBottom: 8 }}>
          <div style={{ color: '#4a6a8a', fontSize: 10, marginBottom: 4 }}>MUNITIONS</div>
          {magEntries.map(([key, count]) => (
            <div key={key} style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 2, fontSize: 11 }}>
              <span style={{ color: '#4a6a8a' }}>{key.toUpperCase()}</span>
              <span style={{ color: '#88bbee' }}>{count}</span>
            </div>
          ))}
        </div>
      )}

      {/* Weapon ring chips */}
      {weapons.length > 0 && <WeaponChips weapons={weapons} simMode={false} />}

      {/* Loadout tabs */}
      {presetKeys.length > 1 && (
        <div style={{ marginTop: 10, marginBottom: 8 }}>
          <div style={{ color: '#4a6a8a', fontSize: 10, marginBottom: 4, letterSpacing: 1 }}>LOADOUT</div>
          <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
            {presetKeys.map(key => {
              const isCurrent = key === activeLoadout;
              return (
                <button
                  key={key}
                  onClick={() => { onLoadoutChange(key); setSelectedWeapon(null, null); }}
                  style={{
                    padding: '3px 7px', fontSize: 10, letterSpacing: 0.5,
                    cursor: 'pointer', fontFamily: '"Courier New", monospace',
                    background: isCurrent ? '#001a30' : '#060c18',
                    border: isCurrent ? '1px solid #4488ff' : '1px solid #1e2e4a',
                    color: isCurrent ? '#4488ff' : '#4a6a8a',
                  }}
                >
                  {isCurrent ? '● ' : ''}{key}
                </button>
              );
            })}
          </div>
          {preset && (
            <div style={{ fontSize: 10, color: '#3a5a7a', marginTop: 4 }}>{preset.label}</div>
          )}
        </div>
      )}

      {/* Badges */}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
        {typeInfo?.data_link && (
          <div style={{
            padding: '2px 6px', fontSize: 9, letterSpacing: 1,
            border: '1px solid #2255aa', color: '#4488ff', background: '#050d1a',
          }}>◈ DATA LINK</div>
        )}
        <div style={{
          padding: '2px 6px', fontSize: 9, letterSpacing: 1,
          border: startEmcon ? '1px solid #aa8800' : '1px solid #226622',
          color: startEmcon ? '#ddaa22' : '#44cc66',
          background: startEmcon ? '#0d0800' : '#041004',
        }}>
          {startEmcon ? '◉ EMITTING' : '◎ EMCON (passive start)'}
        </div>
      </div>

      {/* Static info table */}
      <table style={{ width: '100%', borderCollapse: 'collapse', marginBottom: 10 }}>
        <tbody>
          {([
            ['TYPE', `${unit.unit_class.toUpperCase()} / ${unit.unit_type}`],
            ['POS',  `${unit.lat.toFixed(3)}° ${unit.lon.toFixed(3)}°`],
            ['RCS',  `${typeInfo?.rcs?.toFixed(0) ?? '—'} m²`],
          ] as [string, string][]).map(([k, v]) => (
            <tr key={k}>
              <td style={{ color: '#4a6a8a', paddingRight: 8, paddingBottom: 2, whiteSpace: 'nowrap' }}>{k}</td>
              <td style={{ paddingBottom: 2 }}>{v}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {/* Airborne toggle for air units */}
      {unit.unit_class === 'air' && (
        <div style={{ display: 'flex', gap: 4, marginBottom: 8 }}>
          {([false, true] as const).map(val => (
            <button
              key={String(val)}
              onClick={() => onAirborneChange(val)}
              style={{
                flex: 1, padding: '4px',
                background: unit.airborne === val ? (val ? '#001a3a' : '#1a1000') : 'transparent',
                border: `1px solid ${unit.airborne === val ? (val ? '#4488ff' : '#ddaa22') : '#1e2e4a'}`,
                color: unit.airborne === val ? (val ? '#4488ff' : '#ddaa22') : '#4a6a8a',
                fontFamily: '"Courier New", monospace', fontSize: 10, cursor: 'pointer', letterSpacing: 1,
              }}
            >
              {val ? '✈ AIRBORNE' : '⬛ GROUND'}
            </button>
          ))}
        </div>
      )}

      {/* Starting mission */}
      <div style={{ borderTop: '1px solid #1e2e4a', paddingTop: 8, marginBottom: 8 }}>
        <div style={{ color: '#4a6a8a', fontSize: 10, marginBottom: 4, letterSpacing: 1 }}>STARTING MISSION</div>

        <select
          value={mission?.type ?? ''}
          onChange={e => {
            const t = e.target.value as MissionType | '';
            onMissionChange(t
              ? { type: t as MissionType, objective_id: null, patrol_lat: unit.lat, patrol_lon: unit.lon, target_unit_id: null }
              : null);
          }}
          style={selectStyle}
        >
          {MISSION_OPTS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>

        {needsObj && (
          <select
            value={mission?.objective_id ?? ''}
            onChange={e => onMissionChange(mission ? { ...mission, objective_id: e.target.value || null } : null)}
            style={selectStyle}
          >
            <option value="">— select objective —</option>
            {objectives.map(o => <option key={o.id} value={o.id}>{o.name} ({o.type})</option>)}
          </select>
        )}

        {needsUnit && (
          <select
            value={mission?.target_unit_id ?? ''}
            onChange={e => onMissionChange(mission ? { ...mission, target_unit_id: e.target.value || null } : null)}
            style={selectStyle}
          >
            <option value="">— select escort target —</option>
            {allUnits.filter(u => u.id !== unit.id).map(u => (
              <option key={u.id} value={u.id}>{u.name}</option>
            ))}
          </select>
        )}
      </div>

      {/* Delete */}
      <button
        onClick={onDelete}
        style={{
          width: '100%', padding: '5px',
          background: '#1a0505', border: '1px solid #cc2222', color: '#cc4444',
          fontFamily: '"Courier New", monospace', fontSize: 11, cursor: 'pointer', letterSpacing: 1,
        }}
      >
        ✕  DELETE UNIT
      </button>
    </div>
  );
}
