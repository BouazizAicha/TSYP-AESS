'use client';

import { RuxStatus } from '@/lib/astro';
import { fmtTime } from '@/lib/format';
import type { JournalEntry, Level } from '@/lib/types';

const LEVEL: Record<JournalEntry['level'], Level> = {
  info: 'standby',
  caution: 'caution',
  serious: 'serious',
  critical: 'critical',
};

export default function Journal({ entries }: { entries: JournalEntry[] }) {
  return (
    <section className="panel" aria-labelledby="journal-title">
      <header className="panel-head">
        <h2 id="journal-title">Journal</h2>
        <span className="muted small">actions tracées dans logs/audit.jsonl</span>
      </header>
      <ol className="journal" aria-live="polite">
        {entries.slice(0, 60).map((e, i) => (
          <li key={`${e.at}-${i}`} className={e.kind === 'user' ? 'user' : ''}>
            <time>{fmtTime(e.at)}</time>
            <RuxStatus status={LEVEL[e.level]} />
            <span>
              {e.kind === 'user' || e.actor === 'IA' ? <strong>{e.actor} · </strong> : null}
              {e.text}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}
