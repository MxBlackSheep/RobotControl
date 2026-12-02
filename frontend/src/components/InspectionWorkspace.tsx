import { ReactNode, useLayoutEffect, useRef, useState } from "react";
import { Box, Button, IconButton, Tooltip, Typography, useMediaQuery } from "@mui/material";
import ChevronLeft from '@mui/icons-material/ChevronLeft';
import ChevronRight from '@mui/icons-material/ChevronRight';
import type { SystemStyleObject } from "@mui/system";
import type { Theme } from "@mui/material/styles";
import { useBoundedHeight, useNarrowWorkspace } from "./appShell";
import { layout } from "../theme";

/** Phones: under 600 px (MUI's xs). */
const phoneQuery = '(max-width: 599.95px)';

/** True on phones, where the workspace flows with the page instead of keeping a measured height. */
export const usePhoneWorkspace = () => useMediaQuery(phoneQuery, { noSsr: true });

/**
 * A bar pinned to the bottom of the scroll area, resting on the phone page bar, while its list
 * scrolls with the page. Sticky stops at main's padding edge, so a negative offset of that padding
 * closes the gap through which rows would show.
 */
export const pinnedBarSx = {
  position: 'sticky', bottom: { xs: -layout.pagePhone, sm: -layout.page }, zIndex: 3, bgcolor: 'background.paper', borderTop: 1, borderColor: 'divider',
} as const;

/**
 * The open table's or definition's name. Phones show one line (tap shows it whole; screen
 * readers always get the full name); wider screens wrap it.
 */
export function InspectionName({ name, variant, sx }: { name: string; variant?: 'subtitle1'; sx?: SystemStyleObject<Theme> }) {
  const phone = usePhoneWorkspace();
  const [whole, setWhole] = useState(false);
  const oneLine = phone && !whole;
  return <Typography component="h2" variant={variant} title={name} onClick={phone ? () => setWhole(value => !value) : undefined}
    sx={{ minWidth: 0, ...sx, ...(oneLine ? { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', cursor: 'pointer' } : { overflowWrap: 'anywhere' }) }}>
    {name}
  </Typography>;
}

/** "50 of 2,072 files" with Load more: a phone list grows in place instead of paging. `noun` is singular. */
export function LoadMoreBar({ shown, total, noun, loading = false, onMore }: {
  shown: number; total: number; noun: string; loading?: boolean; onMore: () => void;
}) {
  return <Box sx={[{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, minHeight: 52 }, pinnedBarSx]}>
    <Typography variant="body2" color="text.secondary" sx={{ flex: 1, minWidth: 0 }}>
      {shown.toLocaleString()} of {total.toLocaleString()} {noun}{total === 1 ? '' : 's'}
    </Typography>
    {shown < total && <Button onClick={onMore} disabled={loading}>Load more</Button>}
  </Box>;
}

interface InspectionWorkspaceProps {
  label: string;
  selector?: ReactNode;
  selectorLabel?: string;
  /** A row is chosen. A "table" page shows no detail until then; a narrow workspace shows one side at a time. */
  detailOpen?: boolean;
  onBack?: () => void;
  onDetailVisibilityChange?: (visible: boolean) => void;
  /**
   * "table": the selector is a table across the page; a chosen row opens a 4-column detail beside
   * 8 columns of table (Schedules, Packages, Methods). "list": a 3-column catalogue beside a
   * 9-column reader (Logs, Tables, Video archive).
   */
  variant?: 'list' | 'table';
  /**
   * The detail is a text reader with its own scrolling pane (SQL, log). On phones it keeps the
   * measured height while lists and tables flow with the page.
   */
  boundedDetail?: boolean;
  children: ReactNode;
}

/**
 * The last panel of a column grows to the column's height, so a list and its detail share one bottom edge.
 * Pages wrap a detail panel in one flex-column Box (Escape handling), so the rule reaches one level in.
 */
const fillsColumn = { '& > :last-child, & > :last-child > :last-child': { flex: '1 1 auto' } } as const;

/**
 * A list and the chosen item on the 12-column grid, reaching the screen bottom (up to
 * `layout.fillMax`); both sides share that height and the panels inside scroll. While the page scrolls instead (narrow workspace, short window,
 * phone) it is content height, and a narrow workspace shows one side at a time with Back. On
 * phones lists and tables scroll with the page (one scroll), apart from a `boundedDetail` reader.
 */
export default function InspectionWorkspace({
  label,
  selector,
  selectorLabel = "Items",
  detailOpen = true,
  onBack,
  onDetailVisibilityChange,
  variant = 'list',
  boundedDetail = false,
  children,
}: InspectionWorkspaceProps) {
  const tableLayout = variant === 'table';
  const workspace = useRef<HTMLDivElement>(null);
  const detail = useRef<HTMLDivElement>(null);
  const catalogue = useRef<HTMLDivElement>(null);
  const previousOpen = useRef(detailOpen);
  const narrow = useNarrowWorkspace(workspace);
  const [selectorVisible, setSelectorVisible] = useState(true);
  const detailVisible = !selector || detailOpen || (!narrow && !tableLayout);
  const height = useBoundedHeight(workspace, true, boundedDetail && detailVisible);
  const selectorShown = Boolean(selector) && (narrow ? !detailOpen : selectorVisible);
  const phone = usePhoneWorkspace();
  const flow = phone && !(boundedDetail && detailVisible);

  useLayoutEffect(() => {
    onDetailVisibilityChange?.(detailVisible);
  }, [detailVisible, onDetailVisibilityChange]);

  useLayoutEffect(() => {
    if (narrow && detailOpen !== previousOpen.current) {
      if (detailOpen) detail.current?.focus({ preventScroll: true });
      else {
        // The open item first: a selected filter button is also .Mui-selected.
        const list = catalogue.current;
        (list?.querySelector<HTMLElement>('[aria-current="true"]') ?? list?.querySelector<HTMLElement>('.Mui-selected'))
          ?.focus({ preventScroll: true });
      }
    }
    previousOpen.current = detailOpen;
  }, [detailOpen, narrow]);

  // Whole columns of the 12: table 8 + detail 4, catalogue 3 + reader 9; one side at a time when narrow.
  const selectorColumn = narrow || !detailVisible ? "1 / -1" : tableLayout ? "span 8" : "span 3";
  const detailColumn = narrow || !selectorShown ? "1 / -1" : tableLayout ? "span 4" : "span 9";
  const toggleName = `${selectorVisible ? 'Hide' : 'Show'} ${selectorLabel.toLowerCase()}`;
  return (
    <Box
      ref={workspace}
      aria-label={label}
      sx={{
        height: flow ? undefined : height,
        minWidth: 0,
        width: "100%",
        position: "relative",
        display: "grid",
        gridTemplateColumns: "repeat(12, minmax(0, 1fr))",
        gridTemplateRows: "minmax(0, 1fr)",
        gap: `${layout.gutter}px`,
      }}
    >
      {selectorShown && (
        <Box
          ref={catalogue}
          component="aside"
          aria-label={selectorLabel}
          sx={{ gridColumn: selectorColumn, display: "flex", flexDirection: "column", minWidth: 0, minHeight: 0, ...fillsColumn }}
        >
          {selector}
        </Box>
      )}
      {/* The catalogue's handle sits in the gutter beside it (in the page margin while it is hidden). */}
      {selector && !narrow && !tableLayout && <Tooltip title={toggleName} placement="right">
        <IconButton size="small" aria-label={toggleName} aria-expanded={selectorVisible} onClick={() => setSelectorVisible(value => !value)}
          sx={{ position: 'absolute', zIndex: 1, top: '50%', transform: 'translateY(-50%)', width: layout.gutter, height: layout.header, borderRadius: `${layout.radius}px`, p: 0,
            left: selectorVisible ? `calc((100% + ${layout.gutter}px) * 3 / 12 - ${layout.gutter}px)` : -18, bgcolor: 'surface.head', border: 1, borderColor: 'divider' }}>
          {selectorVisible ? <ChevronLeft sx={{ fontSize: 14 }} /> : <ChevronRight sx={{ fontSize: 14 }} />}
        </IconButton>
      </Tooltip>}
      <Box
        ref={detail}
        tabIndex={-1}
        sx={{
          display: detailVisible ? "flex" : "none",
          gridColumn: detailColumn,
          flexDirection: "column",
          minWidth: 0,
          minHeight: 0,
          outline: "none",
        }}
      >
        {selector && narrow && (
          <Box sx={{ flexShrink: 0, pb: 0.5 }}>
              <Button onClick={onBack}>
                Back to {selectorLabel.toLowerCase()}
              </Button>
          </Box>
        )}
        <Box
          sx={{
            display: "flex",
            flexDirection: "column",
            flex: 1,
            minWidth: 0,
            minHeight: 0,
            ...fillsColumn,
          }}
        >
          {children}
        </Box>
      </Box>
    </Box>
  );
}
