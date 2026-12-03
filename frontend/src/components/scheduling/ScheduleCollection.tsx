import { useMemo, useState } from 'react';
import { Alert, Box, LinearProgress, List, ListItemButton, Stack, TextField, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';
import { preparationState, SCHEDULE_MODE_LABELS, ScheduledExperiment } from '../../types/scheduling';
import StatusChip from '../StatusChip';
import { targetLine, usePyHslCatalogue } from './runTarget';
import { EmptyRow, Panel } from '../PageLayout';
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

type Filter = 'all' | 'active' | 'inactive' | 'recovery' | 'archived';
// Archived schedules come from their own list; the other filters narrow the current ones.
const filters: { value: Filter; label: string; match: (schedule: ScheduledExperiment) => boolean }[] = [
  { value: 'all', label: 'All', match: () => true },
  { value: 'active', label: 'Active', match: schedule => scheduleState(schedule).label === 'Active' },
  { value: 'inactive', label: 'Inactive', match: schedule => scheduleState(schedule).label === 'Inactive' },
  { value: 'recovery', label: 'Held', match: schedule => scheduleState(schedule).label === 'Held' },
  { value: 'archived', label: 'Archived', match: () => true },
];

// Wide enough for the table columns; narrower panels stack each row. Beside an open detail (8 of 12
// columns at 1280 and 1536 wide screens) Last run, the lowest-priority column, hides.
const table = '@container schedules (min-width: 640px)';
const full = '@container schedules (min-width: 900px)';
// Date columns hold the longest dayTime ("13 Jan 2027 09:00", ~122px in the mono font) on one line.
const columns = 'minmax(0, 1.3fr) minmax(0, 1.7fr) minmax(80px, 0.6fr) minmax(128px, 0.9fr) 160px';
const fullColumns = 'minmax(0, 1.3fr) minmax(0, 1.7fr) minmax(80px, 0.6fr) minmax(128px, 0.9fr) minmax(128px, 0.9fr) 160px';
const wideOnly = { display: 'none', [table]: { display: 'block' } };
const fullOnly = { display: 'none', [full]: { display: 'block' } };
const oneLine = { minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const;

/** The schedule list: one line per schedule; opening a row shows its details beside the list. */
export default function ScheduleCollection({ schedules, archived, selected, onSelect, loading, error }: {
  schedules: ScheduledExperiment[]; archived: ScheduledExperiment[]; selected: ScheduledExperiment | null;
  onSelect: (schedule: ScheduledExperiment) => void; loading: boolean; error: string | null;
}) {
  const protocols = usePyHslCatalogue();
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState('next');
  const [filter, setFilter] = useState<Filter>('all');
  const search = (list: ScheduledExperiment[]) => list.filter(schedule =>
    `${schedule.experiment_name} ${scheduleTarget(schedule)}`.toLowerCase().includes(query.toLowerCase()));
  const searched = useMemo(() => search(schedules), [schedules, query]);
  const searchedArchived = useMemo(() => search(archived), [archived, query]);
  const count = (item: typeof filters[number]) => item.value === 'archived' ? searchedArchived.length : searched.filter(item.match).length;
  const visible = useMemo(() => (filter === 'archived' ? searchedArchived : searched.filter(filters.find(item => item.value === filter)!.match))
    .sort((a, b) => sort === 'name' ? a.experiment_name.localeCompare(b.experiment_name)
      : (a.next_run || '9999').localeCompare(b.next_run || '9999')), [searched, searchedArchived, filter, sort]);
  const muted = { color: 'text.secondary', fontSize: 13 };
  // As tall as its rows up to the screen bottom: header band, toolbar and column headings stay, the rows scroll.
  return <Box data-testid="schedule-collection" sx={{ minHeight: 0, display: 'flex', flexDirection: 'column', containerType: 'inline-size', containerName: 'schedules' }}>
    <Panel title="Schedules" bounded inset={false} bodySx={{ display: 'flex', flexDirection: 'column' }}>
      <Stack direction="row" alignItems="center" flexWrap="wrap" gap={1} sx={{ px: 2, py: 1.5, borderBottom: 1, borderColor: 'surface.rowLine' }}>
        <TextField size="small" label="Search schedules" value={query} onChange={event => setQuery(event.target.value)} sx={{ flex: '1 1 180px', minWidth: 0, maxWidth: 320 }} />
        <ToggleButtonGroup size="small" exclusive value={filter} onChange={(_, value) => value && setFilter(value)} aria-label="Filter by status" sx={{ flexWrap: 'wrap' }}>
          {filters.map(item => <ToggleButton key={item.value} value={item.value} sx={{ gap: 0.75 }}>
            {item.label}<Box component="span" sx={{ color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>{count(item)}</Box>
          </ToggleButton>)}
        </ToggleButtonGroup>
        <TextField select SelectProps={{ native: true }} label="Sort schedules" size="small" value={sort} onChange={event => setSort(event.target.value)} sx={{ width: 128 }}>
          <option value="next">Next run</option><option value="name">Name</option>
        </TextField>
      </Stack>
      {loading && <LinearProgress aria-label="Loading schedules" />}
      {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
      <Box aria-hidden sx={{ display: 'none', [table]: { display: 'grid' }, [full]: { gridTemplateColumns: fullColumns }, gridTemplateColumns: columns, columnGap: 2, alignItems: 'center', height: layout.row, flexShrink: 0, px: 2,
        borderBottom: 1, borderColor: 'surface.rowLine', ...columnHeading }}>
        <span>Schedule</span><span>Runs</span><span>Repeats</span><span>Next run</span><Box component="span" sx={fullOnly}>Last run</Box><span>Status</span>
      </Box>
      <List aria-label={`Schedules (${visible.length})`} disablePadding sx={{ overflow: 'auto', flex: 1, minHeight: 0 }}>
        {visible.map(schedule => {
          const state = scheduleState(schedule);
          // A record under review never runs, whatever time it holds.
          const preparationBlocked = schedule.preparation_state && schedule.preparation_state !== 'ready';
          const nextRun = schedule.review_reason || preparationBlocked ? null : schedule.next_run;
          const current = selected?.schedule_id === schedule.schedule_id;
          // Why it will not run replaces what it runs; the full path is the line's tooltip and in the opened details.
          const problem = schedule.review_reason
            ?? (!schedule.is_active && schedule.inactive_reason ? schedule.inactive_reason : null)
            ?? (preparationBlocked ? `The next run will not start. ${schedule.preparation_review_reason ?? preparationState[schedule.preparation_state!].label}` : null);
          return <Box component="li" key={schedule.schedule_id}>
          <ListItemButton
            aria-label={`Open ${schedule.experiment_name}`} aria-current={current ? 'true' : undefined}
            selected={current} onClick={() => onSelect(schedule)}
            sx={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', [table]: { gridTemplateColumns: columns, py: 0.5 }, [full]: { gridTemplateColumns: fullColumns },
              columnGap: 2, rowGap: 0.25, alignItems: 'center', minHeight: layout.row, borderBottom: 1, borderColor: 'surface.rowLine', py: 1, px: 2 }}>
            <Typography sx={{ ...oneLine, fontSize: 13, lineHeight: '20px', fontWeight: 500 }}>{schedule.experiment_name}</Typography>
            {problem
              ? <Typography title={problem} sx={{ ...oneLine, gridColumn: { xs: 1 }, [table]: { gridColumn: 'auto' }, fontSize: 12, lineHeight: '16px', color: theme => theme.palette.tone.attention.fg }}>{problem}</Typography>
              : <Typography title={scheduleTarget(schedule)} sx={{ ...oneLine, gridColumn: { xs: 1 }, [table]: { gridColumn: 'auto' }, width: 'fit-content', maxWidth: '100%',
                fontFamily: fontMono, fontSize: 12, lineHeight: '16px', color: 'text.secondary' }}>{targetLine(schedule, protocols)}</Typography>}
            <Typography sx={{ ...muted, gridColumn: { xs: 1 }, [table]: { display: 'none' } }}>
              {nextRun ? `Next ${dayTime(nextRun)}` : 'No next run'} · {repeatLabel(schedule)}
            </Typography>
            <Typography sx={{ ...muted, ...wideOnly }}>{repeatLabel(schedule)}</Typography>
            <Typography sx={{ ...muted, ...wideOnly, fontFamily: fontMono, fontSize: 12, color: 'text.primary' }}>{nextRun ? dayTime(nextRun) : '—'}</Typography>
            <Typography sx={{ ...muted, ...fullOnly, fontFamily: fontMono, fontSize: 12 }}>{schedule.last_run ? dayTime(schedule.last_run) : '—'}</Typography>
            <Stack direction="row" flexWrap="wrap" gap={0.5} sx={{ gridRow: { xs: 1 }, gridColumn: { xs: 2 }, [table]: { gridRow: 'auto', gridColumn: 'auto' } }}>
              <StatusChip tone={state.tone} label={state.label} />
              {preparationBlocked && state.label !== preparationState[schedule.preparation_state!].label
                && <StatusChip {...preparationState[schedule.preparation_state!]} />}
              {schedule.mode !== 'real' && <StatusChip tone="neutral" label={SCHEDULE_MODE_LABELS[schedule.mode]} />}
            </Stack>
          </ListItemButton>
          </Box>;
        })}
        {!visible.length && !loading && <EmptyRow>No schedules found.</EmptyRow>}
      </List>
    </Panel>
  </Box>;
}
