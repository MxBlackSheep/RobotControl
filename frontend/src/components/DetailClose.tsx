import type { KeyboardEvent } from 'react';
import { IconButton } from '@mui/material';
import Close from '@mui/icons-material/Close';
import { pastPhone } from './PageLayout';

/**
 * Closes a list's 4-column detail beside its title. Hidden on phones and in the narrow workspace,
 * where InspectionWorkspace shows Back instead.
 */
export default function DetailClose({ onClose }: { onClose: () => void }) {
  return <IconButton size="small" aria-label="Close details" onClick={onClose}
    sx={{ flexShrink: 0, display: 'none', ...pastPhone({ display: 'inline-flex' }, { display: 'none' }) }}><Close fontSize="small" /></IconButton>;
}

/** Escape anywhere in the detail closes it. */
export const closeOnEscape = (onClose: () => void) => (event: KeyboardEvent) => {
  if (event.key === 'Escape' && !event.defaultPrevented) { event.preventDefault(); onClose(); }
};
