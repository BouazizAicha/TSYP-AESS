import { settings } from './config';

/**
 * Repère local (mètres, x = est, y = nord, origine = point d'ancrage) -> GPS.
 * Même formule et même ancre que ros2/bridge_core.py (local_to_latlon) : la traduction est cohérente
 * de bout en bout. L'ancre vient de config/site.json.
 */
const R_EARTH = 6378137.0;
export const anchor = {
  lat: Number(settings.site?.anchor?.lat ?? 36.8065),
  lon: Number(settings.site?.anchor?.lon ?? 10.1815),
};

export function localToLatLon(x: number, y: number): { latitude: number; longitude: number } {
  const rad = Math.PI / 180;
  return {
    latitude: anchor.lat + (y / R_EARTH) / rad,
    longitude: anchor.lon + (x / (R_EARTH * Math.cos(anchor.lat * rad))) / rad,
  };
}

/** L'ONA donne l'origine GPS de son repère : elle remplace celle de config/site.json. */
export function setAnchor(lat: number, lon: number): boolean {
  if (Math.abs(anchor.lat - lat) < 1e-9 && Math.abs(anchor.lon - lon) < 1e-9) return false;
  anchor.lat = lat;
  anchor.lon = lon;
  return true;
}

export const isoToEpoch = (iso: string): number => Date.parse(iso) / 1000;
