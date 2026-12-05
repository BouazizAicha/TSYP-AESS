'use client';

import L from 'leaflet';
import { useEffect, useRef } from 'react';
import { LEVEL_COLOR, TYPE_LETTER, backendUrl, typeShape } from '@/lib/format';
import { ellipsePoints } from '@/lib/geo';
import type { AiTarget, Level, RobotView, SiteConfig, TargetView } from '@/lib/types';

interface Props {
  targets: TargetView[];
  robots: RobotView[];
  aiById: Map<string, AiTarget>;
  selected: string | null;
  onSelect: (id: string) => void;
  site: SiteConfig | null;
  /** Change à chaque réinitialisation : on efface les traces des robots et on recadre la carte. */
  resetKey?: number;
}

interface Layer {
  marker: L.Marker;
  ellipse: L.Polygon;
  html: string;
}

const DEFAULT_CENTER: L.LatLngExpression = [36.80665, 10.18175];

function targetLevel(t: TargetView, ai?: AiTarget): Level {
  if (t.status === 'LOST') return 'off';
  return ai?.level ?? 'standby';
}

function targetIcon(t: TargetView, level: Level, selected: boolean): string {
  const color = LEVEL_COLOR[level];
  const dash = t.status === 'STALE' ? '4 3' : '';
  const fill = t.status === 'LOST' ? 'rgba(164,171,182,0.25)' : `${color}33`;
  const size = 30;
  const ring = selected ? `<circle cx="${size / 2}" cy="${size / 2}" r="${size / 2 + 4}" fill="none" stroke="#fff" stroke-width="2"/>` : '';
  // Balise : petit fanion au-dessus du symbole (lieu marqué par le Writer)
  const flag = t.kind === 'beacon' ? `<path d="M${size - 4} -3 v12 M${size - 4} -3 l8 3 l-8 3" stroke="#fff" stroke-width="1.6" fill="#fff"/>` : '';
  return `<div class="tmark${t.status === 'LOST' ? ' lost' : ''}">
    <svg width="${size + 10}" height="${size + 10}" viewBox="-5 -5 ${size + 10} ${size + 10}" aria-hidden="true">${ring}${flag}${typeShape(
      t.event_type, size, fill, color, dash,
    )}<text x="${size / 2}" y="${size / 2 + 5}" text-anchor="middle" font-size="13" font-weight="700" fill="#fff">${
      TYPE_LETTER[t.event_type] ?? '?'
    }</text></svg>
    <span class="tlabel">${t.target_id}</span></div>`;
}

function robotIcon(r: RobotView): string {
  const level: Level = r.status === 'LIVE' ? 'standby' : r.status === 'STALE' ? 'caution' : 'off';
  const letter = r.role === 'writer' ? 'W' : r.role === 'executor' ? 'E' : 'R';
  const cross = r.status === 'LOST' ? '<line x1="4" y1="4" x2="24" y2="24" stroke="#ff3838" stroke-width="3"/>' : '';
  return `<div class="rmark"><svg width="28" height="28" viewBox="0 0 28 28" aria-hidden="true">
    <polygon points="14,1 26,8 26,20 14,27 2,20 2,8" fill="#101923" stroke="${LEVEL_COLOR[level]}" stroke-width="2.5"/>
    <text x="14" y="19" text-anchor="middle" font-size="12" font-weight="700" fill="#fff">${letter}</text>${cross}</svg>
    <span class="tlabel">${r.role === 'writer' ? 'Writer' : r.role === 'executor' ? 'Executor' : r.robot_id}${
      r.status === 'LOST' ? ' (perdu)' : ''
    }</span></div>`;
}

export default function MapView({ targets, robots, aiById, selected, onSelect, site, resetKey = 0 }: Props) {
  const waiting = targets.length === 0 && robots.length === 0;
  const divRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layersRef = useRef(new Map<string, Layer>());
  const robotsRef = useRef(new Map<string, { marker: L.Marker; trail: L.Polyline; html: string; last?: string }>());
  const fittedRef = useRef(false);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  // Création de la carte (une seule fois)
  useEffect(() => {
    if (!divRef.current || mapRef.current) return;
    const map = L.map(divRef.current, { zoomControl: true, attributionControl: true, maxZoom: 21 }).setView(
      DEFAULT_CENTER,
      19,
    );
    L.control.scale({ metric: true, imperial: false }).addTo(map);
    mapRef.current = map;
    const layers = layersRef.current;
    const robotLayers = robotsRef.current;
    return () => {
      map.remove();
      mapRef.current = null;
      layers.clear();
      robotLayers.clear();
      fittedRef.current = false;
    };
  }, []);

  // Fonds de carte : tuiles hors ligne (si téléchargées), OpenStreetMap en ligne, grille seule ;
  // calques : plan du bâtiment et point d'ancrage du repère local
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    let cancelled = false;
    const added: L.Layer[] = [];
    let control: L.Control.Layers | null = null;
    (async () => {
      const base = backendUrl();
      const bases: Record<string, L.Layer> = {};
      try {
        const res = await fetch(`${base}/maps/tiles/manifest.json`, { cache: 'no-store' });
        if (res.ok) {
          const m = await res.json();
          bases['Carte hors ligne'] = L.tileLayer(`${base}/maps/tiles/{z}/{x}/{y}.png`, {
            minZoom: 3, maxZoom: 21, maxNativeZoom: m.max_zoom ?? 19, attribution: m.attribution ?? '© OpenStreetMap contributors',
          });
        }
      } catch {
        /* pas de tuiles locales */
      }
      if (cancelled) return;
      // Par défaut : le plan du bâtiment sur fond neutre, sans internet. La carte en ligne reste au choix.
      bases['Plan seul (hors ligne)'] = L.layerGroup();
      bases['Carte en ligne'] = L.tileLayer(site?.map?.online_tiles ?? 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 21, maxNativeZoom: 19, attribution: site?.map?.attribution ?? '© OpenStreetMap contributors',
        // Politique d'usage OSM : la requête doit porter un Referer valide
        referrerPolicy: 'strict-origin-when-cross-origin',
      });
      const overlays: Record<string, L.Layer> = {};
      if (site?.plan?.image) {
        overlays['Plan du bâtiment'] = L.imageOverlay(
          site.plan.image.startsWith('http') ? site.plan.image : `${base}${site.plan.image}`,
          site.plan.bounds,
          { opacity: site.plan.opacity ?? 0.75 },
        );
      }
      if (site?.anchor) {
        const a = site.anchor;
        overlays['Point d’ancrage'] = L.marker([a.lat, a.lon], {
          icon: L.divIcon({
            className: 'tmark-wrap',
            html: '<div class="anchor"><svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true"><circle cx="13" cy="13" r="7" fill="none" stroke="#fff" stroke-width="2"/><path d="M13 1v8M13 17v8M1 13h8M17 13h8" stroke="#fff" stroke-width="2"/></svg><span class="tlabel">Ancre (0, 0)</span></div>',
            iconSize: [26, 26],
            iconAnchor: [13, 13],
          }),
          zIndexOffset: -500,
        }).bindTooltip(
          `${a.label ?? 'Origine du repère local'}<br>repère local (0 m, 0 m) → GPS ${a.lat.toFixed(6)}, ${a.lon.toFixed(6)}`,
        );
      }
      const first = Object.values(bases)[0];
      first.addTo(map);
      added.push(first);
      for (const o of Object.values(overlays)) {
        o.addTo(map);
        added.push(o);
      }
      control = L.control.layers(bases, overlays, { position: 'topright' }).addTo(map);
      if (!fittedRef.current && site?.map?.center) map.setView(site.map.center, site.map.zoom ?? 19);
    })();
    return () => {
      cancelled = true;
      control?.remove();
      added.forEach((l) => l.remove());
    };
  }, [site]);

  // Cibles + ellipses d'incertitude (mises à jour en place, sans clignotement)
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const layers = layersRef.current;
    const seen = new Set<string>();
    for (const t of targets) {
      seen.add(t.target_id);
      const ai = aiById.get(t.target_id);
      const level = targetLevel(t, ai);
      const color = LEVEL_COLOR[level];
      const pts = ellipsePoints(t.latitude, t.longitude, t.sigma_x_eff, t.sigma_y_eff, t.orientation);
      const style: L.PathOptions = {
        color,
        weight: 1.5,
        opacity: t.status === 'LOST' ? 0.5 : 0.9,
        fillColor: color,
        fillOpacity: t.status === 'LOST' ? 0.04 : 0.12,
        dashArray: t.status === 'LIVE' ? undefined : '6 5',
      };
      const html = targetIcon(t, level, selected === t.target_id);
      let layer = layers.get(t.target_id);
      if (!layer) {
        const ellipse = L.polygon(pts, { ...style, interactive: false }).addTo(map);
        const marker = L.marker([t.latitude, t.longitude], {
          icon: L.divIcon({ html, className: 'tmark-wrap', iconSize: [40, 40], iconAnchor: [20, 20] }),
          keyboard: true,
          title: `${t.target_id} · ${t.label}`,
        }).addTo(map);
        marker.on('click', () => onSelectRef.current(t.target_id));
        layer = { marker, ellipse, html };
        layers.set(t.target_id, layer);
      } else {
        layer.ellipse.setLatLngs(pts);
        layer.ellipse.setStyle(style);
        layer.marker.setLatLng([t.latitude, t.longitude]);
        if (layer.html !== html) {
          layer.marker.setIcon(L.divIcon({ html, className: 'tmark-wrap', iconSize: [40, 40], iconAnchor: [20, 20] }));
          layer.html = html;
        }
      }
      layer.marker.setZIndexOffset(t.status === 'LOST' ? -1000 : (ai ? 1000 - ai.rank : 0));
    }
    for (const [id, layer] of layers) {
      if (!seen.has(id)) {
        layer.marker.remove();
        layer.ellipse.remove();
        layers.delete(id);
      }
    }
    if (!fittedRef.current && targets.length >= 2) {
      map.fitBounds(L.latLngBounds(targets.map((t) => [t.latitude, t.longitude] as [number, number])).pad(0.4), {
        maxZoom: 20,
      });
      fittedRef.current = true;
    }
  }, [targets, aiById, selected]);

  // Robots + trace du chemin parcouru
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const store = robotsRef.current;
    for (const r of robots) {
      const html = robotIcon(r);
      const pos: [number, number] = [r.latitude, r.longitude];
      let entry = store.get(r.robot_id);
      if (!entry) {
        const trail = L.polyline([pos], {
          color: '#2dccff', weight: 2, opacity: 0.55, dashArray: '2 6', interactive: false,
        }).addTo(map);
        const marker = L.marker(pos, {
          icon: L.divIcon({ html, className: 'tmark-wrap', iconSize: [28, 28], iconAnchor: [14, 14] }),
          zIndexOffset: 2000,
          title: r.role,
        }).addTo(map);
        entry = { marker, trail, html };
        store.set(r.robot_id, entry);
      } else {
        entry.marker.setLatLng(pos);
        if (entry.html !== html) {
          entry.marker.setIcon(L.divIcon({ html, className: 'tmark-wrap', iconSize: [28, 28], iconAnchor: [14, 14] }));
          entry.html = html;
        }
      }
      const key = pos.join(',');
      if (entry.last !== key) {
        entry.trail.addLatLng(pos);
        entry.last = key;
      }
    }
  }, [robots]);

  // Réinitialisation : traces des robots effacées, recadrage sur les prochaines cibles
  useEffect(() => {
    if (!resetKey) return;
    for (const [id, entry] of robotsRef.current) {
      entry.marker.remove();
      entry.trail.remove();
      robotsRef.current.delete(id);
    }
    fittedRef.current = false;
  }, [resetKey]);

  // Centrer sur la cible sélectionnée depuis la liste
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !selected) return;
    const layer = layersRef.current.get(selected);
    if (layer) map.panTo(layer.marker.getLatLng(), { animate: true });
  }, [selected]);

  return (
    <div className="map-wrap">
      <div ref={divRef} className="map" role="application" aria-label="Carte des cibles et des robots" />
      <details className="legend" aria-label="Légende">
        <summary>Légende</summary>
        <span><i className="lg lg-v" /> Victime</span>
        <span><i className="lg lg-f" /> Feu / danger</span>
        <span><i className="lg lg-g" /> Gaz</span>
        <span><i className="lg lg-s" /> Effondrement / obstacle</span>
        <span><i className="lg lg-b" /> Balise déposée (fanion)</span>
        <span><i className="lg lg-r" /> Robot (W, E)</span>
        <span className="lg-line">Trait plein : à jour · pointillé : vieillit · gris : perdue</span>
        <span className="lg-line">Ellipse : incertitude (1σ), grandit avec l’âge</span>
      </details>
      {waiting && (
        <div className="map-empty" role="status">
          <strong>En attente des données de l’ONA</strong>
          <span>Le plan du bâtiment est affiché. Les cibles, balises et robots apparaîtront dès les premiers messages.</span>
        </div>
      )}
    </div>
  );
}
