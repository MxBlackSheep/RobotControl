import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  LinearProgress,
  List,
  ListItemButton,
  ListItemText,
  MenuItem,
  Paper,
  Stack,
  Tab,
  Tabs,
  TextField,
  Typography,
} from "@mui/material";
import { databaseAPI } from "../services/api";
import InspectionWorkspace, { InspectionName, usePhoneWorkspace } from "./InspectionWorkspace";
import InspectionTextViewer from "./InspectionTextViewer";
import { EmptyRow, FieldGrid, Panel, PanelHeader } from "./PageLayout";
import { fontMono, layout } from "../theme";

interface Parameter {
  name: string;
  data_type: string;
  mode: string;
  max_length: number | null;
}
interface StoredItem {
  name: string;
  type: string;
  created_date: string | null;
  modified_date: string | null;
  definition: string;
  parameters: Parameter[];
}
const identity = (item: StoredItem) => `${item.type}:${item.name}`;
const normalize = (item: Partial<StoredItem>, type: string): StoredItem => ({
  name: item.name || "Unnamed",
  type: item.type || type,
  created_date: item.created_date || null,
  modified_date: item.modified_date || null,
  definition: item.definition ?? "Definition not available from server.",
  parameters: Array.isArray(item.parameters)
    ? item.parameters.map((parameter) => ({
        name: parameter.name || "param",
        data_type: parameter.data_type || "UNKNOWN",
        mode: (parameter.mode || "IN").toUpperCase(),
        max_length:
          typeof parameter.max_length === "number"
            ? parameter.max_length
            : null,
      }))
    : [],
});
const dateLabel = (value: string | null) =>
  value ? new Date(value).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "Not available";

export default function StoredProcedures({
  active = true,
  sourceId,
  onError,
}: {
  active?: boolean;
  sourceId?: string;
  onError?: (message: string) => void;
}) {
  const [items, setItems] = useState<StoredItem[]>([]);
  const [selectedKey, setSelectedKey] = useState("");
  const selectedKeyRef = useRef(selectedKey);
  selectedKeyRef.current = selectedKey;
  const [search, setSearch] = useState("");
  const [type, setType] = useState("all");
  const [detailOpen, setDetailOpen] = useState(false);
  const [tab, setTab] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [notice, setNotice] = useState("");
  const phone = usePhoneWorkspace();
  const [toolbar, setToolbar] = useState<HTMLElement | null>(null);

  useEffect(() => {
    if (!active) return;
    let current = true;
    setLoading(true);
    setError("");
    databaseAPI
      .getStoredProcedures(sourceId)
      .then((response) => {
        if (!current) return;
        const payload = response?.data?.data || {};
        const next = [
          ...(Array.isArray(payload.procedures)
            ? payload.procedures.map((item: Partial<StoredItem>) =>
                normalize(item, "PROCEDURE"),
              )
            : []),
          ...(Array.isArray(payload.functions)
            ? payload.functions.map((item: Partial<StoredItem>) =>
                normalize(item, "FUNCTION"),
              )
            : []),
        ];
        setItems(next);
        if (
          selectedKeyRef.current &&
          !next.some((item) => identity(item) === selectedKeyRef.current)
        ) {
          setSelectedKey("");
          setDetailOpen(false);
          setNotice(
            "The previously selected definition is no longer in the refreshed list.",
          );
        }
      })
      .catch((reason) => {
        if (!current) return;
        const message =
          reason.response?.data?.detail ||
          "Unable to refresh procedures and functions. Previous definitions are retained.";
        setError(String(message));
        onError?.(String(message));
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [active, refresh]);

  const filtered = items.filter(
    (item) =>
      (type === "all" || item.type === type) &&
      item.name.toLowerCase().includes(search.toLowerCase()),
  );
  const selected = items.find((item) => identity(item) === selectedKey);
  const dates = selected ? `Created ${dateLabel(selected.created_date)} · Modified ${dateLabel(selected.modified_date)}` : "";
  // Opening a definition queries the lab database, so nothing opens by itself: until one is
  // chosen the catalogue takes the row, then it sits beside the reader (3 + 9).
  const reading = Boolean(selected);
  const selector = (
    <Panel
      title="Definitions"
      inset={false}
      bounded
      actions={<Button size="small" disabled={loading} onClick={() => setRefresh((value) => value + 1)}>Refresh</Button>}
    >
      <Box sx={{ p: 1.5, borderBottom: 1, borderColor: "surface.rowLine", position: "sticky", top: 0, zIndex: 1, bgcolor: "background.paper" }}>
        <FieldGrid>
          <TextField
            size="small"
            label="Find a procedure or function"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
          <TextField
            select
            size="small"
            label="Definition type"
            value={type}
            onChange={(event) => setType(event.target.value)}
          >
            <MenuItem value="all">All definitions</MenuItem>
            <MenuItem value="PROCEDURE">Procedures</MenuItem>
            <MenuItem value="FUNCTION">Functions</MenuItem>
          </TextField>
        </FieldGrid>
      </Box>
      {loading && <LinearProgress aria-label="Loading definitions" />}
      <List aria-label="Procedures and functions" disablePadding>
        {filtered.map((item) => (
          <ListItemButton
            key={identity(item)}
            selected={selectedKey === identity(item)}
            aria-current={selectedKey === identity(item) ? "true" : undefined}
            onClick={() => {
              setSelectedKey(identity(item));
              setDetailOpen(true);
              setTab(0);
              setNotice("");
            }}
            sx={{ minHeight: 52, px: 2, borderBottom: 1, borderColor: "surface.rowLine" }}
          >
            <ListItemText
              primary={item.name}
              primaryTypographyProps={{ sx: { overflowWrap: "anywhere", fontFamily: fontMono, fontSize: 13 } }}
              secondary={item.type === "PROCEDURE" ? "Procedure" : "Function"}
            />
          </ListItemButton>
        ))}
        {!loading && !filtered.length && (
          <EmptyRow>
            {items.length
              ? "No definitions match this search."
              : "No procedures or functions are available."}
          </EmptyRow>
        )}
      </List>
    </Panel>
  );

  return (
    <>
      {error && (
        <Alert severity="error" sx={{ mb: 1 }}>
          {error}
        </Alert>
      )}
      {notice && (
        <Alert severity="info" sx={{ mb: 1 }}>
          {notice}
        </Alert>
      )}
      <InspectionWorkspace
        label="Stored procedure workspace"
        selector={selector}
        selectorLabel="Definitions"
        variant={reading ? "list" : "table"}
        boundedDetail
        detailOpen={detailOpen && reading}
        onBack={() => setDetailOpen(false)}
      >
        {selected && (
          <Paper
            variant="outlined"
            sx={{
              flex: 1,
              minHeight: 0,
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
              borderRadius: `${layout.radius}px`,
            }}
          >
            {phone ? <Box sx={{ px: 1.5, pt: 1, minWidth: 0 }}>
              <InspectionName name={selected.name} variant="subtitle1" />
              <Typography variant="caption" color="text.secondary" display="block">{dates}</Typography>
            </Box> : <PanelHeader
              title={<Typography component="h2" noWrap title={selected.name} sx={{ flex: '0 1 auto', minWidth: 0, fontFamily: fontMono, fontSize: 14, fontWeight: 500 }}>{selected.name}</Typography>}
            >
              {/* The dates give way first: they shrink far faster than the name. */}
              <Typography noWrap title={dates} sx={{ flex: '0 1000 auto', minWidth: 0, ml: 'auto', fontSize: 12, color: 'text.secondary' }}>{dates}</Typography>
            </PanelHeader>}
            {/* The tabs on the left; on the SQL tab the viewer's tools and line count on the right. */}
            <Stack direction="row" alignItems="center" sx={{ flexShrink: 0, minWidth: 0, pr: 1, borderBottom: 1, borderColor: "divider" }}>
            <Tabs
              value={tab}
              onChange={(_, value) => setTab(value)}
              variant="scrollable"
              scrollButtons="auto"
              aria-label="Definition information"
              sx={{ flex: '0 1 auto', minWidth: 0 }}
            >
              <Tab
                label="SQL definition"
                id="definition-sql-tab"
                aria-controls="definition-sql-panel"
              />
              <Tab
                label={`Parameters (${selected.parameters.length})`}
                id="definition-parameters-tab"
                aria-controls="definition-parameters-panel"
              />
            </Tabs>
              <Box ref={setToolbar} sx={{ display: tab === 0 && !phone ? 'flex' : 'none', ml: 'auto', flexShrink: 0 }} />
            </Stack>
            <Box
              role="tabpanel"
              id="definition-sql-panel"
              aria-labelledby="definition-sql-tab"
              hidden={tab !== 0}
              sx={{
                display: tab === 0 ? "flex" : "none",
                flex: 1,
                minHeight: 0,
                minWidth: 0,
              }}
            >
              <InspectionTextViewer
                key={selectedKey}
                text={selected.definition}
                label="SQL definition"
                toolbar={phone ? null : toolbar}
              />
            </Box>
            <Box
              role="tabpanel"
              id="definition-parameters-panel"
              aria-labelledby="definition-parameters-tab"
              hidden={tab !== 1}
              sx={{ flex: 1, minHeight: 0, overflow: "auto", p: 1.5 }}
            >
              {selected.parameters.length ? (
                <Stack component="dl" spacing={1.5} sx={{ m: 0 }}>
                  {selected.parameters.map((parameter, index) => (
                    <Box key={`${parameter.name}-${index}`}>
                      <Typography
                        component="dt"
                        sx={{
                          fontFamily: "monospace",
                          overflowWrap: "anywhere",
                        }}
                      >
                        {parameter.name}
                      </Typography>
                      <Typography
                        component="dd"
                        sx={{ ml: 0 }}
                        color="text.secondary"
                      >
                        {parameter.data_type}
                        {parameter.max_length === null
                          ? ""
                          : ` (${parameter.max_length})`}{" "}
                        · {parameter.mode}
                      </Typography>
                    </Box>
                  ))}
                </Stack>
              ) : (
                <Typography>This definition has no parameters.</Typography>
              )}
            </Box>
          </Paper>
        )}
      </InspectionWorkspace>
    </>
  );
}
