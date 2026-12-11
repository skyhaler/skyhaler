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

export const RISK_META = {
  0: { label: 'No data',   guidance: 'No ambrosia risk data available at this location.' },
  1: { label: 'Low',       guidance: 'Low ambrosia risk — favorable conditions for outdoor activities.' },
  2: { label: 'Moderate',  guidance: 'Moderate ambrosia risk — consider limiting morning outdoor exposure.' },
  3: { label: 'High',      guidance: 'High ambrosia risk — keep windows closed and carry allergy medication.' },
  4: { label: 'Very high', guidance: 'Very high ambrosia risk — avoid prolonged outdoor exposure near vacant lots.' },
};

export const INITIAL_SAVED_ALERTS = [
  {
    id: 'home',
    title: 'Home',
    place: 'Titan',
    threshold: 'Moderate or higher',
    time: '07:00, before I leave',
    status: 'Moderate now',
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
    status: 'High now',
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
    status: 'High now',
    statusClass: 'status-high',
    push: true,
    email: true,
    sms: false,
    seasonOnly: true,
    includeNo2: false,
  },
];