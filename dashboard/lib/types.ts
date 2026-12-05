export type Freshness = 'LIVE' | 'STALE' | 'LOST';
export type Level = 'critical' | 'serious' | 'caution' | 'normal' | 'standby' | 'off';
export type Role = 'operator' | 'observer';

export interface SessionUser {
  username: string;
  role: Role;
}

export interface TargetView {
  target_id: string;
  kind: 'target' | 'beacon';
  event_type: string;
  label: string;
  info: string;
  severity: string | null;
  source: string | null;
  x: number;
  y: number;
  latitude: number;
  longitude: number;
  timestamp: number;
  age_s: number;
  received_age_s: number;
  status: Freshness;
  live_s: number;
  lost_s: number;
  confidence: number;
  confidence_eff: number;
  sigma_x: number;
  sigma_y: number;
  sigma_x_eff: number;
  sigma_y_eff: number;
  orientation: number;
  first_seen: number;
  updates: number;
  acknowledged_by: string | null;
  /** L'ONA demande une re-exploration (information trop vieille pour y envoyer l'Executor). */
  rescout?: boolean;
  /** Facteur d'accélération du temps de l'ONA (démo) ; 1 = temps réel. */
  time_scale?: number;
  /** Qui calcule le vieillissement : l'ONA (référence) ou le poste (à défaut). */
  staleness_source?: 'ona' | 'poste';
}

export interface RobotView {
  robot_id: string;
  role: string;
  x: number;
  y: number;
  latitude: number;
  longitude: number;
  battery?: number;
  state?: string;
  age_s: number;
  status: Freshness;
}

export interface Contribution {
  factor: string;
  label: string;
  points: number;
}

export interface AiTarget {
  target_id: string;
  event_type: string;
  status: Freshness;
  score: number;
  level: Level;
  rank: number;
  contributions: Contribution[];
  flags: string[];
  limits: string[];
}

export interface AiResult {
  model: string;
  generated_at: number;
  age_s: number;
  targets: AiTarget[];
  mission_proposal: { target_ids: string[]; rationale: string };
  global_factors?: { factor: string; label: string; range: string }[];
}

/** Étape de mission exécutée par l'Executor (missions/<id> publié par l'ONA). */
export interface MissionLeg {
  mission_id: string;
  status: 'pending' | 'active' | 'done' | 'cancelled' | 'failed';
  objective: string;
  beacon_id: string | null;
  pos: { x: number; y: number } | null;
  updated_at: number;
}

/** Plan envoyé par le poste de commandement. */
export interface Plan {
  plan_id: string;
  created_at: number;
  created_by: string;
  target_ids: string[];
  follows_ai_proposal: boolean;
  status: 'sent' | 'cancelled';
}

export interface Snapshot {
  server_time: number;
  link: {
    status: 'OK' | 'DEGRADED' | 'LOST' | 'UNKNOWN';
    heartbeat_age_s: number | null;
    broker_connected: boolean;
    last_message_age_s: number | null;
    rejected_messages: number;
  };
  integrity: {
    signatures_required: boolean;
    verified: number;
    rejected: number;
    last_rejection: { reason: string; topic: string; at: number; age_s: number } | null;
  };
  targets: TargetView[];
  robots: RobotView[];
  ai: AiResult | null;
  missions: MissionLeg[];
  plans: Plan[];
  /** Traces des Writers (positions GPS des balises RFID déposées), par robot. */
  trails?: Record<string, [number, number][]>;
  has_map?: boolean;
  /** Briefing remis par l'ONA à l'Executor (lecture seule : les robots décident seuls). */
  briefing?: { mission_id: string; targets: string[]; status: 'pending' | 'active' | 'done'; since: number } | null;
}

/** Carte construite par l'ONA à partir des scans LiDAR : 0 inconnu, 1 libre, 2 mur (ligne 0 = sud). */
export interface LidarMap {
  res: number;
  x0: number;
  y0: number;
  w: number;
  h: number;
  encoding: 'u8-zlib-base64';
  data: string;
  scans?: number;
  ts: string;
}

export interface JournalEntry {
  at: number;
  kind: 'system' | 'user';
  level: 'info' | 'caution' | 'serious' | 'critical';
  actor: string;
  action: string;
  text: string;
}

export interface SiteConfig {
  name?: string;
  anchor?: { lat: number; lon: number; label?: string };
  map?: { center?: [number, number]; zoom?: number; online_tiles?: string; attribution?: string };
  plan?: { image: string; bounds: [[number, number], [number, number]]; opacity?: number } | null;
}
