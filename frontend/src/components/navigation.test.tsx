import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';

import { useKeyboardNavigation } from '../hooks/useKeyboardNavigation';
import { allowedSections, allowedSchedulingSections, isLocalUser, useModuleSection, useSchedulingSection, useSidebarLayout, visibleNavigation, type NavigationUser } from './navigation';
import useMediaQuery from '@mui/material/useMediaQuery';
vi.mock('@mui/material/useMediaQuery', () => ({default: vi.fn(() => false)}));
const admin = {role: 'admin', session_is_local: true};
function RouteState({user = admin}: {user?: typeof admin}) {
  const location = useLocation(); const navigate = useNavigate(); const [section] = useSchedulingSection(user);
  return <><output aria-label="Location">{location.pathname}{location.search}</output><output aria-label="Section">{section}</output><button onClick={() => navigate(-1)}>Back</button><button onClick={() => navigate(1)}>Forward</button></>;
}
beforeEach(() => { localStorage.clear(); vi.mocked(useMediaQuery).mockReturnValue(false); });
it('shares permission filtering for desktop, mobile and direct section links', () => {
  expect(allowedSchedulingSections({role: 'user', session_is_local: false}).map(section => section.id)).toEqual(['schedules','calendar','history','archived','recovery']);
  expect(visibleNavigation({role: 'user'}).some(item => item.path === '/admin')).toBe(false);
  expect(allowedSchedulingSections({role: 'viewer', session_is_local: true})).toEqual([]);
});
it.each(['unknown','methods','notifications'])('redirects an inaccessible or unknown section %s', async section => {
  render(<MemoryRouter initialEntries={['/scheduling?section='+section]}><RouteState user={{role: 'user', session_is_local: false}} /></MemoryRouter>);
  await waitFor(() => expect(screen.getByLabelText('Location').textContent).toBe('/scheduling'));
});
function ModuleState({path, user}: {path: string; user: NavigationUser}) {
  const location = useLocation(); const [section] = useModuleSection(path, user);
  return <><output aria-label="Location">{location.pathname}{location.search}</output><output aria-label="Section">{section}</output></>;
}
it.each([
  ['/database?section=operations', {role: 'admin', session_is_local: false}], ['/database?section=packages', {role: 'admin', session_is_local: false}],
  ['/database?section=settings', {role: 'admin', session_is_local: false}], ['/admin?section=storage', {role: 'admin', session_is_local: false}],
  ['/database?section=restore', {role: 'user', session_is_local: false}], ['/logfile?section=robotcontrol', {role: 'user', session_is_local: false}],
  ['/camera?section=setup', {role: 'user', session_is_local: true}],
])('sends a remote direct link %s to the first section', async (entry, user) => {
  render(<MemoryRouter initialEntries={[entry]}><ModuleState path={entry.split('?')[0]} user={user} /></MemoryRouter>);
  await waitFor(() => expect(screen.getByLabelText('Location').textContent).toBe(entry.split('?')[0]));
  expect(screen.getByLabelText('Section').textContent).toBe('0');
});
it.each([['/database?section=restore', '2'], ['/logfile?section=robotcontrol', '2']])('keeps a local user on %s', (entry, index) => {
  render(<MemoryRouter initialEntries={[entry]}><ModuleState path={entry.split('?')[0]} user={{role: 'user', session_is_local: true}} /></MemoryRouter>);
  expect(screen.getByLabelText('Location').textContent).toBe(entry);
  expect(screen.getByLabelText('Section').textContent).toBe(index);
});
it('counts a session as local only when the server said so', () => {
  expect(isLocalUser({role: 'admin'})).toBe(false);
  expect(isLocalUser(null)).toBe(false);
  expect(isLocalUser({role: 'admin', session_is_local: false})).toBe(false);
  expect(isLocalUser({role: 'admin', session_is_local: true})).toBe(true);
});
it('defaults by width and remembers an explicit sidebar preference', () => {
  function Preference() { const layout = useSidebarLayout(); return <button onClick={layout.toggle}>{layout.expanded ? 'Expanded' : 'Collapsed'}</button>; }
  const first = render(<Preference />); fireEvent.click(screen.getByRole('button', {name: 'Collapsed'}));
  expect(localStorage.getItem('robotcontrol.sidebar.expanded')).toBe('true'); first.unmount();
  render(<Preference />); expect(screen.getByRole('button', {name: 'Expanded'})).toBeTruthy();
});

it('preserves navigation shortcuts and leaves open dialogs in control', () => {
  function Shortcuts() { useKeyboardNavigation(admin); return <RouteState />; }
  render(<MemoryRouter><Shortcuts /></MemoryRouter>);
  fireEvent.keyDown(document, {key: '7', altKey: true});
  expect(screen.getByLabelText('Location').textContent).toBe('/scheduling');
  const modal = document.createElement('div'); modal.className = 'MuiModal-root'; document.body.appendChild(modal);
  fireEvent.keyDown(document, {key: '1', altKey: true});
  expect(screen.getByLabelText('Location').textContent).toBe('/scheduling'); modal.remove();
  fireEvent.keyDown(document, {key: '1', altKey: true}); expect(screen.getByLabelText('Location').textContent).toBe('/');
});

it('keeps Database backups admin-or-local, packages local-only and Camera setup admin-only', () => {
  expect(allowedSections('/database', {role:'admin', session_is_local:false}).map(s=>s.id)).toEqual(['tables','procedures','tools','restore']);
  expect(allowedSections('/database', {role:'viewer', session_is_local:false}).map(s=>s.id)).toEqual(['tables','procedures','tools']);
  expect(allowedSections('/database', {role:'admin', session_is_local:true}).map(s=>s.id)).toEqual(['tables','procedures','tools','restore','packages']);
  expect(allowedSections('/logfile', {role:'user', session_is_local:false}).map(s=>s.id)).toEqual(['python','hamilton']);
  expect(allowedSections('/camera', {role:'user', session_is_local:true}).map(s=>s.id)).toEqual(['live','archive']);
});
