import { Controller, Get, Headers, Module, NotFoundException, Param, Res, UnauthorizedException } from '@nestjs/common';
import type { Response } from 'express';
import { JwtModule } from '@nestjs/jwt';
import { AuthController, AuthService, WsRoleGuard } from './auth';
import { settings } from './config';
import { DashboardGateway } from './dashboard.gateway';
import { JournalService } from './journal.service';
import { MqttService } from './mqtt.service';
import { RecorderService } from './recorder.service';
import { SigningService } from './signing';
import { StateService } from './state.service';

@Controller('health')
class HealthController {
  constructor(
    private readonly mqtt: MqttService,
    private readonly state: StateService,
  ) {}

  /** État minimal pour le lanceur (aucune donnée de mission exposée). */
  @Get()
  health() {
    const snap = this.state.snapshot();
    return {
      status: 'ok',
      broker_connected: this.mqtt.connected,
      link: snap.link.status,
      ai_ok: !!snap.ai && snap.ai.age_s < 5,
    };
  }
}

/** Compteurs d'intégrité (messages vérifiés / rejetés), réservés aux utilisateurs connectés. */
@Controller('integrity')
class IntegrityController {
  constructor(
    private readonly auth: AuthService,
    private readonly state: StateService,
  ) {}

  @Get()
  async integrity(@Headers('authorization') authorization?: string) {
    try {
      await this.auth.verify(authorization?.startsWith('Bearer ') ? authorization.slice(7) : undefined);
    } catch {
      throw new UnauthorizedException('Connexion requise');
    }
    return this.state.snapshot().integrity;
  }
}

/** Enregistrements des missions (logs/missions/*.jsonl), téléchargeables par les utilisateurs connectés. */
@Controller('recordings')
class RecordingsController {
  constructor(
    private readonly auth: AuthService,
    private readonly recorder: RecorderService,
  ) {}

  private async check(authorization?: string): Promise<void> {
    try {
      await this.auth.verify(authorization?.startsWith('Bearer ') ? authorization.slice(7) : undefined);
    } catch {
      throw new UnauthorizedException('Connexion requise');
    }
  }

  @Get()
  async list(@Headers('authorization') authorization?: string) {
    await this.check(authorization);
    return { current: this.recorder.current, messages: this.recorder.messages, files: this.recorder.list() };
  }

  @Get(':name')
  async download(@Param('name') name: string, @Res() res: Response, @Headers('authorization') authorization?: string) {
    await this.check(authorization);
    const path = this.recorder.pathOf(name);
    if (!path) throw new NotFoundException('Enregistrement introuvable');
    res.download(path, name);
  }
}

@Module({
  imports: [
    JwtModule.register({
      secret: settings.jwt.secret,
      signOptions: { expiresIn: settings.jwt.ttlSeconds, algorithm: 'HS256' },
      verifyOptions: { algorithms: ['HS256'] },
    }),
  ],
  controllers: [AuthController, HealthController, IntegrityController, RecordingsController],
  providers: [MqttService, JournalService, SigningService, RecorderService, StateService, AuthService, WsRoleGuard, DashboardGateway],
})
export class AppModule {}
