import React from 'react';
import { Link } from 'react-router-dom';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import ToggleButton from '@mui/material/ToggleButton';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import Typography from '@mui/material/Typography';
import { PageContent, PageGrid, PageHeader, Panel } from '../components/PageLayout';
import ChangePasswordDialog from '../components/ChangePasswordDialog';
import StatusChip from '../components/StatusChip';
import { type StatusTone } from '../theme';
import { type AccessFromHome, useAuth } from '../context/AuthContext';
import { type Appearance, useAppearance } from '../context/AppearanceContext';
import { authAPI, unwrapData } from '../services/api';
import { requestErrorMessage } from '../services/requestError';

const appearances: { value: Appearance; label: string }[] = [
  { value: 'system', label: 'System' }, { value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' },
];

const homeAccess: Partial<Record<AccessFromHome, { tone: StatusTone; label: string }>> = {
  asked: { tone: 'running', label: 'Waiting for approval' },
  could_not_send: { tone: 'attention', label: 'Not sent' },
  approved: { tone: 'completed', label: 'Approved' },
};

/** The phone home of the desktop rail's account menu and appearance control, plus access from home. */
export default function AccountPage() {
  const { user, logout, updateUser } = useAuth();
  const { preference, setPreference } = useAppearance();
  const [passwordOpen, setPasswordOpen] = React.useState(false);
  const [asking, setAsking] = React.useState(false);
  const [askError, setAskError] = React.useState('');
  const roleLabel = user?.role ? user.role.charAt(0).toUpperCase() + user.role.slice(1) : '';
  // Phones stack the actions as full-width 44px buttons; wider screens put them on one line.
  const action = { minHeight: 44, justifyContent: { xs: 'flex-start', sm: 'center' } } as const;
  const state = user?.access_from_home ?? 'none';
  const access = homeAccess[state];
  const canAsk = state === 'none' || state === 'could_not_send';
  const askForAccess = async () => {
    setAsking(true);
    setAskError('');
    try {
      const reply = unwrapData<{ access_from_home: AccessFromHome }>(await authAPI.requestAccess());
      updateUser({ access_from_home: reply.access_from_home });
    } catch (cause) {
      setAskError(requestErrorMessage(cause, 'The request could not be sent'));
    } finally {
      setAsking(false);
    }
  };
  return <PageContent variant="task">
    <PageHeader title="Account" />
    <PageGrid>
      <Panel title="Signed in" span={12}>
        <Box sx={{ display: 'flex', flexDirection: { xs: 'column', sm: 'row' }, alignItems: { xs: 'stretch', sm: 'center' }, gap: { xs: 2, sm: 1 } }}>
          <Box sx={{ minWidth: 0, mr: { sm: 'auto' } }}>
            <Typography sx={{ fontSize: 16, fontWeight: 600, overflowWrap: 'anywhere' }}>{user?.username}</Typography>
            <Typography variant="body2" color="text.secondary">{roleLabel}</Typography>
          </Box>
          <Button variant="outlined" sx={action} onClick={() => setPasswordOpen(true)}>
            {user?.has_lab_password === false ? 'Set lab PC password' : 'Change password'}
          </Button>
          <Button variant="outlined" sx={action} component={Link} to="/about">About</Button>
          <Button variant="outlined" color="error" sx={action} onClick={() => logout()}>Log out</Button>
        </Box>
      </Panel>
      <Panel title="Access from home" span={12} headerExtra={access && <StatusChip tone={access.tone} label={access.label} />}>
        <Box sx={{ display: 'flex', flexDirection: { xs: 'column', sm: 'row' }, alignItems: { xs: 'stretch', sm: 'center' }, gap: { xs: 2, sm: 1 } }}>
          <Typography sx={{ minWidth: 0, mr: { sm: 'auto' }, fontSize: 16, fontWeight: 600, overflowWrap: 'anywhere' }}>{user?.email || 'No email'}</Typography>
          {canAsk && <Button variant="outlined" sx={action} disabled={asking || !user?.email} onClick={() => void askForAccess()}>Ask for access from home</Button>}
        </Box>
        {askError && <Alert severity="error" sx={{ mt: 2 }}>{askError}</Alert>}
      </Panel>
      <Panel title="Appearance" span={12}>
        <ToggleButtonGroup exclusive aria-label="Appearance" value={preference} sx={{ width: { xs: '100%', sm: 'auto' } }}
          onChange={(_, value: Appearance | null) => { if (value) setPreference(value); }}>
          {appearances.map(option => <ToggleButton key={option.value} value={option.value} sx={{ minHeight: 44, flex: { xs: 1, sm: 'none' }, px: 3 }}>{option.label}</ToggleButton>)}
        </ToggleButtonGroup>
      </Panel>
    </PageGrid>
    <ChangePasswordDialog open={passwordOpen} onClose={() => setPasswordOpen(false)} />
  </PageContent>;
}
