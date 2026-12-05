import { Injectable, Logger } from '@nestjs/common';
import { appendFileSync, existsSync, mkdirSync, readdirSync, statSync } from 'fs';
import { join, resolve } from 'path';
import { ROOT } from './config';

/** Dossier des enregistrements : logs/missions/ (monté depuis le PC, hors Git). */
export const RECORDINGS_DIR = resolve(ROOT, 'logs', 'missions');
const NAME_RE = /^mission-\d{8}-\d{6}\.jsonl$/;
/** Topics très fréquents : au plus un message par seconde et par topic dans l'enregistrement. */
const THROTTLED = ['robots/', 'ona/heartbeat', 'cp/ai/', 'ona/trails'];
/** La carte LiDAR complète : une copie toutes les 10 s suffit pour rejouer la mission. */
const SLOW: Record<string, number> = { 'ona/map': 10 };

function stamp(d = new Date()): string {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

/**
 * Boîte noire du poste de commandement : chaque message vérifié reçu de l'ONA (et de l'IA) est
 * écrit dans logs/missions/mission-<date>.jsonl, une ligne JSON par message :
 *   {"t": <réception, epoch s>, "topic": "...", "data": {...}}
 * Un nouveau fichier commence à chaque réinitialisation de la carte : on garde l'historique.
 */
@Injectable()
export class RecorderService {
  private readonly log = new Logger('Enregistrement');
  private file: string | null = null;
  private readonly lastAt = new Map<string, number>();
  private count = 0;

  get current(): string | null {
    return this.file ? this.file.split(/[\\/]/).pop() ?? null : null;
  }

  get messages(): number {
    return this.count;
  }

  record(topic: string, data: unknown): void {
    const t = Date.now() / 1000;
    const period = SLOW[topic] ?? (THROTTLED.some((p) => topic.startsWith(p)) ? 1 : 0);
    if (period) {
      if (t - (this.lastAt.get(topic) ?? 0) < period) return;
      this.lastAt.set(topic, t);
    }
    try {
      if (!this.file) {
        mkdirSync(RECORDINGS_DIR, { recursive: true });
        this.file = join(RECORDINGS_DIR, `mission-${stamp()}.jsonl`);
        this.log.log(`Enregistrement de la mission dans ${this.file}`);
      }
      appendFileSync(this.file, JSON.stringify({ t: Math.round(t * 1000) / 1000, topic, data }) + '\n', 'utf8');
      this.count += 1;
    } catch (err) {
      this.log.error(`Écriture impossible : ${(err as Error).message}`);
    }
  }

  /** Termine l'enregistrement en cours ; le prochain message ouvre un nouveau fichier. */
  rotate(): string | null {
    const done = this.current;
    this.file = null;
    this.count = 0;
    this.lastAt.clear();
    return done;
  }

  list(): { name: string; size: number; modified: number; current: boolean }[] {
    if (!existsSync(RECORDINGS_DIR)) return [];
    return readdirSync(RECORDINGS_DIR)
      .filter((n) => NAME_RE.test(n))
      .map((name) => {
        const st = statSync(join(RECORDINGS_DIR, name));
        return { name, size: st.size, modified: st.mtimeMs / 1000, current: name === this.current };
      })
      .sort((a, b) => b.modified - a.modified)
      .slice(0, 50);
  }

  /** Chemin d'un enregistrement, seulement pour un nom valide (aucun accès hors du dossier). */
  pathOf(name: string): string | null {
    if (!NAME_RE.test(name)) return null;
    const p = join(RECORDINGS_DIR, name);
    return existsSync(p) ? p : null;
  }
}
