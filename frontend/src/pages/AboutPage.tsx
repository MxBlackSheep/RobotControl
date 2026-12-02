import { ListRow, PageContent, PageGrid, PageHeader, Panel, ReadProblem } from '../components/PageLayout';
import React, { useCallback, useEffect, useRef, useState } from 'react';

import Typography from '@mui/material/Typography';
import Button from '@mui/material/Button';
import Box from '@mui/material/Box';
import { fontMono } from '../theme';
import { systemAPI, type AboutInfo } from '../services/api';
import { requestErrorMessage } from '../services/requestError';

const GITHUB_URL = 'https://github.com/MxBlackSheep/Shou_OrchestrationSoftware';

/** Label and value rows; a value that runs out of room ends in an ellipsis with the full text as its tooltip. */
function InfoRow({ label, value, last = false }: { label: string; value: string; last?: boolean }) {
  return <ListRow columns={{ xs: '112px minmax(0, 1fr)', sm: '160px minmax(0, 1fr)' }} sx={last ? { borderBottom: 0 } : undefined}>
    <Box component="span" sx={{ color: 'text.secondary' }}>{label}</Box>
    <Box component="span" title={value} sx={{ fontFamily: fontMono }}>{value}</Box>
  </ListRow>;
}

function VersionPanel() {
  const [about, setAbout] = useState<AboutInfo | null>(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const request = useRef<AbortController>();
  const load = useCallback(() => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setPending(true);
    systemAPI.getAbout(controller.signal)
      .then(response => { if (!controller.signal.aborted) { setAbout(response.data); setError(''); } })
      .catch(reason => { if (!controller.signal.aborted) setError(requestErrorMessage(reason, 'Could not read the versions.')); })
      .finally(() => { if (!controller.signal.aborted) setPending(false); });
  }, []);
  useEffect(() => { load(); return () => request.current?.abort(); }, [load]);
  // Until the first reading every value is a dash; a failed refresh keeps the last reading.
  const unknown = '—';
  const build = about && (about.robotcontrol_build === 'packaged' ? 'Packaged build' : 'Development build');
  const packages = !about ? unknown : about.packages.length
    ? about.packages.map(item => `${item.name} ${item.version}`).join(' · ') : 'None installed';
  return <Panel span={12} title="Version & environment" inset={false}>
    {error && <ReadProblem error={error} stale={Boolean(about)} onRetry={load} pending={pending} />}
    <InfoRow label="RobotControl" value={about ? `${about.robotcontrol_version} · ${build}` : unknown} />
    <InfoRow label="PyHSL" value={about?.pyhsl_release ?? unknown} />
    <InfoRow label="Lab packages" value={packages} last={!about?.data_folder} />
    {about?.data_folder && <InfoRow label="Data folder" value={about.data_folder} last />}
  </Panel>;
}

const AboutPage: React.FC = () => {
  return (
    <PageContent variant="task">
      <PageHeader title="About" />
      <PageGrid>
        <VersionPanel />

        <Panel span={12} title="Project repository" inset={false}>
          <ListRow columns="minmax(0, 1fr) auto" sx={{ borderBottom: 0 }}>
            <Box component="span" title={GITHUB_URL} sx={{ fontFamily: fontMono }}>{GITHUB_URL.replace('https://', '')}</Box>
            <Button size="small" variant="contained" href={GITHUB_URL} target="_blank" rel="noopener noreferrer">View repository</Button>
          </ListRow>
        </Panel>

        {/* LGPL notice for the bundled encoder; keep the build name in step with build_scripts/fetch_ffmpeg.py. */}
        <Panel span={12} title="Open-source components">
          <Typography variant="body2" color="text.secondary">
            RobotControl includes FFmpeg (build n9.0.2-17, LGPL 3.0) with OpenH264 (BSD) as
            ffmpeg.exe beside RobotControl.exe, for camera live view. Licences, source locations
            and build details are in the THIRD_PARTY_NOTICES folder of the installation.
          </Typography>
        </Panel>
      </PageGrid>
    </PageContent>
  );
};

export default AboutPage;
