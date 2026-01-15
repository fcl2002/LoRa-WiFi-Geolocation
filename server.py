import csv
import math
import numpy as np
from typing import List
from datetime import datetime
from pydantic import BaseModel
from scipy.optimize import minimize
from fastapi import FastAPI, Request, Query
from fastapi.responses import JSONResponse, HTMLResponse
from typing import Dict, List
from db import init_database, save_point, get_points

init_database()
app = FastAPI()

known_aps: Dict[str, tuple] = {}
last_positions: Dict[str, dict] = {}

device_state: Dict[str, dict] = {}

trajeto: List[dict] = []

with open("dbrt.csv", newline='', encoding='utf-8') as f:
    reader = csv.DictReader(f)
    for row in reader:
        mac = row["Adresse MAC (BSSID)"].strip().upper()
        try:
            lat = float(row["Latitude"])
            lon = float(row["Longitude"])
            known_aps[mac] = (lat, lon)
        except ValueError:
            continue  # skip invalid rows


# Trilateration 
def rssi_to_distance(rssi, A=-45, n=3):
    return 10 ** ((A - rssi) / (10 * n))

def trilaterate(aps):
    """
    aps: list of tuples (mac, (lat, lon), dist)
    lat/lon in degrees, dist in meters
    """
    if len(aps) < 3:
        raise ValueError("Need at least 3 APs for trilateration")

    lats = [lat for (_, (lat, lon), dist) in aps]
    lons = [lon for (_, (lat, lon), dist) in aps]
    lat0 = np.mean(lats)
    lon0 = np.mean(lons)
    R = 6371000.0  # Earth radius in meters

    def latlon_to_xy(lat, lon):
        x = np.radians(lon - lon0) * R * np.cos(np.radians(lat0))
        y = np.radians(lat - lat0) * R
        return x, y

    ap_xy = []
    for (_, (lat, lon), dist) in aps:
        x, y = latlon_to_xy(lat, lon)
        ap_xy.append((x, y, dist))

    def error(pos_xy):
        x, y = pos_xy
        eps = 1.0  # avoids division by zero
        total = 0.0
        for (ax, ay, dist) in ap_xy:
            pred = np.sqrt((x - ax) ** 2 + (y - ay) ** 2)
            resid = (pred - dist)
            w = 1.0 / ((dist + eps) ** 2)   # closer AP counts more
            total += w * (resid ** 2)
        return total

    result = minimize(error, [0.0, 0.0])
    x_est, y_est = result.x

    est_lat = np.degrees(y_est / R) + lat0
    est_lon = np.degrees(x_est / (R * np.cos(np.radians(lat0)))) + lon0

    return est_lat, est_lon

def haversine_m(lat1, lon1, lat2, lon2) -> float:
    """Distance in meters between two lat/lon points."""
    R = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi/2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dl/2)**2
    return 2 * R * math.asin(math.sqrt(a))

def smooth_position(
    device_id: str,
    lat_raw: float,
    lon_raw: float,
    ts_iso: str,
    alpha: float = 0.20,
    max_speed_mps: float = 4.0,
    hard_jump_m: float = 60.0,
):
    """
    EMA + outlier detection by speed/jump.
    NEW: if hard_reject=True and it's an outlier, returns (lat_prev, lon_prev, True, True)
         and DOES NOT update the state (so the filter is not “pulled” by bad data).
    """
    st = device_state.get(device_id)

    # first point: no smoothing
    if st is None:
        device_state[device_id] = {"lat": lat_raw, "lon": lon_raw, "ts": ts_iso}
        return lat_raw, lon_raw, False, False   # outlier=False, rejected=False

    lat_prev = st["lat"]
    lon_prev = st["lon"]
    ts_prev  = st["ts"]

    # time delta
    try:
        t_prev = datetime.fromisoformat(ts_prev.replace("Z", ""))
        t_now  = datetime.fromisoformat(ts_iso.replace("Z", ""))
        dt = (t_now - t_prev).total_seconds()
        if dt <= 0:
            dt = 1.0
    except Exception:
        dt = 1.0

    d = haversine_m(lat_prev, lon_prev, lat_raw, lon_raw)
    speed = d / dt

    # outlier?
    is_outlier = (speed > max_speed_mps) or (d > hard_jump_m)
    if is_outlier:
        return float(lat_prev), float(lon_prev), True, True

    # EMA
    a = alpha
    lat_sm = a * lat_raw + (1 - a) * lat_prev
    lon_sm = a * lon_raw + (1 - a) * lon_prev

    device_state[device_id] = {"lat": lat_sm, "lon": lon_sm, "ts": ts_iso}
    return lat_sm, lon_sm, is_outlier, False   # rejected=False

# Data models
class AccessPoint(BaseModel):
    mac: str
    rssi: float

class Payload(BaseModel):
    aps: List[AccessPoint]

# Main routes
@app.post("/ttn")
async def receive_ttn_data(request: Request):
    body = await request.json()

    uplink = body.get("uplink_message", {})
    decoded = uplink.get("decoded_payload", {})

    print("[TTN] Decoded payload received:")
    print(decoded)

    wifi_list = decoded.get("wifi", [])

    if not wifi_list or len(wifi_list) < 3:
        return {"error": "Not enough access points"}

    # top 5 por RSSI
    top_aps = sorted(wifi_list, key=lambda x: x["rssi"], reverse=True)[:5]

    trilateration_data = []
    for ap in top_aps:
        mac = ap["mac"].upper()
        rssi = ap["rssi"]

        latlon = known_aps.get(mac)
        if not latlon:
            print(f"[TTN] MAC {mac} not found in known_aps")
            continue

        dist = rssi_to_distance(rssi)
        trilateration_data.append((mac, latlon, dist))

    if len(trilateration_data) < 3:
        print(f"[TTN] Only {len(trilateration_data)} APs with known coordinates. Aborting trilateration.")
        return {"error": "Missing coordinates for some MACs"}

    lat, lon = trilaterate(trilateration_data)
    timestamp = datetime.utcnow().isoformat()

    end_device_ids = body.get("end_device_ids", {}) or {}
    device_id = end_device_ids.get("device_id") or end_device_ids.get("dev_eui") or "unknown_device"

    lat_raw, lon_raw = lat, lon

    lat, lon, outlier, rejected = smooth_position(
        device_id=device_id,
        lat_raw=lat_raw,
        lon_raw=lon_raw,
        ts_iso=timestamp,
        alpha=0.20,
        max_speed_mps=4.0,
        hard_jump_m=60.0,
    )

    if rejected:
        print(
            f"[FILTER] OUTLIER rejected (device={device_id}) "
            f"raw=({lat_raw:.6f},{lon_raw:.6f}) -> kept=({lat:.6f},{lon:.6f})"
        )
        return {"status": "rejected_outlier"}
    
    save_point(timestamp, lat, lon, aps_count=len(trilateration_data))

    # osm_url = f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=18/{lat}/{lon}"
    # print(f"[MAP] View estimated position on map: {osm_url}")
    # print(f"[TTN] APs used for trilateration: {len(trilateration_data)}")

    return {"status": "ok", "lat": lat, "lon": lon}

@app.get("/api/trajeto", response_class=JSONResponse)
async def get_trajeto(
    start: str | None = Query(default=None, description="ISO: 2026-01-12T10:00:00"),
    end: str | None = Query(default=None, description="ISO: 2026-01-12T18:00:00"),
    limit: int = Query(default=2000, ge=1, le=20000),
):
    return get_points(start=start, end=end, limit=limit)

@app.get("/map", response_class=HTMLResponse)
async def map_page():
    html = """
<!DOCTYPE html>
<html lang="pt">
<head>
    <meta charset="UTF-8">
    <title>Rastreamento WiFi LoRaWAN</title>

    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>

    <style>
        html, body { margin: 0; padding: 0; height: 100%; }
        #map { height: 100vh; width: 100%; }

        #panel {
            position: absolute;
            top: 10px;
            right: 10px;
            left: auto;
            background: white;
            padding: 10px 12px;
            z-index: 1000;
            border-radius: 8px;
            box-shadow: 0 0 10px rgba(0,0,0,0.25);
            font-family: sans-serif;
            font-size: 12px;
            min-width: 320px;
        }

        #panel .row { display: flex; gap: 8px; margin-top: 6px; }
        #panel label { display:block; margin-top: 6px; font-weight: 600; }
        #panel input { width: 100%; padding: 6px; }
        #panel button { padding: 7px 10px; cursor: pointer; flex: 1; }

        #info {
            margin-top: 8px;
            padding-top: 8px;
            border-top: 1px solid #eee;
        }
    </style>
</head>
<body>

<div id="panel">
    <div style="font-weight:700; font-size:13px;">Carte</div>

    <label>Début</label>
    <input id="start" type="datetime-local" />

    <label>Fin</label>
    <input id="end" type="datetime-local" />

    <div class="row">
        <button id="applyBtn">Voir l'intervalle</button>
        <button id="liveBtn">Revenir au temps réel</button>
    </div>

    <div id="info">
        <strong>Mode:</strong> <span id="mode">Temps réel</span><br>
        <strong>Status:</strong> <span id="status">En attente...</span><br>
        <strong>Points:</strong> <span id="count">0</span>
    </div>
</div>

<div id="map"></div>

<script>
    const map = L.map('map').setView([48.8465, 2.3555], 16);

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '© OpenStreetMap contributors'
    }).addTo(map);

    // Two routes: live (red) and history (blue)
    let polylineLive = L.polyline([], { color: 'red', weight: 3 }).addTo(map);
    let polylineHistory = L.polyline([], { color: 'blue', weight: 4 }).addTo(map);

    let markers = L.layerGroup().addTo(map);

    const modeEl = document.getElementById('mode');
    const statusEl = document.getElementById('status');
    const countEl  = document.getElementById('count');

    const startEl = document.getElementById('start');
    const endEl   = document.getElementById('end');
    const applyBtn = document.getElementById('applyBtn');
    const liveBtn  = document.getElementById('liveBtn');

    let pollingId = null;
    let currentUrl = '/api/trajeto';
    let currentMode = 'live'; // 'live' ou 'history'
    const POLL_MS = 12000; // same as TTN

    function toISO(dtLocalValue) {
        if (!dtLocalValue) return null;

        // dtLocalValue comes as local time (datetime-local)
        const localDate = new Date(dtLocalValue);

        // convert to UTC and return "YYYY-MM-DDTHH:MM:SS"
        return localDate.toISOString().slice(0, 19);
    }


    function clearMapLayers() {
        markers.clearLayers();
        polylineLive.setLatLngs([]);
        polylineHistory.setLatLngs([]);
    }

    async function updateMap() {
        try {
            const resp = await fetch(currentUrl);
            if (!resp.ok) {
                statusEl.textContent = 'Erreur HTTP ' + resp.status;
                return;
            }

            const history = await resp.json();
            countEl.textContent = history.length;
            statusEl.textContent = 'Mis à jour : ' + new Date().toLocaleTimeString();

            clearMapLayers();

            if (!history || history.length === 0) return;

            const latlngs = history.map(p => [p.lat, p.lon]);

            if (currentMode === 'live') {
                // live in red
                polylineLive.setLatLngs(latlngs);

                const last = history[history.length - 1];
                const hora = new Date(last.timestamp).toLocaleTimeString();
                L.marker([last.lat, last.lon]).addTo(markers)
                  .bindPopup(`Hora: ${hora}<br>APs usados: ${last.aps_count}`);

            } else {
                // history in blue
                polylineHistory.setLatLngs(latlngs);

                const first = history[0];
                const last = history[history.length - 1];

                L.marker([first.lat, first.lon]).addTo(markers)
                  .bindPopup("Início<br>" + first.timestamp);

                L.marker([last.lat, last.lon]).addTo(markers)
                  .bindPopup("Fim<br>" + last.timestamp);
            }

            if (history.length === 1) {
                map.setView(latlngs[0], 18);
            } else {
                // fitBounds on the correct polyline
                const bounds = (currentMode === 'live')
                    ? polylineLive.getBounds()
                    : polylineHistory.getBounds();
                map.fitBounds(bounds, { padding: [30, 30] });
            }

        } catch (e) {
            console.error(e);
            statusEl.textContent = 'Erreur lors de la récupération des données';
        }
    }

    function startPolling() {
        stopPolling();
        pollingId = setInterval(updateMap, POLL_MS);
    }

    function stopPolling() {
        if (pollingId) {
            clearInterval(pollingId);
            pollingId = null;
        }
    }

    applyBtn.addEventListener('click', () => {
        const start = toISO(startEl.value);
        const end = toISO(endEl.value);

        if (!start || !end) {
            statusEl.textContent = "Veuillez remplir le début et la fin.";
            return;
        }
        if (start > end) {
            statusEl.textContent = "Le début ne peut pas être après la fin.";
            return;
        }

        // History mode: blue route + no polling
        currentMode = 'history';
        modeEl.textContent = "Historique (bleu)";
        currentUrl = `/api/trajeto?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}&limit=20000`;
        stopPolling();
        updateMap();
    });

    liveBtn.addEventListener('click', () => {
        // Back to live: red route + polling
        currentMode = 'live';
        modeEl.textContent = "Temps réel (rouge)";
        currentUrl = '/api/trajeto';
        updateMap();
        startPolling();
    });

    // default: last 30 minutes in the selector
    (function setDefaultRange() {
        const now = new Date();
        const past = new Date(now.getTime() - 30 * 60 * 1000);
        const pad = (n) => String(n).padStart(2, '0');
        const fmt = (d) => `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
        startEl.value = fmt(past);
        endEl.value = fmt(now);
    })();

    // start in live
    modeEl.textContent = "Temps réel (rouge)";
    updateMap();
    startPolling();
</script>

</body>
</html>
"""
    return HTMLResponse(content=html)
