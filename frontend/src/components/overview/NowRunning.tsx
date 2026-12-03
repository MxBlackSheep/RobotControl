import Details from '../Details';
import { useEffect, useState } from 'react';
import { Box, Button, LinearProgress, Skeleton, Stack, Typography } from '@mui/material';
import { Link } from 'react-router-dom';
import { targetName, usePyHslCatalogue } from '../scheduling/runTarget';
import StatusChip from '../StatusChip';
import { DetailTitle, Panel, type Span } from '../PageLayout';
import { fontMono } from '../../theme';
import { clockTime } from '../../utils/displayTime';
import type { RobotStatus } from '../../hooks/useRobotStatus';
import { RUNNER_LABELS, type RunningJobDetail } from '../../types/scheduling';

export type RunTiming = { started: Date | null; elapsed: number | null; estimate: number | null; fraction: number | null; overBy: number | null };

/**
 * Elapsed time is measured; the estimate is what the user typed into the schedule, so a run
 * may legitimately take longer. Past the estimate there is no percentage to show: the bar
 * stops claiming progress and the text says by how much the estimate was exceeded.
 */
export function runTiming(launchedAt: string | null | undefined, estimateMinutes: number | null | undefined, now: number): RunTiming {
  const startedMs = launchedAt ? new Date(launchedAt).getTime() : NaN;
  const started = Number.isFinite(startedMs) ? new Date(startedMs) : null;
  const elapsed = started ? Math.max(0, Math.floor((now - startedMs) / 60000)) : null;
  const estimate = typeof estimateMinutes === 'number' && estimateMinutes > 0 ? estimateMinutes : null;
  if (elapsed === null || estimate === null) return { started, elapsed, estimate, fraction: null, overBy: null };
  return elapsed <= estimate
    ? { started, elapsed, estimate, fraction: elapsed / estimate, overBy: null }
    : { started, elapsed, estimate, fraction: null, overBy: elapsed - estimate };
}

/** The start time, then the elapsed/estimate detail that the large figure shows from 600px. */
function timingText(t: RunTiming): [string, string | null] {
  const start = t.started ? `Started ${clockTime(t.started)}` : 'Start time unknown';
  const detail = t.elapsed !== null && t.estimate !== null
    ? (t.overBy === null ? `${t.elapsed} min of about ${t.estimate} min` : `${t.elapsed} min · ${t.overBy} min past the ${t.estimate} min estimate`)
    : t.elapsed !== null ? `${t.elapsed} min`
    : t.estimate !== null ? `estimate ${t.estimate} min` : null;
  return [start, detail];
}

/** Phones lead with when the run ends, while it is within the estimate. */
function finishText(t: RunTiming): string | null {
  if (!t.started || t.estimate === null || t.elapsed === null || t.overBy !== null) return null;
  return `Finishes about ${clockTime(new Date(t.started.getTime() + t.estimate * 60000))} · ${t.estimate - t.elapsed} min left`;
}

function seconds(value: number) {
  const s = Math.max(0, Math.round(value));
  return s < 60 ? `${s} s` : `${Math.round(s / 60)} min`;
}

function LogActivity({ job, heldFor }: { job: RunningJobDetail; heldFor: number }) {
  const monitoring = job.monitoring;
  if (!monitoring) return null;
  const threshold = monitoring.threshold_minutes;
  const [dot, text] = monitoring.state === 'monitoring'
    ? ['success.main', `Log active ${seconds(monitoring.inactivity_seconds + heldFor)} ago · alert after ${threshold} min silent`]
    : monitoring.state === 'log_inactive' ? ['warning.main', `No log activity for ${seconds(monitoring.inactivity_seconds + heldFor)} · alert only, the run is not held`]
    : monitoring.state === 'waiting' ? ['text.disabled', 'Waiting for the run log']
    : monitoring.state === 'monitoring_unavailable' ? ['warning.main', monitoring.reason || 'Log monitoring unavailable']
    : ['text.disabled', 'Run finishing'];
  return <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
    <Box component="span" aria-hidden sx={{ width: 8, height: 8, borderRadius: 4, bgcolor: dot, flexShrink: 0 }} />{text}
  </Box>;
}

/** The scheduler's current run, with elapsed time against the user's estimate. */
export default function NowRunning({ status, error, span }: { status: RobotStatus | null; error: string | null; span?: Span }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 15000); return () => clearInterval(timer); }, []);
  const job = status?.running[0];
  const protocols = usePyHslCatalogue();
  const target = job && <Typography sx={{ width: 'fit-content', fontFamily: fontMono, fontSize: 12, lineHeight: '16px', color: 'text.secondary', overflowWrap: 'anywhere' }}>{targetName(job, protocols)}</Typography>;
  // A PyHSL run has no VENUS log observation, so its timing is on its Run page.
  const timing = job && job.runner !== 'pyhsl' ? runTiming(job.monitoring?.launched_at, job.estimated_duration, now) : null;
  const [timingStart, timingDetail] = timing ? timingText(timing) : [null, null];
  const stateChip = status && (job ? <StatusChip tone="running" label="Running" />
    : <StatusChip tone="neutral" label={status.schedulerRunning ? 'Idle' : 'Scheduler stopped'} />);

  return <Panel title="Now running" span={span} headerExtra={stateChip}
    actions={status && job && status.queued > 0 && <Typography variant="caption" color="text.secondary">{status.queued} waiting</Typography>}
    bodySx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
    {!status && (error
      ? <Typography variant="body2" color="text.secondary">Robot status unavailable.</Typography>
      : <Stack spacing={1} aria-label="Loading robot status"><Skeleton variant="text" width="45%" height={28} /><Skeleton variant="text" width="70%" /></Stack>)}

    {status && !job && <Box>
      <DetailTitle component="p">Nothing running</DetailTitle>
      {status.queued > 0 && <Typography variant="body2" color="text.secondary">{status.queued} waiting in the queue.</Typography>}
    </Box>}

    {job && !timing && <Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}><DetailTitle component="p">{job.experiment_name}</DetailTitle><StatusChip tone="neutral" label={RUNNER_LABELS[job.runner === 'pyhsl' ? 'pyhsl' : 'venus']} /></Box>
      {target}
    </Box>}

    {job && timing && <>
      <Box sx={{ display: 'flex', alignItems: 'flex-end', gap: 3, minWidth: 0 }}>
        <Box sx={{ minWidth: 0, flex: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}><DetailTitle component="p">{job.experiment_name}</DetailTitle><StatusChip tone="neutral" label={RUNNER_LABELS[job.runner === 'pyhsl' ? 'pyhsl' : 'venus']} /></Box>
          {target}
          {job.experiment_path && job.runner !== 'pyhsl' && <Details><Typography sx={{ fontFamily: fontMono, fontSize: 12 }}>{job.experiment_path}</Typography></Details>}
        </Box>
        {timing.elapsed !== null && <Box sx={{ display: { xs: 'none', sm: 'flex' }, flexDirection: 'column', alignItems: 'flex-end', flexShrink: 0 }}>
          <Typography component="span" sx={{ fontFamily: fontMono, fontSize: 32, lineHeight: '32px', fontWeight: 500, fontVariantNumeric: 'tabular-nums' }}>
            {timing.elapsed}<Box component="span" sx={{ fontSize: 14, color: 'text.secondary' }}>{timing.estimate !== null ? ` / ~${timing.estimate} min` : ' min'}</Box>
          </Typography>
          {timing.overBy !== null && <Typography variant="caption" color="text.secondary">{timing.overBy} min past the estimate</Typography>}
        </Box>}
      </Box>
      <Box>
        {timing.fraction !== null
          ? <LinearProgress variant="determinate" value={timing.fraction * 100} aria-label="Elapsed time against the estimate" sx={{ height: 8, borderRadius: 1, bgcolor: 'surface.track' }} />
          : timing.overBy !== null && <LinearProgress variant="indeterminate" color="inherit" aria-label="Running past the estimate" sx={{ height: 8, borderRadius: 1, color: 'text.disabled', bgcolor: 'surface.track' }} />}
        <Stack direction={{ xs: 'column', sm: 'row' }} columnGap={2} rowGap={0.5} justifyContent="space-between" sx={{ mt: 1.5, fontSize: 13, color: 'text.secondary' }}>
          {finishText(timing) && <Box component="span" sx={{ display: { xs: 'inline', sm: 'none' }, color: 'text.primary', fontSize: 14 }}>{finishText(timing)}</Box>}
          <Box component="span" sx={{ display: finishText(timing) ? { xs: 'none', sm: 'inline' } : 'inline' }}>{timingStart}{timingDetail && <Box component="span" sx={{ display: timing.elapsed !== null ? { xs: 'inline', sm: 'none' } : 'inline' }}> · {timingDetail}</Box>}</Box>
          <LogActivity job={job} heldFor={(now - status!.receivedAt) / 1000} />
        </Stack>
      </Box>
    </>}

    {job && <Stack direction="row" gap={1} flexWrap="wrap">
      {job.runner === 'pyhsl'
        ? <Button variant="outlined" component={Link} to="/pyhsl">Open run</Button>
        : <Button variant="outlined" component={Link} to="/logfile?section=hamilton">View run log</Button>}
    </Stack>}
  </Panel>;
}
