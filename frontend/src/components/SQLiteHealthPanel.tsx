import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Box, Button } from '@mui/material';
import { api } from '../services/api';
import { EmptyRow, ListRow, PageGrid, Panel } from './PageLayout';

interface Issue { kind: string; id: string | number; description: string; repairable: boolean }
interface Preview { healthy: boolean; structural_error: boolean; token: string | null; message: string; issues: Issue[] }

function DatabaseHealth({ database, label }: { database: string; label: string }) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [backup, setBackup] = useState<string | null>(null);
  const latestLoad = useRef(0);
  const inspect = useCallback(async () => {
    const load = ++latestLoad.current;
    setBusy(true); setError(null);
    try {
      const { data } = await api.get<Preview>(`/api/admin/sqlite/${database}/preview`, { timeout: 60000 });
      if (load === latestLoad.current) setPreview(data);
    } catch (err: any) {
      if (load === latestLoad.current) { setPreview(null); setError(err?.response?.data?.detail || err?.message || 'Storage check failed'); }
    } finally { if (load === latestLoad.current) setBusy(false); }
  }, [database]);
  useEffect(() => { void inspect(); return () => { latestLoad.current += 1; }; }, [inspect]);
  const perform = async (action: 'repair' | 'reconcile', issue?: Issue) => {
    setBusy(true); setError(null);
    try {
      let payload: Record<string, unknown> = { token: preview?.token };
      if (action === 'repair') {
        if (!window.confirm('Create a verified backup and apply the repairs shown as repairable? Recovery flags will remain in place.')) return;
      } else {
        if (!window.confirm('Confirm you have checked the robot and closed HxRun. This will record the abandoned run as cancelled; it will not resume scheduling.')) return;
        const note = window.prompt('Required reconciliation note');
        if (!note?.trim()) return;
        payload = { ...payload, execution_id: issue?.id, note: note.trim(), robot_ready: true };
      }
      const { data } = await api.post(`/api/admin/sqlite/${database}/${action}`, payload, { timeout: 60000 });
      latestLoad.current += 1; // A refresh started before this action must not overwrite its result.
      setPreview(data.preview); setBackup(data.backup);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Storage operation failed');
      setPreview(null); // Require a fresh preview after any failed or stale request.
    } finally { setBusy(false); }
  };
  // Each database is checked on open; repair controls appear only when one needs review.
  const needsReview = preview && !preview.healthy;
  return <Panel span={6} title={label} inset={false}
    actions={<Button size="small" variant="outlined" disabled={busy} onClick={() => void inspect()}>Refresh</Button>}
    footer={needsReview && preview.issues.length > 0 && <Button size="small" variant="contained" sx={{ ml: 'auto' }} disabled={busy || !preview.token || preview.structural_error || !preview.issues.some(i => i.repairable)}
      onClick={() => void perform('repair')}>Back up and apply reviewed repairs</Button>}>
    {busy && !preview && <EmptyRow>Checking...</EmptyRow>}
    {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
    {backup && <Alert severity="success" sx={{ m: 2 }}>Verified backup saved: {backup}</Alert>}
    {preview && (preview.healthy
      ? <Alert severity="success" sx={{ m: 2 }}>{label}: healthy</Alert>
      : <Alert severity="warning" sx={{ m: 2 }}>{label}: needs review. {preview.message}</Alert>)}
    {needsReview && preview.issues.map((issue, index) => <ListRow key={`${issue.kind}-${index}`} columns="minmax(0, 1fr) auto auto">
      <span title={`${issue.description} Record: ${issue.id}`}>{issue.description} Record: {issue.id}</span>
      <Box component="span" sx={{ color: 'text.secondary' }}>{issue.repairable ? 'Included in reviewed repair' : 'Requires separate review'}</Box>
      {['unfinished_execution', 'unfinished_archived_execution'].includes(issue.kind)
        ? <Button size="small" disabled={busy} onClick={() => void perform('reconcile', issue)}>Reconcile abandoned run</Button> : <span />}
    </ListRow>)}
  </Panel>;
}

/** Storage health: one panel per local database, side by side, content height. */
export default function SQLiteHealthPanel() {
  return <PageGrid>
    <DatabaseHealth database="scheduling" label="Scheduling storage" />
    <DatabaseHealth database="authentication" label="Authentication storage" />
  </PageGrid>;
}
