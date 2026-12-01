"""The optional booking request in a completed protocol result."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator


class EarlierStart(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)

    protocol_id: str = Field(min_length=1)
    parameters: dict[str, JsonValue] = Field(min_length=1)
    start_time: str | None
    note: str = Field(default='', max_length=200)

    @field_validator('note')
    @classmethod
    def single_line(cls, value):
        if value and value.splitlines() != [value]:
            raise ValueError('Expected a single line')
        return value

    @field_validator('start_time')
    @classmethod
    def offset_time(cls, value):
        if value is not None:
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() is None:
                raise ValueError('Missing UTC offset')
            parsed.astimezone()  # Must be representable on the scheduler clock.
            return parsed.isoformat()
        return value


def earlier_start_record(run, field):
    config = run.get('configuration')
    mode = config.get('mode') if isinstance(config, dict) else None
    protocol = config.get('protocol') if isinstance(config, dict) else None
    source_name = protocol.get('name') if isinstance(protocol, dict) else None
    if not isinstance(source_name, str) or not source_name:
        source_id = run.get('protocol')
        source_name = source_id if isinstance(source_id, str) and source_id else None
    valid_mode = mode in ('simulation', 'test', 'real')
    row = dict(source_run_id=run['run_id'], source_protocol_name=source_name, mode=mode if valid_mode else None,
               outcome='unreadable', reason='invalid_result')
    try:
        request = EarlierStart.model_validate(field)
    except (ValueError, OverflowError, OSError):
        return row, {}
    row.update(protocol_id=request.protocol_id, start_time=request.start_time, note=request.note or None)
    if not valid_mode:
        row['reason'] = 'invalid_mode'
    elif request.start_time is None:
        row.update(outcome='none', reason='no_proposal')
    else:
        row.update(outcome='not_moved', reason=None)
    return row, request.parameters


def equal_json(left, right):
    """Compare JSON values recursively. Python treats booleans as numbers."""
    if isinstance(left, dict):
        return (isinstance(right, dict) and left.keys() == right.keys()
                and all(equal_json(value, right[key]) for key, value in left.items()))
    if isinstance(left, list):
        return (isinstance(right, list) and len(left) == len(right)
                and all(equal_json(a, b) for a, b in zip(left, right)))
    return isinstance(left, bool) == isinstance(right, bool) and left == right
