import React, { useLayoutEffect, useRef, useState } from "react";
import { Alert, Box, Dialog, IconButton, Paper, Stack, Tooltip, Typography, useMediaQuery } from "@mui/material";
import { Close, Fullscreen } from "@mui/icons-material";
import { PanelLabel } from "./PageLayout";
import { layout } from "../theme";
import { heightBelow, observeScrollArea } from "./appShell";
import LiveFrame, { FrameFreshness, type FrameStore } from "./LiveFrame";

interface CameraViewportProps {
  store: FrameStore;
  hasFrame: boolean;
  connection: string;
  /** Small states on the picture's top-left corner (recording, a camera problem). */
  badges?: React.ReactNode;
  /** In the picture's centre while it has no picture and is not connecting (Start). */
  start?: React.ReactNode;
  /** The bar under the picture, after the freshness line once live view runs. */
  controls?: React.ReactNode;
  error?: string | null;
}
const touchTarget = { minWidth: 44, minHeight: 44 };
/** A phone, upright or on its side: the picture may fill one screen of the scroll area. */
const COMPACT = "(max-width: 599.95px), (max-height: 499.95px)";
/** An upright phone: the picture uses the whole screen width, not the page's 16px margins. */
const NARROW = "(max-width: 599.95px)";
/** Only in-between states get words; idle shows Start in the centre. */
const placeholders: Record<string, string> = { disconnected: "Live view disconnected", connecting: "Connecting to live view…" };
const onPicture = { position: "absolute", top: 8, zIndex: 1 } as const;

/** The whole frame, undistorted, at every size; Expand shows it full screen. Never changes the camera or the session. */
export default function CameraViewport({ store, hasFrame, connection, badges, start, controls, error }: CameraViewportProps) {
  const [expanded, setExpanded] = useState(false);
  const [dimensions, setDimensions] = useState({ width: 640, height: 480 });
  const [available, setAvailable] = useState({ width: 640, height: 480 });
  // A state ref: the expanded Dialog mounts its content through a portal one render later,
  // so measuring must start when the element attaches, not when `expanded` changes.
  const [area, setArea] = useState<HTMLDivElement | null>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const compact = useMediaQuery(COMPACT);
  const narrow = useMediaQuery(NARROW);
  const expandRef = useRef<HTMLButtonElement>(null);

  const freshness = connection !== "idle" && connection !== "unavailable";
  const bar = freshness || Boolean(controls);
  useLayoutEffect(() => {
    if (!area) return;
    const measure = () => {
      const bounds = area.getBoundingClientRect();
      const main = area.closest("main");
      // A minimum lets short/zoomed windows scroll without making the image vanish; the bar takes its own height under it.
      const remaining = heightBelow(area) - (barRef.current?.offsetHeight ?? 0);
      const screen = main ? main.clientHeight - 40 : 0;
      const height = expanded ? bounds.height : Math.max(180, remaining, compact ? screen : 0);
      const width = area.clientWidth || bounds.width;
      setAvailable((previous) =>
        previous.width === width && previous.height === height
          ? previous
          : { width: Math.max(1, width), height: Math.max(1, height) },
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(area);
    observeScrollArea(area, observer);
    if (barRef.current) observer.observe(barRef.current);
    window.addEventListener("resize", measure);
    window.visualViewport?.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
      window.visualViewport?.removeEventListener("resize", measure);
    };
  }, [area, expanded, compact, bar]);

  const scale = Math.min(available.width / dimensions.width, available.height / dimensions.height);
  const closeExpanded = () => setExpanded(false);
  const overPicture = { "& .MuiIconButton-root": { color: "common.white", bgcolor: "rgba(0, 0, 0, 0.45)", "&:hover": { bgcolor: "rgba(0, 0, 0, 0.6)" } } };

  const content = (
    <Box sx={{ display: "flex", flexDirection: "column", minWidth: 0, minHeight: 0, height: expanded ? "100%" : "auto" }}>
      {/* Only the expanded dialog has a header band: its label names the dialog and holds Close. */}
      {expanded && (
        <Stack direction="row" alignItems="center" justifyContent="space-between" gap={1}
          sx={{ minHeight: layout.header, px: 2, flexShrink: 0, bgcolor: "surface.head", borderBottom: 1, borderColor: "surface.headLine" }}>
          <PanelLabel component="h2" id="camera-inspection-title">Live camera inspection</PanelLabel>
          <Tooltip title="Close expanded view">
            <IconButton aria-label="Close expanded view" onClick={closeExpanded} size="small" sx={touchTarget}>
              <Close />
            </IconButton>
          </Tooltip>
        </Stack>
      )}
      {error && <Alert severity="warning" sx={{ m: 1.5, flexShrink: 0 }}>{error}</Alert>}
      <Box ref={setArea} sx={{ width: "100%", minWidth: 0, minHeight: expanded ? 120 : undefined, flex: expanded ? "1 1 0" : undefined,
        display: "flex", justifyContent: "center", alignItems: "center", bgcolor: "grey.900", position: "relative" }}>
        {badges && <Stack direction="row" gap={1} aria-live="polite" sx={{ ...onPicture, left: 8 }}>{badges}</Stack>}
        {!expanded && <Box data-testid="camera-toolbar" sx={{ ...onPicture, right: 8, ...overPicture }}>
          <Tooltip title="Expand live view">
            <IconButton ref={expandRef} aria-label="Expand live view" onClick={() => setExpanded(true)} sx={touchTarget}>
              <Fullscreen />
            </IconButton>
          </Tooltip>
        </Box>}
        <Box data-testid="camera-stage" sx={{ width: dimensions.width * scale, height: dimensions.height * scale, maxWidth: "100%", position: "relative", overflow: "hidden", flexShrink: 0 }}>
          {hasFrame ? (
            <LiveFrame store={store} label="Live camera stream"
              onDimensions={(width, height) => {
                if (width !== dimensions.width || height !== dimensions.height) setDimensions({ width, height });
              }}
              sx={{ position: "absolute", inset: 0, width: "100%", height: "100%", userSelect: "none", pointerEvents: "none" }} />
          ) : (
            <Stack justifyContent="center" alignItems="center" sx={{ height: "100%", p: 2, color: "common.white", textAlign: "center" }}>
              {placeholders[connection] ? <Typography>{placeholders[connection]}</Typography> : start}
            </Stack>
          )}
        </Box>
      </Box>
      {bar && <Stack ref={barRef} direction="row" alignItems="center" gap={1} flexWrap="wrap"
        sx={{ minHeight: layout.header, px: 2, py: 0.5, flexShrink: 0, borderTop: 1, borderColor: "surface.headLine" }}>
        {freshness && <FrameFreshness store={store} inline />}
        <Stack direction="row" gap={1} flexWrap="wrap" alignItems="center" justifyContent="flex-end" sx={{ flex: 1 }}>{controls}</Stack>
      </Stack>}
    </Box>
  );

  return (
    <>
      {!expanded && (
        <Paper variant="outlined" component="section" aria-label="Live camera"
          sx={{ overflow: "hidden", ...(narrow && { mx: `-${layout.pagePhone}px`, borderLeft: 0, borderRight: 0, borderRadius: 0 }) }}>
          {content}
        </Paper>
      )}
      <Dialog fullScreen open={expanded} onClose={closeExpanded} aria-labelledby="camera-inspection-title"
        TransitionProps={{ onExited: () => expandRef.current?.focus() }}
        PaperProps={{ sx: { height: "100dvh", m: 0, pt: "env(safe-area-inset-top)", pb: "env(safe-area-inset-bottom)",
          pl: "env(safe-area-inset-left)", pr: "env(safe-area-inset-right)" } }}>
        {expanded && content}
      </Dialog>
    </>
  );
}
