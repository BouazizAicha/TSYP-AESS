import type { Freshness, Level } from './types';

/** Adresse du serveur NestJS : même origine en production, port 3001 en développement. */
export function backendUrl(): string {
  const fromEnv = process.env.NEXT_PUBLIC_BACKEND_URL;
  if (fromEnv) return fromEnv;
  const { hostname, port, origin } = window.location;
  return port === '3000' ? `https://${hostname}:3001` : origin;
}

export function fmtAge(s: number | null | undefined): string {
  if (s === null || s === undefined || !isFinite(s)) return '—';
  if (s < 1) return 'à l’instant';
  if (s < 60) return `${Math.round(s)} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(Math.floor(s % 60)).padStart(2, '0')}`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')}`;
}

export function fmtTime(epoch: number): string {
  return new Date(epoch * 1000).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export const FRESHNESS_LABEL: Record<Freshness, string> = {
  LIVE: 'À jour',
  STALE: 'Vieillit',
  LOST: 'Perdue',
};

export const LEVEL_LABEL: Record<Level, string> = {
  critical: 'Critique',
  serious: 'Sérieux',
  caution: 'Attention',
  normal: 'Normal',
  standby: 'En attente',
  off: 'Hors service',
};

/** Couleurs de statut Astro UXDS (thème sombre). La couleur n'est jamais seule : forme + texte. */
export const LEVEL_COLOR: Record<Level, string> = {
  critical: '#ff3838',
  serious: '#ffb302',
  caution: '#fce83a',
  normal: '#56f000',
  standby: '#2dccff',
  off: '#a4abb6',
};

export const TYPE_LETTER: Record<string, string> = {
  victim: 'V',
  fire: 'F',
  gas: 'G',
  structural: 'S',
  hazard: 'D',
  obstacle: 'O',
};

/** État d'un robot (contrat de la phase 1) -> libellé et niveau de statut. */
export function robotState(state: string | undefined): { text: string; level: Level | null } {
  const s = state ?? '';
  if (s === 'node-down') return { text: 'nœud planté', level: 'critical' };
  if (s.startsWith('fault')) return { text: `panne ${s.slice(6, -1) || 'capteur'}`, level: 'serious' };
  if (s === 'degraded') return { text: 'dégradé', level: 'caution' };
  const fr: Record<string, string> = {
    exploring: 'exploration', idle: 'en attente', moving: 'en route', inspecting: 'inspection', returning: 'retour',
    // Executor de living_map_ws
    wait_briefing: 'attend votre feu vert', navigate: 'en mission', approach: 'intervention', done: 'mission faite',
    finished: 'revenu à l’entrée',
  };
  if (s.startsWith('waypoint')) return { text: `exploration (${s.slice(9)})`, level: null };
  return { text: fr[s] ?? s, level: null };
}

/** Forme par type d'événement (lisible sans la couleur). */
export function typeShape(eventType: string, size: number, fill: string, stroke: string, dash: string): string {
  const s = size;
  const h = s / 2;
  const common = `fill="${fill}" stroke="${stroke}" stroke-width="2" ${dash ? `stroke-dasharray="${dash}"` : ''}`;
  switch (eventType) {
    case 'victim':
      return `<circle cx="${h}" cy="${h}" r="${h - 2}" ${common}/>`;
    case 'fire':
    case 'hazard':
      return `<polygon points="${h},2 ${s - 2},${s - 2} 2,${s - 2}" ${common}/>`;
    case 'gas':
      return `<polygon points="${h},2 ${s - 2},${h} ${h},${s - 2} 2,${h}" ${common}/>`;
    case 'structural':
    case 'obstacle':
      return `<rect x="2" y="2" width="${s - 4}" height="${s - 4}" ${common}/>`;
    default:
      return `<circle cx="${h}" cy="${h}" r="${h - 4}" ${common} stroke-dasharray="2 3"/>`;
  }
}
