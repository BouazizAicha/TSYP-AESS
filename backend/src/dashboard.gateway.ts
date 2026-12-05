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
import { AckSchema } from './schemas';
import { SigningService } from './signing';
import { RecorderService } from './recorder.service';
import { StateService } from './state.service';

/** Commandes vers l'ONA, format de la phase 1 (docs/ona-contract.md) : MQTT cmd/<action>. */
const CMD_PREFIX = 'cmd/';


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

  // Pas d'envoi de mission ni d'annulation : les robots décident seuls (l'ONA remet le briefing à l'Executor).
  // Le poste de commandement reçoit et affiche ; il n'envoie aucun ordre aux robots.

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
