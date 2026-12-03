import { useEffect, useState } from 'react';
import { Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, Stack, TextField, Typography } from '@mui/material';
import { AdminSignIn, ChangePassword, FindOutWhy, NewPassword, RemoveConnection, noAuthority } from './SqlAdministratorTasks';
import { api } from '../services/api';
import { toolsBase, requestMessage, saveBlob } from './ReportInputs';
export type Source = { id: string; name: string; server: string; database: string; username: string; driver: string; trust_certificate: boolean; password?: string; revision?: string; access?: 'read' | 'operation' };
const trustPreferences = (): Record<string, boolean> => { try { const value = JSON.parse(localStorage.getItem('database-certificate-trust') || '{}'); return value && typeof value === 'object' && !Array.isArray(value) ? value : {}; } catch { return {}; } };
const rememberTrust = (source: Source) => { try { localStorage.setItem('database-certificate-trust', JSON.stringify({ ...trustPreferences(), [source.server]: source.trust_certificate })); } catch { /* Saving a connection does not require browser storage. */ } };
const blank = (): Source => ({ id: 'db-' + crypto.randomUUID().slice(0, 12), name: '', server: '', database: '', username: '', password: '', driver: 'ODBC Driver 17 for SQL Server', trust_certificate: false, access: 'read' });

/** The connections dialog; `edit` opens it with that connection in the form. */
export default function ReportConnections({ open, onClose, edit }: { open: boolean; onClose: () => void; edit?: string }) {
  const [sources, setSources] = useState<Source[]>([]), [source, setSource] = useState<Source>(blank);
  const [error, setError] = useState(''), [notice, setNotice] = useState(''), [busy, setBusy] = useState(false);
  const [mode, setMode] = useState('existing'), [review, setReview] = useState<any>();
  const [authority, setAuthority] = useState(noAuthority);
  // The connection SQL Server refused to sign in, and the administrator task open on a connection.
  const [refused, setRefused] = useState<Source>(), [why, setWhy] = useState<Source>();
  const [passwordFor, setPasswordFor] = useState<Source>(), [removing, setRemoving] = useState<Source>();
  const [created, setCreated] = useState<{ account: string; password: string }>();
  const load = () => api.get(`${toolsBase}/sources`).then(r => { setSources(r.data); return r.data as Source[]; });
  const pick = ({ id, name, server, database, username, driver, trust_certificate, access }: Source) => {
    setSource({ id, name, server, database, username, driver, trust_certificate, access: access || 'read' }); setMode('existing');
  };
  useEffect(() => { if (open) { setError(''); void load().then(list => { const item = list.find(s => s.id === edit); if (item) pick(item); }).catch(e => setError(requestMessage(e))); } else { setAuthority(noAuthority()); setReview(undefined); setRefused(undefined); setSource(s => ({ ...s, password: undefined })); } }, [open]);
  const reset = () => { setSource(blank()); setReview(undefined); setMode('existing'); setAuthority(noAuthority()); };
  const work = async (action: () => Promise<void>) => { setBusy(true); setError(''); setNotice(''); setRefused(undefined); try { await action(); } catch (e) { setError(requestMessage(e)); } finally { setBusy(false); } };
  const save = () => work(async () => {
    if (mode === 'create') {
      const r = await api.post(`${toolsBase}/sources/access/review`, { ...source, password: undefined, access: 'read' }); setReview(r.data);
    } else {
      try {
        const r = await api.post(`${toolsBase}/sources`, source, { timeout: 120000 }); setNotice(r.data.message); rememberTrust(source); await load(); reset();
      } catch (e: any) {
        // Only a refused sign-in has a cause an administrator lookup can name.
        if (e?.response?.data?.cause === 'sign_in_refused') setRefused({ ...source, password: undefined });
        throw e;
      }
    }
  });
  const editing = sources.some(s => s.id === source.id);
  return <Dialog open={open} onClose={() => !busy && onClose()} fullWidth maxWidth="lg">
    <DialogTitle>Database connections</DialogTitle><DialogContent>
      {error && <Alert severity="error" sx={{ mb: 2, fontSize: 15 }}
        action={refused && <Button color="inherit" variant="outlined" size="small" sx={{ whiteSpace: "nowrap" }} onClick={() => setWhy(refused)}>Find out why</Button>}>{error}</Alert>}{notice && <Alert severity="success" sx={{ mb: 2 }}>{notice}</Alert>}
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'minmax(220px, 1fr) minmax(0, 2fr)' }, gap: 3, pt: 1 }}>
        <Stack spacing={1}><Typography variant="subtitle1">Saved connections</Typography>
          {/* One line per connection: what it is, then Edit and Remove beside it. */}
          {sources.map(item => <Stack key={item.id} direction="row" alignItems="center" gap={1} sx={{ pl: 1.5, pr: 0.5, py: 0.5, border: 1, borderColor: 'divider', borderRadius: 1 }}>
            <Box sx={{ flex: 1, minWidth: 0 }}><Typography sx={{ overflowWrap: 'anywhere' }}>{item.name}</Typography><Typography variant="caption">{item.database} · {item.access === 'operation' ? 'Operations' : 'Read-only'}</Typography></Box>
            <Button disabled={busy || !!review} onClick={() => pick(item)}>Edit</Button>
            <Button disabled={busy || !!review} color="error" onClick={() => setRemoving(item)}>Remove</Button>
          </Stack>)}
          <Button disabled={busy} sx={{ alignSelf: 'flex-start' }} onClick={reset}>New connection</Button>
        </Stack>
        {review ? <Stack spacing={2}>
          <Typography variant="h6">Create read-only account</Typography>
          <Typography sx={{ overflowWrap: 'anywhere' }}>Server: {review.server}<br />Database: {review.database}</Typography>
          <Typography>New read-only login: {review.account}</Typography>
          <Typography>Can read tables and view definitions. Cannot change data or run stored procedures.</Typography>
          <Box component="details"><Typography component="summary">Technical details</Typography><Typography variant="body2">{review.grants.join(' · ')}</Typography></Box>
          <Typography variant="body2">Choose an account allowed to create SQL logins. Its credentials are not saved.</Typography>
          <AdminSignIn value={authority} onChange={setAuthority} disabled={busy} />
          <Button onClick={() => saveBlob(new Blob([review.sql], { type: 'text/plain' }), 'create-read-only.sql')}>Download SQL for your administrator</Button>
        </Stack> : <Stack spacing={2}>
          <TextField select size="small" label="Account setup" value={mode} disabled={busy || editing} onChange={e => { setMode(e.target.value); if (e.target.value === 'create') setSource(s => ({ ...s, access: 'read' })); }}>
            <MenuItem value="existing">Use existing account</MenuItem><MenuItem value="create">Create read-only account</MenuItem></TextField>
          {mode === 'existing' && <TextField select size="small" label="Access" value={source.access || 'read'} disabled={busy || editing} onChange={e => setSource(s => ({ ...s, access: e.target.value as Source['access'] }))}>
            <MenuItem value="read">Read-only: viewers and reports</MenuItem><MenuItem value="operation">Operations: database changes</MenuItem></TextField>}
          {(['name', 'server', 'database', 'username', ...(mode === 'existing' ? ['password'] : [])] as ('name'|'server'|'database'|'username'|'password')[]).map(key => <TextField key={key} size="small" disabled={busy}
            label={{ name: 'Name', server: 'Server', database: 'Database', username: mode === 'create' ? 'New account name' : 'Account', password: 'Password' }[key]}
            type={key === 'password' ? 'password' : 'text'} value={source[key] || ''} autoComplete={key === 'password' ? 'new-password' : 'off'}
            helperText={key === 'username' && mode === 'create' ? 'A new SQL login, e.g. RobotControl_ReadOnly. Do not enter an existing administrator login.' : key === 'password' && editing ? 'Leave blank to keep the saved password.' : undefined}
            onChange={e => setSource(s => ({ ...s, [key]: key === 'password' && !e.target.value ? undefined : e.target.value, ...(key === 'server' && !editing ? { trust_certificate: trustPreferences()[e.target.value] ?? false } : {}) }))} />)}
          {editing && source.access === 'read' && <Button disabled={busy} sx={{ alignSelf: 'flex-start' }} onClick={() => setPasswordFor(sources.find(s => s.id === source.id))}>Change password</Button>}
          <Box component="details"><Typography component="summary">Details</Typography><Stack spacing={2} sx={{ mt: 2 }}>
            <TextField size="small" label="Connection ID" value={source.id} disabled={busy || editing} onChange={e => setSource(s => ({ ...s, id: e.target.value }))} />
            <TextField size="small" label="ODBC driver" value={source.driver} disabled={busy} onChange={e => setSource(s => ({ ...s, driver: e.target.value }))} />
          </Stack></Box>
          <Box><FormControlLabel label="Trust server certificate" control={<Checkbox disabled={busy} checked={source.trust_certificate} onChange={(_, v) => setSource(s => ({ ...s, trust_certificate: v }))} />} />
            <Typography variant="caption" color="text.secondary" component="p" sx={{ m: 0 }}>Skips certificate verification; remembered for this server.</Typography></Box>
          <Button disabled={busy} variant="contained" sx={{ alignSelf: 'flex-start' }} onClick={save}>{busy ? 'Checking…' : mode === 'create' ? 'Review access' : 'Check and save'}</Button>
        </Stack>}
      </Box>
    </DialogContent><DialogActions sx={{ flexWrap: 'wrap', gap: 1 }}>
      {review && <><Button disabled={busy} onClick={() => { setReview(undefined); setAuthority(noAuthority()); }}>Back</Button>
        <Button variant="contained" disabled={busy} onClick={() => work(async () => {
          try { const r = await api.post(`${toolsBase}/sources/access/create`, { token: review.token, ...authority }, { timeout: 120000 }); setNotice(r.data.message); setCreated({ account: review.account, password: r.data.password }); rememberTrust(source); await load(); reset(); }
          finally { setAuthority(noAuthority()); setReview(undefined); }
        })}>Create account</Button></>}
      <Button disabled={busy} onClick={onClose}>Close</Button></DialogActions>
    <Dialog open={!!created} fullWidth maxWidth="sm">
      <DialogTitle sx={{ overflowWrap: 'anywhere' }}>Password for {created?.account}</DialogTitle>
      <DialogContent>{created && <NewPassword password={created.password} />}</DialogContent>
      <DialogActions><Button variant="contained" onClick={() => setCreated(undefined)}>Done</Button></DialogActions>
    </Dialog>
    {why && <FindOutWhy source={why} onClose={() => setWhy(undefined)} />}
    {passwordFor && <ChangePassword source={passwordFor} onClose={() => void load().catch(e => setError(requestMessage(e))).finally(() => setPasswordFor(undefined))} />}
    {removing && <RemoveConnection source={removing} onClose={() => setRemoving(undefined)}
      onRemoved={message => { setRemoving(undefined); void work(async () => { setNotice(message); if (source.id === removing.id) reset(); await load(); }); }} />}
  </Dialog>;
}

// A source alias is the package author's name for a connection; show it only when it tells two fields apart.
export const readingLabel = (aliases: string[], alias: string) => aliases.length > 1 ? `Reading connection · ${alias}` : 'Reading connection';
const option = (s: Source) => <MenuItem key={s.id} value={s.id}>{s.name} · {s.database}</MenuItem>;

export function SourceMappings({ aliases, sources, mappings, onChange, disabled = false }: {
  aliases: string[]; sources: Source[]; mappings: Record<string, string>; onChange: (mapping: Record<string, string>) => void; disabled?: boolean;
}) {
  return <Stack spacing={2}>{aliases.map(alias => <TextField select key={alias} size="small" label={readingLabel(aliases, alias)} value={mappings[alias] || ''}
    helperText="Read-only accounts only." disabled={disabled} onChange={e => onChange({ ...mappings, [alias]: e.target.value })}>
    {sources.filter(s => !s.access || s.access === 'read').map(option)}
  </TextField>)}</Stack>;
}

export type PackageBinding = { id: string; name: string; aliases: string[]; mappings: Record<string, string>; has_operation?: boolean; operation_source?: string | null };

/** Assigns an installed package's connections. The opener owns the edited binding; this dialog owns saving it. */
export function AssignConnections({ binding, sources, onChange, onClose, onSaved, onManage }: {
  binding?: PackageBinding; sources: Source[]; onChange: (binding: PackageBinding) => void;
  onClose: () => void; onSaved: () => void; onManage: () => void;
}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const close = () => { if (!busy) { setError(''); onClose(); } };
  const save = async () => {
    if (!binding) return; setBusy(true); setError('');
    try {
      await api.put(`${toolsBase}/packages/${binding.id}/sources`, { mappings: Object.fromEntries(binding.aliases.map(x => [x, binding.mappings[x]])), operation_source: binding.operation_source || null });
      onSaved();
    } catch (e) { setError(requestMessage(e)); } finally { setBusy(false); }
  };
  return <Dialog open={!!binding} onClose={close} fullWidth maxWidth="sm">
    <DialogTitle sx={{ overflowWrap: 'anywhere' }}>Assign connections — {binding?.name}</DialogTitle>
    <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
      {error && <Alert severity="error">{error}</Alert>}
      {binding && <SourceMappings aliases={binding.aliases} sources={sources} mappings={binding.mappings} disabled={busy} onChange={mappings => onChange({ ...binding, mappings })} />}
      {binding?.has_operation && <TextField select size="small" label="Writing connection" value={binding.operation_source || ''} disabled={busy}
        onChange={e => onChange({ ...binding, operation_source: e.target.value })}>
        <MenuItem value="">Not configured</MenuItem>{sources.filter(s => s.access === 'operation').map(option)}
      </TextField>}
      {binding && !binding.aliases.length && !binding.has_operation && <Typography>This package needs no database connection.</Typography>}
      <Button disabled={busy} sx={{ alignSelf: 'flex-start' }} onClick={onManage}>Manage connections</Button>
    </Stack></DialogContent>
    <DialogActions><Button disabled={busy} onClick={close}>Cancel</Button><Button variant="contained" disabled={busy} onClick={() => void save()}>Save connections</Button></DialogActions>
  </Dialog>;
}
