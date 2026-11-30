'use client';

/**
 * Composants Astro UXDS utilisés directement comme web components (React 19 les gère nativement).
 * On n'utilise pas @astrouxds/react : sa version 8.0.0 appelle `applyPolyfills`, supprimé du loader 8.0.1.
 */
import { defineCustomElements } from '@astrouxds/astro-web-components/loader';
import type { ReactNode } from 'react';
import type { Level } from './types';

if (typeof window !== 'undefined') {
  void defineCustomElements(window);
}

/* eslint-disable @typescript-eslint/no-explicit-any */
declare module 'react' {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace JSX {
    interface IntrinsicElements {
      'rux-status': any;
      'rux-button': any;
      'rux-clock': any;
      'rux-global-status-bar': any;
      'rux-monitoring-icon': any;
    }
  }
}

export function RuxStatus({ status, label }: { status: Level; label?: string }) {
  return <rux-status status={status} aria-label={label} role={label ? 'img' : undefined} />;
}

interface ButtonProps {
  children?: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  secondary?: boolean;
  borderless?: boolean;
  size?: 'small' | 'medium' | 'large';
  icon?: string;
  iconOnly?: boolean;
  'aria-label'?: string;
  'aria-expanded'?: boolean;
}

export function RuxButton({ children, onClick, iconOnly, ...rest }: ButtonProps) {
  return (
    <rux-button {...rest} iconOnly={iconOnly} onClick={rest.disabled ? undefined : onClick}>
      {children}
    </rux-button>
  );
}

export function RuxClock(props: { timezone?: string; small?: boolean; hideDate?: boolean; hideLabels?: boolean }) {
  return <rux-clock {...props} />;
}

export function RuxMonitoringIcon(props: { icon: string; status: Level; label: string; sublabel?: string; size?: string }) {
  return <rux-monitoring-icon {...props} />;
}

export function RuxGlobalStatusBar(props: {
  appDomain: string;
  appName: string;
  appVersion: string;
  username?: string;
  includeIcon?: boolean;
  children?: ReactNode;
}) {
  return <rux-global-status-bar {...props} />;
}
