'use client';

import { RuxButton, RuxClock, RuxGlobalStatusBar, RuxMonitoringIcon } from '@/lib/astro';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { io, Socket } from 'socket.io-client';
import { backendUrl, fmtAge, robotState } from '@/lib/format';
import { situation } from '@/lib/explain';
import type { AiTarget, JournalEntry, LidarMap, Level, SessionUser, SiteConfig, Snapshot } from '@/lib/types';
import Journal from './Journal';
import MapView from './MapView';
import MissionPanel from './MissionPanel';
import TargetList from './TargetList';

interface Props {
  token: string;
  user: SessionUser;
  onLogout: (reason?: string) => void;
}

const LINK: Record<Snapshot['link']['status'], { level: Level; label: string }> = {
  OK: { level: 'normal', label: 'Lien ONA' },
  DEGRADED: { level: 'caution', label: 'Lien dégradé' },
  LOST: { level: 'critical', label: 'Lien perdu' },
  UNKNOWN: { level: 'standby', label: 'Lien en attente' },
};

// Entre deux relais, un robot est hors de portée radio : c'est normal (standby), pas une alarme
const ROBOT_LEVEL: Record<string, Level> = { LIVE: 'normal', STALE: 'standby', LOST: 'critical' };

/** Niveau d'un robot : le pire entre sa fraîcheur et l'état qu'il déclare (panne, nœud planté). */
function robotLevel(r: { status: string; state?: string } | undefined): Level {
  if (!r) return 'off';
  const order: Level[] = ['normal', 'caution', 'serious', 'critical'];
  const a = ROBOT_LEVEL[r.status];
  const b = robotState(r.state).level ?? 'normal';
  return order.indexOf(b) > order.indexOf(a) ? b : a;
}

export default function Dashboard({ token, user, onLogout }: Props) {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [journal, setJournal] = useState<JournalEntry[]>([]);
  const [connected, setConnected] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [site, setSite] = useState<SiteConfig | null>(null);
  const [tab, setTab] = useState<'targets' | 'mission' | 'journal'>('targets');
  const [override, setOverride] = useState<{ id: string; n: number } | null>(null);
  const [guide, setGuide] = useState(true);
  const [resetKey, setResetKey] = useState(0);
  const [lidarMap, setLidarMap] = useState<LidarMap | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [resetMsg, setResetMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    try {
      if (localStorage.getItem('lm-guide-hidden') === '1') setGuide(false);
    } catch {
      /* stockage indisponible : on affiche le guide */
    }
  }, []);
  const hideGuide = () => {
    setGuide(false);
    try {
      localStorage.setItem('lm-guide-hidden', '1');
    } catch {
      /* rien */
    }
  };
  const prioritize = useCallback((id: string) => {
    setOverride((o) => ({ id, n: (o?.n ?? 0) + 1 }));
    setTab('mission');
  }, []);
  const socketRef = useRef<Socket | null>(null);

  useEffect(() => {
    const socket = io(backendUrl(), { auth: { token }, transports: ['websocket'], reconnectionDelayMax: 3000 });
    socketRef.current = socket;
    socket.on('connect', () => setConnected(true));
    socket.on('disconnect', () => setConnected(false));
    socket.on('hello', (h: { journal: JournalEntry[]; site: SiteConfig | null }) => {
      setJournal(h.journal.slice().reverse());
      setSite(h.site ?? null);
    });
    socket.on('snapshot', (s: Snapshot) => setSnap(s));
    socket.on('map', (m: LidarMap | null) => setLidarMap(m));
    socket.on('site', (s: SiteConfig) => setSite(s));
    socket.on('journal', (e: JournalEntry) => setJournal((j) => [e, ...j].slice(0, 200)));
    socket.on('auth_error', (msg: string) => onLogout(msg));
    // Réinitialisation (par n'importe quel opérateur) : tous les écrans repartent d'une carte vide
    socket.on('reset', () => {
      setSelected(null);
      setOverride(null);
      setResetKey((k) => k + 1);
      setLidarMap(null);
    });
    return () => {
      socket.disconnect();
    };
  }, [token, onLogout]);

  const emit = useCallback(
    <T,>(event: string, payload: unknown): Promise<T> =>
      new Promise((resolve, reject) => {
        const s = socketRef.current;
        if (!s?.connected) return reject(new Error('Serveur non connecté'));
        const timer = setTimeout(() => reject(new Error('Pas de réponse du serveur')), 5000);
        const onException = (e: { message?: string }) => {
          clearTimeout(timer);
          reject(new Error(e?.message ?? 'Action refusée'));
        };
        s.once('exception', onException);
        s.emit(event, payload, (ack: T) => {
          clearTimeout(timer);
          s.off('exception', onException);
          resolve(ack);
        });
      }),
    [],
  );

  const doReset = useCallback(async () => {
    setConfirmReset(false);
    try {
      const r = await emit<{ ok: boolean; archived: string | null; ona_reached: boolean }>('map:reset', {});
      setResetMsg({
        ok: r.ona_reached,
        text: r.ona_reached
          ? `Carte réinitialisée.${r.archived ? ` Données précédentes enregistrées (${r.archived}).` : ''}`
          : 'Carte du poste vidée, mais l’ONA n’a pas reçu l’ordre (lien coupé).',
      });
    } catch (e) {
      setResetMsg({ ok: false, text: (e as Error).message });
    }
    setTimeout(() => setResetMsg(null), 8000);
  }, [emit]);

  const aiById = useMemo(() => {
    const m = new Map<string, AiTarget>();
    snap?.ai?.targets.forEach((t) => m.set(t.target_id, t));
    return m;
  }, [snap?.ai]);

  const link = snap ? LINK[snap.link.status] : LINK.UNKNOWN;
  const writers = (snap?.robots ?? []).filter((r) => r.role === 'writer');
  const writer = writers.length > 1
    ? [...writers].sort((a, b) => ['LIVE', 'STALE', 'LOST'].indexOf(b.status) - ['LIVE', 'STALE', 'LOST'].indexOf(a.status))[0]
    : writers[0];
  const writersLive = writers.filter((r) => r.status === 'LIVE').length;
  const writersLost = writers.filter((r) => r.status === 'LOST').length;
  const executor = snap?.robots.find((r) => r.role === 'executor');
  const aiStale = !snap?.ai || snap.ai.age_s > 5;
  const isOperator = user.role === 'operator';
  const integrity = snap?.integrity;
  const running = (snap?.missions ?? []).filter((m) => m.status === 'active' || m.status === 'pending').length;
  const topTarget = useMemo(() => {
    const best = snap?.ai?.targets.find((a) => a.rank === 1 && a.status !== 'LOST');
    return best ? snap?.targets.find((t) => t.target_id === best.target_id) ?? null : null;
  }, [snap]);
  const recentReject = !!integrity?.last_rejection && integrity.last_rejection.age_s < 60;

  /** Déconnexion : le serveur révoque le jeton avant qu'on l'oublie côté navigateur. */
  const logout = useCallback(async () => {
    try {
      await fetch(`${backendUrl()}/api/auth/logout`, { method: 'POST', headers: { authorization: `Bearer ${token}` } });
    } catch {
      /* serveur injoignable : le jeton expirera de lui-même */
    }
    onLogout();
  }, [token, onLogout]);

  return (
    <div className="app">
      <RuxGlobalStatusBar
        appDomain="TSYP14"
        appName="LIVING MAP"
        appVersion="phase 2"
        username={`${user.username} · ${isOperator ? 'opérateur' : 'observateur'}`}
        includeIcon={false}
      >
        <div className="status-icons">
          <RuxMonitoringIcon
            icon="antenna-receive"
            status={link.level}
            label={link.label}
            sublabel={snap?.link.status === 'OK' ? 'OK' : snap?.link.heartbeat_age_s != null ? `il y a ${fmtAge(snap.link.heartbeat_age_s)}` : '—'}
            size="small"
          />
          <RuxMonitoringIcon
            icon="satellite-transmit"
            status={robotLevel(writer)}
            label={writers.length > 1 ? 'Writers' : 'Writer'}
            sublabel={
              writers.length > 1
                ? writersLost ? `${writersLost} sans contact` : `${writersLive}/${writers.length} au relais`
                : writer ? (writer.status === 'LOST' ? 'sans contact' : writer.status === 'STALE' ? 'hors de portée' : robotState(writer.state).text) : 'absent'
            }
            size="small"
          />
          <RuxMonitoringIcon
            icon="mission"
            status={robotLevel(executor)}
            label="Executor"
            sublabel={executor ? (executor.status === 'LIVE' ? robotState(executor.state).text : 'en zone sans radio') : 'absent'}
            size="small"
          />
          <RuxMonitoringIcon
            icon="verified-user"
            status={!integrity ? 'off' : !integrity.signatures_required ? 'caution' : recentReject ? 'serious' : 'normal'}
            label="Sécurité"
            sublabel={
              !integrity
                ? '—'
                : !integrity.signatures_required
                  ? 'non signé'
                  : recentReject
                    ? 'message rejeté'
                    : integrity.rejected > 0
                      ? `OK · ${integrity.rejected} rejet${integrity.rejected > 1 ? 's' : ''}`
                      : 'OK'
            }
            size="small"
          />
          <RuxMonitoringIcon
            icon="processor"
            status={aiStale ? 'caution' : 'normal'}
            label="IA"
            sublabel={aiStale ? 'indisponible' : 'active'}
            size="small"
          />
        </div>
        <div slot="right-side" className="right-side">
          <RuxClock timezone="Africa/Tunis" small hideDate hideLabels />
          {isOperator && (
            <button className="linkbtn help-btn reset-btn" onClick={() => setConfirmReset(true)} aria-label="Réinitialiser la carte">
              ↺ Réinitialiser
            </button>
          )}
          <button className="linkbtn help-btn" onClick={() => { setGuide(true); setTab('targets'); }} aria-label="Afficher le guide rapide">
            ? Aide
          </button>
          <RuxButton secondary size="small" icon="exit-to-app" onClick={logout}>
            Déconnexion
          </RuxButton>
        </div>
      </RuxGlobalStatusBar>

      {confirmReset && (
        <div className="modal-back" role="presentation" onClick={() => setConfirmReset(false)}>
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="reset-title" onClick={(e) => e.stopPropagation()}>
            <h2 id="reset-title">Réinitialiser la carte ?</h2>
            <p>Les cibles, balises et missions seront effacées, au poste et côté ONA. Les simulateurs recommencent leur scénario.</p>
            <p className="muted small">Rien n’est perdu : les données actuelles restent enregistrées et téléchargeables dans l’onglet Journal.</p>
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => setConfirmReset(false)} autoFocus>Annuler</button>
              <button className="btn-danger" onClick={doReset}>Réinitialiser</button>
            </div>
          </div>
        </div>
      )}
      {resetMsg && (
        <div className={`banner ${resetMsg.ok ? 'banner-ok' : 'banner-caution'}`} role="status">{resetMsg.text}</div>
      )}
      {!connected && (
        <div className="banner banner-critical" role="alert">
          Connexion au serveur du poste de commandement perdue : reconnexion en cours…
        </div>
      )}
      {connected && snap && snap.link.status === 'LOST' && (
        <div className="banner banner-critical" role="alert">
          Lien ONA perdu depuis {fmtAge(snap.link.heartbeat_age_s)} : les informations affichées vieillissent et ne
          sont plus mises à jour.
        </div>
      )}
      {connected && snap && snap.link.status === 'DEGRADED' && (
        <div className="banner banner-caution" role="status">
          Lien ONA dégradé : dernier signal il y a {fmtAge(snap.link.heartbeat_age_s)}.
        </div>
      )}

      <main className="layout">
        <section className="map-pane" aria-label="Carte">
          <MapView
            targets={snap?.targets ?? []}
            robots={snap?.robots ?? []}
            resetKey={resetKey}
            lidarMap={lidarMap}
            trails={snap?.trails}
            aiById={aiById}
            selected={selected}
            onSelect={setSelected}
            site={site}
          />
        </section>
        <aside className="side-pane">
          <div className="sitrep" role="status" aria-live="polite">
            <span className="sitrep-k">Situation</span>
            <strong>{situation(snap)}</strong>
            {topTarget && (
              <span className="sitrep-next">
                À faire : vérifier <button className="linkbtn" onClick={() => { setSelected(topTarget.target_id); setTab('targets'); }}>{topTarget.target_id}</button>
                {' '}puis envoyer l’Executor (onglet Mission).
              </span>
            )}
          </div>

          {guide && (
            <div className="guide">
              <strong>Comment lire cet écran</strong>
              <ol>
                <li>La liste est <b>classée par l’IA</b> : la cible n°1 est à traiter en premier.</li>
                <li>Cliquez sur <b>Pourquoi ?</b> pour voir en une seconde ce qui la fait monter ou baisser.</li>
                <li><b>Vous décidez</b> : gardez l’ordre de l’IA ou changez-le, puis envoyez la mission.</li>
              </ol>
              <button className="linkbtn" onClick={hideGuide}>J’ai compris</button>
            </div>
          )}

          <div className="tabs" role="tablist" aria-label="Panneaux">
            <button role="tab" aria-selected={tab === 'targets'} className={tab === 'targets' ? 'on' : ''} onClick={() => setTab('targets')}>
              Cibles <span className="count">{(snap?.targets ?? []).filter((t) => t.status !== 'LOST').length}</span>
            </button>
            <button role="tab" aria-selected={tab === 'mission'} className={tab === 'mission' ? 'on' : ''} onClick={() => setTab('mission')}>
              Mission{running > 0 && <span className="count live">{running} en cours</span>}
            </button>
            <button role="tab" aria-selected={tab === 'journal'} className={tab === 'journal' ? 'on' : ''} onClick={() => setTab('journal')}>
              Journal
            </button>
          </div>

          <div role="tabpanel" hidden={tab !== 'targets'}>
            <TargetList
              key={`t${resetKey}`}
              targets={snap?.targets ?? []}
              aiById={aiById}
              aiAvailable={!aiStale}
              snap={snap}
              selected={selected}
              onSelect={setSelected}
              canAct={isOperator}
              onAck={(id) => emit('target:ack', { target_id: id })}
              onPrioritize={prioritize}
            />
          </div>
          <div role="tabpanel" hidden={tab !== 'mission'}>
            <MissionPanel
              key={`m${resetKey}`}
              targets={snap?.targets ?? []}
              aiById={aiById}
              proposal={snap?.ai?.mission_proposal ?? null}
              executor={executor ?? null}
              missions={snap?.missions ?? []}
              plans={snap?.plans ?? []}
              canSend={isOperator && connected}
              isOperator={isOperator}
              onSend={(ids) => emit<{ ok: boolean; plan: { plan_id: string } }>('mission:send', { target_ids: ids })}
              onCancel={() => emit('mission:cancel', {})}
              override={override}
            />
          </div>
          <div role="tabpanel" hidden={tab !== 'journal'}>
            <Journal entries={journal} token={token} />
          </div>
        </aside>
      </main>
    </div>
  );
}
