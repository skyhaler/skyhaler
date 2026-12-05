export const BUCHAREST_CENTER = [26.1025, 44.4268];
export const BUCHAREST_ZOOM = 11.4;
export const BUCHAREST_COVERAGE_RADIUS_M = 12000;

export const ESRI_SATELLITE_STYLE = {
  version: 8,
  sources: {
    'esri-satellite': {
      type: 'raster',
      tiles: [
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      ],
      tileSize: 256,
      maxzoom: 17,
      attribution: 'Tiles &copy; Esri',
    },
  },
  layers: [
    {
      id: 'esri-satellite-layer',
      type: 'raster',
      source: 'esri-satellite',
      minzoom: 0,
    },
  ],
};

export const PLACE_OPTIONS = [
  'Titan, Bucharest',
  'Drumul Taberei, Bucharest',
  'Militari, Bucharest',
  'Pipera, Bucharest',
  'Văcărești, Bucharest',
  'Cotroceni, Bucharest',
  'Piața Unirii, Bucharest',
  'Floreasca, Bucharest',
  'Berceni, Bucharest',
  'Crângași, Bucharest',
  'Colentina, Bucharest',
  'Pantelimon, Bucharest',
  'Rahova, Bucharest',
];

export const places = {
  titan:            { lat: 44.4215, lng: 26.1618, label: 'Titan',          sector: 'Sector 3, Bucharest' },
  'drumul taberei': { lat: 44.4210, lng: 26.0315, label: 'Drumul Taberei', sector: 'Sector 6, Bucharest' },
  militari:         { lat: 44.4342, lng: 26.0120, label: 'Militari',       sector: 'Sector 6, Bucharest' },
  pipera:           { lat: 44.4885, lng: 26.1180, label: 'Pipera',         sector: 'Sector 2 / Voluntari' },
  'văcărești':      { lat: 44.4015, lng: 26.1360, label: 'Văcărești',      sector: 'Sector 4, Bucharest' },
  vacaresti:        { lat: 44.4015, lng: 26.1360, label: 'Văcărești',      sector: 'Sector 4, Bucharest' },
  cotroceni:        { lat: 44.4328, lng: 26.0715, label: 'Cotroceni',      sector: 'Sector 5, Bucharest' },
  'piața unirii':   { lat: 44.4268, lng: 26.1025, label: 'Piața Unirii',   sector: 'Sector 3 / 4, Bucharest' },
  'piata unirii':   { lat: 44.4268, lng: 26.1025, label: 'Piața Unirii',   sector: 'Sector 3 / 4, Bucharest' },
  centru:           { lat: 44.4268, lng: 26.1025, label: 'Piața Unirii',   sector: 'Sector 3 / 4, Bucharest' },
  floreasca:        { lat: 44.4620, lng: 26.1015, label: 'Floreasca',      sector: 'Sector 1, Bucharest' },
  berceni:          { lat: 44.3845, lng: 26.1210, label: 'Berceni',        sector: 'Sector 4, Bucharest' },
  'crângași':       { lat: 44.4518, lng: 26.0485, label: 'Crângași',       sector: 'Sector 6, Bucharest' },
  crangasi:         { lat: 44.4518, lng: 26.0485, label: 'Crângași',       sector: 'Sector 6, Bucharest' },
  colentina:        { lat: 44.4628, lng: 26.1435, label: 'Colentina',      sector: 'Sector 2, Bucharest' },
  pantelimon:       { lat: 44.4422, lng: 26.1780, label: 'Pantelimon',     sector: 'Sector 2, Bucharest' },
  rahova:           { lat: 44.4055, lng: 26.0655, label: 'Rahova',         sector: 'Sector 5, Bucharest' },
};

export const ambrosiaSpots = [
  { name: 'Văcărești / Splai',          lat: 44.3985, lng: 26.1405, sev: 4, size: 195 },
  { name: 'Militari / Chiajna edge',    lat: 44.4390, lng: 25.9935, sev: 4, size: 200 },
  { name: 'Pipera / Voluntari edge',    lat: 44.4925, lng: 26.1260, sev: 3, size: 180 },
  { name: 'Pantelimon / Cernica',       lat: 44.4470, lng: 26.1920, sev: 3, size: 170 },
  { name: 'Berceni / Popești-Leordeni', lat: 44.3740, lng: 26.1355, sev: 4, size: 185 },
  { name: 'Crângași / Lacul Morii',     lat: 44.4540, lng: 26.0285, sev: 3, size: 165 },
  { name: 'Chitila / Bucureștii Noi',   lat: 44.4910, lng: 26.0340, sev: 3, size: 170 },
  { name: 'Rahova / Bragadiru',         lat: 44.3960, lng: 26.0400, sev: 4, size: 185 },
];

export const no2Hubs = [
  { name: 'Piața Unirii',      lat: 44.4268, lng: 26.1025, intensity: 4, size: 185 },
  { name: 'Piața Victoriei',   lat: 44.4522, lng: 26.0864, intensity: 4, size: 175 },
  { name: 'Iuliu Maniu',       lat: 44.4340, lng: 26.0260, intensity: 4, size: 175 },
  { name: 'Pasajul Basarab',   lat: 44.4478, lng: 26.0710, intensity: 4, size: 170 },
  { name: 'Piața Obor',        lat: 44.4495, lng: 26.1255, intensity: 3, size: 165 },
  { name: 'Șoseaua Colentina', lat: 44.4630, lng: 26.1430, intensity: 3, size: 160 },
];

export const RISK_META = {
  0: { label: 'No data',   guidance: 'No real Ambrosia data connected yet.' },
  1: { label: 'Low',       guidance: 'Low ambrosia risk — favorable conditions for outdoor activities.' },
  2: { label: 'Moderate',  guidance: 'Moderate ambrosia risk — consider limiting morning outdoor exposure.' },
  3: { label: 'High',      guidance: 'High ambrosia risk — keep windows closed and carry allergy medication.' },
  4: { label: 'Very high', guidance: 'Very high ambrosia risk — avoid prolonged outdoor exposure near vacant lots.' },
};

export const S2_PERIODS = [
  { key: '2026-06-15', label: 'Mid Jun',   desc: 'Early vegetative growth', radiusScale: 0.62, sevDelta: -2, activeIndices: [0, 1, 4, 7], no2Delta: 0 },
  { key: '2026-07-15', label: 'Mid Jul',   desc: 'Pre-bloom buildup',       radiusScale: 0.80, sevDelta: -1, activeIndices: [0, 1, 2, 4, 5, 7], no2Delta: 0 },
  { key: '2026-08-05', label: 'Early Aug', desc: 'Bloom onset',             radiusScale: 1.00, sevDelta: 0,  activeIndices: [0, 1, 2, 3, 4, 5, 6, 7], no2Delta: 0 },
  { key: '2026-08-25', label: 'Late Aug',  desc: 'Peak pollination',        radiusScale: 1.25, sevDelta: 1,  activeIndices: [0, 1, 2, 3, 4, 5, 6, 7], no2Delta: -1 },
  { key: '2026-09-15', label: 'Mid Sep',   desc: 'Sustained late peak',     radiusScale: 1.08, sevDelta: 0,  activeIndices: [0, 1, 2, 3, 4, 5, 6, 7], no2Delta: 1 },
  { key: '2026-10-15', label: 'Mid Oct',   desc: 'Season decline',          radiusScale: 0.72, sevDelta: -2, activeIndices: [0, 1, 4, 6, 7], no2Delta: 1 },
];

export const SATELLITES = [
  { id: 's2',  opacity: 0.52, blur: 0.45, strokeOpacity: 0.70 },
  { id: 's5p', opacity: 0.48, blur: 0.65, strokeOpacity: 0.35 },
];

export const INITIAL_SAVED_ALERTS = [
  {
    id: 'home',
    title: 'Home',
    place: 'Titan',
    threshold: 'Moderate or higher',
    time: '07:00, before I leave',
    status: 'Moderate now*',
    statusClass: 'status-mod',
    push: true,
    email: true,
    sms: false,
    seasonOnly: true,
    includeNo2: true,
  },
  {
    id: 'work',
    title: 'Office',
    place: 'Pipera',
    threshold: 'High or higher',
    time: '08:00',
    status: 'High now*',
    statusClass: 'status-high',
    push: true,
    email: false,
    sms: false,
    seasonOnly: true,
    includeNo2: true,
  },
  {
    id: 'school',
    title: 'School',
    place: 'Drumul Taberei',
    threshold: 'High or higher',
    time: '07:00, before I leave',
    status: 'High now*',
    statusClass: 'status-high',
    push: true,
    email: true,
    sms: false,
    seasonOnly: true,
    includeNo2: false,
  },
];

export const INITIAL_CITY_PLOTS = [
  { id: 'B-104', loc: 'Văcărești / Splaiul Unirii',         sector: 'Sector 4', area: '1.8 ha', status: 'Confirmed',         badge: 'status-high', action: 'Assign crew' },
  { id: 'B-112', loc: 'Iuliu Maniu / Chiajna edge',         sector: 'Sector 6', area: '2.4 ha', status: 'Confirmed',         badge: 'status-high', action: 'Assign crew' },
  { id: 'B-118', loc: 'Pipera / Fabrica de Glucoză',        sector: 'Sector 2', area: '0.9 ha', status: 'Needs field check', badge: 'status-mod',  action: 'Schedule check' },
  { id: 'B-121', loc: 'Pantelimon / Cora edge',             sector: 'Sector 2', area: '1.2 ha', status: 'Crew assigned',     badge: 'status-info', action: 'Mark mowed' },
  { id: 'B-129', loc: 'Chitila / Bucureștii Noi',           sector: 'Sector 1', area: '1.5 ha', status: 'Needs field check', badge: 'status-mod',  action: 'Schedule check' },
  { id: 'B-134', loc: 'Rahova / Șos. Alexandriei',          sector: 'Sector 5', area: '2.1 ha', status: 'Confirmed',         badge: 'status-high', action: 'Assign crew' },
  { id: 'B-140', loc: 'Titan / Bulevardul Theodor Pallady', sector: 'Sector 3', area: '0.7 ha', status: 'Mowed',             badge: 'status-low',  action: 'View log' },
];