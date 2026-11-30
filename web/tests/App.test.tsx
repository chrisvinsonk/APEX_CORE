import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from '../src/App';

const seasonPage = { items: [{ id: 'season:openf1:2026', year: 2026, schema_version: '1.0.0' }], total: 1, limit: 50, offset: 0 };
const meetingPage = { items: [{ id: 'meeting:openf1:1250', season_id: 'season:openf1:2026', name: 'Italian Grand Prix' }], total: 1, limit: 50, offset: 0 };
const sessionPage = { items: [{ id: 'session:openf1:9001', meeting_id: 'meeting:openf1:1250', session_type: 'race', name: 'Race' }], total: 1, limit: 50, offset: 0 };

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('APEX workspace', () => {
  it('renders shell and navigation', () => {
    render(<App />);
    expect(screen.getByRole('heading', { name: /APEX Engineering Workspace/i })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: /Primary/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'telemetry' })).toBeInTheDocument();
  });

  it('handles session explorer loading and empty states', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('/api/v1/seasons')) return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      return jsonResponse({ code: 'NOT_FOUND', message: 'not found', details: {}, request_id: 'r1' }, 404);
    });
    render(<App />);
    fireEvent.click(screen.getAllByRole('button', { name: 'Load seasons' })[0]!);
    await waitFor(() => expect(document.body.textContent || '').toMatch(/No data available|empty/i));
  });

  it('runs telemetry comparison workflow and renders warnings/metrics', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith('/api/v1/seasons')) return jsonResponse(seasonPage);
      if (url.includes('/api/v1/meetings?season=2026')) return jsonResponse(meetingPage);
      if (url.includes('/api/v1/sessions?meeting_id=')) return jsonResponse(sessionPage);
      if (url.endsWith('/api/v1/telemetry/comparisons') && init?.method === 'POST') {
        return jsonResponse({
          comparison_id: 'cmp-1',
          result: {
            status: 'partial',
            warnings: ['gap masked'],
            channels: [{ channel: 'speed_kph', unit: 'kph', coverage: 0.9, samples: [{ x: 0, reference: 280, comparison: 283, valid: true }, { x: 1, reference: 281, comparison: 284, valid: true }] }],
            lap_delta: { metrics: [{ name: 'lap_time_delta_s', value: -0.5, unit: 's', status: 'ok' }] },
            corners: [],
            provenance: {}
          }
        }, 201);
      }
      return jsonResponse({ code: 'INTERNAL_ERROR', message: 'bad', details: {}, request_id: 'r' }, 500);
    });

    render(<App />);
    fireEvent.click(screen.getAllByRole('button', { name: 'Load seasons' })[0]!);
    await screen.findByRole('option', { name: '2026' });
    fireEvent.change(screen.getAllByLabelText('Season')[0]!, { target: { value: '2026' } });
    await screen.findByRole('option', { name: 'Italian Grand Prix' });
    fireEvent.change(screen.getAllByLabelText('Meeting')[0]!, { target: { value: 'meeting:openf1:1250' } });
    await screen.findByRole('option', { name: 'Race' });
    fireEvent.change(screen.getAllByLabelText('Session')[0]!, { target: { value: 'session:openf1:9001' } });

    fireEvent.click(screen.getAllByRole('button', { name: 'telemetry' })[0]!);
    fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }));
    await screen.findByText('lap_time_delta_s');
    expect(screen.getAllByText(/gap masked/i).length).toBeGreaterThan(0);
  });

  it('shows race engineer failure state', async () => {
    render(<App />);
    fireEvent.click(screen.getAllByRole('button', { name: 'race-engineer' })[0]!);
    fireEvent.click(screen.getAllByRole('button', { name: 'Ask' })[0]!);
    await waitFor(() => expect(document.body.textContent || '').toMatch(/Create a comparison first|Request failed|error/i));
  });
});
