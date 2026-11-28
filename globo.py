#!/usr/bin/env python3
"""Aplicacion de terminal interactiva para mostrar un globo terraqueo 3D.

Permite rotar manualmente con las flechas (o WASD/HJKL), cuenta con
auto-rotacion continua y adapta colores y efectos visuales segun el clima
de cada pais (datos estacionales integrados + actualizacion en vivo).
"""

from __future__ import annotations

import argparse
import curses
import math
import sys
import time
import unicodedata
from dataclasses import dataclass

from climate import (
    CLIMATE_LABELS,
    CONDITION_META,
    ClimateManager,
    CountryClimate,
)
from world_map import CITIES, WorldGrid

# Unicode Braille dot bit masks for a 2x4 grid:
# col 0: bits 0x01, 0x02, 0x04, 0x40
# col 1: bits 0x08, 0x10, 0x20, 0x80
BRAILLE_BITS = (
    (0x01, 0x08),
    (0x02, 0x10),
    (0x04, 0x20),
    (0x40, 0x80),
)

# 2x4 Bayer-like threshold matrix (values 0..7) for smooth dithering in Braille
BAYER_2X4 = (
    (0, 4),
    (6, 2),
    (1, 5),
    (7, 3),
)

MODES = ("braille", "blocks", "ascii")
MODE_LABELS = {
    "braille": "Braille HD",
    "blocks": "Bloques",
    "ascii": "ASCII",
}

# Mapeo aproximado de ciudades a codigo de pais para mostrar su temperatura
CITY_COUNTRY_MAP: dict[str, str] = {
    "CDMX": "MX",
    "NYC": "US",
    "Bogota": "CO",
    "Buenos Aires": "AR",
    "Sao Paulo": "BR",
    "Madrid": "ES",
    "London": "GB",
    "Cairo": "EG",
    "Nairobi": "KE",
    "Tokyo": "JP",
    "Sydney": "AU",
    "Delhi": "IN",
}


@dataclass
class GlobeState:
    """Mutable state for the 3D globe viewer."""

    lat: float = 18.0
    lon: float = -65.0
    auto_rotate: bool = True
    auto_speed: float = 28.0  # degrees per second (positive = realistic W->E spin)
    zoom: float = 1.0
    mode: str = "braille"
    show_grid: bool = True
    show_cities: bool = True
    day_night: bool = True
    climate_mode: bool = True
    show_controls: bool = False
    frame_tick: int = 0

    def clamp(self) -> None:
        self.lat = max(-85.0, min(85.0, self.lat))
        self.lon = ((self.lon + 180.0) % 360.0) - 180.0
        self.zoom = max(0.55, min(1.85, self.zoom))
        self.auto_speed = max(-180.0, min(180.0, self.auto_speed))

    def rotate(self, dlat: float, dlon: float) -> None:
        self.lat += dlat
        self.lon += dlon
        self.clamp()

    def step_auto(self, dt: float) -> None:
        self.frame_tick = (self.frame_tick + 1) % 100000
        if self.auto_rotate and dt > 0.0:
            # Subtracting lon0 spins the Earth realistically from West to East
            self.lon -= self.auto_speed * dt
            self.clamp()

    def cycle_mode(self) -> None:
        idx = MODES.index(self.mode) if self.mode in MODES else 0
        self.mode = MODES[(idx + 1) % len(MODES)]


def _is_desert_belt(lat: float, lon: float) -> bool:
    """Approximate major desert/arid regions for classic Earth coloring."""
    if 12.0 <= lat <= 33.0 and -16.0 <= lon <= 60.0:
        return True
    if 36.0 <= lat <= 46.0 and 55.0 <= lon <= 108.0:
        return True
    if -30.0 <= lat <= -18.0 and 116.0 <= lon <= 142.0:
        return True
    if 23.0 <= lat <= 36.0 and -116.0 <= lon <= -102.0:
        return True
    return False


def _is_grid_line(lat: float, lon: float, step: float = 30.0, tol: float = 1.6) -> bool:
    """Return True if (lat, lon) lies close to a latitude or longitude graticule."""
    d_lat = abs(((lat + step * 0.5) % step) - step * 0.5)
    if d_lat < tol:
        return True
    cos_lat = max(0.2, math.cos(math.radians(lat)))
    d_lon = abs(((lon + step * 0.5) % step) - step * 0.5) * cos_lat
    return d_lon < tol


def _star_hash(row: int, col: int) -> int:
    """Deterministic pseudo-random integer in 0..999 for background stars."""
    h = (row * 73856093) ^ (col * 19349663) ^ 0x5F3759DF
    h = ((h >> 16) ^ h) * 0x45D9F3B
    return abs((h >> 16) ^ h) % 1000


def _weather_anim_hit(row: int, col: int, tick: int, mod: int) -> bool:
    """Patron determinista animado para gotas de lluvia, copos de nieve o destellos."""
    h = ((row - tick) * 73856093) ^ ((col + (tick // 3)) * 19349663)
    h = ((h >> 16) ^ h) * 0x45D9F3B
    return (abs((h >> 16) ^ h) % mod) == 0


def _char_width(ch: str) -> int:
    if ord(ch) >= 0x1F300:
        return 2
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _fit_hud_line(text: str, max_cols: int) -> str:
    """Recorta y rellena con espacios segun ancho visual en columnas."""
    out: list[str] = []
    width = 0
    for ch in text:
        w = _char_width(ch)
        if width + w > max_cols:
            break
        out.append(ch)
        width += w
    if width < max_cols:
        out.append(" " * (max_cols - width))
    return "".join(out)


def project_point(
    lat_deg: float,
    lon_deg: float,
    center_lat_deg: float,
    center_lon_deg: float,
) -> tuple[float, float, float]:
    """Project world (lat, lon) onto view-space unit sphere (x_right, y_up, z_front)."""
    lat = math.radians(lat_deg)
    dlon = math.radians(lon_deg - center_lon_deg)
    lat0 = math.radians(center_lat_deg)

    cos_lat = math.cos(lat)
    x_loc = cos_lat * math.cos(dlon)
    y_loc = cos_lat * math.sin(dlon)
    z_loc = math.sin(lat)

    sin_lat0 = math.sin(lat0)
    cos_lat0 = math.cos(lat0)

    x_v = y_loc
    y_v = z_loc * cos_lat0 - x_loc * sin_lat0
    z_v = z_loc * sin_lat0 + x_loc * cos_lat0
    return x_v, y_v, z_v


def unproject_pixel(
    x_v: float,
    y_v: float,
    z_v: float,
    sin_lat0: float,
    cos_lat0: float,
    center_lon_deg: float,
) -> tuple[float, float]:
    """Map view-space unit sphere point (x_v, y_v, z_v) to world (lat_deg, lon_deg)."""
    x_loc = z_v * cos_lat0 - y_v * sin_lat0
    y_loc = x_v
    z_loc = z_v * sin_lat0 + y_v * cos_lat0
    if z_loc > 1.0:
        z_loc = 1.0
    elif z_loc < -1.0:
        z_loc = -1.0

    lat_deg = math.degrees(math.asin(z_loc))
    lon_deg = center_lon_deg + math.degrees(math.atan2(y_loc, x_loc))
    lon_deg = ((lon_deg + 180.0) % 360.0) - 180.0
    return lat_deg, lon_deg


def _pick_shaded(palette: tuple[int, ...], light: float) -> int:
    idx = int(light * len(palette))
    idx = max(0, min(len(palette) - 1, idx))
    return palette[idx]


class ColorManager:
    """Manages curses color pairs with graceful 256-color and 8-color fallbacks."""

    def __init__(self) -> None:
        self.has_color = False
        self.is_256 = False
        self.max_pairs = 1
        self._pairs: dict[tuple[int, int], int] = {}
        self._next_pair = 1
        self.default_bg = -1

    def init_curses(self) -> None:
        if not curses.has_colors():
            return
        curses.start_color()
        try:
            curses.use_default_colors()
            self.default_bg = -1
        except curses.error:
            self.default_bg = curses.COLOR_BLACK

        self.has_color = True
        self.is_256 = curses.COLORS >= 256
        self.max_pairs = max(1, curses.COLOR_PAIRS - 1)

    def pair(self, fg: int, bg: int | None = None) -> int:
        if not self.has_color:
            return 0
        if bg is None:
            bg = self.default_bg
        key = (fg, bg)
        if key in self._pairs:
            return self._pairs[key]
        if self._next_pair <= self.max_pairs:
            idx = self._next_pair
            try:
                curses.init_pair(idx, fg, bg)
                self._pairs[key] = idx
                self._next_pair += 1
                return idx
            except curses.error:
                pass
        return self._pairs.get((fg, self.default_bg), 0)

    def fg_ocean(self, light: float) -> int:
        if self.is_256:
            return _pick_shaded((17, 18, 25, 31, 39), light)
        return curses.COLOR_BLUE

    def fg_land(self, light: float, lat: float, lon: float) -> int:
        if self.is_256:
            if _is_desert_belt(lat, lon):
                return _pick_shaded((58, 94, 136, 179), light)
            return _pick_shaded((22, 28, 34, 70), light)
        return curses.COLOR_GREEN

    def fg_country_climate(
        self, light: float, country: CountryClimate, tick: int = 0
    ) -> int:
        """Elige el color del pais segun su clima, temperatura y condicion actual."""
        cond = country.condition
        temp = country.temp_c

        if not self.is_256:
            if cond == "snow" or temp <= 0.0 or country.climate == "polar":
                return curses.COLOR_WHITE
            if cond == "rain":
                return curses.COLOR_CYAN
            if cond == "storm":
                return curses.COLOR_YELLOW if (tick % 12 == 0) else curses.COLOR_MAGENTA
            if country.climate == "desert" or temp >= 30.0:
                return curses.COLOR_YELLOW
            return curses.COLOR_GREEN

        # Nieve o temperatura bajo cero -> blanco/celeste glaciar
        if cond == "snow" or temp <= 0.0:
            return _pick_shaded((240, 248, 195, 255), light)

        # Tormenta -> morado/gris tormenta con destellos amarillos breves
        if cond == "storm":
            if tick % 14 == 0:
                return 226
            return _pick_shaded((54, 60, 97, 103), light)

        # Lluvia -> verde azulado / cian humedo
        if cond == "rain":
            return _pick_shaded((23, 29, 30, 37, 44), light)

        # Nublado o niebla -> verde grisaceo / bruma
        if cond in ("cloudy", "fog"):
            return _pick_shaded((65, 102, 109, 145), light)

        # Despejado: color segun bioma y temperatura
        if temp >= 31.0:
            return _pick_shaded((94, 136, 172, 208, 214), light)
        if country.climate == "desert":
            return _pick_shaded((94, 136, 178, 215), light)
        if country.climate == "tropical":
            return _pick_shaded((22, 28, 34, 40, 46), light)
        if country.climate == "savanna":
            return _pick_shaded((58, 100, 142, 178), light)
        if country.climate == "mediterranean":
            return _pick_shaded((64, 106, 142, 149), light)
        if country.climate == "boreal":
            return _pick_shaded((22, 23, 29, 65), light)
        if country.climate == "polar":
            return _pick_shaded((195, 248, 255), light)
        # Templado
        if temp < 8.0:
            return _pick_shaded((58, 65, 101, 107), light)
        return _pick_shaded((22, 28, 34, 70), light)

    def fg_ice(self, light: float) -> int:
        if self.is_256:
            return _pick_shaded((240, 248, 255), light)
        return curses.COLOR_WHITE

    def fg_grid(self) -> int:
        return 37 if self.is_256 else curses.COLOR_CYAN

    def fg_city(self) -> int:
        return 226 if self.is_256 else curses.COLOR_YELLOW

    def fg_rim(self) -> int:
        return 75 if self.is_256 else curses.COLOR_CYAN

    def fg_star(self) -> int:
        return 240 if self.is_256 else curses.COLOR_WHITE

    def fg_hud(self) -> int:
        return 252 if self.is_256 else curses.COLOR_WHITE


class GlobeRenderer:
    """Renders the 3D Earth into character cells for curses or plain text."""

    LIGHT_DIR = (-0.48, 0.38, 0.79)

    def __init__(
        self,
        world: WorldGrid | None = None,
        climate_mgr: ClimateManager | None = None,
    ) -> None:
        self.world = world or WorldGrid(720, 360)
        self.climate = climate_mgr or ClimateManager(self.world)
        self._cached_key: tuple[int, int, str, float, int] | None = None

    @staticmethod
    def _hud_rows(state: GlobeState) -> int:
        return 3 if state.show_controls else 2
        self._braille_geom: list[
            tuple[int, int, list[tuple[int, int, float, float, float, float]]]
        ] = []
        self._cell_geom: list[tuple[int, int, float, float, float, float]] = []
        self._block_geom: list[
            tuple[
                int,
                int,
                tuple[float, float, float, float] | None,
                tuple[float, float, float, float] | None,
            ]
        ] = []

    def _compute_light(self, x: float, y: float, z: float, day_night: bool) -> float:
        lx, ly, lz = self.LIGHT_DIR
        dot = x * lx + y * ly + z * lz
        if day_night:
            return max(0.08, min(1.0, 0.10 + 0.92 * max(0.0, dot)))
        return max(0.28, min(1.0, 0.32 + 0.68 * z))

    def _build_geometry(
        self, rows: int, cols: int, mode: str, zoom: float, hud_rows: int = 2
    ) -> None:
        key = (rows, cols, mode, round(zoom, 3), hud_rows)
        if self._cached_key == key:
            return
        self._cached_key = key

        view_rows = max(4, rows - hud_rows)
        base_r = max(3.0, min(view_rows * 0.46, cols * 0.23) * zoom)

        if mode == "braille":
            dot_w = cols * 2
            dot_h = view_rows * 4
            cx = dot_w * 0.5
            cy = dot_h * 0.5
            r_dots = base_r * 4.0
            inv_r = 1.0 / r_dots

            self._braille_geom = []
            for r in range(view_rows):
                y0 = r * 4
                for c in range(cols):
                    x0 = c * 2
                    dx_min = abs((x0 + 0.5) - cx) - 1.5
                    dy_min = abs((y0 + 1.5) - cy) - 2.5
                    if dx_min * dx_min + dy_min * dy_min > (r_dots + 2.0) ** 2:
                        continue
                    dots: list[tuple[int, int, float, float, float, float]] = []
                    for dr in range(4):
                        yv = (cy - (y0 + dr + 0.5)) * inv_r
                        for dc in range(2):
                            xv = ((x0 + dc + 0.5) - cx) * inv_r
                            r2 = xv * xv + yv * yv
                            if r2 <= 1.0:
                                zv = math.sqrt(1.0 - r2)
                                dots.append((dr, dc, xv, yv, zv, r2))
                    if dots:
                        self._braille_geom.append((r, c, dots))

        elif mode == "blocks":
            sub_h = view_rows * 2
            cx = cols * 0.5
            cy = sub_h * 0.5
            r_sub = base_r * 2.0
            inv_r = 1.0 / r_sub

            self._block_geom = []
            for r in range(view_rows):
                for c in range(cols):
                    xv = (c + 0.5 - cx) * inv_r
                    yv_top = (cy - (r * 2 + 0.5)) * inv_r
                    yv_bot = (cy - (r * 2 + 1.5)) * inv_r
                    r2_top = xv * xv + yv_top * yv_top
                    r2_bot = xv * xv + yv_bot * yv_bot
                    top = (
                        (xv, yv_top, math.sqrt(1.0 - r2_top), r2_top)
                        if r2_top <= 1.0
                        else None
                    )
                    bot = (
                        (xv, yv_bot, math.sqrt(1.0 - r2_bot), r2_bot)
                        if r2_bot <= 1.0
                        else None
                    )
                    if top is not None or bot is not None:
                        self._block_geom.append((r, c, top, bot))

        else:  # ascii
            cx = cols * 0.5
            cy = view_rows * 0.5
            ry = base_r
            rx = base_r * 2.0
            inv_rx = 1.0 / rx
            inv_ry = 1.0 / ry

            self._cell_geom = []
            for r in range(view_rows):
                yv = (cy - (r + 0.5)) * inv_ry
                for c in range(cols):
                    xv = (c + 0.5 - cx) * inv_rx
                    r2 = xv * xv + yv * yv
                    if r2 <= 1.0:
                        zv = math.sqrt(1.0 - r2)
                        self._cell_geom.append((r, c, xv, yv, zv, r2))

    def _visible_cities(
        self, state: GlobeState, rows: int, cols: int
    ) -> list[tuple[int, int, str]]:
        if not state.show_cities:
            return []
        view_rows = max(4, rows - self._hud_rows(state))
        base_r = max(3.0, min(view_rows * 0.46, cols * 0.23) * state.zoom)
        cx = cols * 0.5
        cy = view_rows * 0.5
        by_code = {c.code: c for c in self.climate.countries}
        visible: list[tuple[int, int, str]] = []
        for name, clat, clon in CITIES:
            xv, yv, zv = project_point(clat, clon, state.lat, state.lon)
            if zv < 0.22:
                continue
            col = int(round(cx + xv * base_r * 2.0 - 0.5))
            row = int(round(cy - yv * base_r - 0.5))
            if 0 <= row < view_rows and 1 <= col < cols - 2:
                label = name
                if state.climate_mode:
                    code = CITY_COUNTRY_MAP.get(name)
                    if code and code in by_code:
                        cc = by_code[code]
                        _, icon = CONDITION_META.get(cc.condition, ("", ""))
                        label = f"{name} {cc.temp_c:.0f}°{icon}"
                visible.append((row, col, label))
        return visible

    def render_snapshot(
        self, state: GlobeState, rows: int = 36, cols: int = 90
    ) -> list[str]:
        """Render a plain-text frame (useful for --snapshot and automated tests)."""
        hud_rows = self._hud_rows(state)
        self._build_geometry(rows, cols, state.mode, state.zoom, hud_rows)
        view_rows = max(4, rows - hud_rows)
        grid = [[" "] * cols for _ in range(view_rows)]

        for r in range(view_rows):
            for c in range(cols):
                h = _star_hash(r, c)
                if h < 4:
                    grid[r][c] = "."
                elif h == 4:
                    grid[r][c] = "*"

        lat0_r = math.radians(state.lat)
        sin_lat0 = math.sin(lat0_r)
        cos_lat0 = math.cos(lat0_r)

        if state.mode == "braille":
            for r, c, dots in self._braille_geom:
                mask = 0
                for dr, dc, xv, yv, zv, r2 in dots:
                    lat, lon = unproject_pixel(
                        xv, yv, zv, sin_lat0, cos_lat0, state.lon
                    )
                    surf = self.world.sample(lat, lon)
                    light = self._compute_light(xv, yv, zv, state.day_night)
                    on_grid = state.show_grid and _is_grid_line(lat, lon)
                    if r2 > 0.965:
                        mask |= BRAILLE_BITS[dr][dc]
                    elif surf in (1, 2):
                        country = (
                            self.climate.country_at(lat, lon)
                            if state.climate_mode
                            else None
                        )
                        thresh = BAYER_2X4[dr][dc] / 8.0
                        if country and country.condition in ("cloudy", "fog"):
                            if (dr + dc) % 2 == 0 or light > thresh * 0.9:
                                mask |= BRAILLE_BITS[dr][dc]
                        elif country and country.condition == "rain":
                            if _weather_anim_hit(
                                r * 4 + dr, c * 2 + dc, state.frame_tick, 3
                            ) or light > thresh * 0.85:
                                mask |= BRAILLE_BITS[dr][dc]
                        elif light > thresh * 0.80 or on_grid:
                            mask |= BRAILLE_BITS[dr][dc]
                    else:
                        if on_grid or (BAYER_2X4[dr][dc] in (0, 3) and light > 0.35):
                            mask |= BRAILLE_BITS[dr][dc]
                grid[r][c] = chr(0x2800 + mask) if mask else " "

        elif state.mode == "blocks":
            for r, c, top, bot in self._block_geom:
                ch = " "
                if top is not None and bot is not None:
                    lat_t, lon_t = unproject_pixel(
                        top[0], top[1], top[2], sin_lat0, cos_lat0, state.lon
                    )
                    lat_b, lon_b = unproject_pixel(
                        bot[0], bot[1], bot[2], sin_lat0, cos_lat0, state.lon
                    )
                    st = self.world.sample(lat_t, lon_t)
                    sb = self.world.sample(lat_b, lon_b)
                    if st and sb:
                        ch = "█"
                    elif st:
                        ch = "▀"
                    elif sb:
                        ch = "▄"
                    else:
                        ch = "░"
                elif top is not None:
                    ch = "▀"
                elif bot is not None:
                    ch = "▄"
                grid[r][c] = ch

        else:  # ascii
            ocean_ramp = ".,~-"
            land_ramp = ":+*#@"
            ice_ramp = "=*%M"
            for r, c, xv, yv, zv, _ in self._cell_geom:
                lat, lon = unproject_pixel(xv, yv, zv, sin_lat0, cos_lat0, state.lon)
                surf = self.world.sample(lat, lon)
                light = self._compute_light(xv, yv, zv, state.day_night)
                if state.show_grid and _is_grid_line(lat, lon):
                    grid[r][c] = "+" if abs(lat) < 2.0 else "·"
                elif surf in (1, 2):
                    country = (
                        self.climate.country_at(lat, lon)
                        if state.climate_mode
                        else None
                    )
                    if country and country.condition == "rain":
                        grid[r][c] = "/" if _weather_anim_hit(r, c, state.frame_tick, 2) else ":"
                    elif country and (country.condition == "snow" or country.temp_c <= 0.0):
                        grid[r][c] = "*" if _weather_anim_hit(r, c, state.frame_tick, 3) else "="
                    elif country and country.condition == "storm":
                        grid[r][c] = "⚡" if _weather_anim_hit(r, c, state.frame_tick, 7) else "%"
                    elif surf == 2:
                        idx = min(len(ice_ramp) - 1, int(light * len(ice_ramp)))
                        grid[r][c] = ice_ramp[idx]
                    else:
                        idx = min(len(land_ramp) - 1, int(light * len(land_ramp)))
                        grid[r][c] = land_ramp[idx]
                else:
                    idx = min(len(ocean_ramp) - 1, int(light * len(ocean_ramp)))
                    grid[r][c] = ocean_ramp[idx]

        for r, c, name in self._visible_cities(state, rows, cols):
            grid[r][c] = "◆"
            for i, ch in enumerate(name):
                if c + 2 + i < cols:
                    grid[r][c + 2 + i] = ch

        return ["".join(row) for row in grid]

    def draw_curses(
        self, stdscr: curses.window, state: GlobeState, colors: ColorManager
    ) -> None:
        """Render the globe and HUD directly to the curses window."""
        rows, cols = stdscr.getmaxyx()
        if rows < 9 or cols < 26:
            stdscr.erase()
            try:
                stdscr.addstr(0, 0, "Terminal muy pequeña"[: max(0, cols - 1)])
            except curses.error:
                pass
            stdscr.refresh()
            return

        hud_rows = self._hud_rows(state)
        self._build_geometry(rows, cols, state.mode, state.zoom, hud_rows)
        view_rows = rows - hud_rows
        stdscr.erase()

        # Background stars
        star_attr = curses.color_pair(colors.pair(colors.fg_star())) | curses.A_DIM
        for r in range(view_rows):
            for c in range(cols - 1):
                h = _star_hash(r, c)
                if h < 4:
                    try:
                        stdscr.addch(r, c, ".", star_attr)
                    except curses.error:
                        pass
                elif h == 4:
                    try:
                        stdscr.addch(r, c, "*", star_attr)
                    except curses.error:
                        pass

        lat0_r = math.radians(state.lat)
        sin_lat0 = math.sin(lat0_r)
        cos_lat0 = math.cos(lat0_r)

        if state.mode == "braille":
            for r, c, dots in self._braille_geom:
                if c >= cols - 1:
                    continue
                mask = 0
                land_count = 0
                ice_count = 0
                ocean_count = 0
                grid_count = 0
                rim_hit = False
                light_sum = 0.0
                sample_lat = 0.0
                sample_lon = 0.0
                sample_country: CountryClimate | None = None

                for dr, dc, xv, yv, zv, r2 in dots:
                    lat, lon = unproject_pixel(
                        xv, yv, zv, sin_lat0, cos_lat0, state.lon
                    )
                    surf = self.world.sample(lat, lon)
                    light = self._compute_light(xv, yv, zv, state.day_night)
                    light_sum += light
                    on_grid = state.show_grid and _is_grid_line(lat, lon)

                    if r2 > 0.968:
                        rim_hit = True
                        mask |= BRAILLE_BITS[dr][dc]
                    elif surf in (1, 2):
                        if surf == 2:
                            ice_count += 1
                        else:
                            land_count += 1
                        sample_lat, sample_lon = lat, lon
                        country = (
                            self.climate.country_at(lat, lon)
                            if state.climate_mode
                            else None
                        )
                        if country is not None:
                            sample_country = country

                        thresh = BAYER_2X4[dr][dc] / 8.0
                        if country and country.condition == "rain":
                            if (
                                light > thresh * 0.80
                                or _weather_anim_hit(
                                    r * 4 + dr, c * 2 + dc, state.frame_tick, 3
                                )
                                or on_grid
                            ):
                                mask |= BRAILLE_BITS[dr][dc]
                        elif country and (
                            country.condition == "snow" or country.temp_c <= 0.0
                        ):
                            if (
                                light > thresh * 0.65
                                or _weather_anim_hit(
                                    r * 4 + dr, c * 2 + dc, state.frame_tick, 4
                                )
                                or on_grid
                            ):
                                mask |= BRAILLE_BITS[dr][dc]
                        elif country and country.condition in ("cloudy", "fog"):
                            if (dr + dc) % 2 == 0 or light > thresh * 0.85 or on_grid:
                                mask |= BRAILLE_BITS[dr][dc]
                        elif light > thresh * 0.72 or on_grid:
                            mask |= BRAILLE_BITS[dr][dc]
                    else:
                        ocean_count += 1
                        if on_grid:
                            grid_count += 1
                            mask |= BRAILLE_BITS[dr][dc]
                        elif light > 0.30 and BAYER_2X4[dr][dc] in (0, 3):
                            mask |= BRAILLE_BITS[dr][dc]

                avg_light = light_sum / len(dots)
                if rim_hit and land_count == 0 and ice_count == 0:
                    fg = colors.fg_rim()
                elif (land_count > 0 or ice_count > 0) and sample_country is not None:
                    fg = colors.fg_country_climate(
                        avg_light, sample_country, state.frame_tick
                    )
                elif ice_count > 0 and ice_count >= land_count:
                    fg = colors.fg_ice(avg_light)
                elif land_count > 0:
                    fg = colors.fg_land(avg_light, sample_lat, sample_lon)
                elif grid_count > 0 and ocean_count >= grid_count:
                    fg = colors.fg_grid()
                else:
                    fg = colors.fg_ocean(avg_light)

                ch = chr(0x2800 + mask) if mask else " "
                attr = curses.color_pair(colors.pair(fg))
                if avg_light > 0.78 and (land_count > 0 or ice_count > 0):
                    attr |= curses.A_BOLD
                try:
                    stdscr.addstr(r, c, ch, attr)
                except curses.error:
                    pass

        elif state.mode == "blocks":

            def sample_fg(pt: tuple[float, float, float, float]) -> int:
                xv, yv, zv, r2 = pt
                lat, lon = unproject_pixel(xv, yv, zv, sin_lat0, cos_lat0, state.lon)
                surf = self.world.sample(lat, lon)
                light = self._compute_light(xv, yv, zv, state.day_night)
                if r2 > 0.968:
                    return colors.fg_rim()
                if state.show_grid and _is_grid_line(lat, lon):
                    return colors.fg_grid()
                if surf in (1, 2) and state.climate_mode:
                    country = self.climate.country_at(lat, lon)
                    if country is not None:
                        return colors.fg_country_climate(
                            light, country, state.frame_tick
                        )
                if surf == 2:
                    return colors.fg_ice(light)
                if surf == 1:
                    return colors.fg_land(light, lat, lon)
                return colors.fg_ocean(light)

            for r, c, top, bot in self._block_geom:
                if c >= cols - 1:
                    continue
                if top is not None and bot is not None:
                    fg_t = sample_fg(top)
                    fg_b = sample_fg(bot)
                    if fg_t == fg_b:
                        attr = curses.color_pair(colors.pair(fg_t))
                        ch = "█"
                    else:
                        attr = curses.color_pair(colors.pair(fg_t, fg_b))
                        ch = "▀"
                elif top is not None:
                    attr = curses.color_pair(colors.pair(sample_fg(top)))
                    ch = "▀"
                else:
                    assert bot is not None
                    attr = curses.color_pair(colors.pair(sample_fg(bot)))
                    ch = "▄"
                try:
                    stdscr.addstr(r, c, ch, attr)
                except curses.error:
                    pass

        else:  # ascii
            ocean_ramp = ".,~-"
            land_ramp = ":+*#@"
            ice_ramp = "=*%M"
            for r, c, xv, yv, zv, r2 in self._cell_geom:
                if c >= cols - 1:
                    continue
                lat, lon = unproject_pixel(xv, yv, zv, sin_lat0, cos_lat0, state.lon)
                surf = self.world.sample(lat, lon)
                light = self._compute_light(xv, yv, zv, state.day_night)
                on_grid = state.show_grid and _is_grid_line(lat, lon)
                if r2 > 0.965:
                    ch = "o"
                    fg = colors.fg_rim()
                elif on_grid:
                    ch = "+" if abs(lat) < 2.0 else "·"
                    fg = colors.fg_grid()
                elif surf in (1, 2):
                    country = (
                        self.climate.country_at(lat, lon)
                        if state.climate_mode
                        else None
                    )
                    if country is not None:
                        fg = colors.fg_country_climate(
                            light, country, state.frame_tick
                        )
                        if country.condition == "rain":
                            ch = "/" if _weather_anim_hit(r, c, state.frame_tick, 2) else ":"
                        elif country.condition == "snow" or country.temp_c <= 0.0:
                            ch = "*" if _weather_anim_hit(r, c, state.frame_tick, 3) else "="
                        elif country.condition == "storm":
                            ch = "!" if _weather_anim_hit(r, c, state.frame_tick, 6) else "%"
                        elif country.condition in ("cloudy", "fog"):
                            ch = "~" if _weather_anim_hit(r, c, state.frame_tick, 3) else "+"
                        else:
                            ch = land_ramp[
                                min(len(land_ramp) - 1, int(light * len(land_ramp)))
                            ]
                    elif surf == 2:
                        ch = ice_ramp[
                            min(len(ice_ramp) - 1, int(light * len(ice_ramp)))
                        ]
                        fg = colors.fg_ice(light)
                    else:
                        ch = land_ramp[
                            min(len(land_ramp) - 1, int(light * len(land_ramp)))
                        ]
                        fg = colors.fg_land(light, lat, lon)
                else:
                    ch = ocean_ramp[
                        min(len(ocean_ramp) - 1, int(light * len(ocean_ramp)))
                    ]
                    fg = colors.fg_ocean(light)
                attr = curses.color_pair(colors.pair(fg))
                if light > 0.78:
                    attr |= curses.A_BOLD
                try:
                    stdscr.addstr(r, c, ch, attr)
                except curses.error:
                    pass

        # Overlay visible cities
        city_attr = curses.color_pair(colors.pair(colors.fg_city())) | curses.A_BOLD
        for r, c, name in self._visible_cities(state, rows, cols):
            try:
                stdscr.addstr(r, c, "◆", city_attr)
                if c + 2 + len(name) < cols - 1:
                    stdscr.addstr(r, c + 2, name, city_attr)
            except curses.error:
                pass

        # HUD status lines at the bottom
        hud_attr = curses.color_pair(colors.pair(colors.fg_hud()))
        focus_country = self.climate.country_at(state.lat, state.lon)
        if focus_country is None:
            near = self.climate.nearest_country(state.lat, state.lon)
            cond_txt, cond_icon = CONDITION_META.get(near.condition, ("Despejado", "☀"))
            clim_txt = CLIMATE_LABELS.get(near.climate, near.climate)
            focus_str = (
                f"Océano (cerca de {near.name}: {near.temp_c:+.1f}°C {cond_icon} {cond_txt}, {clim_txt})"
            )
        else:
            cond_txt, cond_icon = CONDITION_META.get(
                focus_country.condition, ("Despejado", "☀")
            )
            clim_txt = CLIMATE_LABELS.get(
                focus_country.climate, focus_country.climate
            )
            focus_str = (
                f"{focus_country.name} ({clim_txt}) | "
                f"{focus_country.temp_c:+.1f}°C {cond_icon} {cond_txt} | "
                f"Nubes {focus_country.cloud_cover}%"
            )

        lat_hemi = "N" if state.lat >= 0 else "S"
        lon_hemi = "E" if state.lon >= 0 else "O"
        auto_txt = (
            f"▶ Auto ({state.auto_speed:+.0f}°/s)"
            if state.auto_rotate
            else "⏸ Pausado"
        )
        mode_txt = MODE_LABELS.get(state.mode, state.mode)
        climate_badge = (
            f"Clima: {self.climate.live_status}"
            if state.climate_mode
            else "Clima: Clásico"
        )

        line_climate = f" 🌦 En foco: {focus_str} | {climate_badge}"
        line_status = (
            f" 🌐 Lat: {abs(state.lat):5.1f}°{lat_hemi}  "
            f"Lon: {abs(state.lon):6.1f}°{lon_hemi} | {auto_txt} | "
            f"Modo: {mode_txt} | Zoom: {state.zoom:.2f}x"
        )
        line_help = (
            " Flechas/WASD: Mover | Espacio: Auto | ,/.: Vel | +/-: Zoom | "
            "v: Clima | t: Actualizar | m: Modo | g: Red | c: Ciudades | n: Sombra | "
            "r: Reset | i: Ocultar | Ctrl+Esc/q: Salir"
        )
        try:
            climate_row = rows - 3 if state.show_controls else rows - 2
            status_row = rows - 2 if state.show_controls else rows - 1
            stdscr.addstr(
                climate_row,
                0,
                _fit_hud_line(line_climate, cols - 1),
                curses.color_pair(colors.pair(colors.fg_city())) | curses.A_BOLD,
            )
            stdscr.addstr(
                status_row,
                0,
                _fit_hud_line(line_status, cols - 1),
                hud_attr | curses.A_BOLD,
            )
            if state.show_controls:
                stdscr.addstr(
                    rows - 1,
                    0,
                    _fit_hud_line(line_help, cols - 1),
                    hud_attr | curses.A_DIM,
                )
        except curses.error:
            pass

        stdscr.refresh()


def handle_key(
    key: int, state: GlobeState, climate_mgr: ClimateManager | None = None
) -> bool:
    """Apply a keypress to `state`. Returns False if the user wants to quit."""
    if key == -1:
        return True

    step = 6.0 / max(0.7, state.zoom)

    if key in (ord("q"), ord("Q"), 27, 3):  # q, Esc / Ctrl+Esc, Ctrl+C
        return False
    if key in (curses.KEY_LEFT, ord("a"), ord("A"), ord("h"), ord("H")):
        state.rotate(0.0, -step)
    elif key in (curses.KEY_RIGHT, ord("d"), ord("D"), ord("l"), ord("L")):
        state.rotate(0.0, step)
    elif key in (curses.KEY_UP, ord("w"), ord("W"), ord("k"), ord("K")):
        state.rotate(step, 0.0)
    elif key in (curses.KEY_DOWN, ord("s"), ord("S"), ord("j"), ord("J")):
        state.rotate(-step, 0.0)
    elif key in (ord(" "), ord("p"), ord("P")):
        state.auto_rotate = not state.auto_rotate
    elif key in (ord("f"), ord("F")):
        state.auto_speed = -state.auto_speed
    elif key in (ord("."), ord(">")):
        sign = 1.0 if state.auto_speed >= 0 else -1.0
        state.auto_speed = sign * min(180.0, abs(state.auto_speed) + 8.0)
        state.auto_rotate = True
    elif key in (ord(","), ord("<")):
        sign = 1.0 if state.auto_speed >= 0 else -1.0
        state.auto_speed = sign * max(4.0, abs(state.auto_speed) - 8.0)
    elif key in (ord("+"), ord("=")):
        state.zoom += 0.1
        state.clamp()
    elif key in (ord("-"), ord("_")):
        state.zoom -= 0.1
        state.clamp()
    elif key in (ord("m"), ord("M")):
        state.cycle_mode()
    elif key in (ord("g"), ord("G")):
        state.show_grid = not state.show_grid
    elif key in (ord("c"), ord("C")):
        state.show_cities = not state.show_cities
    elif key in (ord("n"), ord("N")):
        state.day_night = not state.day_night
    elif key in (ord("v"), ord("V")):
        state.climate_mode = not state.climate_mode
    elif key in (ord("i"), ord("I")):
        state.show_controls = not state.show_controls
    elif key in (ord("t"), ord("T")):
        if climate_mgr is not None:
            climate_mgr.fetch_live_async()
    elif key in (ord("r"), ord("R"), ord("0")):
        state.lat = 18.0
        state.lon = -65.0
        state.zoom = 1.0
        state.auto_speed = 28.0
        state.auto_rotate = True
    return True


def _read_curses_key(stdscr: curses.window) -> int:
    """Lee una tecla de curses y decodifica secuencias CSI/SS3 y Ctrl+Esc."""
    key = stdscr.getch()
    if key != 27:
        return key

    nxt = stdscr.getch()
    if nxt == -1:
        time.sleep(0.01)
        nxt = stdscr.getch()
    if nxt == -1:
        return 27  # Esc / Ctrl+Esc en terminales estandar

    if nxt == ord("O"):
        ch = stdscr.getch()
        return {
            ord("A"): curses.KEY_UP,
            ord("B"): curses.KEY_DOWN,
            ord("C"): curses.KEY_RIGHT,
            ord("D"): curses.KEY_LEFT,
        }.get(ch, -1)

    if nxt == ord("["):
        buf = [nxt]
        while len(buf) < 20:
            ch = stdscr.getch()
            if ch == -1:
                time.sleep(0.005)
                ch = stdscr.getch()
                if ch == -1:
                    break
            buf.append(ch)
            if 0x40 <= ch <= 0x7E:
                break
        seq = bytes(buf).decode("ascii", "ignore")
        if seq == "[A":
            return curses.KEY_UP
        if seq == "[B":
            return curses.KEY_DOWN
        if seq == "[C":
            return curses.KEY_RIGHT
        if seq == "[D":
            return curses.KEY_LEFT
        if seq in ("[27;5u", "[27;5~", "[27;5;27~", "[27;6u"):
            return 27  # Ctrl+Esc (CSI u / modifyOtherKeys)
        return -1

    return -1


def _run_curses(
    stdscr: curses.window, initial_state: GlobeState, fetch_live: bool
) -> None:
    try:
        curses.set_escdelay(25)
    except (curses.error, AttributeError):
        pass
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    stdscr.nodelay(True)
    stdscr.keypad(True)

    colors = ColorManager()
    colors.init_curses()

    renderer = GlobeRenderer()
    if fetch_live and initial_state.climate_mode:
        renderer.climate.fetch_live_async()

    last_time = time.monotonic()
    target_dt = 1.0 / 30.0

    running = True
    while running:
        now = time.monotonic()
        dt = now - last_time
        last_time = now

        while True:
            key = _read_curses_key(stdscr)
            if key == -1:
                break
            if key == curses.KEY_RESIZE:
                renderer._cached_key = None
                continue
            if not handle_key(key, initial_state, renderer.climate):
                while stdscr.getch() != -1:
                    pass
                running = False
                break

        if not running:
            break

        initial_state.step_auto(dt)
        renderer.draw_curses(stdscr, initial_state, colors)

        elapsed = time.monotonic() - now
        sleep_time = target_dt - elapsed
        if sleep_time > 0.002:
            time.sleep(sleep_time)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Globo terraqueo 3D interactivo en la terminal con clima por pais."
    )
    parser.add_argument(
        "--mode",
        choices=MODES,
        default="braille",
        help="Modo de renderizado (por defecto: braille).",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=28.0,
        help="Velocidad de auto-rotacion en grados/seg (por defecto: 28).",
    )
    parser.add_argument(
        "--no-auto",
        action="store_true",
        help="Iniciar con la auto-rotacion pausada.",
    )
    parser.add_argument(
        "--lat",
        type=float,
        default=18.0,
        help="Latitud inicial en grados [-85, 85].",
    )
    parser.add_argument(
        "--lon",
        type=float,
        default=-65.0,
        help="Longitud inicial en grados [-180, 180].",
    )
    parser.add_argument(
        "--zoom",
        type=float,
        default=1.0,
        help="Zoom inicial [0.55, 1.85].",
    )
    parser.add_argument(
        "--no-grid",
        action="store_true",
        help="Ocultar la cuadricula de meridianos y paralelos.",
    )
    parser.add_argument(
        "--no-cities",
        action="store_true",
        help="Ocultar los marcadores de ciudades.",
    )
    parser.add_argument(
        "--no-shadow",
        action="store_true",
        help="Desactivar sombra dia/noche.",
    )
    parser.add_argument(
        "--no-climate",
        action="store_true",
        help="Desactivar colores y efectos por clima de cada pais.",
    )
    parser.add_argument(
        "--no-live",
        action="store_true",
        help="Usar solo el modelo climatico estacional sin consultar Open-Meteo.",
    )
    parser.add_argument(
        "--show-controls",
        action="store_true",
        help="Mostrar la barra de controles desde el inicio.",
    )
    parser.add_argument(
        "--snapshot",
        action="store_true",
        help="Imprimir un cuadro estatico en texto plano y salir.",
    )
    parser.add_argument(
        "--rows",
        type=int,
        default=34,
        help="Filas para --snapshot (por defecto: 34).",
    )
    parser.add_argument(
        "--cols",
        type=int,
        default=84,
        help="Columnas para --snapshot (por defecto: 84).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    state = GlobeState(
        lat=args.lat,
        lon=args.lon,
        auto_rotate=not args.no_auto,
        auto_speed=args.speed,
        zoom=args.zoom,
        mode=args.mode,
        show_grid=not args.no_grid,
        show_cities=not args.no_cities,
        day_night=not args.no_shadow,
        climate_mode=not args.no_climate,
        show_controls=args.show_controls,
    )
    state.clamp()

    if args.snapshot:
        renderer = GlobeRenderer()
        for line in renderer.render_snapshot(state, rows=args.rows, cols=args.cols):
            print(line)
        return 0

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print(
            "Error: se requiere una terminal interactiva (TTY). "
            "Usa --snapshot para una vista estatica.",
            file=sys.stderr,
        )
        return 1

    try:
        curses.wrapper(_run_curses, state, not args.no_live)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
