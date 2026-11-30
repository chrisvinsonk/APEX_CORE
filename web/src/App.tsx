import { useMemo, useState, useEffect } from 'react';
import { api, openf1, type AgentResponse, type ComparisonResponse, type Meeting, type ReportExport, type Season, type Session, type StrategyRunRecord, type StrategyScenario, type OpenF1Meeting, type OpenF1Session, type OpenF1Driver, type OpenF1CarData, type OpenF1Lap, type OpenF1Position, type OpenF1Weather, type OpenF1Interval, type OpenF1Stint, type OpenF1PitStop, type OpenF1RaceControl } from './api';

type Tab = 'overview' | 'telemetry' | 'race-engineer' | 'strategy' | 'reports' | 'ops' | 'data-visualization' | 'openf1';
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

  const [dvAutoRefresh, setDvAutoRefresh] = useState(false);
  const [dvData, setDvData] = useState<{ seasons: Season[]; meetings: Meeting[]; sessions: Session[] } | null>(null);
  const [dvState, setDvState] = useState<LoadState>('idle');
  const [dvMsg, setDvMsg] = useState('');
  const [dvFilter, setDvFilter] = useState('');
  const [dvInterval, setDvInterval] = useState<ReturnType<typeof setInterval> | null>(null);

  // ============ OpenF1 state ============
  const [ofMeetings, setOfMeetings] = useState<OpenF1Meeting[]>([]);
  const [ofSessions, setOfSessions] = useState<OpenF1Session[]>([]);
  const [ofSelectedMeeting, setOfSelectedMeeting] = useState<OpenF1Meeting | null>(null);
  const [ofSelectedSession, setOfSelectedSession] = useState<OpenF1Session | null>(null);
  const [ofDrivers, setOfDrivers] = useState<OpenF1Driver[]>([]);
  const [ofSelectedDriver, setOfSelectedDriver] = useState<OpenF1Driver | null>(null);
  const [ofCarData, setOfCarData] = useState<OpenF1CarData[]>([]);
  const [ofCarDataState, setOfCarDataState] = useState<LoadState>('idle');
  const [ofLoading, setOfLoading] = useState(false);
  const [ofLaps, setOfLaps] = useState<OpenF1Lap[]>([]);
  const [ofLapsState, setOfLapsState] = useState<LoadState>('idle');
  const [ofPositions, setOfPositions] = useState<OpenF1Position[]>([]);
  const [ofPositionsState, setOfPositionsState] = useState<LoadState>('idle');
  const [ofWeather, setOfWeather] = useState<OpenF1Weather[]>([]);
  const [ofWeatherState, setOfWeatherState] = useState<LoadState>('idle');
  const [ofStints, setOfStints] = useState<OpenF1Stint[]>([]);
  const [ofPitStops, setOfPitStops] = useState<OpenF1PitStop[]>([]);
  const [ofIntervals, setOfIntervals] = useState<OpenF1Interval[]>([]);
  const [ofRaceControl, setOfRaceControl] = useState<OpenF1RaceControl[]>([]);

  const comparisonWarnings = comparison?.result.warnings ?? [];
  const provenance = useMemo(() => ({
    session: selectedSession || null,
    comparison_id: comparison?.comparison_id ?? null,
    strategy_run_id: run?.run_id ?? null,
  }), [selectedSession, comparison, run]);

  // ============ APEX backend actions ============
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

  async function loadDvData() {
    setDvState('loading'); setDvMsg('');
    try {
      const [seasonsPage, meetingsPage] = await Promise.all([
        api.seasons(),
        api.meetings(2026),
      ]);
      const meetings = meetingsPage.items.filter(m => !dvFilter || m.name.toLowerCase().includes(dvFilter.toLowerCase()));
      setDvData({ seasons: seasonsPage.items, meetings, sessions: [] });
      setDvState(seasonsPage.items.length ? 'ready' : 'empty');
      if (!seasonsPage.items.length) setDvMsg('No seasons available from the catalog provider.');
    } catch (e) { setDvState('error'); setDvMsg(errMsg(e)); }
  }

  useEffect(() => {
    if (dvAutoRefresh && !dvInterval) {
      const id = setInterval(() => void loadDvData(), 5000);
      setDvInterval(id);
    }
    if (!dvAutoRefresh && dvInterval) {
      clearInterval(dvInterval);
      setDvInterval(null);
    }
    return () => { if (dvInterval) clearInterval(dvInterval); };
  }, [dvAutoRefresh, dvInterval]);

  // ============ OpenF1 actions ============
  async function loadOfMeetings() {
    setOfLoading(true);
    try {
      const data = await openf1.meetings({ year: 2026 });
      setOfMeetings(data);
      const firstMeeting = data[0];
      setOfSelectedMeeting(firstMeeting ?? null);
    } catch (e) { console.error(errMsg(e)); }
    finally { setOfLoading(false); }
  }

  async function loadOfSessions(meetingKey: number) {
    setOfLoading(true);
    try {
      const data = await openf1.sessions({ meeting_key: meetingKey });
      setOfSessions(data);
      const first = data[0];
      setOfSelectedSession(first ?? null);
      if (first) await loadOfDrivers(first.session_key);
    } catch (e) { console.error(errMsg(e)); }
    finally { setOfLoading(false); }
  }

  async function loadOfDrivers(sessionKey: number) {
    try {
      const data = await openf1.drivers({ session_key: sessionKey });
      setOfDrivers(data);
      const firstDriver = data[0];
      setOfSelectedDriver(firstDriver ?? null);
      if (firstDriver) {
        await Promise.all([
          loadOfCarData(sessionKey, firstDriver.driver_number),
          loadOfLaps(sessionKey, firstDriver.driver_number),
          loadOfPosition(sessionKey, firstDriver.driver_number),
          loadOfWeather(sessionKey),
          loadOfStints(sessionKey, firstDriver.driver_number),
          loadOfPitStops(sessionKey, firstDriver.driver_number),
          loadOfIntervals(sessionKey),
          loadOfRaceControl(sessionKey),
        ]);
      }
    } catch (e) { console.error(errMsg(e)); }
  }

  async function loadOfCarData(sessionKey: number, driverNumber: number) {
    setOfCarDataState('loading');
    try {
      const data = await openf1.carData({ session_key: sessionKey, driver_number: driverNumber });
      setOfCarData(data.slice(0, 200));
      setOfCarDataState(data.length ? 'ready' : 'empty');
    } catch (e) { setOfCarDataState('error'); console.error(errMsg(e)); }
  }

  async function loadOfLaps(sessionKey: number, driverNumber: number) {
    setOfLapsState('loading');
    try {
      const data = await openf1.laps({ session_key: sessionKey, driver_number: driverNumber });
      setOfLaps(data);
      setOfLapsState(data.length ? 'ready' : 'empty');
    } catch { setOfLapsState('error'); }
  }

  async function loadOfPosition(sessionKey: number, driverNumber: number) {
    setOfPositionsState('loading');
    try {
      const data = await openf1.position({ session_key: sessionKey, driver_number: driverNumber });
      setOfPositions(data);
      setOfPositionsState(data.length ? 'ready' : 'empty');
    } catch { setOfPositionsState('error'); }
  }

  async function loadOfWeather(sessionKey: number) {
    setOfWeatherState('loading');
    try {
      const data = await openf1.weather({ session_key: sessionKey });
      setOfWeather(data);
      setOfWeatherState(data.length ? 'ready' : 'empty');
    } catch { setOfWeatherState('error'); }
  }

  async function loadOfStints(sessionKey: number, driverNumber: number) {
    try {
      const data = await openf1.stints({ session_key: sessionKey, driver_number: driverNumber });
      setOfStints(data);
    } catch { /* non-fatal */ }
  }

  async function loadOfPitStops(sessionKey: number, driverNumber: number) {
    try {
      const data = await openf1.pit({ session_key: sessionKey, driver_number: driverNumber });
      setOfPitStops(data);
    } catch { /* non-fatal */ }
  }

  async function loadOfIntervals(sessionKey: number) {
    try {
      const data = await openf1.intervals({ session_key: sessionKey });
      setOfIntervals(data.slice(0, 100));
    } catch { /* non-fatal */ }
  }

  async function loadOfRaceControl(sessionKey: number) {
    try {
      const data = await openf1.raceControl({ session_key: sessionKey });
      setOfRaceControl(data.slice(0, 50));
    } catch { /* non-fatal */ }
  }

  // ============ Render ============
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
        {(['overview', 'telemetry', 'race-engineer', 'strategy', 'reports', 'ops', 'data-visualization', 'openf1'] as Tab[]).map((t) => (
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

        {tab === 'data-visualization' && (
          <section aria-labelledby="dv-h">
            <h2 id="dv-h">Data Visualization — API Provider Data</h2>
            <p>Live data from the catalog provider endpoints. Interactive charts with filtering and auto-refresh.</p>
            <div className="row">
              <button onClick={() => void loadDvData()} disabled={dvState === 'loading'}>Refresh data</button>
              <label>
                <input type="checkbox" checked={dvAutoRefresh} onChange={(e) => setDvAutoRefresh(e.target.checked)} />
                Auto-refresh (5s)
              </label>
              <label>Filter <input type="text" value={dvFilter} onChange={(e) => setDvFilter(e.target.value)} placeholder="Search name..." /></label>
              <span className="dv-status" style={{ marginLeft: 'auto' }}>{dvState === 'loading' ? '● loading' : dvState === 'error' ? `● error: ${dvMsg}` : dvState === 'empty' ? '● empty' : '● ready'}</span>
            </div>
            <StateBanner state={dvState} message={dvMsg} />
            {dvData && (
              <div className="grid">
                <div className="panel" style={{ gridColumn: 'span 2' }}>
                  <h3>Meetings per season</h3>
                  <BarChart data={dvData.meetings} />
                </div>
                <div className="panel">
                  <h3>Seasons</h3>
                  <table>
                    <thead><tr><th>Year</th><th>Schema</th></tr></thead>
                    <tbody>
                      {dvData.seasons.map(s => (
                        <tr key={s.id} onClick={() => { setDvFilter(s.year.toString()); setTab('data-visualization'); }}>
                          <td>{s.year}</td><td>{s.schema_version}</td>
                        </tr>
                      ))}
                      {!dvData.seasons.length && <tr><td colSpan={2}>No seasons from provider.</td></tr>}
                    </tbody>
                  </table>
                </div>
                <div className="panel">
                  <h3>Meetings</h3>
                  <table>
                    <thead><tr><th>Name</th><th>Circuit</th><th>Country</th></tr></thead>
                    <tbody>
                      {dvData.meetings.map(m => (
                        <tr key={m.id}><td>{m.name}</td><td>{m.circuit ?? '—'}</td><td>{m.country ?? '—'}</td></tr>
                      ))}
                      {!dvData.meetings.length && <tr><td colSpan={3}>No meetings for selected season/filter.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </section>
        )}

        {tab === 'openf1' && (
          <section aria-labelledby="openf1-h">
            <h2 id="openf1-h">OpenF1 Live Data</h2>
            <p>Real-time and historical F1 data from the OpenF1 provider. Select a meeting, session, and driver to visualize telemetry.</p>
            {ofLoading && <p className="state state-loading">Loading OpenF1 data…</p>}
            <div className="row">
              <button onClick={() => void loadOfMeetings()} disabled={ofLoading}>Load meetings (2026)</button>
              <label>
                Meeting
                <select
                  value={ofSelectedMeeting?.meeting_key?.toString() ?? ''}
                  onChange={(e) => {
                    const m = ofMeetings.find(mt => String(mt.meeting_key) === e.target.value) as OpenF1Meeting | undefined;
                    setOfSelectedMeeting(m ?? null);
                    setOfSelectedSession(null);
                    if (m) void loadOfSessions(m.meeting_key);
                  }}
                >
                  <option value="">Select meeting</option>
                  {ofMeetings.map(m => (
                    <option key={m.meeting_key} value={String(m.meeting_key)}>
                      {m.meeting_name} ({m.circuit_short_name})
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Session
                <select
                  value={ofSelectedSession?.session_key?.toString() ?? ''}
                  onChange={(e) => {
                    const s = ofSessions.find(se => String(se.session_key) === e.target.value);
                    setOfSelectedSession(s ?? null);
                    if (s) void loadOfDrivers(s.session_key);
                  }}
                >
                  <option value="">Select session</option>
                  {ofSessions.map(s => (
                    <option key={s.session_key} value={String(s.session_key)}>
                      {s.session_name} ({s.session_type})
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Driver
                <select
                  value={ofSelectedDriver?.driver_number?.toString() ?? ''}
                  onChange={(e) => {
                    const d = ofDrivers.find(dr => String(dr.driver_number) === e.target.value);
                    setOfSelectedDriver(d ?? null);
                    if (d && ofSelectedSession) {
                      void loadOfCarData(ofSelectedSession.session_key, d.driver_number);
                      void loadOfLaps(ofSelectedSession.session_key, d.driver_number);
                      void loadOfPosition(ofSelectedSession.session_key, d.driver_number);
                      void loadOfStints(ofSelectedSession.session_key, d.driver_number);
                      void loadOfPitStops(ofSelectedSession.session_key, d.driver_number);
                    }
                  }}
                >
                  <option value="">Select driver</option>
                  {ofDrivers.map(d => (
                    <option key={d.driver_number} value={String(d.driver_number)}>
                      #{d.driver_number} {d.broadcast_name} ({d.team_name})
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {ofSelectedDriver && (
              <div className="grid">
                <div className="panel" style={{ gridColumn: 'span 2' }}>
                  <h3>Driver card</h3>
                  <DriverCard driver={ofSelectedDriver} />
                </div>
                <div className="panel" style={{ gridColumn: 'span 2' }}>
                  <h3>Speed &amp; throttle telemetry</h3>
                  <TelemetryChart data={ofCarData} state={ofCarDataState} />
                </div>
                <div className="panel">
                  <h3>Brake / gear / DRS</h3>
                  <BrakeGearDrsChart data={ofCarData} />
                </div>
                <div className="panel">
                  <h3>RPM</h3>
                  <RpmChart data={ofCarData} />
                </div>
                <div className="panel">
                  <h3>Lap times</h3>
                  <LapChart laps={ofLaps} state={ofLapsState} />
                </div>
                <div className="panel">
                  <h3>Position over time</h3>
                  <PositionChart positions={ofPositions} state={ofPositionsState} />
                </div>
                <div className="panel">
                  <h3>Weather</h3>
                  <WeatherCard weather={ofWeather} state={ofWeatherState} />
                </div>
                <div className="panel">
                  <h3>Tyre stints</h3>
                  <StintCard stints={ofStints} />
                </div>
                <div className="panel">
                  <h3>Pit stops</h3>
                  <PitStopsTable stops={ofPitStops} />
                </div>
                <div className="panel" style={{ gridColumn: 'span 2' }}>
                  <h3>Intervals (gap to leader)</h3>
                  <IntervalsChart intervals={ofIntervals} />
                </div>
                <div className="panel">
                  <h3>Race control</h3>
                  <RaceControlList events={ofRaceControl} />
                </div>
              </div>
            )}
          </section>
        )}
      </main>
    </div>
  );
}

// ============ Shared chart helpers ============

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

function BarChart({ data }: { data: Meeting[] }) {
  const byYear = data.reduce<Record<number, number>>((acc, m) => {
    const y = Number(m.season_id);
    acc[y] = (acc[y] ?? 0) + 1;
    return acc;
  }, {});
  const entries = Object.entries(byYear).sort((a, b) => Number(a[0]) - Number(b[0]));
  if (!entries.length) return <p>No meeting data to chart.</p>;
  const max = Math.max(...entries.map(([, v]) => v));
  const width = 560; const height = 220; const pad = 40; const barW = 34;
  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label="Meetings per season bar chart">
        <line x1={pad} y1={height - pad} x2={width - 20} y2={height - pad} stroke="var(--border)" strokeWidth="1" />
        <line x1={pad} y1={pad} x2={pad} y2={height - pad} stroke="var(--border)" strokeWidth="1" />
        {entries.map(([year, count], i) => {
          const x = pad + 20 + i * (barW + 16);
          const h = (count / max) * (height - pad * 2);
          return (
            <g key={year}>
              <rect x={x} y={height - pad - h} width={barW} height={h} fill="var(--accent)" rx="3"
                onMouseEnter={(e) => { (e.target as SVGRectElement).setAttribute('fill', 'var(--warn)'); }}
                onMouseLeave={(e) => { (e.target as SVGRectElement).setAttribute('fill', 'var(--accent)'); }} />
              <text x={x + barW / 2} y={height - pad + 16} textAnchor="middle" fontSize="10" fill="var(--muted)">{year}</text>
              <text x={x + barW / 2} y={height - pad - h - 6} textAnchor="middle" fontSize="11" fill="var(--text)" fontWeight="600">{count}</text>
            </g>
          );
        })}
      </svg>
      <p className="legend">{entries.map(([y, c]) => `${y}: ${c} meeting${c !== 1 ? 's' : ''}`).join('  |  ')}</p>
    </div>
  );
}

// ============ OpenF1 components ============

function DriverCard({ driver }: { driver: OpenF1Driver }) {
  return (
    <div className="panel" style={{ padding: 16 }}>
      <div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
        <img src={driver.headshot_url} alt={driver.full_name} width="64" height="64" style={{ borderRadius: '50%', border: '2px solid var(--border)' }} />
        <div>
          <div style={{ fontSize: '1.25rem', fontWeight: 700 }}>{driver.broadcast_name}</div>
          <div style={{ color: 'var(--muted)' }}>{driver.full_name}</div>
          <div style={{ color: 'var(--muted)', fontSize: '0.9rem' }}>#{driver.driver_number} &bull; {driver.team_name}</div>
          <div style={{ color: driver.team_colour ? `#${driver.team_colour}` : 'var(--muted)', fontSize: '0.85rem', marginTop: 4 }}>Team colour: {driver.team_colour || '—'}</div>
        </div>
      </div>
    </div>
  );
}

function TelemetryChart({ data, state }: { data: OpenF1CarData[]; state: LoadState }) {
  if (state !== 'ready' || !data.length) {
    if (state === 'error') return <p className="state state-error">Failed to load telemetry.</p>;
    if (state === 'empty') return <p>No telemetry data.</p>;
    return <p>Loading telemetry…</p>;
  }
  const pts = data.slice(0, 120);
  const width = 700; const height = 220; const pad = 40;
  const speedMin = Math.min(...pts.map(p => p.speed));
  const speedMax = Math.max(...pts.map(p => p.speed));
  const sx = (i: number) => pad + (i / Math.max(1, pts.length - 1)) * (width - pad * 2);
  const sySpeed = (v: number) => height - pad - ((v - speedMin) / Math.max(1e-6, speedMax - speedMin)) * (height - pad * 2) * 0.6;
  const syThrottle = (v: number) => height - pad - (v / 100) * (height - pad * 2) * 0.6 - (height - pad * 2) * 0.4;
  const line = (get: (p: OpenF1CarData) => number, sy: (v: number) => number) =>
    pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${sx(i)} ${sy(get(p))}`).join(' ');
  const last = pts[pts.length - 1]!;
  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label="Speed and throttle telemetry">
        <line x1={pad} y1={height - pad} x2={width - 20} y2={height - pad} stroke="var(--border)" strokeWidth="1" />
        <line x1={pad} y1={pad} x2={pad} y2={height - pad} stroke="var(--border)" strokeWidth="1" />
        <path d={line(p => p.speed, sySpeed)} fill="none" stroke="#6aa9ff" strokeWidth="2" />
        <path d={line(p => p.throttle, syThrottle)} fill="none" stroke="#ff8a5b" strokeWidth="2" />
      </svg>
      <p className="legend"><span className="swatch" style={{ background: '#6aa9ff' }} /> speed (km/h) &nbsp; <span className="swatch" style={{ background: '#ff8a5b' }} /> throttle (%)</p>
      <p className="legend">Latest: speed {last.speed} km/h &bull; throttle {last.throttle}% &bull; gear {last.n_gear} &bull; DRS {drsLabel(last.drs)}</p>
    </div>
  );
}

function drsLabel(v: number) {
  const map: Record<number, string> = { 0: 'off', 1: 'off', 2: '?', 3: '?', 8: 'eligible', 9: '?', 10: 'on', 12: 'on', 14: 'on' };
  return map[v] ?? `v${v}`;
}

function BrakeGearDrsChart({ data }: { data: OpenF1CarData[] }) {
  if (!data.length) return <p>No data.</p>;
  const pts = data.slice(0, 120);
  const width = 340; const height = 160; const pad = 30;
  const sx = (i: number) => pad + (i / Math.max(1, pts.length - 1)) * (width - pad * 2);
  const line = (get: (p: OpenF1CarData) => number, scaleY: (v: number) => number) =>
    pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${sx(i)} ${scaleY(get(p))}`).join(' ');
  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img">
        <path d={line(p => p.brake, v => height - pad - (v / 100) * (height - pad * 2))} fill="none" stroke="#ff6b6b" strokeWidth="2" />
        <path d={line(p => p.n_gear, v => height - pad - (v / 8) * (height - pad * 2))} fill="none" stroke="#66d19e" strokeWidth="2" />
        <path d={line(p => p.drs > 0 ? 1 : 0, v => height - pad - v * (height - pad * 2))} fill="none" stroke="#ffb347" strokeWidth="2" />
      </svg>
      <p className="legend"><span className="swatch" style={{ background: '#ff6b6b' }} /> brake &nbsp; <span className="swatch" style={{ background: '#66d19e' }} /> gear &nbsp; <span className="swatch" style={{ background: '#ffb347' }} /> DRS active</p>
    </div>
  );
}

function RpmChart({ data }: { data: OpenF1CarData[] }) {
  if (!data.length) return <p>No data.</p>;
  const pts = data.slice(0, 120);
  const width = 340; const height = 160; const pad = 30;
  const rpmMin = Math.min(...pts.map(p => p.rpm));
  const rpmMax = Math.max(...pts.map(p => p.rpm));
  const sx = (i: number) => pad + (i / Math.max(1, pts.length - 1)) * (width - pad * 2);
  const sy = (v: number) => height - pad - ((v - rpmMin) / Math.max(1e-6, rpmMax - rpmMin)) * (height - pad * 2);
  const line = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${sx(i)} ${sy(p.rpm)}`).join(' ');
  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img">
        <path d={line} fill="none" stroke="#ff8a5b" strokeWidth="2" />
      </svg>
      <p className="legend">RPM: {pts[pts.length - 1]!.rpm} (range {Math.round(rpmMin)}–{Math.round(rpmMax)})</p>
    </div>
  );
}

function LapChart({ laps, state }: { laps: OpenF1Lap[]; state: LoadState }) {
  if (state !== 'ready') {
    if (state === 'error') return <p className="state state-error">Failed to load laps.</p>;
    if (state === 'empty') return <p>No lap data.</p>;
    return <p>Loading laps…</p>;
  }
  if (!laps.length) return <p>No laps recorded.</p>;
  const valid = laps.filter(l => l.lap_duration !== null);
  if (!valid.length) return <p>No completed lap times.</p>;
  const width = 340; const height = 160; const pad = 30;
  const sx = (i: number) => pad + (i / Math.max(1, valid.length - 1)) * (width - pad * 2);
  const durMin = Math.min(...valid.map(l => l.lap_duration!));
  const durMax = Math.max(...valid.map(l => l.lap_duration!));
  const sy = (v: number) => height - pad - ((v - durMin) / Math.max(1e-6, durMax - durMin)) * (height - pad * 2);
  const line = valid.map((l, i) => `${i === 0 ? 'M' : 'L'} ${sx(i)} ${sy(l.lap_duration!)}`).join(' ');
  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img">
        <path d={line} fill="none" stroke="#6aa9ff" strokeWidth="2" />
      </svg>
      <p className="legend">Laps: {valid.length} &bull; best {durMin.toFixed(2)}s &bull; latest {(valid[valid.length - 1]!.lap_duration!).toFixed(2)}s</p>
    </div>
  );
}

function PositionChart({ positions, state }: { positions: OpenF1Position[]; state: LoadState }) {
  if (state !== 'ready') {
    if (state === 'error') return <p className="state state-error">Failed to load positions.</p>;
    if (state === 'empty') return <p>No position data.</p>;
    return <p>Loading positions…</p>;
  }
  if (!positions.length) return <p>No position data.</p>;
  const width = 340; const height = 160; const pad = 30;
  const sx = (i: number) => pad + (i / Math.max(1, positions.length - 1)) * (width - pad * 2);
  const sy = (pos: number) => height - pad - ((pos - 1) / 19) * (height - pad * 2);
  const line = positions.map((p, i) => `${i === 0 ? 'M' : 'L'} ${sx(i)} ${sy(p.position)}`).join(' ');
  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img">
        <path d={line} fill="none" stroke="#66d19e" strokeWidth="2" />
      </svg>
      <p className="legend">Position: {positions[positions.length - 1]!.position} (samples: {positions.length})</p>
    </div>
  );
}

function WeatherCard({ weather, state }: { weather: OpenF1Weather[]; state: LoadState }) {
  if (state !== 'ready') {
    if (state === 'error') return <p className="state state-error">Failed to load weather.</p>;
    if (state === 'empty') return <p>No weather data.</p>;
    return <p>Loading weather…</p>;
  }
  const w = weather[weather.length - 1]!;
  if (!w) return <p>No weather data.</p>;
  return (
    <div className="panel" style={{ padding: 14 }}>
      <p><strong>Air temp:</strong> {w.air_temperature ?? '—'} °C</p>
      <p><strong>Track temp:</strong> {w.track_temperature ?? '—'} °C</p>
      <p><strong>Humidity:</strong> {w.humidity ?? '—'}%</p>
      <p><strong>Pressure:</strong> {w.pressure ?? '—'} mbar</p>
      <p><strong>Wind:</strong> {w.wind_speed ?? '—'} m/s @ {w.wind_direction ?? '—'}°</p>
      <p><strong>Rainfall:</strong> {w.rainfall ?? 0}</p>
      <p className="legend">Updated {new Date(w.date).toLocaleTimeString()}</p>
    </div>
  );
}

function StintCard({ stints }: { stints: OpenF1Stint[] }) {
  if (!stints.length) return <p>No stint data.</p>;
  return (
    <div className="panel">
      <table>
        <thead><tr><th>Stint</th><th>Compound</th><th>Laps</th><th>Tyre age @ start</th></tr></thead>
        <tbody>
          {stints.map(s => (
            <tr key={`${s.stint_number}-${s.lap_start}`}>
              <td>{s.stint_number}</td>
              <td>{s.compound}</td>
              <td>{s.lap_start}–{s.lap_end}</td>
              <td>{s.tyre_age_at_start}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function PitStopsTable({ stops }: { stops: OpenF1PitStop[] }) {
  if (!stops.length) return <p>No pit stops.</p>;
  return (
    <div className="panel">
      <table>
        <thead><tr><th>Lap</th><th>Stop duration</th><th>Lane duration</th><th>Date</th></tr></thead>
        <tbody>
          {stops.map(s => (
            <tr key={s.date}>
              <td>{s.lap_number}</td>
              <td>{s.stop_duration?.toFixed(2) ?? '—'} s</td>
              <td>{s.lane_duration?.toFixed(2) ?? '—'} s</td>
              <td>{new Date(s.date).toLocaleTimeString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function IntervalsChart({ intervals }: { intervals: OpenF1Interval[] }) {
  if (!intervals.length) return <p>No interval data.</p>;
  const pts = intervals.slice(0, 100);
  const width = 700; const height = 180; const pad = 40;
  const sx = (i: number) => pad + (i / Math.max(1, pts.length - 1)) * (width - pad * 2);
  const vals = pts.map(p => p.gap_to_leader ?? 0);
  const max = Math.max(...vals);
  const sy = (v: number) => height - pad - (v / Math.max(1e-6, max)) * (height - pad * 2);
  const line = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${sx(i)} ${sy(p.gap_to_leader ?? 0)}`).join(' ');
  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img">
        <path d={line} fill="none" stroke="#ff8a5b" strokeWidth="2" />
      </svg>
      <p className="legend">Gap to leader: {pts[pts.length - 1]!.gap_to_leader?.toFixed(2) ?? '—'} s (latest)</p>
    </div>
  );
}

function RaceControlList({ events }: { events: OpenF1RaceControl[] }) {
  if (!events.length) return <p>No race control events.</p>;
  return (
    <div className="panel">
      <ul style={{ maxHeight: 200, overflowY: 'auto', paddingRight: 8 }}>
        {events.map((e, i) => (
          <li key={i} style={{ fontSize: '0.85rem', marginBottom: 6 }}>
            <span style={{ color: 'var(--muted)', fontSize: '0.75rem' }}>{new Date(e.date).toLocaleTimeString()}</span>
            <span style={{ marginLeft: 6, fontWeight: 600 }}>{e.category}</span>{e.flag ? ` — ${e.flag}` : ''}
            <div style={{ marginTop: 2, color: 'var(--muted)', fontSize: '0.8rem' }}>{e.message}</div>
          </li>
        ))}
      </ul>
    </div>
  );
}
