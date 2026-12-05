'use client';

import { RuxButton, RuxStatus } from '@/lib/astro';
import { useEffect, useState } from 'react';
import { fmtTime, robotState } from '@/lib/format';
import type { AiTarget, Level, MissionLeg, Plan, RobotView, TargetView } from '@/lib/types';

interface Props {
  targets: TargetView[];
  aiById: Map<string, AiTarget>;
  proposal: { target_ids: string[]; rationale: string } | null;
  executor: RobotView | null;
  missions: MissionLeg[];
  plans: Plan[];
  canSend: boolean;
  isOperator: boolean;
  onSend: (ids: string[]) => Promise<{ ok: boolean; plan: { plan_id: string } }>;
  onCancel: () => Promise<unknown>;
  /** Demande de l'opérateur (depuis « Pourquoi ? ») : mettre cette cible en tête, contre l'avis de l'IA. */
  override: { id: string; n: number } | null;
}

const LEG: Record<MissionLeg['status'], { text: string; level: Level }> = {
  pending: { text: 'en attente', level: 'standby' },
  active: { text: 'en cours', level: 'normal' },
  done: { text: 'terminée', level: 'off' },
  cancelled: { text: 'annulée', level: 'off' },
  failed: { text: 'échouée', level: 'serious' },
};

/**
 * L'IA propose un ordre de visite ; l'opérateur le garde ou le modifie, puis l'envoie à l'ONA (signé).
 * L'ONA l'exécute étape par étape ; chaque étape revient comme une mission avec son statut.
 */
export default function MissionPanel(props: Props) {
  const { targets, aiById, proposal, executor, missions, plans, canSend, isOperator, onSend, onCancel, override } = props;
  const [order, setOrder] = useState<string[]>([]);
  const [edited, setEdited] = useState(false);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const proposalKey = proposal?.target_ids.join(',') ?? '';

  useEffect(() => {
    if (!edited) setOrder(proposal?.target_ids ?? []);
  }, [proposalKey, edited]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!override) return;
    setOrder((o) => [override.id, ...o.filter((x) => x !== override.id)]);
    setEdited(true);
    setFeedback({ ok: true, text: `${override.id} passée en tête par l’opérateur. Vérifiez l’ordre puis envoyez.` });
  }, [override]);

  const proposed = new Set(proposal?.target_ids ?? []);
  const byId = new Map(targets.map((t) => [t.target_id, t]));
  const addable = targets.filter((t) => t.status !== 'LOST' && !order.includes(t.target_id));
  const running = missions.filter((m) => m.status === 'active' || m.status === 'pending');
  const exState = robotState(executor?.state);

  function change(next: string[]) {
    setOrder(next);
    setEdited(true);
    setFeedback(null);
  }
  function move(i: number, d: number) {
    const next = [...order];
    const j = i + d;
    if (j < 0 || j >= next.length) return;
    [next[i], next[j]] = [next[j], next[i]];
    change(next);
  }

  async function run(action: () => Promise<string>) {
    setBusy(true);
    setFeedback(null);
    try {
      setFeedback({ ok: true, text: await action() });
    } catch (e) {
      setFeedback({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" aria-labelledby="mission-title">
      <header className="panel-head">
        <h2 id="mission-title">Mission de l’Executor</h2>
        <span className="muted small">
          {executor ? `Executor : ${exState.text || '—'}` : 'Executor pas encore connecté'}
        </span>
      </header>

      {running.length > 0 && (
        <div className="legs" aria-label="Étapes en cours">
          {running.map((m) => (
            <div key={m.mission_id} className="leg">
              <RuxStatus status={LEG[m.status].level} label={LEG[m.status].text} />
              <span>
                <strong>{m.mission_id}</strong> → {m.beacon_id ?? (m.pos ? `(${m.pos.x.toFixed(0)} m, ${m.pos.y.toFixed(0)} m)` : '?')}
                <span className="sub"> {LEG[m.status].text} · {m.objective}</span>
              </span>
            </div>
          ))}
          {isOperator && (
            <RuxButton size="small" secondary icon="close" disabled={!canSend || busy}
              onClick={() => run(async () => { await onCancel(); return 'Annulation envoyée à l’ONA.'; })}>
              Annuler la mission
            </RuxButton>
          )}
        </div>
      )}

      <p className={`mission-src ${edited ? 'edited' : ''}`}>
        {edited ? 'Ordre modifié par vous : l’IA ne le change plus.' : 'Ordre proposé par l’IA, mis à jour en direct. Modifiez-le si besoin, puis envoyez.'}
      </p>
      {targets.some((t) => t.staleness_source === 'ona') && (
        <p className="muted small">
          Le briefing part à l’Executor par l’ONA, à l’entrée. Une fois entré, il n’est plus joignable (zone sans radio) :
          la mission ne peut plus être modifiée ni annulée.
        </p>
      )}
      {proposal?.rationale && !edited && (
        <details className="why-detail"><summary>Comment l’IA a choisi cet ordre</summary><p className="muted small">{proposal.rationale}</p></details>
      )}
      {order.length === 0 ? (
        <p className="muted">Aucune victime à proposer pour l’instant.</p>
      ) : (
        <ol className="mission">
          {order.map((id, i) => {
            const t = byId.get(id);
            const ai = aiById.get(id);
            return (
              <li key={id}>
                <span className="step">{i + 1}</span>
                <span className="mid">
                  <span><strong>{t ? t.label : 'Cible disparue'}</strong> <span className="muted">{id}{t?.kind === 'beacon' ? ' · balise' : ''}</span></span>
                  <span className="sub">
                    {ai ? `#${ai.rank} · score ${Math.round(ai.score)}` : ''}
                    {!proposed.has(id) && <span className="tag-op">ajout opérateur</span>}
                  </span>
                </span>
                {isOperator && (
                  <span className="mbtns">
                    <RuxButton size="small" borderless icon="arrow-upward" iconOnly aria-label={`Monter ${id}`} disabled={i === 0} onClick={() => move(i, -1)} />
                    <RuxButton size="small" borderless icon="arrow-downward" iconOnly aria-label={`Descendre ${id}`} disabled={i === order.length - 1} onClick={() => move(i, 1)} />
                    <RuxButton size="small" borderless icon="close" iconOnly aria-label={`Retirer ${id}`} onClick={() => change(order.filter((x) => x !== id))} />
                  </span>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {isOperator && (
        <div className="mission-actions">
          <select
            aria-label="Ajouter une cible à la mission"
            value=""
            onChange={(e) => e.target.value && change([...order, e.target.value])}
            disabled={addable.length === 0 || order.length >= 10}
          >
            <option value="">+ Ajouter une cible…</option>
            {addable.map((t) => (
              <option key={t.target_id} value={t.target_id}>
                {t.target_id} · {t.label.toLowerCase()}
              </option>
            ))}
          </select>
          {edited && (
            <RuxButton size="small" secondary onClick={() => { setEdited(false); setFeedback(null); }}>
              Revenir à l’IA
            </RuxButton>
          )}
          <RuxButton icon="send" disabled={!canSend || busy || order.length === 0}
            onClick={() => run(async () => {
              const res = await onSend(order);
              setEdited(false);
              return `Plan ${res.plan.plan_id} envoyé via l’ONA (signé).`;
            })}>
            Envoyer la mission
          </RuxButton>
        </div>
      )}
      {!isOperator && <p className="note">Lecture seule : l’envoi de mission est réservé à l’opérateur.</p>}
      {feedback && (
        <p className={`note ${feedback.ok ? 'ok' : 'critical'}`} role="status">
          {feedback.text}
        </p>
      )}
      {(plans.length > 0 || missions.length > 0) && (
        <details className="history">
          <summary>Historique ({plans.length} plans, {missions.length} étapes)</summary>
          <ul>
            {plans.map((p) => (
              <li key={p.plan_id}>
                {fmtTime(p.created_at)} · {p.plan_id} · {p.target_ids.join(' → ')} · {p.created_by}
                {p.follows_ai_proposal ? ' · proposition IA' : ' · modifié'}
                {p.status === 'cancelled' ? ' · annulé' : ''}
              </li>
            ))}
            {missions.map((m) => (
              <li key={m.mission_id}>
                {fmtTime(m.updated_at)} · {m.mission_id} → {m.beacon_id ?? 'position'} · {LEG[m.status].text}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
