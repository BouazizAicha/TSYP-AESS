import {
  Body,
  CanActivate,
  Controller,
  ExecutionContext,
  Headers,
  HttpCode,
  HttpException,
  HttpStatus,
  Injectable,
  Ip,
  Post,
  SetMetadata,
  UnauthorizedException,
} from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import { JwtService } from '@nestjs/jwt';
import { WsException } from '@nestjs/websockets';
import { randomBytes, randomUUID, scryptSync, timingSafeEqual } from 'crypto';
import { Subject } from 'rxjs';
import { Role, settings } from './config';
import { JournalService } from './journal.service';
import { LoginSchema } from './schemas';

export interface SessionUser {
  username: string;
  role: Role;
  exp: number;
  jti: string;
}

const DUMMY_HASH = `scrypt:${randomBytes(16).toString('base64')}:${randomBytes(64).toString('base64')}`;

function verifyPassword(password: string, stored: string): boolean {
  const [scheme, saltB64, hashB64] = stored.split(/[:$]/); // scrypt:sel:hash (ou l'ancien format scrypt$sel$hash)
  if (scheme !== 'scrypt' || !saltB64 || !hashB64) return false;
  const expected = Buffer.from(hashB64, 'base64');
  const actual = scryptSync(password, Buffer.from(saltB64, 'base64'), expected.length, { N: 16384, r: 8, p: 1 });
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}

@Injectable()
export class AuthService {
  private readonly failures = new Map<string, { count: number; until: number }>();
  /** Jetons révoqués à la déconnexion (jti -> expiration), gardés jusqu'à leur expiration. */
  private readonly revoked = new Map<string, number>();
  readonly revoked$ = new Subject<string>();

  constructor(private readonly jwt: JwtService) {}

  /** 5 échecs par adresse IP -> blocage 5 minutes. */
  assertNotBlocked(ip: string): void {
    const f = this.failures.get(ip);
    if (f && f.count >= 5 && Date.now() < f.until) {
      throw new HttpException('Trop de tentatives, réessayez dans quelques minutes', HttpStatus.TOO_MANY_REQUESTS);
    }
  }

  check(username: string, password: string, ip: string): { username: string; role: Role } | null {
    const user = settings.users.find((u) => u.username === username);
    // On calcule toujours un hash, même si l'utilisateur n'existe pas (pas de fuite par le temps de réponse)
    const ok = verifyPassword(password, user?.hash ?? DUMMY_HASH) && !!user;
    if (!ok) {
      const f = this.failures.get(ip) ?? { count: 0, until: 0 };
      f.count += 1;
      f.until = Date.now() + 5 * 60_000;
      this.failures.set(ip, f);
      return null;
    }
    this.failures.delete(ip);
    return { username: user!.username, role: user!.role };
  }

  sign(user: { username: string; role: Role }): string {
    return this.jwt.sign({ sub: user.username, role: user.role }, { jwtid: randomUUID() });
  }

  async verify(token: unknown): Promise<SessionUser> {
    if (typeof token !== 'string' || !token) throw new Error('jeton absent');
    const p = await this.jwt.verifyAsync<{ sub: string; role: Role; exp: number; jti: string }>(token);
    if (!p.jti || this.isRevoked(p.jti)) throw new Error('jeton révoqué');
    return { username: p.sub, role: p.role, exp: p.exp, jti: p.jti };
  }

  isRevoked(jti: string): boolean {
    const now = Date.now() / 1000;
    for (const [id, exp] of this.revoked) if (exp < now) this.revoked.delete(id);
    return this.revoked.has(jti);
  }

  revoke(user: SessionUser): void {
    this.revoked.set(user.jti, user.exp);
    this.revoked$.next(user.jti);
  }
}

@Controller('auth')
export class AuthController {
  constructor(
    private readonly auth: AuthService,
    private readonly journal: JournalService,
  ) {}

  @Post('login')
  @HttpCode(200)
  login(@Body() body: unknown, @Ip() ip: string) {
    this.auth.assertNotBlocked(ip);
    const parsed = LoginSchema.safeParse(body);
    if (!parsed.success) throw new UnauthorizedException('Identifiants invalides');
    const user = this.auth.check(parsed.data.username, parsed.data.password, ip);
    if (!user) {
      this.journal.record({
        kind: 'user', level: 'caution', actor: parsed.data.username.slice(0, 64), action: 'login_failed',
        text: `Échec de connexion pour « ${parsed.data.username.slice(0, 64)} »`, data: { ip },
      });
      throw new UnauthorizedException('Identifiants invalides');
    }
    this.journal.record({
      kind: 'user', level: 'info', actor: user.username, action: 'login',
      text: `${user.username} connecté (${user.role === 'operator' ? 'opérateur' : 'observateur'})`, data: { ip },
    });
    return { token: this.auth.sign(user), user, expires_in: settings.jwt.ttlSeconds };
  }

  /** Déconnexion : le jeton est révoqué côté serveur et les WebSocket ouverts avec lui sont fermés. */
  @Post('logout')
  @HttpCode(204)
  async logout(@Headers('authorization') authorization?: string) {
    const token = authorization?.startsWith('Bearer ') ? authorization.slice(7) : undefined;
    try {
      const user = await this.auth.verify(token);
      this.auth.revoke(user);
      this.journal.record({
        kind: 'user', level: 'info', actor: user.username, action: 'logout', text: `${user.username} déconnecté`,
      });
    } catch {
      /* jeton déjà invalide : rien à faire */
    }
  }
}

export const ROLES_KEY = 'roles';
export const Roles = (...roles: Role[]) => SetMetadata(ROLES_KEY, roles);

const ACTIONS_PER_WINDOW = 10;
const WINDOW_MS = 10_000;

/**
 * Guard des messages WebSocket : session valide (non expirée, non révoquée), rôle autorisé,
 * et au plus 10 actions par 10 secondes. Chaque refus est journalisé.
 */
@Injectable()
export class WsRoleGuard implements CanActivate {
  constructor(
    private readonly reflector: Reflector,
    private readonly auth: AuthService,
    private readonly journal: JournalService,
  ) {}

  canActivate(ctx: ExecutionContext): boolean {
    const client = ctx.switchToWs().getClient();
    const user: SessionUser | undefined = client.data?.user;
    const action: string = (ctx.switchToWs() as { getPattern?: () => string }).getPattern?.() ?? ctx.getHandler().name;
    if (!user) throw new WsException('Non authentifié');
    if (user.exp * 1000 < Date.now() || this.auth.isRevoked(user.jti)) {
      client.emit('auth_error', 'Session expirée, reconnectez-vous');
      client.disconnect(true);
      throw new WsException('Session expirée');
    }
    const now = Date.now();
    const recent: number[] = (client.data.actions ?? []).filter((t: number) => now - t < WINDOW_MS);
    if (recent.length >= ACTIONS_PER_WINDOW) {
      this.journal.record({
        kind: 'user', level: 'caution', actor: user.username, action: 'rate_limited',
        text: `Trop d'actions de ${user.username} : action « ${action} » bloquée`,
      });
      throw new WsException('Trop d’actions en peu de temps, réessayez dans quelques secondes');
    }
    client.data.actions = [...recent, now];
    const roles = this.reflector.get<Role[]>(ROLES_KEY, ctx.getHandler());
    if (roles?.length && !roles.includes(user.role)) {
      this.journal.record({
        kind: 'user', level: 'caution', actor: user.username, action: 'action_denied',
        text: `Action « ${action} » refusée à ${user.username} (${user.role === 'observer' ? 'observateur' : user.role})`,
      });
      throw new WsException("Action réservée à l'opérateur");
    }
    return true;
  }
}
