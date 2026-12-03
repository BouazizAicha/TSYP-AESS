#!/usr/bin/env python3
"""Simule l'ONA côté MQTT, sans ROS 2, avec le contrat de la phase 1 (docs/ona-contract.md).

Tous les messages sont signés (Ed25519) ; les commandes du poste de commandement (cmd/#) ne sont
exécutées que si leur signature est valide.

Scénario par défaut (secondes depuis le lancement) :
   3  victime T-01         8  feu F-01          12  fuite de gaz G-01
  18  victime T-02 (près du feu)                 25  balise B-05 : victime (un seul dépôt, peu sûre)
  35  balise B-06 : effondrement                 40  saut de position impossible sur T-01
  60  le Writer s'arrête (étape « Kill ») : ses beacons continuent d'émettre
  75  l'Executor entre et attend sa mission
 100  coupure du lien pendant 15 s : les messages sont gardés puis livrés au retour

Usage : python3 mock/mock_ona.py [--kill-writer-at 60] [--executor-at 75] [--cut-at 100 --cut-for 15]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pycommon.env import connect, load_env, make_client, resolve  # noqa: E402
from pycommon.signing import SignatureError, Verifier, load_private, load_public, sign  # noqa: E402
from scenario import Scenario  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kill-writer-at", type=float, default=60, help="0 = jamais")
    ap.add_argument("--executor-at", type=float, default=75, help="0 = jamais")
    ap.add_argument("--cut-at", type=float, default=100, help="début de la coupure du lien (0 = jamais)")
    ap.add_argument("--cut-for", type=float, default=15, help="durée de la coupure (s)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    env = load_env()
    scenario = Scenario(kill_writer_at=args.kill_writer_at, executor_at=args.executor_at)
    client = make_client(env, "MQTT_ONA", "ona-mock")
    ona_key = load_private(resolve(env["ONA_SIGNING_KEY"]))
    missions = Verifier({"cp": load_public(resolve(env["CP_VERIFY_KEY"]))})

    def publish(topic: str, payload: dict) -> None:
        # Chaque message est signé par l'ONA (Ed25519) avant de partir
        client.publish(topic, sign(ona_key, "ona", payload), qos=1)

    def on_connect(c, _u, _f, rc, _p):
        print(f"[ona-mock] connecté au broker ({rc})")
        c.subscribe("cmd/#", qos=1)

    def on_message(_c, _u, msg):
        try:
            cmd = missions.verify(msg.payload)
        except SignatureError as e:
            print(f"[ona-mock] COMMANDE REJETÉE sur {msg.topic} ({e}) : l'Executor ne la reçoit pas")
            return
        if not isinstance(cmd, dict):
            return
        payload = cmd.get("payload") or {}
        print(f"[ona-mock] commande {payload.get('action')} reçue : {[i.get('id') for i in payload.get('items', [])]}")
        scenario.receive_command(cmd)

    client.on_connect = on_connect
    client.on_message = on_message
    connect(client, env)

    start = time.time()
    buffered: list[tuple[str, dict]] = []
    was_cut = False
    tick = 0.5
    try:
        while True:
            t = time.time() - start
            messages = scenario.step(t, tick)
            cut = args.cut_at > 0 and args.cut_at <= t < args.cut_at + args.cut_for
            if cut:
                if not was_cut:
                    print(f"[ona-mock] t={t:5.1f}s  COUPURE DU LIEN ({args.cut_for:.0f} s)")
                # Stockage local à l'ONA ; les battements de cœur n'ont pas de sens après coup
                buffered += [(t_, sign(ona_key, "ona", p_)) for t_, p_ in messages if t_ != "ona/heartbeat"]
            else:
                if was_cut:
                    print(f"[ona-mock] t={t:5.1f}s  lien rétabli, envoi de {len(buffered)} messages gardés")
                    for topic, payload in buffered:
                        client.publish(topic, payload, qos=1)
                    buffered.clear()
                for topic, payload in messages:
                    publish(topic, payload)
                    if not args.quiet and topic.startswith(("targets/", "beacons/")):
                        print(f"[ona-mock] t={t:5.1f}s  {topic} ({payload.get('eventType')})")
            was_cut = cut
            time.sleep(tick)
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
