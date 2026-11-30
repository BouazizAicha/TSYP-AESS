import { Injectable } from '@nestjs/common';
import { createPrivateKey, createPublicKey, KeyObject, randomBytes, sign as edSign, verify as edVerify } from 'crypto';
import { readFileSync } from 'fs';
import { settings } from './config';

/**
 * Signature Ed25519 des messages entre l'ONA et le poste de commandement.
 * Format identique à pycommon/signing.py :
 *   {"v":1,"kid":"ona","ts":"<epoch s>","nonce":"<hex>","data":"<JSON>","sig":"<base64>"}
 * Signature sur  v1|kid|ts|nonce|data . Anti-rejeu : fenêtre de 10 min + nonce unique.
 */
const MAX_AGE_S = 600;
const MAX_FUTURE_S = 60;

export class SignatureError extends Error {}

const message = (kid: string, ts: string, nonce: string, data: string) => Buffer.from(`v1|${kid}|${ts}|${nonce}|${data}`, 'utf8');

export function signEnvelope(key: KeyObject, kid: string, payload: unknown): string {
  const data = JSON.stringify(payload);
  const ts = (Date.now() / 1000).toFixed(3);
  const nonce = randomBytes(16).toString('hex');
  const sig = edSign(null, message(kid, ts, nonce, data), key).toString('base64');
  return JSON.stringify({ v: 1, kid, ts, nonce, data, sig });
}

export class Verifier {
  private readonly seen = new Map<string, number>();

  constructor(private readonly keys: Record<string, KeyObject>) {}

  verify(raw: Buffer | string, now = Date.now() / 1000): unknown {
    let env: Record<string, unknown>;
    try {
      env = JSON.parse(raw.toString());
    } catch {
      throw new SignatureError('message illisible');
    }
    const fields = ['kid', 'ts', 'nonce', 'data', 'sig'] as const;
    if (!env || typeof env !== 'object' || env.v !== 1 || fields.some((f) => typeof env[f] !== 'string')) {
      throw new SignatureError('message non signé');
    }
    const { kid, ts, nonce, data, sig } = env as Record<(typeof fields)[number], string>;
    const key = this.keys[kid];
    if (!key) throw new SignatureError(`émetteur inconnu « ${kid.slice(0, 16)} »`);
    if (!edVerify(null, message(kid, ts, nonce, data), key, Buffer.from(sig, 'base64'))) {
      throw new SignatureError('signature invalide');
    }
    const t = Number(ts);
    if (!Number.isFinite(t) || t < now - MAX_AGE_S) throw new SignatureError('message trop ancien');
    if (t > now + MAX_FUTURE_S) throw new SignatureError('horodatage dans le futur');
    for (const [n, exp] of this.seen) {
      if (exp >= now) break;
      this.seen.delete(n);
    }
    if (this.seen.has(nonce)) throw new SignatureError('message rejoué');
    this.seen.set(nonce, t + MAX_AGE_S + MAX_FUTURE_S);
    try {
      return JSON.parse(data);
    } catch {
      throw new SignatureError('contenu illisible');
    }
  }
}

@Injectable()
export class SigningService {
  private readonly ona = new Verifier({ ona: createPublicKey(readFileSync(settings.signing.onaVerifyKey)) });
  private readonly cpKey = createPrivateKey(readFileSync(settings.signing.cpSigningKey));
  readonly required = settings.signing.required;

  /** Ouvre un message de l'ONA ; lève SignatureError s'il n'est pas authentique. */
  openOna(payload: Buffer): unknown {
    try {
      return this.ona.verify(payload);
    } catch (err) {
      if (!this.required && err instanceof SignatureError && err.message === 'message non signé') {
        return JSON.parse(payload.toString('utf8'));
      }
      throw err;
    }
  }

  signMission(mission: unknown): string {
    return signEnvelope(this.cpKey, 'cp', mission);
  }
}
