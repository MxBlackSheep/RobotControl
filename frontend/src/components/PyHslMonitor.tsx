import { useCallback, useEffect, useRef, useState } from 'react';
import { Box, Typography, useTheme } from '@mui/material';
import { api } from '../services/api';
import { appErrorMessage } from '../services/requestError';
import { layout } from '../theme';

/** Run Control's run body or short reading, passed on as received. Only a short reading has `operation_count`. */
export type MonitorReply = { status: string; after?: number; operation_count?: number } & Record<string, unknown>;
export type MonitorView = { deck: unknown; reply: MonitorReply };

/**
 * PyHSL's own read-only Run view (status, deck, transport and current step), mounted in a frame with scripts
 * only: no same origin, so PyHSL's code cannot reach RobotControl's sign-in tokens. The script and bodies go
 * in unchanged by postMessage; PyHSL owns the drawing and merges short readings into the whole run it holds.
 */
export default function PyHslMonitor({ view, connected, error, onPosted, onNeedWhole }: { view: MonitorView | null;
  connected: boolean; error: string | null; onPosted: (steps: number) => void; onNeedWhole: () => void }) {
  const theme = useTheme().palette.mode;
  const frame = useRef<HTMLIFrameElement | null>(null);
  const ready = useRef(false);
  // What this frame already has (the deck, a whole run to add readings to), and the last view posted to any frame.
  const hasDeck = useRef(false);
  const hasWhole = useRef(false);
  const sent = useRef<MonitorView | null>(null);
  const [script, setScript] = useState<string | null>(null);
  const [scriptError, setScriptError] = useState<string | null>(null);
  const current = useRef({ script, view, theme, connected, onPosted, onNeedWhole });
  current.current = { script, view, theme, connected, onPosted, onNeedWhole };

  const send = useCallback(() => {
    const { view, theme, onPosted, onNeedWhole } = current.current;
    const target = frame.current?.contentWindow;
    if (!ready.current || !view || !target) return;
    const { deck, reply } = view;
    // A PyHSL without short readings takes the deck and the whole run every time.
    if (reply.operation_count === undefined) target.postMessage({ deck, state: reply, theme }, '*');
    else if (reply.after === 0) {
      target.postMessage({ ...(!hasDeck.current && { deck }), state: reply, theme, connected: true }, '*');
      hasDeck.current = true;
      hasWhole.current = true;
    } else if (hasWhole.current) target.postMessage({ reading: reply, theme, connected: true }, '*');
    else return onNeedWhole();
    sent.current = view;
    // The next reading starts after what the frame has, not after what was merely read.
    if (reply.operation_count !== undefined) onPosted(reply.operation_count);
  }, []);

  /** Theme or reachability changed: say so without posting a reading again. */
  const tell = useCallback(() => {
    const { view, theme, connected } = current.current;
    const target = frame.current?.contentWindow;
    if (!ready.current || !view || !target) return;
    if (view.reply.operation_count === undefined) target.postMessage({ deck: view.deck, state: view.reply, theme }, '*');
    else if (hasDeck.current) target.postMessage({ theme, connected }, '*');
  }, []);

  const loading = useRef(false);
  // Read once; after a failure, again with each new reading, so the view returns when Run Control does.
  useEffect(() => {
    if (script || loading.current) return;
    loading.current = true;
    api.get('/api/pyhsl/monitor.js', { responseType: 'text' })
      .then(({ data }) => { setScript(data); setScriptError(null); },
        (err: any) => setScriptError(appErrorMessage(err) || 'the view could not be loaded'))
      .finally(() => { loading.current = false; });
  }, [script, view]);

  useEffect(() => {
    const listen = (event: MessageEvent) => {
      const target = frame.current?.contentWindow;
      if (event.source !== target || !target) return;
      if (event.data === 'whole') {
        hasWhole.current = false;
        current.current.onNeedWhole();
      } else if (event.data === 'ready') {
        ready.current = true;
        hasDeck.current = false;
        hasWhole.current = false;
        target.postMessage({ script: current.current.script }, '*');
        // A reloaded frame is not given a reply it already had: it gets a fresh whole run.
        const view = current.current.view;
        if (view && view === sent.current && view.reply.operation_count !== undefined) current.current.onNeedWhole();
        else send();
      }
    };
    window.addEventListener('message', listen);
    return () => window.removeEventListener('message', listen);
  }, [send]);

  useEffect(() => { send(); }, [view, send]);
  // A new reading says connected again itself, so only a loss is told on its own.
  useEffect(() => { if (!connected) tell(); }, [connected, tell]);
  useEffect(() => { tell(); }, [theme, tell]);

  // Stable, so a re-render does not detach it; a frame that unmounts must say "ready" again.
  const attachFrame = useCallback((element: HTMLIFrameElement | null) => { frame.current = element; if (!element) ready.current = false; }, []);

  const reason = scriptError || error;
  // Same size as the view, so a failure does not make the page jump.
  if (reason || !script || !view) return <Box sx={{ height: '100%', p: 3, display: 'grid', placeItems: 'center', textAlign: 'center',
    border: 1, borderColor: 'divider', borderRadius: `${layout.radius}px`, bgcolor: 'background.paper' }}>
    <Typography role={reason ? 'alert' : undefined} sx={{ fontSize: 18, fontWeight: 500, color: reason ? 'text.primary' : 'text.secondary', overflowWrap: 'anywhere' }}>
      {reason ? `Run view not shown: ${reason}` : 'Loading'}
    </Typography>
  </Box>;
  return <Box component="iframe" title="Run view" sandbox="allow-scripts" srcDoc={FRAME}
    ref={attachFrame}
    sx={{ display: 'block', width: '100%', height: '100%', border: 0 }} />;
}

// A frame without an origin cannot send RobotControl's sign-in header, so the script arrives by message
// and runs as a script element: no HTML parsing of its text.
const FRAME = `<!doctype html><meta charset="utf-8">
<style>html,body,#view{margin:0;height:100%;background:transparent}</style><div id="view"></div>
<script>
addEventListener('message', event => {
  if (event.source !== parent) return;
  if (typeof event.data.script === 'string') {
    const script = document.createElement('script');
    script.textContent = event.data.script;
    document.head.append(script);
    return;
  }
  const element = document.getElementById('view');
  // A frame whose scheme differs from the page is drawn on an opaque white canvas.
  document.documentElement.style.colorScheme = event.data.theme;
  try {
    if (typeof PyHSLMonitor === 'undefined') throw new Error('the view did not load');
    element.removeAttribute('style');
    if (PyHSLMonitor.mount(element, event.data) === 'whole') parent.postMessage('whole', '*');
  } catch (error) {
    element.style.cssText = 'display:grid;place-items:center;text-align:center;font:500 18px system-ui,sans-serif';
    element.textContent = 'Run view not shown: ' + (error && error.message || error);
  }
});
parent.postMessage('ready', '*');
</script>`;
