'use client';

import { RuxStatus } from '@/lib/astro';
import { useEffect, useRef, useState } from 'react';
import { FRESHNESS_LABEL, LEVEL_LABEL, fmtAge } from '@/lib/format';
import type { AiTarget, Level, TargetView } from '@/lib/types';

interface Props {
  targets: TargetView[];
  aiById: Map<string, AiTarget>;
  aiAvailable: boolean;
  selected: string | null;
  onSelect: (id: string) => void;
  canAct: boolean;
  onAck: (id: string) => Promise<unknown>;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n > 1 ? many : one}`;
}

function sortKey(t: TargetView, ai?: AiTarget): number {
  if (ai) return ai.rank;
  return 1000 + (t.status === 'LOST' ? 500 : 0);
}

export default function TargetList({ targets, aiById, aiAvailable, selected, onSelect, canAct, onAck }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const rowRefs = useRef(new Map<string, HTMLLIElement>());

  useEffect(() => {
    if (selected) rowRefs.current.get(selected)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [selected]);

  const rows = [...targets].sort((a, b) => sortKey(a, aiById.get(a.target_id)) - sortKey(b, aiById.get(b.target_id)));
  const active = targets.filter((t) => t.status !== 'LOST');
  const count = (type: string) => active.filter((t) => t.event_type === type).length;

  return (
    <section className="panel" aria-labelledby="targets-title">
      <header className="panel-head">
        <h2 id="targets-title">Cibles prioritaires</h2>
        <span className="muted small">
          {plural(count('victim'), 'victime', 'victimes')} · {plural(count('fire'), 'feu', 'feux')} ·{' '}
          {plural(count('gas'), 'fuite de gaz', 'fuites de gaz')} · {plural(count('structural'), 'effondrement', 'effondrements')}
        </span>
      </header>
      {!aiAvailable && rows.length > 0 && (
        <p className="note caution">IA indisponible : cibles affichées sans score, par ordre d’arrivée.</p>
      )}
      {error && <p className="note critical" role="alert">{error}</p>}
      {rows.length === 0 && (
        <p className="empty">Aucune cible reçue pour l’instant. Elles apparaîtront ici dès que l’ONA enverra des données.</p>
      )}
      <ol className="targets">
        {rows.map((t) => {
          const ai = aiById.get(t.target_id);
          const level: Level = t.status === 'LOST' ? 'off' : ai?.level ?? 'standby';
          const isOpen = open === t.target_id;
          const total = ai ? ai.contributions.reduce((s, c) => s + c.points, 0) : 0;
          return (
            <li
              key={t.target_id}
              ref={(el) => {
                if (el) rowRefs.current.set(t.target_id, el);
              }}
              className={`target${selected === t.target_id ? ' selected' : ''}${t.status === 'LOST' ? ' lost' : ''}`}
            >
              <button className="target-main" onClick={() => onSelect(t.target_id)} aria-pressed={selected === t.target_id}>
                <span className="rank">{ai ? `#${ai.rank}` : '–'}</span>
                <RuxStatus status={level} label={LEVEL_LABEL[level]} />
                <span className="tid">
                  <strong>{t.target_id}</strong> {t.kind === 'beacon' ? 'balise · ' : ''}{t.label.toLowerCase()}
                  <span className="sub">
                    {FRESHNESS_LABEL[t.status]} · {fmtAge(t.age_s)} · confiance {t.confidence_eff.toFixed(2)}
                  </span>
                </span>
                <span className="score" title="Score de priorité (0 à 100)">
                  {ai ? Math.round(ai.score) : '—'}
                  <span className="bar" style={{ width: `${Math.min(100, ai?.score ?? 0)}%` }} />
                </span>
              </button>
              <div className="target-actions">
                {!t.acknowledged_by && t.status !== 'LOST' && <span className="tag-new">Nouveau</span>}
                {ai && ai.flags.length > 0 && <span className="tag-flag">À vérifier</span>}
                {t.acknowledged_by && <span className="tag-ok">Vu par {t.acknowledged_by}</span>}
                <span className="spacer" />
                {canAct && !t.acknowledged_by && t.status !== 'LOST' && (
                  <button className="linkbtn" onClick={() => onAck(t.target_id).catch((e: Error) => setError(e.message))}>
                    ✓ Prendre en compte
                  </button>
                )}
                {ai && (
                  <button className="linkbtn" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : t.target_id)}>
                    {isOpen ? 'Masquer' : 'Pourquoi ?'}
                  </button>
                )}
              </div>
              {isOpen && ai && (
                <div className="why">
                  <p className="why-title">
                    Score {Math.round(ai.score)} · niveau {LEVEL_LABEL[ai.level].toLowerCase()}
                  </p>
                  <table>
                    <tbody>
                      {ai.contributions.map((c) => (
                        <tr key={c.factor}>
                          <td>{c.label}</td>
                          <td className={c.points >= 0 ? 'pos' : 'neg'}>
                            {c.points >= 0 ? '+' : '−'}
                            {Math.abs(c.points).toFixed(1).replace('.0', '')}
                          </td>
                        </tr>
                      ))}
                      <tr className="total">
                        <td>Total</td>
                        <td>{total.toFixed(1).replace('.0', '')}</td>
                      </tr>
                    </tbody>
                  </table>
                  {ai.flags.map((f) => (
                    <p key={f} className="note serious">Incohérence : {f}</p>
                  ))}
                  {ai.limits.map((l) => (
                    <p key={l} className="note caution">Limite : {l}</p>
                  ))}
                  {t.kind === 'beacon' && t.info && <p className="note">Message de la balise : « {t.info} »</p>}
                  <p className="muted small">
                    {t.kind === 'beacon' ? `Balise déposée il y a ${fmtAge(t.age_s)}` : `Reçue ${t.updates} fois`} · position locale ({t.x.toFixed(1)} m, {t.y.toFixed(1)} m) · source {t.source ?? '—'}
                    {t.acknowledged_by ? ` · prise en compte par ${t.acknowledged_by}` : ''}
                  </p>
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
