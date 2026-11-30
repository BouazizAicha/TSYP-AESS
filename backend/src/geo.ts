import { settings } from './config';

/**
 * Repère local (mètres, x = est, y = nord, origine = point d'ancrage) -> GPS.
 * Même formule et même ancre que ros2/bridge_core.py (local_to_latlon) : la traduction est cohérente
 * de bout en bout. L'ancre vient de config/site.json.
 */
const R_EARTH = 6378137.0;
const anchor = {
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

export const isoToEpoch = (iso: string): number => Date.parse(iso) / 1000;
