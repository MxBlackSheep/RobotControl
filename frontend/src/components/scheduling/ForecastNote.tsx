import { Box, Typography } from '@mui/material';
import { PanelLabel } from '../PageLayout';
import { ScheduleForecast } from '../../types/scheduling';
import { clockTime, dayTime } from '../../utils/displayTime';

// The scheduler's reason codes (scheduler_engine.py _apply_forecast, forecast.py), in the words a person reads.
const reasons: Record<string, string> = {
  not_enough_readings: 'not enough readings',
  no_growth: 'no growth',
  already_early_enough: 'already early enough',
  proposal_past: 'the proposed start had passed',
  booking_due: 'the booking was already due',
  already_picked: 'the run was already picked',
  scheduler_hold: 'the scheduler was on hold',
  schedule_changed: 'the booking was changed at the same time',
  match_changed: 'the booking was changed at the same time',
  invalid_schedule: 'the booking needs review',
  protocol_changed: 'the protocol changed in PyHSL; save the booking again',
  validation_failed: 'PyHSL could not check the protocol',
  ambiguous_start: 'the proposed start falls in a clock change',
  multiple_matches: 'more than one matching booking',
};

/** Times on the same day as `reference` read as a clock time; others carry their day. */
const at = (value: string, reference = new Date()) => {
  const date = new Date(value);
  return date.toDateString() === reference.toDateString() ? clockTime(date) : dayTime(value);
};

function lines(forecast: ScheduleForecast): [string, string | null] {
  const reaches = forecast.well && forecast.predicted_at && forecast.target_od != null
    ? `Well ${forecast.well} reaches OD ${forecast.target_od} at ${at(forecast.predicted_at)}` : null;
  if (forecast.outcome === 'moved' && forecast.old_start && forecast.new_start) {
    const reference = new Date(forecast.new_start);
    return [`Moved earlier from ${at(forecast.old_start, reference)} to ${at(forecast.new_start, reference)}`, reaches];
  }
  if (forecast.outcome === 'unreadable') return ['Not moved: the forecast could not be read', null];
  if (forecast.reason === 'beyond_window') return [`Not moved: beyond the ${forecast.window_hours} h window`, reaches];
  const proposed = forecast.proposed_start ? `Proposed start ${at(forecast.proposed_start)}` : null;
  return [`Not moved: ${reasons[forecast.reason ?? ''] ?? forecast.reason ?? 'no reason recorded'}`,
    [reaches, proposed].filter(Boolean).join('. ') || null];
}

export default function ForecastNote({ forecast }: { forecast: ScheduleForecast }) {
  const [main, detail] = lines(forecast);
  return <Box component="section" aria-label="Forecast" data-outcome={forecast.outcome}
    sx={{ p: 2, borderBottom: 1, borderColor: 'surface.rowLine' }}>
    <PanelLabel component="p">Forecast · {dayTime(forecast.recorded_at)}</PanelLabel>
    <Typography variant="body2" sx={{ fontWeight: 600, mt: 0.5 }}>{main}</Typography>
    {detail && <Typography variant="body2" color="text.secondary">{detail}</Typography>}
  </Box>;
}
