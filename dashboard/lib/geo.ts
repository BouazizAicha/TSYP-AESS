/**
 * Ellipse d'incertitude (1 sigma) autour d'une position GPS.
 * Hypothèse à confirmer avec la Team 1 : sigma_x est l'axe est, sigma_y l'axe nord, en mètres,
 * et `orientation` tourne l'ellipse en degrés, sens trigonométrique depuis l'est.
 */
export function ellipsePoints(
  lat: number,
  lon: number,
  sigmaX: number,
  sigmaY: number,
  orientationDeg: number,
  steps = 48,
): [number, number][] {
  const mPerDegLat = 111_320;
  const mPerDegLon = 111_320 * Math.cos((lat * Math.PI) / 180);
  // 5 cm au minimum : dans une arène de 10 m, l'incertitude réelle (quelques dizaines de cm) doit se voir
  const a = Math.max(sigmaX, 0.05);
  const b = Math.max(sigmaY, 0.05);
  const th = (orientationDeg * Math.PI) / 180;
  const pts: [number, number][] = [];
  for (let i = 0; i < steps; i++) {
    const t = (2 * Math.PI * i) / steps;
    const x = a * Math.cos(t);
    const y = b * Math.sin(t);
    const east = x * Math.cos(th) - y * Math.sin(th);
    const north = x * Math.sin(th) + y * Math.cos(th);
    pts.push([lat + north / mPerDegLat, lon + east / mPerDegLon]);
  }
  return pts;
}

/** Repère local de l'ONA (m, x = est, y = nord) -> GPS, même formule que le serveur et l'ONA. */
export function localToLatLon(x: number, y: number, anchor: { lat: number; lon: number }): [number, number] {
  const R = 6378137.0;
  const rad = Math.PI / 180;
  return [anchor.lat + y / R / rad, anchor.lon + x / (R * Math.cos(anchor.lat * rad)) / rad];
}
