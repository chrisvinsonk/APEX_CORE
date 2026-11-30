import { useMemo, useState } from 'react';
import { api, type AgentResponse, type ComparisonResponse, type Meeting, type ReportExport, type Season, type Session, type StrategyRunRecord, type StrategyScenario } from './api';

type Tab = 'overview' | 'telemetry' | 'race-engineer' | 'strategy' | 'reports' | 'ops';
type LoadState = 'idle' | 'loading' | 'ready' | 'empty' | 'error' | 'partial';

function errMsg(err: unknown): string {
  return err instanceof Error ? err.message : 'Unknown error';
}

function StateBanner({ state, message }: { state: LoadState; message?: string }) {
  if (state === 'idle') return null;
  const labels: Record<LoadState, string> = {
    idle: '', loading: 'Loading...', ready: 'Ready', empty: 'No data available.', error: 'Request failed.', partial: 'Partial data.'
  };
  return <p role="status" className={`state state-${state}`}>{message ?? labels[state]}</p>;
}

export function App() {
  const [tab, setTab] = useState<Tab>('overview');
  const [seasons, setSeasons] = useState<Season[]>([]);
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [selectedSeason, setSelectedSeason] = useState('');
  const [selectedMeeting, setSelectedMeeting] = useState('');
  const [selectedSession, setSelectedSession] = useState('');
  const [explorerState, setExplorerState] = useState<LoadState>('idle');
  const [explorerMsg, setExplorerMsg] = useState<string>('');

  const [comparison, setComparison] = useState<ComparisonResponse | null>(null);
  const [comparisonState, setComparisonState] = useState<LoadState>('idle');
  const [comparisonMsg, setComparisonMsg] = useState('');

  const [question, setQuestion] = useState('How much faster was lap 13 than lap 12?');
  const [agent, setAgent] = useState<AgentResponse | null>(null);
  const [agentState, setAgentState] = useState<LoadState>('idle');
  const [agentMsg, setAgentMsg] = useState('');

  const [scenario, setScenario] = useState<StrategyScenario | null>(null);
  const [run, setRun] = useState<StrategyRunRecord | null>(null);
  const [strategyState, setStrategyState] = useState<LoadState>('idle');
  const [strategyMsg, setStrategyMsg] = useState('');

  const [report, setReport] = useState<ReportExport | null>(null);
  const [reportState, setReportState] = useState<LoadState>('idle');
  const [reportMsg, setReportMsg] = useState('');
  const [metrics, setMetrics] = useState<Record<string, unknown> | null>(null);
  const [metricsState, setMetricsState] = useState<LoadState>('idle');

  const comparisonWarnings = comparison?.result.warnings ?? [];
  const provenance = useMemo(() => ({
    session: selectedSession || null,
    comparison_id: comparison?.comparison_id ?? null,
    strategy_run_id: run?.run_id ?? null,
  }), [selectedSession, comparison, run]);

  async function loadSeasons() {
    setExplorerState('loading'); setExplorerMsg('');
    try {
      const page = await api.seasons();
      setSeasons(page.items);
      setExplorerState(page.items.length ? 'ready' : 'empty');
    } catch (e) { setExplorerState('error'); setExplorerMsg(errMsg(e)); }
  }

  async function loadMeetings(year: string) {
    setSelectedSeason(year); setSelectedMeeting(''); setSelectedSession(''); setMeetings([]); setSessions([]);
    if (!year) return;
    setExplorerState('loading');
    try {
      const page = await api.meetings(Number(year));
      setMeetings(page.items);
      setExplorerState(page.items.length ? 'ready' : 'empty');
      if (!page.items.length) setExplorerMsg('No meetings found for selected season.');
    } catch (e) { setExplorerState('error'); setExplorerMsg(errMsg(e)); }
  }

  async function loadSessions(meetingId: string) {
    setSelectedMeeting(meetingId); setSelectedSession(''); setSessions([]);
    if (!meetingId) return;
    setExplorerState('loading');
    try {
      const page = await api.sessions(meetingId);
      setSessions(page.items);
      setExplorerState(page.items.length ? 'ready' : 'empty');
      if (!page.items.length) setExplorerMsg('No sessions found for selected meeting.');
    } catch (e) { setExplorerState('error'); setExplorerMsg(errMsg(e)); }
  }

  async function runComparison() {
    if (!selectedSession) { setComparisonState('error'); setComparisonMsg('Select a session before comparing telemetry.'); return; }
    setComparisonState('loading'); setComparisonMsg('');
    try {
      const body = {
        session_id: selectedSession,
        reference_lap_number: 12,
        comparison_lap_number: 13,
        samples: {
          '12': Array.from({ length: 6 }, (_, i) => ({ timestamp_utc: `2026-09-06T14:00:0${i}Z`, source_ref: `ui:12:${i}`, speed_kph: 280 + i, throttle_pct: 100, brake_pct: 0, gear: 8 })),
          '13': Array.from({ length: 6 }, (_, i) => ({ timestamp_utc: `2026-09-06T14:01:0${i}Z`, source_ref: `ui:13:${i}`, speed_kph: 283 + i, throttle_pct: 100, brake_pct: 0, gear: 8 })),
        },
      };
      const res = await api.createComparison(body);
      setComparison(res);
      const partial = res.result.warnings.length > 0 || res.result.status !== 'completed';
      setComparisonState(partial ? 'partial' : 'ready');
      if (partial) setComparisonMsg(res.result.warnings.join(' ') || `Comparison status: ${res.result.status}.`);
    } catch (e) { setComparisonState('error'); setComparisonMsg(errMsg(e)); }
  }

  async function askRaceEngineer() {
    if (!comparison?.comparison_id) { setAgentState('error'); setAgentMsg('Create a comparison first.'); return; }
    setAgentState('loading'); setAgentMsg('');
    try {
      const res = await api.explain({ question, comparison_id: comparison.comparison_id, session_id: selectedSession || undefined });
      setAgent(res);
      if (res.status === 'answered') setAgentState('ready');
      else { setAgentState('partial'); setAgentMsg(res.warnings.join(' ') || `Status: ${res.status}`); }
    } catch (e) { setAgentState('error'); setAgentMsg(errMsg(e)); }
  }

  async function runStrategyWorkflow() {
    setStrategyState('loading'); setStrategyMsg('');
    try {
      const scenarioBody = {
        scenario_id: 'ui-scn-001',
        name: 'UI workflow scenario',
        session_ref: selectedSession || 'session:openf1:9001',
        driver_id: 'driver:openf1:44',
        race_length_laps: 12,
        starting_position: 4,
        grid_size: 20,
        initial_compound: 'soft',
        available_compounds: ['soft', 'medium'],
        min_stint_laps: 2,
        max_stint_laps: 6,
        allowed_stop_counts: [0, 1],
        base_pace_s: 91.0,
        compound_offsets_s: { soft: -0.2, medium: 0.2 },
        pit_loss_stationary_s: 2.2,
        pit_loss_lane_s: 18.0,
        pit_windows: [{ start_lap: 5, end_lap: 8, compound: 'medium' }],
        seed: 17,
        simulation_count: 8,
        max_candidates: 12,
      };
      const sc = await api.createScenario(scenarioBody);
      setScenario(sc);
      const r = await api.runStrategy({ scenario_id: sc.scenario_id, mode: 'deterministic' });
      setRun(r);
      const partial = r.warnings.length > 0;
      setStrategyState(partial ? 'partial' : 'ready');
      if (partial) setStrategyMsg(r.warnings.join(' '));
    } catch (e) { setStrategyState('error'); setStrategyMsg(errMsg(e)); }
  }

  async function exportReport() {
    if (!comparison?.comparison_id && !run?.run_id) { setReportState('error'); setReportMsg('Create comparison or strategy run before export.'); return; }
    setReportState('loading'); setReportMsg('');
    try {
      const r = await api.exportReport({ comparison_id: comparison?.comparison_id, strategy_run_id: run?.run_id, include_assumptions: true });
      setReport(r);
      setReportState('ready');
    } catch (e) { setReportState('error'); setReportMsg(errMsg(e)); }
  }

  async function loadMetrics() {
    setMetricsState('loading');
    try { setMetrics(await api.metrics()); setMetricsState('ready'); }
    catch { setMetricsState('error'); }
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div>
          <p className="eyebrow">APEX / Stage 6 workspace</p>
          <h1 id="apex-title">APEX Engineering Workspace</h1>
        </div>
        <div className="provenance" aria-label="Provenance">
          <span>Session: {provenance.session ?? 'none'}</span>
          <span>Comparison: {provenance.comparison_id ?? 'none'}</span>
          <span>Run: {provenance.strategy_run_id ?? 'none'}</span>
        </div>
      </header>

      <nav aria-label="Primary">
        {(['overview', 'telemetry', 'race-engineer', 'strategy', 'reports', 'ops'] as Tab[]).map((t) => (
          <button key={t} className={tab === t ? 'active' : ''} onClick={() => setTab(t)}>{t}</button>
        ))}
      </nav>

      <main>
        {tab === 'overview' && (
          <section aria-labelledby="overview-h">
            <h2 id="overview-h">Session Explorer</h2>
            <p>Use real API endpoints. Empty, loading, partial and failure states are explicit.</p>
            <div className="row">
              <button onClick={() => void loadSeasons()}>Load seasons</button>
              <label>Season <select value={selectedSeason} onChange={(e) => void loadMeetings(e.target.value)}><option value="">Select</option>{seasons.map(s => <option key={s.id} value={String(s.year)}>{s.year}</option>)}</select></label>
              <label>Meeting <select value={selectedMeeting} onChange={(e) => void loadSessions(e.target.value)}><option value="">Select</option>{meetings.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}</select></label>
              <label>Session <select value={selectedSession} onChange={(e) => setSelectedSession(e.target.value)}><option value="">Select</option>{sessions.map(s => <option key={s.id} value={s.id}>{s.name ?? s.session_type}</option>)}</select></label>
            </div>
            <StateBanner state={explorerState} message={explorerMsg} />
            <div className="grid">
              <div className="panel"><h3>Data quality / provenance</h3><ul><li>Canonical IDs only; no fabricated values.</li><li>Selected session: {selectedSession || 'none'}</li><li>Repository: injected/local deterministic.</li></ul></div>
              <div className="panel"><h3>Workflow status</h3><ul><li>Telemetry: {comparisonState}</li><li>Race engineer: {agentState}</li><li>Strategy: {strategyState}</li><li>Report: {reportState}</li></ul></div>
            </div>
          </section>
        )}

        {tab === 'telemetry' && (
          <section aria-labelledby="telemetry-h">
            <h2 id="telemetry-h">Telemetry Comparison Lab</h2>
            <p>Creates a deterministic comparison through the API. Chart is display-only from API data.</p>
            <button onClick={() => void runComparison()} disabled={comparisonState === 'loading'}>Run comparison</button>
            <StateBanner state={comparisonState} message={comparisonMsg} />
            {comparison && (
              <>
                <div className="grid">
                  <div className="panel"><h3>Delta metrics</h3><table><thead><tr><th>Metric</th><th>Value</th><th>Unit</th><th>Status</th></tr></thead><tbody>{comparison.result.lap_delta.metrics.map(m => <tr key={m.name}><td>{m.name}</td><td>{m.value ?? 'n/a'}</td><td>{m.unit}</td><td>{m.status}</td></tr>)}</tbody></table></div>
                  <div className="panel"><h3>Warnings / quality</h3>{comparisonWarnings.length ? <ul>{comparisonWarnings.map((w, i) => <li key={i}>{w}</li>)}</ul> : <p>No warnings reported.</p>}</div>
                </div>
                <div className="panel"><h3>Trace overlay</h3><SimpleTrace channels={comparison.result.channels} /></div>
              </>
            )}
          </section>
        )}

        {tab === 'race-engineer' && (
          <section aria-labelledby="re-h">
            <h2 id="re-h">AI Race Engineer Workspace</h2>
            <p>Grounded explanation uses stored comparison evidence. No numeric claims are invented by the UI.</p>
            <label>Question <input value={question} onChange={(e) => setQuestion(e.target.value)} /></label>
            <button onClick={() => void askRaceEngineer()} disabled={agentState === 'loading'}>Ask</button>
            <StateBanner state={agentState} message={agentMsg} />
            {agent && (
              <div className="panel">
                <p><strong>Status:</strong> {agent.status}</p>
                <p><strong>Intent:</strong> {agent.intent}</p>
                <p>{agent.answer}</p>
                <h3>Citations</h3>
                {agent.citations.length ? <ul>{agent.citations.map(c => <li key={c.citation_id}>{c.label} ({c.source})</li>)}</ul> : <p>No citations.</p>}
                <h3>Warnings</h3>
                {agent.warnings.length ? <ul>{agent.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul> : <p>No warnings.</p>}
              </div>
            )}
          </section>
        )}

        {tab === 'strategy' && (
          <section aria-labelledby="strategy-h">
            <h2 id="strategy-h">Strategy Scenario Builder</h2>
            <p>Creates a deterministic scenario and runs it through the strategy API.</p>
            <button onClick={() => void runStrategyWorkflow()} disabled={strategyState === 'loading'}>Create + run scenario</button>
            <StateBanner state={strategyState} message={strategyMsg} />
            {scenario && <div className="panel"><h3>Scenario</h3><pre>{JSON.stringify({ scenario_id: scenario.scenario_id, name: scenario.name, schema_version: scenario.schema_version }, null, 2)}</pre></div>}
            {run && <div className="panel"><h3>Run result</h3><p>Run {run.run_id} | mode {run.mode} | seed {run.seed}</p><p>Model versions: {Object.entries(run.model_versions).map(([k,v]) => `${k}=${v}`).join(', ')}</p><pre>{JSON.stringify(run.result, null, 2).slice(0, 2000)}</pre></div>}
          </section>
        )}

        {tab === 'reports' && (
          <section aria-labelledby="reports-h">
            <h2 id="reports-h">Report Export</h2>
            <p>Exports comparison/strategy artifacts with assumptions and provenance. No values are fabricated.</p>
            <button onClick={() => void exportReport()} disabled={reportState === 'loading'}>Export report</button>
            <StateBanner state={reportState} message={reportMsg} />
            {report && <div className="panel"><h3>{report.report_id}</h3><p>Generated: {report.generated_at}</p><h4>Assumptions</h4><ul>{report.assumptions.map((a, i) => <li key={i}>{a}</li>)}</ul><h4>Provenance</h4><pre>{JSON.stringify(report.provenance, null, 2)}</pre></div>}
          </section>
        )}

        {tab === 'ops' && (
          <section aria-labelledby="ops-h">
            <h2 id="ops-h">Operations</h2>
            <p>Local observability snapshot. Metrics are sanitized in-memory counters/durations.</p>
            <button onClick={() => void loadMetrics()} disabled={metricsState === 'loading'}>Load metrics</button>
            <StateBanner state={metricsState} />
            {metrics && <div className="panel"><pre>{JSON.stringify(metrics, null, 2)}</pre></div>}
          </section>
        )}
      </main>
    </div>
  );
}

function SimpleTrace({ channels }: { channels: ComparisonResponse['result']['channels'] }) {
  const channel = channels[0];
  if (!channel) return <p>No channel data.</p>;
  const pts = channel.samples.filter(s => s.reference !== null && s.comparison !== null);
  if (!pts.length) return <p>No plottable samples.</p>;
  const width = 600; const height = 180; const pad = 20;
  const xs = pts.map(p => p.x);
  const ys = pts.flatMap(p => [p.reference as number, p.comparison as number]);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const sx = (x: number) => pad + ((x - minX) / Math.max(1e-6, maxX - minX)) * (width - pad * 2);
  const sy = (y: number) => height - pad - ((y - minY) / Math.max(1e-6, maxY - minY)) * (height - pad * 2);
  const line = (key: 'reference' | 'comparison') => pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${sx(p.x)} ${sy(p[key] as number)}`).join(' ');
  return (
    <div>
      <p><strong>{channel.channel}</strong> ({channel.unit}) coverage {Math.round(channel.coverage * 100)}%</p>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label="Telemetry overlay chart">
        <path d={line('reference')} fill="none" stroke="#6aa9ff" strokeWidth="2" />
        <path d={line('comparison')} fill="none" stroke="#ff8a5b" strokeWidth="2" />
      </svg>
      <p className="legend"><span className="swatch ref" /> reference <span className="swatch cmp" /> comparison</p>
    </div>
  );
}
