import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { Box, Button, Link as MuiLink, Typography } from '@mui/material';
import { Link } from 'react-router-dom';
import StatusChip from '../StatusChip';
import { EmptyRow, headerLink, ListRow, Panel, ReadProblem, StatusDot, type Span } from '../PageLayout';
import { cameraAttentionStates, cameraStateLabels } from '../CameraControls';
import { api, experimentsAPI } from '../../services/api';
import { pageScrolls } from '../appShell';
import { schedulingService } from '../../services/schedulingApi';
import { useSerialPolling } from '../../hooks/useSerialPolling';
import { robotAttention, type RobotStatus } from '../../hooks/useRobotStatus';
import { pyhslState, type PyHslStatus } from '../../hooks/usePyHslStatus';
import { attentionAction } from '../RobotAttentionBanner';
import { RUNNER_LABELS, type ScheduledExperiment, type ScheduleRunner } from '../../types/scheduling';
import { fontMono, layout, type StatusTone } from '../../theme';
import { clockTime, dayTime } from '../../utils/displayTime';
import { repeatLabel } from '../scheduling/ScheduleCollection';
import { executionTone } from '../scheduling/executionStatus';
import { labwareApi, type TipTrackingSnapshot } from '../../services/labwareApi';
import { useAuth } from '../../context/AuthContext';
import type { DatabaseConnection, DatabaseConnections } from '../../hooks/useMonitoring';
import { isLocalUser } from '../navigation';

const PANEL_REFRESH_MS = 60000;
/** Rows shown in the Overview lists while the page scrolls (phone, narrow or short window). */
const LIST_ROWS = 7;
/** The server's cap on recent runs. */
const MAX_RUN_ROWS = 50;
const mono = { fontFamily: fontMono, fontSize: 12, color: 'text.secondary' } as const;

/**
 * The list panels sit side by side, so their rows follow the panel's width (the Panel is the
 * `panel` size container), not the window's. Thresholds keep the name column at least ~140px
 * wide. Up next's time column stays 128px everywhere: the longest dayTime ("13 Jan 2027 09:00")
 * needs ~122px.
 */
const upNextDuration = '@container panel (min-width: 380px)';
const upNextFull = '@container panel (min-width: 500px)';
const runsStarter = '@container panel (min-width: 560px)';
const runsStarted = '@container panel (min-width: 720px)';
const runsFull = '@container panel (min-width: 800px)';
const shownFrom = (query: string) => ({ display: 'none', [query]: { display: 'block' } });

/** Phones: shown only while the scheduler is holding runs for an operator. */
export function NeedsAttention({ status }: { status: RobotStatus | null }) {
  const attention = robotAttention(status);
  // Recovery is refused remotely (the tunnel), so a remote session gets the evidence instead.
  const local = isLocalUser(useAuth().user);
  if (!attention || !status?.recovery) return null;
  const recovery = status.recovery;
  const first = recovery.pending_recoveries?.[0];
  const note = attention.kind === 'recovery' ? first?.note || recovery.note : null;
  const [chip, heading, body] = attention.kind === 'storage'
    ? ['Storage unavailable', 'Scheduler storage', `No runs are dispatched until scheduler storage is healthy again.${recovery.storage_error ? ` ${recovery.storage_error}` : ''}`]
    : attention.kind === 'recovery'
      ? ['Held', first?.experiment_name || recovery.experiment_name || 'A scheduled run',
          `${first?.triggered_at ? `Stopped at ${clockTime(new Date(first.triggered_at))}. ` : ''}New runs are held until someone checks the deck and resolves this.${attention.count > 1 ? ` ${attention.count - 1} more waiting.` : ''}`]
      : ['Waiting for Resume', 'Queued jobs are paused', 'Recovery is acknowledged. Queued jobs stay paused until someone chooses Resume queued jobs.'];
  // Desktop carries the hold in the band above the page; the phone's strip leaves it to this card.
  return <Panel title="Needs attention" tone="attention" actions={<StatusChip tone="attention" label={chip} />}
    bodySx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
    <Typography sx={{ fontSize: 16, lineHeight: '24px', fontWeight: 600, overflowWrap: 'anywhere' }}>{heading}</Typography>
    {note && <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{note}</Typography>}
    <Typography variant="body2" color="text.secondary">{body}</Typography>
    <Button variant="contained" component={Link} to={local ? '/scheduling?section=recovery' : '/held'}
      sx={{ alignSelf: 'flex-start', ...attentionAction }}>{local ? 'Review recovery' : 'What happened'}</Button>
  </Panel>;
}

/** `rows`: phones show fewer so two panels fit one card; the full lists are a link away. */
export function UpNext({ canOpenScheduling, span, rows = LIST_ROWS }: { canOpenScheduling: boolean; span?: Span; rows?: number }) {
  const [schedules, setSchedules] = useState<ScheduledExperiment[] | null>(null);
  const polling = useSerialPolling<ScheduledExperiment[]>({
    interval: PANEL_REFRESH_MS,
    request: async () => {
      const result = await schedulingService.getAllSchedules(true, false);
      if (result.error) throw new Error(result.error);
      return result.schedules;
    },
    onSuccess: setSchedules,
  });
  const upcoming = (schedules ?? [])
    .filter(schedule => schedule.is_active && !schedule.archived && !schedule.review_reason && schedule.next_run && !Number.isNaN(new Date(schedule.next_run).getTime()))
    .sort((a, b) => new Date(a.next_run!).getTime() - new Date(b.next_run!).getTime())
    .slice(0, rows);
  return <Panel title="Up next" span={span} inset={false} bounded actions={canOpenScheduling && headerLink('/scheduling', 'All schedules')}>
    {polling.error && <ReadProblem error="Could not load schedules." stale={!!schedules} onRetry={() => void polling.refresh()} pending={polling.pending} />}
    {schedules && !upcoming.length && <EmptyRow>No scheduled runs.</EmptyRow>}
    {upcoming.map(schedule => {
      const duration = schedule.estimated_duration > 0 ? `${schedule.estimated_duration} min` : '';
      return <ListRow key={schedule.schedule_id} columns="128px minmax(0, 1fr)"
        sx={{ [upNextDuration]: { gridTemplateColumns: '128px minmax(0, 1fr) 56px' }, [upNextFull]: { gridTemplateColumns: '128px minmax(0, 1fr) 96px 56px' } }}>
        <Box component="span" sx={mono}>{dayTime(schedule.next_run!)}</Box>
        <Box component="span" sx={{ fontWeight: 500 }}>{schedule.experiment_name}</Box>
        <Box component="span" sx={{ ...shownFrom(upNextFull), color: 'text.secondary' }}>{repeatLabel(schedule)}</Box>
        <Box component="span" sx={{ ...mono, ...shownFrom(upNextDuration), textAlign: 'right' }}>{duration}</Box>
      </ListRow>;
    })}
  </Panel>;
}

/**
 * From 600px: equal shares of a line, but never narrower than the cell's own text. On phones the
 * cells form a grid with the label above the state, three across (two on a 320px phone, whose
 * content is 288px), so the strip takes two short rows instead of one row per cell.
 */
const healthCell = { display: 'flex', flex: '1 1 0', px: { xs: 1.5, sm: `${layout.inset}px` }, borderRight: 1, borderBottom: 1, borderColor: 'surface.rowLine',
  flexDirection: { xs: 'column', sm: 'row' }, alignItems: { xs: 'flex-start', sm: 'center' }, justifyContent: { xs: 'center', sm: 'flex-start' },
  minWidth: { xs: 0, sm: 'max-content' }, minHeight: { xs: 52, sm: layout.row }, py: { xs: 0.75, sm: 0 } } as const;

type CameraHealth = { capture_state?: string; recording_state?: string; error?: string | null };
type InstrumentName = 'Scheduler' | 'Storage' | 'HxRun' | 'Camera' | 'PyHSL';
type InstrumentCell = [InstrumentName, [string, StatusTone]];

/** Overview always shows these; the others only while they need a look. System status shows the others. */
const OVERVIEW_INSTRUMENTS: InstrumentName[] = ['HxRun', 'PyHSL'];
export const SYSTEM_INSTRUMENTS: InstrumentName[] = ['Scheduler', 'Storage', 'Camera'];

/** A fault, an attention state or a stopped scheduler. Unknown is not a problem, but never reads as OK either. */
const needsLook = ([name, [state, tone]]: InstrumentCell) => tone === 'fault' || tone === 'attention' || (name === 'Scheduler' && state === 'Stopped');

/** Instrument states shared by Overview, System status and the phone's fault lines; polls the camera. */
function useInstrumentStates(status: RobotStatus | null, pyhsl: PyHslStatus | null) {
  // Undefined until the first read; null when the reply carried no health.
  const [camera, setCamera] = useState<CameraHealth | null | undefined>(undefined);
  const polling = useSerialPolling<CameraHealth | null>({
    interval: PANEL_REFRESH_MS,
    request: async () => (await api.get('/api/camera/control-status')).data?.data?.health ?? null,
    onSuccess: setCamera,
  });
  const unknown: [string, StatusTone] = ['Unknown', 'neutral'];
  const cameraState: [string, StatusTone] = !camera ? unknown
    : camera.error ? ['Error', 'fault']
    : camera.recording_state === 'recording' ? ['Recording', 'running']
    : camera.capture_state === 'connected' ? ['Connected', 'completed']
    : [cameraStateLabels[camera.capture_state ?? ''] ?? 'Unknown', cameraAttentionStates.includes(camera.capture_state ?? '') ? 'attention' : 'neutral'];
  const cells: InstrumentCell[] = [
    ['Scheduler', !status ? unknown : status.schedulerRunning ? ['Running', 'running'] : ['Stopped', 'neutral']],
    ['Storage', !status?.recovery ? unknown : status.recovery.storage_healthy ? ['Healthy', 'completed'] : ['Needs attention', 'attention']],
    ['HxRun', status?.hamiltonRunning === true ? ['Running', 'running'] : status?.hamiltonRunning === false ? ['Not running', 'neutral'] : unknown],
    ['Camera', cameraState],
    ['PyHSL', pyhslState(pyhsl)],
  ];
  return { cells, polling, read: camera !== undefined };
}

/** Overview's title row: HxRun and PyHSL, then Scheduler, Storage or Camera only while it needs a look. */
export function InstrumentStates({ status, pyhsl }: { status: RobotStatus | null; pyhsl: PyHslStatus | null }) {
  const { cells } = useInstrumentStates(status, pyhsl);
  const shown = [...cells.filter(([name]) => OVERVIEW_INSTRUMENTS.includes(name)), ...cells.filter(cell => !OVERVIEW_INSTRUMENTS.includes(cell[0]) && needsLook(cell))];
  return <Box component="section" aria-label="Instrument health" sx={{ display: 'flex', alignItems: 'center', columnGap: 3, rowGap: 0.5, flexWrap: 'wrap', mr: 2 }}>
    {shown.map(([name, [state, tone]]) => <Box key={name} sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
      <Typography component="span" variant="overline" sx={{ textTransform: 'uppercase', color: 'surface.label', whiteSpace: 'nowrap' }}>{name}</Typography>
      {OVERVIEW_INSTRUMENTS.includes(name) ? <StatusDot tone={tone} label={state} />
        : <MuiLink component={Link} to="/system-status" underline="hover"><StatusDot tone={tone} label={state} /></MuiLink>}
    </Box>)}
  </Box>;
}

/** One-line strip of instrument states across the page, like a console status bar. */
export function InstrumentHealth({ status, names }: { status: RobotStatus | null; names: InstrumentName[] }) {
  const { cells: all, polling, read } = useInstrumentStates(status, null);
  const cells = all.filter(([name]) => names.includes(name));
  return <Box component="section" aria-label="Instrument health" sx={{ gridColumn: '1 / -1', minWidth: 0, bgcolor: 'background.paper', border: 1, borderColor: 'divider', borderRadius: `${layout.radius}px`, overflow: 'hidden' }}>
    {polling.error && <ReadProblem error="Could not check the camera." stale={read} onRetry={() => void polling.refresh()} pending={polling.pending} />}
    {/* Cells wrap by their content, so a long state ("Needs attention") moves to the next line
        instead of being clipped. Each cell draws its right and bottom line; the -1px margins push
        the lines on the outer edge under the section's border. */}
    {/* Phones: two states per row. */}
    <Box sx={{ display: { xs: 'grid', sm: 'flex' }, gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
      flexWrap: 'wrap', mr: '-1px', mb: '-1px' }}>
      {cells.map(([name, [state, tone]]) => <Box key={name} sx={{ ...healthCell, columnGap: 2 }}>
        <Typography component="span" variant="overline" sx={{ textTransform: 'uppercase', color: 'surface.label', whiteSpace: 'nowrap' }}>{name}</Typography>
        <Box sx={{ ml: { xs: 0, sm: 'auto' }, '& > span': { whiteSpace: { xs: 'normal', sm: 'nowrap' } } }}><StatusDot tone={tone} label={state} /></Box>
      </Box>)}
    </Box>
  </Box>;
}

/** Who started a run: a RobotControl schedule, PyHSL, or a person in VENUS. The server matches database runs to schedules. */
type RunStarter = 'schedule' | 'pyhsl' | 'venus';
const STARTER_LABELS: Record<RunStarter, string> = { schedule: 'RobotControl schedule', pyhsl: 'PyHSL', venus: 'VENUS directly' };
type RobotRun = { id: string; name: string; runner: ScheduleRunner; startedBy: RunStarter | null; started: string | null; minutes: number | null; status: string; pyhslRun: string | null };

/**
 * How many list rows fit the panel body that holds `ref`, while the row fills the screen and the
 * body has its own height; `fallback` while the page scrolls and the body is content height.
 */
function useFittingRows(ref: RefObject<HTMLElement | null>, fallback: number) {
  const [rows, setRows] = useState(fallback);
  useLayoutEffect(() => {
    const body = ref.current?.parentElement;
    if (!body) return;
    const measure = () => {
      if (!body.clientWidth) return;
      const workspace = body.closest('[data-page-pattern]') ?? body;
      setRows(pageScrolls(workspace.clientWidth) ? fallback
        : Math.min(MAX_RUN_ROWS, Math.max(1, Math.floor(body.clientHeight / layout.row))));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(body);
    window.addEventListener('resize', measure);
    return () => { observer.disconnect(); window.removeEventListener('resize', measure); };
  }, [ref, fallback]);
  return rows;
}

/**
 * Every run in the Hamilton database, newest first, each with who started it. A schedule run
 * carries the scheduler's status, so a held run reads Held where the database says Completed.
 * It asks for as many runs as fit the panel. HxRun keeps a crashed PyHSL run at Running, so a
 * PyHSL row reads Running only while PyHSL reports that same run as running; otherwise Unknown.
 */
export function RobotRuns({ canOpenScheduling, pyhsl, span }: { canOpenScheduling: boolean; pyhsl: PyHslStatus | null; span?: Span }) {
  const [runs, setRuns] = useState<RobotRun[] | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const rows = useFittingRows(list, LIST_ROWS);
  const polling = useSerialPolling<RobotRun[]>({
    interval: PANEL_REFRESH_MS,
    identity: String(rows),
    request: async signal => {
      const { data } = await experimentsAPI.getRecent(rows, signal);
      if (!data?.success || !Array.isArray(data.data)) throw new Error(data?.message || 'Could not load runs');
      return data.data.map((record: Record<string, any>) => ({
        id: String(record.run_guid),
        name: String(record.name ?? ''),
        runner: record.runner === 'pyhsl' ? 'pyhsl' : 'venus',
        startedBy: typeof record.started_by === 'string' && record.started_by in STARTER_LABELS ? record.started_by : null,
        started: record.start_time ?? null,
        minutes: typeof record.duration_minutes === 'number' ? record.duration_minutes : null,
        status: String(record.status ?? ''),
        pyhslRun: typeof record.pyhsl_run_id === 'string' ? record.pyhsl_run_id : null,
      }));
    },
    onSuccess: setRuns,
  });
  return <Panel title="Runs on the robot" span={span} inset={false} bounded actions={canOpenScheduling && headerLink('/scheduling?section=runs', 'History')}>
    {polling.error && <ReadProblem error="Could not load runs." stale={!!runs} onRetry={() => void polling.refresh()} pending={polling.pending} />}
    {runs && !runs.length && <EmptyRow>No runs yet.</EmptyRow>}
    <Box ref={list}>
      {(runs ?? []).slice(0, rows).map(run => {
        const confirmed = pyhsl?.state === 'running' && !!run.pyhslRun && pyhsl.run?.run_id === run.pyhslRun;
        const [label, tone] = run.runner === 'pyhsl' && !confirmed && executionTone(run.status)[0] === 'Running'
          ? ['Unknown', 'neutral'] as [string, StatusTone] : executionTone(run.status);
        return <ListRow key={run.id} columns="minmax(0, 1fr) auto" sx={{ [runsStarter]: { gridTemplateColumns: 'minmax(0, 1fr) 168px 136px' },
          [runsStarted]: { gridTemplateColumns: 'minmax(0, 1fr) 168px 128px 136px' }, [runsFull]: { gridTemplateColumns: 'minmax(0, 1fr) 168px 128px 56px 136px' } }}>
          <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
            <Box component="span" sx={{ fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{run.pyhslRun ? <MuiLink component={Link} to={`/pyhsl?run=${run.pyhslRun}`} underline="hover" color="inherit">{run.name}</MuiLink> : run.name}</Box>
            <StatusChip tone="neutral" label={RUNNER_LABELS[run.runner]} />
          </Box>
          <Box component="span" sx={{ ...shownFrom(runsStarter), color: 'text.secondary' }}>{run.startedBy ? STARTER_LABELS[run.startedBy] : 'Unknown'}</Box>
          <Box component="span" sx={{ ...mono, ...shownFrom(runsStarted) }}>{run.started ? dayTime(run.started) : '—'}</Box>
          <Box component="span" sx={{ ...mono, ...shownFrom(runsFull), textAlign: 'right' }}>{run.minutes !== null ? `${run.minutes} min` : '—'}</Box>
          <Box component="span" sx={{ justifySelf: 'end' }}><StatusChip tone={tone} label={label} /></Box>
        </ListRow>;
      })}
    </Box>
  </Panel>;
}

/**
 * Phones: instrument states and database connections only when one needs a look (a fault, an
 * attention state, a stopped scheduler or a connection that cannot open), each linking to System
 * status; otherwise one quiet line. Unknown is never "OK".
 */
export function InstrumentProblems({ status, pyhsl }: { status: RobotStatus | null; pyhsl: PyHslStatus | null }) {
  const { cells, polling, read } = useInstrumentStates(status, pyhsl);
  const [databases, setDatabases] = useState<DatabaseConnections | null>(null);
  const databasePolling = useSerialPolling<DatabaseConnections>({
    interval: PANEL_REFRESH_MS,
    request: async () => (await api.get('/api/monitoring/databases')).data?.data,
    onSuccess: setDatabases,
  });
  const connections = databases && [databases.built_in, ...(databases.connections ?? [])].filter((item): item is DatabaseConnection => !!item);
  const problems = [
    ...cells.filter(needsLook),
    ...(connections ?? []).filter(connection => connection.state === 'failed').map(connection => [connection.name, ['Cannot connect', 'fault']] as [string, [string, StatusTone]]),
  ];
  const known = read && !polling.error && cells.every(([, [state]]) => state !== 'Unknown')
    && !databasePolling.error && !!databases?.connections && !!connections?.every(connection => connection.state === 'connected');
  if (!problems.length) return known
    ? <Typography role="status" variant="body2" sx={{ textAlign: 'center', color: theme => theme.palette.tone.completed.fg }}>All systems OK</Typography>
    : null;
  return <Panel title="Needs a look" inset={false}>
    {problems.map(([name, [state, tone]]) => <ListRow key={name} component={Link} to="/system-status" columns="minmax(0, 1fr) auto"
      sx={{ height: 48, fontSize: 15, color: 'text.primary', textDecoration: 'none' }}>
      <span>{name}</span><StatusDot tone={tone} label={state} />
    </ListRow>)}
  </Panel>;
}

/** Clean tips per tip size (read-only); the racks are a tap away. Hidden if the deck has no "clean" state. */
export function CleanTips() {
  const [snapshot, setSnapshot] = useState<TipTrackingSnapshot | null>(null);
  const polling = useSerialPolling<TipTrackingSnapshot>({ interval: PANEL_REFRESH_MS, request: labwareApi.getTipTrackingSnapshot, onSuccess: setSnapshot });
  if (!snapshot || !snapshot.status_order?.includes('clean')) return null;
  const counts = snapshot.families.map(family => [family.display_name, [...family.left_racks, ...family.right_racks]
    .reduce((sum, rack) => sum + Object.values(family.tips?.[rack] ?? {}).filter(state => state === 'clean').length, 0)] as const);
  return <Panel title="Clean tips" inset={false} actions={headerLink('/labware', 'Tip racks')}>
    {polling.error && <ReadProblem error="Could not load tips." stale onRetry={() => void polling.refresh()} pending={polling.pending} />}
    {counts.map(([name, count]) => <ListRow key={name} columns="minmax(0, 1fr) auto" sx={{ height: 44, fontSize: 15 }}>
      <span>{name}</span><Box component="span" sx={{ fontFamily: fontMono, fontWeight: 600 }}>{count}</Box>
    </ListRow>)}
  </Panel>;
}
