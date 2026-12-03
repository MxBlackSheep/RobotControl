import DetailClose from './DetailClose';
import React, { useState, useEffect, useRef } from 'react';
import {
  Box,
  Card,
  CardContent,
  Typography,
  Button,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Stack,
  Checkbox,
  FormControlLabel,
  Divider,
  Alert,
  CircularProgress,
  LinearProgress,
  TextField,
  Paper,
  List,
  ListItem,
  ListItemButton,
  ListItemText,
  ListItemIcon,
} from '@mui/material';
import StatusChip from './StatusChip';
import InspectionWorkspace from './InspectionWorkspace';
import { DetailTitle, EmptyRow, ListRow, Panel, PanelLabel, StatusDot } from './PageLayout';
import { fontMono } from '../theme';
import useTheme from '@mui/material/styles/useTheme';
import useMediaQuery from '@mui/material/useMediaQuery';
import {
  Warning as WarningIcon,
  Folder as FolderIcon,
  InsertDriveFile as FileIcon,
} from '@mui/icons-material';
import LoadingSpinner from './LoadingSpinner';
import { api } from '../services/api';
import { classifyRequestError, isConnectionProblem, requestErrorMessage } from '../services/requestError';
import { activateMaintenance, clearMaintenance } from '@/utils/MaintenanceManager';
import StatusDialog, { StatusMessage } from './StatusDialog';

interface BackupFile {
  filename: string;
  file_path?: string;
  file_size: number;
  file_size_formatted: string;
  created_date: string;
  description?: string;
  is_valid: boolean;
  database_name?: string;
  sql_server?: string;
  timestamp?: string;
}

interface FileSystemItem {
  name: string;
  path: string;
  is_directory: boolean;
  size?: number;
  size_formatted?: string;
  modified_date?: string;
  is_backup_file?: boolean;
}

interface FileExplorerProps {
  open: boolean;
  onClose: () => void;
  onSelect: (filePath: string) => void;
}

interface DatabaseRestoreProps {
  onError?: (error: string) => void;
}

// The backend restore allows 600 s; include a minute for response/recovery overhead.
const RESTORE_REQUEST_TIMEOUT_MS = (600 + 60) * 1000;
// BACKUP_TIMEOUT in backend/services/backup.py is 300 s. Backups are local-only, so no
// tunnel (Cloudflare cuts at 100 s) sits between this page and the server.
const BACKUP_REQUEST_TIMEOUT_MS = (300 + 30) * 1000;

const FileExplorer: React.FC<FileExplorerProps> = ({ open, onClose, onSelect }) => {
  const [currentPath, setCurrentPath] = useState('C:\\');
  const [pathInput, setPathInput] = useState(currentPath);
  const requestRef = useRef(0);
  const [browseError, setBrowseError] = useState<string | null>(null);
  const [items, setItems] = useState<FileSystemItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedFile, setSelectedFile] = useState<FileSystemItem | null>(null);
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));

  useEffect(() => {
    if (open) void loadDirectory(currentPath);
    return () => { requestRef.current += 1; };
  }, [open]);

  const loadDirectory = async (path: string) => {
    const normalizedPath = /^[a-z]:$/i.test(path.trim()) ? `${path.trim()}\\` : path.trim();
    const request = ++requestRef.current;
    setCurrentPath(normalizedPath);
    setPathInput(normalizedPath);
    setSelectedFile(null);
    setBrowseError(null);
    setLoading(true);
    try {
      const response = await api.get('/api/system/browse', {
        params: { path: normalizedPath, filter: '.bck' }
      });
      if (request !== requestRef.current) return;
      // The server's resolved path keeps Parent directory correct for typed "/" or ".." paths.
      const resolvedPath = response.data.data.current_path || normalizedPath;
      setCurrentPath(resolvedPath);
      // Keep a newer draft typed while this directory was loading.
      setPathInput(draft => draft === normalizedPath ? resolvedPath : draft);
      setItems(response.data.data.items || []);
    } catch (err: any) {
      if (request !== requestRef.current) return;
      // /api/system/browse answers with ResponseFormatter's error body; auth failures use FastAPI's `detail`.
      const body = err.response?.data;
      const details = typeof body?.error?.details === 'string' ? body.error.details : undefined;
      setBrowseError(details || body?.message || body?.detail
        || 'Could not load this directory. Check the path and try again.');
      setItems([]);
    } finally {
      if (request === requestRef.current) setLoading(false);
    }
  };

  const navigateToParent = () => {
    const path = currentPath.replace(/[\\/]+$/, '');
    const separator = Math.max(path.lastIndexOf('\\'), path.lastIndexOf('/'));
    if (separator < 0) return;
    const parent = path.slice(0, separator);
    void loadDirectory(/^[a-z]:$/i.test(parent) ? `${parent}\\` : parent || currentPath);
  };

  const handleItemClick = (item: FileSystemItem) => {
    if (item.is_directory) {
      void loadDirectory(item.path);
    } else if (item.name.toLowerCase().endsWith('.bck')) {
      setSelectedFile(item);
    }
  };

  const handleSelect = () => {
    if (selectedFile) {
      onSelect(selectedFile.path);
      onClose();
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth fullScreen={fullScreen}>
      <DialogTitle>Browse for .bck backup files</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TextField
            label="Current folder"
            value={pathInput}
            onChange={(e) => setPathInput(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && void loadDirectory(pathInput)}
            fullWidth
            size="small"
          />

          <Stack direction="row" spacing={1}>
            <Button size="small" onClick={() => void loadDirectory(pathInput)}>Go</Button>
            <Button
              size="small"
              onClick={navigateToParent}
              disabled={/^[a-z]:\\$/i.test(currentPath)}
            >
              Parent directory
            </Button>
            <Button
              size="small"
              onClick={() => loadDirectory(currentPath)}
              disabled={loading}
            >
              Refresh
            </Button>
          </Stack>

          {browseError && <Alert severity="error">{browseError}</Alert>}
          {loading ? (
            <LoadingSpinner message="Loading backup files..." minHeight={200} />
          ) : (
            <Paper sx={{ maxHeight: 400, overflow: 'auto' }}>
              <List dense>
                {items.length === 0 ? (
                  <ListItem>
                    <ListItemText 
                      primary="No items found"
                      secondary="No directories or .bck files in this location" 
                    />
                  </ListItem>
                ) : (
                  items.map((item, index) => (
                    <ListItem key={index} disablePadding>
                      <ListItemButton
                        onClick={() => handleItemClick(item)}
                        selected={selectedFile?.path === item.path}
                        disabled={!item.is_directory && !item.name.toLowerCase().endsWith('.bck')}
                      >
                        <ListItemIcon>
                          {item.is_directory ? (
                            <FolderIcon color="primary" />
                          ) : item.name.toLowerCase().endsWith('.bck') ? (
                            <FileIcon color="secondary" />
                          ) : (
                            <FileIcon sx={{ opacity: 0.5 }} />
                          )}
                        </ListItemIcon>
                        <ListItemText
                          primary={item.name}
                          secondary={
                            item.is_directory
                              ? undefined
                              : `${item.size_formatted || ''} ${item.modified_date ? `•${item.modified_date}` : ''}`
                          }
                        />
                      </ListItemButton>
                    </ListItem>
                  ))
                )}
              </List>
            </Paper>
          )}
        </Stack>
      </DialogContent>
      <DialogActions
        sx={{
          px: { xs: 2, sm: 3 },
          py: { xs: 2, sm: 2 },
          flexWrap: 'wrap',
          gap: 1,
          justifyContent: fullScreen ? 'flex-start' : 'flex-end'
        }}
      >
        <Button
          onClick={onClose}
          sx={{ flex: { xs: '1 1 100%', sm: '0 0 auto' } }}
        >
          Cancel
        </Button>
        <Button
          onClick={handleSelect}
          variant="contained"
          disabled={!selectedFile}
          sx={{ flex: { xs: '1 1 100%', sm: '0 0 auto' } }}
        >
          Select file
        </Button>
      </DialogActions>
    </Dialog>
  );
};

/** Mounted only for an admin or a local session (DatabasePage); the server decides each request. */
const DatabaseRestore: React.FC<DatabaseRestoreProps> = ({ onError }) => {
  const [backupFiles, setBackupFiles] = useState<BackupFile[]>([]);
  const [selectedBackup, setSelectedBackup] = useState<BackupFile | null>(null);
  const [selectedBckPath, setSelectedBckPath] = useState<string>('');
  const [loading, setLoading] = useState(false);
  const [restoreDialogOpen, setRestoreDialogOpen] = useState(false);
  const [fileExplorerOpen, setFileExplorerOpen] = useState(false);
  const [restoreProgress, setRestoreProgress] = useState(false);
  const [confirmationChecks, setConfirmationChecks] = useState({
    dataLoss: false,
    downtime: false
  });
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [creatingBackup, setCreatingBackup] = useState(false);
  const [createDescription, setCreateDescription] = useState('');
  const [createDialogError, setCreateDialogError] = useState<string | null>(null);
  const [status, setStatus] = useState<StatusMessage | null>(null);
  const theme = useTheme();
  const isSmallScreen = useMediaQuery(theme.breakpoints.down('sm'));

  const maintenancePollRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const maintenancePollAttemptsRef = useRef(0);

  const clearMaintenancePoll = () => {
    if (maintenancePollRef.current) {
      clearTimeout(maintenancePollRef.current);
      maintenancePollRef.current = null;
    }
  };

  const scheduleMaintenanceRecoveryCheck = (delayMs = 5000) => {
    clearMaintenancePoll();
    maintenancePollRef.current = setTimeout(async () => {
      maintenancePollAttemptsRef.current += 1;
      try {
        await api.get('/health', {
          headers: { 'X-Allow-Maintenance': 'true' },
        });
        clearMaintenance();
        maintenancePollAttemptsRef.current = 0;
        clearMaintenancePoll();
      } catch {
        if (maintenancePollAttemptsRef.current < 12) {
          scheduleMaintenanceRecoveryCheck(5000);
        } else {
          maintenancePollAttemptsRef.current = 0;
          clearMaintenancePoll();
        }
      }
    }, delayMs);
  };

  const startMaintenanceRecoveryWatcher = () => {
    maintenancePollAttemptsRef.current = 0;
    scheduleMaintenanceRecoveryCheck(5000);
  };

  useEffect(() => {
    loadBackupFiles();
    return () => {
      clearMaintenancePoll();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const loadBackupFiles = async (): Promise<BackupFile[]> => {
    setLoading(true);
    try {
      const response = await api.get('/api/admin/backup/list');
      
      // Backend returns { success, data: [...backup files...], message }
      const files = response.data.data || [];
      const managedBackups = files.filter((f: any) => f.filename.endsWith('.bak'));
      setBackupFiles(managedBackups);
      return managedBackups;
    } catch (err: any) {
      console.error('Error loading backup files:', err);
      if (onError) {
        onError(err.response?.data?.detail || 'Failed to load backup files');
      }
      return [];
    } finally {
      setLoading(false);
    }
  };

  const formatDate = (dateString: string): string => {
    try {
      return new Date(dateString).toLocaleString();
    } catch {
      return dateString;
    }
  };

  // One selection: a managed .bak file, or a .bck file picked with Browse. Choosing one clears the other.
  const handleBckFileSelected = (filePath: string) => {
    setSelectedBckPath(filePath);
    setSelectedBackup(null);
  };

  const canProceed = confirmationChecks.dataLoss && confirmationChecks.downtime;
  const hasSelection = selectedBackup || selectedBckPath;

  const handleRestoreBackup = async () => {
    if (!canProceed || !hasSelection) return;

    const restoreRequest = selectedBackup
      ? { filename: selectedBackup.filename } 
      : { file_path: selectedBckPath };

    setRestoreProgress(true);
    try {
      const response = await api.post('/api/admin/backup/restore', restoreRequest, { timeout: RESTORE_REQUEST_TIMEOUT_MS });

      // A failed restore still answers HTTP 200, with { success: false, message, data.error_details }.
      if (!response.data?.success) {
        const details = response.data?.data?.error_details;
        const message = [response.data?.message || 'Failed to restore backup', details,
          ...(response.data?.data?.warnings || [])]
          .filter(Boolean)
          .join('\n\n');
        setStatus({ title: 'Restore failed', message, severity: 'error' });
        return;
      }

      activateMaintenance(60000);
      startMaintenanceRecoveryWatcher();
      const warnings: string[] = response.data?.data?.warnings || [];
      setStatus({
        title: warnings.length ? 'Restore completed with warnings' : 'Restore completed',
        message: [response.data.message || 'Database restored successfully.', ...warnings,
          'Services may take a moment to reconnect.'].join('\n\n'),
        severity: warnings.length ? 'warning' : 'success',
      });

      // Success - close dialog and refresh
      setRestoreDialogOpen(false);
      setSelectedBackup(null);
      setSelectedBckPath('');
      setConfirmationChecks({ dataLoss: false, downtime: false });

    } catch (err: any) {
      console.error('Error restoring backup:', err);
      if (isConnectionProblem(classifyRequestError(err))) {
        // The server may still be restoring, or have finished. Never retry a restore automatically.
        setStatus({ title: 'Restore outcome unknown', severity: 'warning', message:
          'The connection dropped before the restore answered. The restore may still be running or may have finished. Check the database and the backup list before restoring again.' });
        return;
      }
      setStatus({ title: 'Restore failed', message: requestErrorMessage(err, 'Failed to restore backup'), severity: 'error' });
    } finally {
      setRestoreProgress(false);
    }
  };

  const getCurrentSelection = () => {
    if (selectedBackup) {
      return {
        filename: selectedBackup.filename,
        size: selectedBackup.file_size_formatted,
        created: formatDate(selectedBackup.created_date),
        description: selectedBackup.description
      };
    }
    
    if (selectedBckPath) {
      return {
        filename: selectedBckPath.split('\\').pop() || selectedBckPath,
        size: 'Unknown',
        created: undefined,
        description: undefined
      };
    }
    
    return null;
  };

  const currentSelection = getCurrentSelection();

  const handleOpenCreateDialog = () => {
    setCreateDialogError(null);
    setCreateDescription('');
    setCreateDialogOpen(true);
  };

  const handleCreateBackup = async () => {
    if (!createDescription.trim()) {
      setCreateDialogError('Please provide a brief description for the backup.');
      return;
    }

    setCreateDialogError(null);
    setCreatingBackup(true);

    try {
      const response = await api.post('/api/admin/backup/create', {
        description: createDescription.trim()
      }, { timeout: BACKUP_REQUEST_TIMEOUT_MS });

      const message = response?.data?.message || 'Backup created successfully.';
      const filename = response?.data?.data?.filename;

      setCreateDialogError(null);
      setCreateDialogOpen(false);
      setCreateDescription('');
      setStatus({ title: 'Backup created', message, severity: 'success' });

      const updatedBackups = await loadBackupFiles();
      if (filename) {
        const created = updatedBackups.find((backup) => backup.filename === filename);
        if (created) {
          setSelectedBackup(created);
          setSelectedBckPath('');
        }
      }
    } catch (err: any) {
      // A timeout or dropped connection leaves the backup running; the message says to check the list.
      setCreateDialogError(requestErrorMessage(err, 'Failed to create backup.'));
    } finally {
      setCreatingBackup(false);
    }
  };

  // Newest first, whatever order the server sends.
  const backups = [...backupFiles].sort((a, b) => Date.parse(b.created_date) - Date.parse(a.created_date));
  const closeDetail = () => { setSelectedBackup(null); setSelectedBckPath(''); };
  const backupColumns = 'minmax(0, 2fr) minmax(0, 1.2fr) minmax(0, 0.6fr) minmax(0, 0.6fr)';
  const facts: [string, React.ReactNode][] = selectedBackup ? [
    ['Created', formatDate(selectedBackup.created_date)], ['Size', selectedBackup.file_size_formatted],
    ['Description', selectedBackup.description || '—'], ['Database', selectedBackup.database_name || 'Unknown'],
    ['Server', selectedBackup.sql_server || 'Unknown'], ['Timestamp', selectedBackup.timestamp || 'Unknown'],
  ] : [['File', <Box component="span" sx={{ fontFamily: fontMono, fontSize: 13 }}>{selectedBckPath}</Box>], ['Size', 'Unknown']];

  return (
    <>
      {/* One list of backups; picking one opens its detail with Restore. A .bck file from Browse opens the same detail. */}
      <InspectionWorkspace label="Backups" variant="table" selectorLabel="Backups" detailOpen={Boolean(currentSelection)} onBack={closeDetail}
        selector={<Panel title="Backups" inset={false} bounded
          moreActions={[{ label: 'Refresh list', onClick: () => void loadBackupFiles(), disabled: loading || restoreProgress },
            { label: 'Browse files (.bck)…', onClick: () => setFileExplorerOpen(true), disabled: restoreProgress }]}
          actions={<Button variant="outlined" size="small" onClick={handleOpenCreateDialog} disabled={loading || restoreProgress}>
            Create backup</Button>}>
          {loading && <LinearProgress />}
          <Box>
            <ListRow columns={backupColumns}>
              <PanelLabel component="span">File</PanelLabel><PanelLabel component="span">Created</PanelLabel>
              <PanelLabel component="span">Size</PanelLabel><PanelLabel component="span">State</PanelLabel>
            </ListRow>
            {backups.map(backup => <ListItemButton key={backup.filename} aria-label={backup.filename} selected={selectedBackup?.filename === backup.filename}
              aria-current={selectedBackup?.filename === backup.filename ? 'true' : undefined} disabled={restoreProgress}
              onClick={() => { setSelectedBackup(backup); setSelectedBckPath(''); }} sx={{ display: 'block', p: 0 }}>
              <ListRow columns={backupColumns}>
                <Box component="span" title={backup.filename} sx={{ fontFamily: fontMono }}>{backup.filename}</Box>
                <span>{formatDate(backup.created_date)}</span>
                <span>{backup.file_size_formatted}</span>
                <span><StatusDot tone={backup.is_valid ? 'completed' : 'fault'} label={backup.is_valid ? 'Valid' : 'Invalid'} /></span>
              </ListRow>
            </ListItemButton>)}
            {!backups.length && !loading && <EmptyRow>No backup files.</EmptyRow>}
          </Box>
        </Panel>}>
        {currentSelection && <Panel title="Backup" bounded
          actions={<>
            {!restoreProgress && <DetailClose onClose={closeDetail} />}
            <Button size="small" variant="contained" color="warning" onClick={() => setRestoreDialogOpen(true)} disabled={loading || restoreProgress}>
              Restore database</Button>
          </>}>
          <Stack spacing={2} alignItems="flex-start">
            <DetailTitle><Box component="span" sx={{ fontFamily: fontMono, fontSize: 16 }}>{currentSelection.filename}</Box></DetailTitle>
            {selectedBackup && <StatusChip tone={selectedBackup.is_valid ? 'completed' : 'fault'} label={selectedBackup.is_valid ? 'Valid' : 'Invalid'} />}
            <Box component="dl" sx={{ m: 0, display: 'grid', gridTemplateColumns: 'max-content minmax(0, 1fr)', columnGap: 2, rowGap: 0.75, alignItems: 'baseline', '& dd': { m: 0, fontSize: 14, overflowWrap: 'anywhere' } }}>
              {facts.map(([label, value]) => <React.Fragment key={label}><PanelLabel component="dt">{label}</PanelLabel><dd>{value}</dd></React.Fragment>)}
            </Box>
          </Stack>
        </Panel>}
      </InspectionWorkspace>

      {/* Restore Confirmation Dialog */}
      <Dialog
        open={restoreDialogOpen}
        onClose={() => !restoreProgress && setRestoreDialogOpen(false)}
        maxWidth="md"
        fullWidth
        fullScreen={isSmallScreen}
      >
        <DialogTitle>
          <Stack direction="row" alignItems="center" spacing={1}>
            <WarningIcon color="warning" />
            <Typography variant="h6">Restore database</Typography>
          </Stack>
        </DialogTitle>
        <DialogContent sx={{ px: { xs: 2, sm: 3 } }}>
          <Stack spacing={3}>
            {restoreProgress && (
              <LoadingSpinner
                linear
                message="Restoring database... This may take several minutes."
              />
            )}

            {/* Backup Information */}
            {currentSelection && (
              <Card variant="outlined">
                <CardContent>
                  <Typography variant="h6" gutterBottom>
                    Backup information
                  </Typography>
                  <Stack spacing={1}>
                    <Box display="flex" justifyContent="space-between">
                      <Typography variant="body2" color="textSecondary">Filename:</Typography>
                      <Typography variant="body2" sx={{ fontFamily: fontMono }}>
                        {currentSelection.filename}
                      </Typography>
                    </Box>
                    <Box display="flex" justifyContent="space-between">
                      <Typography variant="body2" color="textSecondary">Size:</Typography>
                      <Typography variant="body2">
                        {currentSelection.size}
                      </Typography>
                    </Box>
                    {/* The date is how a person tells backups of the same database apart before overwriting it. */}
                    {currentSelection.created && (
                      <Box display="flex" justifyContent="space-between">
                        <Typography variant="body2" color="textSecondary">Created:</Typography>
                        <Typography variant="body2">{currentSelection.created}</Typography>
                      </Box>
                    )}
                    {currentSelection.description && (
                      <>
                        <Divider sx={{ my: 1 }} />
                        <Typography variant="body2" color="textSecondary">Description:</Typography>
                        <Typography variant="body2" sx={{ fontStyle: 'italic' }}>
                          {currentSelection.description}
                        </Typography>
                      </>
                    )}
                  </Stack>
                </CardContent>
              </Card>
            )}

            <Card variant="outlined" sx={{ bgcolor: 'rgba(255, 167, 38, 0.08)', borderColor: 'warning.light' }}>
              <CardContent>
                <Stack spacing={1.5}>
                  <Typography variant="subtitle2" color="warning.main" gutterBottom>
                    What this restore will do
                  </Typography>
                  <Typography variant="body2">
                    • Replace the entire database with the selected backup (no undo)
                    <br />
                    • Disconnect all users and pause monitoring during the restore
                    <br />
                    • Cause a short outage (typically 5–15 minutes)
                  </Typography>
                </Stack>
              </CardContent>
            </Card>

            {/* Confirmation Checkboxes */}
            <Stack spacing={2}>
              <FormControlLabel
                control={
                  <Checkbox
                    checked={confirmationChecks.dataLoss}
                    onChange={(e) => setConfirmationChecks(prev => ({
                      ...prev,
                      dataLoss: e.target.checked
                    }))}
                    disabled={restoreProgress}
                  />
                }
                label={
                  <Typography variant="body2">
                    I understand that this operation will permanently replace all current database data
                  </Typography>
                }
              />
              
              <FormControlLabel
                control={
                  <Checkbox
                    checked={confirmationChecks.downtime}
                    onChange={(e) => setConfirmationChecks(prev => ({
                      ...prev,
                      downtime: e.target.checked
                    }))}
                    disabled={restoreProgress}
                  />
                }
                label={
                  <Typography variant="body2">
                    I acknowledge that the database will be temporarily unavailable during the restore process
                  </Typography>
                }
              />
            </Stack>
          </Stack>
        </DialogContent>
        <DialogActions
          sx={{
            px: { xs: 2, sm: 3 },
            py: { xs: 2, sm: 2 },
            flexWrap: 'wrap',
            gap: 1,
            justifyContent: isSmallScreen ? 'flex-start' : 'flex-end'
          }}
        >
          <Button 
            onClick={() => setRestoreDialogOpen(false)} 
            disabled={restoreProgress}
            sx={{ flex: { xs: '1 1 100%', sm: '0 0 auto' } }}
          >
            Cancel
          </Button>
          <Button
            onClick={handleRestoreBackup}
            variant="contained"
            color="warning"
            disabled={restoreProgress || !canProceed}
            startIcon={restoreProgress ? <CircularProgress size={20} /> : undefined}
            sx={{ flex: { xs: '1 1 100%', sm: '0 0 auto' } }}
          >
            {restoreProgress ? 'Restoring...' : 'Restore database'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Create Backup Dialog */}
      <Dialog
        open={createDialogOpen}
        onClose={() => !creatingBackup && setCreateDialogOpen(false)}
        maxWidth="sm"
        fullWidth
        fullScreen={isSmallScreen}
      >
        <DialogTitle>Create backup</DialogTitle>
        <DialogContent dividers sx={{ px: { xs: 2, sm: 3 } }}>
          <Stack spacing={2}>
            {createDialogError && (
              <Alert severity="error">{createDialogError}</Alert>
            )}
            <TextField
              label="Backup description"
              value={createDescription}
              onChange={(e) => setCreateDescription(e.target.value)}
              placeholder="Describe why you're capturing this backup"
              fullWidth
              multiline
              minRows={2}
              disabled={creatingBackup}
            />
          </Stack>
        </DialogContent>
        <DialogActions
          sx={{
            px: { xs: 2, sm: 3 },
            py: { xs: 2, sm: 2 },
            gap: 1,
            flexWrap: 'wrap',
            justifyContent: isSmallScreen ? 'flex-start' : 'flex-end'
          }}
        >
          <Button
            onClick={() => setCreateDialogOpen(false)}
            disabled={creatingBackup}
            sx={{ flex: { xs: '1 1 100%', sm: '0 0 auto' } }}
          >
            Cancel
          </Button>
          <Button
            onClick={handleCreateBackup}
            variant="contained"
            startIcon={creatingBackup ? <CircularProgress size={20} /> : undefined}
            disabled={creatingBackup}
            sx={{ flex: { xs: '1 1 100%', sm: '0 0 auto' } }}
          >
            {creatingBackup ? 'Creating...' : 'Create backup'}
          </Button>
        </DialogActions>
      </Dialog>

      <StatusDialog status={status} onClose={() => setStatus(null)} />

      {/* File Explorer Dialog */}
      <FileExplorer
        open={fileExplorerOpen}
        onClose={() => setFileExplorerOpen(false)}
        onSelect={handleBckFileSelected}
      />
    </>
  );
};

export default DatabaseRestore;
