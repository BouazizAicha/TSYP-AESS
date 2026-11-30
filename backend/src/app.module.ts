import { Controller, Get, Headers, Module, UnauthorizedException } from '@nestjs/common';
import { JwtModule } from '@nestjs/jwt';
import { AuthController, AuthService, WsRoleGuard } from './auth';
import { settings } from './config';
import { DashboardGateway } from './dashboard.gateway';
import { JournalService } from './journal.service';
import { MqttService } from './mqtt.service';
import { SigningService } from './signing';
import { StateService } from './state.service';

@Controller('health')
class HealthController {
  constructor(private readonly mqtt: MqttService) {}

  @Get()
  health() {
    return { status: 'ok', broker_connected: this.mqtt.connected };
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

@Module({
  imports: [
    JwtModule.register({
      secret: settings.jwt.secret,
      signOptions: { expiresIn: settings.jwt.ttlSeconds, algorithm: 'HS256' },
      verifyOptions: { algorithms: ['HS256'] },
    }),
  ],
  controllers: [AuthController, HealthController, IntegrityController],
  providers: [MqttService, JournalService, SigningService, StateService, AuthService, WsRoleGuard, DashboardGateway],
})
export class AppModule {}
