import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import SQLiteHealthPanel from './SQLiteHealthPanel';
import { api } from '../services/api';
vi.mock('../services/api', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
beforeEach(() => vi.clearAllMocks());

const unhealthy = { token: 'review', healthy: false, structural_error: false, message: 'Review changes',
  issues: [{ kind: 'orphan_token', id: 1, description: 'Remove dangling token', repairable: true }] };
const healthy = { token: 'ok', healthy: true, structural_error: false, message: 'Checks passed', issues: [] };

it('loads both databases on open and shows no repair controls when healthy', async () => {
  vi.mocked(api.get).mockResolvedValue({ data: healthy });
  render(<SQLiteHealthPanel />);
  expect(await screen.findByText('Scheduling storage: healthy')).toBeTruthy();
  expect(await screen.findByText('Authentication storage: healthy')).toBeTruthy();
  expect(api.get).toHaveBeenCalledWith('/api/admin/sqlite/scheduling/preview', { timeout: 60000 });
  expect(api.get).toHaveBeenCalledWith('/api/admin/sqlite/authentication/preview', { timeout: 60000 });
  expect(screen.queryByRole('button', { name: /apply reviewed repairs/ })).toBeNull();
  expect(screen.queryByText(/Preview repairs first/)).toBeNull();
});

it('shows a plain summary and repair controls on open when a database needs attention, then repairs with the reviewed token', async () => {
  vi.mocked(api.get).mockImplementation(async (url: string) => ({ data: url.includes('/authentication/') ? unhealthy : healthy }));
  vi.mocked(api.post).mockResolvedValue({ data: { backup: 'backup.db', preview: { ...healthy } } });
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  render(<SQLiteHealthPanel />);
  await screen.findByText(/Authentication storage: needs review/);
  expect(screen.getByText('Scheduling storage: healthy')).toBeTruthy();
  expect(screen.getAllByRole('button', { name: 'Back up and apply reviewed repairs' })).toHaveLength(1);
  expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Back up and apply reviewed repairs' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/admin/sqlite/authentication/repair', { token: 'review' }, { timeout: 60000 }));
  expect(await screen.findByText(/Verified backup saved/)).toBeTruthy();
  expect(screen.getByText('Authentication storage: healthy')).toBeTruthy();
});

it('never enables automatic repair for ambiguous history or corruption', async () => {
  vi.mocked(api.get).mockResolvedValue({ data: { token: 'review', healthy: false, structural_error: false, message: 'Review required',
    issues: [{ kind: 'execution_conflict', id: 'run', description: 'Conflicting history', repairable: false }] } });
  render(<SQLiteHealthPanel />);
  await screen.findAllByText(/Conflicting history/);
  for (const button of screen.getAllByRole('button', { name: 'Back up and apply reviewed repairs' })) expect((button as HTMLButtonElement).disabled).toBe(true);
});
