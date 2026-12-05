/**
 * Explications en langage clair, calculées à partir des contributions publiées par l'IA.
 *
 * Rien n'est inventé ici : chaque phrase reprend un facteur du score (la somme des
 * contributions EST le score, cf. ai/scoring.py). On ne fait que choisir le facteur
 * le plus parlant et le dire en mots simples.
 */
import { fmtAge } from './format';
import type { AiTarget, Contribution, Snapshot, TargetView } from './types';

const TYPE_FR: Record<string, string> = {
  victim: 'Victime détectée',
  fire: 'Feu détecté',
  gas: 'Fuite de gaz détectée',
  structural: 'Effondrement détecté',
  hazard: 'Danger détecté',
  obstacle: 'Obstacle détecté',
};

/** Âge court pour une phrase : « 8 s », « 3 min », « 1 h 05 ». */
export function age(s: number): string {
  if (s < 60) return fmtAge(s);
  if (s < 3600) return `${Math.round(s / 60)} min`;
  return fmtAge(s);
}

const pts = (n: number) => `${n >= 0 ? '+' : '−'}${Math.abs(n).toFixed(1).replace('.0', '')}`;

function find(ai: AiTarget, factor: string): Contribution | undefined {
  return ai.contributions.find((c) => c.factor === factor);
}

/** « Victime détectée · confiance 94 % · il y a 8 s » : ce qu'il faut voir d'un coup d'œil. */
export function headline(t: TargetView): string {
  const what = TYPE_FR[t.event_type] ?? t.label;
  const conf = Math.round(t.confidence_eff * 100);
  return `${what} · confiance ${conf} % · il y a ${age(t.age_s)}`;
}

/**
 * Points perdus à cause de l'âge de l'information : la confiance qui a baissé
 * (20 × confiance initiale − 20 × confiance actuelle) et le bonus de fraîcheur perdu (+10 si récente).
 */
export function ageCost(t: TargetView, ai: AiTarget): number {
  const conf = find(ai, 'confidence')?.points ?? 0;
  const fresh = find(ai, 'freshness')?.points ?? 10;
  return Math.max(0, 20 * t.confidence - conf) + Math.max(0, 10 - fresh);
}

export interface Reason {
  text: string;
  points: number;
}

/** Ce qui fait monter la cible, en mots simples, du plus fort au plus faible. */
export function boosts(t: TargetView, ai: AiTarget): Reason[] {
  const out: Reason[] = [];
  for (const c of ai.contributions) {
    if (c.points <= 0) continue;
    if (c.factor === 'type') out.push({ text: `C’est une ${t.label.toLowerCase()}${t.event_type === 'victim' ? ' : priorité la plus haute' : ''}`, points: c.points });
    else if (c.factor === 'confidence') out.push({ text: `Confiance de détection : ${Math.round(t.confidence_eff * 100)} % (après vieillissement)`, points: c.points });
    else if (c.factor === 'freshness') out.push({ text: `Information récente (${age(t.age_s)})`, points: c.points });
    else if (c.factor === 'proximity') out.push({ text: c.label.replace(/^Proche d'un danger/, 'Un danger est tout près').replace(/^Menace une victime/, 'Une victime est tout près'), points: c.points });
    else out.push({ text: c.label, points: c.points });
  }
  return out.sort((a, b) => b.points - a.points);
}

/** Ce qui fait baisser la cible. L'âge est regroupé en une seule ligne, c'est ce que l'opérateur comprend. */
export function penalties(t: TargetView, ai: AiTarget): Reason[] {
  const out: Reason[] = [];
  const cost = ageCost(t, ai);
  if (cost >= 0.5) out.push({ text: `Information vieille de ${age(t.age_s)} : la situation a pu changer`, points: -cost });
  for (const c of ai.contributions) {
    if (c.points >= 0 || c.factor === 'freshness') continue;
    if (c.factor === 'uncertainty') {
      const sig = Math.max(t.sigma_x_eff, t.sigma_y_eff);
      out.push({ text: `Position imprécise (±${sig < 10 ? sig.toFixed(1).replace('.', ',') : Math.round(sig)} m)`, points: c.points });
    } else if (c.factor === 'coherence') out.push({ text: 'Donnée incohérente : à vérifier', points: c.points });
    else out.push({ text: c.label, points: c.points });
  }
  return out.filter((r) => Math.abs(r.points) >= 0.5).sort((a, b) => a.points - b.points);
}

/** Une phrase : pourquoi la cible est à ce rang. Ex. « Classée #3 surtout à cause de l'âge de l'info (3 min) ». */
export function rankReason(t: TargetView, ai: AiTarget): string {
  const cost = ageCost(t, ai);
  const coherence = find(ai, 'coherence');
  const prox = find(ai, 'proximity');
  const unc = find(ai, 'uncertainty');
  const r = `Classée #${ai.rank}`;
  if (t.status === 'LOST') return `${r} : information trop ancienne, position probablement périmée`;
  if (coherence) return `${r} : pénalisée, donnée incohérente à vérifier`;
  if (cost >= 8) return `${r} surtout à cause de l’âge de l’info (${age(t.age_s)}, ${pts(-cost)} pts)`;
  if (prox && ai.rank <= 3) return `${r} : ${prox.label.charAt(0).toLowerCase()}${prox.label.slice(1)}`;
  if (unc && unc.points <= -6) return `${r} : position imprécise (${pts(unc.points)} pts)`;
  if (ai.rank === 1) return `${r} : ${t.event_type === 'victim' ? 'victime' : t.label.toLowerCase()}, information récente et fiable`;
  return `${r} : ${t.label.toLowerCase()}, rien d’anormal`;
}

/**
 * Contexte que l'IA ne connaît pas : l'état du lien et des robots.
 * Si l'info est vieille parce que le lien est coupé, l'opérateur peut passer outre en connaissance de cause.
 */
export function humanContext(t: TargetView, ai: AiTarget, snap: Snapshot | null): string | null {
  if (!snap || t.status === 'LIVE') return null;
  if (ageCost(t, ai) < 3) return null;
  const link = snap.link;
  const outage = link.heartbeat_age_s ?? 0;
  // La coupure n'explique l'âge que si elle dure depuis une bonne partie de cet âge
  if ((link.status === 'LOST' || link.status === 'DEGRADED') && outage >= 0.5 * t.age_s) {
    return `Le lien ONA est ${link.status === 'LOST' ? 'coupé' : 'dégradé'} depuis ${age(outage)}. Cette information vieillit peut-être à cause de la coupure, pas du terrain : l’IA ne fait pas la différence. Si vous jugez la cible toujours valable, vous pouvez la passer en tête.`;
  }
  const writer = snap.robots.find((r) => r.role === 'writer');
  if (writer && writer.status === 'LOST') {
    return 'Le Writer est perdu : personne ne peut rafraîchir cette information. Elle reste sur la carte (la mémoire survit au robot), mais son âge augmente. À vous de juger si elle reste prioritaire.';
  }
  return null;
}

/** Phrase de situation pour le haut de l'écran. */
export function situation(snap: Snapshot | null): string {
  if (!snap) return 'Connexion au poste de commandement…';
  const active = snap.targets.filter((t) => t.status !== 'LOST');
  if (active.length === 0) return 'Aucune cible active pour l’instant.';
  const n = (type: string) => active.filter((t) => t.event_type === type).length;
  const parts: string[] = [];
  const add = (c: number, one: string, many: string) => c > 0 && parts.push(`${c} ${c > 1 ? many : one}`);
  add(n('victim'), 'victime', 'victimes');
  add(n('fire'), 'feu', 'feux');
  add(n('gas'), 'fuite de gaz', 'fuites de gaz');
  add(n('structural'), 'effondrement', 'effondrements');
  const other = active.length - n('victim') - n('fire') - n('gas') - n('structural');
  add(other, 'autre signalement', 'autres signalements');
  return parts.join(' · ');
}
