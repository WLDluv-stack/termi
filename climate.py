"""Datos climaticos por pais, mapeo de biomas y clima en tiempo real (Open-Meteo)."""

from __future__ import annotations

import datetime
import json
import math
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass

from world_map import WorldGrid

CONDITION_META: dict[str, tuple[str, str]] = {
    "clear": ("Despejado", "☀"),
    "cloudy": ("Nublado", "☁"),
    "fog": ("Niebla", "🌫"),
    "rain": ("Lluvia", "🌧"),
    "snow": ("Nieve", "❄"),
    "storm": ("Tormenta", "⚡"),
}

CLIMATE_LABELS: dict[str, str] = {
    "tropical": "Tropical",
    "desert": "Desértico",
    "savanna": "Sabana",
    "mediterranean": "Mediterráneo",
    "temperate": "Templado",
    "boreal": "Boreal",
    "polar": "Polar",
}


@dataclass
class CountryClimate:
    """Representa un pais/region con su bioma climatico y estado del tiempo actual."""

    code: str
    name: str
    lat: float
    lon: float
    climate: str
    temp_c: float
    condition: str
    cloud_cover: int = 20
    wind_kmh: float = 12.0
    is_live: bool = False


# Paises representativos cubriendo todos los continentes y zonas climaticas
_COUNTRY_DEFS: list[tuple[str, str, float, float, str]] = [
    ("MX", "México", 23.6, -102.5, "savanna"),
    ("US", "EE.UU.", 39.8, -98.6, "temperate"),
    ("CA", "Canadá", 56.1, -106.3, "boreal"),
    ("CU", "Cuba", 21.5, -79.5, "tropical"),
    ("CO", "Colombia", 4.6, -74.3, "tropical"),
    ("PE", "Perú", -9.2, -75.0, "tropical"),
    ("BR", "Brasil", -14.2, -51.9, "tropical"),
    ("AR", "Argentina", -34.6, -63.6, "temperate"),
    ("CL", "Chile", -35.7, -71.5, "mediterranean"),
    ("GL", "Groenlandia", 71.7, -42.6, "polar"),
    ("IS", "Islandia", 64.9, -19.0, "polar"),
    ("GB", "Reino Unido", 54.0, -2.5, "temperate"),
    ("ES", "España", 40.4, -3.7, "mediterranean"),
    ("FR", "Francia", 46.2, 2.2, "temperate"),
    ("DE", "Alemania", 51.2, 10.4, "temperate"),
    ("IT", "Italia", 41.9, 12.6, "mediterranean"),
    ("NO", "Noruega", 62.5, 10.0, "boreal"),
    ("UA", "Ucrania", 48.4, 31.2, "temperate"),
    ("RU", "Rusia", 61.5, 95.0, "boreal"),
    ("TR", "Turquía", 39.0, 35.2, "mediterranean"),
    ("MA", "Marruecos", 31.8, -7.1, "desert"),
    ("EG", "Egipto", 26.8, 30.8, "desert"),
    ("NG", "Nigeria", 9.1, 8.7, "savanna"),
    ("KE", "Kenia", -0.0, 37.9, "savanna"),
    ("ZA", "Sudáfrica", -30.6, 22.9, "savanna"),
    ("MG", "Madagascar", -18.8, 46.9, "tropical"),
    ("SA", "Arabia Saudita", 23.9, 45.1, "desert"),
    ("KZ", "Kazajistán", 48.0, 66.9, "boreal"),
    ("IN", "India", 20.6, 78.9, "savanna"),
    ("TH", "Tailandia", 15.8, 100.9, "tropical"),
    ("CN", "China", 35.9, 104.2, "temperate"),
    ("JP", "Japón", 36.2, 138.3, "temperate"),
    ("PH", "Filipinas", 12.9, 121.8, "tropical"),
    ("ID", "Indonesia", -0.8, 113.9, "tropical"),
    ("AU", "Australia", -25.3, 133.8, "desert"),
    ("NZ", "Nueva Zelanda", -40.9, 174.9, "temperate"),
    ("AQ", "Antártida", -82.0, 0.0, "polar"),
]


def _seasonal_weather(
    lat: float, climate: str, month: int | None = None
) -> tuple[float, str, int]:
    """Calcula temperatura estacional realista (°C), condicion y nubosidad (0-100)."""
    if month is None:
        month = datetime.datetime.now().month
    # Pico de verano: julio (mes 7) en norte, enero (mes 1) en sur
    phase = math.cos(math.radians((month - 7) * 30.0))
    if lat < 0:
        phase = -phase
    # Menor amplitud termica cerca del ecuador
    lat_factor = min(1.0, abs(lat) / 55.0)
    seasonal_shift = phase * 11.0 * lat_factor

    if climate == "tropical":
        temp = 27.5 + seasonal_shift * 0.25
        cond = "rain" if (month in (5, 6, 7, 8, 9, 10) and lat > 0) or (
            month in (11, 12, 1, 2, 3) and lat < 0
        ) else "cloudy"
        clouds = 65 if cond == "rain" else 45
    elif climate == "desert":
        temp = 28.0 + seasonal_shift * 0.85
        cond = "clear"
        clouds = 8
    elif climate == "savanna":
        temp = 25.0 + seasonal_shift * 0.5
        cond = "clear" if phase >= 0 else "cloudy"
        clouds = 25 if cond == "clear" else 50
    elif climate == "mediterranean":
        temp = 17.5 + seasonal_shift * 0.85
        cond = "clear" if phase > 0.1 else "cloudy"
        clouds = 15 if cond == "clear" else 45
    elif climate == "temperate":
        temp = 12.5 + seasonal_shift * 1.1
        if temp <= 0.5:
            cond = "snow"
            clouds = 75
        elif phase < -0.2:
            cond = "rain"
            clouds = 70
        elif phase > 0.35:
            cond = "clear"
            clouds = 20
        else:
            cond = "cloudy"
            clouds = 55
    elif climate == "boreal":
        temp = 1.5 + seasonal_shift * 1.45
        if temp <= 0.0:
            cond = "snow"
            clouds = 70
        else:
            cond = "cloudy"
            clouds = 55
    else:  # polar
        temp = -16.0 + seasonal_shift * 1.1
        cond = "snow" if phase < 0.3 else "cloudy"
        clouds = 65

    return round(temp, 1), cond, clouds


def wmo_to_condition(code: int) -> str:
    """Convierte codigo WMO de Open-Meteo a condicion interna."""
    if code in (0, 1):
        return "clear"
    if code in (2, 3):
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "storm"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    return "cloudy"


class ClimateManager:
    """Gestiona los datos climaticos por pais, mapeo espacial y refresco en vivo."""

    def __init__(
        self, world: WorldGrid | None = None, month: int | None = None
    ) -> None:
        self.world = world or WorldGrid(720, 360)
        self._lock = threading.Lock()
        self.countries: list[CountryClimate] = []
        for code, name, lat, lon, climate in _COUNTRY_DEFS:
            temp, cond, clouds = _seasonal_weather(lat, climate, month=month)
            self.countries.append(
                CountryClimate(
                    code=code,
                    name=name,
                    lat=lat,
                    lon=lon,
                    climate=climate,
                    temp_c=temp,
                    condition=cond,
                    cloud_cover=clouds,
                )
            )

        self._by_code = {c.code: i for i, c in enumerate(self.countries)}
        self.live_status = "Estacional"  # "Estacional" | "Cargando..." | "En vivo"
        self._grid_w = 180
        self._grid_h = 90
        self._country_grid = self._build_country_grid()

    def _build_country_grid(self) -> list[int]:
        """Asigna cada celda terrestre de 2x2 grados al pais mas cercano."""
        vecs: list[tuple[float, float, float]] = []
        for c in self.countries:
            la = math.radians(c.lat)
            lo = math.radians(c.lon)
            vecs.append(
                (math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la))
            )

        aq_idx = self._by_code["AQ"]
        gl_idx = self._by_code["GL"]
        grid = [-1] * (self._grid_w * self._grid_h)

        for r in range(self._grid_h):
            lat = 90.0 - (r + 0.5) * (180.0 / self._grid_h)
            la = math.radians(lat)
            cos_la = math.cos(la)
            sin_la = math.sin(la)
            row_off = r * self._grid_w

            for col in range(self._grid_w):
                lon = -180.0 + (col + 0.5) * (360.0 / self._grid_w)
                if self.world.sample(lat, lon) == 0:
                    continue
                if lat <= -62.0:
                    grid[row_off + col] = aq_idx
                    continue
                if lat >= 59.0 and -72.0 <= lon <= -12.0:
                    grid[row_off + col] = gl_idx
                    continue

                lo = math.radians(lon)
                vx = cos_la * math.cos(lo)
                vy = cos_la * math.sin(lo)
                vz = sin_la

                best_idx = 0
                best_dot = -2.0
                for idx, (cx, cy, cz) in enumerate(vecs):
                    if idx in (aq_idx, gl_idx):
                        continue
                    dot = vx * cx + vy * cy + vz * cz
                    if dot > best_dot:
                        best_dot = dot
                        best_idx = idx
                grid[row_off + col] = best_idx

        return grid

    def country_at(self, lat_deg: float, lon_deg: float) -> CountryClimate | None:
        """Devuelve el pais correspondiente a (lat, lon) si hay tierra."""
        row = int((90.0 - lat_deg) * (self._grid_h / 180.0))
        row = max(0, min(self._grid_h - 1, row))
        col = int(((lon_deg + 180.0) % 360.0) * (self._grid_w / 360.0))
        col = min(self._grid_w - 1, col)
        idx = self._country_grid[row * self._grid_w + col]
        if idx < 0:
            return None
        with self._lock:
            return self.countries[idx]

    def nearest_country(self, lat_deg: float, lon_deg: float) -> CountryClimate:
        """Devuelve el pais en (lat, lon) o el pais mas cercano si esta sobre oceano."""
        direct = self.country_at(lat_deg, lon_deg)
        if direct is not None:
            return direct
        la = math.radians(lat_deg)
        lo = math.radians(lon_deg)
        vx = math.cos(la) * math.cos(lo)
        vy = math.cos(la) * math.sin(lo)
        vz = math.sin(la)
        best = self.countries[0]
        best_dot = -2.0
        with self._lock:
            for c in self.countries:
                cla = math.radians(c.lat)
                clo = math.radians(c.lon)
                dot = (
                    vx * math.cos(cla) * math.cos(clo)
                    + vy * math.cos(cla) * math.sin(clo)
                    + vz * math.sin(cla)
                )
                if dot > best_dot:
                    best_dot = dot
                    best = c
        return best

    def fetch_live_async(self, timeout: float = 4.5) -> None:
        """Consulta el clima real de todos los paises en segundo plano via Open-Meteo."""
        with self._lock:
            self.live_status = "Cargando..."

        def _worker() -> None:
            lats = ",".join(f"{c.lat:.2f}" for c in self.countries)
            lons = ",".join(f"{c.lon:.2f}" for c in self.countries)
            url = (
                "https://api.open-meteo.com/v1/forecast"
                f"?latitude={lats}&longitude={lons}"
                "&current=temperature_2m,weather_code,cloud_cover,wind_speed_10m"
                "&timezone=UTC"
            )
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "TermiGlobo/1.0"}
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if not isinstance(payload, list) or len(payload) != len(
                    self.countries
                ):
                    raise ValueError("Respuesta inesperada de Open-Meteo")

                with self._lock:
                    for country, item in zip(self.countries, payload):
                        cur = item.get("current", {})
                        if "temperature_2m" in cur:
                            country.temp_c = float(cur["temperature_2m"])
                        if "weather_code" in cur:
                            country.condition = wmo_to_condition(
                                int(cur["weather_code"])
                            )
                        if "cloud_cover" in cur:
                            country.cloud_cover = int(cur["cloud_cover"])
                        if "wind_speed_10m" in cur:
                            country.wind_kmh = float(cur["wind_speed_10m"])
                        country.is_live = True
                    self.live_status = "En vivo"
            except (urllib.error.URLError, TimeoutError, ValueError, OSError):
                with self._lock:
                    self.live_status = "Estacional"

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()
