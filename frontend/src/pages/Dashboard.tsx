import { PageContent, PageGrid, PageHeader, type Span } from '../components/PageLayout';
import React, { Component, ErrorInfo, ReactNode, memo, useEffect, useState } from 'react';
import { Alert, Box, Stack, Typography, useMediaQuery, type Theme } from '@mui/material';
import NowRunning from '../components/overview/NowRunning';
import PyHslPanel from '../components/overview/PyHslPanel';
import { usePyHslStatus } from '../hooks/usePyHslStatus';
import { CleanTips, InstrumentProblems, InstrumentStates, NeedsAttention, RobotRuns, UpNext } from '../components/overview/OverviewPanels';
import { useRobotStatusContext } from '../hooks/useRobotStatus';
import { useAuth } from '../context/AuthContext';
import { canOpen } from '../components/navigation';
import { fontMono, layout } from '../theme';
import { clockTime } from '../utils/displayTime';

/** Keeps a render error in one panel from taking the page down; it keeps the panel's grid span. */
class PanelErrorBoundary extends Component<{ name: string; span?: Span; children: ReactNode }, { hasError: boolean }> {
  state = { hasError: false };

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.warn(`${this.props.name} panel error (non-critical):`, error, errorInfo);
  }

  render() {
    const span = this.props.span;
    return this.state.hasError
      ? <Box sx={{ gridColumn: { xs: '1 / -1', md: span ? `span ${span}` : '1 / -1' } }}><Alert severity="warning">{this.props.name} is temporarily unavailable</Alert></Box>
      : this.props.children;
  }
}

/** Phones show the next three runs; the full list is on the Runs tab. */
const PHONE_UP_NEXT = 3;

/** "Updated 8 s ago": on a phone through the tunnel, how fresh the numbers are matters more than the clock time. */
function UpdatedAgo({ at }: { at: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 5000); return () => clearInterval(timer); }, []);
  const seconds = Math.max(0, Math.round((now - at) / 1000));
  return <>Updated {seconds < 60 ? `${seconds} s` : `${Math.round(seconds / 60)} min`} ago</>;
}

/**
 * Overview on the 12-column grid: HxRun and PyHSL on the title row, what is running, then what is
 * next beside the runs on the robot. A hold is in the band above every page, not here. Below 600px
 * it is the phone's Now tab: one column in order of urgency (the hold, what is running, what is
 * next, clean tips) with instrument health only when something needs a look.
 * Only one of the two layouts is mounted, so each panel polls once.
 */
const Dashboard: React.FC = memo(() => {
  const { status, error } = useRobotStatusContext();
  const { user } = useAuth();
  const pyhsl = usePyHslStatus();
  const phone = useMediaQuery((theme: Theme) => theme.breakpoints.down('sm'), { noSsr: true });
  const canOpenScheduling = canOpen('/scheduling', user);
  const updated = status && <Typography sx={{ fontFamily: fontMono, fontSize: 12, color: 'text.secondary' }}>
    {phone ? <UpdatedAgo at={status.receivedAt} /> : `Updated ${clockTime(new Date(status.receivedAt))}`}
  </Typography>;
  if (phone) return <PageContent>
    <PageHeader title="Now" actions={updated} />
    <Stack spacing={`${layout.gutter}px`}>
      <PanelErrorBoundary name="Needs attention"><NeedsAttention status={status} /></PanelErrorBoundary>
      <PanelErrorBoundary name="Now running"><NowRunning status={status} error={error} /></PanelErrorBoundary>
      <PanelErrorBoundary name="PyHSL"><PyHslPanel status={pyhsl} canOpen={canOpenScheduling} /></PanelErrorBoundary>
      <PanelErrorBoundary name="Up next"><UpNext canOpenScheduling={canOpenScheduling} rows={PHONE_UP_NEXT} /></PanelErrorBoundary>
      {canOpenScheduling && <PanelErrorBoundary name="Clean tips"><CleanTips /></PanelErrorBoundary>}
      <PanelErrorBoundary name="Instrument health"><InstrumentProblems status={status} pyhsl={pyhsl} /></PanelErrorBoundary>
    </Stack>
  </PageContent>;
  return <PageContent>
    <PageHeader title="Overview" actions={<>
      <PanelErrorBoundary name="Instrument health"><InstrumentStates status={status} pyhsl={pyhsl} /></PanelErrorBoundary>
      {updated}
    </>} />
    <PageGrid>
      <PanelErrorBoundary name="Now running"><NowRunning status={status} error={error} /></PanelErrorBoundary>
      <PanelErrorBoundary name="PyHSL"><PyHslPanel status={pyhsl} canOpen={canOpenScheduling} /></PanelErrorBoundary>
    </PageGrid>
    {/* The last row reaches the screen bottom: both lists end on one edge and Runs on the robot shows as many rows as fit. */}
    <PageGrid fill sx={{ mt: `${layout.gutter}px` }}>
      <PanelErrorBoundary name="Up next" span={5}><UpNext canOpenScheduling={canOpenScheduling} span={5} /></PanelErrorBoundary>
      <PanelErrorBoundary name="Runs on the robot" span={7}><RobotRuns canOpenScheduling={canOpenScheduling} pyhsl={pyhsl} span={7} /></PanelErrorBoundary>
    </PageGrid>
  </PageContent>;
});

Dashboard.displayName = 'Dashboard';

export default Dashboard;
