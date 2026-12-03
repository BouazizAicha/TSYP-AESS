import 'reflect-metadata';
import { Logger } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import { NestExpressApplication } from '@nestjs/platform-express';
import { existsSync, readFileSync } from 'fs';
import helmet from 'helmet';
import { AppModule } from './app.module';
import { settings } from './config';

async function bootstrap() {
  const log = new Logger('Bootstrap');
  const httpsOptions = settings.tls
    ? { cert: readFileSync(settings.tls.cert), key: readFileSync(settings.tls.key) }
    : undefined;
  const app = await NestFactory.create<NestExpressApplication>(AppModule, { httpsOptions });

  app.use(
    helmet({
      contentSecurityPolicy: {
        useDefaults: true,
        directives: {
          // Next.js (export statique) injecte des scripts en ligne
          'script-src': ["'self'", "'unsafe-inline'"],
          'style-src': ["'self'", "'unsafe-inline'"],
          'img-src': ["'self'", 'data:', 'https://tile.openstreetmap.org', 'https://*.tile.openstreetmap.org'],
          'connect-src': ["'self'", 'ws:', 'wss:'],
          'font-src': ["'self'", 'data:'],
          'upgrade-insecure-requests': null,
        },
      },
      hsts: false,
      // OpenStreetMap refuse les tuiles demandées sans en-tête Referer (helmet met « no-referrer » par défaut)
      referrerPolicy: { policy: 'strict-origin-when-cross-origin' },
    }),
  );
  app.enableCors({ origin: settings.corsOrigins.length ? settings.corsOrigins : false });
  app.setGlobalPrefix('api');
  if (existsSync(settings.mapsDir)) {
    // Tuiles hors ligne (scripts/fetch_tiles.py) et plan du bâtiment
    app.useStaticAssets(settings.mapsDir, { prefix: '/maps' });
  }
  if (existsSync(settings.frontendDir)) {
    app.useStaticAssets(settings.frontendDir, { extensions: ['html'] });
  } else {
    log.warn("Dashboard non construit (dashboard/out absent) : lancez  npm run build  dans dashboard/");
  }
  await app.listen(settings.port, '0.0.0.0');
  const scheme = settings.tls ? 'https' : 'http';
  log.log(`Poste de commandement prêt : ${scheme}://localhost:${settings.port}`);
  if (!settings.tls) log.warn('TLS désactivé : WebSocket non chiffré (USE_TLS=false ou certificats absents)');
}

void bootstrap();
