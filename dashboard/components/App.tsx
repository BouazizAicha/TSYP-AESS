'use client';

import { useCallback, useEffect, useState } from 'react';
import type { SessionUser } from '@/lib/types';
import Dashboard from './Dashboard';
import Login from './Login';

interface Session {
  token: string;
  user: SessionUser;
  expiresAt: number;
}

const KEY = 'living-map-session';

function readSession(): Session | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    const s = JSON.parse(raw) as Session;
    return s.expiresAt > Date.now() ? s : null;
  } catch {
    return null;
  }
}

/** La session vit dans l'onglet seulement (sessionStorage) : fermer l'onglet déconnecte. */
export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    setSession(readSession());
    setReady(true);
  }, []);

  const onLogin = useCallback((token: string, user: SessionUser, expiresIn: number) => {
    const s = { token, user, expiresAt: Date.now() + expiresIn * 1000 };
    try {
      sessionStorage.setItem(KEY, JSON.stringify(s));
    } catch {
      /* stockage indisponible : la session reste en mémoire */
    }
    setNotice(null);
    setSession(s);
  }, []);

  const onLogout = useCallback((reason?: string) => {
    try {
      sessionStorage.removeItem(KEY);
    } catch {
      /* rien */
    }
    setNotice(reason ?? null);
    setSession(null);
  }, []);

  if (!ready) return null;
  if (!session) return <Login onLogin={onLogin} notice={notice} />;
  return <Dashboard token={session.token} user={session.user} onLogout={onLogout} />;
}
