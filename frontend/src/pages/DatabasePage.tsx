import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  LinearProgress,
  List,
  ListItemButton,
  ListItemText,
  Box,
  TextField,
  Typography,
} from "@mui/material";
import { EmptyRow, FieldGrid, PageContent, PageHeader, Panel } from "../components/PageLayout";
import { useModuleSection } from "../components/navigation";
import SectionPanel from "../components/SectionPanel";
import InspectionWorkspace from "../components/InspectionWorkspace";
import { useAuth } from "../context/AuthContext";
import { api, databaseAPI } from "../services/api";
import DatabaseTable from "../components/DatabaseTable";
import StoredProcedures from "../components/StoredProcedures";
import DatabaseRestore from "../components/DatabaseRestore";
import DatabaseTools, { DatabasePackages } from "../components/DatabaseTools";

import { Source } from "../components/ReportConnections";
import { toolsBase } from "../components/ReportInputs";
import { fontMono, layout } from "../theme";

type TableInfo = { name: string };

export default function DatabasePage() {
  const { user } = useAuth();
  const [section] = useModuleSection("/database", user);
  const [sources, setSources] = useState<Source[]>([]);
  const sourceId = sources[0]?.id || '';
  useEffect(() => {
    const c = new AbortController();
    if (section === 0 || section === 1) void api.get(`${toolsBase}/viewer-sources`, {signal:c.signal})
      .then(r => { if (!c.signal.aborted) setSources(r.data); })
      .catch(() => { if (!c.signal.aborted) setError('Unable to load the viewer database.'); });
    return () => c.abort();
  }, [section]);
  const [tables, setTables] = useState<TableInfo[]>([]);
  const [selected, setSelected] = useState("");
  const [search, setSearch] = useState("");

  const [showTable, setShowTable] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const request = useRef(0);

  const load = async () => {
    if (!sourceId) return;
    const id = ++request.current;
    setLoading(true);
    setError("");
    try {
      const response = await databaseAPI.getTables(sourceId);
      if (id === request.current)
        setTables(response.data.data.table_details || []);
    } catch {
      if (id === request.current)
        setError("Unable to refresh tables. Existing entries are retained.");
    } finally {
      if (id === request.current) setLoading(false);
    }
  };
  const sourceKey = sourceId + '/' + (sources.find(s => s.id === sourceId)?.revision || '');
  useEffect(() => {
    setTables([]); setSelected(''); setShowTable(false); setError('');
  }, [sourceKey]);
  useEffect(() => {
    if (section === 0) void load();
    return () => { request.current++; };
  }, [sourceKey, section]);

  const filtered = tables.filter(
    (table) =>

      table.name.toLowerCase().includes(search.toLowerCase()),
  );
  // Opening a table queries the lab database, so nothing opens by itself: until a table is
  // chosen the catalogue takes the row, then it sits beside the reader (3 + 9).
  const reading = Boolean(selected);
  const selector = (
    <Panel
      title="Tables"
      inset={false}
      bounded
      actions={<Button size="small" onClick={load} disabled={loading}>Refresh tables</Button>}
    >
      <Box sx={{ px: 2, py: 1.5, borderBottom: 1, borderColor: "surface.rowLine", position: "sticky", top: 0, zIndex: 1, bgcolor: "background.paper" }}>
        <FieldGrid>
          <TextField
            size="small"
            fullWidth
            label="Find a table"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </FieldGrid>
      </Box>
      {loading && <LinearProgress />}
      <List aria-label="Database tables" disablePadding>
        {filtered.map((table) => (
          <ListItemButton
            key={table.name}
            selected={selected === table.name}
            aria-current={selected === table.name ? "true" : undefined}
            title={table.name}
            onClick={() => {
              setSelected(table.name);
              setShowTable(true);
            }}
            sx={{ minHeight: layout.row, gap: 1, px: 2, borderBottom: 1, borderColor: "surface.rowLine" }}
          >
            <ListItemText
              primary={table.name}
              primaryTypographyProps={{ sx: { fontFamily: fontMono, fontSize: 12, overflowWrap: "anywhere" } }}
            />
          </ListItemButton>
        ))}
        {!loading && !filtered.length && <EmptyRow>No tables match this view.</EmptyRow>}
      </List>
    </Panel>
  );

  return (
    <PageContent variant="inspection">
      {/* The connection being read is a quiet label at the end of the tab row, not a line of its own. */}
      <PageHeader title="Database" actions={(section === 0 || section === 1) && sources[0]
        ? <Typography title={`${sources[0].name} · ${sources[0].database}`} sx={{ fontSize: 12, color: 'text.secondary', whiteSpace: 'nowrap' }}>{sources[0].name} · {sources[0].database}</Typography>
        : undefined} />
      {(section === 0 || section === 1) && !sourceId && <Alert severity="info" sx={{ mb: `${layout.gutter}px` }}>Ask an administrator to select a database in Settings.</Alert>}
      {error && (
        <Alert severity="error" sx={{ mb: 1 }}>
          {error}
        </Alert>
      )}
      <SectionPanel active={section === 0}>
        <InspectionWorkspace
          label="Database table workspace"
          selector={selector}
          selectorLabel="Tables"
          variant={reading ? "list" : "table"}
          detailOpen={showTable && reading}
          onBack={() => setShowTable(false)}
        >
          {reading && <DatabaseTable sourceId={sourceId} tableName={selected} active={section === 0} />}
        </InspectionWorkspace>
      </SectionPanel>
      <SectionPanel active={section === 1}>
        <StoredProcedures key={sourceKey} sourceId={sourceId} active={section === 1 && !!sourceId} />
      </SectionPanel>
      <SectionPanel active={section === 2}>
        <DatabaseRestore onError={setError} />
      </SectionPanel>
      <SectionPanel active={section === 3}>
        <DatabaseTools active={section === 3} />
      </SectionPanel>
      <SectionPanel active={section === 5}>
        <DatabasePackages active={section === 5} />
      </SectionPanel>
    </PageContent>
  );
}
