import { useSimStore } from '../store/simStore';
import type { CombatEvent } from '../types';

const SIDE_COLOR = { blue: '#4488ff', red: '#ff4444' };

function formatEvent(e: CombatEvent): { text: string; color: string } {
  if (e.type === 'destroyed') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `✕ ${e.unit_name} [${side.toUpperCase()}] DESTROYED (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'engagement') {
    const hp = e.target_hp ?? 0;
    const max = e.target_max_hp ?? 1;
    const pct = Math.round((hp / max) * 100);
    return {
      text: `⚡ ${e.attacker_name} → ${e.target_name}  [${pct}% HP]`,
      color: '#88aacc',
    };
  }
  if (e.type === 'captured') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `◆ ${e.objective_name} CAPTURED by ${side.toUpperCase()} (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'out_of_ammo') {
    const cat = e.ammo_type === 'aa' ? 'A-A' : e.ammo_type === 'ag' ? 'A-G' : e.ammo_type === 'as' ? 'A-S' : (e.ammo_type ?? '?');
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `▣ ${e.unit_name} [${side.toUpperCase()}] OUT OF ${cat} AMMO (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'low_fuel') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `⚠ ${e.unit_name} [${side.toUpperCase()}] LOW FUEL (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'rtb_complete') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `↩ ${e.unit_name} [${side.toUpperCase()}] REARMED & REFUELLED (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'partial_rearm') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `▣ ${e.unit_name} [${side.toUpperCase()}] PARTIAL REARM — supply short (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'bingo_fuel') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `⛽ ${e.unit_name} [${side.toUpperCase()}] BINGO FUEL — RTB (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'winchester') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `▣ ${e.unit_name} [${side.toUpperCase()}] WINCHESTER — RTB (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'commander_assign') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `⊞ CMD [${side.toUpperCase()}] → ${e.unit_name}: ${(e.mission ?? '').toUpperCase()} ${e.objective ?? ''} (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'missile_intercept') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    const cat = e.missile_type === 'aa' ? 'AAM' : e.missile_type === 'ag' ? 'ALCM' : e.missile_type === 'as' ? 'ASM' : (e.missile_type ?? 'missile');
    return {
      text: `◎ ${e.interceptor_name} [${side.toUpperCase()}] INTERCEPTS ${cat} from ${e.firer_name ?? '?'} (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'satellite_pass') {
    const side = e.side ?? 'unknown';
    const imaged = e.imaged ?? [];
    const why = imaged.length === 0
      ? ((e.dark?.length ?? 0) > 0 ? 'no imagery (night)' : (e.clouded?.length ?? 0) > 0 ? 'no imagery (cloud)' : 'no targets')
      : `${imaged.length} site${imaged.length > 1 ? 's' : ''}, ${e.contacts ?? 0} contact${e.contacts === 1 ? '' : 's'}`
        + ((e.clouded?.length ?? 0) > 0 ? `, ${e.clouded!.length} clouded` : '');
    return { text: `🛰 [${side.toUpperCase()}] ${e.constellation}: ${why} (T+${e.tick ?? '?'})`, color: '#6a8aaa' };
  }
  if (e.type === 'decision_required' || e.type === 'decision_made') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    const by = e.by === 'player' ? 'you' : e.by === 'timeout' ? 'timeout → recommendation' : e.by === 'inform' ? 'AI (inform)' : e.by;
    return {
      text: e.type === 'decision_required'
        ? `? [${side.toUpperCase()}] DECISION: ${e.title} (T+${e.tick ?? '?'})`
        : `✓ [${side.toUpperCase()}] ${e.title} → ${(e.option ?? '').toUpperCase()} by ${by} (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'threat_level') {
    const side = e.side ?? 'unknown';
    const color = e.level === 'IMMINENT' ? '#ff3333' : e.level === 'HIGH' ? '#ff8833' : '#ddcc44';
    return {
      text: `⚠ [${side.toUpperCase()}] THREAT ${e.level}: ${(e.nation ?? '?').toUpperCase()}`
        + `${e.objective_name ? ` → ${e.objective_name}` : ''}${e.detail ? ` — ${e.detail}` : ''} (T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'indicator') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    const what = e.indicator === 'troops_loading' ? 'TROOPS LOADING' : (e.indicator ?? '').toUpperCase();
    return {
      text: `⚠ [${side.toUpperCase()}] INDICATOR: ${what} — ${(e.nation ?? '?').toUpperCase()} ${e.unit_name}`
        + `${e.objective_name ? ` at ${e.objective_name}` : ''} (via ${e.constellation}, T+${e.tick ?? '?'})`,
      color,
    };
  }
  if (e.type === 'fuel_exhausted') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return { text: `✕ ${e.unit_name} [${side.toUpperCase()}] LOST — out of fuel (T+${e.tick ?? '?'})`, color };
  }
  if (e.type === 'sensor_loss') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    return {
      text: `⚠ ${e.unit_name} [${side.toUpperCase()}] RADAR OFFLINE — combat damage`,
      color,
    };
  }
  if (e.type === 'lift_assigned' || e.type === 'embarked' || e.type === 'troops_landed' || e.type === 'lost_in_transit') {
    const side = e.side ?? 'unknown';
    const color = side in SIDE_COLOR ? SIDE_COLOR[side as 'blue' | 'red'] : '#aaa';
    const how = e.method === 'paradrop' ? 'PARADROP' : e.method === 'airland' ? 'AIR-LANDED'
      : e.method === 'beach' ? 'LANDED' : e.method === 'port' ? 'OFFLOADED IN PORT' : e.method === 'diverted' ? 'OFFLOADED (diverted)' : 'LANDED';
    const text =
      e.type === 'lift_assigned' ? `⇢ ${e.unit_name} → lifting ${e.target_name} to ${e.objective ?? '?'}`
      : e.type === 'embarked' ? `⇡ ${e.target_name} EMBARKED on ${e.unit_name}`
      : e.type === 'troops_landed' ? `⇣ ${e.target_name} ${how}${e.objective ? ` near ${e.objective}` : ''}`
      : `✕ ${e.unit_name} LOST aboard ${e.target_name}`;
    return { text: `${text} (T+${e.tick ?? '?'})`, color };
  }
  if (e.type === 'coalition_change') {
    const to = e.to_coalition ?? null;
    const color = to ? SIDE_COLOR[to] : '#aaa';
    const label = (c: string | null | undefined) => (c ? c.toUpperCase() : 'NEUTRAL');
    return {
      text: `⇄ ${(e.nation ?? '?').toUpperCase()} ${label(e.from_coalition)} → ${label(to)}`
        + `${e.units_switched ? ` (${e.units_switched} units)` : ''} (T+${e.tick ?? '?'})`,
      color,
    };
  }
  return { text: JSON.stringify(e), color: '#666' };
}

export function EventLog() {
  const eventLog = useSimStore((s) => s.eventLog);
  if (eventLog.length === 0) return null;

  return (
    <div style={{
      position: 'absolute',
      bottom: 72,
      right: 16,
      zIndex: 10,
      width: 340,
      maxHeight: 220,
      overflowY: 'auto',
      background: 'rgba(8, 12, 22, 0.88)',
      border: '1px solid #1e2e4a',
      fontFamily: '"Courier New", monospace',
      fontSize: 11,
      color: '#c8d8f0',
    }}>
      <div style={{
        padding: '5px 10px',
        borderBottom: '1px solid #1e2e4a',
        color: '#4a6a8a',
        letterSpacing: 1,
        fontSize: 10,
      }}>
        COMBAT LOG
      </div>
      {eventLog.map((e, i) => {
        const { text, color } = formatEvent(e);
        return (
          <div
            key={i}
            style={{
              padding: '3px 10px',
              color,
              borderBottom: '1px solid #0d1628',
              opacity: i === 0 ? 1 : Math.max(0.3, 1 - i * 0.04),
            }}
          >
            {text}
          </div>
        );
      })}
    </div>
  );
}
