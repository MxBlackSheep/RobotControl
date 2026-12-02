import { useState, type ReactNode } from 'react';
import { Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, Stack, TextField, Typography } from '@mui/material';
import { api } from '../services/api';
import { fontMono } from '../theme';
import { toolsBase, requestMessage } from './ReportInputs';
import type { Source } from './ReportConnections';

/** A SQL administrator sign-in, typed for one task and cleared after it; RobotControl never saves it. */
export type Authority = { username: string; password: string; windows_auth: boolean };
export const noAuthority = (): Authority => ({ username: '', password: '', windows_auth: false });

export function AdminSignIn({ value, onChange, disabled }: { value: Authority; onChange: (value: Authority) => void; disabled: boolean }) {
  return <Stack spacing={2}>
    <FormControlLabel label="Use RobotControl's Windows account" control={<Checkbox checked={value.windows_auth} disabled={disabled} onChange={(_, v) => onChange({ ...value, windows_auth: v })} />} />
    {!value.windows_auth && <>
      <TextField size="small" label="SQL administrator" autoComplete="off" value={value.username} disabled={disabled} onChange={e => onChange({ ...value, username: e.target.value })} />
      <TextField size="small" label="Administrator password" type="password" autoComplete="new-password" value={value.password} disabled={disabled} onChange={e => onChange({ ...value, password: e.target.value })} />
    </>}
  </Stack>;
}

/** One administrator task on one connection: sign in, run it once, show what came back. Mounted only while open. */
function AdminTask({ title, intro, action, working, run, onClose }: {
  title: string; intro: ReactNode; action: string; working: string;
  run: (authority: Authority) => Promise<ReactNode>; onClose: () => void;
}) {
  const [authority, setAuthority] = useState(noAuthority), [busy, setBusy] = useState(false);
  const [error, setError] = useState(''), [result, setResult] = useState<ReactNode>(null);
  const close = () => { if (!busy) onClose(); };
  const go = async () => {
    setBusy(true); setError('');
    try { setResult(await run(authority)); } catch (e) { setError(requestMessage(e)); }
    finally { setAuthority(noAuthority()); setBusy(false); }
  };
  // A result closes with Done only: a new password is shown once, and a stray click must not lose it.
  return <Dialog open onClose={() => { if (!result) close(); }} fullWidth maxWidth="sm">
    <DialogTitle sx={{ overflowWrap: 'anywhere' }}>{title}</DialogTitle>
    <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
      {result ?? <>
        <Typography>{intro}</Typography>
        {error && <Alert severity="error">{error}</Alert>}
        <AdminSignIn value={authority} onChange={setAuthority} disabled={busy} />
      </>}
    </Stack></DialogContent>
    <DialogActions>
      {result ? <Button variant="contained" onClick={close}>Done</Button> : <>
        <Button disabled={busy} onClick={close}>Cancel</Button>
        <Button variant="contained" disabled={busy} onClick={() => void go()}>{busy ? working : action}</Button>
      </>}
    </DialogActions>
  </Dialog>;
}

/** A new account password, shown this once with Copy. */
export function NewPassword({ password }: { password: string }) {
  const [copied, setCopied] = useState(false);
  return <Stack spacing={2}>
    <Stack direction="row" spacing={1} alignItems="center">
      <Box sx={{ flex: 1, minWidth: 0, p: 1.25, border: 1, borderColor: 'divider', borderRadius: 1, fontFamily: fontMono, fontSize: 14, overflowWrap: 'anywhere' }}>{password}</Box>
      <Button variant="outlined" onClick={() => void navigator.clipboard?.writeText(password).then(() => setCopied(true), () => undefined)}>{copied ? 'Copied' : 'Copy'}</Button>
    </Stack>
    <Typography variant="body2" color="text.secondary">Shown only now.</Typography>
  </Stack>;
}

/** Looks the account up as an administrator, read only, to name why SQL Server refused it. */
export function FindOutWhy({ source, onClose }: { source: Source; onClose: () => void }) {
  return <AdminTask onClose={onClose} title="Find out why the sign-in failed" action="Find out why" working="Checking…"
    intro={<>Sign in as a SQL administrator to look up <b>{source.username}</b>. This only reads; the sign-in is not saved.</>}
    run={async authority => {
      // The administrator stays nested: its `username` must not replace the account being looked up.
      const { server, database, username, driver, trust_certificate } = source;
      const r = await api.post(`${toolsBase}/sources/access/diagnose`, { server, database, username, driver, trust_certificate, authority }, { timeout: 120000 });
      return <Alert severity={r.data.found ? 'warning' : 'info'} sx={{ fontSize: 15 }}>{r.data.message}</Alert>;
    }} />;
}

/** Sets a new random password on SQL Server, checks the account still only reads, saves it, shows it once. */
export function ChangePassword({ source, onClose }: { source: Source; onClose: () => void }) {
  return <AdminTask onClose={onClose} title={`Change password · ${source.username}`} action="Change password" working="Changing…"
    intro="RobotControl sets a new random password on SQL Server, checks that the account can still only read, and saves it. You see it once."
    run={async authority => {
      // The revision makes the server refuse if the saved connection is no longer the one named here.
      const r = await api.post(`${toolsBase}/sources/${source.id}/password`, { ...authority, revision: source.revision }, { timeout: 120000 });
      return <Stack spacing={2}>
        <Alert severity={r.data.saved ? 'success' : 'warning'}>{r.data.message}</Alert>
        <NewPassword password={r.data.password} />
      </Stack>;
    }} />;
}

/** Removes the connection; on request also deletes the account from SQL Server, so it stops working everywhere. */
export function RemoveConnection({ source, onClose, onRemoved }: { source: Source; onClose: () => void; onRemoved: (message: string) => void }) {
  const [drop, setDrop] = useState(false), [authority, setAuthority] = useState(noAuthority);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const close = () => { if (!busy) onClose(); };
  const remove = async () => {
    setBusy(true); setError('');
    try {
      const r = await api.delete(`${toolsBase}/sources/${source.id}`, { data: drop ? { drop_login: true, ...authority, revision: source.revision } : undefined, timeout: 120000 });
      onRemoved(r.data?.message ?? '');
    } catch (e) { setError(requestMessage(e)); setAuthority(noAuthority()); setBusy(false); }
  };
  return <Dialog open onClose={close} fullWidth maxWidth="sm">
    <DialogTitle sx={{ overflowWrap: 'anywhere' }}>Remove {source.name}?</DialogTitle>
    <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
      {error && <Alert severity="error">{error}</Alert>}
      <Typography>RobotControl forgets this connection and its saved password.</Typography>
      {/* Only a read-only account: RobotControl never deletes a login that can change data. */}
      {source.access !== 'operation' && <FormControlLabel control={<Checkbox checked={drop} disabled={busy} onChange={(_, v) => setDrop(v)} />}
        label={<>Also delete the account <b>{source.username}</b> from SQL Server</>} />}
      {drop && <>
        <Typography variant="body2" color="text.secondary">It then stops working in every program. Needs a SQL administrator; the sign-in is not saved.</Typography>
        <AdminSignIn value={authority} onChange={setAuthority} disabled={busy} />
      </>}
    </Stack></DialogContent>
    <DialogActions>
      <Button disabled={busy} onClick={close}>Cancel</Button>
      <Button variant="contained" color="error" disabled={busy} onClick={() => void remove()}>{busy ? 'Removing…' : drop ? 'Remove and delete account' : 'Remove'}</Button>
    </DialogActions>
  </Dialog>;
}
