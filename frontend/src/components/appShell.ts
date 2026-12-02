import { useLayoutEffect, useState, type RefObject } from 'react';
import { layout } from '../theme';

/**
 * The app is a fixed frame: header, then `main` (the only scroll area), then the phone page bar.
 * The window never scrolls, so nothing can drag the header or the bar along with the content.
 */

/** Height from the top of `element` to the end of the scroll area, however far it is scrolled. */
export function heightBelow(element: Element): number {
  const main = element.closest('main');
  const top = element.getBoundingClientRect().top;
  if (!main) return (window.visualViewport?.height ?? window.innerHeight) - top;
  const offset = top - main.getBoundingClientRect().top + main.scrollTop;
  return main.clientHeight - offset - (parseFloat(getComputedStyle(main).paddingBottom) || 0);
}

/** Re-measure when the scroll area itself changes height (window, keyboard, banner, page bar). */
export function observeScrollArea(element: Element, observer: ResizeObserver) {
  const main = element.closest('main');
  if (main) observer.observe(main);
}

/**
 * The page scrolls as one instead of bounding its panels: a phone, narrow content (a 1920 screen
 * at 200% zoom) or a short window. `width` is the workspace container's width.
 */
export const pageScrolls = (width: number) =>
  window.innerWidth < 900 || width < layout.narrow || window.innerHeight < layout.short;

/** The smallest bound: a panel header and `boundedRows` list rows. */
export const minBoundedHeight = layout.header + layout.boundedRows * layout.row;

/**
 * The space from `ref`'s top to the bottom of the scroll area, for a panel or workspace that is
 * as tall as its content up to the screen bottom, never more than `layout.fillMax`. Undefined while the
 * page scrolls instead, unless `keepOnPageScroll` is true (used by `boundedDetail` readers that must
 * stay scroll containers even on phones and short windows).
 */
export function useBoundedHeight(ref: RefObject<HTMLElement | null>, enabled = true, keepOnPageScroll = false): number | undefined {
  const [height, setHeight] = useState<number>();
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element || !enabled) { setHeight(undefined); return; }
    const measure = () => {
      if (!element.getBoundingClientRect().width) return; // A visited, hidden section keeps its previous size.
      const workspace = element.closest('[data-page-pattern]') ?? element;
      if (pageScrolls(workspace.clientWidth) && !keepOnPageScroll) { setHeight(undefined); return; }
      setHeight(Math.min(layout.fillMax, Math.max(minBoundedHeight, Math.floor(heightBelow(element)))));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    if (element.parentElement) observer.observe(element.parentElement);
    observeScrollArea(element, observer);
    window.addEventListener('resize', measure);
    return () => { observer.disconnect(); window.removeEventListener('resize', measure); };
  }, [ref, enabled, keepOnPageScroll]);
  return height;
}

/**
 * True while the page's workspace (the content box, the rail already counted) is narrower than
 * `layout.narrow`. Layout follows this CSS width, never the screen's pixels, so Windows display
 * scaling (1920 at 150% is 1280 CSS px) and browser zoom pick a layout the same way.
 */
export function useNarrowWorkspace(ref: RefObject<HTMLElement | null>): boolean {
  const [narrow, setNarrow] = useState(false);
  useLayoutEffect(() => {
    const container = ref.current?.closest('[data-page-pattern]');
    if (!container) return;
    const measure = () => { if (container.clientWidth) setNarrow(container.clientWidth < layout.narrow); };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    return () => observer.disconnect();
  }, [ref]);
  return narrow;
}
