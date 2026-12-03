import React from 'react';
import { Box, Button, ButtonBase, IconButton, Link as MuiLink, Menu, MenuItem, Stack, Tab, Tabs, Typography, type SxProps, type Theme } from '@mui/material';
import ChevronLeft from '@mui/icons-material/ChevronLeft';
import ExpandMore from '@mui/icons-material/ExpandMore';
import InfoOutlined from '@mui/icons-material/InfoOutlined';
import MoreVert from '@mui/icons-material/MoreVert';
import type { SystemStyleObject } from '@mui/system';
import { useBoundedHeight } from './appShell';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { allowedSections, localOnlySections, moduleSectionUrl, moreItemFor, phoneBack, useModuleSection, useSidebarLayout } from './navigation';
import { robotAttention, useRobotStatusContext } from '../hooks/useRobotStatus';
import { layout, type StatusTone } from '../theme';

/*
 * Layout primitives of design system A. Pages compose these; spacing, heights and borders come
 * from the theme's layout tokens here, not from page-local numbers:
 *   PageContent > PageHeader + PageGrid > Panel (header 40, body, optional footer 40) > ListRow (40).
 */

/**
 * From 900px (the phone pages keep one column): `wide`, replaced by `narrow` while the workspace is
 * narrower than `layout.narrow`. One media key holds both, so neither overwrites the other.
 */
export const pastPhone = (wide: SystemStyleObject<Theme>, narrow: SystemStyleObject<Theme>): SystemStyleObject<Theme> =>
  ({ '@media (min-width:900px)': { ...wide, [`@container workspace (max-width:${layout.narrow - 0.02}px)`]: narrow } });
/** The workspace is at least `layout.narrow` wide: the CSS twin of `useNarrowWorkspace` (false). */
export const wideWorkspace = `@container workspace (min-width:${layout.narrow}px)`;
/** A panel narrower than 640px: its band's secondary line moves into the body and text actions into More. */
const narrowPanel = '@container panel (max-width:639.98px)'; // its text actions go into More

/**
 * The workspace: capped at `layout.contentMaxWidth` and centred, a size container named `workspace`
 * that the grid's narrow layout and bounded panels measure. Every page, a one-job page (Account,
 * About) included, uses the whole width, so all pages share one right edge; spatial pages (Labware
 * racks, the PyHSL run) size to their own content.
 */
export function PageContent({ children, reading = false, variant = 'overview' }: {
  children: React.ReactNode;
  /** @deprecated The narrower one-job page; removed as those pages move to the whole width. */
  reading?: boolean;
  variant?: 'overview' | 'inspection' | 'spatial' | 'task';
}) {
  return <Box data-page-pattern={variant} sx={{ width: '100%', minWidth: 0, maxWidth: reading ? 1120 : variant === 'spatial' ? 'none' : layout.contentMaxWidth, mx: 'auto', containerType: 'inline-size', containerName: 'workspace' }}>
    {children}
  </Box>;
}

/**
 * Title, the module's permitted sections as tabs (kept in `?section=`) and page actions, on one 40px row.
 * Below 900px (the phone tabs) the heading is the current section, a menu on a tab's own page.
 */
export function PageHeader({ title, actions, sectionMenu = true }: { title: string; actions?: React.ReactNode; sectionMenu?: boolean }) {
  const { user } = useAuth();
  const { pathname } = useLocation();
  const sections = allowedSections(pathname, user);
  const localOnly = localOnlySections(pathname, user);
  const [selected] = useModuleSection(pathname, user);
  const attention = robotAttention(useRobotStatusContext().status);
  const tabbed = sections.length > 1;
  // Phones keep the local-only note behind an info button so the page content starts higher.
  const [noteOpen, setNoteOpen] = React.useState(false);
  const noteId = React.useId();
  const { mobile } = useSidebarLayout();
  const [menuAnchor, setMenuAnchor] = React.useState<HTMLElement | null>(null);
  const menuId = React.useId();
  const infoButton = localOnly.length > 0 && <IconButton aria-label="Sections on the RobotControl computer only" aria-expanded={noteOpen} aria-controls={noteId}
    onClick={() => setNoteOpen(open => !open)} onKeyDown={event => { if (event.key === 'Escape') setNoteOpen(false); }} sx={{ display: { xs: 'inline-flex', sm: 'none' }, ml: -2, color: 'text.secondary' }}>
    <InfoOutlined fontSize="small" />
  </IconButton>;
  const recoveryBadge = (show: boolean) => show && attention && <Box component="span" aria-label="requires attention" sx={{ minWidth: 18, height: 18, px: 0.5, borderRadius: 9, bgcolor: 'attentionSurface.action', color: 'attentionSurface.actionText', fontSize: 11, fontWeight: 600, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>{attention.kind === 'recovery' ? attention.count : '!'}</Box>;
  const actionRow = actions && <Stack direction="row" alignItems="center" gap={1} flexWrap="wrap" sx={{ ml: { xs: 0, sm: 'auto' } }}>{actions}</Stack>;
  const note = localOnly.length > 0 && <Typography id={noteId} variant="body2" color="text.secondary" sx={{ mt: 1, display: { xs: noteOpen ? 'block' : 'none', sm: 'block' } }}>
    On the RobotControl computer only: {localOnly.map(section => section.label).join(', ')}.
  </Typography>;

  if (mobile) {
    // Phones: a tab's own page titles its current section, with a menu of sections; a page opened
    // from More shows the name that was tapped and a way back. No module label, dots or local-only
    // note: More lists what stays on the workstation.
    // `sectionMenu={false}`: the page shows its own section control (Runs) under a plain title.
    const current = tabbed && sectionMenu ? sections.find(section => section.index === selected) ?? sections[0] : undefined;
    const back = phoneBack(pathname);
    const fromMore = back?.to === '/more';
    const heading = fromMore ? moreItemFor(pathname, selected === 0 ? undefined : current?.id)?.label ?? current?.label ?? title : current?.label ?? title;
    return <Box component="header" sx={{ mb: 1.5 }}>
      {back && <MuiLink component={Link} to={back.to} underline="none" sx={{ display: 'inline-flex', alignItems: 'center', minHeight: 32, ml: -0.75, fontWeight: 600, fontSize: 15 }}>
        <ChevronLeft aria-hidden />{back.label}
      </MuiLink>}
      <Box sx={{ display: 'flex', alignItems: 'center', minHeight: layout.header, columnGap: 2, rowGap: 1, flexWrap: 'wrap' }}>
        <Typography component="h1" variant="h1" sx={{ fontSize: 24, minWidth: 0 }}>
          {current && !fromMore ? <ButtonBase aria-haspopup="menu" aria-expanded={Boolean(menuAnchor)} aria-controls={menuAnchor ? menuId : undefined}
            onClick={event => setMenuAnchor(event.currentTarget)}
            sx={{ font: 'inherit', color: 'inherit', textAlign: 'left', minHeight: 44, gap: 0.5, borderRadius: 1, maxWidth: '100%' }}>
            <Box component="span" sx={{ overflowWrap: 'anywhere' }}>{heading}</Box>
            {recoveryBadge(sections.some(section => section.id === 'recovery') && current.id !== 'recovery')}
            <ExpandMore aria-hidden sx={{ fontSize: 22, color: 'text.secondary', flexShrink: 0 }} />
          </ButtonBase> : heading}
        </Typography>
        {current && !fromMore && <Menu id={menuId} anchorEl={menuAnchor} open={Boolean(menuAnchor)} onClose={() => setMenuAnchor(null)}>
          {sections.map(section => <MenuItem key={section.id} component={Link} to={moduleSectionUrl(pathname, section.index)}
            selected={section.index === current.index} onClick={() => setMenuAnchor(null)} sx={{ minHeight: 44, gap: 1 }}>
            {section.label}{recoveryBadge(section.id === 'recovery')}
          </MenuItem>)}
        </Menu>}
        {actionRow}
      </Box>
    </Box>;
  }

  return <Box component="header" sx={{ mb: `${layout.gutter}px` }}>
    <Box sx={{ display: 'flex', alignItems: 'center', minHeight: layout.header, columnGap: 3, rowGap: 1, flexWrap: 'wrap' }}>
      <Typography component="h1" variant="h1" sx={{ fontSize: { xs: 20, sm: 24 } }}>{title}</Typography>
      {infoButton}
      {tabbed && <Tabs value={sections.some(section => section.index === selected) ? selected : false} variant="scrollable" scrollButtons={false}
        aria-label={`${title} sections`} sx={{ alignSelf: 'stretch', minWidth: 0, flex: '1 1 auto', order: { xs: 3, md: 0 }, flexBasis: { xs: '100%', md: 'auto' } }}>
        {sections.map(section => <Tab key={section.id} value={section.index} component={Link} to={moduleSectionUrl(pathname, section.index)}
          label={section.id === 'recovery' && attention
            ? <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>{section.label}
                {recoveryBadge(true)}</Box>
            : section.label} />)}
      </Tabs>}
      {/* On phones the actions wrap below the title and start at the page edge like everything else. */}
      {actionRow}
    </Box>
    {note}
  </Box>;
}

/** Whole columns of the 12: 12, 8 + 4, 6 + 6, 4 + 4 + 4, 3 + 3 + 3 + 3, 9 + 3 (catalogue) and Overview's 5 + 7. */
export type Span = 3 | 4 | 5 | 6 | 7 | 8 | 9 | 12;
const column = (span: number) => span >= 12 ? '1 / -1' : `span ${span}`;

/**
 * Where a grid item sits: the whole row on a phone; its span from 900px; in the narrow workspace
 * a 3-column tile becomes 6 (two to a row) and every other panel takes the whole row, so no panel
 * is left alone at half width.
 */
export const spanSx = (span: Span = 12): SystemStyleObject<Theme> => ({
  gridColumn: '1 / -1',
  ...pastPhone({ gridColumn: column(span) }, { gridColumn: column(span === 3 ? 6 : 12) }),
});

/**
 * The 12-column page grid: one column on a phone, twelve from 900px. Panels in one row end at
 * the same height, so a row only pairs panels of one kind (two lists, two forms, tiles).
 * `fill`: the page's last row reaches the bottom of the screen (up to `layout.fillMax`), so the
 * page ends on aligned panel edges and their bodies scroll. With more than one row, `rows` sizes
 * them (e.g. `auto minmax(0, 1fr)`). While the page scrolls instead it is content height.
 */
export function PageGrid({ children, rows, fill = false, sx }: { children: React.ReactNode; rows?: string; fill?: boolean; sx?: SxProps<Theme> }) {
  const ref = React.useRef<HTMLDivElement>(null);
  const height = useBoundedHeight(ref, fill);
  const filled = height !== undefined;
  return <Box ref={ref} sx={[{ display: 'grid', gap: `${layout.gutter}px`, gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'repeat(12, minmax(0, 1fr))' },
    gridTemplateRows: rows ?? (filled ? 'minmax(0, 1fr)' : undefined), height, alignItems: 'stretch', minWidth: 0 }, ...(Array.isArray(sx) ? sx : [sx])]}>
    <FilledRow.Provider value={filled}>{children}</FilledRow.Provider>
  </Box>;
}

/** The panels are in a `fill` grid that has its height: their bodies scroll within it. */
const FilledRow = React.createContext(false);

/**
 * A page of groups (Settings, System status): each group is a heading with no box, then rows of
 * panels. Groups stack in task order, `layout.group` apart; there are no column stacks.
 */
export function PanelGroup({ title, children }: { title: string; children: React.ReactNode }) {
  const id = React.useId();
  return <Box component="section" aria-labelledby={id} sx={{ minWidth: 0, '& + &': { mt: `${layout.group}px` } }}>
    <Typography id={id} component="h2" sx={{ fontSize: 14, fontWeight: 600, lineHeight: `${layout.header}px` }}>{title}</Typography>
    <PageGrid>{children}</PageGrid>
  </Box>;
}

/** The 11px uppercase label that names a panel or a column. */
export function PanelLabel({ children, component = 'h2', tone, id }: { children: React.ReactNode; component?: React.ElementType; tone?: 'attention'; id?: string }) {
  return <Typography component={component} id={id} variant="overline" sx={{ display: 'block', textTransform: 'uppercase', whiteSpace: 'nowrap', color: tone === 'attention' ? 'attentionSurface.text' : 'surface.label' }}>{children}</Typography>;
}

/** A text action that a narrow panel moves into its More menu. */
export interface PanelAction { label: string; onClick: () => void; disabled?: boolean }

function MoreActions({ items }: { items: PanelAction[] }) {
  const [anchor, setAnchor] = React.useState<HTMLElement | null>(null);
  const id = React.useId();
  return <>
    <IconButton size="small" aria-label="More actions" aria-haspopup="menu" aria-controls={anchor ? id : undefined} onClick={event => setAnchor(event.currentTarget)}><MoreVert fontSize="small" /></IconButton>
    <Menu id={id} anchorEl={anchor} open={Boolean(anchor)} onClose={() => setAnchor(null)}>
      {items.map(item => <MenuItem key={item.label} disabled={item.disabled} onClick={() => { setAnchor(null); item.onClick(); }}>{item.label}</MenuItem>)}
    </Menu>
  </>;
}

/**
 * A panel's 40px header band, never two lines. Left to right: label, chip (`children`), then text
 * actions (`moreActions`), then `actions` with at most one filled primary button, then a More
 * menu holding `menuActions` at the right edge. In a panel under 640px the text actions join the
 * More menu; the label and `actions` stay.
 */
export function PanelHeader({ title, actions, moreActions, menuActions, tone, children }: {
  title: React.ReactNode; actions?: React.ReactNode; moreActions?: PanelAction[]; menuActions?: PanelAction[]; tone?: 'attention'; children?: React.ReactNode;
}) {
  const more = moreActions && moreActions.length > 0;
  const menu = menuActions && menuActions.length > 0;
  return <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, height: layout.header, boxSizing: 'border-box', px: `${layout.inset}px`, minWidth: 0,
    bgcolor: tone === 'attention' ? 'attentionSurface.head' : 'surface.head', borderBottom: 1, borderColor: 'surface.headLine' }}>
    {typeof title === 'string' ? <PanelLabel tone={tone}>{title}</PanelLabel> : title}
    {children}
    {(actions || more || menu) && <Stack direction="row" alignItems="center" gap={1} sx={{ ml: 'auto', flexShrink: 0 }}>
      {more && <Stack direction="row" alignItems="center" gap={1} sx={{ [narrowPanel]: { display: 'none' } }}>
        {moreActions.map(item => <Button key={item.label} size="small" disabled={item.disabled} onClick={item.onClick}>{item.label}</Button>)}
      </Stack>}
      {more && !menu && <Box sx={{ display: 'none', [narrowPanel]: { display: 'block' } }}><MoreActions items={moreActions} /></Box>}
      {actions}
      {menu && <Box sx={{ [narrowPanel]: { display: 'none' } }}><MoreActions items={menuActions} /></Box>}
      {menu && <Box sx={{ display: 'none', [narrowPanel]: { display: 'block' } }}><MoreActions items={[...(moreActions ?? []), ...menuActions]} /></Box>}
    </Stack>}
  </Box>;
}

/**
 * The one panel shape: 40px header band, an optional one-line `description` under it in small grey
 * text, the body and an optional 40px footer (form actions: Save,
 * Discard). A panel is as tall as its content; panels in one PageGrid row end at the same height.
 * In a `fill` grid it takes the row's height and its body scrolls.
 * `bounded`: a list that can grow stops at the screen bottom (never under `layout.boundedRows`
 * rows) and its body scrolls; while the page scrolls instead (narrow, short window, phone) it is
 * content height. `inset` pads the body by 16px; lists pass `inset={false}`.
 */
export function Panel({ title, label, description, actions, moreActions, menuActions, headerExtra, tone, span, footer, inset = true, bounded = false, fill = false, component = 'section', sx, bodySx, children }: {
  title: React.ReactNode; label?: string; description?: React.ReactNode; actions?: React.ReactNode; moreActions?: PanelAction[]; menuActions?: PanelAction[]; headerExtra?: React.ReactNode;
  tone?: 'attention'; span?: Span; footer?: React.ReactNode; inset?: boolean; bounded?: boolean;
  /** @deprecated v3's stretch-to-row; a panel is content height now, `bounded` for a growing list. */
  fill?: boolean;
  component?: React.ElementType; sx?: SxProps<Theme>; bodySx?: SxProps<Theme>; children?: React.ReactNode;
}) {
  const name = label ?? (typeof title === 'string' ? title : undefined);
  const ref = React.useRef<HTMLElement>(null);
  const maxHeight = useBoundedHeight(ref, bounded);
  const filled = React.useContext(FilledRow);
  const scrolls = filled || (bounded && maxHeight !== undefined);
  // Clip, not hidden: a hidden panel is a scroll container, so bars pinned inside it (phone lists) would not stick to the screen.
  return <Box ref={ref} component={component} aria-label={name} sx={[{
    ...spanSx(span), minWidth: 0, minHeight: 0, display: 'grid', overflow: 'clip', containerType: 'inline-size', containerName: 'panel',
    // The body takes any height the row gives the panel, so a stretched panel keeps its footer at the bottom edge.
    gridTemplateRows: `${layout.header}px auto ${fill || scrolls ? 'minmax(0, 1fr)' : '1fr'}${footer ? ` ${layout.header}px` : ''}`,
    maxHeight: scrolls ? maxHeight : undefined,
    bgcolor: 'background.paper', border: 1, borderColor: tone === 'attention' ? 'attentionSurface.line' : 'divider', borderRadius: `${layout.radius}px`,
  }, ...(Array.isArray(sx) ? sx : [sx])]}>
    <PanelHeader title={title} actions={actions} moreActions={moreActions} menuActions={menuActions} tone={tone}>{headerExtra}</PanelHeader>
    {description && <Typography sx={{ gridRow: 2, px: `${layout.inset}px`, pt: 1.5, pb: inset ? 0 : 1.5, fontSize: 13, color: 'text.secondary' }}>{description}</Typography>}
    <Box sx={[{ gridRow: 3, minWidth: 0, minHeight: 0, ...(scrolls && { overflow: 'auto' }), ...(inset && { p: `${layout.inset}px` }) }, ...(Array.isArray(bodySx) ? bodySx : [bodySx])]}>{children}</Box>
    {footer && <Box sx={{ gridRow: 4, display: 'flex', alignItems: 'center', gap: 2, px: `${layout.inset}px`, minWidth: 0, borderTop: 1, borderColor: 'surface.headLine', fontSize: 13, whiteSpace: 'nowrap', overflow: 'hidden' }}>{footer}</Box>}
  </Box>;
}

/** A form's fields side by side, each at least `layout.field` wide, so no field stretches across a wide panel. */
export function FieldGrid({ children }: { children: React.ReactNode }) {
  return <Box sx={{ display: 'grid', gridTemplateColumns: `repeat(auto-fill, minmax(min(${layout.field}px, 100%), 1fr))`, gap: 2, alignItems: 'start', minWidth: 0 }}>{children}</Box>;
}

type Columns = string | { xs?: string; sm?: string; md?: string; lg?: string };

/** A single-line 40px row; `columns` is its grid-template-columns (responsive values allowed). */
export function ListRow({ columns, children, component = 'div', sx, ...rest }: { columns: Columns; children: React.ReactNode; component?: React.ElementType; sx?: SxProps<Theme> } & Record<string, unknown>) {
  return <Box component={component} {...rest} sx={[{ display: 'grid', gridTemplateColumns: columns, columnGap: `${layout.gutter}px`, alignItems: 'center',
    height: layout.row, flexShrink: 0, px: `${layout.inset}px`, minWidth: 0, borderBottom: 1, borderColor: 'surface.rowLine', fontSize: 13,
    '& > *': { minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }, ...(Array.isArray(sx) ? sx : [sx])]}>{children}</Box>;
}

/** A status as a coloured dot and label, for strips and compact rows (chips stay for emphasis). */
export function StatusDot({ tone, label }: { tone: StatusTone; label: string }) {
  return <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, fontSize: 13, fontWeight: 500, whiteSpace: 'nowrap', color: theme => theme.palette.tone[tone].fg }}>
    <Box component="span" aria-hidden sx={{ width: 8, height: 8, borderRadius: 4, flexShrink: 0, bgcolor: theme => theme.palette.tone[tone].dot }} />{label}
  </Box>;
}

// The pseudo-element gives the text link a 44px-high touch target without growing the 40px band.
/** A link in a panel's header band. */
export const headerLink = (to: string, text: string) => <MuiLink component={Link} to={to} underline="hover"
  sx={{ fontSize: 13, position: 'relative', '&::after': { content: '""', position: 'absolute', inset: '-12px -8px' } }}>{text}</MuiLink>;

/** A panel's read failed: keep what was shown and offer a retry, without blanking the page. */
export function ReadProblem({ error, stale, onRetry, pending }: { error: string; stale: boolean; onRetry: () => void; pending: boolean }) {
  return <Stack direction="row" alignItems="center" gap={1} role="alert" sx={{ minHeight: layout.row, px: `${layout.inset}px`, fontSize: 13, color: 'attentionSurface.text', borderBottom: 1, borderColor: 'surface.rowLine' }}>
    <span>{stale ? 'Could not refresh. Showing earlier data.' : error}</span>
    <Button size="small" onClick={onRetry} disabled={pending}>Retry</Button>
  </Stack>;
}

/** The name of the selected item in a detail panel (a run, a schedule, a folder, a recovery). */
export function DetailTitle({ children, component = 'h2' }: { children: React.ReactNode; component?: React.ElementType }) {
  return <Typography component={component} sx={{ fontSize: 20, fontWeight: 600, lineHeight: '28px', overflowWrap: 'anywhere', minWidth: 0 }}>{children}</Typography>;
}

/** A list with no rows: one 40px row inside the list with a short message and its action. */
export function EmptyRow({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return <Stack direction="row" alignItems="center" gap={1} sx={{ minHeight: layout.row, px: `${layout.inset}px`, fontSize: 13, color: 'text.secondary' }}>
    <span>{children}</span>{action}
  </Stack>;
}

/**
 * @deprecated A detail placeholder: v4 shows no detail until a row is chosen (`EmptyRow` for an
 * empty list). Kept until every caller has moved.
 */
export function EmptyPanel({ children, title = 'Details' }: { children: React.ReactNode; title?: string }) {
  return <Panel title={title} fill sx={{ flex: 1 }}>
    <Typography variant="body2" color="text.secondary">{children}</Typography>
  </Panel>;
}
