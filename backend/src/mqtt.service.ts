import { Injectable, Logger, OnModuleDestroy, OnModuleInit } from '@nestjs/common';
import { readFileSync } from 'fs';
import mqtt, { MqttClient } from 'mqtt';
import { Subject } from 'rxjs';
import { settings } from './config';

export interface MqttMessage {
  topic: string;
  payload: Buffer;
}

/** Connexion au broker Mosquitto : TLS + identifiant/mot de passe, session persistante. */
@Injectable()
export class MqttService implements OnModuleInit, OnModuleDestroy {
  private readonly log = new Logger('MQTT');
  private client?: MqttClient;
  readonly messages$ = new Subject<MqttMessage>();
  connected = false;

  onModuleInit(): void {
    this.client = mqtt.connect(settings.mqtt.url, {
      ca: readFileSync(settings.mqtt.ca),
      cert: readFileSync(settings.mqtt.cert), // TLS mutuel : certificat client du serveur
      key: readFileSync(settings.mqtt.key),
      rejectUnauthorized: true,
      username: settings.mqtt.username,
      password: settings.mqtt.password,
      clientId: 'cp-backend',
      clean: false, // le broker garde les messages QoS 1 pendant une déconnexion
      reconnectPeriod: 2000,
      connectTimeout: 5000,
      keepalive: 10,
    });
    this.client.on('connect', () => {
      this.connected = true;
      this.log.log(`Connecté à ${settings.mqtt.url}`);
      this.client?.subscribe(['targets/#', 'robots/#', 'events/#', 'beacons/#', 'missions/#', 'ona/#', 'cp/ai/#'], { qos: 1 }, (err) => {
        if (err) this.log.error(`Abonnement refusé : ${err.message}`);
      });
    });
    this.client.on('close', () => {
      if (this.connected) this.log.warn('Connexion au broker perdue, reconnexion...');
      this.connected = false;
    });
    this.client.on('error', (err) => this.log.error(err.message));
    this.client.on('message', (topic, payload) => this.messages$.next({ topic, payload }));
  }

  async publish(topic: string, payload: string): Promise<void> {
    if (!this.client || !this.connected) throw new Error('Broker MQTT non connecté');
    await this.client.publishAsync(topic, payload, { qos: 1 });
  }

  async onModuleDestroy(): Promise<void> {
    await this.client?.endAsync();
  }
}
