import { useModuleSection } from '../components/navigation';
import { PageContent, PageHeader } from '../components/PageLayout';
import React, { useState } from 'react';

import { useAuth } from '../context/AuthContext';
import StatusDialog from '../components/StatusDialog';
import UserManagement from '../components/UserManagement';
import SettingsSection from '../components/SettingsSection';
import SQLiteHealthPanel from '../components/SQLiteHealthPanel';

/** Everything an admin manages, one section each: Users (accounts and reset requests), Settings, Storage health. */
const AdminPage: React.FC = () => {
  const { user } = useAuth();
  const [section] = useModuleSection('/admin', user);
  const [error, setError] = useState<string | null>(null);

  return (
    <PageContent variant="overview">
      <PageHeader title="Admin" />

      <StatusDialog status={error ? { title: 'Server Error', message: error, severity: 'error' } : null} onClose={() => setError(null)} />

      {section === 0 && <UserManagement onError={setError} />}
      {section === 1 && <SettingsSection />}
      {section === 2 && <SQLiteHealthPanel />}
    </PageContent>
  );
};

export default AdminPage;
