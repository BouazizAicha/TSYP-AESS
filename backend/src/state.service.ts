import { Injectable, Logger, OnModuleDestroy, OnModuleInit } from '@nestjs/common';
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'fs';
import { dirname, resolve } from 'path';
import { Subject, Subscription } from 'rxjs';
import { z, ZodTypeAny } from 'zod';
import { EventTypeConfig, ROOT, shared } from './config';
import { anchor, isoToEpoch, localToLatLon, setAnchor } from './geo';
import { JournalLevel, JournalService } from './journal.service';
import { MqttMessage, MqttService } from './mqtt.service';
import { RecorderService } from './recorder.service';
import {
  AiResult,
  AiSchema,
  BeaconSchema,
  EventSchema,
  HeartbeatSchema,
  MissionSchema,
  MissionUpdate,
  OnaBriefing,
  OnaBriefingSchema,
  OnaMap,
  OnaMapSchema,
  OnaSiteSchema,
  OnaTrailsSchema,
  Robot,
  RobotSchema,
  TargetSchema,
} from './schemas';
import { SignatureError, SigningService } from './signing';

export type Freshness = 'LIVE' | 'STALE' | 'LOST';
export type LinkStatus = 'OK' | 'DEGRADED' | 'LOST' | 'UNKNOWN';
export type Kind = 'target' | 'beacon';

/** Une cible suivie (targets/<id>) ou une balise déposée par le Writer (beacons/<id>). */
interface PointRecord {
  kind: Kind;
  id: string;
  x: number;
  y: number;
  ts: number;
  event_type: string;
  confidence: number;
  sigma_x: number;
  sigma_y: number;
  orientation: number;
  info: string;
  severity: string | null;
  source: string | null;
  flagged_lost: boolean;
  received_at: number;
  first_seen: number;
  updates: number;
  acknowledged_by?: string;
  /** Vieillissement fourni par l'ONA, et l'instant (poste) où on l'a reçu. */
  ona?: { pod: number; sigma: number; status: 'ACTIVE' | 'RESCOUT'; ageS: number; timeScale?: number; at: number };
}

export interface PlanItem {
  id: string;
  kind: Kind;
  beaconId: string | null;
  pos: { x: number; y: number };
}

/** Plan de mission envoyé par le poste de commandement (l'ONA l'exécute balise par balise). */
export interface Plan {
  plan_id: string;
  created_at: number;
  created_by: string;
  target_ids: string[];
  items: PlanItem[];
  follows_ai_proposal: boolean;
  note?: string;
  status: 'sent' | 'cancelled';
}

/** Sauvegarde de la carte : relue au redémarrage du serveur (cibles, balises, missions, plans). */
const STATE_FILE = resolve(ROOT, 'logs', 'state.json');
const STATE_MAX_AGE_S = 12 * 3600;

const ONA_PREFIXES = ['targets/', 'robots/', 'events/', 'beacons/', 'missions/', 'ona/'];
const MAX_PAYLOAD = 256 * 1024;
const now = () => Date.now() / 1000;
const SEVERITY_LEVEL: Record<string, JournalLevel> = { critical: 'critical', warn: 'caution', info: 'info' };
const MISSION_TEXT: Record<string, string> = {
  pending: 'en attente', active: 'en cours', done: 'terminée', cancelled: 'annulée', failed: 'échouée',
};

/**
 * État du poste de commandement : cibles, balises, robots, missions, lien ONA, résultats de l'IA.
 * Calcule la fraîcheur (LIVE / STALE / LOST) et le vieillissement de chaque information,
 * puis publie un instantané chaque seconde vers les navigateurs.
 */
@Injectable()
export class StateService implements OnModuleInit, OnModuleDestroy {
  private readonly log = new Logger('State');
  private readonly points = new Map<string, PointRecord>();
  private readonly robots = new Map<string, { data: Robot; received_at: number }>();
  private readonly missions = new Map<string, MissionUpdate & { received_at: number }>();
  private readonly plans: Plan[] = [];
  private readonly seenEvents = new Set<string>();
  private ai?: { data: AiResult; received_at: number };
  /** Carte LiDAR (diffusée à part, seulement quand elle change) et traces des balises RFID. */
  private lidarMap: OnaMap | null = null;
  private trails: Record<string, [number, number][]> = {};
  private onaOrigin: [number, number] | null = null;
  private briefing: (OnaBriefing & { received_at: number }) | null = null;
  readonly map$ = new Subject<OnaMap | null>();
  readonly site$ = new Subject<{ lat: number; lon: number }>();
  private lastHeartbeat?: number;
  private lastOnaMessage?: number;
  private rejected = 0;
  private verified = 0;
  private lastRejection?: { reason: string; topic: string; at: number };
  private readonly rejectNoticeAt = new Map<string, number>();
  private readonly lastStatus = new Map<string, string>();
  private lastLink: LinkStatus = 'UNKNOWN';
  private timer?: NodeJS.Timeout;
  private saveTimer?: NodeJS.Timeout;
  private dirty = false;
  private sub?: Subscription;
  readonly snapshot$ = new Subject<ReturnType<StateService['snapshot']>>();

  constructor(
    private readonly mqtt: MqttService,
    private readonly journal: JournalService,
    private readonly signing: SigningService,
    private readonly recorder: RecorderService,
  ) {}

  onModuleInit(): void {
    this.loadState();
    this.sub = this.mqtt.messages$.subscribe((m) => this.handle(m));
    this.timer = setInterval(() => this.tick(), 1000);
    this.saveTimer = setInterval(() => this.saveState(), 5000);
  }

  onModuleDestroy(): void {
    this.sub?.unsubscribe();
    if (this.timer) clearInterval(this.timer);
    if (this.saveTimer) clearInterval(this.saveTimer);
    this.saveState();
  }

  // ---------------------------------------------------------------- sauvegarde / réinitialisation
  /** Écrit la carte dans logs/state.json (fichier temporaire puis renommage : jamais de fichier à moitié écrit). */
  private saveState(): void {
    if (!this.dirty) return;
    try {
      mkdirSync(dirname(STATE_FILE), { recursive: true });
      const data = {
        saved_at: now(),
        points: [...this.points.values()],
        missions: [...this.missions.values()],
        plans: this.plans,
        map: this.lidarMap,
        trails: this.trails,
        origin: this.onaOrigin,
      };
      writeFileSync(`${STATE_FILE}.tmp`, JSON.stringify(data), 'utf8');
      renameSync(`${STATE_FILE}.tmp`, STATE_FILE);
      this.dirty = false;
    } catch (err) {
      this.log.error(`Sauvegarde de la carte impossible : ${(err as Error).message}`);
    }
  }

  /** Au démarrage : la carte reprend là où elle en était (les âges continuent de courir). */
  private loadState(): void {
    try {
      if (!existsSync(STATE_FILE)) return;
      const data = JSON.parse(readFileSync(STATE_FILE, 'utf8'));
      const age = now() - Number(data.saved_at ?? 0);
      if (!(age >= 0 && age < STATE_MAX_AGE_S)) return;
      for (const p of data.points ?? []) if (p && typeof p.id === 'string') this.points.set(p.id, p);
      for (const m of data.missions ?? []) if (m && typeof m.id === 'string') this.missions.set(m.id, m);
      for (const pl of data.plans ?? []) if (pl && typeof pl.plan_id === 'string') this.plans.push(pl);
      const map = OnaMapSchema.safeParse(data.map);
      if (map.success) this.lidarMap = map.data;
      if (data.trails && typeof data.trails === 'object') this.trails = data.trails;
      if (Array.isArray(data.origin) && data.origin.length === 2) {
        this.onaOrigin = [Number(data.origin[0]), Number(data.origin[1])];
        setAnchor(this.onaOrigin[0], this.onaOrigin[1]);
      }
      if (this.points.size || this.missions.size) {
        this.journal.record({
          kind: 'system', level: 'info', actor: 'système', action: 'state_restored',
          text: `Carte restaurée après redémarrage : ${this.points.size} cibles et balises, ${this.missions.size} missions (sauvegarde d'il y a ${Math.round(age)} s)`,
        });
      }
    } catch (err) {
      this.log.error(`Lecture de la sauvegarde impossible : ${(err as Error).message}`);
    }
  }

  /** Bouton « Réinitialiser » : carte vide. L'enregistrement précédent reste dans logs/missions/. */
  reset(): void {
    this.points.clear();
    this.robots.clear();
    this.missions.clear();
    this.plans.length = 0;
    this.seenEvents.clear();
    this.lastStatus.clear();
    this.rejectNoticeAt.clear();
    this.ai = undefined;
    this.lidarMap = null;
    this.trails = {};
    this.briefing = null;
    this.map$.next(null);
    this.dirty = true;
    this.saveState();
  }

  // ---------------------------------------------------------------- réception
  /** Compte un rejet et le journalise (au plus une fois toutes les 10 s par topic et par raison). */
  private reject(topic: string, reason: string, level: 'caution' | 'serious' = 'caution'): void {
    this.rejected += 1;
    const t = now();
    this.lastRejection = { reason, topic, at: t };
    const family = topic.split('/')[0];
    const key = `${family}|${reason}`;
    if (t - (this.rejectNoticeAt.get(key) ?? 0) > 10) {
      this.rejectNoticeAt.set(key, t);
      this.journal.record({
        kind: 'system', level, actor: 'sécurité', action: 'message_rejected',
        text: `Message rejeté sur ${topic} : ${reason}`,
      });
    }
  }

  private parse<S extends ZodTypeAny>(topic: string, schema: S, raw: unknown): z.infer<S> | null {
    const res = schema.safeParse(raw);
    if (res.success) return res.data;
    const issue = res.error.issues[0];
    this.reject(topic, `format invalide (${issue.path.join('.') || 'message'} : ${issue.message})`);
    return null;
  }

  private handle({ topic, payload }: MqttMessage): void {
    if (payload.length > MAX_PAYLOAD) {
      this.reject(topic, 'message trop volumineux');
      return;
    }
    let raw: unknown;
    if (ONA_PREFIXES.some((p) => topic.startsWith(p))) {
      // Données de l'ONA : signature Ed25519, fraîcheur et unicité vérifiées avant tout traitement
      try {
        raw = this.signing.openOna(payload);
        this.verified += 1;
      } catch (err) {
        const reason = err instanceof SignatureError ? err.message : 'contenu illisible';
        this.reject(topic, reason, reason === 'message non signé' ? 'caution' : 'serious');
        return;
      }
      this.lastOnaMessage = now();
    } else {
      try {
        raw = JSON.parse(payload.toString('utf8'));
      } catch {
        this.reject(topic, 'contenu illisible');
        return;
      }
    }
    const t = now();
    const family = topic.split('/')[0];
    this.recorder.record(topic, raw);
    if (family !== 'robots' && topic !== 'ona/heartbeat' && family !== 'cp') this.dirty = true;

    if (topic === 'ona/heartbeat') {
      if (this.parse(topic, HeartbeatSchema, raw)) this.lastHeartbeat = t;
    } else if (family === 'targets') {
      const d = this.parse(topic, TargetSchema, raw);
      if (d) {
        this.upsertPoint({
          kind: 'target', id: d.id, x: d.pos.x, y: d.pos.y, ts: isoToEpoch(d.ts),
          event_type: d.eventType ?? 'unknown',
          confidence: d.confidence ?? 0.5,
          sigma_x: d.uncertainty?.sigmaX ?? 1, sigma_y: d.uncertainty?.sigmaY ?? 1,
          orientation: d.uncertainty?.angleDeg ?? 0,
          info: '', severity: d.severity ?? null, source: d.source ?? null, flagged_lost: d.status === 'lost',
          ona: d.staleness ? { ...d.staleness, at: t } : undefined,
        }, t);
      }
    } else if (family === 'beacons') {
      const d = this.parse(topic, BeaconSchema, raw);
      if (d) {
        this.upsertPoint({
          kind: 'beacon', id: d.id, x: d.pos.x, y: d.pos.y, ts: isoToEpoch(d.ts),
          event_type: d.eventType ?? 'unknown',
          confidence: shared.beacons.default_confidence,
          sigma_x: shared.beacons.default_sigma_m, sigma_y: shared.beacons.default_sigma_m, orientation: 0,
          info: d.info ?? '', severity: d.severity ?? null, source: d.source ?? null,
          flagged_lost: d.status === 'expired',
        }, t);
      }
    } else if (family === 'robots') {
      const d = this.parse(topic, RobotSchema, raw);
      if (d) this.robots.set(d.id, { data: d, received_at: t });
    } else if (family === 'events') {
      const d = this.parse(topic, EventSchema, raw);
      if (d && !this.seenEvents.has(d.id)) {
        this.seenEvents.add(d.id);
        if (this.seenEvents.size > 5000) this.seenEvents.delete(this.seenEvents.values().next().value as string);
        this.journal.record({
          kind: 'system', level: SEVERITY_LEVEL[d.severity ?? 'info'], actor: 'ONA', action: `event_${d.type}`,
          text: d.note || `Événement ${d.type}`, data: { event_id: d.id },
        });
      }
    } else if (family === 'missions') {
      const d = this.parse(topic, MissionSchema, raw);
      if (d) {
        const prev = this.missions.get(d.id);
        if (!prev || prev.status !== d.status) {
          const dest = d.target?.beaconId ?? (d.target?.pos ? `(${d.target.pos.x.toFixed(0)} m, ${d.target.pos.y.toFixed(0)} m)` : '?');
          this.journal.record({
            kind: 'system', level: d.status === 'failed' ? 'serious' : 'info', actor: 'Executor', action: 'mission_status',
            text: `Mission ${d.id} vers ${dest} : ${MISSION_TEXT[d.status]}`, data: { mission_id: d.id, status: d.status },
          });
        }
        this.missions.set(d.id, { ...d, received_at: t });
        if (this.missions.size > 200) this.missions.delete(this.missions.keys().next().value as string);
      }
    } else if (topic === 'ona/map') {
      const m = this.parse(topic, OnaMapSchema, raw);
      if (m) {
        this.lidarMap = m;
        this.map$.next(m);
      }
    } else if (topic === 'ona/briefing') {
      const d = this.parse(topic, OnaBriefingSchema, raw);
      if (d) {
        if (!this.briefing || this.briefing.missionId !== d.missionId || this.briefing.targets.join() !== d.targets.join()) {
          this.journal.record({
            kind: 'system', level: 'info', actor: 'ONA', action: 'briefing',
            text: `Briefing remis à l'Executor par l'ONA : ${d.targets.join(' → ')}`, data: { briefing: d },
          });
        }
        this.briefing = { ...d, received_at: t };
      }
    } else if (topic === 'ona/trails') {
      const d = this.parse(topic, OnaTrailsSchema, raw);
      if (d) this.trails = d.trails as Record<string, [number, number][]>;
    } else if (topic === 'ona/site') {
      const d = this.parse(topic, OnaSiteSchema, raw);
      if (d) {
        this.onaOrigin = [d.origin[0], d.origin[1]];
        if (setAnchor(d.origin[0], d.origin[1])) {
          this.journal.record({
            kind: 'system', level: 'info', actor: 'ONA', action: 'site_origin',
            text: `Origine GPS du repère reçue de l'ONA : ${d.origin[0].toFixed(6)}, ${d.origin[1].toFixed(6)}`,
          });
          this.site$.next({ lat: d.origin[0], lon: d.origin[1] });
        }
      }
    } else if (topic === 'cp/ai/priorities') {
      const ai = this.parse(topic, AiSchema, raw);
      if (ai) this.ai = { data: ai, received_at: t };
    }
  }

  private upsertPoint(p: Omit<PointRecord, 'received_at' | 'first_seen' | 'updates' | 'acknowledged_by' | 'ona'> & { ona?: PointRecord['ona'] }, t: number): void {
    const existing = this.points.get(p.id);
    if (!existing) {
      this.points.set(p.id, { ...p, received_at: t, first_seen: t, updates: 1 });
      const cfg = this.typeConfig(p.event_type);
      const what = p.kind === 'beacon' ? 'Nouvelle balise' : 'Nouvelle cible';
      this.journal.record({
        kind: 'system', level: p.event_type === 'victim' ? 'serious' : 'caution', actor: 'système', action: 'new_target',
        text: `${what} ${p.id} : ${cfg.label.toLowerCase()}${p.info ? ` (« ${p.info.slice(0, 80)} »)` : ''}`,
        data: { target_id: p.id },
      });
      return;
    }
    if (p.ts < existing.ts) return; // message plus ancien : on garde le plus récent
    if (!p.ona) delete existing.ona;
    const fresher = p.ts > existing.ts;
    Object.assign(existing, p, { received_at: t, updates: existing.updates + (fresher ? 1 : 0) });
  }

  // ---------------------------------------------------------------- accès pour les actions opérateur
  acknowledge(targetId: string, username: string): boolean {
    const rec = this.points.get(targetId);
    if (!rec) return false;
    rec.acknowledged_by = username;
    this.dirty = true;
    return true;
  }

  hasTarget(targetId: string): boolean {
    return this.points.has(targetId);
  }

  planItem(targetId: string): PlanItem | null {
    const p = this.points.get(targetId);
    if (!p) return null;
    return { id: p.id, kind: p.kind, beaconId: p.kind === 'beacon' ? p.id : null, pos: { x: p.x, y: p.y } };
  }

  currentMap(): OnaMap | null {
    return this.lidarMap;
  }

  currentAnchor(): { lat: number; lon: number } {
    return { lat: anchor.lat, lon: anchor.lon };
  }

  aiProposal(): string[] {
    return this.ai?.data.mission_proposal.target_ids ?? [];
  }

  addPlan(plan: Plan): void {
    this.plans.push(plan);
    if (this.plans.length > 20) this.plans.shift();
    this.dirty = true;
  }

  cancelLatestPlan(): Plan | null {
    const plan = [...this.plans].reverse().find((p) => p.status === 'sent') ?? null;
    if (plan) plan.status = 'cancelled';
    this.dirty = true;
    return plan;
  }

  // ---------------------------------------------------------------- calculs
  private typeConfig(eventType: string): EventTypeConfig {
    return shared.event_types[eventType] ?? shared.default_type;
  }

  private freshness(age: number, live: number, lost: number): Freshness {
    return age < live ? 'LIVE' : age < lost ? 'STALE' : 'LOST';
  }

  private linkStatus(t: number): { status: LinkStatus; heartbeat_age_s: number | null } {
    if (!this.mqtt.connected) return { status: 'LOST', heartbeat_age_s: this.lastHeartbeat ? t - this.lastHeartbeat : null };
    if (this.lastHeartbeat === undefined) return { status: 'UNKNOWN', heartbeat_age_s: null };
    const age = t - this.lastHeartbeat;
    const status: LinkStatus = age < shared.link.degraded_s ? 'OK' : age < shared.link.lost_s ? 'DEGRADED' : 'LOST';
    return { status, heartbeat_age_s: age };
  }

  snapshot() {
    const t = now();
    const targets = [...this.points.values()].map((p) => {
      const cfg = this.typeConfig(p.event_type);
      const beacon = p.kind === 'beacon';
      const age = Math.max(0, t - p.ts);
      const live = beacon ? shared.beacons.live_s : cfg.live_s;
      const lost = beacon ? shared.beacons.lost_s : cfg.lost_s;
      const halfLife = beacon ? shared.beacons.half_life_s : cfg.half_life_s;
      const growth = (cfg.sigma_growth_m_per_min * age) / 60;
      const { latitude, longitude } = localToLatLon(p.x, p.y);
      // L'ONA calcule déjà le vieillissement (le même que reçoit l'Executor) : on l'affiche tel quel
      const ona = p.ona;
      const onaAge = ona ? ona.ageS + (t - ona.at) * (ona.timeScale ?? 1) : null;
      const onaStatus: Freshness | null = ona
        ? ona.status === 'RESCOUT' || ona.pod < 0.6 * Math.max(p.confidence, 1e-6) ? 'STALE' : 'LIVE'
        : null;
      return {
        target_id: p.id,
        kind: p.kind,
        event_type: p.event_type,
        label: cfg.label,
        info: p.info,
        severity: p.severity,
        source: p.source,
        x: p.x,
        y: p.y,
        latitude,
        longitude,
        timestamp: p.ts,
        age_s: onaAge ?? age,
        received_age_s: t - p.received_at,
        status: p.flagged_lost ? 'LOST' : onaStatus ?? this.freshness(age, live, lost),
        rescout: ona?.status === 'RESCOUT',
        time_scale: ona?.timeScale ?? 1,
        staleness_source: ona ? 'ona' : 'poste',
        live_s: live,
        lost_s: lost,
        confidence: p.confidence,
        confidence_eff: ona ? ona.pod : p.confidence * Math.pow(0.5, age / halfLife),
        sigma_x: p.sigma_x,
        sigma_y: p.sigma_y,
        sigma_x_eff: ona ? ona.sigma : Math.min(shared.sigma_max_m, p.sigma_x + growth),
        sigma_y_eff: ona ? ona.sigma : Math.min(shared.sigma_max_m, p.sigma_y + growth),
        orientation: p.orientation,
        first_seen: p.first_seen,
        updates: p.updates,
        acknowledged_by: p.acknowledged_by ?? null,
      };
    });
    const robots = [...this.robots.values()].map(({ data: r }) => {
      const age = Math.max(0, t - isoToEpoch(r.ts));
      const { latitude, longitude } = localToLatLon(r.pos.x, r.pos.y);
      return {
        robot_id: r.id,
        // writer1, writer2... sont des Writers ; executor est l'Executor
        role: r.id.startsWith('writer') ? 'writer' : r.id.startsWith('executor') ? 'executor' : r.id,
        x: r.pos.x,
        y: r.pos.y,
        latitude,
        longitude,
        battery: r.batteryPct == null ? undefined : r.batteryPct / 100,
        state: r.state ?? '',
        age_s: age,
        status: this.freshness(age, shared.robots.live_s, shared.robots.lost_s),
      };
    });
    const missions = [...this.missions.values()]
      .sort((a, b) => isoToEpoch(b.ts) - isoToEpoch(a.ts))
      .slice(0, 20)
      .map((m) => ({
        mission_id: m.id,
        status: m.status,
        objective: m.objective ?? '',
        beacon_id: m.target?.beaconId ?? null,
        pos: m.target?.pos ?? null,
        updated_at: isoToEpoch(m.ts),
      }));
    const link = this.linkStatus(t);
    return {
      server_time: t,
      link: {
        ...link,
        broker_connected: this.mqtt.connected,
        last_message_age_s: this.lastOnaMessage ? t - this.lastOnaMessage : null,
        rejected_messages: this.rejected,
      },
      integrity: {
        signatures_required: this.signing.required,
        verified: this.verified,
        rejected: this.rejected,
        last_rejection: this.lastRejection ? { ...this.lastRejection, age_s: t - this.lastRejection.at } : null,
      },
      targets,
      robots,
      // Après une réinitialisation, l'IA peut encore citer d'anciennes cibles : on ne garde que celles de la carte
      ai: this.ai
        ? {
            ...this.ai.data,
            targets: this.ai.data.targets
              .filter((a) => this.points.has(a.target_id))
              .map((a, i) => ({ ...a, rank: i + 1 })),
            mission_proposal: {
              ...this.ai.data.mission_proposal,
              target_ids: this.ai.data.mission_proposal.target_ids.filter((id) => this.points.has(id)),
            },
            age_s: t - this.ai.received_at,
          }
        : null,
      missions,
      plans: [...this.plans].reverse(),
      trails: Object.fromEntries(
        Object.entries(this.trails).map(([w, pts]) => [
          w,
          pts.map(([x, y]) => {
            const g = localToLatLon(x, y);
            return [g.latitude, g.longitude] as [number, number];
          }),
        ]),
      ),
      has_map: !!this.lidarMap,
      briefing: this.briefing
        ? { mission_id: this.briefing.missionId, targets: this.briefing.targets, status: this.briefing.status, since: isoToEpoch(this.briefing.ts) }
        : null,
    };
  }

  private tick(): void {
    const snap = this.snapshot();
    this.detectTransitions(snap);
    this.snapshot$.next(snap);
  }

  /** Journalise les changements d'état visibles par l'opérateur. */
  private detectTransitions(snap: ReturnType<StateService['snapshot']>): void {
    const linkText: Record<LinkStatus, string> = {
      OK: 'Lien ONA rétabli',
      DEGRADED: 'Lien ONA dégradé : signal irrégulier',
      LOST: 'Lien ONA perdu : les informations affichées vieillissent',
      UNKNOWN: 'Lien ONA : en attente du premier signal',
    };
    if (snap.link.status !== this.lastLink) {
      if (!(this.lastLink === 'UNKNOWN' && snap.link.status === 'OK')) {
        const level = snap.link.status === 'LOST' ? 'critical' : snap.link.status === 'DEGRADED' ? 'caution' : 'info';
        this.journal.record({ kind: 'system', level, actor: 'système', action: 'link_change', text: linkText[snap.link.status] });
      }
      this.lastLink = snap.link.status;
    }
    for (const tg of snap.targets) {
      const key = `t:${tg.target_id}`;
      const prev = this.lastStatus.get(key);
      if (prev && prev !== tg.status) {
        const what = tg.kind === 'beacon' ? 'Balise' : 'Cible';
        const text =
          tg.status === 'LIVE'
            ? `${what} ${tg.target_id} de nouveau à jour`
            : tg.status === 'STALE'
              ? `${what} ${tg.target_id} vieillit : aucune nouvelle depuis ${Math.round(tg.age_s)} s`
              : `${what} ${tg.target_id} perdue : information trop ancienne ou marquée perdue`;
        this.journal.record({
          kind: 'system', level: tg.status === 'LOST' ? 'serious' : tg.status === 'STALE' ? 'caution' : 'info',
          actor: 'système', action: 'status_change', text, data: { target_id: tg.target_id, status: tg.status },
        });
      }
      this.lastStatus.set(key, tg.status);
    }
    for (const r of snap.robots) {
      const key = `r:${r.robot_id}`;
      const prev = this.lastStatus.get(key);
      // Entre deux relais, un robot est normalement hors de portée radio : on ne journalise que la perte
      // (aucun contact depuis longtemps) et le retour après une perte.
      const notable = r.status === 'LOST' || (r.status === 'LIVE' && (prev === 'LOST' || prev === undefined));
      if (prev !== r.status && notable) {
        const name = r.robot_id === 'writer' ? 'Writer' : r.robot_id === 'executor' ? 'Executor' : r.robot_id.replace(/^writer/, 'Writer ');
        const text =
          r.status === 'LIVE'
            ? `${name} en contact radio${prev === 'LOST' ? ' de nouveau' : ''}`
            : r.role === 'writer'
              ? `${name} sans contact depuis ${Math.round(r.age_s)} s : peut-être détruit. Ses balises restent sur la carte`
              : `${name} sans contact depuis ${Math.round(r.age_s)} s (zone sans radio)`;
        this.journal.record({
          kind: 'system', level: r.status === 'LOST' ? 'critical' : r.status === 'STALE' ? 'caution' : 'info',
          actor: 'système', action: 'robot_status', text, data: { robot_id: r.robot_id, status: r.status },
        });
      }
      this.lastStatus.set(key, r.status);
    }
    if (this.ai) {
      for (const a of this.ai.data.targets) {
        const key = `f:${a.target_id}`;
        const had = this.lastStatus.get(key) === '1';
        if (a.flags.length && !had) {
          this.journal.record({
            kind: 'system', level: 'serious', actor: 'IA', action: 'ai_flag',
            text: `${a.target_id} : ${a.flags[0]}`, data: { target_id: a.target_id },
          });
        }
        this.lastStatus.set(key, a.flags.length ? '1' : '0');
      }
    }
  }
}
