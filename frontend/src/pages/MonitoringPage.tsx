import { useId, useState } from 'react';
import { Alert, Box, Button, LinearProgress, Stack, Typography, useMediaQuery, type Theme } from '@mui/material';
import StatusChip from '../components/StatusChip';
import { fontMono, layout } from '../theme';
import { dayTime } from '../utils/displayTime';
import { EmptyRow, headerLink, ListRow, PageContent, PageGrid, PageHeader, Panel } from '../components/PageLayout';
import { canOpen } from '../components/navigation';
import { useAuth } from '../context/AuthContext';
import type { StatusTone } from '../theme';
import useMonitoring, { type DatabaseConnection } from '../hooks/useMonitoring';
import { useRobotStatusContext } from '../hooks/useRobotStatus';
import { usePyHslStatus } from '../hooks/usePyHslStatus';
import { InstrumentHealth } from '../components/overview/OverviewPanels';

/** One tile: a large reading with a bar; `usage` colours the bar as the share nears full. */
type Tile = { name: string; value: string; percent?: number | null; detail: string; usage?: boolean; state?: [string, StatusTone] | null };

/**
 * System status: the instrument strip (scheduler, storage, camera and the rest), then CPU, Memory, Disk and Live view as four tiles
 * (3 + 3 + 3 + 3), then Databases across the page, one line per connection.
 */
export default function MonitoringPage() {
  // This page owns one monitoring request cycle. Presentation below never starts polling.
  const { monitoringData, systemHealth, databases, streamingStatus, isLoading, error, refreshData } = useMonitoring();
  const { status } = useRobotStatusContext();
  const pyhsl = usePyHslStatus();
  const { user } = useAuth();
  // From md each tile has room for its detail in the header band; narrower, it goes under the value.
  const wide = useMediaQuery((theme: Theme) => theme.breakpoints.up('md'), { noSsr: true });
  const timestamp = systemHealth?.timestamp;
  const sessionCount = streamingStatus?.active_session_count;
  const sessionLimit = streamingStatus?.max_sessions;
  const sessionsKnown = Number.isInteger(sessionCount) && sessionCount! >= 0;
  const limitKnown = Number.isInteger(sessionLimit) && sessionLimit! > 0;
  const capacity = (used?: number, total?: number) => Number.isFinite(used) && Number.isFinite(total)
    ? `${used} / ${total} GB` : '';
  // An unknown share (first sample, unreadable process tree) shows a dash, never 0 %.
  const percent = (value?: number | null) => Number.isFinite(value) ? `${Math.round(value!)}%` : '—';
  const tiles: Tile[] = [
    { name: 'CPU', value: percent(systemHealth?.cpu_percent), percent: systemHealth?.cpu_percent, usage: true, detail: systemHealth ? `RobotControl ${percent(systemHealth.robotcontrol_cpu_percent)}` : '' },
    { name: 'Memory', value: percent(systemHealth?.memory_percent), percent: systemHealth?.memory_percent, usage: true, detail: capacity(systemHealth?.memory_used_gb, systemHealth?.memory_total_gb) },
    { name: 'Disk', value: percent(systemHealth?.disk_percent), percent: systemHealth?.disk_percent, usage: true, detail: capacity(systemHealth?.disk_used_gb, systemHealth?.disk_total_gb) },
    // Only a problem earns a chip; the slot count says the rest.
    sessionsKnown
      ? { name: 'Live view', value: limitKnown ? `${sessionCount} of ${sessionLimit}` : `${sessionCount}`, percent: limitKnown ? sessionCount! / sessionLimit! * 100 : null, detail: 'slots in use' }
      : { name: 'Live view', value: '—', detail: '', state: ['Unavailable', 'neutral'] },
  ];
  // After a failed read the last state stays, in neutral colour beside "Stale data".
  // A connection that is not reported as connected never counts as healthy.
  const connectionState = (connection: DatabaseConnection): [string, StatusTone] => connection.state === 'connected' ? ['Connected', error ? 'neutral' : 'completed']
    : connection.state === 'failed' ? ['Cannot connect', error ? 'neutral' : 'fault'] : ['Unknown', 'neutral'];
  const connections = databases ? [databases.built_in, ...(databases.connections ?? [])].filter((x): x is DatabaseConnection => Boolean(x)) : [];
  const failing = connections.filter(connection => connection.state === 'failed').length;
  const allKnown = Boolean(databases?.built_in && databases.connections) && connections.every(connection => ['connected', 'failed'].includes(connection.state));
  // Only a problem or an unknown state earns a summary chip; all connected needs none beyond the rows.
  const database: [string, StatusTone] | null = !databases ? ['Unavailable', 'neutral']
    : failing ? [`${failing} cannot connect`, error ? 'neutral' : 'fault']
    : allKnown ? null : ['Partly unknown', 'neutral'];
  return <PageContent variant="overview">
    <PageHeader title="System status" actions={<>
      {/* A good reading needs no chip ("Last reading" says when) and a routine poll shows the
          progress bar, so the header row only changes for a problem or before the first reading. */}
      {(error || !monitoringData) && <StatusChip tone={error ? 'attention' : 'neutral'} label={error ? monitoringData ? 'Stale data' : 'Unavailable' : isLoading ? 'Updating' : 'Unknown'} />}
      {timestamp && <Typography variant="caption" color="text.secondary">Last reading {dayTime(timestamp)}</Typography>}
      <Button variant="outlined" disabled={isLoading} onClick={() => void refreshData()}>Refresh</Button>
    </>} />
    {error && <Alert severity="warning" sx={{ mb: `${layout.gutter}px` }}>{error}{monitoringData ? ' · Last reading retained.' : ''}</Alert>}
    {isLoading && <LinearProgress aria-label="Updating monitoring" sx={{ mb: `${layout.gutter}px` }} />}
    <PageGrid>
      <InstrumentHealth status={status} pyhsl={pyhsl} />
      {/* Phones: the four tiles two by two (detail under the value), so Databases stays near the
          first screen; from md the wrapper disappears into the 12-column grid. */}
      <Box sx={{ display: { xs: 'grid', md: 'contents' }, gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: `${layout.gutter}px`, minWidth: 0 }}>
        {tiles.map(tile => <MetricTile key={tile.name} tile={tile} wide={wide} />)}
      </Box>
      <Panel title="Databases" span={12} inset={false} actions={<>
        {database && <StatusChip tone={database[1]} label={database[0]} />}
        {canOpen('/admin', user) && headerLink('/admin?section=settings', 'Settings')}
      </>}>
        {!databases ? <EmptyRow>Connection checks are unavailable.</EmptyRow>
          : <Box component="ul" sx={{ m: 0, p: 0, listStyle: 'none' }}>
            {connections.map(connection => <DatabaseRow key={connection.id} connection={connection} state={connectionState(connection)} />)}
            {databases.connections === null && <DatabaseRow connection={{ id: 'saved', name: 'Saved connections', access: '', uses: [], state: 'unknown',
              message: 'The saved connections could not be checked.' }} state={['Unknown', 'neutral']} />}
            {databases.connections?.length === 0 && <Box component="li"><EmptyRow>No saved connections.</EmptyRow></Box>}
          </Box>}
      </Panel>
    </PageGrid>
  </PageContent>;
}

function MetricTile({ tile, wide }: { tile: Tile; wide: boolean }) {
  const share = Number.isFinite(tile.percent) ? Math.max(0, Math.min(100, tile.percent!)) : null;
  // `gridColumn: auto` places the tile in the phone's two-by-two wrapper; from 900px the span applies.
  return <Panel title={tile.name} span={3} sx={{ gridColumn: 'auto' }} bodySx={{ px: { xs: 1.5, md: `${layout.inset}px` } }}
    actions={tile.state ? <StatusChip tone={tile.state[1]} label={tile.state[0]} />
      : wide && tile.detail && <Typography variant="caption" color="text.secondary" sx={{ fontFamily: fontMono }}>{tile.detail}</Typography>}>
    <Typography sx={{ fontFamily: fontMono, fontSize: { xs: 24, md: 32 }, lineHeight: { xs: '32px', md: '40px' }, fontWeight: 500, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{tile.value}</Typography>
    <LinearProgress aria-label={`${tile.name} usage`} variant="determinate" value={share ?? 0}
      color={tile.usage && share !== null && share > 90 ? 'error' : tile.usage && share !== null && share > 80 ? 'warning' : 'primary'}
      sx={{ mt: 1, height: 8, borderRadius: 1, bgcolor: 'surface.track', visibility: share !== null ? 'visible' : 'hidden' }} />
    {/* The narrow tile's copy uses the text font, so "RobotControl 9%" wraps at the space. */}
    {!wide && tile.detail && <Typography variant="caption" component="p" color="text.secondary" sx={{ mt: 1 }}>{tile.detail}</Typography>}
  </Panel>;
}

/**
 * One row per connection: its name with the server and database quietly under it, and its state.
 * A problem's full message is behind Details, so a failing connection stays one row until someone asks.
 */
function DatabaseRow({ connection, state: [label, tone] }: { connection: DatabaseConnection; state: [string, StatusTone] }) {
  const [open, setOpen] = useState(false);
  const messageId = useId();
  const target = [connection.server, connection.database].filter(Boolean).join(' · ');
  const problem = connection.state !== 'connected' ? connection.message : null;
  // Long names and server identifiers end in an ellipsis; the full text is their tooltip.
  return <Box component="li">
    <ListRow columns="minmax(0, 1fr) auto" sx={{ height: 'auto', minHeight: 52, py: 0.75 }}>
      <Box sx={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
        <Box component="span" title={connection.name} sx={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis' }}>{connection.name}</Box>
        {target && <Box component="span" title={target} sx={{ fontSize: 12, color: 'text.secondary', overflow: 'hidden', textOverflow: 'ellipsis' }}>{target}</Box>}
      </Box>
      <Stack direction="row" alignItems="center" justifyContent="flex-end" gap={1}>
        {problem && <Button size="small" aria-expanded={open} aria-controls={open ? messageId : undefined} onClick={() => setOpen(shown => !shown)}>Details</Button>}
        <StatusChip tone={tone} label={label} />
      </Stack>
    </ListRow>
    {problem && open && <Typography id={messageId} variant="caption" component="p" color={connection.state === 'failed' ? 'error' : 'text.secondary'}
      sx={{ m: 0, px: `${layout.inset}px`, py: 1, overflowWrap: 'anywhere', borderBottom: 1, borderColor: 'surface.rowLine' }}>{problem}</Typography>}
  </Box>;
}
