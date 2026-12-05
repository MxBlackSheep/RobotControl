import { useEffect, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, LinearProgress, MenuItem, Stack, TextField, Tooltip } from '@mui/material';
import { ContentCopy } from '@mui/icons-material';
import { adminAPI, unwrapData } from '../services/api';
import { requestErrorMessage } from '../services/requestError';
import { fontMono } from '../theme';
import { EmptyRow, ListRow, Panel } from './PageLayout';
import { dayTime } from '../utils/displayTime';

/** A Cloudflare sign-in with no local account yet, waiting for an admin to link, create or dismiss it. */
interface PendingIdentity { id: number; email: string; sub: string; first_seen_at: string; last_seen_at: string }
/** The local accounts Link can choose from; `user_id` is the account's numeric ID as a string. */
export interface LinkableAccount { user_id?: string; username: string; email?: string }

type Review = { identity: PendingIdentity; action: 'link' | 'create' };

// Email, subject, first and last seen, then the actions.
const pendingColumns = { xs: 'minmax(0, 1fr) auto', md: 'minmax(0, 1.4fr) minmax(0, 1fr) 170px 170px auto' };
const shortSub = (sub: string) => (sub.length > 14 ? `${sub.slice(0, 8)}…${sub.slice(-4)}` : sub);

/** Cloudflare sign-ins that reached RobotControl without a matching account. Reviewing one refreshes the account list. */
export default function PendingIdentities({ accounts, onAccountsChanged }: { accounts: LinkableAccount[]; onAccountsChanged: () => void }) {
  const [identities, setIdentities] = useState<PendingIdentity[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [review, setReview] = useState<Review | null>(null);
  const [userId, setUserId] = useState('');
  const [username, setUsername] = useState('');
  const [role, setRole] = useState<'user' | 'admin'>('user');
  const [busy, setBusy] = useState(false);
  const [reviewError, setReviewError] = useState('');

  const load = async () => {
    setLoading(true);
    try { setIdentities(unwrapData<PendingIdentity[]>(await adminAPI.getPendingIdentities()) ?? []); setError(''); }
    catch (cause) { setError(requestErrorMessage(cause, 'Pending sign-ins unavailable')); }
    finally { setLoading(false); }
  };
  useEffect(() => { void load(); }, []);

  const open = (identity: PendingIdentity, action: Review['action']) => {
    setReview({ identity, action }); setUserId(''); setUsername(''); setRole('user'); setReviewError('');
  };
  const close = () => { if (!busy) setReview(null); };

  // A refused request leaves the item queued and the dialog open with the server's reason.
  const resolve = async (identity: PendingIdentity, request: () => Promise<unknown>, fallback: string, accountsChanged: boolean) => {
    setBusy(true); setReviewError(''); setError('');
    try {
      await request();
      setReview(null);
      if (accountsChanged) onAccountsChanged();
      setIdentities(current => current.filter(item => item.id !== identity.id));
    } catch (cause) {
      const message = requestErrorMessage(cause, fallback);
      if (review) setReviewError(message); else setError(message);
    } finally { setBusy(false); }
  };

  const submit = () => {
    if (!review) return;
    const { identity, action } = review;
    if (action === 'link') void resolve(identity, () => adminAPI.linkPendingIdentity(identity.id, Number(userId)), 'Failed to link the account', true);
    else void resolve(identity, () => adminAPI.createPendingAccount(identity.id, username.trim(), role), 'Failed to create the account', true);
  };
  const dismiss = (identity: PendingIdentity) =>
    void resolve(identity, () => adminAPI.dismissPendingIdentity(identity.id), 'Failed to dismiss the sign-in', false);
  const copy = (sub: string) => { void navigator.clipboard?.writeText(sub).catch(() => undefined); };

  const linkable = accounts.filter(account => account.user_id);
  const ready = review?.action === 'link' ? !!userId : username.trim().length >= 3;

  return <Panel span={12} title={`${identities.length} pending ${identities.length === 1 ? 'sign-in' : 'sign-ins'}`} label="Pending Cloudflare sign-ins" inset={false}
    actions={<Button size="small" onClick={() => void load()} disabled={loading}>Refresh</Button>}>
    {loading && <LinearProgress />}
    {error && <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>}
    <Box role="list" aria-label="Pending Cloudflare sign-ins">
      {identities.map(identity => (
        <ListRow role="listitem" key={identity.id} columns={pendingColumns}>
          <Box component="span" title={identity.email} sx={{ fontWeight: 500 }}>{identity.email}</Box>
          <Stack direction="row" alignItems="center" gap={0.5} sx={{ display: { xs: 'none', md: 'flex' } }}>
            <Box component="span" title={identity.sub} sx={{ fontFamily: fontMono, color: 'text.secondary' }}>{shortSub(identity.sub)}</Box>
            <Tooltip title="Copy subject"><IconButton size="small" aria-label={`Copy subject for ${identity.email}`} onClick={() => copy(identity.sub)}><ContentCopy fontSize="inherit" /></IconButton></Tooltip>
          </Stack>
          <Box component="span" sx={{ display: { xs: 'none', md: 'block' }, color: 'text.secondary' }}>First {dayTime(identity.first_seen_at)}</Box>
          <Box component="span" sx={{ display: { xs: 'none', md: 'block' }, color: 'text.secondary' }}>Last {dayTime(identity.last_seen_at)}</Box>
          <Stack direction="row" gap={1} justifyContent="flex-end">
            <Button size="small" variant="outlined" disabled={busy} onClick={() => open(identity, 'link')} aria-label={`Link ${identity.email}`}>Link</Button>
            <Button size="small" variant="outlined" disabled={busy} onClick={() => open(identity, 'create')} aria-label={`Create account for ${identity.email}`}>Create</Button>
            <Button size="small" disabled={busy} onClick={() => dismiss(identity)} aria-label={`Dismiss ${identity.email}`}>Dismiss</Button>
          </Stack>
        </ListRow>
      ))}
      {!loading && !error && identities.length === 0 && <EmptyRow>No pending sign-ins.</EmptyRow>}
    </Box>

    <Dialog open={!!review} onClose={close} fullWidth maxWidth="xs">
      <DialogTitle>{review?.action === 'link' ? 'Link to an existing account' : 'Create an account'}</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <TextField label="Cloudflare email" value={review?.identity.email ?? ''} size="small" InputProps={{ readOnly: true }} />
          {review?.action === 'link'
            ? <TextField select label="Account" size="small" value={userId} disabled={busy} onChange={event => setUserId(event.target.value)}>
                {linkable.map(account => <MenuItem key={account.user_id} value={account.user_id}>
                  {account.username}{account.email ? ` (${account.email})` : ''}
                </MenuItem>)}
              </TextField>
            : <>
                <TextField label="Username" size="small" value={username} disabled={busy} autoFocus inputProps={{ maxLength: 100 }}
                  onChange={event => setUsername(event.target.value)} />
                <TextField select label="Role" size="small" value={role} disabled={busy} onChange={event => setRole(event.target.value as 'user' | 'admin')}>
                  <MenuItem value="user">User</MenuItem>
                  <MenuItem value="admin">Admin</MenuItem>
                </TextField>
              </>}
          {reviewError && <Alert severity="error">{reviewError}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={busy}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={busy || !ready}>
          {review?.action === 'link' ? 'Link' : 'Create'}
        </Button>
      </DialogActions>
    </Dialog>
  </Panel>;
}
