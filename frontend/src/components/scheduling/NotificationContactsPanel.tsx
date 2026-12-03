import React, { useMemo, useState } from 'react';
import {
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  Stack,
  Switch,
  TextField,
  Tooltip,
} from '@mui/material';
import {
  Delete as DeleteIcon,
  Edit as EditIcon,
} from '@mui/icons-material';
import { NotificationContact, NotificationContactPayload } from '../../types/scheduling';
import StatusDialog, { StatusMessage } from '../StatusDialog';
import StatusChip from '../StatusChip';
import ReviewReason from '../ReviewReason';
import { EmptyRow, ListRow, Panel, type Span } from '../PageLayout';
import { layout } from '../../theme';

// Name, email, status, then Edit and Delete.
const contactColumns = 'minmax(0, 1fr) minmax(0, 1.4fr) auto 72px';

interface NotificationContactsPanelProps {
  span?: Span;
  contacts: NotificationContact[];
  onRefresh: (includeInactive: boolean) => Promise<{ contacts?: NotificationContact[]; error?: string }>;
  onCreate: (payload: NotificationContactPayload) => Promise<{ contact?: NotificationContact; error?: string }>;
  onUpdate: (
    contactId: string,
    payload: NotificationContactPayload,
  ) => Promise<{ contact?: NotificationContact; error?: string }>;
  onDelete: (contactId: string) => Promise<{ success: boolean; error?: string }>;
}

const defaultForm: NotificationContactPayload = {
  display_name: '',
  email_address: '',
  is_active: true,
};

const emailRegex = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

const NotificationContactsPanel: React.FC<NotificationContactsPanelProps> = ({
  span = 12,
  contacts,
  onRefresh,
  onCreate,
  onUpdate,
  onDelete,
}) => {
  const [includeInactive, setIncludeInactive] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingContact, setEditingContact] = useState<NotificationContact | null>(null);
  const [formData, setFormData] = useState<NotificationContactPayload>(defaultForm);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<StatusMessage | null>(null);

  const sortedContacts = useMemo(
    () =>
      [...contacts].sort((a, b) => {
        if (a.is_active !== b.is_active) {
          return a.is_active ? -1 : 1;
        }
        return a.display_name.localeCompare(b.display_name);
      }),
    [contacts],
  );

  const resetDialog = () => {
    setDialogOpen(false);
    setEditingContact(null);
    setFormData(defaultForm);
    setSaving(false);
  };

  const handleRefresh = async (
    inactive: boolean,
    options: { silentSuccess?: boolean; silentError?: boolean } = {}
  ) => {
    setRefreshing(true);
    const result = await onRefresh(inactive);
    setRefreshing(false);

    if (result.error) {
      if (!options.silentError) {
        setStatus({
          title: 'Refresh Failed',
          message: result.error,
          severity: 'error',
        });
      }
      return false;
    }

    if (!options.silentSuccess) {
      setStatus({
        title: 'Contacts Refreshed',
        message: 'Notification contacts updated.',
        severity: 'success',
        autoCloseMs: 4000,
      });
    }

    return true;
  };

  const handleToggleInactive = async (checked: boolean) => {
    setIncludeInactive(checked);
    await handleRefresh(checked);
  };

  const handleOpenCreate = () => {
    setEditingContact(null);
    setFormData(defaultForm);
    setDialogOpen(true);
  };

  const handleOpenEdit = (contact: NotificationContact) => {
    setEditingContact(contact);
    setFormData({
      display_name: contact.display_name,
      email_address: contact.email_address,
      is_active: contact.is_active,
    });
    setDialogOpen(true);
  };

  const validateForm = () => {
    if (!formData.display_name.trim()) {
      return 'Display name is required.';
    }
    if (!formData.email_address.trim()) {
      return 'Email address is required.';
    }
    if (!emailRegex.test(formData.email_address.trim())) {
      return 'Please provide a valid email address.';
    }
    return null;
  };

  const handleSubmit = async () => {
    const validationError = validateForm();
    if (validationError) {
      setStatus({
        title: editingContact ? 'Unable to update contact' : 'Unable to create contact',
        message: validationError,
        severity: 'warning',
      });
      return;
    }

    setSaving(true);
    const payload: NotificationContactPayload = {
      display_name: formData.display_name.trim(),
      email_address: formData.email_address.trim(),
      is_active: formData.is_active,
    };

    const result = editingContact
      ? await onUpdate(editingContact.contact_id, payload)
      : await onCreate(payload);

    setSaving(false);

    if (result.error) {
      setStatus({
        title: editingContact ? 'Update failed' : 'Creation failed',
        message: result.error,
        severity: 'error',
      });
      return;
    }

    const refreshed = await handleRefresh(includeInactive, {
      silentSuccess: true,
      silentError: true,
    });

    const successTitle = editingContact ? 'Contact updated' : 'Contact created';
    const successMessage = editingContact
      ? 'Notification contact updated successfully.'
      : 'Notification contact created successfully.';

    setStatus({
      title: successTitle,
      message: refreshed
        ? successMessage
        : `${successMessage}\n\nUnable to refresh the contact list automatically. Please try refreshing manually.`,
      severity: refreshed ? 'success' : 'warning',
      autoCloseMs: refreshed ? 4000 : undefined,
    });

    resetDialog();
  };

  const handleDelete = async (contact: NotificationContact) => {
    const confirmed = window.confirm(
      `Delete contact "${contact.display_name || contact.email_address}"? They will no longer receive scheduling alerts.`,
    );
    if (!confirmed) {
      return;
    }

    const result = await onDelete(contact.contact_id);
    if (result.error) {
      setStatus({
        title: 'Delete failed',
        message: result.error,
        severity: 'error',
      });
      return;
    }

    const refreshed = await handleRefresh(includeInactive, {
      silentSuccess: true,
      silentError: true,
    });

    setStatus({
      title: 'Contact deleted',
      message: refreshed
        ? 'Notification contact deleted successfully.'
        : 'Notification contact deleted. Unable to refresh the list automatically—please refresh manually.',
      severity: refreshed ? 'success' : 'warning',
      autoCloseMs: refreshed ? 4000 : undefined,
    });
  };

  return (
    <>
      {/* Show inactive, Refresh and Add contact stay together in the band. */}
      <Panel span={span} title="Notification Contacts" description="Who gets emails about scheduled runs" inset={false}
        actions={<>
          <FormControlLabel sx={{ mr: 0, '& .MuiFormControlLabel-label': { fontSize: 13, whiteSpace: 'nowrap' } }}
            control={<Switch size="small" checked={includeInactive} onChange={(event) => handleToggleInactive(event.target.checked)} />}
            label="Show inactive" />
          <Button size="small" startIcon={refreshing ? <CircularProgress size={16} /> : undefined} onClick={() => handleRefresh(includeInactive)} disabled={refreshing}>Refresh</Button>
          <Button size="small" variant="contained" onClick={handleOpenCreate}>Add contact</Button>
        </>}>
        <Box role="list" aria-label="Notification contacts">
          {sortedContacts.map((contact) => (
            <ListRow role="listitem" key={contact.contact_id} columns={contactColumns}
              sx={contact.review_reason ? { height: 'auto', minHeight: layout.row, py: 0.5 } : undefined}>
              <Box component="span" title={contact.display_name}>
                {contact.display_name}
                {contact.review_reason && <ReviewReason reason={contact.review_reason} />}
              </Box>
              <Box component="span" title={contact.email_address} sx={{ color: 'text.secondary' }}>{contact.email_address}</Box>
              <Box component="span">
                {contact.review_reason ? <StatusChip tone="attention" label="Needs review" />
                  : <StatusChip tone={contact.is_active ? 'completed' : 'neutral'} label={contact.is_active ? 'Active' : 'Inactive'} />}
              </Box>
              <Stack direction="row" spacing={0.5} justifyContent="flex-end">
                <Tooltip title="Edit contact">
                  <IconButton size="small" aria-label={`Edit ${contact.display_name}`} onClick={() => handleOpenEdit(contact)}><EditIcon fontSize="small" /></IconButton>
                </Tooltip>
                <Tooltip title="Delete contact">
                  <IconButton size="small" aria-label={`Delete ${contact.display_name}`} onClick={() => handleDelete(contact)}><DeleteIcon fontSize="small" /></IconButton>
                </Tooltip>
              </Stack>
            </ListRow>
          ))}
          {sortedContacts.length === 0 && <EmptyRow>No contacts.</EmptyRow>}
        </Box>

      <Dialog open={dialogOpen} onClose={saving ? undefined : resetDialog} fullWidth maxWidth="sm" sx={{ '@media (max-width: 599px)': { '& .MuiDialog-paper': { m: 0, width: '100%', maxWidth: '100%', height: '100dvh', maxHeight: '100dvh', borderRadius: 0 } } }}>
        <DialogTitle>{editingContact ? 'Edit Contact' : 'Add Contact'}</DialogTitle>
        <DialogContent dividers>
          <Stack spacing={2.5} sx={{ pt: 1 }}>
            <TextField
              label="Display Name"
              value={formData.display_name}
              onChange={(event) => setFormData((prev) => ({ ...prev, display_name: event.target.value }))}
              fullWidth
              autoFocus
            />
            <TextField
              label="Email Address"
              value={formData.email_address}
              onChange={(event) => setFormData((prev) => ({ ...prev, email_address: event.target.value }))}
              type="email"
              fullWidth
            />
            <FormControlLabel
              control={
                <Switch
                  checked={Boolean(formData.is_active)}
                  onChange={(event) => setFormData((prev) => ({ ...prev, is_active: event.target.checked }))}
                />
              }
              label="Active"
            />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={resetDialog} disabled={saving}>
            Cancel
          </Button>
          <Button
            onClick={handleSubmit}
            variant="contained"
            startIcon={saving ? <CircularProgress size={18} /> : undefined}
            disabled={saving}
          >
            {editingContact ? 'Save changes' : 'Create contact'}
          </Button>
        </DialogActions>
      </Dialog>
      </Panel>
      <StatusDialog status={status} onClose={() => setStatus(null)} />
    </>
  );
};

export default NotificationContactsPanel;
