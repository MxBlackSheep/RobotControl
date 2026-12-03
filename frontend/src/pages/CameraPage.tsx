import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { Box, Typography, Button, Paper, Stack, LinearProgress, CircularProgress } from '@mui/material';
import CameraControls, { useCameraControl } from '../components/CameraControls';
import CameraViewport from '../components/CameraViewport';
import { createFrameStore } from '../components/LiveFrame';
import { useAuth } from '../context/AuthContext';
import { useModuleSection } from '../components/navigation';
import SectionPanel from '../components/SectionPanel';
import { PageContent, PageHeader } from '../components/PageLayout';
import StatusChip from '../components/StatusChip';
import StatusDialog from '../components/StatusDialog';
import { api } from '@/services/api';
import { useLiveViewSocket } from '../hooks/useLiveViewSocket';
import { useRecordingDownload } from '../hooks/useRecordingDownload';
import VideoArchiveTab, { fileSize, type ExperimentFolder } from '../components/camera/VideoArchiveTab';

/**
 * Layout for the camera's four functions, each with its own owner: live view (useLiveViewSocket),
 * camera status and setup (useCameraControl), the archive list (the one request below) and
 * downloads (useRecordingDownload). Live view is the picture for everyone; Camera setup is admin only.
 */
const CameraPage: React.FC = () => {
  const { user } = useAuth();
  const [currentTab] = useModuleSection('/camera', user);

  const frameStore = useMemo(createFrameStore, []);
  const [hasFrame, setHasFrame] = useState(false);
  const setCurrentFrame = useCallback((value: VideoFrame | null) => {
    const changedAvailability = Boolean(frameStore.getSnapshot()) !== Boolean(value);
    frameStore.set(value);
    if (changedAvailability) setHasFrame(Boolean(value));
  }, [frameStore]);
  const handleSourceChange = useCallback(() => setCurrentFrame(null), [setCurrentFrame]);
  const camera = useCameraControl({ active: currentTab !== 1, onSourceChange: handleSourceChange });
  const live = useLiveViewSocket(setCurrentFrame);
  const download = useRecordingDownload();

  const [experimentFolders, setExperimentFolders] = useState<ExperimentFolder[]>([]);
  const [archiveLoading, setArchiveLoading] = useState(true);
  const [archiveError, setArchiveError] = useState('');
  const loadRecordings = async () => {
    setArchiveLoading(true);
    setArchiveError('');
    try {
      const { data } = await api.get('/api/camera/recordings');
      setExperimentFolders(data.data?.experiment_folders || []);
    } catch (err) {
      console.error('Error loading experiment folders:', err);
      setArchiveError('Failed to load experiment folders');
    } finally {
      setArchiveLoading(false);
    }
  };
  // Only the archive section lists recordings.
  useEffect(() => {
    if (currentTab === 1) void loadRecordings();
  }, [currentTab]);

  const viewing = live.state !== 'idle';
  const progress = download.progress;
  const capture = camera.health?.capture_state;
  // The recording state always; the camera's only when it is not giving a normal picture.
  const badges = <Box component="span" sx={{ display: 'flex', gap: 1 }}>
    <StatusChip tone={camera.recording.tone} label={camera.recording.phrase} />
    {capture && capture !== 'connected' && <StatusChip tone={camera.camera.tone} label={camera.camera.phrase} />}
  </Box>;
  const start = <Button variant="contained" size="large" onClick={live.start} disabled={live.busy || Boolean(live.unsupported)}>
    {live.busy ? <CircularProgress size={20} /> : 'Start my live view'}
  </Button>;
  // Only an in-between state needs words: a moving picture shows connected, but a dropped view can still show its last picture.
  const controls = <>
    {viewing && live.state !== 'connected' && <StatusChip tone="neutral" label={`My view: ${live.state}`} />}
    {viewing && <>
      <Button size="small" variant="outlined" onClick={live.stop} disabled={live.busy}>
        {live.busy ? <CircularProgress size={16} /> : 'Stop my live view'}
      </Button>
      <Button size="small" onClick={live.reconnect} disabled={live.busy}>Reconnect live view</Button>
    </>}
  </>;

  return (
    <PageContent variant="inspection">
      <PageHeader title="Camera" />

      {/* The row's Download button is the retry. */}
      <StatusDialog
        status={download.error ? { title: 'Download failed', message: download.error, severity: 'error' } : null}
        onClose={download.clearError}
      />

      {progress && (
        <Paper sx={{ mb: 3, p: 2 }}>
          <Stack spacing={1.5}>
            <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 2, flexWrap: 'wrap' }}>
              <Typography variant="subtitle1" sx={{ wordBreak: 'break-word' }}>Downloading {progress.filename}</Typography>
              <Button size="small" color="warning" variant="outlined" onClick={download.cancel}>Cancel</Button>
            </Box>
            <Typography variant="body2" color="text.secondary">
              {progress.total ? `${fileSize(progress.received)} / ${fileSize(progress.total)}` : `${fileSize(progress.received)} downloaded`}
              {progress.retrying ? ' · Reconnecting...' : ''}
            </Typography>
            <LinearProgress variant={progress.total ? 'determinate' : 'indeterminate'}
              value={progress.total ? Math.min(100, (progress.received / progress.total) * 100) : undefined} />
          </Stack>
        </Paper>
      )}

      <SectionPanel active={currentTab === 1}>
        <VideoArchiveTab
          experimentFolders={experimentFolders}
          loading={archiveLoading}
          error={archiveError}
          onRefresh={() => void loadRecordings()}
          onDownloadVideo={download.start}
          downloadingFilename={progress?.filename ?? null}
          downloadBusy={Boolean(progress)}
        />
      </SectionPanel>

      <SectionPanel active={currentTab === 2}>
        <CameraControls control={camera} />
      </SectionPanel>

      <SectionPanel active={currentTab === 0}>
        <CameraViewport
          store={frameStore}
          hasFrame={hasFrame}
          connection={live.unsupported ? 'unavailable' : live.state}
          error={live.unsupported || camera.error || live.error}
          badges={badges}
          start={!viewing && start}
          controls={viewing && controls}
        />
      </SectionPanel>
    </PageContent>
  );
};

export default CameraPage;
