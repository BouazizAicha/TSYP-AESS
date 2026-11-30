'use client';

import dynamic from 'next/dynamic';

// Le dashboard (carte, composants Astro, WebSocket) ne tourne que dans le navigateur
const App = dynamic(() => import('@/components/App'), { ssr: false });

export default function Page() {
  return <App />;
}
