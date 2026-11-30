import { Injectable, Logger } from '@nestjs/common';
import { createHash } from 'crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync } from 'fs';
import { dirname } from 'path';
import { Subject } from 'rxjs';
import { settings } from './config';

export type JournalLevel = 'info' | 'caution' | 'serious' | 'critical';

export interface JournalEntry {
  at: number; // secondes epoch
  kind: 'system' | 'user';
  level: JournalLevel;
  actor: string; // "système", "sécurité", "IA" ou nom d'utilisateur
  action: string; // code court : new_target, status_change, login, mission_sent...
  text: string; // phrase lisible par l'opérateur
  data?: Record<string, unknown>;
}

const GENESIS = '0'.repeat(64);
const sha256 = (s: string) => createHash('sha256').update(s, 'utf8').digest('hex');

/**
 * Journal unique : événements système (nouvelle cible, perte du lien...) et actions des
 * utilisateurs. Les actions utilisateurs et les rejets de sécurité sont aussi écrits dans
 * logs/audit.jsonl, chaînés : chaque ligne contient le SHA-256 de la ligne précédente
 * ("prev"). Modifier ou supprimer une ligne casse la chaîne (scripts/verify_audit.py).
 */
@Injectable()
export class JournalService {
  private readonly log = new Logger('Journal');
  private readonly entries: JournalEntry[] = [];
  private lastHash = GENESIS;
  readonly entries$ = new Subject<JournalEntry>();

  constructor() {
    try {
      if (existsSync(settings.auditFile)) {
        const lines = readFileSync(settings.auditFile, 'utf8').split('\n').filter(Boolean);
        if (lines.length) this.lastHash = sha256(lines[lines.length - 1]);
      }
    } catch (err) {
      this.log.error(`Lecture du journal d'audit impossible : ${(err as Error).message}`);
    }
  }

  record(entry: Omit<JournalEntry, 'at'>): void {
    const full: JournalEntry = { at: Date.now() / 1000, ...entry };
    this.entries.push(full);
    if (this.entries.length > 300) this.entries.shift();
    this.entries$.next(full);
    if (full.kind === 'user' || full.action === 'message_rejected') this.persist(full);
  }

  recent(n = 100): JournalEntry[] {
    return this.entries.slice(-n);
  }

  private persist(entry: JournalEntry): void {
    try {
      mkdirSync(dirname(settings.auditFile), { recursive: true });
      const line = JSON.stringify({ ...entry, prev: this.lastHash });
      appendFileSync(settings.auditFile, line + '\n', 'utf8'); // écriture synchrone : l'ordre de la chaîne est garanti
      this.lastHash = sha256(line);
    } catch (err) {
      this.log.error(`Écriture du journal d'audit impossible : ${(err as Error).message}`);
    }
  }
}
