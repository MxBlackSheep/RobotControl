import { useEffect, useState } from 'react';
import { Alert, Box, Button, Stack, TextField } from '@mui/material';
import { ListRow, Panel, PanelGroup } from './PageLayout';
import DatabaseSettings from './DatabaseSettings';
import StatusDialog from './StatusDialog';
import { SettingLine, SettingRow, settingColumns } from './SettingRow';
import NotificationContactsPanel from './scheduling/NotificationContactsPanel';
import NotificationEmailSettingsPanel from './scheduling/NotificationEmailSettingsPanel';
import NotificationLogPanel from './scheduling/NotificationLogPanel';
import useScheduling from '../hooks/useScheduling';
import { adminAPI, settingsAPI, unwrapData, type LabSetting, type PyHslLocation } from '../services/api';
import { requestErrorMessage } from '../services/requestError';

function PyHslPanel() {
  const [location, setLocation] = useState<PyHslLocation>();
  const [error, setError] = useState('');
  useEffect(() => {
    const request = new AbortController();
    settingsAPI.getPyHsl(request.signal).then(({ data }) => setLocation(data))
      .catch(cause => { if (!request.signal.aborted) setError(requestErrorMessage(cause, 'PyHSL location unavailable')); });
    return () => request.abort();
  }, []);
  const save = async (installFolder: string) => {
    setError('');
    try { setLocation((await settingsAPI.savePyHsl(installFolder)).data); }
    catch (cause) { setError(requestErrorMessage(cause, 'Failed to change the PyHSL install folder')); throw cause; }
  };
  return <Panel span={12} title="PyHSL" label="PyHSL folders" description="Where RobotControl finds PyHSL" inset={false}>
    {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
    <SettingRow label="Install folder" value={location?.install_folder} inputLabel="PyHSL install folder" onSave={save} />
    <SettingLine label="Data folder" value={location ? location.data_folder ?? 'Not found' : '…'}
      note={location && (location.error ?? `From ${location.current_file}`)} noteTone={location?.error ? 'error' : undefined} />
  </Panel>;
}

function LabPanel() {
  const [settings, setSettings] = useState<LabSetting[]>();
  const [error, setError] = useState('');
  useEffect(() => {
    const request = new AbortController();
    settingsAPI.getLab(request.signal).then(({ data }) => setSettings(data))
      .catch(cause => { if (!request.signal.aborted) setError(requestErrorMessage(cause, 'Lab settings unavailable')); });
    return () => request.abort();
  }, []);
  const save = (key: string, label: string) => async (value: string) => {
    setError('');
    try { setSettings((await settingsAPI.saveLab(key, value)).data); }
    catch (cause) { setError(requestErrorMessage(cause, `Failed to change ${label.toLowerCase()}`)); throw cause; }
  };
  return <Panel span={12} title="Folders and runs" label="Lab settings" description="Where files are kept and how scheduled runs start. Restart RobotControl while the robot is idle to apply." inset={false}>
    {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
    {(settings ?? []).map(setting => <SettingRow key={setting.key} label={setting.label} value={setting.value}
      note={setting.value === setting.default ? 'Default' : `Default: ${setting.default}`}
      inputLabel={setting.label} changeLabel={`Change ${setting.label}`} onSave={save(setting.key, setting.label)} />)}
  </Panel>;
}

/** The server's Access settings; the Worker key itself never comes back, only whether one is saved. */
interface AccessSettings { team_domain: string; application_audience: string; worker_address: string; has_worker_key: boolean }
type AccessChanges = Parameters<typeof adminAPI.saveAccessSettings>[0];

const accessFields = [
  { key: 'team_domain', label: 'Team domain', inputLabel: 'Cloudflare team domain' },
  { key: 'application_audience', label: 'Application audience', inputLabel: 'Cloudflare application audience' },
  { key: 'worker_address', label: 'Worker address', inputLabel: 'Access Worker address' },
] as const;

/** The Worker key is typed hidden and replaces the saved one; it is never shown. */
function WorkerKeyRow({ saved, onSave }: { saved?: boolean; onSave: (key: string) => Promise<void> }) {
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { await onSave(draft!.trim()); setDraft(null); } catch { /* The panel shows why; the draft stays. */ } finally { setBusy(false); }
  };
  if (draft === null) return <SettingLine label="Worker key" mono={false} value={saved === undefined ? '…' : saved ? 'Saved' : 'Not set'}
    action={<Button size="small" variant="outlined" disabled={saved === undefined} aria-label="Change Worker key" onClick={() => setDraft('')}>Change</Button>} />;
  return <ListRow columns={settingColumns} sx={{ height: 'auto', minHeight: 48, py: 0.5 }}>
    <Box component="span" sx={{ color: 'text.secondary' }}>Worker key</Box>
    <Box sx={{ gridColumn: { md: 'span 2' } }}>
      <TextField size="small" fullWidth type="password" autoComplete="new-password" value={draft} disabled={busy} autoFocus
        inputProps={{ 'aria-label': 'Access Worker key' }} onChange={event => setDraft(event.target.value)} />
    </Box>
    <Stack direction="row" gap={1}>
      <Button size="small" variant="contained" disabled={busy || !draft.trim()} onClick={() => void save()}>Save</Button>
      <Button size="small" disabled={busy} onClick={() => setDraft(null)}>Cancel</Button>
    </Stack>
  </ListRow>;
}

/** Replays the Worker's change feed after a Worker or D1 rebuild; the result stays on the row. */
function ResyncRow() {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ text: string; failed?: boolean }>();
  const resync = async () => {
    setBusy(true); setResult(undefined);
    try {
      const { synced_events, cursor, db_epoch } = (await adminAPI.resyncAccess()).data;
      setResult({ text: `Synced ${synced_events} ${synced_events === 1 ? 'change' : 'changes'} · cursor ${cursor} · epoch ${db_epoch}` });
    } catch (cause) {
      setResult({ text: requestErrorMessage(cause, 'Resync failed'), failed: true });
    } finally { setBusy(false); }
  };
  return <SettingLine label="Worker changes" mono={false}
    value={<Box component="span" role={result?.failed ? 'alert' : 'status'} title={result?.text} sx={{ color: result?.failed ? 'error.main' : result ? 'text.primary' : 'text.secondary' }}>
      {busy ? 'Syncing…' : result?.text ?? '—'}
    </Box>}
    action={<Button size="small" variant="outlined" disabled={busy} onClick={() => void resync()}>Resync from Worker</Button>} />;
}

export function AccessPanel() {
  const [settings, setSettings] = useState<AccessSettings>();
  const [error, setError] = useState('');
  useEffect(() => {
    const request = new AbortController();
    adminAPI.getAccessSettings().then(response => { if (!request.signal.aborted) setSettings(unwrapData<AccessSettings>(response)); })
      .catch(cause => { if (!request.signal.aborted) setError(requestErrorMessage(cause, 'Access settings unavailable')); });
    return () => request.abort();
  }, []);
  const save = async (changes: AccessChanges) => {
    setError('');
    try { setSettings(unwrapData<AccessSettings>(await adminAPI.saveAccessSettings(changes))); }
    catch (cause) { setError(requestErrorMessage(cause, 'Failed to change the Access settings')); throw cause; }
  };
  return <Panel span={12} title="Access from home" label="Access settings" description="Cloudflare sign-in and the Worker that handles access requests" inset={false}>
    {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
    {accessFields.map(field => <SettingRow key={field.key} label={field.label} value={settings?.[field.key]}
      display={settings && !settings[field.key] ? 'Not set' : undefined}
      inputLabel={field.inputLabel} changeLabel={`Change ${field.label}`} onSave={value => save({ [field.key]: value })} />)}
    <WorkerKeyRow saved={settings?.has_worker_key} onSave={key => save({ worker_key: key })} />
    <ResyncRow />
  </Panel>;
}

/**
 * Admin settings, the Settings section of the Admin page: groups of rows in task order (folders,
 * home access, database connections, notifications). The page scrolls as one under its header.
 */
export default function SettingsSection() {
  // useScheduling owns the notification contacts and email settings; this page only shows them.
  const { state, actions } = useScheduling();
  useEffect(() => { void actions.loadNotificationSettings(); }, [actions]);
  return <>
    <StatusDialog status={state.error ? { title: 'Server Error', message: state.error, severity: 'error' } : null} onClose={actions.clearError} />
    <PanelGroup title="Folders">
      <PyHslPanel />
      <LabPanel />
    </PanelGroup>
    <PanelGroup title="Access">
      <AccessPanel />
    </PanelGroup>
    <PanelGroup title="Database connections">
      <DatabaseSettings active />
    </PanelGroup>
    <PanelGroup title="Notifications">
      <NotificationContactsPanel span={6} contacts={state.contacts} onRefresh={includeInactive => actions.loadContacts(includeInactive)}
        onCreate={actions.createContact} onUpdate={actions.updateContact} onDelete={actions.deleteContact} />
      <NotificationLogPanel active span={6} />
      <NotificationEmailSettingsPanel span={12} settings={state.notificationSettings} loading={state.notificationSettingsLoading}
        onRefresh={actions.loadNotificationSettings} onSave={actions.updateNotificationSettings}
        onSendTest={actions.sendNotificationTestEmail} contacts={state.contacts} />
    </PanelGroup>
  </>;
}
