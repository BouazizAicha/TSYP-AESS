import { config as loadDotenv } from 'dotenv';
import { existsSync, readFileSync } from 'fs';
import { isAbsolute, resolve } from 'path';

/** Racine du dépôt : backend/src (ou backend/dist) -> ../.. */
export const ROOT = resolve(__dirname, '..', '..');

const envPath = resolve(ROOT, '.env');
if (!existsSync(envPath)) {
  // eslint-disable-next-line no-console
  console.error('Fichier .env introuvable : lancez d\'abord  python3 scripts/setup.py');
  process.exit(1);
}
loadDotenv({ path: envPath, quiet: true } as any);

function required(name: string): string {
  const v = process.env[name];
  if (!v) {
    // eslint-disable-next-line no-console
    console.error(`Variable ${name} manquante dans .env`);
    process.exit(1);
  }
  return v;
}

const fromRoot = (p: string) => (isAbsolute(p) ? p : resolve(ROOT, p));

export type Role = 'operator' | 'observer';

export interface EventTypeConfig {
  label: string;
  weight: number;
  live_s: number;
  lost_s: number;
  half_life_s: number;
  sigma_growth_m_per_min: number;
  max_speed_m_s: number;
}

export interface SharedConfig {
  event_types: Record<string, EventTypeConfig>;
  default_type: EventTypeConfig;
  beacons: { live_s: number; lost_s: number; half_life_s: number; default_sigma_m: number; default_confidence: number };
  sigma_max_m: number;
  robots: { live_s: number; lost_s: number };
  link: { degraded_s: number; lost_s: number };
}

export const shared: SharedConfig = JSON.parse(
  readFileSync(resolve(ROOT, 'config', 'event-types.json'), 'utf8'),
);

const tlsCert = process.env.TLS_CERT ? fromRoot(process.env.TLS_CERT) : '';
const tlsKey = process.env.TLS_KEY ? fromRoot(process.env.TLS_KEY) : '';
const useTls = process.env.USE_TLS !== 'false' && !!tlsCert && existsSync(tlsCert) && existsSync(tlsKey);

export const settings = {
  port: Number(process.env.BACKEND_PORT ?? 3001),
  tls: useTls ? { cert: tlsCert, key: tlsKey } : null,
  corsOrigins: (process.env.CORS_ORIGINS ?? '').split(',').map((s) => s.trim()).filter(Boolean),
  frontendDir: resolve(ROOT, 'dashboard', 'out'),
  mapsDir: resolve(ROOT, 'maps'),
  site: existsSync(resolve(ROOT, 'config', 'site.json'))
    ? JSON.parse(readFileSync(resolve(ROOT, 'config', 'site.json'), 'utf8'))
    : null,
  auditFile: resolve(ROOT, 'logs', 'audit.jsonl'),
  mqtt: {
    url: `mqtts://${process.env.MQTT_HOST ?? 'localhost'}:${process.env.MQTT_PORT ?? '8883'}`,
    ca: fromRoot(required('MQTT_CA')),
    username: required('MQTT_BACKEND_USER'),
    password: required('MQTT_BACKEND_PASSWORD'),
    cert: fromRoot(required('MQTT_BACKEND_CERT')),
    key: fromRoot(required('MQTT_BACKEND_KEY')),
  },
  signing: {
    onaVerifyKey: fromRoot(required('ONA_VERIFY_KEY')),
    cpSigningKey: fromRoot(required('CP_SIGNING_KEY')),
    required: (process.env.REQUIRE_SIGNATURES ?? 'true').toLowerCase() !== 'false',
  },
  jwt: {
    secret: required('JWT_SECRET'),
    ttlSeconds: Number(process.env.JWT_TTL_S ?? 28800),
  },
  users: [
    { username: required('DASHBOARD_OPERATOR_USER'), hash: required('DASHBOARD_OPERATOR_HASH'), role: 'operator' as Role },
    { username: required('DASHBOARD_OBSERVER_USER'), hash: required('DASHBOARD_OBSERVER_HASH'), role: 'observer' as Role },
  ],
};
