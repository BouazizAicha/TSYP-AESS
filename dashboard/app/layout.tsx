import type { Metadata } from 'next';
import '@astrouxds/astro-web-components/dist/astro-web-components/astro-web-components.css';
import 'leaflet/dist/leaflet.css';
import './globals.css';

export const metadata: Metadata = {
  title: 'Living Map · Poste de commandement',
  description: 'TSYP14 · The Living Map · dashboard du poste de commandement',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="fr">
      <body>{children}</body>
    </html>
  );
}
