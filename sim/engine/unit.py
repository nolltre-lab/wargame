from pydantic import BaseModel, Field
from typing import Dict, List, Tuple, Optional
from enum import Enum


class Side(str, Enum):
    BLUE = "blue"
    RED = "red"


class UnitClass(str, Enum):
    AIR = "air"
    GROUND = "ground"
    NAVAL = "naval"


class MissionType(str, Enum):
    SECURE = "secure"
    DEFEND = "defend"
    PATROL = "patrol"
    AREA_PATROL = "area_patrol"
    INTERCEPT = "intercept"
    RTB = "rtb"
    ESCORT = "escort"
    LIFT = "lift"            # transport carries a ground battalion across water (engine/transport.py)


class MissionStatus(str, Enum):
    EN_ROUTE = "en_route"
    ON_STATION = "on_station"


class Mission(BaseModel):
    type: MissionType
    objective_id: Optional[str] = None
    patrol_lat: Optional[float] = None    # area_patrol center
    patrol_lon: Optional[float] = None
    target_unit_id: Optional[str] = None  # escort target unit id
    # LIFT missions (transport units) — see engine/transport.py
    lift_phase: Optional[str] = None      # to_pickup | loading | to_drop | unloading
    lift_method: Optional[str] = None     # beach | airland | paradrop
    pickup_lat: Optional[float] = None    # where the transport waits to load
    pickup_lon: Optional[float] = None
    embark_lat: Optional[float] = None    # where the battalion goes to board (land)
    embark_lon: Optional[float] = None
    drop_lat: Optional[float] = None      # where the transport goes to unload
    drop_lon: Optional[float] = None
    land_lat: Optional[float] = None      # where the battalion comes ashore / lands
    land_lon: Optional[float] = None
    port_id: Optional[str] = None         # RO-RO: port objective it unloads in
    pickup_port_id: Optional[str] = None  # port objective it loads in (None = over the shore)
    lift_ticks_left: int = 0
    goal_owner: Optional[str] = None      # who the commander assigned this for: nation id, coalition ("blue"/"red"), or None (scenario/AI-reactive)
    status: MissionStatus = MissionStatus.EN_ROUTE


class Unit(BaseModel):
    id: str
    name: str
    side: Side                    # coalition — derived from `nation` at load (see engine/nation.py)
    nation: Optional[str] = None  # owning nation id (lowercase, e.g. "sweden"); inferred at load if omitted
    lat: float
    lon: float
    heading: float = 0.0
    speed: float = 0.0
    altitude: float = 0.0
    unit_class: UnitClass
    unit_type: str = ""           # e.g. "f16c", "challenger2" — looked up in unit_types.json
    max_speed: float = 30.0
    hp: float = 100.0
    max_hp: float = 100.0
    destroyed: bool = False
    airborne: bool = True   # air units only: False = on ground, won't auto-orbit
    mission: Optional[Mission] = None
    waypoints: List[Tuple[float, float]] = Field(default_factory=list)
    # Loadout & logistics
    loadout: str = ""
    magazines: Dict[str, int] = Field(default_factory=dict)  # {"aa": 8, "ag": 4, "as": 0}
    fuel_pct: float = 100.0
    home_base_lat: Optional[float] = None
    home_base_lon: Optional[float] = None
    rearming: bool = False
    rearm_ticks_left: int = 0
    awaiting_loadout: bool = False          # in loadout-selection window before rearm starts
    loadout_selection_ticks_left: int = 0  # ticks remaining in that window
    previous_mission: Optional[Mission] = None  # restored after RTB/rearm completes
    data_link: bool = False                      # set from unit_types.json on load
    is_surveillance: bool = False                # AWACS/MPA: flees threats, wide sensor
    sensor_arc_deg: Optional[int] = None        # total sensor arc in degrees (None = default cone/circle)
    sensor_bi_cone: bool = False                # if True: two side-facing arcs with dead zones fore/aft (MESA/side-look)
    weapon_km_override: Optional[float] = None  # set by loadout preset (e.g. ATACMS)
    pending_loadout: Optional[str] = None       # loadout to apply on next rearm; set by player or commander
    refuel_only: bool = False                    # True when landed at neutral base: refuel but skip magazine reload
    rearm_base_id: Optional[str] = None          # objective currently supplying this unit's rearm (None = unlimited)
    altitude_m: float = 100.0    # typical operating altitude (m); stamped from library
    rcs: float = 5.0             # radar cross-section (m²); stamped from library
    emcon: bool = True           # True = actively emitting (radar on); False = silent/passive
    # Physical domain — set at load time; drives compute_pk target matching.
    # Values: "air" | "ground" | "sea_surface" | "subsurface"
    domain: str = "ground"
    # Damage state [0.0, 1.0]: 1.0 = undamaged; decreases with accumulated damage.
    # Drives observable physical effects: speed, sensor range, random radar loss.
    # Air formations: equals hp/max_hp (fewer aircraft remaining).
    # Naval/Ground: stays at 1.0 until a class-specific HP threshold, then degrades.
    damage_state: float = 1.0
    # Transport (engine/transport.py)
    cargo: List[str] = Field(default_factory=list)  # transports: ids of embarked battalions
    lift_id: Optional[str] = None                    # ground: transport assigned to carry this unit
    embarked_on: Optional[str] = None                # ground: transport currently carrying this unit (off-map)
