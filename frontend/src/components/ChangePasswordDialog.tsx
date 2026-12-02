import React, { useState } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  Button,
  Box,
} from '@mui/material';
import { isAxiosError } from 'axios';
import { useAuth } from '@/context/AuthContext';
import { authAPI } from '@/services/api';
import StatusDialog from './StatusDialog';

interface ChangePasswordDialogProps {
  open: boolean;
  onClose: () => void;
  onSuccess?: () => void;
  requireChange?: boolean;
}

const ChangePasswordDialog: React.FC<ChangePasswordDialogProps> = ({
  open,
  onClose,
  onSuccess,
  requireChange = false,
}) => {
  const { changePassword, user, updateUser } = useAuth();
  // An account made from home has no lab PC password yet: it sets one without a current password.
  const setting = user?.has_lab_password === false;
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const handleClose = () => {
    if (loading) {
      return;
    }

    if (!requireChange) {
      onClose();
    }
  };

  const resetForm = () => {
    setCurrentPassword('');
    setNewPassword('');
    setConfirmPassword('');
    setError(null);
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();

    if (newPassword !== confirmPassword) {
      setError('New passwords do not match');
      return;
    }

    setLoading(true);
    setError(null);
    setSuccessMessage(null);

    try {
      if (setting) {
        await authAPI.setLabPassword(newPassword);
        updateUser({ has_lab_password: true });
        setSuccessMessage('Lab PC password set. Use it to sign in at the lab PC.');
      } else {
        await changePassword(currentPassword, newPassword);
        setSuccessMessage('Password changed successfully. You may continue using the app.');
      }
      if (onSuccess) {
        onSuccess();
      }
      resetForm();
      onClose();
    } catch (err) {
      if (isAxiosError(err)) {
        const message =
          err.response?.data?.error?.message ||
          err.response?.data?.message ||
          (setting ? 'Unable to set the password' : 'Incorrect current password');
        setError(message);
      } else {
        setError(setting ? 'Unable to set the password. Please try again.' : 'Unable to change password. Please try again.');
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <StatusDialog
        status={error ? { title: setting ? 'Unable to Set Password' : 'Unable to Change Password', message: error, severity: 'error' } : null}
        onClose={() => setError(null)}
      />
      <StatusDialog
        status={successMessage ? { title: 'Password Updated', message: successMessage, severity: 'success', autoCloseMs: 5000 } : null}
        onClose={() => setSuccessMessage(null)}
      />
      <Dialog open={open} onClose={handleClose} fullWidth maxWidth="xs">
      <DialogTitle>
        {requireChange ? 'Password Reset Required' : setting ? 'Set lab PC password' : 'Change Password'}
      </DialogTitle>
      <Box component="form" onSubmit={handleSubmit}>
        <DialogContent dividers>
          {!setting && <TextField
            fullWidth
            type="password"
            label="Current Password"
            value={currentPassword}
            onChange={(event) => setCurrentPassword(event.target.value)}
            margin="normal"
            required
            autoFocus
          />}
          <TextField
            fullWidth
            type="password"
            label="New Password"
            value={newPassword}
            onChange={(event) => setNewPassword(event.target.value)}
            margin="normal"
            required
            autoFocus={setting}
            inputProps={setting ? { minLength: 8 } : undefined}
            helperText="At least 8 characters."
          />
          <TextField
            fullWidth
            type="password"
            label="Confirm New Password"
            value={confirmPassword}
            onChange={(event) => setConfirmPassword(event.target.value)}
            margin="normal"
            required
          />
        </DialogContent>
        <DialogActions sx={{ px: 3, py: 2 }}>
          <Button
            onClick={handleClose}
            color="inherit"
            disabled={loading || requireChange}
          >
            Cancel
          </Button>
          <Button
            variant="contained"
            color="primary"
            type="submit"
            disabled={loading}
          >
            {loading ? 'Updating...' : setting ? 'Set password' : 'Update password'}
          </Button>
        </DialogActions>
      </Box>
      </Dialog>
    </>
  );
};

export default ChangePasswordDialog;
