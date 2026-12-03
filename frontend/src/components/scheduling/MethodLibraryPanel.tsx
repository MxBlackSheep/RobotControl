import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, LinearProgress,
  Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Typography } from '@mui/material';
import MethodExplorer from './MethodExplorer';
import StatusChip from '../StatusChip';
import InspectionWorkspace from '../InspectionWorkspace';
import { DetailTitle, ListRow, Panel, PanelLabel } from '../PageLayout';
import DetailClose, { closeOnEscape } from '../DetailClose';
import { PYHSL_FOLDER } from './methodFolders';
import { type CataloguedProtocol, usePyHslCatalogue } from './runTarget';
import { LibraryMethod, MethodPathStatus, RUNNER_LABELS, SCHEDULE_MODE_LABELS, type ScheduleRunner } from '../../types/scheduling';
import { schedulingAPI } from '../../services/schedulingApi';
import { dayTime } from '../../utils/displayTime';
import { fontMono, layout, type StatusTone } from '../../theme';
import { methodError } from './HostMethodBrowser';

export const pathStatusLabel = { available: 'Available', missing: 'Missing', inaccessible: 'Inaccessible', invalid: 'Invalid path', not_checked: 'Not checked' };
export const referenceLabel = (ref: LibraryMethod['references'][number]) => ref.archived ? 'Archived schedule' : ref.busy ? 'Busy (queued, running or paused)' : ref.is_active ? 'Active schedule' : 'Inactive schedule';

/** One status for both kinds: a VENUS method's path check, or whether PyHSL can run the protocol. */
type MethodStatus = MethodPathStatus | 'needs_import';
const statusLabel: Record<MethodStatus, string> = { ...pathStatusLabel, needs_import: 'Not imported in PyHSL' };
const statusTone = (status: MethodStatus): StatusTone => status === 'available' ? 'completed' : status === 'not_checked' ? 'neutral' : 'attention';
const statusChip = (status: MethodStatus) => <StatusChip tone={statusTone(status)} label={statusLabel[status]} />;

type MethodRow = { id: string; name: string; path: string; kind: ScheduleRunner; source: string; status: MethodStatus; schedules: number; archived: boolean;
  method?: LibraryMethod; protocol?: CataloguedProtocol };
const methodRow = (method: LibraryMethod): MethodRow => ({ id: method.method_id, name: method.method_name, path: method.file_path, kind: 'venus',
  source: method.containing_folder, status: method.path_status, schedules: method.schedule_count, archived: Boolean(method.archived), method });
const protocolRow = (protocol: CataloguedProtocol): MethodRow => ({ id: `pyhsl:${protocol.id}`, name: protocol.name, path: `${PYHSL_FOLDER}\\${protocol.id}`,
  kind: 'pyhsl', source: RUNNER_LABELS.pyhsl, status: protocol.problem ? 'needs_import' : 'available', schedules: protocol.schedule_count ?? 0, archived: false, protocol });

const kindOrder: Record<ScheduleRunner, number> = { venus: 0, pyhsl: 1 };
const sortKey: Record<string, (row: MethodRow) => string> = { name: row => row.name, status: row => row.status };
const mono = (text: string) => <Box component="span" sx={{ fontFamily: fontMono, fontSize: 12 }}>{text}</Box>;

/** What the detail shows: a method's path, check and import, or what PyHSL tells about a protocol. */
function rowFacts({ method, protocol, schedules }: MethodRow): [string, ReactNode][] {
  if (method) return [['Path', mono(method.file_path)], ['Folder', method.containing_folder],
    ...(method.last_checked_at ? [['Checked', dayTime(method.last_checked_at)] as [string, ReactNode]] : []),
    ...(method.validation_reason ? [['Reason', <Box component="span" sx={{ color: theme => theme.palette.tone.attention.fg }}>{method.validation_reason}</Box>] as [string, ReactNode]] : []),
    ['Imported from', method.source_folder || 'Not recorded'],
    ['Imported', `${method.imported_by || 'Unknown'}${method.imported_at ? ` · ${method.imported_at} UTC` : ''}`],
    ['Schedules', String(schedules)]];
  return [['Description', protocol!.description || 'None'], ['Modes', protocol!.modes.map(mode => SCHEDULE_MODE_LABELS[mode]).join(' · ')],
    ['Parameters', Object.entries(protocol!.parameters ?? {}).map(([key, definition]) => definition.label ?? key).join(', ') || 'None'],
    ['Revision', protocol!.revision ? mono(protocol!.revision.slice(0, 8)) : statusLabel.needs_import], ['Schedules', String(schedules)]];
}

/**
 * VENUS methods and PyHSL protocols in one list whose columns mean the same for both kinds, sorted by
 * Source, then Name. Details opens a row's 4-column detail beside the list.
 */
export default function MethodLibraryPanel({ version, onChanged, onImport, onCreateSchedule, onScheduleProtocol, onChangePath, showImportAction = true }: {
  version: number; onChanged: () => void; onImport: () => void; onCreateSchedule: (method: LibraryMethod) => void;
  onScheduleProtocol?: (protocolId: string) => void; onChangePath?: (method: LibraryMethod) => void; showImportAction?: boolean;
}) {
  const [methods, setMethods] = useState<LibraryMethod[]>([]);
  const protocols = usePyHslCatalogue();
  // False until a read succeeds: an unread library must not look like an empty one.
  const [loaded, setLoaded] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [status, setStatus] = useState('');
  const [kind, setKind] = useState<'' | ScheduleRunner>('');
  const [archiveFilter, setArchiveFilter] = useState('current');
  const [sort, setSort] = useState('kind');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [detailId, setDetailId] = useState<string | null>(null);
  const [archiveAction, setArchiveAction] = useState<boolean | null>(null);
  const load = async () => {
    try {
      const response = await schedulingAPI.getMethodLibrary();
      // A reply without a list is a failed read: keep the rows on screen and report it, so the page never crashes.
      const methods = response.data.success ? response.data.data?.methods : undefined;
      if (!Array.isArray(methods)) throw new Error('Unable to load method library.');
      setMethods(methods); setLoaded(true);
    } catch (err) { setError(methodError(err)); }
  };
  useEffect(() => { void load(); }, [version]);
  const rows = useMemo(() => [...methods.map(methodRow), ...protocols.map(protocolRow)], [methods, protocols]);
  const visible = useMemo(() => rows.filter(row =>
    (!status || row.status === status) && (!kind || row.kind === kind) &&
    (archiveFilter === 'all' || row.archived === (archiveFilter === 'archived')))
    .sort((a, b) => (sort === 'kind' ? kindOrder[a.kind] - kindOrder[b.kind] : sortKey[sort](a).localeCompare(sortKey[sort](b)))
      || a.name.localeCompare(b.name) || a.path.localeCompare(b.path)),
    [rows, status, kind, archiveFilter, sort]);
  // Check paths and archive act on the VENUS methods in the selection; PyHSL keeps its protocols.
  const targets = methods.filter(method => selected.includes(method.method_id));
  const detail = rows.find(row => row.id === detailId);
  const clearSelection = () => setSelected([]);
  const closeDetail = () => setDetailId(null);
  const check = async () => {
    setBusy(true); setError(''); setMessage('');
    try {
      const response = await schedulingAPI.checkMethodPaths(targets.map(method => method.method_id));
      const failures = response.data.data?.outcomes.filter(row => !row.success) || [];
      if (failures.length) setError(failures.map(row => row.reason).join('\n'));
      else setMessage('Path checks finished.');
      onChanged();
    } catch (err) { setError(methodError(err)); }
    finally { setBusy(false); }
  };
  const applyArchive = async () => {
    setBusy(true); setError(''); setMessage('');
    const failures: string[] = []; let count = 0;
    for (const method of targets.filter(row => Boolean(row.archived) !== archiveAction)) {
      try { await schedulingAPI.archiveMethod(method.method_id, archiveAction!, method.revision); count += 1; }
      catch (err) { failures.push(`${method.method_name}: ${methodError(err)}`); }
    }
    setMessage(`${count} method(s) ${archiveAction ? 'archived' : 'restored'}. Existing schedules are unchanged.`);
    setError(failures.join('\n')); setArchiveAction(null); clearSelection(); setBusy(false); onChanged();
  };
  const copyPath = async (path: string) => {
    try { await navigator.clipboard.writeText(path); setMessage('Method path copied.'); }
    catch { setError('Could not copy the path. Select and copy it from method details.'); }
  };

  // Source says the kind too: a VENUS method's folder, or PyHSL. How many schedules use a row is in its detail.
  const columns: [string, string, number | undefined][] = [['Name', 'name', undefined], ['Source', 'source', 260], ['Status', 'status', 184], ['', 'details', 96]];
  const cell: Record<string, (row: MethodRow) => ReactNode> = {
    name: row => <>
      <Typography variant="body2" sx={{ fontWeight: 500 }}>{row.name}</Typography>
      {row.method?.duplicate_path && <Typography color="warning.main" variant="caption" display="block">Duplicate path — review entries</Typography>}
    </>,
    source: row => row.source,
    status: row => statusChip(row.status),
    details: row => <Button size="small" aria-label={`Details for ${row.name}`} aria-expanded={row.id === detailId}
      onClick={() => setDetailId(current => current === row.id ? null : row.id)}>Details</Button>,
  };
  const libraryActions = [{ label: 'Refresh library', disabled: busy, onClick: () => { setError(''); void load(); } },
    ...(targets.length ? [{ label: 'Check paths', disabled: busy, onClick: () => void check() }] : []),
    ...(targets.some(row => !row.archived) ? [{ label: 'Archive selected', disabled: busy, onClick: () => setArchiveAction(true) }] : []),
    ...(targets.some(row => row.archived) ? [{ label: 'Restore selected', disabled: busy, onClick: () => setArchiveAction(false) }] : [])];
  const select = (label: string, value: string, onChange: (value: string) => void, options: [string, string][], width: number) =>
    <TextField select SelectProps={{ native: true }} label={label} value={value} InputLabelProps={{ shrink: true }} size="small" sx={{ minWidth: width }}
      onChange={event => onChange(event.target.value)}>
      {options.map(([optionValue, text]) => <option key={optionValue} value={optionValue}>{text}</option>)}
    </TextField>;

  const list = <Panel title="Methods" bounded moreActions={libraryActions}
    actions={showImportAction ? <Button size="small" variant="contained" onClick={onImport}>Import methods</Button> : undefined}>
    <Stack spacing={2}>
      <Stack direction="row" flexWrap="wrap" gap={1} alignItems="center">
        {select('Source', kind, value => { setKind(value as '' | ScheduleRunner); clearSelection(); }, [['', 'All'], ['venus', 'VENUS methods'], ['pyhsl', 'PyHSL protocols']], 140)}
        {select('Status', status, value => { setStatus(value); clearSelection(); }, [['', 'All statuses'], ...Object.entries(statusLabel)], 140)}
        {select('Library view', archiveFilter, value => { setArchiveFilter(value); clearSelection(); }, [['current', 'Current'], ['archived', 'Archived'], ['all', 'All entries']], 140)}
        {select('Sort by', sort, setSort, [['kind', 'Source, then name'], ['name', 'Name'], ['status', 'Status']], 150)}
        {!!selected.length && <Typography variant="body2" color="text.secondary" sx={{ ml: 1 }}>{selected.length} selected</Typography>}
      </Stack>
      {!!error && <Alert severity="error" sx={{ whiteSpace: 'pre-line' }}>{error}</Alert>}
      {!!message && <Alert severity="success">{message}</Alert>}
      {busy && <LinearProgress aria-label="Updating method library" />}
      {loaded && <MethodExplorer items={visible} onViewChange={clearSelection}>{(pageItems) => {
        const pageIds = pageItems.map(row => row.id);
        // Fixed columns: opening a row's detail must not move the other columns.
        return <TableContainer tabIndex={0} aria-label="Method records"><Table size="small" stickyHeader aria-label="Imported methods" sx={{ tableLayout: 'fixed' }}>
          <colgroup><col style={{ width: 56 }} />{columns.map(([, key, width]) => <col key={key} style={{ width }} />)}</colgroup>
          <TableHead><TableRow>
            <TableCell padding="checkbox"><Checkbox inputProps={{ 'aria-label': 'Select this page' }} disabled={busy || !pageIds.length}
              checked={pageIds.length > 0 && pageIds.every(id => selected.includes(id))}
              indeterminate={pageIds.some(id => selected.includes(id)) && !pageIds.every(id => selected.includes(id))}
              onChange={(_, checked) => setSelected(old => checked ? [...new Set([...old, ...pageIds])] : old.filter(id => !pageIds.includes(id)))} /></TableCell>
            {columns.map(([heading, key]) => <TableCell key={key}>{heading}</TableCell>)}
          </TableRow></TableHead>
          <TableBody>{pageItems.map(row => <TableRow key={row.id} hover selected={row.id === detailId}>
            <TableCell padding="checkbox"><Checkbox inputProps={{ 'aria-label': `Select ${row.path}` }} disabled={busy} checked={selected.includes(row.id)}
              onChange={(_, checked) => setSelected(old => checked ? [...old, row.id] : old.filter(id => id !== row.id))} /></TableCell>
            {columns.map(([, key]) => <TableCell key={key} sx={key === 'name' ? { py: 0.75, overflowWrap: 'anywhere' } : { overflowWrap: 'anywhere' }}>{cell[key](row)}</TableCell>)}
          </TableRow>)}</TableBody>
        </Table></TableContainer>;
      }}</MethodExplorer>}
    </Stack>
  </Panel>;

  const method = detail?.method;
  const createSchedule = method
    ? <Button size="small" variant="contained" disabled={!!method.archived || method.path_status !== 'available'} onClick={() => onCreateSchedule(method)}>Create a schedule</Button>
    : detail?.protocol && <Button size="small" variant="contained" disabled={!onScheduleProtocol || detail.status !== 'available'}
      onClick={() => onScheduleProtocol?.(detail.protocol!.id)}>Create a schedule</Button>;
  return <>
    <InspectionWorkspace label="Methods workspace" selectorLabel="Methods" variant="table" detailOpen={Boolean(detail)} onBack={closeDetail} selector={list}>
      {detail && <Box onKeyDown={closeOnEscape(closeDetail)} sx={{ minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        <Panel title={method ? 'Method' : 'Protocol'} bounded inset={false} actions={createSchedule || undefined}
          moreActions={method ? [{ label: 'Copy full path', onClick: () => void copyPath(method.file_path) },
            ...(onChangePath ? [{ label: 'Change path', onClick: () => onChangePath(method) }] : [])] : undefined}>
          <Stack direction="row" gap={1} alignItems="flex-start" sx={{ p: 2, borderBottom: 1, borderColor: 'surface.rowLine' }}>
            <Box sx={{ flex: 1, minWidth: 0 }}><DetailTitle>{detail.name}</DetailTitle></Box>
            <Stack direction="row" gap={0.5} sx={{ flexShrink: 0, pt: 0.25 }}><StatusChip tone="neutral" label={RUNNER_LABELS[detail.kind]} />{statusChip(detail.status)}</Stack>
            <DetailClose onClose={closeDetail} />
          </Stack>
          <Box component="dl" sx={{ m: 0 }}>
            {rowFacts(detail).map(([name, value]) => <ListRow key={name} columns="112px minmax(0, 1fr)" sx={{ height: 'auto', minHeight: layout.row, py: 1, '& > *': { whiteSpace: 'normal', overflowWrap: 'anywhere' } }}>
              <Typography component="dt" variant="body2" color="text.secondary">{name}</Typography><Typography component="dd" variant="body2" sx={{ m: 0 }}>{value}</Typography>
            </ListRow>)}
          </Box>
          {method && <Box sx={{ p: 2 }}>
            <PanelLabel component="h3">Schedules using this path</PanelLabel>
            {!method.references.length && <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>No schedules reference this path.</Typography>}
            {method.references.map(ref => <Box key={`${ref.schedule_id}-${ref.role}`} sx={{ mt: 1 }}>
              <Typography variant="body2">{ref.experiment_name} — {ref.role} method</Typography>
              <Typography variant="caption" color="text.secondary">{referenceLabel(ref)} · {ref.schedule_id}</Typography>
            </Box>)}
          </Box>}
        </Panel>
      </Box>}
    </InspectionWorkspace>
    <Dialog open={archiveAction !== null} onClose={() => { if (!busy) setArchiveAction(null); }}>
      <DialogTitle>{archiveAction ? 'Archive selected methods?' : 'Restore selected methods?'}</DialogTitle>
      <DialogContent><Typography>Hamilton files and existing schedules will remain unchanged. {archiveAction ? 'These methods will be hidden from new schedule choices.' : 'Available methods will return to new schedule choices.'}</Typography>
        {targets.filter(row => Boolean(row.archived) !== archiveAction).map(row => <Typography key={row.method_id} sx={{ mt: 1, overflowWrap: 'anywhere' }}>{row.file_path} ({row.schedule_count} schedules)</Typography>)}
      </DialogContent>
      <DialogActions><Button disabled={busy} onClick={() => setArchiveAction(null)}>Cancel</Button><Button disabled={busy} onClick={applyArchive}>{archiveAction ? 'Archive methods' : 'Restore methods'}</Button></DialogActions>
    </Dialog>
  </>;
}
