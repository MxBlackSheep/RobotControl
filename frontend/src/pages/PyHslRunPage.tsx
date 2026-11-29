import { useCallback, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogContent, DialogTitle } from '@mui/material';
import { useSearchParams } from 'react-router-dom';
import { EmptyPanel, PageContent, PageHeader, StatusDot } from '../components/PageLayout';
import PyHslMonitor, { type MonitorReply, type MonitorView } from '../components/PyHslMonitor';
import { useLabwareWorkspace } from '../components/labware/useLabwareWorkspace';
import { api } from '../services/api';
import { appErrorMessage } from '../services/requestError';
import { useSerialPolling } from '../hooks/useSerialPolling';
import { usePyHslStatus } from '../hooks/usePyHslStatus';
import { executionTone } from '../components/scheduling/executionStatus';
import { layout } from '../theme';
import { clockTime, dayTime } from '../utils/displayTime';

const ENDED = ['completed', 'failed', 'stopped', 'outcome_unknown', 'reconciliation_required'];

/**
 * "Ended 14:02", with the day when it was not today. The last update is the end only for a run that finished,
 * failed or was stopped and that no person acted on afterwards: an interrupted run keeps an older journal time.
 */
function endedLabel(run: MonitorReply) {
  const actions = Array.isArray(run.recovery_actions) ? run.recovery_actions as { origin?: string }[] : [];
  if (!['completed', 'failed', 'stopped'].includes(run.status) || typeof run.updated_at !== 'string'
    || actions.some(action => action.origin === 'person')) return 'Ended';
  return `Ended ${dayTime(run.updated_at).replace(/^Today /, '')}`;
}

/**
 * A read-only view of one PyHSL run. PyHSL's own Run view (status, deck, transport and current step, without
 * controls) fills the window; RobotControl adds only the title, reachability and the report. Actions stay in
 * Run Control. A failed read keeps the last reading and says since when it is old.
 */
export default function PyHslRunPage() {
  const [params] = useSearchParams();
  const status = usePyHslStatus();
  const latest = useRef<{ id: string; live: boolean } | null>(null);
  // With no run going, the newest run Run Control lists stays on screen. A run that was going keeps its last
  // picture when PyHSL stops answering; an ended one leaves with PyHSL.
  const shown = status?.run ?? status?.last_run;
  if (shown) latest.current = { id: shown.run_id, live: !!status?.run };
  else if (status && !latest.current?.live) latest.current = null;
  const runId = params.get('run') || latest.current?.id;

  if (!runId) return <PageContent variant="spatial">
    <PageHeader title="PyHSL run" />
    <EmptyPanel title="Run">{status?.state === 'running' ? 'No run is active.' : status?.state === 'not_running' ? 'PyHSL is not running.' : 'PyHSL state is unknown.'}</EmptyPanel>
  </PageContent>;
  // Keyed by run: one run's readings, report and late replies never show on another.
  return <RunView key={runId} runId={runId} />;
}

function RunView({ runId }: { runId: string }) {
  const [run, setRun] = useState<MonitorReply | null>(null);
  const [deck, setDeck] = useState<{ body: unknown } | null>(null);
  const [deckError, setDeckError] = useState<string | null>(null);
  const [readAt, setReadAt] = useState<Date | null>(null);
  const [report, setReport] = useState<string | null>(null);
  const [reportError, setReportError] = useState<string | null>(null);
  const workspace = useLabwareWorkspace(true);

  // A new object only when a body changed, so the view redraws once per reading.
  const view = useMemo<MonitorView | null>(() => deck && run ? { deck: deck.body, reply: run } : null, [deck, run]);
  // The next short reading starts after the steps the view has; 0 asks for the whole run.
  const next = useRef(0);

  const polling = useSerialPolling<{ run: MonitorReply; deck: typeof deck; deckError: string | null }>({
    // A PyHSL without short readings sends the whole run each time, so it is read less often.
    interval: run && ENDED.includes(run.status) ? 30000 : run?.operation_count === undefined ? 5000 : 2000,
    request: async signal => {
      const state: MonitorReply = (await api.get(`/api/pyhsl/runs/${runId}/monitor?after=${next.current}`, { signal })).data;
      // The deck body is large and fixed for a run: read once per run, after the run itself was read, and
      // again only after a failure. A failed deck read shows in the view's place; the title and report stay usable.
      if (deck) return { run: state, deck, deckError: null };
      try {
        return { run: state, deck: { body: (await api.get('/api/pyhsl/deck', { signal })).data }, deckError: null };
      } catch (err: any) {
        if (signal.aborted) throw err;
        return { run: state, deck: null, deckError: appErrorMessage(err) || 'PyHSL did not answer' };
      }
    },
    onSuccess: value => { setRun(value.run); setDeck(value.deck); setDeckError(value.deckError); setReadAt(new Date()); },
  });
  const { refresh } = polling;
  const posted = useCallback((steps: number) => { next.current = steps; }, []);
  const readWhole = useCallback(() => { next.current = 0; void refresh(); }, [refresh]);

  const showReport = useCallback(async () => {
    setReportError(null);
    try {
      setReport((await api.get(`/api/pyhsl/runs/${runId}/report`, { responseType: 'text' })).data);
    } catch (err: any) {
      setReportError(appErrorMessage(err) || 'Could not load the report');
    }
  }, [runId]);

  const ended = !!run && ENDED.includes(run.status);
  return <PageContent variant="spatial">
    <PageHeader title="PyHSL run"
      actions={ended && <>
        <StatusDot tone={executionTone(run.status)[1]} label={endedLabel(run)} />
        <Button variant="outlined" onClick={() => void showReport()}>Show report</Button>
      </>} />
    {/* Always present, so the fit below is measured again when a line appears or goes. */}
    <Box sx={{ '& > *': { mb: `${layout.gutter}px` } }}>
      {polling.error && <Alert severity="warning">{readAt ? `PyHSL not reachable since ${clockTime(readAt)}.` : 'PyHSL not reachable.'}</Alert>}
      {reportError && <Alert severity="error">{reportError}</Alert>}
    </Box>
    {/* The view fits the rest of the window and scrolls its own panels; the page itself does not scroll. */}
    <Box ref={workspace.ref} sx={{ minWidth: 0, height: workspace.height ? `${Math.max(480, workspace.height)}px` : 480 }}>
      <PyHslMonitor view={view} connected={!polling.error} error={deckError} onPosted={posted} onNeedWhole={readWhole} />
    </Box>
    <Dialog open={report !== null} onClose={() => setReport(null)} fullWidth maxWidth="xl">
      <DialogTitle>Report</DialogTitle>
      <DialogContent sx={{ p: 0 }}>
        {/* An empty sandbox: PyHSL's report runs no script and reaches nothing of RobotControl. */}
        <iframe title="PyHSL report" sandbox="" srcDoc={report ?? ''} style={{ width: '100%', height: '80vh', border: 0, display: 'block' }} />
      </DialogContent>
    </Dialog>
  </PageContent>;
}
