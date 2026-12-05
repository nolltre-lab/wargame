import _ms from 'milsymbol';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const MilSymbol: new (sidc: string, opts: object) => { asSVG(): string } =
  (_ms as any).Symbol ?? _ms;

const ICON_CSS = 44;
const CACHE = new Map<string, ImageData>();

/** Render a milsymbol SIDC to an ImageData suitable for map.addImage(). */
export async function loadSidcImage(sidc: string): Promise<ImageData> {
  const hit = CACHE.get(sidc);
  if (hit) return hit;

  const dpr = Math.ceil(window.devicePixelRatio || 1);
  const px = ICON_CSS * dpr;

  let svgStr: string;
  try {
    svgStr = new MilSymbol(sidc, { size: 32 }).asSVG();
  } catch {
    svgStr = `<svg xmlns="http://www.w3.org/2000/svg" width="${ICON_CSS}" height="${ICON_CSS}">
      <circle cx="${ICON_CSS / 2}" cy="${ICON_CSS / 2}" r="${ICON_CSS / 2 - 3}"
        fill="#888" stroke="#fff" stroke-width="2"/>
    </svg>`;
  }

  return new Promise<ImageData>((resolve) => {
    const img = new Image();
    const url = URL.createObjectURL(
      new Blob([svgStr], { type: 'image/svg+xml;charset=utf-8' })
    );
    const draw = (ok: boolean) => {
      const c = document.createElement('canvas');
      c.width = px; c.height = px;
      const ctx = c.getContext('2d')!;
      if (ok && img.naturalWidth > 0) {
        const s = Math.min(px / img.naturalWidth, px / img.naturalHeight) * 0.85;
        const w = img.naturalWidth * s, h = img.naturalHeight * s;
        ctx.drawImage(img, (px - w) / 2, (px - h) / 2, w, h);
      } else {
        ctx.fillStyle = '#888';
        ctx.beginPath();
        ctx.arc(px / 2, px / 2, px / 2 - 4, 0, Math.PI * 2);
        ctx.fill();
      }
      URL.revokeObjectURL(url);
      const data = ctx.getImageData(0, 0, px, px);
      CACHE.set(sidc, data);
      resolve(data);
    };
    img.onload = () => draw(true);
    img.onerror = () => draw(false);
    img.src = url;
  });
}

/**
 * Per-unit-type NATO APP-6A symbology characteristics.
 * dimension: A=Air, G=Ground, S=Sea Surface, U=Subsurface
 * function_id: APP-6A function code (padded to 6 chars in SIDC)
 * echelon: size indicator above symbol (F=Battalion/Squadron, E=Company/Battery, -=none)
 *
 * SIDC formula (15 chars): S{affil}{dim}P{func6chars}-{echelon}---
 * affil: F=Friend(blue), H=Hostile(red), N=Neutral, U=Unknown
 */
const NATO_ATTRS: Record<string, { dimension: string; function_id: string; echelon: string }> = {
  // ── AIR (A) ────────────────────────────────────────────────────────────
  f16c:              { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  f35a:              { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  jas39e:            { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  jas39c:            { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  fa18c:             { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  eurofighter:       { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  su27s:             { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  su30sm:            { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  su35s:             { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  mig29s:            { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  mig31bm:           { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  su57:              { dimension: 'A', function_id: 'FF',   echelon: 'F' },
  su34:              { dimension: 'A', function_id: 'FB',   echelon: 'F' },
  a10c:              { dimension: 'A', function_id: 'FB',   echelon: 'F' },
  su25:              { dimension: 'A', function_id: 'FB',   echelon: 'F' },
  asc890_argus:      { dimension: 'A', function_id: 'WA',   echelon: '-' },
  globaleye:         { dimension: 'A', function_id: 'WA',   echelon: '-' },
  e7_wedgetail:      { dimension: 'A', function_id: 'WA',   echelon: '-' },
  e3g_awacs:         { dimension: 'A', function_id: 'WA',   echelon: '-' },
  a50u:              { dimension: 'A', function_id: 'WA',   echelon: '-' },
  a100_premier:      { dimension: 'A', function_id: 'WA',   echelon: '-' },
  p8a_poseidon:      { dimension: 'A', function_id: 'WMS',  echelon: '-' },
  c130j_transport:   { dimension: 'A', function_id: 'MFC',  echelon: '-' },
  il76md_transport:  { dimension: 'A', function_id: 'MFC',  echelon: '-' },
  mq9b_seaguardian:  { dimension: 'A', function_id: 'MFQ',  echelon: '-' },
  rq4b_global_hawk:  { dimension: 'A', function_id: 'MFQ',  echelon: '-' },
  orion_uav:         { dimension: 'A', function_id: 'MFQ',  echelon: '-' },
  rc135w_rivet_joint:{ dimension: 'A', function_id: 'MFR',  echelon: '-' },
  il20m_coot:        { dimension: 'A', function_id: 'MFR',  echelon: '-' },
  il38n:             { dimension: 'A', function_id: 'WMS',  echelon: '-' },
  // ── GROUND (G) ─────────────────────────────────────────────────────────
  challenger2:       { dimension: 'G', function_id: 'UCA',  echelon: 'F' },
  t80u:              { dimension: 'G', function_id: 'UCA',  echelon: 'F' },
  t72b3:             { dimension: 'G', function_id: 'UCA',  echelon: 'F' },
  t14_armata:        { dimension: 'G', function_id: 'UCA',  echelon: 'F' },
  leopard2a6:        { dimension: 'G', function_id: 'UCA',  echelon: 'F' },
  leopard2a7:        { dimension: 'G', function_id: 'UCA',  echelon: 'F' },
  k2_panther:        { dimension: 'G', function_id: 'UCA',  echelon: 'F' },
  cv9040:            { dimension: 'G', function_id: 'UCIZ', echelon: 'F' },
  infantry_mech:     { dimension: 'G', function_id: 'UCIZ', echelon: 'F' },
  infantry_light:    { dimension: 'G', function_id: 'UCI',  echelon: 'F' },
  vdv_btg:           { dimension: 'G', function_id: 'UCIA', echelon: 'F' },
  himars:            { dimension: 'G', function_id: 'UCRH', echelon: 'E' },
  mlrs_m270:         { dimension: 'G', function_id: 'UCRH', echelon: 'E' },
  iskander_m:        { dimension: 'G', function_id: 'UCRH', echelon: 'E' },
  archer_spg:        { dimension: 'G', function_id: 'UCFH', echelon: 'E' },
  pzh2000:           { dimension: 'G', function_id: 'UCFH', echelon: 'E' },
  patriot_pac3:      { dimension: 'G', function_id: 'AMAD', echelon: 'E' },
  s300v4:            { dimension: 'G', function_id: 'AMAD', echelon: 'E' },
  s400_battery:      { dimension: 'G', function_id: 'AMAD', echelon: 'E' },
  s500_prometheus:   { dimension: 'G', function_id: 'AMAD', echelon: 'E' },
  buk_m3:            { dimension: 'G', function_id: 'AMAD', echelon: 'E' },
  nasams:            { dimension: 'G', function_id: 'AMAD', echelon: 'E' },
  iris_t_slm:        { dimension: 'G', function_id: 'AMAD', echelon: 'E' },
  pantsir_s1:        { dimension: 'G', function_id: 'AMAD', echelon: 'E' },
  bastion_p:         { dimension: 'G', function_id: 'UCMS', echelon: 'E' },
  bal_battery:       { dimension: 'G', function_id: 'UCMS', echelon: 'E' },
  rbs15_battery:     { dimension: 'G', function_id: 'UCMS', echelon: 'E' },
  sigint_station:    { dimension: 'G', function_id: 'UUE',  echelon: '-' },
  // ── SEA SURFACE (S) ────────────────────────────────────────────────────
  destroyer_arleigh: { dimension: 'S', function_id: 'CLDD', echelon: '-' },
  frigate_hnlms:     { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  fdi_frigate:       { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  iver_huitfeldt:    { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  sachsen_f124:      { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  gorshkov_22350:    { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  miecznik_frigate:  { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  slava_cg:          { dimension: 'S', function_id: 'CLCC', echelon: '-' },
  visby_corvette:    { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  visby_mk2:         { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  hamina_fac:        { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  karakurt_corvette: { dimension: 'S', function_id: 'CLFF', echelon: '-' },
  pohjanmaa_corvette:{ dimension: 'S', function_id: 'CLFF', echelon: '-' },
  merchant_vessel:   { dimension: 'S', function_id: 'MTO',  echelon: '-' },
  cb90_squadron:     { dimension: 'S', function_id: 'CALC', echelon: '-' },
  roro_ferry:        { dimension: 'S', function_id: 'MTO',  echelon: '-' },
  lpd_rotterdam:     { dimension: 'S', function_id: 'CALS', echelon: '-' },
  ropucha_lst:       { dimension: 'S', function_id: 'CALS', echelon: '-' },
  // ── SUBSURFACE (U) ─────────────────────────────────────────────────────
  gotland_sub:       { dimension: 'U', function_id: 'CSS',  echelon: '-' },
  a26_sub:           { dimension: 'U', function_id: 'CSS',  echelon: '-' },
  kilo_636:          { dimension: 'U', function_id: 'CSS',  echelon: '-' },
  type212a_sub:      { dimension: 'U', function_id: 'CSS',  echelon: '-' },
  submarine_ula:     { dimension: 'U', function_id: 'CSS',  echelon: '-' },
};

const AFFIL: Record<string, string> = { blue: 'F', red: 'H', neutral: 'N' };

/**
 * Derive a 15-char APP-6A SIDC from unit characteristics.
 * Formula: S{affil}{dim}P{func6chars}-{echelon}---
 * This is the single source of truth for map rendering — scenarios
 * no longer need to store a correct SIDC; this always overrides.
 */
/** Generic symbol for a contact whose type isn't identified: dimension only. */
export function sidcGeneric(domain: string, side: 'blue' | 'red' | 'neutral'): string {
  const affil = AFFIL[side] ?? 'U';
  const dim = domain === 'air' ? 'A' : domain === 'sea_surface' ? 'S' : domain === 'subsurface' ? 'U' : 'G';
  return `S${affil}${dim}P-----------`;
}

export function sidcForUnit(unitType: string, side: 'blue' | 'red' | 'neutral'): string {
  const affil   = AFFIL[side] ?? 'U';
  const attrs   = NATO_ATTRS[unitType] ?? { dimension: 'G', function_id: 'UCI', echelon: '-' };
  const func6   = attrs.function_id.padEnd(6, '-').slice(0, 6);
  const echelon = attrs.echelon;
  return `S${affil}${attrs.dimension}P${func6}-${echelon}---`;
}
