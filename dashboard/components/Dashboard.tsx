'use client';

import { RuxButton, RuxClock, RuxGlobalStatusBar, RuxMonitoringIcon } from '@/lib/astro';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { io, Socket } from 'socket.io-client';
import { backendUrl, fmtAge, robotState } from '@/lib/format';
import type { AiTarget, JournalEntry, Level, SessionUser, SiteConfig, Snapshot } from '@/lib/types';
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

const ROBOT_LEVEL: Record<string, Level> = { LIVE: 'normal', STALE: 'caution', LOST: 'critical' };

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
    socket.on('journal', (e: JournalEntry) => setJournal((j) => [e, ...j].slice(0, 200)));
    socket.on('auth_error', (msg: string) => onLogout(msg));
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

  const aiById = useMemo(() => {
    const m = new Map<string, AiTarget>();
    snap?.ai?.targets.forEach((t) => m.set(t.target_id, t));
    return m;
  }, [snap?.ai]);

  const link = snap ? LINK[snap.link.status] : LINK.UNKNOWN;
  const writer = snap?.robots.find((r) => r.role === 'writer');
  const executor = snap?.robots.find((r) => r.role === 'executor');
  const aiStale = !snap?.ai || snap.ai.age_s > 5;
  const isOperator = user.role === 'operator';
  const integrity = snap?.integrity;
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
            sublabel={snap?.link.heartbeat_age_s != null ? `signal ${fmtAge(snap.link.heartbeat_age_s)}` : '—'}
            size="small"
          />
          <RuxMonitoringIcon
            icon="satellite-transmit"
            status={robotLevel(writer)}
            label="Writer"
            sublabel={writer ? (writer.status === 'LOST' ? 'perdu' : robotState(writer.state).text) : 'absent'}
            size="small"
          />
          <RuxMonitoringIcon
            icon="mission"
            status={robotLevel(executor)}
            label="Executor"
            sublabel={executor ? (executor.status === 'LOST' ? 'perdu' : robotState(executor.state).text) : 'pas encore connecté'}
            size="small"
          />
          <RuxMonitoringIcon
            icon="verified-user"
            status={!integrity ? 'off' : !integrity.signatures_required ? 'caution' : recentReject ? 'serious' : 'normal'}
            label="Intégrité"
            sublabel={
              !integrity
                ? '—'
                : !integrity.signatures_required
                  ? 'signatures non exigées'
                  : recentReject
                    ? `rejet : ${integrity.last_rejection!.reason}`
                    : `${integrity.rejected} rejet${integrity.rejected > 1 ? 's' : ''} au total`
            }
            size="small"
          />
          <RuxMonitoringIcon
            icon="processor"
            status={aiStale ? 'caution' : 'normal'}
            label="IA"
            sublabel={aiStale ? 'indisponible' : snap?.ai?.model ?? ''}
            size="small"
          />
        </div>
        <div slot="right-side" className="right-side">
          <RuxClock timezone="Africa/Tunis" small hideDate hideLabels />
          <RuxButton secondary size="small" icon="exit-to-app" onClick={logout}>
            Déconnexion
          </RuxButton>
        </div>
      </RuxGlobalStatusBar>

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
            aiById={aiById}
            selected={selected}
            onSelect={setSelected}
            site={site}
          />
        </section>
        <aside className="side-pane">
          <TargetList
            targets={snap?.targets ?? []}
            aiById={aiById}
            aiAvailable={!aiStale}
            selected={selected}
            onSelect={setSelected}
            canAct={isOperator}
            onAck={(id) => emit('target:ack', { target_id: id })}
          />
          <MissionPanel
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
          />
          <Journal entries={journal} />
        </aside>
      </main>
    </div>
  );
}
