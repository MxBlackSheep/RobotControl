import React, { useState } from 'react';
import { Box, Button, MenuItem, Stack, TextField } from '@mui/material';
import { ListRow } from './PageLayout';
import { fontMono } from '../theme';

/** Label, value, a grey note and the row's action, one 40px line (Settings: folders, connections, packages). */
export const settingColumns = { xs: 'minmax(0, 2fr) minmax(0, 3fr) auto', md: '200px minmax(0, 1fr) minmax(0, 1fr) auto' };
const hideOnPhone = { display: { xs: 'none', md: 'block' } } as const;

/** One read-only setting line: what it is, its value, a note, and an optional action at its end. */
export function SettingLine({ label, value, note, noteTone, mono = true, action }: {
  label: string; value: React.ReactNode; note?: React.ReactNode; noteTone?: 'error'; mono?: boolean; action?: React.ReactNode;
}) {
  return <ListRow columns={settingColumns}>
    <Box component="span" title={label} sx={{ color: 'text.secondary' }}>{label}</Box>
    <Box component="span" title={typeof value === 'string' ? value : undefined} sx={mono ? { fontFamily: fontMono } : undefined}>{value}</Box>
    <Box component="span" title={typeof note === 'string' ? note : undefined} sx={{ color: noteTone === 'error' ? 'error.main' : 'text.secondary', ...hideOnPhone }}>{note}</Box>
    {action ?? <span />}
  </ListRow>;
}

/**
 * One editable setting: Change opens the value in place with Save and Cancel; the caller saves.
 * `options` makes it a choice (the value is the option's value) instead of free text.
 */
export function SettingRow({ label, value, display, note, inputLabel, changeLabel, options, mono = true, onSave }: {
  label: string; value?: string; display?: string; note?: React.ReactNode; inputLabel: string; changeLabel?: string;
  options?: { value: string; label: string }[]; mono?: boolean; onSave: (value: string) => Promise<void>;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { await onSave(draft!.trim()); setDraft(null); } catch { /* The caller shows why; the draft stays. */ } finally { setBusy(false); }
  };
  if (draft === null) return <SettingLine label={label} value={value === undefined ? '…' : display ?? value} note={note} mono={mono}
    action={<Button size="small" variant="outlined" disabled={value === undefined} aria-label={changeLabel} onClick={() => setDraft(value!)}>Change</Button>} />;
  return <ListRow columns={settingColumns} sx={{ height: 'auto', minHeight: 48, py: 0.5 }}>
    <Box component="span" title={label} sx={{ color: 'text.secondary' }}>{label}</Box>
    <Box sx={{ gridColumn: { md: 'span 2' } }}>
      <TextField size="small" fullWidth select={Boolean(options)} value={draft} disabled={busy} autoFocus inputProps={{ 'aria-label': inputLabel }}
        onChange={event => setDraft(event.target.value)} sx={mono ? { '& input': { fontFamily: fontMono, fontSize: 13 } } : undefined}>
        {options?.map(option => <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>)}
      </TextField>
    </Box>
    <Stack direction="row" gap={1}>
      <Button size="small" variant="contained" disabled={busy || !draft.trim() || draft.trim() === value} onClick={() => void save()}>Save</Button>
      <Button size="small" disabled={busy} onClick={() => setDraft(null)}>Cancel</Button>
    </Stack>
  </ListRow>;
}
