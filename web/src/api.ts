export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Season { id: string; year: number; schema_version: string }
export interface Meeting { id: string; season_id: string; name: string; circuit?: string | null; country?: string | null }
export interface Session { id: string; meeting_id: string; session_type: string; name?: string | null }

export interface ApiErrorEnvelope {
  code: string;
  message: string;
  details: Record<string, unknown>;
  request_id: string;
}

export interface ComparisonResponse {
  comparison_id: string;
  result: {
    status: string;
    warnings: string[];
    channels: Array<{ channel: string; unit: string; coverage: number; samples: Array<{ x: number; reference: number | null; comparison: number | null; valid: boolean }> }>;
    lap_delta: { metrics: Array<{ name: string; value: number | null; unit: string; status: string }> };
    corners: Array<{ corner_id: string; time_delta_s: number | null; exit_speed_delta_kph: number | null }>;
    provenance: Record<string, unknown>;
  };
}

export interface AgentResponse {
  status: string;
  answer: string;
  intent: string;
  warnings: string[];
  claims: Array<{ text: string; evidence_ids: string[]; citation_ids: string[] }>;
  citations: Array<{ citation_id: string; source: string; label: string }>;
  prompt_version: string;
  model_version: string;
  tool_manifest_version: string;
}

export interface StrategyScenario {
  scenario_id: string;
  name: string;
  schema_version: string;
  assumptions?: string[];
  provenance?: Record<string, unknown>;
}

export interface StrategyRunRecord {
  run_id: string;
  scenario_id: string;
  mode: string;
  seed: number;
  model_versions: Record<string, string>;
  snapshot_hash: string;
  result: Record<string, unknown>;
  warnings: string[];
}

export interface ReportExport {
  report_id: string;
  generated_at: string;
  schema_version: string;
  provenance: Record<string, unknown>;
  assumptions: string[];
  comparison: Record<string, unknown> | null;
  strategy_run: Record<string, unknown> | null;
}

// ============ OpenF1 API types ============

export interface OpenF1Meeting {
  meeting_key: number;
  meeting_name: string;
  meeting_official_name: string;
  circuit_short_name: string;
  circuit_key: number;
  circuit_type: string;
  country_name: string;
  country_code: string;
  country_key: number;
  location: string;
  date_start: string;
  date_end: string;
  year: number;
  gmt_offset: string;
  is_cancelled: boolean;
  circuit_image?: string | null;
  country_flag?: string | null;
  circuit_info_url?: string | null;
}

export interface OpenF1Session {
  session_key: number;
  meeting_key: number;
  session_name: string;
  session_type: string;
  date_start: string;
  date_end: string;
  gmt_offset: string;
  year: number;
  circuit_short_name: string;
  country_name: string;
  country_code: string;
  location: string;
  is_cancelled: boolean;
}

export interface OpenF1Driver {
  driver_number: number;
  broadcast_name: string;
  full_name: string;
  first_name: string;
  last_name: string;
  name_acronym: string;
  team_name: string;
  team_colour: string;
  headshot_url: string;
  meeting_key: number;
  session_key: number;
  country_code?: string | null;
}

export interface OpenF1CarData {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  date: string;
  speed: number;
  throttle: number;
  brake: number;
  n_gear: number;
  rpm: number;
  drs: number;
}

export interface OpenF1Lap {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  lap_number: number;
  lap_duration: number | null;
  date_start: string;
  duration_sector_1: number | null;
  duration_sector_2: number | null;
  duration_sector_3: number | null;
  i1_speed: number | null;
  i2_speed: number | null;
  st_speed: number | null;
  is_pit_out_lap: boolean;
  segments_sector_1: number[];
  segments_sector_2: number[];
  segments_sector_3: number[];
}

export interface OpenF1Position {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  date: string;
  position: number;
}

export interface OpenF1Weather {
  session_key: number;
  meeting_key: number;
  date: string;
  air_temperature: number | null;
  track_temperature: number | null;
  humidity: number | null;
  pressure: number | null;
  rainfall: number | null;
  wind_direction: number | null;
  wind_speed: number | null;
}

export interface OpenF1Interval {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  date: string;
  interval: number | null;
  gap_to_leader: number | null;
}

export interface OpenF1Stint {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  stint_number: number;
  lap_start: number;
  lap_end: number;
  compound: string;
  tyre_age_at_start: number;
}

export interface OpenF1PitStop {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  date: string;
  lap_number: number;
  pit_duration: number | null;
  stop_duration: number | null;
  lane_duration: number | null;
}

export interface OpenF1RaceControl {
  session_key: number;
  meeting_key: number;
  date: string;
  category: string;
  flag?: string | null;
  message: string;
  scope?: string | null;
  sector?: number | null;
  lap_number?: number | null;
  driver_number?: number | null;
  qualifying_phase?: number | null;
}

export interface OpenF1ChampionshipDriver {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  position_current: number;
  position_start: number;
  points_current: number;
  points_start: number;
}

export interface OpenF1ChampionshipTeam {
  team_name: string;
  session_key: number;
  meeting_key: number;
  position_current: number;
  position_start: number;
  points_current: number;
  points_start: number;
}

export interface OpenF1SessionResult {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  position: number;
  duration: number | null;
  gap_to_leader: number | null;
  number_of_laps: number;
  dnf: boolean;
  dns: boolean;
  dsq: boolean;
}

export interface OpenF1StartingGrid {
  position: number;
  driver_number: number;
  session_key: number;
  meeting_key: number;
  lap_duration: number | null;
}

export interface OpenF1Overtake {
  session_key: number;
  meeting_key: number;
  date: string;
  overtaking_driver_number: number;
  overtaken_driver_number: number;
  position: number;
}

export interface OpenF1Location {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  date: string;
  x: number;
  y: number;
  z: number;
}

export interface OpenF1TeamRadio {
  driver_number: number;
  session_key: number;
  meeting_key: number;
  date: string;
  recording_url: string;
}

// ============ OpenF1 API client ============

const OPENF1_BASE = 'https://api.openf1.org/v1';

async function openf1Request<T>(path: string): Promise<T> {
  const res = await fetch(`${OPENF1_BASE}${path}`, { headers: { Accept: 'application/json' } });
  const text = await res.text();
  if (!res.ok) throw new Error(`OpenF1 ${res.status}: ${text.slice(0, 200)}`);
  return text ? (JSON.parse(text) as T) : ([] as unknown as T);
}

export const openf1 = {
  meetings: (params?: { year?: number; country_name?: string }) => {
    const qs = new URLSearchParams();
    if (params?.year) qs.set('year', String(params.year));
    if (params?.country_name) qs.set('country_name', params.country_name);
    return openf1Request<OpenF1Meeting[]>(`/meetings${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  sessions: (params?: { session_key?: number; meeting_key?: number; year?: number; session_name?: string; country_name?: string }) => {
    const qs = new URLSearchParams();
    if (params?.session_key) qs.set('session_key', String(params.session_key));
    if (params?.meeting_key) qs.set('meeting_key', String(params.meeting_key));
    if (params?.year) qs.set('year', String(params.year));
    if (params?.session_name) qs.set('session_name', params.session_name);
    if (params?.country_name) qs.set('country_name', params.country_name);
    return openf1Request<OpenF1Session[]>(`/sessions${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  drivers: (params?: { driver_number?: number; session_key?: number; meeting_key?: number }) => {
    const qs = new URLSearchParams();
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.meeting_key !== undefined) qs.set('meeting_key', String(params.meeting_key));
    return openf1Request<OpenF1Driver[]>(`/drivers${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  carData: (params?: { driver_number?: number; session_key?: number; meeting_key?: number; speed_gte?: number; speed_lte?: number }) => {
    const qs = new URLSearchParams();
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.meeting_key !== undefined) qs.set('meeting_key', String(params.meeting_key));
    if (params?.speed_gte !== undefined) qs.set('speed>=', String(params.speed_gte));
    if (params?.speed_lte !== undefined) qs.set('speed<=', String(params.speed_lte));
    return openf1Request<OpenF1CarData[]>(`/car_data${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  laps: (params?: { session_key?: number; driver_number?: number; lap_number?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    if (params?.lap_number !== undefined) qs.set('lap_number', String(params.lap_number));
    return openf1Request<OpenF1Lap[]>(`/laps${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  position: (params?: { session_key?: number; driver_number?: number; meeting_key?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    if (params?.meeting_key !== undefined) qs.set('meeting_key', String(params.meeting_key));
    return openf1Request<OpenF1Position[]>(`/position${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  weather: (params?: { session_key?: number; meeting_key?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.meeting_key !== undefined) qs.set('meeting_key', String(params.meeting_key));
    return openf1Request<OpenF1Weather[]>(`/weather${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  intervals: (params?: { session_key?: number; interval_gt?: number; interval_lt?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.interval_gt !== undefined) qs.set('interval>', String(params.interval_gt));
    if (params?.interval_lt !== undefined) qs.set('interval<', String(params.interval_lt));
    return openf1Request<OpenF1Interval[]>(`/intervals${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  stints: (params?: { session_key?: number; driver_number?: number; compound?: string; tyre_age_at_start_gte?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    if (params?.compound) qs.set('compound', params.compound);
    if (params?.tyre_age_at_start_gte !== undefined) qs.set('tyre_age_at_start>=', String(params.tyre_age_at_start_gte));
    return openf1Request<OpenF1Stint[]>(`/stints${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  pit: (params?: { session_key?: number; driver_number?: number; stop_duration_lt?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    if (params?.stop_duration_lt !== undefined) qs.set('stop_duration<', String(params.stop_duration_lt));
    return openf1Request<OpenF1PitStop[]>(`/pit${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  raceControl: (params?: { session_key?: number; flag?: string; driver_number?: number; date_gte?: string; date_lt?: string }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.flag) qs.set('flag', params.flag);
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    if (params?.date_gte) qs.set('date>=', params.date_gte);
    if (params?.date_lt) qs.set('date<', params.date_lt);
    return openf1Request<OpenF1RaceControl[]>(`/race_control${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  championshipDrivers: (params?: { session_key?: number; driver_number?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    return openf1Request<OpenF1ChampionshipDriver[]>(`/championship_drivers${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  championshipTeams: (params?: { session_key?: number; team_name?: string }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.team_name) qs.set('team_name', params.team_name);
    return openf1Request<OpenF1ChampionshipTeam[]>(`/championship_teams${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  sessionResult: (params?: { session_key?: number; position_lte?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.position_lte !== undefined) qs.set('position<=', String(params.position_lte));
    return openf1Request<OpenF1SessionResult[]>(`/session_result${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  startingGrid: (params?: { session_key?: number; position_lte?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.position_lte !== undefined) qs.set('position<=', String(params.position_lte));
    return openf1Request<OpenF1StartingGrid[]>(`/starting_grid${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  overtakes: (params?: { session_key?: number; overtaking_driver_number?: number; overtaken_driver_number?: number; position?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.overtaking_driver_number !== undefined) qs.set('overtaking_driver_number', String(params.overtaking_driver_number));
    if (params?.overtaken_driver_number !== undefined) qs.set('overtaken_driver_number', String(params.overtaken_driver_number));
    if (params?.position !== undefined) qs.set('position', String(params.position));
    return openf1Request<OpenF1Overtake[]>(`/overtakes${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  location: (params?: { session_key?: number; driver_number?: number; date_gt?: string; date_lt?: string }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    if (params?.date_gt) qs.set('date>', params.date_gt);
    if (params?.date_lt) qs.set('date<', params.date_lt);
    return openf1Request<OpenF1Location[]>(`/location${qs.toString() ? '?' + qs.toString() : ''}`);
  },
  teamRadio: (params?: { session_key?: number; driver_number?: number }) => {
    const qs = new URLSearchParams();
    if (params?.session_key !== undefined) qs.set('session_key', String(params.session_key));
    if (params?.driver_number !== undefined) qs.set('driver_number', String(params.driver_number));
    return openf1Request<OpenF1TeamRadio[]>(`/team_radio${qs.toString() ? '?' + qs.toString() : ''}`);
  },
};

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? '';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (!headers.has('Content-Type') && init?.body) headers.set('Content-Type', 'application/json');
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  const text = await res.text();
  const data = text ? (JSON.parse(text) as unknown) : null;
  if (!res.ok) {
    const err = data as ApiErrorEnvelope | null;
    throw new Error(err?.message ? `${err.code}: ${err.message}` : `HTTP ${res.status}`);
  }
  return data as T;
}

export const api = {
  seasons: () => request<Page<Season>>('/api/v1/seasons'),
  meetings: (season: number) => request<Page<Meeting>>(`/api/v1/meetings?season=${season}`),
  sessions: (meetingId: string) => request<Page<Session>>(`/api/v1/sessions?meeting_id=${encodeURIComponent(meetingId)}`),
  createComparison: (body: unknown) => request<ComparisonResponse>('/api/v1/telemetry/comparisons', { method: 'POST', body: JSON.stringify(body) }),
  explain: (body: unknown) => request<AgentResponse>('/api/v1/race-engineer/explanations', { method: 'POST', body: JSON.stringify(body) }),
  createScenario: (body: unknown) => request<StrategyScenario>('/api/v1/strategy/scenarios', { method: 'POST', body: JSON.stringify(body) }),
  runStrategy: (body: unknown) => request<StrategyRunRecord>('/api/v1/strategy/runs', { method: 'POST', body: JSON.stringify(body) }),
  getRun: (runId: string) => request<StrategyRunRecord>(`/api/v1/strategy/runs/${encodeURIComponent(runId)}`),
  exportReport: (body: unknown) => request<ReportExport>('/api/v1/reports/export', { method: 'POST', body: JSON.stringify(body) }),
  metrics: () => request<Record<string, unknown>>('/api/v1/ops/metrics'),
};
