import { useEffect, useState } from 'react';
import { Alert, Button } from '@mui/material';
import { api } from '../services/api';
import ReportConnections, { AssignConnections, PackageBinding, readingLabel, Source } from './ReportConnections';
import { toolsBase, requestMessage } from './ReportInputs';
import { EmptyRow, Panel } from './PageLayout';
import { SettingLine, SettingRow } from './SettingRow';

const access = (source: Source) => source.access === 'operation' ? 'Database changes' : 'Read-only';

/**
 * Database connections on Settings, two lists side by side: the connections (edited in Manage
 * connections) and where each is used (the Database page's viewer connection and each package's).
 */
export default function DatabaseSettings({ active }: { active: boolean }) {
  const [sources, setSources] = useState<Source[]>([]), [assignments, setAssignments] = useState<PackageBinding[]>([]);
  const [connections, setConnections] = useState(false), [error, setError] = useState('');
  const [busy, setBusy] = useState(false), [binding, setBinding] = useState<PackageBinding>();
  const [viewer, setViewer] = useState('');
  const load = async (signal?: AbortSignal) => {
    const [profiles, packages] = await Promise.all([api.get(`${toolsBase}/sources`, {signal}), api.get(`${toolsBase}/packages`, {signal})]);
    const bindings = await Promise.all([...packages.data.filter((p: {tools: {kind: string}[]}) => p.tools.some(t => t.kind !== 'experiment')), {id:'experiments', name:'Experiments'}].map(async (p: any) => ({ id:p.id, name:p.name, ...(await api.get(`${toolsBase}/packages/${p.id}/sources`, {signal})).data })));
    if (signal?.aborted) return;
    setSources(profiles.data); setAssignments(bindings);
    const selected = await api.get(`${toolsBase}/viewer-sources`, {signal});
    if (signal?.aborted) return;
    setViewer(selected.data[0]?.id || '');
  };
  useEffect(() => { if (!active) return; const c = new AbortController(); void load(c.signal).catch(e => { if (!c.signal.aborted) setError(requestMessage(e)); }); return () => c.abort(); }, [active]);
  const work = async (fn: () => Promise<void>) => { setBusy(true); setError(''); try { await fn(); } catch(e) { setError(requestMessage(e)); } finally { setBusy(false); } };
  const name = (id?: string | null) => sources.find(s => s.id === id)?.name || 'Not configured';
  const saveViewer = async (id: string) => {
    setError('');
    try { await api.put(`${toolsBase}/viewer-source`, {source_id: id}); setViewer(id); }
    catch (e) { setError(requestMessage(e)); throw e; }
  };
  return <>
    <Panel span={6} title="Connections" description="Databases RobotControl can reach" inset={false}
      moreActions={[{ label: 'Refresh', onClick: () => void work(() => load()), disabled: busy }]}
      actions={<Button size="small" variant="outlined" disabled={busy} onClick={() => setConnections(true)}>Manage connections</Button>}>
      {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
      {sources.map(s => <SettingLine key={s.id} label={s.name} value={`${s.server} / ${s.database}`} note={access(s)} />)}
      {!sources.length && <EmptyRow>No connections configured.</EmptyRow>}
    </Panel>
    <Panel span={6} title="Used by" description="Which database the Database page and each package use" inset={false}>
      <SettingRow label="Tables and Stored procedures" value={viewer} display={name(viewer)} mono={false} inputLabel="Viewer database"
        options={sources.filter(s => s.access !== 'operation').map(s => ({ value: s.id, label: `${s.name} · ${s.database}` }))} onSave={saveViewer} />
      {assignments.map(a => <SettingLine key={a.id} label={a.name} mono={false}
        value={[...a.aliases.map(alias => `${readingLabel(a.aliases, alias)}: ${name(a.mappings[alias])}`),
          ...(a.has_operation ? [`Writing connection: ${name(a.operation_source)}`] : [])].join(' · ') || 'No database required'}
        action={<Button size="small" disabled={busy} onClick={() => setBinding({...a, mappings:{...a.mappings}})}>Assign</Button>} />)}
    </Panel>
    <ReportConnections open={connections}
      onClose={() => { setConnections(false); void work(() => load()); }} />
    <AssignConnections binding={binding} sources={sources} onChange={setBinding} onClose={() => setBinding(undefined)} onManage={() => setConnections(true)}
      onSaved={() => { setBinding(undefined); void work(() => load()); }} />
  </>;
}
