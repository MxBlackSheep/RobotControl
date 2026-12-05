import { Button, Stack, Typography } from '@mui/material';
import { Link } from 'react-router-dom';
import StatusChip from '../StatusChip';
import { DetailTitle, Panel, type Span } from '../PageLayout';
import { fontMono } from '../../theme';
import { deckNotClear, type PyHslStatus } from '../../hooks/usePyHslStatus';

const label = (text: string) => text.charAt(0).toUpperCase() + text.slice(1).replace(/_/g, ' ');

/** Shown only while Run Control has something to report: an active run, a deck that is not clear or an unknown state. */
export default function PyHslPanel({ status, span, canOpen }: { status: PyHslStatus | null; span?: Span; canOpen?: boolean }) {
  if (!status) return null;
  const notClear = deckNotClear(status);
  // A scheduled run is already in Now running; this panel is for runs a person started.
  const run = status.run?.origin === 'machine' ? null : status.run;
  if (!run && !notClear && status.state !== 'unknown') return null;
  return <Panel title="PyHSL" span={span} tone={notClear ? 'attention' : undefined}
    headerExtra={run ? <StatusChip tone="running" label={label(run.status)} />
      : notClear ? <StatusChip tone="attention" label="Deck not clear" />
      : <StatusChip tone="neutral" label="Unknown" />}
    bodySx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
    {run && <>
      <DetailTitle component="p">{run.protocol}</DetailTitle>
      <Stack direction="row" columnGap={2} flexWrap="wrap" sx={{ fontFamily: fontMono, fontSize: 12, color: 'text.secondary' }}>
        {run.mode && <span>{label(run.mode)}</span>}
        {typeof run.completed_count === 'number' && <span>{run.completed_count} done</span>}
        {run.origin === 'machine' && <span>Scheduled</span>}
      </Stack>
      {(run.error_summary || run.error) && <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{run.error_summary || run.error}</Typography>}
      {canOpen && <Button variant="outlined" component={Link} to={`/pyhsl?run=${run.run_id}`} sx={{ alignSelf: 'flex-start' }}>Open run</Button>}
    </>}
    {notClear && <Typography variant="body2">Check the deck, then confirm it is clear in Run Control on the workstation.</Typography>}
    {!run && !notClear && <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{status.reason}</Typography>}
  </Panel>;
}
