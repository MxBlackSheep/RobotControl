import { Link as MuiLink } from '@mui/material';
import { Link as RouterLink } from 'react-router-dom';
import { pyhslFullError, pyhslRunId } from '../hooks/usePyHslStatus';
import PyHslFullError from './PyHslFullError';
import React, { useState, useMemo } from 'react';
import {
  Box,
  Typography,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Chip,
  LinearProgress,
  Select,
  MenuItem,
  FormControl,
  InputLabel,
  Stack,
  TextField,
  Switch,
  FormControlLabel
} from '@mui/material';
import { schedulingAPI } from '../services/schedulingApi';
import { useSerialPolling } from '../hooks/useSerialPolling';
import StatusDialog from './StatusDialog';
import StatusChip from './StatusChip';
import { dayTime } from '../utils/displayTime';
import InspectionWorkspace from './InspectionWorkspace';
import { DetailTitle, EmptyRow, headerLink, ListRow, Panel } from './PageLayout';
import { columnHeading, fontMono, layout } from '../theme';
import { executionTone } from './scheduling/executionStatus';
import { runTime, targetLine, usePyHslCatalogue } from './scheduling/runTarget';
import DetailClose, { closeOnEscape } from './DetailClose';

interface ExecutionHistoryProps {
  active?: boolean;
  /** Raised by the page's Refresh: each new value reads the history again. */
  version?: number;
}

interface ExecutionRecord {
  execution_id: string;
  pyhslRun?: string | null;
  pyhslError?: string | null;
  schedule_id: string;
  experiment_name: string;
  experiment_name_snapshot?: string | null;
  experiment_path?: string | null;
  runner?: string | null;
  protocol_id?: string | null;
  parameters?: Record<string, unknown>;
  status: string;
  status_display?: string;
  start_time?: string | null;
  /** When the run was due; a run cancelled before it started has no start time. */
  due_time?: string | null;
  /** Who cancelled the run before it started. */
  cancelled_by?: string | null;
  end_time?: string | null;
  duration_minutes?: number | null;
  calculated_duration_minutes?: number | null;
  duration_seconds?: number | null;
  error_message?: string | null;
  retry_count: number;
  created_at?: string | null;
  updated_at?: string | null;
  archived_at?: string | null;
}

type FilterOption = { label: string; value: string };

export const ExecutionHistory: React.FC<ExecutionHistoryProps> = ({
  active = true,
  version = 0,
}) => {
  const [executions, setExecutions] = useState<ExecutionRecord[]>([]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [limit, setLimit] = useState(50);
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [experimentFilter, setExperimentFilter] = useState<string>('all');
  const [methodFilter, setMethodFilter] = useState<string>('all');
  const [executionFilter, setExecutionFilter] = useState<string>('all');
  const [search, setSearch] = useState<string>('');
  const protocols = usePyHslCatalogue();

  const fetchHistory = async (signal: AbortSignal) => {
      const { data } = await schedulingAPI.getExecutionHistory(undefined, limit, signal);
      if (!data.success) throw new Error(data.message || 'Failed to load execution history');
      const historyData = data.data ?? [];
      const normalised = Array.isArray(historyData) ? historyData.map((record) => {
        const snapshotName =
          (typeof record.experiment_name_snapshot === 'string' && record.experiment_name_snapshot.trim()) || null;
        const responseName =
          (typeof record.experiment_name === 'string' && record.experiment_name.trim()) || null;
        const execution: ExecutionRecord = {
          execution_id: record.execution_id,
          pyhslRun: pyhslRunId(record),
          pyhslError: pyhslFullError(record),
          schedule_id: record.schedule_id,
          experiment_name: snapshotName || responseName || 'Archived Schedule',
          experiment_name_snapshot: snapshotName,
          experiment_path: record.experiment_path,
          runner: record.runner,
          protocol_id: record.protocol_id,
          parameters: record.parameters,
          status: record.status,
          status_display: record.status_display || record.status_formatted,
          start_time: record.start_time,
          due_time: record.due_time,
          cancelled_by: record.cancelled_by,
          end_time: record.end_time,
          duration_minutes: record.duration_minutes,
          calculated_duration_minutes: record.calculated_duration_minutes,
          duration_seconds: record.duration_seconds,
          error_message: record.error_message,
          retry_count: record.retry_count ?? 0,
          created_at: record.created_at,
          updated_at: record.updated_at,
          archived_at: record.archived_at,
        };
        return execution;
      }) : [];

      return normalised;
  };
  const polling = useSerialPolling({
    request: fetchHistory, onSuccess: setExecutions, identity: `${limit}:${version}`,
    interval: autoRefresh ? 30000 : 0, enabled: active,
  });
  const loadExecutionHistory = polling.refresh;
  const loading = polling.pending;
  const error = polling.error;

  const formatDateTime = (dateString?: string | null) => {
    if (!dateString) {
      return 'N/A';
    }
    const date = new Date(dateString);
    if (Number.isNaN(date.getTime())) {
      return 'N/A';
    }
    return dayTime(dateString);
  };

  const experimentOptions: FilterOption[] = useMemo(() => {
    const unique = new Map<string, { name: string }>();
    executions.forEach((execution) => {
      if (!execution.schedule_id) {
        return;
      }
      if (!unique.has(execution.schedule_id)) {
        unique.set(execution.schedule_id, { name: execution.experiment_name });
      }
    });

    return [
      { label: 'All schedules', value: 'all' },
      ...Array.from(unique.entries()).map(([scheduleId, meta]) => {
        const safeName = (meta.name || 'Untitled').trim();
        const shortId = scheduleId ? scheduleId.substring(0, 8) : 'unknown';
        return {
          value: scheduleId,
          label: `${safeName} Â· ${shortId}`,
        };
      }),
    ];
  }, [executions]);

  const methodOptions: FilterOption[] = useMemo(() => {
    const extractMethod = (path?: string | null): string | null => {
      if (!path) return null;
      const segments = path.split(/[\\/]/);
      const tail = segments[segments.length - 1];
      if (!tail) return null;
      return tail.replace(/\.[^.]+$/, '');
    };

    const unique = new Set<string>();
    executions.forEach((execution) => {
      const method = extractMethod(execution.experiment_path);
      if (method) {
        unique.add(method);
      }
    });

    return [
      { label: 'All methods and protocols', value: 'all' },
      ...Array.from(unique).sort().map((value) => ({ label: value, value })),
    ];
  }, [executions]);

  const executionOptions: FilterOption[] = useMemo(() => {
    return [
      { label: 'All executions', value: 'all' },
      ...executions.slice(0, 200).map((execution) => ({
        label: execution.execution_id,
        value: execution.execution_id,
      })),
    ];
  }, [executions]);

  const filteredExecutions = useMemo(() => {
    return executions.filter((execution) => {
      if (experimentFilter !== 'all' && execution.schedule_id !== experimentFilter) {
        return false;
      }

      if (methodFilter !== 'all') {
        const path = execution.experiment_path || '';
        const normalizedPath = path.toLowerCase();
        if (!normalizedPath.includes(methodFilter.toLowerCase())) {
          return false;
        }
      }

      if (executionFilter !== 'all' && execution.execution_id !== executionFilter) {
        return false;
      }

      if (search.trim()) {
        const haystack = [
          execution.execution_id,
          execution.experiment_name,
          execution.experiment_path,
          execution.status_display || execution.status,
        ]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();

        if (!haystack.includes(search.trim().toLowerCase())) {
          return false;
        }
      }

      return true;
    });
  }, [executions, experimentFilter, methodFilter, executionFilter, search]);

  const formatDurationDisplay = (execution: ExecutionRecord) => {
    const { duration_minutes, calculated_duration_minutes, duration_seconds } = execution;
    if (duration_seconds && duration_seconds > 0) {
      return `${Math.round(duration_seconds)} s`;
    }

    const minutes = calculated_duration_minutes ?? duration_minutes ?? null;
    if (minutes === null || minutes === undefined || Number.isNaN(minutes)) {
      return 'N/A';
    }

    if (minutes >= 60) {
      const hours = Math.floor(minutes / 60);
      const mins = Math.round(minutes % 60);
      if (mins === 0) {
        return `${hours} h`;
      }
      return `${hours} h ${mins} min`;
    }

    if (minutes >= 1) {
      return `${Math.round(minutes)} min`;
    }

    const secondsFromMinutes = Math.round(minutes * 60);
    if (secondsFromMinutes > 0) {
      return `${secondsFromMinutes} s`;
    }

    if (execution.start_time && execution.end_time) {
      const start = new Date(execution.start_time).getTime();
      const end = new Date(execution.end_time).getTime();
      if (!Number.isNaN(start) && !Number.isNaN(end) && end > start) {
        const durationSeconds = Math.round((end - start) / 1000);
        if (durationSeconds >= 60) {
          const mins = Math.floor(durationSeconds / 60);
          const secs = durationSeconds % 60;
          if (mins >= 60) {
            const hours = Math.floor(mins / 60);
            const remainingMinutes = mins % 60;
            return remainingMinutes === 0 ? `${hours} h` : `${hours} h ${remainingMinutes} min`;
          }
          return secs === 0 ? `${mins} min` : `${mins} min ${secs} s`;
        }
        if (durationSeconds > 0) {
          return `${durationSeconds} s`;
        }
      }
    }

    return 'N/A';
  };

  const statusLabel = (execution: ExecutionRecord) => {
    const label = execution.status_display || execution.status?.replace(/_/g, ' ') || 'Unknown';
    return label.charAt(0).toUpperCase() + label.slice(1);
  };

  // A run cancelled before it started has no start time, only the time it was due.
  const startedLabel = (execution: ExecutionRecord) => !execution.start_time && execution.due_time
    ? `Not started · due ${runTime(execution.due_time)}` : formatDateTime(execution.start_time);

  const selected = executions.find(execution => execution.execution_id === openId);
  const close = () => setOpenId(null);
  const open = (id: string) => setOpenId(current => current === id ? null : id);
  const facts: [string, React.ReactNode][] = selected ? [
    ['Runs', <Box component="span" sx={{ fontFamily: fontMono, fontSize: 12 }}>{targetLine(selected, protocols)}</Box>],
    ['Started', startedLabel(selected)],
    ...(selected.cancelled_by ? [['Cancelled by', selected.cancelled_by] as [string, React.ReactNode]] : []),
    ['Ended', formatDateTime(selected.end_time)],
    ['Duration', formatDurationDisplay(selected)],
    ['Retries', String(selected.retry_count)],
    ['Execution ID', <Box component="span" sx={{ fontFamily: fontMono, fontSize: 12 }}>{selected.execution_id}</Box>],
  ] : [];

  // History spans 12 columns; a chosen run opens its detail in 4 beside 8, where Retries hides.
  const list = (
    <Panel title={`${filteredExecutions.length} of ${executions.length} runs`} label="Execution history" inset={false} bounded
      bodySx={{ display: 'flex', flexDirection: 'column' }}
      actions={<>
        <FormControlLabel sx={{ mr: 0, '& .MuiFormControlLabel-label': { fontSize: 13 } }} control={<Switch size="small" checked={autoRefresh} onChange={(event) => setAutoRefresh(event.target.checked)} />} label="Auto refresh" />
      </>}>
      {/* Search and every filter on one line; they wrap only on a narrow screen. */}
      <Box sx={{ px: 2, py: 1.5, borderBottom: 1, borderColor: 'surface.rowLine' }}>
        <Stack direction="row" gap={1} flexWrap="wrap" alignItems="center">
            <TextField size="small" label="Search history" value={search} onChange={event => setSearch(event.target.value)} sx={{ flex: '2 1 200px', minWidth: 0 }} />
            <FormControl size="small" sx={{ flex: '1.5 1 170px', minWidth: 0 }}>
              <InputLabel>Schedule</InputLabel>
              <Select
                value={experimentFilter}
                label="Schedule"
                onChange={(event) => setExperimentFilter(event.target.value)}
              >
                {experimentOptions.map((option) => (
                  <MenuItem key={option.value} value={option.value}>
                    {option.label}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <FormControl size="small" sx={{ flex: '1.5 1 170px', minWidth: 0 }}>
              <InputLabel>Method or protocol</InputLabel>
              <Select
                value={methodFilter}
                label="Method or protocol"
                onChange={(event) => setMethodFilter(event.target.value)}
              >
                {methodOptions.map((option) => (
                  <MenuItem key={option.value} value={option.value}>
                    {option.label}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <FormControl size="small" sx={{ flex: '1 1 140px', minWidth: 0 }}>
              <InputLabel>Execution ID</InputLabel>
              <Select
                value={executionFilter}
                label="Execution ID"
                onChange={(event) => setExecutionFilter(event.target.value)}
              >
                {executionOptions.map((option) => (
                  <MenuItem key={option.value} value={option.value}>
                    {option.label}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <FormControl size="small" sx={{ flex: '0 0 120px' }}>
              <InputLabel>Show Last</InputLabel>
              <Select
                value={limit}
                label="Show Last"
                onChange={(e) => setLimit(Number(e.target.value))}
              >
                <MenuItem value={25}>25 runs</MenuItem>
                <MenuItem value={50}>50 runs</MenuItem>
                <MenuItem value={100}>100 runs</MenuItem>
                <MenuItem value={200}>200 runs</MenuItem>
              </Select>
            </FormControl>
        </Stack>
      </Box>

      {/* Error Display */}
      <StatusDialog
        status={error ? { title: 'Server Error', message: error, severity: 'error', action: { label: 'Retry', onClick: loadExecutionHistory } } : null}
        onClose={polling.resetError}
      />

      {/* Loading */}
      {loading && <LinearProgress />}

      {/* Execution History Table */}
      <TableContainer
        tabIndex={0} aria-label="Execution history records"
        sx={{
          flex: 1, minHeight: 0, overflowY: 'auto',
          '& .MuiTableCell-root': { py: 1 },
          '& .MuiTableCell-head': { bgcolor: 'background.paper', ...columnHeading },
        }}
      >
        <Table stickyHeader size="small" aria-label="Execution history">
          <TableHead>
            <TableRow>
              <TableCell>Schedule</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Started</TableCell>
              <TableCell>Duration</TableCell>
              {!selected && <TableCell>Retries</TableCell>}
            </TableRow>
          </TableHead>
          <TableBody>
            {filteredExecutions.length === 0 && !loading ? (
              <TableRow>
                <TableCell colSpan={5} sx={{ p: 0 }}><EmptyRow>No execution history found</EmptyRow></TableCell>
              </TableRow>
            ) : (
              filteredExecutions.map((execution) => (
                  <TableRow hover key={execution.execution_id} selected={execution.execution_id === openId} tabIndex={0}
                    aria-label={`Open run ${execution.experiment_name} ${formatDateTime(execution.start_time)}`} aria-current={execution.execution_id === openId ? 'true' : undefined}
                    onClick={() => open(execution.execution_id)}
                    onKeyDown={event => { if (event.target === event.currentTarget && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); open(execution.execution_id); } }}
                    sx={{ cursor: 'pointer' }}>
                    <TableCell>
                      <Typography variant="body2" fontWeight="medium">
                        {execution.pyhslRun
                          ? <MuiLink component={RouterLink} to={`/pyhsl?run=${execution.pyhslRun}`} underline="hover" color="inherit" onClick={event => event.stopPropagation()}>{execution.experiment_name}</MuiLink>
                          : execution.experiment_name}
                      </Typography>
                      {(execution.protocol_id || execution.experiment_path) && <Typography sx={{ width: 'fit-content', fontFamily: fontMono, fontSize: 12, lineHeight: '16px', color: 'text.secondary' }}>
                        {targetLine(execution, protocols)}
                      </Typography>}
                      {execution.archived_at && (
                        <Chip
                          size="small"
                          label="Deleted"
                          color="default"
                          variant="outlined"
                          sx={{ mt: 0.5 }}
                        />
                      )}
                    </TableCell>
                    <TableCell>
                      <StatusChip label={statusLabel(execution)} tone={executionTone(execution.status ?? '')[1]} />
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2">
                        {startedLabel(execution)}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2">
                        {formatDurationDisplay(execution)}
                      </Typography>
                    </TableCell>
                    {!selected && <TableCell>
                      {execution.retry_count > 0 && (
                        <Chip
                          label={`${execution.retry_count} retries`}
                          color="warning"
                          variant="outlined"
                          size="small"
                        />
                      )}
                    </TableCell>}
                  </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </TableContainer>
    </Panel>
  );

  return <InspectionWorkspace label="Run history" selectorLabel="Runs" variant="table" detailOpen={Boolean(selected)} onBack={close} selector={list}>
    {selected && <Box onKeyDown={closeOnEscape(close)} sx={{ minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <Panel title="Run" bounded inset={false} actions={selected.pyhslRun ? headerLink(`/pyhsl?run=${selected.pyhslRun}`, 'Open in PyHSL') : undefined}>
        <Stack direction="row" gap={1} alignItems="flex-start" sx={{ p: 2, borderBottom: 1, borderColor: 'surface.rowLine' }}>
          <Box sx={{ flex: 1, minWidth: 0 }}><DetailTitle>{selected.experiment_name}</DetailTitle></Box>
          <Box sx={{ flexShrink: 0, pt: 0.25 }}><StatusChip label={statusLabel(selected)} tone={executionTone(selected.status ?? '')[1]} /></Box>
          <DetailClose onClose={close} />
        </Stack>
        {selected.archived_at && <Box sx={{ px: 2, pt: 1.5 }}><Chip size="small" label="Deleted" variant="outlined" /></Box>}
        <Box component="dl" sx={{ m: 0 }}>
          {facts.map(([name, value]) => <ListRow key={name} columns="112px minmax(0, 1fr)" sx={{ height: 'auto', minHeight: layout.row, py: 1, '& > *': { whiteSpace: 'normal', overflowWrap: 'anywhere' } }}>
            <Typography component="dt" variant="body2" color="text.secondary">{name}</Typography><Typography component="dd" variant="body2" sx={{ m: 0 }}>{value}</Typography>
          </ListRow>)}
        </Box>
        {selected.error_message && <Box sx={{ p: 2 }}>
          <Typography variant="subtitle2" color="error" gutterBottom>Error Details:</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{selected.error_message}</Typography>
          <PyHslFullError error={selected.pyhslError ?? null} />
        </Box>}
      </Panel>
    </Box>}
  </InspectionWorkspace>;
};

export default ExecutionHistory;

