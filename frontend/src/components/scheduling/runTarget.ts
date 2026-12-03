// One label for what a run is and when, shared by every place that names a run.
import { useEffect, useState } from 'react';
import { clockTime, dayTime } from '../../utils/displayTime';
import { api } from '../../services/api';
import { RUNNER_LABELS, type ScheduleMode } from '../../types/scheduling';

/** `problem`: PyHSL cannot read the protocol or it must be imported again; its revision is null. */
export type CataloguedProtocol = { id: string; name: string; revision: string | null; modes: ScheduleMode[]; description?: string; problem?: string;
  schedule_count?: number; parameters?: Record<string, { label?: string; type?: string }> };

export function usePyHslCatalogue() {
  const [protocols, setProtocols] = useState<CataloguedProtocol[]>([]);
  useEffect(() => { api.get('/api/pyhsl/protocols').then(({ data }) => setProtocols(Array.isArray(data) ? data : [])).catch(() => {}); }, []);
  return protocols;
}

type Target = { runner?: string | null; protocol_id?: string | null; experiment_path?: string | null; parameters?: Record<string, unknown> };

/** "Champions FL · ExperimentID 328" or "DailyTipWash.hsl". */
export function targetName(target: Target, protocols: CataloguedProtocol[]) {
  if (target.runner !== 'pyhsl') return (target.experiment_path ?? '').split(/[\\/]/).pop() ?? '';
  const protocol = protocols.find(item => item.id === target.protocol_id);
  const inputs = Object.entries(target.parameters ?? {}).map(([key, value]) => `${protocol?.parameters?.[key]?.label ?? key} ${value}`);
  return [protocol?.name ?? target.protocol_id ?? '', ...inputs].join(' · ');
}

/** A run's time inside a sentence: "14:00" today, otherwise "tomorrow 14:00" or "Wed 2 Dec 14:00". */
export const runTime = (value: string) => new Date(value).toDateString() === new Date().toDateString()
  ? clockTime(new Date(value)) : dayTime(value).replace(/^(Today|Tomorrow|Yesterday)/, word => word.toLowerCase());

export const targetLine = (target: Target, protocols: CataloguedProtocol[]) =>
  `${RUNNER_LABELS[target.runner === 'pyhsl' ? 'pyhsl' : 'venus']} · ${targetName(target, protocols)}`;
