'use client';

import { RuxStatus } from '@/lib/astro';
import { useCallback, useEffect, useState } from 'react';
import { backendUrl, fmtTime } from '@/lib/format';
import type { JournalEntry, Level } from '@/lib/types';

const LEVEL: Record<JournalEntry['level'], Level> = {
  info: 'standby',
  caution: 'caution',
  serious: 'serious',
  critical: 'critical',
};

interface Recording {
  name: string;
  size: number;
  modified: number;
  current: boolean;
}

function fmtSize(b: number): string {
  if (b < 1024) return `${b} o`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(0)} Ko`;
  return `${(b / 1024 / 1024).toFixed(1)} Mo`;
}

/** « mission-20261205-203512.jsonl » -> « 05/12 à 20:35 » */
function fmtName(name: string): string {
  const m = name.match(/mission-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/);
  return m ? `Mission du ${m[3]}/${m[2]} à ${m[4]}:${m[5]}` : name;
}

/** Enregistrements des missions : chaque message reçu est sauvegardé dans logs/missions/ sur le PC. */
function Recordings({ token }: { token: string }) {
  const [files, setFiles] = useState<Recording[]>([]);
  const [count, setCount] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await fetch(`${backendUrl()}/api/recordings`, { headers: { authorization: `Bearer ${token}` } });
      if (!res.ok) throw new Error(`erreur ${res.status}`);
      const data = await res.json();
      setFiles(data.files ?? []);
      setCount(data.messages ?? 0);
      setError(null);
    } catch (e) {
      setError(`Liste indisponible (${(e as Error).message})`);
    }
  }, [token]);

  useEffect(() => {
    void load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, [load]);

  async function download(name: string) {
    try {
      const res = await fetch(`${backendUrl()}/api/recordings/${encodeURIComponent(name)}`, {
        headers: { authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error(`erreur ${res.status}`);
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a');
      a.href = url;
      a.download = name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(`Téléchargement impossible (${(e as Error).message})`);
    }
  }

  return (
    <div className="recordings">
      <p className="why-h">Données enregistrées</p>
      <p className="muted small">
        Chaque message reçu de l’ONA est sauvegardé sur ce PC (dossier <code>logs\missions</code>). Un nouveau fichier
        commence à chaque réinitialisation.
      </p>
      {error && <p className="note caution">{error}</p>}
      {files.length === 0 && !error && <p className="muted small">Aucun enregistrement pour l’instant.</p>}
      <ul className="rec-list">
        {files.map((f) => (
          <li key={f.name}>
            <span>
              <strong>{fmtName(f.name)}</strong>
              <span className="sub">
                {' '}
                {fmtSize(f.size)}
                {f.current ? ` · en cours (${count} messages)` : ''}
              </span>
            </span>
            <button className="btn-secondary" onClick={() => download(f.name)}>
              Télécharger
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function Journal({ entries, token }: { entries: JournalEntry[]; token: string }) {
  return (
    <section className="panel" aria-labelledby="journal-title">
      <Recordings token={token} />
      <header className="panel-head" style={{ marginTop: 14 }}>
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
