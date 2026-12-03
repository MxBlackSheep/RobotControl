import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  LinearProgress,
  Stack,
  Switch,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import { CloseFullscreen, OpenInFull, Search } from "@mui/icons-material";
import {
  logFileApi,
  LogReaderSection,
  LogReaderStatus,
} from "../services/logFileApi";
import { fontMono, layout } from "../theme";
import { Panel, PanelHeader } from "./PageLayout";
import { requestErrorMessage } from "../services/requestError";

export type LogSelection = {
  name: string;
  relative: string;
  archive: string;
  entry: string;
};
const errorMessage = (error: unknown) => requestErrorMessage(error, "Unable to read log");
export default function LogReader({
  sourceId,
  selected,
  active,
  visibleInWorkspace = true,
}: {
  sourceId: string;
  selected: LogSelection;
  active: boolean;
  visibleInWorkspace?: boolean;
}) {
  const [section, setSection] = useState<LogReaderSection | null>(null),
    [status, setStatus] = useState<LogReaderStatus | null>(null);
  const [loading, setLoading] = useState(false),
    [error, setError] = useState(""),
    [revision, setRevision] = useState(0);
  // Reading a captured section, following the end of the file, or stopped with the text kept.
  const [mode, setMode] = useState<"reading" | "following" | "stopped">("reading");
  const follow = mode === "following",
    cancelled = mode === "stopped";
  // The followed tail; null while a captured section is shown.
  const [live, setLive] = useState<{ text: string; path: string } | null>(null),
    [updated, setUpdated] = useState("");
  const [visible, setVisible] = useState(
    document.visibilityState === "visible",
  );
  const [findOpen, setFindOpen] = useState(false);
  const [find, setFind] = useState(""),
    [match, setMatch] = useState(0),
    [wrap, setWrap] = useState(true),
    [expanded, setExpanded] = useState(false),
    [details, setDetails] = useState(false),
    [copied, setCopied] = useState("");
  const [jump, setJump] = useState(false);
  const readerId = useRef(""),
    requestVersion = useRef(0),
    initialCursor = useRef("last"),
    scroll = useRef(0),
    atBottom = useRef(true);
  const pane = useRef<HTMLDivElement>(null),
    expandButton = useRef<HTMLButtonElement>(null),
    sectionScroll = useRef(new Map<string, number>());
  const canFollow =
    !selected.archive &&
    !/\.(gz|zip)$/i.test(selected.relative) &&
    !selected.relative.split("/").includes("history");
  useEffect(() => {
    const listener = () => setVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", listener);
    return () => document.removeEventListener("visibilitychange", listener);
  }, []);
  useEffect(() => {
    if (!visibleInWorkspace && follow) setMode("stopped");
  }, [visibleInWorkspace, follow]);
  useEffect(() => {
    if (!active && (follow || loading)) {
      setMode("stopped");
      setLoading(false);
    }
  }, [active, follow, loading]);
  useEffect(() => {
    if (follow || cancelled) return;
    let valid = true,
      id = "";
    const abort = new AbortController();
    const version = ++requestVersion.current;
    setLoading(true);
    setError("");
    setStatus(null);
    const open = async () => {
      try {
        let info = await logFileApi.openReader(
          sourceId,
          selected.archive || selected.relative,
          selected.entry,
        );
        id = info.id;
        if (!valid) {
          void logFileApi.closeReader(id).catch(() => {});
          return;
        }
        readerId.current = id;
        setStatus(info);
        while (info.state === "preparing" && valid) {
          await new Promise((resolve) => window.setTimeout(resolve, 500));
          if (!valid) return;
          info = await logFileApi.readerStatus(id, abort.signal);
          if (valid) setStatus(info);
        }
        if (!valid) return;
        if (info.state === "error")
          throw new Error(info.error || "Unable to prepare log");
        let result = await logFileApi.readerSection(
          id,
          initialCursor.current === "first" ? "first" : "last",
          abort.signal,
        );
        if (initialCursor.current === "older" && result.previous_cursor)
          result = await logFileApi.readerSection(
            id,
            result.previous_cursor,
            abort.signal,
          );
        if (valid && version === requestVersion.current) {
          setSection(result);
          setStatus(result);
          setLive(null);
          setMatch(0);
          setUpdated(new Date().toLocaleTimeString());
          scroll.current = initialCursor.current === "last" ? Number.MAX_SAFE_INTEGER : 0;
        }
      } catch (e) {
        if (valid && !abort.signal.aborted) setError(errorMessage(e));
      } finally {
        if (valid) setLoading(false);
      }
    };
    void open();
    return () => {
      valid = false;
      abort.abort();
      requestVersion.current++;
      if (readerId.current === id) readerId.current = "";
      if (id) void logFileApi.closeReader(id).catch(() => {});
    };
  }, [
    sourceId,
    selected.relative,
    selected.archive,
    selected.entry,
    revision,
    follow,
    cancelled,
  ]);
  useEffect(() => {
    if (
      !active ||
      !visible ||
      !visibleInWorkspace ||
      follow ||
      cancelled ||
      !status?.id ||
      status.state !== "ready" ||
      status.id !== readerId.current
    )
      return;
    let valid = true;
    const abort = new AbortController();
    let timer: number;
    const renew = async () => {
      try {
        const info = await logFileApi.readerStatus(status.id, abort.signal);
        if (valid) setStatus(info);
      } catch (e) {
        if (valid && !abort.signal.aborted) {
          setError(errorMessage(e));
          if ([403, 404].includes((e as any).response?.status))
            setMode("stopped");
        }
      } finally {
        if (valid) timer = window.setTimeout(renew, 60000);
      }
    };
    timer = window.setTimeout(renew, 60000);
    return () => {
      valid = false;
      abort.abort();
      clearTimeout(timer);
    };
  }, [
    active,
    visible,
    visibleInWorkspace,
    follow,
    cancelled,
    status?.id,
    status?.state,
  ]);
  useEffect(() => {
    if (!follow || !canFollow || !active || !visible || !visibleInWorkspace)
      return;
    let valid = true,
      timer: number;
    const abort = new AbortController();
    setError("");
    const poll = async () => {
      setLoading(true);
      try {
        const result = await logFileApi.preview(
          sourceId,
          selected.relative,
          1024 * 1024,
          abort.signal,
        );
        if (!valid) return;
        if (result.is_binary)
          throw new Error("This file contains binary data.");
        setLive({ text: result.content || "", path: result.file_path });
        setUpdated(new Date().toLocaleTimeString());
        if (atBottom.current)
          requestAnimationFrame(() => {
            if (valid && pane.current)
              pane.current.scrollTop = pane.current.scrollHeight;
          });
        else setJump(true);
      } catch (e) {
        if (valid && !abort.signal.aborted) {
          setError(errorMessage(e));
          setMode("stopped");
        }
      } finally {
        if (valid) {
          setLoading(false);
          timer = window.setTimeout(poll, 5000);
        }
      }
    };
    void poll();
    return () => {
      valid = false;
      abort.abort();
      clearTimeout(timer);
    };
  }, [
    follow,
    canFollow,
    active,
    visible,
    visibleInWorkspace,
    sourceId,
    selected.relative,
  ]);
  useEffect(() => {
    if (pane.current) pane.current.scrollTop = scroll.current;
  }, [expanded, section?.cursor]);
  const text = live ? live.text : section?.content || "";
  const matches = useMemo(() => {
    const result: number[] = [];
    if (find) {
      let pos = 0;
      const lower = text.toLowerCase(),
        term = find.toLowerCase();
      while (result.length < 500) {
        const i = lower.indexOf(term, pos);
        if (i < 0) break;
        result.push(i);
        pos = i + term.length;
      }
    }
    return result;
  }, [text, find]);
  const highlighted = useMemo(() => {
    if (!matches.length) return text;
    const nodes: React.ReactNode[] = [];
    let last = 0;
    matches.forEach((offset, index) => {
      nodes.push(
        text.slice(last, offset),
        <mark
          key={offset}
          data-match={index}
          style={{
            background: index === match ? "#ffb74d" : "#fff59d",
            color: "#111",
          }}
        >
          {text.slice(offset, offset + find.length)}
        </mark>,
      );
      last = offset + find.length;
    });
    nodes.push(text.slice(last));
    return nodes;
  }, [text, matches, match, find]);
  const goMatch = (direction: number) => {
    const next = (match + direction + matches.length) % matches.length;
    setMatch(next);
    pane.current
      ?.querySelector(`[data-match="${next}"]`)
      ?.scrollIntoView({ block: "center" });
  };
  const navigate = async (cursor: string) => {
    if ((cancelled || !readerId.current) && cursor.includes(":")) {
      setError(
        "This captured reader has ended. Reopen the file to read a new version.",
      );
      return;
    }
    initialCursor.current = cursor;
    if (follow || !readerId.current || cancelled) {
      setMode("reading");
      setRevision((v) => v + 1);
      return;
    }
    if (section)
      sectionScroll.current.set(section.cursor, pane.current?.scrollTop || 0);
    const version = ++requestVersion.current;
    setLoading(true);
    setError("");
    try {
      const result = await logFileApi.readerSection(readerId.current, cursor);
      if (version === requestVersion.current) {
        scroll.current = cursor === "last" ? Number.MAX_SAFE_INTEGER : sectionScroll.current.get(result.cursor) || 0;
        setSection(result);
        setStatus(result);
        setLive(null);
        setMatch(0);
      }
    } catch (e) {
      if (version === requestVersion.current) setError(errorMessage(e));
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  };
  const reopen = () => {
    initialCursor.current = "last";
    setMode("reading");
    setRevision((v) => v + 1);
  };
  const path = live ? live.path : status?.file_path || section?.file_path || "";
  const attachPane = useCallback((element: HTMLDivElement | null) => {
    pane.current = element;
    if (element) {
      const saved = scroll.current;
      requestAnimationFrame(() => {
        if (pane.current === element) element.scrollTop = saved;
      });
    }
  }, []);
  // The file's name takes the band (the expanded dialog's too); on the right Follow latest, Find
  // and Expand, then the More menu.
  const name = <Typography component="h2" title={selected.name} noWrap sx={{ minWidth: 0, fontWeight: 500, fontFamily: fontMono, fontSize: 13 }}>{selected.name}</Typography>;
  const menuActions = [
    { label: wrap ? "Turn wrapping off" : "Wrap lines", onClick: () => setWrap(v => !v) },
    { label: "Details", onClick: () => setDetails(true) },
    { label: "Refresh", onClick: reopen, disabled: loading },
  ];
  const bandActions = <>
    {canFollow && <FormControlLabel label="Follow latest" sx={{ mr: 0, "& .MuiFormControlLabel-label": { fontSize: 13, whiteSpace: "nowrap" } }}
      control={<Switch size="small" checked={follow} onChange={(_, value) => setMode(value ? "following" : "reading")} />} />}
    <Tooltip title="Find"><IconButton size="small" aria-label="Find in log" aria-expanded={findOpen} onClick={() => setFindOpen(value => !value)}><Search fontSize="small" /></IconButton></Tooltip>
    <Tooltip title={expanded ? "Close expanded view" : "Expand"}>
      <IconButton size="small" ref={expanded ? undefined : expandButton} aria-label={expanded ? "Close expanded log" : "Expand log"} onClick={() => setExpanded((v) => !v)}>
        {expanded ? <CloseFullscreen fontSize="small" /> : <OpenInFull fontSize="small" />}
      </IconButton>
    </Tooltip>
  </>;
  const body = (
    <>
      <Stack gap={0.5} sx={{ px: 1, py: findOpen ? 0.5 : 0, flexShrink: 0 }}>
        {findOpen && <Stack direction="row" gap={0.5} flexWrap="wrap" alignItems="center">
          <TextField
            autoFocus
            size="small"
            label="Find in this section"
            value={find}
            onChange={(e) => {
              setFind(e.target.value);
              setMatch(0);
            }}
            sx={{ flex: "1 1 180px", minWidth: 0 }}
          />
          <Button disabled={!matches.length} onClick={() => goMatch(-1)}>
            Previous match
          </Button>
          <Button disabled={!matches.length} onClick={() => goMatch(1)}>
            Next match
          </Button>
        </Stack>}
        {findOpen && find && <Typography variant="caption" role="status">{matches.length}{matches.length === 500 ? '+' : ''} matches in this section</Typography>}
      </Stack>
      {loading && (
        <>
          <LinearProgress />
          <Stack direction="row" alignItems="center" sx={{ px: 1.5 }}>
            <Typography role="status" sx={{ flex: 1 }}>
              Preparing section…{" "}
              {status?.state === "preparing"
                ? `${status.bytes_scanned.toLocaleString()} bytes read`
                : ""}
            </Typography>
            <Button
              onClick={() => {
                setMode("stopped");
                setLoading(false);
              }}
            >
              Cancel
            </Button>
          </Stack>
        </>
      )}
      {cancelled && (
        <Alert
          severity="info"
          action={<Button onClick={reopen}>Reopen</Button>}
        >
          Reading stopped. Displayed text is retained.
        </Alert>
      )}
      {error && (
        <Alert
          severity="error"
          action={<Button onClick={reopen}>Reopen</Button>}
        >
          {error}
          {text && " Previous text is retained."}
        </Alert>
      )}
      {status?.source_changed && (
        <Alert
          severity="info"
          action={<Button onClick={reopen}>Reopen latest</Button>}
        >
          The source has changed. This captured version remains readable.
        </Alert>
      )}
      {!!status?.replacement_characters && (
        <Alert severity="warning">
          Some invalid characters were replaced while decoding this file (
          {status.encoding}).
        </Alert>
      )}
      {section?.line_continues && !live && (
        <Typography variant="caption" sx={{ px: 1.5 }}>
          Line continues from the previous section.
        </Typography>
      )}
      {jump && follow && (
        <Button
          onClick={() => {
            if (pane.current)
              pane.current.scrollTop = pane.current.scrollHeight;
            atBottom.current = true;
            setJump(false);
          }}
        >
          Jump to latest
        </Button>
      )}
      <Box
        ref={attachPane}
        tabIndex={0}
        aria-label="Log content"
        onScroll={() => {
          if (pane.current) {
            scroll.current = pane.current.scrollTop;
            atBottom.current =
              pane.current.scrollHeight -
                pane.current.scrollTop -
                pane.current.clientHeight <
              40;
          }
        }}
        sx={{
          flex: 1,
          minHeight: 160,
          overflow: "auto",
          p: 1.5,
          bgcolor: "background.default",
          color: "text.primary",
        }}
      >
        <Box
          component="pre"
          sx={{
            m: 0,
            fontSize: 14,
            lineHeight: 1.55,
            fontFamily: "Consolas, monospace",
            whiteSpace: wrap ? "pre-wrap" : "pre",
            overflowWrap: wrap ? "anywhere" : "normal",
          }}
        >
          {highlighted ||
            (loading
              ? "Preparing log…"
              : section
                ? "This file is empty."
                : "Choose Reopen to read this file.")}
        </Box>
      </Box>
      <Stack
        direction="row"
        gap={0.5}
        alignItems="center"
        flexWrap="wrap"
        sx={{ px: 1, py: 0.5, flexShrink: 0 }}
      >
        <Button
          disabled={loading || (!live && section?.section_number === 1)}
          onClick={() => void navigate("first")}
        >
          Beginning
        </Button>
        <Button
          disabled={loading || (!live && !section?.previous_cursor)}
          onClick={() =>
            void navigate(live ? "older" : section!.previous_cursor!)
          }
        >
          Older section
        </Button>
        <Button
          disabled={loading || follow || !section?.next_cursor}
          onClick={() => void navigate(section!.next_cursor!)}
        >
          Newer section
        </Button>
        <Button disabled={loading} onClick={() => void navigate("last")}>
          Latest
        </Button>
        {!live && section && (
          <Typography variant="caption">
            Section {section.section_number} of {section.section_count}
          </Typography>
        )}
        {follow && <Typography variant="caption" role="status" sx={{ ml: 'auto', color: 'text.secondary' }} title={updated ? `Updated ${updated}` : undefined}>
          Following latest · 1 MiB
        </Typography>}
      </Stack>
    </>
  );
  // A hidden section keeps its reader state but renders nothing, so only the open section's
  // log is on the page; the pane restores its scroll position when the section returns.
  if (!active) return null;
  return (
    <>
      {/* The reader takes the workspace's bounded height and its text pane scrolls; Panel has no
          non-deprecated option for that, so the body row is set here. When that height is shorter
          than the controls and the pane's minimum (a short phone with Find open), the body scrolls
          so the section buttons stay reachable instead of being clipped. */}
      {!expanded && (
        <Panel title={name} label="Log reader" menuActions={menuActions} actions={bandActions} inset={false}
          sx={{ flex: 1, gridTemplateRows: `${layout.header}px auto minmax(0, 1fr)` }}
          bodySx={{ display: "flex", flexDirection: "column", overflowY: "auto" }}>
          {body}
        </Panel>
      )}
      <Dialog
        fullScreen
        open={expanded}
        onClose={() => setExpanded(false)}
        aria-label="Expanded log reader"
        PaperProps={{
          sx: {
            height: "100dvh",
            overflow: "auto",

          },
        }}
        TransitionProps={{ onExited: () => expandButton.current?.focus() }}
      >
        {expanded && <>
          <PanelHeader title={name} menuActions={menuActions} actions={bandActions} />
          {body}
        </>}
      </Dialog>
      <Dialog
        open={details}
        onClose={() => setDetails(false)}
        fullWidth
        maxWidth="sm"
      >
        <DialogTitle>Log details</DialogTitle>
        <DialogContent dividers>
          <Typography sx={{ overflowWrap: "anywhere" }}>{path}</Typography>
          {selected.entry && (
            <Typography sx={{ overflowWrap: "anywhere" }}>
              ZIP member: {selected.entry}
            </Typography>
          )}
          <Button
            onClick={() => {
              if (!navigator.clipboard) {
                setCopied("Select and copy the path above.");
                return;
              }
              navigator.clipboard
                .writeText(path)
                .then(() => setCopied("Path copied"))
                .catch(() => setCopied("Select and copy the path above."));
            }}
          >
            Copy path
          </Button>
          <Typography role="status">{copied}</Typography>
          <Typography>Encoding: {status?.encoding || "Preparing"}</Typography>
          <Typography>
            Captured:{" "}
            {status ? new Date(status.captured_at * 1000).toLocaleString() : ""}
          </Typography>
          <Typography>
            Decoded bytes: {status?.bytes_prepared.toLocaleString()}
          </Typography>
          {section && (
            <Typography>
              Section bytes: {section.start_byte.toLocaleString()}–
              {section.end_byte.toLocaleString()}
            </Typography>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDetails(false)}>Close</Button>
        </DialogActions>
      </Dialog>
    </>
  );
}
