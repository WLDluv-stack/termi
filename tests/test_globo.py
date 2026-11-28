"""Automated tests for world map, climate per country, 3D projection, and PTY execution."""

from __future__ import annotations

import curses
import fcntl
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time
import unittest

from climate import ClimateManager, wmo_to_condition
from globo import (
    ColorManager,
    GlobeRenderer,
    GlobeState,
    handle_key,
    project_point,
    unproject_pixel,
)
from world_map import WorldGrid


class WorldGridTests(unittest.TestCase):
    def setUp(self) -> None:
        self.grid = WorldGrid(360, 180)

    def test_known_land_and_ocean_points(self) -> None:
        self.assertEqual(self.grid.sample(20.0, -99.0), 1)
        self.assertEqual(self.grid.sample(-10.0, -55.0), 1)
        self.assertEqual(self.grid.sample(20.0, 15.0), 1)
        self.assertEqual(self.grid.sample(-25.0, 134.0), 1)
        self.assertEqual(self.grid.sample(0.0, -140.0), 0)
        self.assertEqual(self.grid.sample(-85.0, 0.0), 2)


class ClimateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.world = WorldGrid(360, 180)
        self.climate = ClimateManager(self.world, month=11)

    def test_country_lookup_matches_continents(self) -> None:
        mx = self.climate.country_at(20.0, -99.0)
        self.assertIsNotNone(mx)
        assert mx is not None
        self.assertEqual(mx.code, "MX")

        es = self.climate.country_at(40.4, -3.7)
        self.assertIsNotNone(es)
        assert es is not None
        self.assertEqual(es.code, "ES")

        eg = self.climate.country_at(26.8, 30.8)
        self.assertIsNotNone(eg)
        assert eg is not None
        self.assertEqual(eg.code, "EG")
        self.assertEqual(eg.climate, "desert")

        # Ocean returns None for country_at, but nearest_country succeeds
        self.assertIsNone(self.climate.country_at(0.0, -140.0))
        self.assertIsNotNone(self.climate.nearest_country(0.0, -140.0))

    def test_wmo_codes_and_color_changes_by_weather(self) -> None:
        self.assertEqual(wmo_to_condition(0), "clear")
        self.assertEqual(wmo_to_condition(3), "cloudy")
        self.assertEqual(wmo_to_condition(63), "rain")
        self.assertEqual(wmo_to_condition(75), "snow")
        self.assertEqual(wmo_to_condition(95), "storm")

        colors = ColorManager()
        colors.has_color = True
        colors.is_256 = True

        mx = self.climate.country_at(20.0, -99.0)
        assert mx is not None
        mx.condition = "clear"
        mx.temp_c = 25.0
        clear_color = colors.fg_country_climate(0.8, mx)

        mx.condition = "rain"
        rain_color = colors.fg_country_climate(0.8, mx)

        mx.condition = "snow"
        mx.temp_c = -3.0
        snow_color = colors.fg_country_climate(0.8, mx)

        self.assertNotEqual(clear_color, rain_color)
        self.assertNotEqual(rain_color, snow_color)
        self.assertNotEqual(clear_color, snow_color)


class ProjectionAndStateTests(unittest.TestCase):
    def test_project_unproject_roundtrip(self) -> None:
        import math

        lat0, lon0 = 25.0, -45.0
        xv, yv, zv = project_point(lat0, lon0, lat0, lon0)
        self.assertAlmostEqual(xv, 0.0, places=6)
        self.assertAlmostEqual(yv, 0.0, places=6)
        self.assertAlmostEqual(zv, 1.0, places=6)

        lat_out, lon_out = unproject_pixel(
            xv, yv, zv, math.sin(math.radians(lat0)), math.cos(math.radians(lat0)), lon0
        )
        self.assertAlmostEqual(lat_out, lat0, places=5)
        self.assertAlmostEqual(lon_out, lon0, places=5)

    def test_auto_rotation_moves_globe(self) -> None:
        state = GlobeState(lat=10.0, lon=0.0, auto_rotate=True, auto_speed=30.0)
        state.step_auto(1.0)
        self.assertAlmostEqual(state.lon, -30.0, places=5)

        state.auto_rotate = False
        state.step_auto(2.0)
        self.assertAlmostEqual(state.lon, -30.0, places=5)

    def test_arrow_keys_and_climate_toggle(self) -> None:
        state = GlobeState(lat=0.0, lon=0.0, auto_rotate=True, climate_mode=True)
        self.assertTrue(handle_key(curses.KEY_RIGHT, state))
        self.assertGreater(state.lon, 0.0)
        lon_after_right = state.lon

        self.assertTrue(handle_key(curses.KEY_LEFT, state))
        self.assertLess(state.lon, lon_after_right)

        self.assertTrue(handle_key(curses.KEY_UP, state))
        self.assertGreater(state.lat, 0.0)

        self.assertTrue(handle_key(curses.KEY_DOWN, state))
        self.assertAlmostEqual(state.lat, 0.0, places=5)

        # Space toggles auto-rotation
        self.assertTrue(handle_key(ord(" "), state))
        self.assertFalse(state.auto_rotate)

        # 'v' toggles climate mode
        self.assertTrue(handle_key(ord("v"), state))
        self.assertFalse(state.climate_mode)
        self.assertTrue(handle_key(ord("v"), state))
        self.assertTrue(state.climate_mode)

        # Controls hidden by default, 'i' toggles visibility
        self.assertFalse(state.show_controls)
        self.assertTrue(handle_key(ord("i"), state))
        self.assertTrue(state.show_controls)
        self.assertTrue(handle_key(ord("i"), state))
        self.assertFalse(state.show_controls)

        # Mode cycles braille -> blocks -> ascii -> braille
        self.assertEqual(state.mode, "braille")
        handle_key(ord("m"), state)
        self.assertEqual(state.mode, "blocks")
        handle_key(ord("m"), state)
        self.assertEqual(state.mode, "ascii")
        handle_key(ord("m"), state)
        self.assertEqual(state.mode, "braille")

        self.assertFalse(handle_key(ord("q"), state))
        self.assertFalse(handle_key(27, state))


class RendererTests(unittest.TestCase):
    def test_snapshot_all_modes_with_climate(self) -> None:
        world = WorldGrid(360, 180)
        renderer = GlobeRenderer(world, ClimateManager(world, month=11))
        for mode in ("braille", "blocks", "ascii"):
            state = GlobeState(mode=mode, climate_mode=True)
            lines = renderer.render_snapshot(state, rows=24, cols=60)
            self.assertEqual(len(lines), 22)
            self.assertTrue(all(len(line) == 60 for line in lines))
            joined = "\n".join(lines)
            self.assertGreater(len(joined.strip()), 50)

            state_ctrl = GlobeState(mode=mode, climate_mode=True, show_controls=True)
            lines_ctrl = renderer.render_snapshot(state_ctrl, rows=24, cols=60)
            self.assertEqual(len(lines_ctrl), 21)

    def test_pty_interactive_run_with_arrows_and_ctrl_esc(self) -> None:
        for quit_seq in (b"q", b"\x1b[27;5u", b"\x1b"):
            master_fd, slave_fd = pty.openpty()
            fcntl.ioctl(
                slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 28, 90, 0, 0)
            )
            env = os.environ.copy()
            env["TERM"] = "xterm-256color"
            proc = subprocess.Popen(
                [sys.executable, "globo.py", "--no-live"],
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                close_fds=True,
            )
            os.close(slave_fd)

            output_before_i = bytearray()
            output_after_i = bytearray()

            def _drain(buf: bytearray) -> None:
                while True:
                    rlist, _, _ = select.select([master_fd], [], [], 0.02)
                    if master_fd not in rlist:
                        break
                    try:
                        chunk = os.read(master_fd, 4096)
                        if not chunk:
                            break
                        buf.extend(chunk)
                    except OSError:
                        break

            try:
                # Wait for initial curses frame before sending keys
                start = time.monotonic()
                while time.monotonic() - start < 4.0:
                    _drain(output_before_i)
                    if "En foco:" in output_before_i.decode("utf-8", errors="ignore"):
                        break
                    time.sleep(0.05)

                before_text = output_before_i.decode("utf-8", errors="ignore")
                self.assertIn("En foco:", before_text)
                self.assertNotIn("Flechas/WASD: Mover", before_text)

                os.write(master_fd, b"\x1b[C\x1b[A\x1b[D")
                time.sleep(0.10)
                _drain(output_before_i)
                self.assertNotIn(
                    "Flechas/WASD: Mover",
                    output_before_i.decode("utf-8", errors="ignore"),
                )

                # Press 'i' to reveal controls and wait for updated frame
                os.write(master_fd, b"i")
                wait_i = time.monotonic()
                while time.monotonic() - wait_i < 2.0:
                    _drain(output_after_i)
                    if "Flechas/WASD: Mover" in output_after_i.decode(
                        "utf-8", errors="ignore"
                    ):
                        break
                    time.sleep(0.05)

                self.assertIn(
                    "Flechas/WASD: Mover",
                    output_after_i.decode("utf-8", errors="ignore"),
                )

                os.write(master_fd, quit_seq)

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    _drain(output_after_i)
                    if proc.poll() is not None:
                        break
                    time.sleep(0.05)

                ret = proc.wait(timeout=3.0)
                self.assertEqual(ret, 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.0)
                os.close(master_fd)


if __name__ == "__main__":
    unittest.main()
