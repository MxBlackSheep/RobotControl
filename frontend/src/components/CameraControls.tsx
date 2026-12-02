import StatusChip from './StatusChip';
import { type StatusTone } from '../theme';
import { PageGrid, Panel } from './PageLayout';
import { useEffect, useRef, useState } from 'react';
import { isAxiosError } from 'axios';
import { Alert, Box, Button, MenuItem, TextField, Typography } from '@mui/material';
import FiberManualRecord from '@mui/icons-material/FiberManualRecord';
import Stop from '@mui/icons-material/Stop';
import { api } from '@/services/api';
import { useAuth } from '@/context/AuthContext';
import { useSerialPolling } from '@/hooks/useSerialPolling';

interface Health {
  device_identity: string | null;
  generation: string | null;
  capture_state: string;
  no_picture_reason?: string | null;
  recording_state: string;
  recording_requested: boolean;
  last_frame_age_seconds: number | null;
  error: string | null;
  operation: { id: string; revision?: number; state: string; action: string; error: string | null } | null;
}
interface CameraStatus {
  cameras: { id: number; name: string; device_identity: string | null }[];
  health: Health;
}
export const cameraStateLabels: Record<string, string> = {
  no_frames: 'No frames', no_picture: 'Not giving a picture', connected: 'Connected', disconnected: 'Disconnected', connecting: 'Connecting',
  reconnecting: 'Reconnecting', error: 'Error', recording: 'Recording', starting: 'Starting', stopped: 'Stopped',
};

// On the picture a chip has no panel title above it, so it reads as a phrase; under a titled
// panel it gives only the state, so no label repeats its own value ("Recording: Recording").
const cameraPhrases: Record<string, string> = {
  connected: 'Camera connected', disconnected: 'Camera disconnected', connecting: 'Camera connecting',
  reconnecting: 'Camera reconnecting', no_frames: 'Camera sends no frames', error: 'Camera error',
  no_picture: 'Camera not giving a picture',
};
const noPictureReasons: Record<string, string> = { frozen: 'frozen', slow: 'too few frames' };
/** States that need a person (Reconnect, or a check of the cable or camera). */
export const cameraAttentionStates = ['disconnected', 'no_frames', 'no_picture'];
const recordingPhrases: Record<string, string> = { recording: 'Recording', stopped: 'Not recording', starting: 'Recording starting', error: 'Recording error' };
const recordingStates: Record<string, string> = { recording: 'On', stopped: 'Off', starting: 'Starting', error: 'Error' };

type Chip = { label: string; phrase: string; tone: StatusTone };
export type CameraControl = ReturnType<typeof useCameraControl>;

/**
 * The camera's status and its admin actions, polled while `active`. One instance per page, so the
 * picture's chips, the recording buttons and the setup panels read and change the same state.
 */
export function useCameraControl({ active, onSourceChange }: { active: boolean; onSourceChange: () => void }) {
  const [status, setStatus] = useState<CameraStatus>();
  const [selection, setSelection] = useState('');
  const edited = useRef(false);
  const generation = useRef<string | null>();
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [awaitingOperation, setAwaitingOperation] = useState<{id: string; revision?: number} | null>(null);
  // Reset on a change of signed-in user, not of access token: the shared client renews
  // the token mid-request, and that must not abort the request it is retrying.
  const signIn = useAuth().user?.user_id ?? null;
  const actionRequest = useRef<AbortController>();
  useEffect(() => {
    setSubmitting(false);
    setAwaitingOperation(null);
    return () => { actionRequest.current?.abort(); actionRequest.current = undefined; };
  }, [signIn]);
  const health = status?.health;
  const pending = submitting || Boolean(awaitingOperation) || health?.operation?.state === 'pending';
  const polling = useSerialPolling({
    enabled: active, identity: signIn, interval: pending ? 1000 : 5000,
    request: async signal => {
      try {
        return (await api.get('/api/camera/control-status', { signal })).data.data as CameraStatus;
      } catch (cause) {
        if (isAxiosError(cause) && cause.response) throw new Error(`Camera status unavailable (${cause.response.status})`);
        throw cause;
      }
    },
    onSuccess: value => {
      setStatus(value);
      if (!edited.current) setSelection(value.health.device_identity ?? '');
      if (generation.current !== undefined && generation.current !== value.health.generation) onSourceChange();
      generation.current = value.health.generation;
      // The first poll after POST may have started before the operation existed.
      const operation = value.health.operation;
      // Operations are in-memory. A restarted backend has no pending operation.
      if (awaitingOperation && !operation) setAwaitingOperation(null);
      if (awaitingOperation && operation && (operation.id === awaitingOperation.id ||
        (awaitingOperation.revision !== undefined && (operation.revision ?? 0) >= awaitingOperation.revision))) {
        setAwaitingOperation(null);
      }
    },
  });
  const act = async (path: string, method = 'POST', body?: object) => {
    if (actionRequest.current) return;
    const controller = new AbortController();
    actionRequest.current = controller;
    setSubmitting(true);
    setActionError(null);
    try {
      const response = await api.request({ url: `/api/camera/${path}`, method, data: body, signal: controller.signal });
      if (controller.signal.aborted) return;
      setAwaitingOperation(response.data.data.operation);
      await polling.refresh();
    } catch (cause) {
      if (controller.signal.aborted) return;
      // Check the status first: a proxy's HTML error page has no JSON detail.
      const detail = isAxiosError(cause) ? cause.response?.data?.detail : undefined;
      const status = isAxiosError(cause) ? cause.response?.status : undefined;
      setActionError(typeof detail === 'string' ? detail
        : status ? `Camera operation failed (${status})` : cause instanceof Error ? cause.message : 'Camera operation failed');
    } finally {
      if (actionRequest.current === controller) actionRequest.current = undefined;
      if (!controller.signal.aborted) setSubmitting(false);
    }
  };
  const saved = health?.device_identity ?? '';
  const reason = noPictureReasons[health?.no_picture_reason ?? ''];
  const capture = health?.capture_state ?? '';
  const camera: Chip = { label: cameraStateLabels[capture] ?? 'Checking', phrase: `${cameraPhrases[capture] ?? 'Checking camera'}${reason ? ` (${reason})` : ''}`,
    tone: capture === 'connected' ? 'completed' : capture === 'error' ? 'fault' : cameraAttentionStates.includes(capture) ? 'attention' : 'neutral' };
  const recording: Chip = { label: recordingStates[health?.recording_state ?? ''] ?? 'Checking', phrase: recordingPhrases[health?.recording_state ?? ''] ?? 'Checking recording',
    tone: health?.recording_state === 'recording' ? 'running' : health?.recording_state === 'error' ? 'fault' : 'neutral' };
  return {
    health, devices: status?.cameras ?? [], saved, selection, pending, act, camera, recording,
    changed: selection !== saved,
    select: (value: string) => { edited.current = true; setSelection(value); },
    error: actionError || health?.operation?.error || health?.error || polling.error || null,
  };
}

/** Start and Stop recording; admin only, on Camera setup. */
function RecordingButtons({ control }: { control: CameraControl }) {
  const { health, pending, saved, changed, act } = control;
  return <>
    <Button variant="outlined" startIcon={<FiberManualRecord sx={{ color: 'error.main' }} />} disabled={pending || !saved || changed || health?.recording_state === 'recording'}
      onClick={() => void act('recording/start')}>Start recording</Button>
    <Button variant="outlined" startIcon={<Stop />} disabled={pending || !health?.recording_requested} onClick={() => void act('recording/stop')}>Stop recording</Button>
  </>;
}

// Two equal columns when there is room; one column on a narrow phone rather than overflowing labels.
const buttonGrid = { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 1, '& .MuiButton-root': { px: 1, whiteSpace: 'nowrap' } } as const;
const bodySx = { display: 'flex', flexDirection: 'column', gap: 1.5 } as const;
/**
 * Start and Stop as two large, equal buttons that fill the Recording panel, which is as tall as the
 * Camera panel beside it: the main actions of the page, not two small links in an empty box.
 */
const recordingGrid = { ...buttonGrid, flex: '1 1 auto', gap: 1.5, gridAutoRows: 'minmax(96px, 1fr)',
  '& .MuiButton-root': { flexDirection: 'column', gap: 1, fontSize: 15, fontWeight: 600 },
  '& .MuiButton-startIcon': { m: 0 }, '& .MuiButton-startIcon > svg': { fontSize: 32 }, '& .Mui-disabled .MuiButton-startIcon > svg': { color: 'action.disabled' } } as const;

/** Camera setup (admin only): Recording beside Camera (choice and Reconnect), four columns each. */
export default function CameraControls({ control }: { control: CameraControl }) {
  const { devices, selection, saved, changed, pending, act, health } = control;
  const selectedExists = devices.some(device => device.device_identity === selection);
  const selectionLocked = Boolean(health?.recording_requested) && Boolean(saved);
  // Connect and Reconnect are one backend action; the button names what it will do now.
  // In these states the camera is open (connecting also covers a reopened picture not yet seen to
  // change), so the button reconnects it: the way out of no frames or no picture.
  const connected = ['connected', 'connecting', 'no_frames', 'no_picture'].includes(health?.capture_state ?? '');
  return <PageGrid>
    {control.error && <Alert severity="warning" sx={{ gridColumn: '1 / -1' }}>{control.error}</Alert>}
    <Panel span={6} title="Recording" headerExtra={<StatusChip tone={control.recording.tone} label={control.recording.label} />} bodySx={bodySx}>
      <Box sx={recordingGrid}><RecordingButtons control={control} /></Box>
    </Panel>
    <Panel span={6} title="Camera" headerExtra={<StatusChip tone={control.camera.tone} label={control.camera.label} />} bodySx={bodySx}>
      <TextField select fullWidth label="Selected camera" value={selection}
        disabled={pending || selectionLocked}
        onChange={event => control.select(event.target.value)}
        helperText={selectionLocked ? 'Stop recording before changing cameras.' : undefined}>
        <MenuItem value="">Select a camera</MenuItem>
        {selection && !selectedExists && <MenuItem value={selection}>Saved camera — unavailable</MenuItem>}
        {devices.filter(device => device.device_identity).map(device =>
          <MenuItem key={device.device_identity!} value={device.device_identity!}>
            {device.name} · Device {device.id + 1}
          </MenuItem>)}
      </TextField>
      <Box sx={buttonGrid}>
        <Button variant="outlined" disabled={pending} onClick={() => void act('devices/refresh')}>Refresh cameras</Button>
        <Button variant="outlined" disabled={pending || selectionLocked || !selection || !changed || !selectedExists}
          onClick={() => void act('selection', 'PATCH', { device_identity: selection })}>Save selection</Button>
      </Box>
      <Button variant={connected ? 'outlined' : 'contained'} disabled={pending || !saved || changed}
        onClick={() => void act(connected ? 'reconnect' : 'connect')}>{connected ? 'Reconnect camera' : 'Connect'}</Button>
      {connected && <Typography variant="caption" color="text.secondary">
        Reconnect briefly interrupts all viewers and may leave the current clip incomplete.
      </Typography>}
      {pending && <Typography role="status">Camera operation in progress…</Typography>}
    </Panel>
  </PageGrid>;
}
