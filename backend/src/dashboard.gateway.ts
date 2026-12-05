import { Logger, UseGuards } from '@nestjs/common';
import {
  ConnectedSocket,
  MessageBody,
  OnGatewayConnection,
  OnGatewayInit,
  SubscribeMessage,
  WebSocketGateway,
  WebSocketServer,
  WsException,
} from '@nestjs/websockets';
import { Server, Socket } from 'socket.io';
import { AuthService, Roles, SessionUser, WsRoleGuard } from './auth';
import { settings, shared } from './config';
import { JournalService } from './journal.service';
import { MqttService } from './mqtt.service';
import { AckSchema, MissionRequestSchema } from './schemas';
import { SigningService } from './signing';
import { RecorderService } from './recorder.service';
import { Plan, PlanItem, StateService } from './state.service';

/** Commandes vers l'ONA, format de la phase 1 (docs/ona-contract.md) : MQTT cmd/<action>. */
const CMD_PREFIX = 'cmd/';

function planId(): string {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, '0');
  return `P-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

@WebSocketGateway({
  cors: { origin: settings.corsOrigins.length ? settings.corsOrigins : false },
  maxHttpBufferSize: 64 * 1024,
})
export class DashboardGateway implements OnGatewayInit, OnGatewayConnection {
  private readonly log = new Logger('WebSocket');
  @WebSocketServer() server: Server;

  constructor(
    private readonly auth: AuthService,
    private readonly state: StateService,
    private readonly journal: JournalService,
    private readonly mqtt: MqttService,
    private readonly signing: SigningService,
    private readonly recorder: RecorderService,
  ) {}

  afterInit(): void {
    this.state.snapshot$.subscribe((snap) => this.server.to('authenticated').emit('snapshot', snap));
    this.journal.entries$.subscribe((e) => this.server.to('authenticated').emit('journal', e));
    // Carte LiDAR : envoyée seulement quand elle change (elle peut peser quelques dizaines de Ko)
    this.state.map$.subscribe((m) => this.server.to('authenticated').emit('map', m));
    this.state.site$.subscribe((a) =>
      this.server.to('authenticated').emit('site', { ...(settings.site ?? {}), anchor: { ...(settings.site?.anchor ?? {}), ...a }, plan: null }),
    );
    // Déconnexion : fermer immédiatement les WebSocket ouverts avec le jeton révoqué
    this.auth.revoked$.subscribe(async (jti) => {
      for (const socket of await this.server.in('authenticated').fetchSockets()) {
        if ((socket.data.user as SessionUser | undefined)?.jti === jti) socket.disconnect(true);
      }
    });
  }

  /** Toute connexion doit présenter un jeton JWT valide, sinon elle est fermée. */
  async handleConnection(client: Socket): Promise<void> {
    try {
      const user = await this.auth.verify(client.handshake.auth?.token);
      client.data.user = user;
      await client.join('authenticated');
      client.emit('hello', {
        user: { username: user.username, role: user.role },
        event_types: Object.fromEntries(Object.entries(shared.event_types).map(([k, v]) => [k, v.label])),
        site: this.siteNow(),
        journal: this.journal.recent(100),
      });
      client.emit('snapshot', this.state.snapshot());
      const map = this.state.currentMap();
      if (map) client.emit('map', map);
    } catch {
      client.emit('auth_error', 'Session invalide ou expirée');
      client.disconnect(true);
    }
  }

  /** Site affiché : ancre GPS donnée par l'ONA si elle l'a envoyée ; pas de plan dessiné si la carte vient du LiDAR. */
  private siteNow() {
    const a = this.state.currentAnchor();
    const base = settings.site ?? {};
    return { ...base, anchor: { ...(base.anchor ?? {}), lat: a.lat, lon: a.lon } };
  }

  /** Enveloppe de commande de la phase 1, signée par le poste de commandement. */
  private async sendCommand(action: string, payload: Record<string, unknown>, id: string): Promise<void> {
    const envelope = { kind: 'cmd', id, ts: new Date().toISOString(), source: 'dashboard', payload: { action, ...payload } };
    try {
      // L'ONA rejette toute commande non signée par le poste de commandement
      await this.mqtt.publish(`${CMD_PREFIX}${action}`, this.signing.signMission(envelope));
    } catch (err) {
      this.log.error(`Envoi de la commande ${action} impossible : ${(err as Error).message}`);
      throw new WsException("Envoi impossible : le broker MQTT n'est pas joignable");
    }
  }

  @UseGuards(WsRoleGuard)
  @Roles('operator')
  @SubscribeMessage('mission:send')
  async sendMission(@ConnectedSocket() client: Socket, @MessageBody() body: unknown) {
    const parsed = MissionRequestSchema.safeParse(body);
    if (!parsed.success) throw new WsException('Mission invalide');
    const items = parsed.data.target_ids.map((id) => this.state.planItem(id));
    const unknown = parsed.data.target_ids.filter((_, i) => !items[i]);
    if (unknown.length) throw new WsException(`Cibles inconnues : ${unknown.join(', ')}`);

    const user = client.data.user as SessionUser;
    const proposal = this.state.aiProposal();
    const plan: Plan = {
      plan_id: planId(),
      created_at: Date.now() / 1000,
      created_by: user.username,
      target_ids: parsed.data.target_ids,
      items: items as PlanItem[],
      follows_ai_proposal: JSON.stringify(proposal) === JSON.stringify(parsed.data.target_ids),
      note: parsed.data.note,
      status: 'sent',
    };
    await this.sendCommand('assign-plan', {
      planId: plan.plan_id,
      createdBy: plan.created_by,
      items: plan.items.map((it) => ({ id: it.id, beaconId: it.beaconId, pos: it.pos })),
      objective: `Plan ${plan.plan_id} : ${plan.target_ids.join(' -> ')}`,
    }, plan.plan_id);
    this.state.addPlan(plan);
    this.journal.record({
      kind: 'user', level: 'info', actor: user.username, action: 'mission_sent',
      text: `Plan ${plan.plan_id} envoyé à l'Executor : ${plan.target_ids.join(' → ')}${
        plan.follows_ai_proposal ? " (proposition de l'IA)" : " (ordre modifié par l'opérateur)"
      }`,
      data: { plan },
    });
    return { ok: true, plan };
  }

  @UseGuards(WsRoleGuard)
  @Roles('operator')
  @SubscribeMessage('mission:cancel')
  async cancelMission(@ConnectedSocket() client: Socket) {
    const user = client.data.user as SessionUser;
    const plan = this.state.cancelLatestPlan();
    await this.sendCommand('cancel-mission', { planId: plan?.plan_id ?? null }, `C-${Date.now()}`);
    this.journal.record({
      kind: 'user', level: 'caution', actor: user.username, action: 'mission_cancelled',
      text: `Mission de l'Executor annulée par ${user.username}${plan ? ` (plan ${plan.plan_id})` : ''}`,
    });
    return { ok: true };
  }

  @UseGuards(WsRoleGuard)
  @Roles('operator')
  @SubscribeMessage('target:ack')
  acknowledge(@ConnectedSocket() client: Socket, @MessageBody() body: unknown) {
    const parsed = AckSchema.safeParse(body);
    if (!parsed.success) throw new WsException('Requête invalide');
    const user = client.data.user as SessionUser;
    if (!this.state.acknowledge(parsed.data.target_id, user.username)) throw new WsException('Cible inconnue');
    this.journal.record({
      kind: 'user', level: 'info', actor: user.username, action: 'target_ack',
      text: `${parsed.data.target_id} prise en compte par ${user.username}`,
      data: { target_id: parsed.data.target_id },
    });
    return { ok: true };
  }

  /**
   * Bouton « Réinitialiser » : la carte repart de zéro, au poste ET côté ONA (cmd/reset-map signée :
   * le bridge vide ses cibles et balises, les simulateurs recommencent leur scénario).
   * L'enregistrement en cours est clos et reste téléchargeable.
   */
  @UseGuards(WsRoleGuard)
  @Roles('operator')
  @SubscribeMessage('map:reset')
  async resetMap(@ConnectedSocket() client: Socket) {
    const user = client.data.user as SessionUser;
    let onaReached = true;
    try {
      await this.sendCommand('reset-map', {}, `R-${Date.now()}`);
    } catch {
      onaReached = false; // le poste se vide quand même ; l'ONA renverra ses données à la reconnexion
    }
    const archived = this.recorder.rotate();
    this.state.reset();
    this.server.to('authenticated').emit('reset', { by: user.username });
    this.journal.record({
      kind: 'user', level: 'caution', actor: user.username, action: 'map_reset',
      text: `Carte réinitialisée par ${user.username}${archived ? ` (données précédentes enregistrées : ${archived})` : ''}${
        onaReached ? '' : " : ONA injoignable, seule la carte du poste a été vidée"
      }`,
      data: { archived, ona_reached: onaReached },
    });
    return { ok: true, archived, ona_reached: onaReached };
  }
}
