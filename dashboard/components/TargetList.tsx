'use client';

import { RuxStatus } from '@/lib/astro';
import { useEffect, useRef, useState } from 'react';
import { LEVEL_LABEL, TYPE_LETTER, fmtAge } from '@/lib/format';
import { boosts, headline, humanContext, penalties, rankReason } from '@/lib/explain';
import type { AiTarget, Level, Snapshot, TargetView } from '@/lib/types';

interface Props {
  targets: TargetView[];
  aiById: Map<string, AiTarget>;
  aiAvailable: boolean;
  snap: Snapshot | null;
  selected: string | null;
  onSelect: (id: string) => void;
  canAct: boolean;
  onAck: (id: string) => Promise<unknown>;
  onPrioritize: (id: string) => void;
}

function sortKey(t: TargetView, ai?: AiTarget): number {
  if (ai) return ai.rank;
  return 1000 + (t.status === 'LOST' ? 500 : 0);
}

const fmt = (n: number) => `${n >= 0 ? '+' : '−'}${Math.abs(n).toFixed(1).replace('.0', '')}`;

export default function TargetList(props: Props) {
  const { targets, aiById, aiAvailable, snap, selected, onSelect, canAct, onAck, onPrioritize } = props;
  const [open, setOpen] = useState<string | null>(null);
  const [showLost, setShowLost] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rowRefs = useRef(new Map<string, HTMLLIElement>());

  useEffect(() => {
    if (selected) rowRefs.current.get(selected)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [selected]);

  const sorted = [...targets].sort((a, b) => sortKey(a, aiById.get(a.target_id)) - sortKey(b, aiById.get(b.target_id)));
  const lost = sorted.filter((t) => t.status === 'LOST');
  const rows = showLost ? sorted : sorted.filter((t) => t.status !== 'LOST');

  return (
    <section className="panel" aria-label="Cibles classées par priorité">
      {!aiAvailable && targets.length > 0 && (
        <p className="note caution">IA indisponible : cibles affichées sans classement, par ordre d’arrivée.</p>
      )}
      {error && <p className="note critical" role="alert">{error}</p>}
      {targets.length === 0 && (
        <p className="empty">Aucune cible pour l’instant. Elles apparaîtront ici, classées par priorité, dès que l’ONA enverra des données.</p>
      )}
      <ol className="targets">
        {rows.map((t) => {
          const ai = aiById.get(t.target_id);
          const level: Level = t.status === 'LOST' ? 'off' : ai?.level ?? 'standby';
          const isOpen = open === t.target_id;
          const total = ai ? ai.contributions.reduce((s, c) => s + c.points, 0) : 0;
          const ctx = ai && isOpen ? humanContext(t, ai, snap) : null;
          return (
            <li
              key={t.target_id}
              ref={(el) => {
                if (el) rowRefs.current.set(t.target_id, el);
              }}
              className={`target lvl-${level}${selected === t.target_id ? ' selected' : ''}${t.status === 'LOST' ? ' lost' : ''}`}
            >
              <button className="target-main" onClick={() => onSelect(t.target_id)} aria-pressed={selected === t.target_id}>
                <span className="rank">{ai ? `#${ai.rank}` : '–'}</span>
                <span className="tbody">
                  <span className="ttitle">
                    <RuxStatus status={level} label={LEVEL_LABEL[level]} />
                    <span className={`tletter t-${t.event_type}`} aria-hidden="true">{TYPE_LETTER[t.event_type] ?? '?'}</span>
                    <strong>{t.label}</strong>
                    <span className="muted">{t.target_id}{t.kind === 'beacon' ? ' · balise' : ''}</span>
                  </span>
                  <span className="headline">{headline(t)}</span>
                  {ai && !isOpen && <span className="reason">{rankReason(t, ai)}</span>}
                </span>
                <span className="score" title="Score de priorité (0 à 100)">
                  {ai ? Math.round(ai.score) : '—'}
                  <span className="score-unit">/100</span>
                </span>
              </button>
              <div className="target-actions">
                {!t.acknowledged_by && t.status !== 'LOST' && <span className="tag-new">Nouveau</span>}
                {ai && ai.flags.length > 0 && <span className="tag-flag">À vérifier</span>}
                {t.rescout && <span className="tag-flag" title="L'ONA juge l'information trop vieille">À re-explorer</span>}
                {t.acknowledged_by && <span className="tag-ok">✓ vu par {t.acknowledged_by}</span>}
                <span className="spacer" />
                {ai && (
                  <button className={`why-btn${isOpen ? ' on' : ''}`} aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : t.target_id)}>
                    {isOpen ? 'Fermer' : 'Pourquoi ?'}
                  </button>
                )}
                {canAct && !t.acknowledged_by && t.status !== 'LOST' && (
                  <button className="linkbtn" onClick={() => onAck(t.target_id).catch((e: Error) => setError(e.message))}>
                    Marquer vu
                  </button>
                )}
              </div>

              {isOpen && ai && (
                <div className="why" role="region" aria-label={`Pourquoi ${t.target_id} est classée #${ai.rank}`}>
                  <p className="why-title">Pourquoi #{ai.rank} ?</p>
                  <p className="why-lead">{rankReason(t, ai)}.</p>

                  <div className="why-cols">
                    <div>
                      <p className="why-h up">▲ Ce qui la fait monter</p>
                      <ul className="why-list">
                        {boosts(t, ai).map((r) => (
                          <li key={r.text}><span>{r.text}</span><b className="pos">{fmt(r.points)}</b></li>
                        ))}
                      </ul>
                    </div>
                    <div>
                      <p className="why-h down">▼ Ce qui la fait baisser</p>
                      <ul className="why-list">
                        {penalties(t, ai).map((r) => (
                          <li key={r.text}><span>{r.text}</span><b className="neg">{fmt(r.points)}</b></li>
                        ))}
                        {penalties(t, ai).length === 0 && <li className="muted">Rien</li>}
                      </ul>
                    </div>
                  </div>

                  {ai.flags.map((f) => (
                    <p key={f} className="note serious">Incohérence : {f}</p>
                  ))}
                  {ai.limits.map((l) => (
                    <p key={l} className="note caution">Limite : {l}</p>
                  ))}

                  {t.rescout && (
                    <div className="note context">
                      <strong>L’ONA demande une re-exploration (RESCOUT)</strong>
                      <p>Sa confiance est tombée sous le seuil : l’IA ne la propose pas. Si vous savez qu’elle est toujours valable, vous pouvez quand même l’envoyer : l’Executor la traitera comme active.</p>
                    </div>
                  )}
                  {ctx && (
                    <div className="note context">
                      <strong>Ce que l’IA ne sait pas</strong>
                      <p>{ctx}</p>
                    </div>
                  )}

                  {t.kind === 'beacon' && t.info && <p className="note">Message de la balise : « {t.info} »</p>}

                  <div className="decide">
                    <span>L’IA propose, <strong>vous décidez</strong>.</span>
                    {canAct && t.status !== 'LOST' && (
                      <button className="btn-secondary" onClick={() => onPrioritize(t.target_id)}>
                        Passer en tête de la mission
                      </button>
                    )}
                  </div>

                  <details className="why-detail">
                    <summary>Détail du calcul (score = somme des lignes)</summary>
                    <table>
                      <tbody>
                        {ai.contributions.map((c) => (
                          <tr key={c.factor}>
                            <td>{c.label}</td>
                            <td className={c.points >= 0 ? 'pos' : 'neg'}>{fmt(c.points)}</td>
                          </tr>
                        ))}
                        <tr className="total">
                          <td>Score</td>
                          <td>{Math.max(0, total).toFixed(1).replace('.0', '')}</td>
                        </tr>
                      </tbody>
                    </table>
                    <p className="muted small">
                      {t.staleness_source === 'ona'
                        ? `Vieillissement calculé par l’ONA${(t.time_scale ?? 1) > 1.05 ? ` (temps accéléré ×${Math.round(t.time_scale ?? 1)} pour la démo)` : ''} · `
                        : ''}
                      {t.kind === 'beacon' ? `Balise déposée il y a ${fmtAge(t.age_s)}` : `Reçue ${t.updates} fois`} · position locale ({t.x.toFixed(1)} m, {t.y.toFixed(1)} m) · source {t.source ?? '—'} · modèle {snap?.ai?.model ?? '—'}
                    </p>
                  </details>
                </div>
              )}
            </li>
          );
        })}
      </ol>
      {lost.length > 0 && (
        <button className="linkbtn show-lost" onClick={() => setShowLost(!showLost)}>
          {showLost ? 'Masquer' : 'Afficher'} les {lost.length} cible{lost.length > 1 ? 's' : ''} perdue{lost.length > 1 ? 's' : ''}
        </button>
      )}
    </section>
  );
}
