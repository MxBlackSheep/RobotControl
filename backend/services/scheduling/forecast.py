"""Cham-FL terminal result contract and the fields retained by scheduling."""
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


class ResultFields(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)


def offset_time(value):
    if value is not None:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError('Missing UTC offset')
        parsed.astimezone()  # Must be representable on the scheduler clock.
    return value


Identifier = Annotated[int, Field(gt=0, le=2**63 - 1)]
Text = Annotated[str, StringConstraints(min_length=1)]


class Plate(ResultFields):
    plate_id: Identifier
    barcode: Text
    cytomat_slot: int


class Forecast(ResultFields):
    status: Literal['forecast', 'none']
    reason: Literal['not_enough_readings', 'no_growth', 'beyond_window'] | None
    target_od: float
    window_hours: float
    round_minutes: int
    well: Text | None
    culture_id: Identifier | None
    points: Annotated[int, Field(ge=2, le=3)] | None
    growth_rate_per_hour: float | None
    last_od: float | None
    last_read_at: str | None
    predicted_at: str | None
    proposed_start: str | None

    _times = field_validator('last_read_at', 'predicted_at', 'proposed_start')(offset_time)

    @model_validator(mode='after')
    def check_status(self):
        proposed = self.status == 'forecast'
        if proposed != (self.reason is None) or proposed != (self.proposed_start is not None):
            raise ValueError('Inconsistent forecast status')
        has_culture = proposed or self.reason == 'beyond_window'
        for value in (self.well, self.culture_id, self.points, self.growth_rate_per_hour,
                      self.last_od, self.last_read_at, self.predicted_at):
            if has_culture != (value is not None):
                raise ValueError('Inconsistent culture fields')
        return self


class ProtocolResult(ResultFields):
    experiment_id: Identifier
    plate: Plate
    read_at: str
    readings_saved: int
    forecast: Forecast

    _time = field_validator('read_at')(offset_time)


def forecast_record(run):
    config = run.get('configuration')
    config = config if isinstance(config, dict) else {}
    parameters = config.get('parameters')
    experiment = parameters.get('experiment_id') if isinstance(parameters, dict) else None
    mode = config.get('mode')
    row = dict(source_run_id=run['run_id'], mode=mode if mode in ('simulation', 'test', 'real') else None,
               experiment_id=experiment if type(experiment) is int and 0 < experiment < 2**63 else None,
               outcome='unreadable', reason='invalid_result')
    try:
        result = ProtocolResult.model_validate(run.get('protocol_result'))
    except (ValueError, OverflowError, OSError):
        return row
    if row['experiment_id'] != result.experiment_id:
        row['reason'] = 'experiment_mismatch'
    elif row['mode'] is None:
        row['reason'] = 'invalid_mode'
    else:
        forecast = result.forecast
        row.update(forecast.model_dump(include={'target_od', 'window_hours', 'well', 'culture_id', 'points',
                                                'growth_rate_per_hour', 'predicted_at', 'proposed_start'}))
        row.update(outcome='none' if forecast.status == 'none' else 'not_moved', reason=forecast.reason)
    return row
