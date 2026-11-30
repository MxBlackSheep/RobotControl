import Details from '../Details';
import { useMemo, useState } from 'react';
import { Alert, Box, Button, LinearProgress, List, ListItemButton, Stack, TextField, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';
import { preparationState, SCHEDULE_MODE_LABELS, ScheduledExperiment } from '../../types/scheduling';
import StatusChip from '../StatusChip';
import ReviewReason from '../ReviewReason';
import { Panel } from '../PageLayout';
import { columnHeading, fontMono, layout, StatusTone } from '../../theme';
import { dayTime } from '../../utils/displayTime';

export function scheduleState(schedule: ScheduledExperiment): { label: string; tone: StatusTone } {
  // A stored record that fails its check never runs, whatever its other flags say.
  if (schedule.review_reason) return { label: 'Needs review', tone: 'attention' };
  if (schedule.recovery_required) return { label: 'Held', tone: 'attention' };
  if (schedule.archived) return { label: 'Archived', tone: 'neutral' };
  if (schedule.preparation_state && schedule.preparation_state !== 'ready') return preparationState[schedule.preparation_state];
  return schedule.is_active ? { label: 'Active', tone: 'completed' } : { label: 'Inactive', tone: 'neutral' };
}

/** What a schedule runs: a method path, or a PyHSL protocol ID. */
export const scheduleTarget = (schedule: Pick<ScheduledExperiment, 'runner' | 'protocol_id' | 'experiment_path'>) =>
  schedule.runner === 'pyhsl' ? schedule.protocol_id ?? '' : schedule.experiment_path;

export const repeatLabel = (schedule: ScheduledExperiment) => schedule.schedule_type === 'interval' && schedule.interval_hours
  ? `Every ${schedule.interval_hours} h` : schedule.schedule_type.charAt(0).toUpperCase() + schedule.schedule_type.slice(1);

type Filter = 'all' | 'active' | 'inactive' | 'recovery';
const filters: { value: Filter; label: string; match: (schedule: ScheduledExperiment) => boolean }[] = [
  { value: 'all', label: 'All', match: () => true },
  { value: 'active', label: 'Active', match: schedule => scheduleState(schedule).label === 'Active' },
  { value: 'inactive', label: 'Inactive', match: schedule => scheduleState(schedule).label === 'Inactive' },
  { value: 'recovery', label: 'Held', match: schedule => scheduleState(schedule).label === 'Held' },
];

// Wide enough for the table columns; narrower panels stack each row.
const table = '@container schedules (min-width: 640px)';
// Date columns hold the longest dayTime ("13 Jan 2027 09:00", ~122px in the mono font) on one line.
const columns = 'minmax(0, 2.2fr) minmax(90px, 0.8fr) minmax(128px, 1fr) minmax(128px, 1fr) 160px';

/** Schedules and Archived share this list; Archived holds one state, so it has no status filter. */
export default function ScheduleCollection({ title, statusFilter, schedules, selected, onSelect, onRefresh, loading, error }: {
  title: string; statusFilter: boolean; schedules: ScheduledExperiment[]; selected: ScheduledExperiment | null;
  onSelect: (schedule: ScheduledExperiment) => void; onRefresh: () => void; loading: boolean; error: string | null;
}) {
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState('next');
  const [filter, setFilter] = useState<Filter>('all');
  const searched = useMemo(() => schedules.filter(schedule =>
    `${schedule.experiment_name} ${scheduleTarget(schedule)}`.toLowerCase().includes(query.toLowerCase())), [schedules, query]);
  const visible = useMemo(() => searched.filter(statusFilter ? filters.find(item => item.value === filter)!.match : () => true)
    .sort((a, b) => sort === 'name' ? a.experiment_name.localeCompare(b.experiment_name)
      : (a.next_run || '9999').localeCompare(b.next_run || '9999')), [searched, statusFilter, filter, sort]);
  const muted = { color: 'text.secondary', fontSize: 13 };
  // Fills the workspace column: header band, toolbar, column headings, then a scrolling table.
  return <Box data-testid="schedule-collection" sx={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column', containerType: 'inline-size', containerName: 'schedules' }}>
    <Panel title={title} fill inset={false} sx={{ flex: 1 }} bodySx={{ display: 'flex', flexDirection: 'column' }}
      actions={<Button size="small" onClick={onRefresh} disabled={loading}>Refresh</Button>}>
      <Stack direction="row" alignItems="center" flexWrap="wrap" gap={1} sx={{ px: 2, py: 1.5, borderBottom: 1, borderColor: 'surface.rowLine' }}>
        <TextField size="small" label="Search schedules" value={query} onChange={event => setQuery(event.target.value)} sx={{ flex: '1 1 180px', minWidth: 0, maxWidth: 320 }} />
        {statusFilter && <ToggleButtonGroup size="small" exclusive value={filter} onChange={(_, value) => value && setFilter(value)} aria-label="Filter by status" sx={{ flexWrap: 'wrap' }}>
          {filters.map(item => <ToggleButton key={item.value} value={item.value} sx={{ gap: 0.75 }}>
            {item.label}<Box component="span" sx={{ color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>{searched.filter(item.match).length}</Box>
          </ToggleButton>)}
        </ToggleButtonGroup>}
        <TextField select SelectProps={{ native: true }} label="Sort schedules" size="small" value={sort} onChange={event => setSort(event.target.value)} sx={{ width: 128 }}>
          <option value="next">Next run</option><option value="name">Name</option>
        </TextField>
      </Stack>
      {loading && <LinearProgress aria-label="Loading schedules" />}
      {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
      <Box aria-hidden sx={{ display: 'none', [table]: { display: 'grid' }, gridTemplateColumns: columns, columnGap: 2, alignItems: 'center', height: layout.row, flexShrink: 0, px: 2,
        borderBottom: 1, borderColor: 'surface.rowLine', ...columnHeading }}>
        <span>Schedule</span><span>Repeats</span><span>Next run</span><span>Last run</span><span>Status</span>
      </Box>
      <List aria-label={`${title} (${visible.length})`} disablePadding sx={{ overflow: 'auto', flex: 1, minHeight: 0 }}>
        {visible.map(schedule => {
          const state = scheduleState(schedule);
          // A record under review never runs, whatever time it holds.
          const preparationBlocked = schedule.preparation_state && schedule.preparation_state !== 'ready';
          const nextRun = schedule.review_reason || preparationBlocked ? null : schedule.next_run;
          const current = selected?.schedule_id === schedule.schedule_id;
          return <Box component="li" key={schedule.schedule_id}>
          <ListItemButton
            aria-label={`Open ${schedule.experiment_name}`} aria-current={current ? 'true' : undefined}
            selected={current} onClick={() => onSelect(schedule)}
            sx={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', [table]: { gridTemplateColumns: columns },
              columnGap: 2, rowGap: 0.25, alignItems: 'center', minHeight: 56, borderBottom: 1, borderColor: 'surface.rowLine', py: 1, px: 2 }}>
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontSize: 13, lineHeight: '20px', fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{schedule.experiment_name}</Typography>
              {schedule.review_reason
                ? <ReviewReason reason={schedule.review_reason} />
                : <Typography sx={{ fontFamily: fontMono, fontSize: 12, lineHeight: '16px', color: 'text.secondary', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{scheduleTarget(schedule).split(/[\\/]/).pop()}</Typography>}
              {!schedule.is_active && schedule.inactive_reason && <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
                {schedule.inactive_reason}
              </Typography>}
              {preparationBlocked && <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
                The next run will not start. {schedule.preparation_review_reason ?? preparationState[schedule.preparation_state!].label}
              </Typography>}
              <Typography sx={{ ...muted, mt: 0.5, [table]: { display: 'none' } }}>
                {nextRun ? `Next ${dayTime(nextRun)}` : 'No next run'} · {repeatLabel(schedule)}
              </Typography>
            </Box>
            <Typography sx={{ ...muted, display: 'none', [table]: { display: 'block' } }}>{repeatLabel(schedule)}</Typography>
            <Typography sx={{ ...muted, display: 'none', [table]: { display: 'block' }, fontFamily: fontMono, fontSize: 12, color: 'text.primary' }}>{nextRun ? dayTime(nextRun) : '—'}</Typography>
            <Typography sx={{ ...muted, display: 'none', [table]: { display: 'block' }, fontFamily: fontMono, fontSize: 12 }}>{schedule.last_run ? dayTime(schedule.last_run) : '—'}</Typography>
            <Stack direction="row" flexWrap="wrap" gap={0.5} sx={{ gridRow: { xs: 1 }, gridColumn: { xs: 2 }, [table]: { gridRow: 'auto', gridColumn: 'auto' } }}>
              <StatusChip tone={state.tone} label={state.label} />
              {preparationBlocked && state.label !== preparationState[schedule.preparation_state!].label
                && <StatusChip {...preparationState[schedule.preparation_state!]} />}
              {schedule.mode !== 'real' && <StatusChip tone="neutral" label={SCHEDULE_MODE_LABELS[schedule.mode]} />}
            </Stack>
          </ListItemButton>
          <Box sx={{ px: 2, pb: 1 }}><Details>{scheduleTarget(schedule)}</Details></Box>
          </Box>;
        })}
        {!visible.length && !loading && <Typography variant="body2" sx={{ p: 2, color: 'text.secondary' }}>No schedules found.</Typography>}
      </List>
    </Panel>
  </Box>;
}
