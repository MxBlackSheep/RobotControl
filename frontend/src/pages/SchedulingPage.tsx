import ExperimentForm from '../components/scheduling/ExperimentForm';
import Details from '../components/Details';
import { DetailTitle, EmptyRow, ListRow, PageContent, PageHeader, Panel, PanelLabel, StatusDot } from '../components/PageLayout';
import { useSchedulingSection, isLocalUser } from '../components/navigation';
import React, { useState, useLayoutEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { Box, Typography, Button, Alert, Stack, ToggleButton, ToggleButtonGroup } from '@mui/material';
import DetailClose, { closeOnEscape } from '../components/DetailClose';
import { ExpandLess, ExpandMore, Refresh as RefreshIcon } from '@mui/icons-material';
import { useAuth } from '../context/AuthContext';
import { useRobotStatusContext } from '../hooks/useRobotStatus';
import ScheduleCollection, { repeatLabel, scheduleState, scheduleTarget } from '../components/scheduling/ScheduleCollection';
import StatusChip from '../components/StatusChip';
import { preparationSummary, stateChip } from '../components/scheduling/PreparationStepField';
import { columnHeading, fontMono, layout } from '../theme';
import { clockTime, dayTime } from '../utils/displayTime';
import WarningAmber from '@mui/icons-material/WarningAmber';
import InspectionWorkspace, { pinnedBarSx, usePhoneWorkspace } from '../components/InspectionWorkspace';
import PhoneRuns from '../components/scheduling/PhoneRuns';
import SectionPanel from '../components/SectionPanel';
import RecoverySafetyPanel from '../components/scheduling/RecoverySafetyPanel';
import EarlierStartNote from '../components/scheduling/EarlierStartNote';
import ImprovedScheduleForm from '../components/scheduling/ImprovedScheduleForm';
import { runTime, targetLine, usePyHslCatalogue } from '../components/scheduling/runTarget';
import FolderImportDialog from '../components/scheduling/FolderImportDialog';
import MethodLibraryPanel from '../components/scheduling/MethodLibraryPanel';
import MethodPathDialog from '../components/scheduling/MethodPathDialog';
import ExecutionHistory from '../components/ExecutionHistory';
import useScheduling from '../hooks/useScheduling';
import { formatDuration, LibraryMethod, PreparationStep, SCHEDULE_MODE_LABELS, ScheduledExperiment } from '../types/scheduling';
import StatusDialog from '../components/StatusDialog';
import { DeleteConfirmationDialog } from '../components/ScheduleActions';

/** The open schedule form: the stored schedule to edit, or a new one (from a library method). */
type OpenForm = { schedule?: ScheduledExperiment; method?: LibraryMethod; preparation?: PreparationStep; protocol?: { protocol_id: string; parameters: Record<string, unknown> } };

// Not Active: a stored next_run is not a run that will happen.
const notRunning: Record<string, string> = { 'Needs review': 'No run until reviewed', Held: 'No run until recovery is resolved',
  Archived: 'No run while archived', Inactive: 'No run while inactive' };

interface TabPanelProps {
  children?: React.ReactNode;
  index: number;
  value: number;
}

const TabPanel: React.FC<TabPanelProps> = ({ children, value, index }) => {
  return (
    <SectionPanel active={value === index}>
        {(
          <Box sx={{ minWidth: 0 }}>
            {children}
          </Box>
        )}
      </SectionPanel>
    );
};

/** Schedules, archive, calendar, history, recovery, notifications and the method library. The route admits only admin and user. */
const SchedulingPage: React.FC = () => {
  const { user } = useAuth();
  const [currentTab, setCurrentTab] = useSchedulingSection(user);
  const [form, setForm] = useState<OpenForm | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [queueDetailsOpen, setQueueDetailsOpen] = useState(false);
  const [catalogueVersion, setCatalogueVersion] = useState(0);
  const [methodToRelink, setMethodToRelink] = useState<LibraryMethod | null>(null);
  const [folderImportOpen, setFolderImportOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  // Runs: past runs (History) or the coming ones (Calendar), one section with one switch.
  const [runsView, setRunsView] = useState<'history' | 'calendar'>('history');
  const [historyVersion, setHistoryVersion] = useState(0);
  const protocols = usePyHslCatalogue();
  /** The queued run ("<schedule id> <due time>") whose Cancel waits for confirmation. */
  const [confirmCancel, setConfirmCancel] = useState<string | null>(null);

  const { state, actions } = useScheduling();
  // The frame owns the one status read; the page shows it and asks it to refresh.
  const robot = useRobotStatusContext();
  const status = robot.status;
  const isLocal = isLocalUser(user);
  // A Viewer reads everything and changes nothing; the server refuses changes from it too.
  const viewer = user?.role !== 'admin' && user?.role !== 'user';
  const canEdit = isLocal && !viewer;
  // The one Refresh: the queue, both schedule lists and the run history.
  const refresh = () => {
    void robot.refresh(); void actions.loadSchedules(); void actions.loadArchivedSchedules(); setHistoryVersion(value => value + 1);
  };
  const phone = usePhoneWorkspace();
  const workspaceTop = useRef<HTMLDivElement>(null);
  const detailHeading = useRef<HTMLDivElement>(null);
  const openScheduleId = detailOpen ? state.selectedSchedule?.schedule_id : undefined;
  const closeDetail = () => setDetailOpen(false);
  const navigate = useNavigate();

  // Phones: an opened schedule starts at the top of the screen, not where the list was scrolled.
  // Runs after InspectionWorkspace focuses its detail, so the heading takes focus. Only opening a
  // schedule triggers it; rotating or resizing with one open must not scroll or move focus.
  const phoneNow = useRef(phone);
  phoneNow.current = phone;
  useLayoutEffect(() => {
    if (!phoneNow.current || !openScheduleId) return;
    workspaceTop.current?.scrollIntoView({ block: 'start' });
    const heading = detailHeading.current?.querySelector<HTMLElement>('h2');
    if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
  }, [openScheduleId]);

  const calendarData = (() => {
    const grouped: Record<string, ScheduledExperiment[]> = {};
    // A record under review never runs, whatever time it holds.
    state.schedules.filter(schedule => schedule.next_run && !schedule.review_reason).forEach(schedule => {
      const day = new Date(schedule.next_run!).toDateString();
      (grouped[day] ||= []).push(schedule);
    });
    Object.values(grouped).forEach(day => day.sort((a, b) => new Date(a.next_run!).getTime() - new Date(b.next_run!).getTime()));
    return Object.entries(grouped).sort((a, b) => new Date(a[0]).getTime() - new Date(b[0]).getTime());
  })();
  // One 12-column list: each day's heading row, then one line per run. Phones stack a run's facts.
  const calendarColumns = { xs: '64px minmax(0, 1fr)', md: '72px minmax(0, 1fr) minmax(0, 1.4fr) minmax(0, 1fr) minmax(0, 0.8fr)' };
  const renderCalendarView = () => <Panel title="Calendar" bounded inset={false}>
    {calendarData.length === 0 && <EmptyRow>No upcoming runs.</EmptyRow>}
    {calendarData.map(([date, schedules]) => <Box component="section" aria-label={date} key={date}>
      <ListRow columns="1fr" sx={{ bgcolor: 'surface.head' }}>
        <Typography component="h3" sx={{ fontSize: 13, fontWeight: 600 }}>
          {new Date(date).toLocaleDateString('en-US', { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' })}
        </Typography>
      </ListRow>
      {schedules.map(schedule => <ListRow key={schedule.schedule_id} columns={calendarColumns}
        sx={{ height: 'auto', minHeight: layout.row, py: { xs: 1, md: 0 }, rowGap: 0.25, opacity: schedule.is_active ? 1 : 0.7 }}>
        <Typography sx={{ fontFamily: fontMono, fontSize: 13 }}>
          {schedule.next_run ? new Date(schedule.next_run).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' }) : 'No scheduled time'}
        </Typography>
        <Typography sx={{ fontSize: 13, fontWeight: 500 }} title={schedule.experiment_name}>{schedule.experiment_name}</Typography>
        <Typography title={targetLine(schedule, protocols)} sx={{ gridColumn: { xs: 2, md: 'auto' }, width: 'fit-content', maxWidth: '100%', fontFamily: fontMono, fontSize: 12, color: 'text.secondary' }}>{targetLine(schedule, protocols)}</Typography>
        <Typography sx={{ gridColumn: { xs: 2, md: 'auto' }, fontSize: 13, color: 'text.secondary' }}>
          Duration: {formatDuration(schedule.estimated_duration)} · Type: {schedule.schedule_type}
          {schedule.interval_hours && ` (${schedule.interval_hours}h)`}
        </Typography>
        <Stack direction="row" gap={0.5} justifyContent={{ md: 'flex-end' }} sx={{ gridColumn: { xs: 2, md: 'auto' } }}>
          {/* Inactive schedules still have a next_run, so they must not read as runs that will happen. */}
          {scheduleState(schedule).label !== 'Active' && <StatusChip {...scheduleState(schedule)} />}
          {schedule.preparation_state && schedule.preparation_state !== 'ready'
            && scheduleState(schedule).label !== stateChip[schedule.preparation_state].label
            && <StatusChip {...stateChip[schedule.preparation_state]} />}
          {schedule.mode !== 'real' && <StatusChip tone="neutral" label={SCHEDULE_MODE_LABELS[schedule.mode]} />}
        </Stack>
      </ListRow>)}
    </Box>)}
  </Panel>;

  /**
   * A run takes the schedule's settings when it starts. Until then (due or queued) a save changes
   * that run and Cancel drops it; once started it keeps its settings and a save applies from the next run.
   */
  const runState = (schedule: ScheduledExperiment) => {
    const running = status?.running.find(item => item.schedule_id === schedule.schedule_id);
    const queued = status?.queuedJobs.find(item => item.schedule_id === schedule.schedule_id);
    const next = schedule.is_active && !schedule.review_reason ? schedule.next_run ?? null : null;
    if (running) {
      const launched = running.monitoring?.launched_at;
      const after = next && schedule.schedule_type !== 'once' ? ` Changes apply from the next run, ${runTime(next)}.` : '';
      return { started: true, queued: null,
        line:`${launched ? `Running since ${clockTime(new Date(launched))}` : 'Starting'}. This run keeps its settings.${after}` };
    }
    // A queued run keeps the schedule's stored start until it starts; Cancel names that time.
    const due = queued ? queued.due_time ?? next : null;
    if (queued && due) return { started: false, queued: { due, reason: queued.waiting_reason },
      line: `The ${runTime(due)} run is queued. Changes apply to this run.` };
    return { started: false, queued: null, line: next ? `Changes apply to the next run, ${runTime(next)}.` : null };
  };

  const renderScheduleDetail = (schedule: ScheduledExperiment) => {
    const run = runState(schedule);
    const scheduleStatus = scheduleState(schedule);
    const preparationBlocked = schedule.preparation_state && schedule.preparation_state !== 'ready';
    const statusChip = <StatusChip {...scheduleStatus} />;
    const cancelKey = run.queued && `${schedule.schedule_id} ${run.queued.due}`;
    const facts = ([
      ['Timing', repeatLabel(schedule)],
      ...(phone ? [] : [['Next run', preparationBlocked ? 'Will not start' : schedule.next_run && !schedule.review_reason ? dayTime(schedule.next_run) : notRunning[scheduleStatus.label] ?? 'Not scheduled']]),
      ['Last run', schedule.last_run ? dayTime(schedule.last_run) : 'Never'],
      ['Duration', formatDuration(schedule.estimated_duration)],
      ...(schedule.runner === 'pyhsl' ? [['Protocol', schedule.protocol_id ?? '']] : []),
      ['Mode', SCHEDULE_MODE_LABELS[schedule.mode]],
      ['Before this run', preparationSummary(schedule)],
      ['Late-start action', `${schedule.timeout_config?.action === 'run_cleanup_and_terminate' ? 'Run cleanup and terminate' : 'Continue'}${schedule.timeout_config?.timeout_minutes ? ` after ${schedule.timeout_config.timeout_minutes} minutes` : ''}`],
      ['Created by', schedule.created_by],
      ['Created', dayTime(schedule.created_at)],
    ] as [string, string][]);
    // The panel names the schedule, so the buttons show the verb; the accessible names stay the full action names.
    const actionLabel = (full: string) => ({ 'aria-label': full, children: full.split(' ')[0] });
    const archiveLabel = schedule.archived ? 'Restore schedule' : 'Archive schedule';
    // One group of equal buttons in the band: Edit, Archive, Delete. Archived: restore before editing.
    // Under review: edit or delete only (the server refuses the rest).
    const scheduleActions = canEdit && <Stack direction="row" gap={1} aria-label="Schedule actions" sx={phone ? { '& > *': { flex: '1 1 0', minHeight: 44 } } : undefined}>
      {!schedule.archived && <Button size={phone ? undefined : 'small'} variant="outlined" onClick={() => setForm({ schedule })} disabled={state.loading} {...actionLabel('Edit schedule')} />}
      {!schedule.review_reason && <Button size={phone ? undefined : 'small'} variant="outlined" disabled={state.loading || schedule.recovery_required}
        onClick={() => void actions.archiveSchedule(schedule, !schedule.archived)} {...actionLabel(archiveLabel)} />}
      <Button size={phone ? undefined : 'small'} variant="outlined" color="error" onClick={() => setDeleteDialogOpen(true)} disabled={state.loading || schedule.recovery_required}
        {...actionLabel('Delete schedule')} />
    </Stack>;
    const readOnly = !canEdit && <Typography variant="body2" color="text.secondary" sx={{ p: 2 }}>{viewer ? 'Read only' : 'Read only · Changes require the local workstation.'}</Typography>;
    // A text action in the band; a 4-column panel keeps it in More.
    const notificationHistory = user?.role === 'admin' ? [{ label: 'Notification history', onClick: () => navigate('/admin?section=settings') }] : undefined;
    const nextRun = schedule.next_run ? new Date(schedule.next_run) : null;
    const validNextRun = nextRun && !Number.isNaN(nextRun.getTime()) ? nextRun : null;
    // As tall as its content up to the screen bottom, then its body scrolls.
    return <Box data-testid="schedule-detail" onKeyDown={closeOnEscape(closeDetail)} sx={{ minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <Panel title="Schedule" bounded inset={false} bodySx={phone ? { overflow: 'visible' } : undefined}
        actions={phone ? undefined : scheduleActions || undefined} moreActions={notificationHistory}>
        <Box ref={detailHeading} sx={{ p: 2, borderBottom: 1, borderColor: 'surface.rowLine' }}>
          <Stack direction="row" gap={1} alignItems="flex-start">
            <Box sx={{ flex: 1, minWidth: 0 }}><DetailTitle>{schedule.experiment_name}</DetailTitle></Box>
            <Box sx={{ flexShrink: 0, pt: 0.25 }}>{statusChip}</Box>
            <DetailClose onClose={closeDetail} />
          </Stack>
          <Details><Typography sx={{ fontFamily: fontMono, fontSize: 12 }}>{scheduleTarget(schedule)}</Typography></Details>
        </Box>
        {phone && <Box component="section" aria-label="Next run" sx={{ p: 2, borderBottom: 1, borderColor: 'surface.rowLine' }}>
          <PanelLabel component="p">Next run</PanelLabel>
          {scheduleStatus.label !== 'Active'
            ? <>
              <Typography sx={{ fontSize: 20, fontWeight: 600, lineHeight: '28px', mt: 0.5 }}>{notRunning[scheduleStatus.label] ?? scheduleStatus.label}</Typography>
              {schedule.next_run && !schedule.review_reason && <Typography variant="body2" color="text.secondary">Stored time: {dayTime(schedule.next_run)}</Typography>}
            </>
            : validNextRun
              ? <>
                <Typography sx={{ fontFamily: fontMono, fontSize: 36, fontWeight: 500, lineHeight: '44px', mt: 0.5 }}>
                  {validNextRun.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                </Typography>
                <Typography variant="body2">{validNextRun.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</Typography>
                {/* A time already past is a missed or late run, never an upcoming one. */}
                {validNextRun.getTime() < Date.now() && <Typography variant="body2" sx={{ color: 'warning.dark', fontWeight: 600 }}>Overdue</Typography>}
              </>
              : <Typography sx={{ fontSize: 20, fontWeight: 600, lineHeight: '28px', mt: 0.5 }}>{schedule.next_run ? dayTime(schedule.next_run) : 'Not scheduled'}</Typography>}
          <Typography variant="body2" color="text.secondary">Expected duration {formatDuration(schedule.estimated_duration)}</Typography>
        </Box>}
        {schedule.review_reason && <Alert severity="warning" sx={{ m: 2 }}>Needs review: {schedule.review_reason}</Alert>}
        {!schedule.is_active && schedule.inactive_reason && <Alert severity="warning" sx={{ m: 2 }}>{schedule.inactive_reason}</Alert>}
        {preparationBlocked && <Alert severity="warning" sx={{ m: 2 }}>
          <StatusChip {...stateChip[schedule.preparation_state!]} />
          <Typography variant="body2">The next run will not start. {schedule.preparation_review_reason ?? stateChip[schedule.preparation_state!].label}</Typography>
        </Alert>}
        {schedule.recovery_required && <Alert severity="warning" sx={{ m: 2 }} action={<Button color="inherit" onClick={() => setCurrentTab(1)}>Review recovery</Button>}>Held</Alert>}
        {run.queued && (confirmCancel === cancelKey
          ? <Alert severity="warning" sx={{ m: 2 }}>
              Cancel the {runTime(run.queued.due)} run? The schedule stays on.
              <Stack direction="row" gap={1} sx={{ mt: 1, ml: -1 }}>
                <Button color="inherit" size="small" disabled={state.loading}
                  onClick={async () => { setConfirmCancel(null); await actions.cancelRun(schedule, run.queued!.due); await robot.refresh(); setHistoryVersion(value => value + 1); }}>Cancel run</Button>
                <Button color="inherit" size="small" onClick={() => setConfirmCancel(null)}>Keep run</Button>
              </Stack>
            </Alert>
          : <Alert severity="info" sx={{ m: 2 }} action={canEdit && !schedule.recovery_required && <Button color="inherit" size="small" onClick={() => setConfirmCancel(cancelKey)}>Cancel this run</Button>}>
              The {runTime(run.queued.due)} run is queued.
              {run.queued.reason && <Typography variant="body2" color="text.secondary">{run.queued.reason}</Typography>}
            </Alert>)}
        {run.started && <Alert severity="info" sx={{ m: 2 }}>{run.line}</Alert>}
        {schedule.earlier_start && <EarlierStartNote request={schedule.earlier_start} />}
        <Box component="dl" sx={{ m: 0 }}>
          {facts.map(([name, value]) => <ListRow key={name} columns="136px minmax(0, 1fr)" sx={{ height: 'auto', minHeight: layout.row, py: 1, '& > *': { whiteSpace: 'normal', overflowWrap: 'anywhere' } }}>
            <Typography component="dt" variant="body2" color="text.secondary">{name}</Typography><Typography component="dd" variant="body2" sx={{ m: 0 }}>{value}</Typography>
          </ListRow>)}
        </Box>
        {readOnly}
        {phone && scheduleActions && <Box sx={[{ px: 2, py: 1 }, pinnedBarSx]}>{scheduleActions}</Box>}
      </Panel>
    </Box>;
  };

  // Archived is a filter of the one list; the detail shows the selection from either list.
  const selected = state.selectedSchedule;
  // The table spans 12 columns until a schedule is chosen; choosing the open one again closes it.
  const scheduleWorkspace = <InspectionWorkspace label="Schedules workspace" selectorLabel="Schedules" variant="table" detailOpen={Boolean(openScheduleId)}
    onBack={closeDetail} selector={<ScheduleCollection schedules={state.schedules} archived={state.archivedSchedules}
      selected={openScheduleId ? selected : null} onSelect={schedule => {
        if (schedule.schedule_id === openScheduleId) { closeDetail(); return; }
        actions.selectSchedule(schedule); setDetailOpen(true);
      }}
      loading={state.loading || state.archivedLoading} error={state.error ?? state.archivedError} />}>
    {selected && openScheduleId && renderScheduleDetail(selected)}
  </InspectionWorkspace>;

  const recovery = status?.recovery;
  const held = recovery?.active || recovery?.resume_required;
  /** A state in the bar: its label, then its value. */
  const barState = (label: string, value: React.ReactNode) => <Stack direction="row" alignItems="center" gap={1.25}>
    <PanelLabel component="span">{label}</PanelLabel>{value}
  </Stack>;
  const count = (value: number) => <Typography component="span" sx={{ fontSize: 14, fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>{value}</Typography>;
  const queueColumns = '96px minmax(0, 1fr) minmax(0, 1.4fr) minmax(0, 1.4fr)';
  return (
    <PageContent variant="inspection">
      <PageHeader title="Scheduling" actions={canEdit && currentTab !== 7 && <>
        <Button variant="contained" onClick={() => setForm({})} disabled={state.loading}>Create schedule</Button>
        <Button variant="outlined" onClick={() => setFolderImportOpen(true)} disabled={state.loading}>Import methods</Button>
      </>} />
      <Stack direction="row" columnGap={3} rowGap={0.5} flexWrap="wrap" alignItems="center" sx={{ mb: `${layout.gutter}px`, px: 2, py: 0.5, minHeight: layout.row, boxSizing: 'border-box', bgcolor: 'background.paper', border: 1, borderColor: 'divider', borderRadius: `${layout.radius}px` }} aria-label="Scheduler service summary">
        <Stack direction="row" columnGap={3} alignItems="center" flexWrap="wrap">
          {barState('Scheduler', <StatusDot tone={!status ? 'neutral' : status.schedulerRunning ? 'running' : 'attention'} label={!status ? 'Unknown' : status.schedulerRunning ? 'Running' : 'Stopped'} />)}
          {status ? <>{barState('Running', count(status.running.length))}{barState('Queued', count(status.queued))}</> : <Typography variant="body2" color="text.secondary">Queue unavailable</Typography>}
        </Stack>
        {currentTab === 0 && status && <Button size="small" aria-expanded={queueDetailsOpen} endIcon={queueDetailsOpen ? <ExpandLess /> : <ExpandMore />} onClick={() => setQueueDetailsOpen(value => !value)}>Queue details</Button>}
        <Stack direction="row" alignItems="center" gap={1.5} sx={{ ml: { sm: 'auto' } }}>
          {held && <Stack direction="row" alignItems="center" gap={1} role="status"
            sx={{ height: 32, pl: 1, pr: 0.5, borderRadius: `${layout.radius}px`, bgcolor: theme => theme.palette.tone.attention.bg, color: theme => theme.palette.tone.attention.fg }}>
            <WarningAmber sx={{ fontSize: 18 }} />
            <Typography component="span" sx={{ fontSize: 13, fontWeight: 600 }}>Held</Typography>
            <Button size="small" variant="contained" onClick={() => setCurrentTab(1)}
              sx={{ minHeight: 24, py: 0, bgcolor: 'attentionSurface.action', color: 'attentionSurface.actionText', '&:hover': { bgcolor: 'attentionSurface.action', filter: 'brightness(0.94)' } }}>Review recovery</Button>
          </Stack>}
          <Button size="small" variant="outlined" startIcon={<RefreshIcon />} onClick={refresh}>Refresh</Button>
        </Stack>
      </Stack>
      {robot.error && <Alert severity="warning" sx={{ mb: 1 }}>Status not updated: {robot.error}</Alert>}
      {/* 12 columns under the strip, as tall as its rows up to the screen bottom. */}
      {currentTab === 0 && status && queueDetailsOpen && <Panel title="Queue" bounded inset={false} sx={{ mb: `${layout.gutter}px` }} bodySx={{ '& > :last-child': { borderBottom: 0 } }}>
        <ListRow aria-hidden columns={queueColumns} sx={columnHeading}><span>State</span><span>Schedule</span><span>Runs</span><span>Reason</span></ListRow>
        {[...status.running.map(item => ['Running', item] as const), ...status.queuedJobs.map(item => ['Queued', item] as const)].map(([jobState, item]) =>
          <ListRow key={`${jobState}-${item.schedule_id}`} columns={queueColumns}>
            <span><StatusDot tone={jobState === 'Running' ? 'running' : 'neutral'} label={jobState} /></span>
            <span>{item.experiment_name}</span>
            <Typography component="span" sx={{ fontFamily: fontMono, fontSize: 12, color: 'text.secondary' }}>{targetLine(item, protocols)}</Typography>
            {item.waiting_reason ? <Typography component="span" sx={{ fontSize: 13, width: 'fit-content', color: theme => theme.palette.tone.attention.fg }}>{item.waiting_reason}</Typography> : <span />}
          </ListRow>)}
        {!status.running.length && !status.queued && <EmptyRow>Queue empty</EmptyRow>}
      </Panel>}
      <StatusDialog status={state.error ? { title: 'Server Error', message: state.error, severity: 'error' } : null} onClose={actions.clearError} />

      {/* Main Content */}
      <Box ref={workspaceTop} sx={{ minWidth: 0 }}>
        <TabPanel value={currentTab} index={7}><ExperimentForm onOpenScheduling={preparation => { setForm({preparation}); setCurrentTab(0); }} /></TabPanel>
        <TabPanel value={currentTab} index={0}>{scheduleWorkspace}</TabPanel>

        <TabPanel value={currentTab} index={1}>
          <RecoverySafetyPanel state={recovery ?? null} isLocal={isLocal}
            onChanged={async () => { await robot.refresh(); await actions.loadSchedules(); }} />
        </TabPanel>

        <TabPanel value={currentTab} index={2}>
          <ToggleButtonGroup size="small" exclusive color="primary" aria-label="Runs view" value={runsView}
            onChange={(_, value: typeof runsView | null) => { if (value) setRunsView(value); }} sx={{ mb: `${layout.gutter}px` }}>
            <ToggleButton value="history">History</ToggleButton>
            <ToggleButton value="calendar">Calendar</ToggleButton>
          </ToggleButtonGroup>
          {/* Every schedule's runs; the Schedule filter narrows them. */}
          {runsView === 'calendar' ? renderCalendarView() : <ExecutionHistory version={historyVersion} active={currentTab === 2} />}
        </TabPanel>

        <TabPanel value={currentTab} index={6}>
          <MethodLibraryPanel showImportAction={false} version={catalogueVersion} onChanged={() => setCatalogueVersion(value => value + 1)}
            onChangePath={setMethodToRelink}
            onImport={() => setFolderImportOpen(true)} onCreateSchedule={method => setForm({ method })}
            onScheduleProtocol={canEdit ? protocol_id => setForm({ protocol: { protocol_id, parameters: {} } }) : undefined} />
        </TabPanel>
      </Box>

      {methodToRelink && <MethodPathDialog method={methodToRelink} onClose={() => setMethodToRelink(null)} onChanged={() => {
        setCatalogueVersion(value => value + 1); void actions.loadSchedules();
      }} />}
      {/* Mounted per opening: the draft is a snapshot of the schedule as it was opened. */}
      {form && <ImprovedScheduleForm schedule={form.schedule} method={form.method} preparation={form.preparation} protocol={form.protocol} contacts={state.contacts} catalogueVersion={catalogueVersion}
        runLine={form.schedule ? runState(state.schedules.find(item => item.schedule_id === form.schedule!.schedule_id) ?? form.schedule).line : null}
        onClose={() => setForm(null)}
        onSubmit={values => form.schedule
          ? actions.updateSchedule(form.schedule.schedule_id, values, form.schedule.updated_at)
          : actions.createSchedule(values)} />}

      <DeleteConfirmationDialog
        open={deleteDialogOpen}
        schedule={state.selectedSchedule}
        onClose={() => setDeleteDialogOpen(false)}
        onConfirm={async () => {
          if (state.selectedSchedule) await actions.deleteSchedule(state.selectedSchedule);
        }}
        loading={state.deleting}
      />

      <FolderImportDialog
        open={folderImportOpen}
        onClose={() => setFolderImportOpen(false)}
        onImportComplete={() => setCatalogueVersion(version => version + 1)}
        onCreateSchedule={() => setForm({})}
        isLocal={isLocal}
      />
    </PageContent>
  );
};

/**
 * A remote session on a phone gets the Runs monitor for Schedules and History (the server refuses
 * schedule changes through the tunnel); other sections, reached by link, keep the full page. The
 * workstation's own browser is local, so narrowing its window never unmounts an open draft.
 */
function SchedulingRoute() {
  const { user } = useAuth();
  const phone = usePhoneWorkspace();
  const [section] = useSchedulingSection(user);
  return phone && !isLocalUser(user) && (section === 0 || section === 2) ? <PhoneRuns /> : <SchedulingPage />;
}

export default SchedulingRoute;
