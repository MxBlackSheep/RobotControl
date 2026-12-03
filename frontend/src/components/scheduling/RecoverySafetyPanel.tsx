import { DetailTitle, ListRow, Panel } from '../PageLayout';
import { useState } from 'react';
import { Alert, Box, Button, Checkbox, FormControlLabel, ListItemButton, Stack, TextField, Typography } from '@mui/material';
import InspectionWorkspace from '../InspectionWorkspace';
import DetailClose, { closeOnEscape } from '../DetailClose';
import { ManualRecoveryState } from '../../types/scheduling';
import { api } from '../../services/api';
import { columnHeading, layout } from '../../theme';
import { dayTime } from '../../utils/displayTime';

interface Props {
  state: ManualRecoveryState | null;
  isLocal: boolean;
  onChanged: () => Promise<void>;
}

const columns = 'minmax(0, 1.4fr) minmax(0, 2fr) minmax(128px, 0.8fr) minmax(96px, 0.6fr)';
const key = (scheduleId: string | null | undefined, index: number) => scheduleId ?? `missing-${index}`;

/** The held runs as a 12-column list; choosing one opens its detail, where it is acknowledged. */
export default function RecoverySafetyPanel({ state, isLocal, onChanged }: Props) {
  const [note, setNote] = useState('');
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openKey, setOpenKey] = useState<string | null>(null);
  const healthy = state?.storage_healthy === true;
  const pending = state?.pending_recoveries ?? [];
  const openIndex = pending.findIndex((item, index) => key(item.schedule_id, index) === openKey);
  const item = openIndex >= 0 ? pending[openIndex] : undefined;
  const close = () => setOpenKey(null);

  const submit = async (scheduleId?: string | null) => {
    if (!isLocal || !healthy || busy) return;
    setBusy(true);
    setError(null);
    try {
      if (scheduleId === undefined) {
        if (!window.confirm('Resume queued jobs? Due jobs may start immediately.')) return;
        await api.post('/api/scheduling/dispatch/resume', { expected_revision: state?.safety_revision });
      } else {
        await api.post('/api/scheduling/recovery/resolve', {
          schedule_id: scheduleId, expected_revision: state?.safety_revision, robot_ready: ready, note: note.trim() || null,
        });
        setReady(false);
        setNote('');
      }
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Recovery action failed');
    } finally {
      try { await onChanged(); } finally { setBusy(false); }
    }
  };

  const band = { px: 2, py: 1.5, borderTop: 1, borderColor: 'surface.rowLine' };
  const resume = isLocal && state?.resume_required
    ? <Button size="small" variant="contained" disabled={busy || !healthy || state.active || Boolean(state.resume_block_reason)} onClick={() => void submit()}>Resume queued jobs</Button>
    : undefined;
  // What holds a run (scheduler_engine, pyhsl_runner): an operator marking it, or a PyHSL run without a
  // confirmed result. A quiet VENUS run log only sends an alert (run_log_monitor); the run is not held.
  const list = <Box sx={{ display: 'flex', flexDirection: 'column', minHeight: 0 }}><Panel title="Recovery" bounded inset={false} actions={resume}
    description="A run is held when an operator marks it or a PyHSL run ends without a confirmed result. A quiet run log only sends an alert.">
    <Alert severity={!healthy ? 'error' : state?.active || state?.resume_required ? 'warning' : 'info'} sx={{ m: 2 }}>
      {!healthy ? state?.storage_error || 'Scheduler safety state unavailable. Refresh status or review SQLite storage health.'
        : state?.active ? 'Automatic scheduling is paused. Acknowledge each recovery issue, then use Resume queued jobs.'
        : state?.resume_required ? 'Recovery is acknowledged. Queued jobs remain paused until you choose Resume queued jobs.'
        : 'No manual recovery is currently required.'}
    </Alert>
    {error && !item && <Alert severity="error" sx={{ mx: 2, mb: 2 }}>{error}</Alert>}
    {isLocal && state?.resume_required && <Stack direction="row" flexWrap="wrap" alignItems="center" gap={2} sx={band}>
      {state.resume_block_reason && <Typography variant="body2">{state.resume_block_reason}</Typography>}
      <Typography variant="body2" color="text.secondary">Due jobs may start immediately. The failed schedule remains inactive.</Typography>
    </Stack>}
    {pending.length > 0 && <Box sx={{ borderTop: 1, borderColor: 'surface.rowLine' }}>
      <ListRow aria-hidden columns={columns} sx={columnHeading}><span>Schedule</span><span>Reason</span><span>Held since</span><span>Triggered by</span></ListRow>
      {pending.map((row, index) => {
        const current = key(row.schedule_id, index) === openKey;
        return <ListItemButton key={key(row.schedule_id, index)} aria-label={`Open ${row.experiment_name || 'Unknown schedule'}`} aria-current={current ? 'true' : undefined}
          selected={current} onClick={() => setOpenKey(current ? null : key(row.schedule_id, index))}
          sx={{ display: 'grid', gridTemplateColumns: columns, columnGap: `${layout.gutter}px`, alignItems: 'center', minHeight: layout.row, px: 2, py: 0.5,
            borderBottom: 1, borderColor: 'surface.rowLine', '& > *': { minWidth: 0, overflowWrap: 'anywhere' } }}>
          <Typography variant="body2" sx={{ fontWeight: 600 }}>{row.experiment_name || 'Unknown schedule'}</Typography>
          <Typography variant="body2">{row.note || 'Held'}</Typography>
          <Typography variant="body2">{row.triggered_at ? dayTime(row.triggered_at) : 'Unknown time'}</Typography>
          <Typography variant="body2">{row.triggered_by || 'Unknown'}</Typography>
        </ListItemButton>;
      })}
    </Box>}
    {!isLocal && <Typography variant="body2" sx={band}>Recovery and Resume controls are available only on the local robot control workstation.</Typography>}
  </Panel></Box>;

  // The acknowledgement is the detail's form: note and confirmation in the body, Acknowledge in the footer.
  const acknowledge = isLocal && item ? <Button variant="contained" size="small" sx={{ ml: 'auto' }}
    disabled={busy || !healthy || !ready || (item.schedule_missing && !note.trim())} onClick={() => void submit(item.schedule_id)}>Acknowledge recovery</Button> : undefined;
  return <InspectionWorkspace label="Recovery workspace" selectorLabel="Held runs" variant="table" detailOpen={Boolean(item)} onBack={close} selector={list}>
    {item && <Box onKeyDown={closeOnEscape(close)} sx={{ minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <Panel title="Held run" tone="attention" bounded footer={acknowledge} bodySx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
        <Stack direction="row" gap={1} alignItems="flex-start">
          <Box sx={{ flex: 1, minWidth: 0 }}><DetailTitle>{item.experiment_name || 'Unknown schedule'}</DetailTitle></Box>
          <DetailClose onClose={close} />
        </Stack>
        {item.schedule_id && (!item.experiment_name || pending.filter(other => other.experiment_name === item.experiment_name).length > 1)
          && <Typography variant="caption" color="text.secondary">Schedule {item.schedule_id.slice(0, 8)}</Typography>}
        <Typography variant="body2">{item.note || 'Held'}</Typography>
        <Typography variant="body2" color="text.secondary">{item.triggered_at ? dayTime(item.triggered_at) : 'Unknown time'} · {item.triggered_by || 'Unknown'}</Typography>
        {item.archived && <Typography variant="body2" color="text.secondary">This schedule is archived.</Typography>}
        {item.schedule_missing && <Alert severity="warning">The original schedule is missing. You can still acknowledge recovery here; a note is required.</Alert>}
        {error && <Alert severity="error">{error}</Alert>}
        {isLocal && state?.active && <>
          <TextField label="Recovery note" size="small" multiline value={note} onChange={event => setNote(event.target.value)} disabled={busy}
            helperText="Required when the original schedule is missing. Acknowledgement does not resume jobs." />
          <FormControlLabel control={<Checkbox checked={ready} onChange={event => setReady(event.target.checked)} disabled={busy} />}
            label="I have checked the robot, completed manual recovery, and closed HxRun." />
        </>}
      </Panel>
    </Box>}
  </InspectionWorkspace>;
}
