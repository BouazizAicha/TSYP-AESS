import { z } from 'zod';

/**
 * Contrat MQTT de l'ONA (docs/ona-contract.md), publié par ros2/ros_mqtt_bridge.py.
 * Positions en mètres dans le repère local (x = est, y = nord, origine = point d'ancrage),
 * horodatages ISO-8601 UTC de la SOURCE. Tout message hors contrat est rejeté et compté ;
 * les champs inconnus sont retirés.
 */
const id = z.string().min(1).max(96).regex(/^[\w.:-]+$/, 'identifiant invalide');
const iso = z
  .string()
  .max(40)
  .refine((s) => !Number.isNaN(Date.parse(s)), 'date ISO invalide');
const pos = z.object({
  x: z.number().finite().min(-100_000).max(100_000),
  y: z.number().finite().min(-100_000).max(100_000),
});
const eventType = z.string().min(1).max(32).regex(/^[a-z_]+$/);
const severity = z.enum(['info', 'warn', 'critical']);

export const TargetSchema = z.object({
  id,
  pos,
  theta: z.number().finite().optional(),
  ts: iso,
  confidence: z.number().min(0).max(1).optional(),
  source: z.string().max(32).optional(),
  status: z.enum(['tracked', 'lost']).optional(),
  uncertainty: z
    .object({
      sigmaX: z.number().min(0).max(1000).optional(),
      sigmaY: z.number().min(0).max(1000).optional(),
      angleDeg: z.number().min(-360).max(360).optional(),
    })
    .optional(),
  eventType: eventType.optional(),
  severity: severity.optional(),
  /** Vieillissement calculé par l'ONA (Staleness Engine de living_map) : prioritaire sur le calcul du poste. */
  staleness: z
    .object({
      pod: z.number().min(0).max(1),
      sigma: z.number().min(0).max(1000),
      status: z.enum(['ACTIVE', 'RESCOUT']),
      ageS: z.number().min(0).max(1e9),
      timeScale: z.number().min(0).max(1e4).optional(),
    })
    .optional(),
});
export type Target = z.infer<typeof TargetSchema>;

export const BeaconSchema = z.object({
  id,
  pos,
  info: z.string().max(280).optional(),
  source: z.string().max(32).optional(),
  ts: iso,
  status: z.enum(['active', 'expired']).optional(),
  eventType: eventType.optional(),
  severity: severity.optional(),
});
export type Beacon = z.infer<typeof BeaconSchema>;

export const RobotSchema = z.object({
  id,
  pos,
  theta: z.number().finite().optional(),
  batteryPct: z.number().min(0).max(100).nullable().optional(),
  state: z.string().max(64).optional(),
  source: z.string().max(32).optional(),
  ts: iso,
});
export type Robot = z.infer<typeof RobotSchema>;

export const EventSchema = z.object({
  id,
  type: z.enum(['hazard', 'victim', 'obstacle', 'system']),
  pos: pos.optional(),
  severity: severity.optional(),
  source: z.string().max(32).optional(),
  ts: iso,
  note: z.string().max(280).optional(),
});
export type OnaEvent = z.infer<typeof EventSchema>;

export const MissionSchema = z.object({
  id,
  targetRobot: z.string().max(32).optional(),
  objective: z.string().max(280).optional(),
  target: z
    .object({ beaconId: z.string().max(96).nullable().optional(), pos: pos.nullable().optional() })
    .optional(),
  status: z.enum(['pending', 'active', 'done', 'cancelled', 'failed']),
  updatedAt: iso.optional(),
  ts: iso,
});
export type MissionUpdate = z.infer<typeof MissionSchema>;

export const HeartbeatSchema = z.object({
  timestamp: z.number().finite().positive(),
  seq: z.number().int().nonnegative().optional(),
});

/** Carte LiDAR construite par l'ONA (grille d'occupation : 0 inconnu, 1 libre, 2 mur ; zlib + base64). */
export const OnaMapSchema = z.object({
  res: z.number().min(0.01).max(1),
  x0: z.number().finite().min(-100_000).max(100_000),
  y0: z.number().finite().min(-100_000).max(100_000),
  w: z.number().int().positive().max(4000),
  h: z.number().int().positive().max(4000),
  encoding: z.literal('u8-zlib-base64'),
  data: z.string().max(200_000).regex(/^[A-Za-z0-9+/=]*$/),
  scans: z.number().int().nonnegative().optional(),
  ts: iso,
});
export type OnaMap = z.infer<typeof OnaMapSchema>;

/** Traces des Writers : positions des balises RFID déposées, dans l'ordre. */
export const OnaTrailsSchema = z.object({
  trails: z.record(z.string().max(32).regex(/^[\w.:-]+$/), z.array(z.tuple([z.number().finite(), z.number().finite()])).max(500)),
  ts: iso,
});

/** Briefing que l'ONA a remis à l'Executor (cibles dans l'ordre où il les traitera) : affiché, jamais modifié. */
export const OnaBriefingSchema = z.object({
  missionId: id,
  targets: z.array(id).max(50),
  status: z.enum(['pending', 'active', 'done']),
  ts: iso,
});
export type OnaBriefing = z.infer<typeof OnaBriefingSchema>;

/** Point GPS de l'origine du repère local, donné par l'ONA (mission.yaml : origin_lat / origin_lon). */
export const OnaSiteSchema = z.object({
  origin: z.tuple([z.number().min(-90).max(90), z.number().min(-180).max(180)]),
  ts: iso,
});

const label = z.string().max(240);
export const AiSchema = z.object({
  model: z.string().max(64),
  generated_at: z.number().finite().positive(),
  targets: z
    .array(
      z.object({
        target_id: id,
        kind: z.enum(['target', 'beacon']).optional(),
        event_type: z.string().max(32),
        status: z.enum(['LIVE', 'STALE', 'LOST']),
        score: z.number().min(0).max(1000),
        level: z.enum(['critical', 'serious', 'caution', 'normal', 'off']),
        rank: z.number().int().positive(),
        contributions: z.array(z.object({ factor: z.string().max(32), label, points: z.number() })).max(20),
        flags: z.array(label).max(20),
        limits: z.array(label).max(20),
      }),
    )
    .max(500),
  mission_proposal: z.object({ target_ids: z.array(id).max(50), rationale: z.string().max(600) }),
  global_factors: z
    .array(z.object({ factor: z.string().max(32), label, range: z.string().max(32) }))
    .max(20)
    .optional(),
});
export type AiResult = z.infer<typeof AiSchema>;

export const LoginSchema = z.object({
  username: z.string().min(1).max(64),
  password: z.string().min(1).max(256),
});

export const MissionRequestSchema = z.object({
  target_ids: z.array(id).min(1).max(10),
  note: z.string().max(200).optional(),
});

export const AckSchema = z.object({ target_id: id });
