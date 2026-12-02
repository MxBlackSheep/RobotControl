import { useState } from 'react';
import { Alert, Box, Button } from '@mui/material';
import { api } from '../services/api';
import { EmptyRow, ListRow, PageGrid, Panel } from './PageLayout';

interface Issue { kind: string; id: string | number; description: string; repairable: boolean }
interface Preview { healthy: boolean; structural_error: boolean; token: string | null; message: string; issues: Issue[] }

function DatabaseHealth({ database, label }: { database: string; label: string }) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [backup, setBackup] = useState<string | null>(null);
  const inspect = async () => {
    const { data } = await api.get<Preview>(`/api/admin/sqlite/${database}/preview`, { timeout: 60000 });
    setPreview(data);
  };
  const perform = async (action: 'preview' | 'repair' | 'reconcile', issue?: Issue) => {
    setBusy(true); setError(null);
    try {
      if (action === 'preview') { await inspect(); return; }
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
      setPreview(data.preview); setBackup(data.backup);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Storage operation failed');
      setPreview(null); // Require a fresh preview after any failed or stale request.
    } finally { setBusy(false); }
  };
  // Until a preview, the body says what Preview is for; the repair waits in the footer.
  return <Panel span={6} title={label} inset={false}
    actions={<Button size="small" variant="outlined" disabled={busy} onClick={() => void perform('preview')}>Preview {label.toLowerCase()} health</Button>}
    footer={preview && <Button size="small" variant="contained" sx={{ ml: 'auto' }} disabled={busy || !preview.token || preview.structural_error || !preview.issues.some(i => i.repairable)}
      onClick={() => void perform('repair')}>Back up and apply reviewed repairs</Button>}>
    {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
    {backup && <Alert severity="success" sx={{ m: 2 }}>Verified backup saved: {backup}</Alert>}
    {preview ? <>
      <Alert severity={preview.healthy ? 'success' : 'warning'} sx={{ m: 2 }}>{preview.message}</Alert>
      {preview.issues.map((issue, index) => <ListRow key={`${issue.kind}-${index}`} columns="minmax(0, 1fr) auto auto">
        <span title={`${issue.description} Record: ${issue.id}`}>{issue.description} Record: {issue.id}</span>
        <Box component="span" sx={{ color: 'text.secondary' }}>{issue.repairable ? 'Included in reviewed repair' : 'Requires separate review'}</Box>
        {['unfinished_execution', 'unfinished_archived_execution'].includes(issue.kind)
          ? <Button size="small" disabled={busy} onClick={() => void perform('reconcile', issue)}>Reconcile abandoned run</Button> : <span />}
      </ListRow>)}
    </> : <EmptyRow>Preview repairs first. Recovery stays blocked until explicitly acknowledged.</EmptyRow>}
  </Panel>;
}

/** Storage health: one panel per local database, side by side, content height. */
export default function SQLiteHealthPanel() {
  return <PageGrid>
    <DatabaseHealth database="scheduling" label="Scheduling storage" />
    <DatabaseHealth database="authentication" label="Authentication storage" />
  </PageGrid>;
}
