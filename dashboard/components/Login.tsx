'use client';

import { FormEvent, useState } from 'react';
import { backendUrl } from '@/lib/format';
import type { SessionUser } from '@/lib/types';

interface Props {
  onLogin: (token: string, user: SessionUser, expiresIn: number) => void;
  notice: string | null;
}

export default function Login({ onLogin, notice }: Props) {
  const [username, setUsername] = useState('operateur');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`${backendUrl()}/api/auth/login`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ username, password }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(res.status === 429 ? body.message : 'Identifiant ou mot de passe incorrect.');
        return;
      }
      onLogin(body.token, body.user, body.expires_in);
    } catch {
      setError(
        `Serveur injoignable. Vérifiez qu'il tourne, puis ouvrez ${backendUrl()} une fois pour accepter son certificat.`,
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <form className="login-card" onSubmit={submit}>
        <p className="login-domain">TSYP14 · The Living Map</p>
        <h1>Poste de commandement</h1>
        <p className="muted">Accès réservé à l’équipe d’intervention.</p>
        {notice && <p className="login-notice" role="status">{notice}</p>}
        <label>
          Identifiant
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
        </label>
        <label>
          Mot de passe
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            required
            autoFocus
          />
        </label>
        {error && <p className="login-error" role="alert">{error}</p>}
        <button type="submit" className="btn-primary" disabled={busy}>
          {busy ? 'Connexion…' : 'Se connecter'}
        </button>
        <p className="muted small">Connexion chiffrée (TLS). Session limitée à cet onglet.</p>
      </form>
    </main>
  );
}
