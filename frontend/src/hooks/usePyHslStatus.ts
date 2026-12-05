import { createContext, useContext, useState } from 'react';
import { api } from '../services/api';
import { useSerialPolling } from './useSerialPolling';
import type { StatusTone } from '../theme';

export type PyHslRun = {
  run_id: string; protocol: string; status: string; mode: string | null;
  completed_count: number | null; error: string | null; error_summary?: string | null; origin: string | null; created_at: string;
};

export type PyHslStatus = {
  state: 'running' | 'not_running' | 'unknown';
  reason: string;
  checked_at: string | null;
  run: PyHslRun | null;
  /** The newest run Run Control lists, ended or not; null whenever `run` cannot be trusted either. */
  last_run: PyHslRun | null;
  /** PyHSL's deck-clear mark: false after a run a person must check; null when unknown. */
  deck_clear: { clear: boolean | null; run_id: string | null };
};

/** The backend's stored reading; a failed read clears it, so old data never reads as current. */
export function usePyHslPolling(owner: string | null) {
  const [status, setStatus] = useState<PyHslStatus | null>(null);
  const polling = useSerialPolling<PyHslStatus>({
    interval: 15000,
    enabled: owner !== null,
    identity: owner,
    request: async () => (await api.get('/api/pyhsl/status')).data,
    onSuccess: setStatus,
  });
  return polling.error ? null : status;
}

/** Read once by the app shell; the menu, Overview and the run page share it. */
export const PyHslStatusContext = createContext<PyHslStatus | null>(null);
export const usePyHslStatus = () => useContext(PyHslStatusContext);

/** The PyHSL run of an execution history row, when it has one. */
export function pyhslRunId(record: { pyhsl?: unknown }): string | null {
  return receiptText(record, 'run_id');
}

/** The whole error of a failed scheduled run, kept when its history message is PyHSL's one-line summary. */
export function pyhslFullError(record: { pyhsl?: unknown }): string | null {
  return receiptText(record, 'error');
}

function receiptText(record: { pyhsl?: unknown }, key: 'run_id' | 'error'): string | null {
  let receipt = record.pyhsl;
  if (typeof receipt === 'string') {
    try { receipt = JSON.parse(receipt); } catch { return null; }
  }
  const value = (receipt as Record<string, unknown> | null | undefined)?.[key];
  return typeof value === 'string' ? value : null;
}

/** The deck needs checking. Any active run, scheduled ones included, takes precedence. */
export function deckNotClear(status: PyHslStatus): boolean {
  return status.deck_clear.clear === false && !status.run;
}

/** Run Control's state for the instrument strip. Unknown is never healthy. */
export function pyhslState(status: PyHslStatus | null): [string, StatusTone] {
  if (status && deckNotClear(status)) return ['Deck not clear', 'attention'];
  if (!status || status.state === 'unknown') return ['Unknown', 'neutral'];
  if (status.state === 'not_running') return ['Not running', 'neutral'];
  if (status.run) return ['Running', 'running'];
  return status.deck_clear.clear !== null ? ['Idle', 'completed'] : ['Unknown', 'neutral'];
}
