import ManagePackagesLink from './ManagePackagesLink';
import Details from './Details';
import { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle,
  FormControlLabel, LinearProgress, List, ListItemButton, ListItemText, MenuItem, Stack, TextField, Typography } from '@mui/material';
import InspectionWorkspace from './InspectionWorkspace';
import { DetailTitle, EmptyRow, FieldGrid, Panel, PanelLabel } from './PageLayout';
export { default as DatabasePackages } from './DatabasePackages';
import { api } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { isLocalUser } from './navigation';
import { layout } from '../theme';
import ReportInputs, { toolsBase, changedInputs, ReportField } from './ReportInputs';

type Kind = 'operation' | 'report';
/** `description`: the package author's one line on what the tool does for the lab (manifest). */
type Tool = { id: string; name: string; kind: Kind; package_version: string; inputs: ReportField[]; description?: string; setup_needed?: boolean; target?: string };
type Preview = { token: string; confirmation: string; summary: string; details: Record<string, unknown>; target?: string };
type Job = { id: string; status: string; filename?: string; error?: string; error_details?: string; package_version?: string };
const message = (error: any) => {
  const value = error?.response?.data?.detail || error?.message || 'Request failed.';
  return typeof value === 'string' ? value : 'The request could not be completed.';
};
const groups = [['report', 'Reports'], ['operation', 'Operations']] as const;

/** Reports and operations in one place: pick a tool, fill it, run it. Operations only for an admin on the RobotControl computer. */
export default function DatabaseTools({ active }: { active: boolean }) {
  const { user } = useAuth();
  const operations = user?.role === 'admin' && isLocalUser(user);
  const [tools, setTools] = useState<Tool[]>([]);
  const [selected, setSelected] = useState('');
  const [detailOpen, setDetailOpen] = useState(false);
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [confirmation, setConfirmation] = useState('');
  const [job, setJob] = useState<Job | null>(null);
  const [uncertain, setUncertain] = useState(false);
  const generation = useRef(0);
  const tool = tools.find(item => item.id === selected);
  const kind = tool?.kind;
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const kinds: Kind[] = operations ? ['report', 'operation'] : ['report'];
    Promise.all(kinds.map(kind => api.get(`${toolsBase}/catalogue`, { params: { kind }, signal: controller.signal })
      .then(({ data }) => (data as Tool[]).map(item => ({ ...item, kind }))))).then(lists => {
      const data = lists.flat();
      setTools(data); setSelected(old => data.some(item => item.id === old) ? old : data[0]?.id || '');
    }).catch(error => { if (!controller.signal.aborted) setError(message(error)); });
    return () => controller.abort();
  }, [active, operations]);
  useEffect(() => () => { generation.current++; }, []);
  useEffect(() => {
    if (!active || !job || !['pending', 'running'].includes(job.status)) return;
    let stopped = false;
    let timer: number;
    const poll = async () => {
      try {
        const { data } = await api.get(`${toolsBase}/reports/${job.id}`);
        if (!stopped) { setJob(data); setError(''); }
      } catch (error) { if (!stopped) setError(message(error)); }
      if (!stopped) timer = window.setTimeout(poll, 1500);
    };
    timer = window.setTimeout(poll, 500);
    return () => { stopped = true; clearTimeout(timer); };
  }, [job?.id, job?.status, active]);
  const changeValue = (name: string, value: unknown) => {
    setValues(old => changedInputs(tool?.inputs || [], old, name, value)); setJob(null); setNotice(''); setError('');
  };
  const prepare = async () => {
    if (!tool) return;
    const id = ++generation.current;
    setBusy(true); setError(''); setNotice('');
    try {
      const inputs = { ...values };
      tool.inputs.forEach(field => { if (field.type === 'boolean' && inputs[field.name] === undefined) inputs[field.name] = false; });
      const { data } = await api.post(tool.kind === 'operation' ? `${toolsBase}/operations/${tool.id}/preview` : `${toolsBase}/reports/${tool.id}`, { inputs }, { timeout: 40000 });
      if (generation.current !== id) return;
      if (tool.kind === 'operation') { setPreview(data); setConfirmation(''); setUncertain(false); }
      else setJob(data);
    } catch (error) { if (generation.current === id) setError(message(error)); }
    finally { if (generation.current === id) setBusy(false); }
  };
  const execute = async () => {
    if (!preview) return;
    setBusy(true); setError('');
    try {
      const { data } = await api.post(`${toolsBase}/operations/execute`, { token: preview.token, confirmation }, { timeout: 45000 });
      if (data.status === 'unknown') { setUncertain(true); setError(data.message); }
      else {
        setPreview(null); setUncertain(false);
        if (data.status === 'succeeded') setNotice(data.message + (data.warning ? ` ${data.warning}` : ''));
        else setError(data.message);
      }
    } catch (error) { setUncertain(true); setError(`${message(error)} Check the result before starting another operation.`); }
    finally { setBusy(false); }
  };
  const download = async () => {
    if (!job) return;
    setBusy(true);
    try {
      const { data } = await api.get(`${toolsBase}/reports/${job.id}/download`, { responseType: 'blob', timeout: 120000 });
      const url = URL.createObjectURL(data); const anchor = document.createElement('a');
      anchor.href = url; anchor.download = job.filename || 'CultureHistory.xlsx'; anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  };
  const locked = busy || !!preview || !!job && ['pending', 'running'].includes(job.status);
  const chooseTool = (id: string) => {
    setSelected(id); setDetailOpen(true); setValues({}); setNotice(''); setError(''); setJob(null);
  };
  const invalid = tool?.inputs.some(field => field.required && field.type !== 'boolean' && (values[field.name] == null || values[field.name] === ''));
  // The tool list (3) beside the chosen tool's form (9); both reach the workspace's bottom edge and scroll inside.
  const selector = <Panel title="Tools" inset={false} bounded actions={<ManagePackagesLink />}>
      {groups.filter(([group]) => group === 'report' || operations).map(([group, label]) => <Box key={group}>
        <Box sx={{ px: 2, pt: 1.5, pb: 0.5 }}><PanelLabel component="h3">{label}</PanelLabel></Box>
        <List aria-label={label} disablePadding>
          {tools.filter(item => item.kind === group).map(item => <ListItemButton key={item.id} selected={selected === item.id} disabled={locked && selected !== item.id}
            aria-current={selected === item.id ? 'true' : undefined} onClick={() => chooseTool(item.id)}
            sx={{ minHeight: layout.row, px: 2, borderBottom: 1, borderColor: 'surface.rowLine' }}>
            <ListItemText primary={item.name} primaryTypographyProps={{ sx: { fontSize: 13, overflowWrap: 'anywhere' } }}
              secondary={item.description} secondaryTypographyProps={{ sx: { fontSize: 12, lineHeight: 1.4, overflowWrap: 'anywhere' } }} />
          </ListItemButton>)}
          {!tools.some(item => item.kind === group) && <EmptyRow>No {label.toLowerCase()} installed.</EmptyRow>}
        </List>
      </Box>)}
  </Panel>;
  return <>
    {error && !preview && !tool && <Alert severity="error" onClose={() => setError('')} sx={{ mb: 1 }}>{error}</Alert>}
    <InspectionWorkspace label="Database tools" selector={selector} selectorLabel="Tools" detailOpen={detailOpen && !!tool} onBack={() => setDetailOpen(false)}>
      {/* Fields in a field grid, Run in the footer, the result under the fields. */}
      {tool && <Panel title={kind === 'operation' ? 'Operation' : 'Report'} bounded
        footer={<Button variant="contained" size="small" sx={{ ml: 'auto' }} disabled={locked || invalid || tool.setup_needed}
          onClick={prepare}>{kind === 'operation' ? 'Review operation' : 'Generate Excel'}</Button>}>
        <Stack spacing={2}>
          <DetailTitle>{tool.name}</DetailTitle>
          {error && !preview && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
          {notice && <Alert severity="success">{notice}</Alert>}
          {tool.setup_needed && <Alert severity="info">
            Connection setup needed. Ask a local administrator to assign a connection.</Alert>}
          {!tool.setup_needed && tool.inputs.length > 0 && <FieldGrid>
            {tool.inputs.map(field => ['lookup', 'date'].includes(field.type)
              ? <ReportInputs key={`${tool.id}/${field.name}`} fields={[field]} allFields={tool.inputs} values={values} disabled={locked}
                  choiceBase={`${toolsBase}/${kind === 'operation' ? 'operations' : 'reports'}/${tool.id}/choices`} onChange={changeValue} />
              : field.type === 'boolean' ? <FormControlLabel key={`${tool.id}/${field.name}`} label={field.label} control={<Checkbox disabled={locked} checked={values[field.name] === true} onChange={(_, value) => changeValue(field.name, value)} />} />
              : <TextField key={`${tool.id}/${field.name}`} fullWidth size="small" label={field.label} required={field.required} disabled={locked} select={field.type === 'choice'}
                type={['integer', 'number'].includes(field.type) ? 'number' : 'text'} value={values[field.name] ?? ''}
                onChange={event => changeValue(field.name, ['integer', 'number'].includes(field.type) && event.target.value !== '' ? Number(event.target.value) : event.target.value)}>
                {field.choices.map(choice => <MenuItem key={choice} value={choice}>{choice}</MenuItem>)}
              </TextField>)}
          </FieldGrid>}
          {busy && <LinearProgress />}
          {job && <Stack spacing={1} sx={{ pt: 2, borderTop: 1, borderColor: 'surface.rowLine' }}>
            {['pending', 'running'].includes(job.status) && <><Typography>Preparing report…</Typography><LinearProgress /></>}
            {job.status === 'error' && <Alert severity="error">{job.error}</Alert>}
            {job.error_details && <Details><Typography sx={{ overflowWrap: 'anywhere' }}>{job.error_details}</Typography></Details>}
            {job.status === 'ready' && <><Typography sx={{ overflowWrap: 'anywhere' }}>{job.filename}</Typography><Button variant="outlined" sx={{ alignSelf: 'flex-start' }} onClick={download} disabled={busy}>Download Excel</Button></>}
          </Stack>}
        </Stack>
      </Panel>}
    </InspectionWorkspace>
    <Dialog open={!!preview} onClose={() => { if (!busy && !uncertain) setPreview(null); }} fullWidth maxWidth="sm">
      <DialogTitle>Confirm {tool?.name}</DialogTitle><DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {error && <Alert severity="error">{error}</Alert>}
          {preview?.target && <Typography sx={{ overflowWrap: 'anywhere' }}>Target: {preview.target}</Typography>}
          <Alert severity="warning">{preview?.summary} This cannot be undone.</Alert>
          <Box component="dl" sx={{ m: 0, overflowWrap: 'anywhere' }}>{Object.entries(preview?.details || {}).map(([key, value]) => <Box key={key} sx={{ mb: 1 }}><Typography component="dt" variant="caption" color="text.secondary">{key}</Typography><Typography component="dd" sx={{ m: 0 }}>{value == null ? '—' : String(value)}</Typography></Box>)}</Box>
          <TextField label={`Type ${preview?.confirmation ?? ''} to confirm`} value={confirmation} disabled={busy || uncertain} onChange={event => setConfirmation(event.target.value)} />
        </Stack>
      </DialogContent><DialogActions>
        <Button disabled={busy} onClick={() => setPreview(null)}>{uncertain ? 'Close' : 'Cancel'}</Button>
        <Button color="error" variant="contained" disabled={busy || confirmation !== preview?.confirmation} onClick={execute}>{uncertain ? 'Check result' : 'Confirm operation'}</Button>
      </DialogActions>
    </Dialog>
  </>;
}
