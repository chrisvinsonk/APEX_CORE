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
