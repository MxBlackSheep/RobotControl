import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import PendingIdentities from './PendingIdentities';
import { AccessPanel } from './SettingsSection';

const adminAPI = vi.hoisted(() => ({
  getPendingIdentities: vi.fn(), linkPendingIdentity: vi.fn(), createPendingAccount: vi.fn(), dismissPendingIdentity: vi.fn(),
  getAccessSettings: vi.fn(), saveAccessSettings: vi.fn(), resyncAccess: vi.fn(),
}));
vi.mock('@/services/api', () => ({ adminAPI, settingsAPI: {}, unwrapData: (response: any) => response?.data?.data ?? response?.data }));
afterEach(() => { vi.resetAllMocks(); });

const alice = { id: 7, email: 'alice@example.com', sub: 'subject-0123456789abcdef', first_seen_at: '2026-12-05T08:00:00Z', last_seen_at: '2026-12-05T09:00:00Z' };
const accounts = [{ user_id: '3', username: 'alice', email: 'alice@lab.example' }, { user_id: '1', username: 'admin' }];
const pending = (...items: unknown[]) => ({ data: { success: true, data: items } });
const refusal = (status: number, detail: string) => ({ isAxiosError: true, response: { status, data: { detail } } });

async function openQueue(onAccountsChanged = vi.fn()) {
  adminAPI.getPendingIdentities.mockResolvedValue(pending(alice));
  render(<PendingIdentities accounts={accounts} onAccountsChanged={onAccountsChanged} />);
  await screen.findByText('alice@example.com');
  return onAccountsChanged;
}

it('lists a pending sign-in with a shortened subject and a quiet empty state once reviewed', async () => {
  await openQueue();
  expect(screen.getByText('1 pending sign-in')).toBeTruthy();
  expect(screen.getByTitle(alice.sub).textContent).toBe('subject-…cdef');
  adminAPI.dismissPendingIdentity.mockResolvedValue({ data: { data: { id: 7 } } });
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss alice@example.com' }));
  await screen.findByText('No pending sign-ins.');
  expect(adminAPI.dismissPendingIdentity).toHaveBeenCalledWith(7);
  expect(screen.queryByRole('alert')).toBeNull();
});

it('links the sign-in to the chosen local account and refreshes accounts', async () => {
  const changed = await openQueue();
  fireEvent.click(screen.getByRole('button', { name: 'Link alice@example.com' }));
  const dialog = screen.getByRole('dialog');
  expect((within(dialog).getByRole('button', { name: 'Link' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.mouseDown(within(dialog).getByRole('combobox'));
  fireEvent.click(screen.getByRole('option', { name: 'alice (alice@lab.example)' }));
  adminAPI.linkPendingIdentity.mockResolvedValue({ data: { data: { user_id: '3', username: 'alice' } } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Link' }));
  await screen.findByText('No pending sign-ins.');
  expect(adminAPI.linkPendingIdentity).toHaveBeenCalledWith(7, 3);
  expect(changed).toHaveBeenCalledTimes(1);
});

it('creates a named account with the chosen role, keeping the item queued when refused', async () => {
  const changed = await openQueue();
  fireEvent.click(screen.getByRole('button', { name: 'Create account for alice@example.com' }));
  const dialog = screen.getByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('Username'), { target: { value: '  alice2  ' } });
  fireEvent.mouseDown(within(dialog).getAllByRole('combobox').at(-1)!);
  fireEvent.click(screen.getByRole('option', { name: 'Admin' }));
  adminAPI.createPendingAccount.mockRejectedValueOnce(refusal(409, 'Username is already in use'));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
  expect(await within(dialog).findByText('Username is already in use')).toBeTruthy();
  expect(screen.getByText('alice@example.com')).toBeTruthy();
  expect(changed).not.toHaveBeenCalled();
  adminAPI.createPendingAccount.mockResolvedValue({ data: { data: { user_id: '9', username: 'alice2' } } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
  await screen.findByText('No pending sign-ins.');
  expect(adminAPI.createPendingAccount).toHaveBeenLastCalledWith(7, 'alice2', 'admin');
  expect(changed).toHaveBeenCalledTimes(1);
});

it('resyncs from the Worker and shows the count, cursor and epoch, or the reason it failed', async () => {
  adminAPI.getAccessSettings.mockResolvedValue({ data: { data: { team_domain: 'lab', application_audience: 'aud', worker_address: 'https://worker', has_worker_key: true } } });
  render(<AccessPanel />);
  const button = await screen.findByRole('button', { name: 'Resync from Worker' });
  adminAPI.resyncAccess.mockResolvedValueOnce({ data: { ok: true, db_epoch: 'epoch-1', cursor: 42, synced_events: 5 } });
  fireEvent.click(button);
  expect((await screen.findByRole('status')).textContent).toBe('Synced 5 changes · cursor 42 · epoch epoch-1');
  adminAPI.resyncAccess.mockRejectedValueOnce(refusal(502, 'Access Worker changes could not be synced'));
  fireEvent.click(button);
  await waitFor(() => expect(screen.getByRole('alert').textContent).toBe('Access Worker changes could not be synced'));
});
