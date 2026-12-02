# Frontend main application

The React shell: providers, routing, navigation, page layout, appearance, shared
dialogs and keyboard shortcuts. Read this before adding a page or changing anything
every page shares.

## Structure

- `main.tsx`: imports the bundled IBM Plex fonts (`@fontsource`, so offline lab PCs render
  the same), then `BrowserRouter` → `AppearanceProvider` → `App`.
- `App.tsx`: wraps the shell in `AuthProvider`. Signed out, it renders only `LoginPage`.
  Signed in, `AppShell` renders `AppSidebar`, `RobotAttentionBanner`, the lazily loaded routes
  (`loadComponent` in `utils/BundleOptimizer.ts` retries a failed chunk load, then reloads the
  page once, since a missing chunk after an upgrade answers 404; `PageLoadBoundary`, keyed by
  route, then shows "This page could not load" with Reload while the shell stays usable), and the
  global dialogs: `MaintenanceDialog` (temporary API pause after a database restore; its one
  value, the pause's end time, lives in `utils/MaintenanceManager.ts`; Got it hides the dialog
  for that pause only, while requests stay refused until the pause ends),
  `ChangePasswordDialog` (opens when `user.must_reset`) and `KeyboardShortcutsHelp`.
- `components/navigation.tsx`: the single registry of pages, sections, URLs and UI
  permissions. The sidebar and the section tabs in `PageHeader` both read it. Page roles are
  in `pageRoles`; the sidebar, phone tabs, More, App's routes, Overview links and shortcuts
  ask `canOpen(path, user)`. Backend permissions still apply.

## Fixed frame

The window never scrolls. `App.tsx` makes the shell exactly one screen tall (`100dvh`): the
header (robot attention banner), then `main`, the only scroll area, then the phone page bar
below 900px. Before, the document scrolled under a `position: fixed` bar, and on iOS a bounce
or a collapsing browser toolbar could drag the bar up the screen with empty space below it.
`:root` also sets `overscroll-behavior: none`. Views that fit the remaining height (inspection
workspace, rack, camera) measure with `heightBelow` in `components/appShell.ts`, which works in
`main`'s coordinates however far it is scrolled, and observe `main` with `observeScrollArea`.
Scroll a view into place with `scrollIntoView`, not `window.scrollBy`.

## Navigation and sections

`AppSidebar` is the dark module rail from 900px: 224px expanded, 64px collapsed. It lists
modules only; the account menu (Change password, About, Log out) and Appearance sit at its foot.
Below 900px the phone is a monitor, not a smaller workstation: through the tunnel the server
refuses robot and lab changes (`require_local_access`), so the phone offers places to look, not
every module. `PhoneTabs` replaces the rail as the last row of the frame: four fixed tabs, Now (`/`),
Runs (`/scheduling`, admin and user), Camera and More (`/more`), with the rail's icons. While a
run is held the Now tab carries an amber dot (`robotAttention`, no extra polling). `MorePage`
lists read-only places one level deep: Tip racks, Cytomat (admin and user), Run logs (Hamilton
traces), Database tables, Reports (Data retrieval), System status and Account, then one line naming
what stays on the workstation. `navigation.tsx` owns both lists (`phoneTabs`, `moreItems`); any
page that is not a tab's own belongs to More (`phoneTabFor`). The tabs are outside `main`, so
content, focus and scroll-into-view stop above them without offsets. Checks:
`phone-navigation.spec.ts`. The phone page heading has no module label or dots: a tab's own page
titles its current section with a menu of sections (`?section=` stays the only owner); a page
opened from More is titled with the entry that was tapped (`moreItemFor`) under a "More" link
back, without a section menu; `phoneBack` decides the link (What happened, `/held`, belongs to
Now). `PageHeader sectionMenu={false}` gives a plain title to a page with its own section control
(Runs). On phones the robot status banner is a 32px strip naming the held run ("Cell feeding ·
stack 2 held since 11:02", plus "· N more"); on Now and What happened it leaves out the hold,
which they show first; connection and stale-status warnings stay everywhere.

"PyHSL run" sits under Overview for the roles that may open it, with the running dot while a run has not ended. The
shell reads the PyHSL status once for every signed-in role, viewers included (`usePyHslPolling` in `App.tsx`); the rail, Overview and the run page share it
through `usePyHslStatus`.

**Recovery is workstation work.** The server refuses recovery and resume to remote sessions
(only the workstation's own browser is local), so the banner link and Needs attention send a
remote session to What happened (`pages/HeldRunPage.tsx`) and a local one to Recovery. What
happened lists every hold (name, held since, note, who marked it), Live camera, the workstation
note (or Open recovery when local) and the newest Hamilton trace's last 20 lines. Nothing links a
hold to its own trace or recording (the recovery record has no run id), so the trace is labelled
as the newest one with its file name and time, never as the run's log; it is read only while a
run is held. Checks: `system-pages.spec.ts` ("a remote phone gets what happened…").
Collapsed, the account button shows the initial, with the name and role as a tooltip and
screen-reader text, so the signed-in user is always identifiable. Page titles name the
module; the selected tab names the section.
`useSidebarLayout` starts expanded from 1440px and remembers an explicit desktop choice in
`robotcontrol.sidebar.expanded`; without localStorage the choice lasts for the session.

Sections are URLs such as `/scheduling?section=methods`. `PageHeader` shows a module's
permitted sections as tabs (links, so Back/Forward and shared links work); pages read the
choice with `useModuleSection` or, for Scheduling, `useSchedulingSection`. Do not add another
tab bar for sections. Invalid or forbidden sections are replaced in history. `SectionPanel`
mounts a section on first visit and keeps its drafts and scroll for the page session, so a
retained panel that polls must take an `active` flag and stop its timer when hidden (CSS
hiding alone does not stop effects).

## Robot status and attention banner

`useRobotStatus` (in `hooks/useRobotStatus.ts`) is the shell's one owner of robot state: it
polls `GET /api/scheduling/status/queue` every 15 s through
`useSerialPolling` and publishes the result in `RobotStatusContext`. `RobotAttentionBanner`,
the rail's Scheduling badge, the Recovery tab badge, Overview and Maintenance's Right now
panel and Scheduling all read that context; nothing else polls for them.

- The queue reply carries scheduler `is_running` and `manual_recovery`; malformed or failed
  reads leave status unknown or stale, never healthy by default.
- `robotAttention` names why runs are held: unhealthy storage, pending recoveries, or an
  acknowledged recovery whose queued jobs still wait for Resume (`resume_required`).
- There is no always-on status bar. The banner appears on every page only while runs are
  held, while status is older than two polls ("Robot status updated N s ago · Retry"), or
  when no read has succeeded ("Robot status unavailable"). A failed read keeps the last
  known hold visible. Scheduler, HxRun, camera and database state live on Overview.
- The banner also says "Connection to RobotControl lost · retrying" (or "This device is
  offline") while the latest request through `api` got no RobotControl answer (offline,
  unreachable, timeout or a proxy page). `services/requestError.ts` owns that state; the
  `api` interceptors record each outcome and screens only read it. It adds no poller.
- `PageHeader` lists sections a remote session cannot open ("On the RobotControl computer
  only: …"), derived from `sectionRegistry`, so remote users know they exist.

Permission rules shown in the UI: Database Restore is admin **or** local; Database
Operations and Scheduling Methods are local-only; Notifications are admin-only;
RobotControl logs are for local users or remote administrators. Camera navigation never
starts or stops a live-view session.

## Design system A (instrument console)

This follows column A of the approved mock. Light and dark
share one structure; only the palette changes.

**Tokens** (`theme.ts`): everything is a multiple of 4px. `layout` holds the sizes: page
padding 24px (16px on phones), gutter 12px, panel inset 16px, panel header and list row
40px, touch row 44px, control 36px, rail 216px (64px collapsed), radius 4px. The palette
adds `surface` (header band, lines, track, label, control border), `attentionSurface` (hold
banner, attention panel, attention action) and a `dot` colour per status tone. Type scale:
page title 24/32, detail title 20/28, body 14/20 and 13/20, caption 12/16, panel label
11px uppercase. Pages never use their own spacing or colour numbers.

**Primitives** (`PageLayout.tsx`), which pages compose:
- `PageHeader`: title, section tabs and actions on one 40px row (tabs move to their own row
  and actions start at the page edge on phones).
- `PageGrid`: 12 columns with the 12px gutter; one column below md. Panels take `span`.
- `Panel`: 40px header band (`PanelLabel`, optional `headerExtra`, actions), body (16px inset
  unless `inset={false}` for lists), optional fixed 40px `footer`, `tone="attention"`.
  Panels in one grid row share its height. `label` gives a region name different from the
  visible title when a field inside would otherwise share it (Maintenance Reason).
- `ListRow`: a single-line 40px row with grid columns; rows that carry a second line
  (schedules, folders, recordings) are a fixed 56px.
- `StatusDot` (dot and label, for strips and compact rows), `StatusChip` (24px, for
  emphasis), `DetailTitle`, and `EmptyPanel` (a Details panel with a plain prompt, so both
  sides of a list/detail workspace start with the same band).

Times use `utils/displayTime.ts` (`Today 14:30`, `Mon 28 Sep 16:00`, 24-hour, fixed
three-letter names). Execution statuses map to tones in
`components/scheduling/executionStatus.ts`. Refresh is always a labelled button.

## Overview

`pages/Dashboard.tsx` follows the mock on `PageGrid`: the instrument strip (scheduler,
storage, HxRun, camera; 12 columns), Now running (8) beside Needs attention (4;
Now running takes 12 when nothing is held), Up next (6) beside Recent runs (6, both seven
single-line rows) and Latest experiment as one full-width row. SQL Server left the strip in
October 2026 at the owner's request; System status lists every database connection. Below
600px Overview is the phone's Now tab, one column in order of urgency: Needs attention (while
held), Now running (no file path; "Finishes about 14:48 · 18 min left" while within the estimate),
Up next (3 rows), Clean tips per tip size (admin and user; hidden if the deck has no "clean"
state) and `InstrumentProblems`, which lists only states that need a look (a fault, an attention
state or a stopped scheduler), each linking to System status, else "All systems OK" once every
state is known. The header says how old the robot status is ("Updated 8 s ago"). Recent runs and
Latest experiment are desktop panels; Runs holds the history. Only one layout is mounted, so no
panel polls twice; the strip and the problem lines share `useInstrumentStates`. A 390×844 first
screen shows the hold and the run whole (`system-pages.spec.ts`). Each panel has its own error boundary and Retry, so one failed read never
blanks the page. Now running shows elapsed time against the schedule's estimate; past the
estimate the bar stops claiming progress (see `runTiming`).

Row columns follow each panel's own width (`@container`), not the window: with the collapsed
rail at 900px the half-width lists are ~388px. Up next and Recent runs drop secondary columns
(repeat, then duration and start) before the name falls below ~150px. Latest experiment is one
row from 1000px of panel width; narrower, its times wrap below the method name. Strip
cells wrap by their own text, so a long state moves to the next line instead of being clipped.
Below 600px the four cells form a 2×2 grid instead, label above state, so the strip takes two
rows of 52px with no empty cell (System status is reached from the navigation, not the strip).

## Page layout and screenshot review

`PageContent` uses the full width on every screen (only `reading` keeps a 1120px measure),
so page edges never move between modules. App owns the page padding (each side set
responsively: a plain `pb` would lose to a responsive `p`), the phone page bar and the sticky
attention banner.

Styling changes are verified by screenshot review, not the behaviour suite:
`npx playwright test -c playwright.visual.config.ts` (from `frontend`) fills every screen
with fixed sample data and saves light and dark screenshots at 1440, 1280 and 390px to
`test-output/visual/latest`. `VISUAL_ROUTES`, `VISUAL_WIDTHS` and `VISUAL_MODES` narrow it.
It shares the behaviour suite's fixture server and `e2e/global-teardown.ts`, which removes the
fixture's temporary log folder when the run ends.

`InspectionWorkspace` fills the remaining viewport height (320px minimum, then the page
scrolls) and switches between list and detail at 900px of content width; see the
inspection workspace guide. Spatial pages keep the equipment's physical order and
context; never derive coordinates from display names unless the backend defines that.

`AppearanceProvider` stores System/Light/Dark in `robotcontrol-appearance`, follows the
OS in System mode, syncs between tabs and falls back to memory if storage fails.
`index.html` sets the first background colour. Use the semantic palette from
`createAppTheme`; do not hardcode light surfaces or black text. `palette.rail` colours the
sidebar, and `palette.tone` (running, completed, neutral, attention, fault) colours
`StatusChip`, the one status label for every screen; attention (amber) always means
someone must act. The approved design is linked from `docs/plans/2026-09-30-frontend-redesign.md`. Touch and narrow-screen
controls have 44px targets, including section tabs and toggle buttons (the theme's
`(pointer: coarse), (max-width: 600px)` rule), and text fields use 16px there because iOS Safari
zooms the page into a smaller field when it is focused. A text link in a 40px band keeps its size
and gets a 44px touch area from an `::after` pseudo-element (panel header links, the banner's
recovery link). Full-screen dialogs bypass the normal dialog margins.

## Messages and dialogs

- Status on a page (lists, dashboards, failed reads) is an inline MUI `Alert` with any
  Retry beside it.
- The result of an action the user started (save failed, password changed, restore
  started) uses `StatusDialog`. The owner keeps a `StatusMessage | null` and clears it in
  `onClose`; an optional `action` adds a button such as Retry, and `autoCloseMs` suits
  success messages. Messages shown inside a dialog that is already open stay inline.
- Use MUI `Dialog` directly for everything else. It already traps focus, closes on
  Escape and returns focus; do not add a focus-trap wrapper.

Keep labels short and about the content or next action; put technical detail in
Details, More or diagnostics. Keep permission limits, errors, unsaved changes,
recording and recovery state visible, and never show unknown state as success.

## Keyboard shortcuts

`hooks/useKeyboardNavigation.ts` holds the only shortcut list: Alt+1…9 for a fixed page list
named from `navigationItems` (a page the role may not open has no shortcut), Ctrl+H, Ctrl+B, Ctrl+Shift+R, `/` to focus search, Escape to clear focus,
and `?` for the help dialog, which renders the same list. Shortcuts do nothing while a
MUI modal is open or (except Escape) while typing. To change a shortcut, edit that list.
`navigation.test.tsx` and `system-pages.spec.ts` cover navigation, help and dialog
isolation; `system-pages.spec.ts` also covers the attention banner's failure cases.

## Adding a page or section

1. Pick one `PageContent` variant and one owner for the page's requests.
2. Register the page or section in `navigation.tsx`, add its guarded route in App with
   `loadComponent`, and add a shortcut only if it belongs in the Alt+number list.
3. Put primary actions in `PageHeader` or the toolbar and secondary ones under More.
4. Decide what survives Back, resizing, expansion and switching sections.
5. Write the failure cases first (`frontend/e2e/scenarios.md`) and pick checks from
   `frontend/e2e/README.md` for the affected pages and widths.

## Troubleshooting

- **Blank page after login:** a route is missing or its component throws; check the
  console. Only the Overview page (`pages/Dashboard.tsx`) is imported eagerly.
- **Wrong sidebar item or section tab:** check the section name and permission filters in
  `navigation.tsx` and the `section` query parameter.
- **Phone page bar hides content, or the page bounces as a whole:** something has made the
  document taller than the screen. Check that the shell is one screen tall and `main` has
  `overflow-y: auto`; a view that sizes itself must use `heightBelow`, not `innerHeight` and
  `window.scrollY`.
- **Banner stuck on "Robot status unavailable":** open the two status URLs above; the reply
  must carry `data.queue`, `data.manual_recovery` (may be null) and a boolean
  `data.is_running`.
- **Shortcuts do nothing:** `AppShell` calls `useKeyboardNavigation`; an open dialog
  (including a stuck invisible one) disables them.

Latest experiment prefers the active run from Dashboard's existing `usePyHslStatus` reading, with protocol, status, started time and the permitted `/pyhsl?run=` link. Unknown readings do not select a PyHSL run. Without an active run, the existing HxRun row and its polling remain. The experiments API contract is unchanged.

`components/Details.tsx` shares the native, initially closed disclosure used for connection facts and method paths. Names and warnings remain outside it. In selectable lists, the disclosure is a sibling of the selection button so keyboard toggles cannot select an item.
