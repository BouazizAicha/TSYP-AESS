'use client';

import { RuxStatus } from '@/lib/astro';
import { fmtAge, fmtTime, robotState } from '@/lib/format';
import type { AiTarget, Level, MissionLeg, RobotView, Snapshot, TargetView } from '@/lib/types';

interface Props {
  targets: TargetView[];
  aiById: Map<string, AiTarget>;
  briefing: Snapshot['briefing'];
  executor: RobotView | null;
  missions: MissionLeg[];
  serverTime: number;
  onSelect: (id: string) => void;
}

const STATUS: Record<'pending' | 'active' | 'done', { text: string; level: Level; help: string }> = {
  pending: {
    text: 'briefing reçu, départ imminent',
    level: 'standby',
    help: 'L’Executor a reçu son briefing de l’ONA à l’entrée. Il part dès qu’il a rassemblé les dernières balises.',
  },
  active: {
    text: 'en mission, zone sans radio',
    level: 'normal',
    help: 'L’Executor est entré dans la zone sinistrée. Il n’a plus aucune liaison radio : il suit les balises RFID au sol. On le reverra à son retour à l’entrée.',
  },
  done: {
    text: 'revenu à l’entrée',
    level: 'off',
    help: 'L’Executor est revenu à portée de l’ONA : la mission est terminée.',
  },
};

/**
 * Mission de l'Executor, en lecture seule. Les robots décident seuls : l'ONA calcule le briefing à partir des
 * balises et le remet à l'Executor à l'entrée. Le poste de commandement le reçoit et l'affiche ; il n'envoie
 * aucun ordre aux robots.
 */
export default function MissionPanel({ targets, aiById, briefing, executor, missions, serverTime, onSelect }: Props) {
  const byId = new Map(targets.map((t) => [t.target_id, t]));
  const ex = robotState(executor?.state);
  const st = briefing ? STATUS[briefing.status] : null;

  return (
    <section className="panel" aria-labelledby="mission-title">
      <header className="panel-head">
        <h2 id="mission-title">Mission de l’Executor</h2>
        <span className="muted small">décidée par les robots · lecture seule</span>
      </header>

      <div className="exec-card">
        <RuxStatus status={!executor ? 'off' : executor.status === 'LIVE' ? 'normal' : executor.status === 'STALE' ? 'standby' : 'caution'} />
        <span>
          <strong>Executor</strong>{' '}
          {!executor
            ? 'pas encore vu par l’ONA'
            : executor.status === 'LIVE'
              ? `à l’entrée · ${ex.text || '—'}`
              : `hors de portée radio depuis ${fmtAge(executor.age_s)}`}
        </span>
      </div>

      {!briefing || !st ? (
        <p className="empty">
          L’ONA n’a pas encore remis de briefing à l’Executor. Il part seul dès que les Writers ont signalé un feu et
          un blessé.
        </p>
      ) : (
        <>
          <div className={`brief-status lvl-${st.level}`}>
            <RuxStatus status={st.level} label={st.text} />
            <span>
              <strong>{st.text}</strong>
              <span className="sub"> briefing {briefing.mission_id} reçu à {fmtTime(briefing.since)} ({fmtAge(serverTime - briefing.since)})</span>
            </span>
          </div>
          <p className="muted small">{st.help}</p>
          <p className="why-h">Ordre suivi par l’Executor</p>
          <ol className="mission">
            {briefing.targets.map((id, i) => {
              const t = byId.get(id);
              const ai = aiById.get(id);
              return (
                <li key={id}>
                  <span className="step">{i + 1}</span>
                  <span className="mid">
                    <span>
                      <strong>{t ? t.label : id}</strong> <span className="muted">{id}</span>
                    </span>
                    <span className="sub">
                      {t?.event_type === 'fire' ? 'balle extinctrice' : t?.event_type === 'victim' ? 'kit médical' : ''}
                      {ai ? ` · avis de l’IA : #${ai.rank}, ${Math.round(ai.score)}/100` : ''}
                    </span>
                  </span>
                  {t && (
                    <button className="linkbtn" onClick={() => onSelect(id)}>
                      Voir
                    </button>
                  )}
                </li>
              );
            })}
          </ol>
          <p className="muted small">
            Règle de l’Executor : le feu d’abord (il s’étend et menace le blessé), puis le blessé. Les cibles que l’ONA
            juge trop vieilles (« à re-explorer ») sont écartées.
          </p>
        </>
      )}

      {missions.length > 0 && (
        <details className="history">
          <summary>Historique ({missions.length})</summary>
          <ul>
            {missions.map((m) => (
              <li key={`${m.mission_id}-${m.updated_at}`}>
                {fmtTime(m.updated_at)} · {m.mission_id} · {m.objective}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
