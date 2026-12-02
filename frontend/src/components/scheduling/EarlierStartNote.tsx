import { Box, Typography } from '@mui/material';
import { PanelLabel } from '../PageLayout';
import { EarlierStart } from '../../types/scheduling';
import { clockTime, dayTime } from '../../utils/displayTime';

// The scheduler's reason codes (scheduler_engine.py, earlier_start.py), in the words a person reads after "Not moved:".
const reasons: Record<string, string> = {
  already_early_enough: 'already starts by then',
  proposal_past: 'the proposed start had passed',
  booking_due: 'already due to start',
  already_picked: 'already queued or started',
  scheduler_hold: 'the scheduler was on hold',
  schedule_changed: 'the booking was being edited',
  match_changed: 'the booking was being edited',
  invalid_schedule: 'the booking needs review',
  protocol_changed: 'the protocol changed in PyHSL; save the booking again',
  validation_failed: 'PyHSL could not check the protocol',
  ambiguous_start: 'the proposed start falls in a clock change',
  no_match: 'no matching booking',
  multiple_matches: 'more than one matching booking',
};

/** Times on the same day as `reference` read as a clock time; others carry their day. */
const at = (value: string, reference = new Date()) => {
  const date = new Date(value);
  return date.toDateString() === reference.toDateString() ? clockTime(date) : dayTime(value);
};

function lines(request: EarlierStart): [string, string | null] {
  if (request.outcome === 'moved' && request.old_start && request.new_start) {
    const reference = new Date(request.new_start);
    return [`Moved earlier from ${at(request.old_start, reference)} to ${at(request.new_start, reference)}`, request.note];
  }
  if (request.outcome === 'unreadable') return ['Not moved: unreadable request', null];
  if (request.outcome === 'none') return ['No earlier start proposed', request.note];
  const proposed = request.start_time ? `Proposed start ${at(request.start_time)}` : null;
  return [`Not moved: ${reasons[request.reason] ?? request.reason}`, [request.note, proposed].filter(Boolean).join(' · ') || null];
}

export default function EarlierStartNote({ request }: { request: EarlierStart }) {
  const [main, detail] = lines(request);
  return <Box component="section" aria-label="Earlier start" data-outcome={request.outcome}
    sx={{ p: 2, borderBottom: 1, borderColor: 'surface.rowLine' }}>
    <PanelLabel component="p">From {request.source_protocol_name ?? 'a PyHSL run'} · {dayTime(request.recorded_at)}</PanelLabel>
    <Typography variant="body2" sx={{ fontWeight: 600, mt: 0.5 }}>{main}</Typography>
    {detail && <Typography variant="body2" color="text.secondary">{detail}</Typography>}
  </Box>;
}
