import asyncio
import base64
import ctypes
import datetime
import logging
import math
import queue
import struct
import sys
import tempfile
import tkinter as tk
import webbrowser
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from tkinter import filedialog, font, messagebox, simpledialog, ttk
from cryptography.fernet import Fernet

from vizaio import AppConfig, VizioAuthError, VizioConnectionError, VizioError
from vizaio.errors import VizioBusyError
from vizaio.discovery import discover

from viziocontrol import DISPLAY_URL, OWNER, PROJECT_URL, VERSION, smartcast, updates
from viziocontrol.profiles import Profile, Profiles, tv_address
from viziocontrol.accounts import Account, AccountError, SessionExpired

# Ambient Display · Coastal Graphite Palette
BACKGROUND = "#111315"      # Deep obsidian window canvas
RAIL_BG = "#141719"         # Architectural sidebar & chrome
PAPER = "#191c1f"           # Frosted slate card surface (matches #191c1d)
ELEVATED = "#212529"        # Tactile button & recessed control surface
HOVER = "#2a2f35"           # Hovered slate surface
ACTIVE = "#1c2024"          # Pressed / selected control surface
FIELD_BG = "#131618"        # Recessed text entry & track background
BORDER = "#282d32"          # Subtle structural perimeter border
SPECULAR = "#3c4249"        # Top-lit glass rim (rgba(255,255,255,0.19) feel)
INK = "#f4f6f7"             # Crisp primary white
MIST = "#dde1e2"            # Ambient display clock secondary mist
MUTED = "#8d959d"           # Quiet weathered pewter
DIM = "#5c636b"             # Disabled / subtle hint text
ACCENT = "#e3e7e5"          # Mineral frost primary accent
ACCENT_HOVER = "#f1f4f3"    # Brightened mineral frost
ACCENT_PRESS = "#cad0ce"    # Pressed mineral frost
ACCENT_INK = "#15181a"      # Dark charcoal ink on frost pills
SELECTED = "#22272c"        # Selected nav / list row fill
TRACK = "#262b30"           # Slider & scrollbar track
GREEN = "#7cc9a2"           # Calm sea-glass connected indicator
AMBER = "#d8b477"           # Warm driftwood connecting / attention indicator

DISPLAY_FONT = "Segoe UI Variable Display"
BODY_FONT = "Segoe UI Variable Text"

PAGES = ("Remote", "Inputs & apps", "TV Effects", "TVs", "Account", "Settings")
NAV_ICONS = {
    "Remote": "⌁",
    "Inputs & apps": "▤",
    "TV Effects": "✦",
    "TVs": "▣",
    "Account": "◉",
    "Settings": "⚙",
}
TITLES = {**{page: page for page in PAGES}, "Inputs & apps": "Inputs and apps"}
SUBTITLES = {
    "Remote": "Tactile navigation, power, volume, and live SmartCast telemetry",
    "Inputs & apps": "Switch hardware sources, launch SmartCast apps, or cast the ambient clock",
    "TV Effects": "Interactive theatrical simulations and calibrated audio tone generator",
    "TVs": "Manage paired SmartCast displays or discover televisions on your local network",
    "Account": "Encrypted pairing backups and Community Pro supporter status",
    "Settings": "Verified release updates and application details",
}
KEYBOARD = {
    "Up": "UP",
    "Down": "DOWN",
    "Left": "LEFT",
    "Right": "RIGHT",
    "Return": "OK",
    "BackSpace": "BACK",
    "Home": "SMARTCAST",
}

_IMAGE_CACHE = {}


def _hex_rgb(value):
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _lerp(c1, c2, t):
    inv = 1.0 - t
    return (
        int(c1[0] * inv + c2[0] * t + 0.5),
        int(c1[1] * inv + c2[1] * t + 0.5),
        int(c1[2] * inv + c2[2] * t + 0.5),
    )


def _encode_png_rgb(width, height, raw_rows):
    def chunk(tag, payload):
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"".join(raw_rows), level=1)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _photo_from_rgb(key, width, height, rows_builder):
    cached = _IMAGE_CACHE.get(key)
    if cached is not None:
        return cached
    if len(_IMAGE_CACHE) > 512:
        _IMAGE_CACHE.clear()
    png = _encode_png_rgb(width, height, rows_builder())
    image = tk.PhotoImage(data=base64.b64encode(png))
    _IMAGE_CACHE[key] = image
    return image


def rounded_rect_image(width, height, radius, fill, border, outside, top_border=None, left_bar=None):
    w = max(8, int(width))
    h = max(8, int(height))
    r = max(2, min(int(radius), w // 2 - 1, h // 2 - 1))
    top_rim = top_border or border
    key = ("rrect", w, h, r, fill, border, outside, top_rim, left_bar)

    def build():
        c_fill = _hex_rgb(fill)
        c_border = _hex_rgb(border)
        c_out = _hex_rgb(outside)
        c_top = _hex_rgb(top_rim)
        c_bar = _hex_rgb(left_bar) if left_bar else None

        b_fill = bytes(c_fill)
        b_border = bytes(c_border)
        b_top = bytes(c_top)
        mid_span = w - 2 * r

        cx = r - 0.5
        cy = r - 0.5
        rad = r - 0.5

        def corner_row(py, rim_color, mid_bytes):
            left = []
            for px in range(r):
                d = math.hypot(px - cx, py - cy)
                cov_out = max(0.0, min(1.0, rad + 0.5 - d))
                cov_in = max(0.0, min(1.0, (rad - 1.0) + 0.5 - d))
                edge_c = _lerp(c_border, rim_color, max(0.0, 1.0 - py / max(1.0, r * 0.8)))
                inner_c = _lerp(edge_c, c_fill, cov_in)
                final_c = _lerp(c_out, inner_c, cov_out)
                left.append(bytes(final_c))
            right_bytes = b"".join(reversed(left))
            return b"\x00" + b"".join(left) + (mid_bytes * mid_span) + right_bytes

        rows = []
        for py in range(r):
            rows.append(corner_row(py, c_top, b_top if py == 0 else b_fill))

        if h - 2 * r > 0:
            if c_bar:
                bar_px = bytes(c_bar)
                pad_l = 4
                bar_w = 3
                rem = max(0, w - 2 - pad_l - bar_w)
                bar_row = b"\x00" + b_border + (b_fill * pad_l) + (bar_px * bar_w) + (b_fill * rem) + b_border
                plain_row = b"\x00" + b_border + (b_fill * (w - 2)) + b_border
                mid_count = h - 2 * r
                bar_h = max(4, min(mid_count, int(h * 0.46)))
                gap_top = (mid_count - bar_h) // 2
                gap_bot = mid_count - bar_h - gap_top
                rows.extend([plain_row] * gap_top)
                rows.extend([bar_row] * bar_h)
                rows.extend([plain_row] * gap_bot)
            else:
                mid_row = b"\x00" + b_border + (b_fill * (w - 2)) + b_border
                rows.extend([mid_row] * (h - 2 * r))

        for py in range(r - 1, -1, -1):
            rows.append(corner_row(py, c_border, b_border if py == 0 else b_fill))
        return rows

    return _photo_from_rgb(key, w, h, build)


def vx_badge_image(size, outside):
    s = max(24, int(size))
    key = ("vx_badge", s, outside)

    def seg_dist(px, py, ax, ay, bx, by):
        vx, vy = bx - ax, by - ay
        wx, wy = px - ax, py - ay
        denom = vx * vx + vy * vy
        t = 0.0 if denom == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / denom))
        return math.hypot(px - (ax + t * vx), py - (ay + t * vy))

    def build():
        c_out = _hex_rgb(outside)
        c_top_bg = _hex_rgb("#2a3037")
        c_bot_bg = _hex_rgb("#16191c")
        c_spec = _hex_rgb("#525a64")
        c_rim = _hex_rgb("#2c3137")
        c_v = _hex_rgb("#f4f6f7")
        c_x = _hex_rgb("#b0bcc4")

        r = s * 0.24
        cx_l, cx_r = r - 0.5, s - r - 0.5
        cy_t, cy_b = r - 0.5, s - r - 0.5
        rad = r - 0.5

        v_w = s * 0.068
        x_w = s * 0.055

        rows = []
        for y in range(s):
            yf = y / max(1.0, s - 1.0)
            bg_c = _lerp(c_top_bg, c_bot_bg, yf)
            rim_c = _lerp(c_spec, c_rim, min(1.0, yf * 1.4))
            row = bytearray([0])
            for x in range(s):
                qx = cx_l - x if x < cx_l else (x - cx_r if x > cx_r else 0.0)
                qy = cy_t - y if y < cy_t else (y - cy_b if y > cy_b else 0.0)
                d_box = math.hypot(qx, qy) - rad
                cov_out = max(0.0, min(1.0, 0.5 - d_box))
                if cov_out <= 0.0:
                    row.extend(c_out)
                    continue
                cov_in = max(0.0, min(1.0, -0.5 - d_box))
                px_c = _lerp(rim_c, bg_c, cov_in)

                dv = min(
                    seg_dist(x, y, s * 0.22, s * 0.27, s * 0.43, s * 0.72),
                    seg_dist(x, y, s * 0.43, s * 0.72, s * 0.64, s * 0.27),
                )
                cov_v = max(0.0, min(1.0, v_w + 0.55 - dv))
                if cov_v > 0.0:
                    px_c = _lerp(px_c, c_v, cov_v)

                dx = min(
                    seg_dist(x, y, s * 0.55, s * 0.47, s * 0.80, s * 0.76),
                    seg_dist(x, y, s * 0.80, s * 0.47, s * 0.55, s * 0.76),
                )
                cov_x = max(0.0, min(1.0, x_w + 0.55 - dx))
                if cov_x > 0.0:
                    px_c = _lerp(px_c, c_x, cov_x)

                row.extend(_lerp(c_out, px_c, cov_out))
            rows.append(bytes(row))
        return rows

    return _photo_from_rgb(key, s, s, build)


def dpad_ring_image(size, active_zone=None, pressed=False, outside=PAPER):
    s = int(size)
    key = ("dpad", s, active_zone, pressed, outside)

    def build():
        c_out = _hex_rgb(outside)
        c_ring_top = _hex_rgb("#24292e")
        c_ring_bot = _hex_rgb("#1c2024")
        c_ring_hi = _hex_rgb("#2e343b")
        c_ring_press = _hex_rgb("#171a1d")
        c_bevel_top = _hex_rgb("#464d55")
        c_bevel_bot = _hex_rgb("#282d33")
        c_seam = _hex_rgb("#15181b")
        c_ok = _hex_rgb(
            ACCENT_PRESS if (active_zone == "OK" and pressed) else (ACCENT_HOVER if active_zone == "OK" else ACCENT)
        )
        c_ok_rim_t = _hex_rgb("#ffffff")
        c_ok_rim_b = _hex_rgb("#9fa7a5")

        cx = (s - 1) * 0.5
        cy = (s - 1) * 0.5
        r_out = s * 0.5 - 3.0
        r_well = s * 0.215
        r_ok = s * 0.195

        rows = []
        for y in range(s):
            dy = y - cy
            yf = y / max(1.0, s - 1.0)
            ring_grad = _lerp(c_ring_top, c_ring_bot, yf)
            bevel_c = _lerp(c_bevel_top, c_bevel_bot, yf)
            ok_rim = _lerp(c_ok_rim_t, c_ok_rim_b, yf)
            row = bytearray([0])
            ady = abs(dy)
            for x in range(s):
                dx = x - cx
                d = math.hypot(dx, dy)
                if d > r_out + 1.0:
                    row.extend(c_out)
                    continue

                if d <= r_well + 1.0:
                    if d <= r_ok + 0.5:
                        cov_ok = max(0.0, min(1.0, r_ok + 0.5 - d))
                        cov_ok_in = max(0.0, min(1.0, r_ok - 0.7 - d))
                        ok_px = _lerp(ok_rim, c_ok, cov_ok_in)
                        row.extend(_lerp(c_seam, ok_px, cov_ok))
                        continue
                    cov_well = max(0.0, min(1.0, r_well + 0.5 - d))
                    if cov_well >= 1.0:
                        row.extend(c_seam)
                        continue
                else:
                    cov_well = 0.0

                adx = abs(dx)
                in_active = False
                if active_zone == "UP":
                    in_active = dy < 0 and ady >= adx
                elif active_zone == "DOWN":
                    in_active = dy > 0 and ady >= adx
                elif active_zone == "LEFT":
                    in_active = dx < 0 and adx > ady
                elif active_zone == "RIGHT":
                    in_active = dx > 0 and adx > ady

                sector_c = (c_ring_press if pressed else c_ring_hi) if in_active else ring_grad
                if r_well + 5.0 < d < r_out - 6.0:
                    diag = abs(adx - ady) * 0.7071
                    if diag < 0.85:
                        sector_c = _lerp(c_seam, sector_c, diag / 0.85)

                if cov_well > 0.0:
                    sector_c = _lerp(sector_c, c_seam, cov_well)

                cov_ring_in = max(0.0, min(1.0, r_out - 0.6 - d))
                ring_px = _lerp(bevel_c, sector_c, cov_ring_in)
                cov_ring_out = max(0.0, min(1.0, r_out + 0.5 - d))
                row.extend(_lerp(c_out, ring_px, cov_ring_out))
            rows.append(bytes(row))
        return rows

    return _photo_from_rgb(key, s, s, build)


def apply_windows_graphite_chrome(root):
    if sys.platform != "win32":
        return
    with suppress(Exception):
        root.update_idletasks()
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        dark = ctypes.c_int(1)
        for attr in (20, 19):
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark))
        caption_color = ctypes.c_int(0x00191714)   # #141719 RAIL_BG
        text_color = ctypes.c_int(0x00F7F6F4)      # #f4f6f7 INK
        border_color = ctypes.c_int(0x00322D28)    # #282d32 BORDER
        corner_pref = ctypes.c_int(2)              # DWMWCP_ROUND
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_color), ctypes.sizeof(text_color))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_color), ctypes.sizeof(border_color))
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref))


class PillButton(tk.Canvas):
    def __init__(self, parent, text, callback, *, primary=False, subtle=False,
                 enabled=True, width=None, height=36, outside=PAPER):
        self._text = text
        self._callback = callback
        self._primary = primary
        self._subtle = subtle
        self._enabled = bool(enabled)
        self._outside = outside
        self._hover = False
        self._pressed = False
        self._focused = False
        self._font = (BODY_FONT, 10, "bold" if primary else "normal")
        measure_font = font.Font(family=BODY_FONT, size=10, weight="bold" if primary else "normal")
        req_w = int(width * 8.5) if width else max(78, measure_font.measure(text) + 30)
        self._req_w = req_w
        self._req_h = height
        super().__init__(
            parent,
            width=req_w,
            height=height,
            bg=outside,
            bd=0,
            highlightthickness=0,
            takefocus=1 if self._enabled else 0,
            cursor="hand2" if self._enabled else "arrow",
        )
        self.bind("<Configure>", lambda e: self._render(e.width, e.height))
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", lambda _: self._set_focus(True))
        self.bind("<FocusOut>", lambda _: self._set_focus(False))
        self.bind("<Return>", lambda _: self._invoke())
        self.bind("<space>", lambda _: self._invoke())
        self._render(req_w, height)

    def _palette(self):
        if not self._enabled:
            return "#1a1d20", "#24282d", "#24282d", DIM
        if self._primary:
            if self._pressed:
                return ACCENT_PRESS, ACCENT_PRESS, "#ffffff", ACCENT_INK
            if self._hover:
                return ACCENT_HOVER, ACCENT_HOVER, "#ffffff", ACCENT_INK
            rim = "#ffffff" if self._focused else "#f5f7f6"
            return ACCENT, ACCENT, rim, ACCENT_INK
        if self._subtle:
            if self._pressed:
                return ACTIVE, BORDER, BORDER, INK
            if self._hover:
                return ELEVATED, "#343a40", "#3e454d", INK
            border = ACCENT if self._focused else "#23282d"
            return PAPER, border, "#2d3339", MIST
        if self._pressed:
            return ACTIVE, BORDER, BORDER, INK
        if self._hover:
            return HOVER, "#3b424a", "#4b535d", INK
        border = ACCENT if self._focused else "#2e343a"
        top = ACCENT if self._focused else "#3f464e"
        return ELEVATED, border, top, INK

    def _render(self, w=None, h=None):
        w = max(20, int(w or self.winfo_width() or self._req_w))
        h = max(20, int(h or self.winfo_height() or self._req_h))
        fill, border, top_rim, fg = self._palette()
        self._img = rounded_rect_image(w, h, 9, fill, border, self._outside, top_border=top_rim)
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._img)
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)

    def _on_enter(self, _event):
        if self._enabled:
            self._hover = True
            self._render()

    def _on_leave(self, _event):
        self._hover = False
        self._pressed = False
        self._render()

    def _on_press(self, _event):
        if self._enabled:
            self._pressed = True
            self.focus_set()
            self._render()

    def _on_release(self, event):
        if not self._enabled or not self._pressed:
            return
        self._pressed = False
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        self._hover = inside
        self._render()
        if inside:
            self._invoke()

    def _set_focus(self, focused):
        self._focused = focused
        self._render()

    def _invoke(self):
        if self._enabled and self._callback:
            self._callback()

    def state(self, states=None):
        if states is None:
            return () if self._enabled else ("disabled",)
        if "disabled" in states:
            self._enabled = False
            self._hover = False
            self._pressed = False
            self.configure(cursor="arrow", takefocus=0)
            self._render()
        elif "!disabled" in states:
            self._enabled = True
            self.configure(cursor="hand2", takefocus=1)
            self._render()
        return () if self._enabled else ("disabled",)


class NavButton(tk.Canvas):
    def __init__(self, parent, icon, text, callback):
        self._icon = icon
        self._text = text
        self._callback = callback
        self._selected = False
        self._hover = False
        super().__init__(parent, width=196, height=40, bg=RAIL_BG, bd=0,
                         highlightthickness=0, cursor="hand2", takefocus=1)
        self.bind("<Configure>", lambda e: self._render(e.width, e.height))
        self.bind("<Enter>", lambda _: self._set_hover(True))
        self.bind("<Leave>", lambda _: self._set_hover(False))
        self.bind("<Button-1>", lambda _: self._callback())
        self.bind("<FocusIn>", lambda _: self._render())
        self.bind("<FocusOut>", lambda _: self._render())
        self.bind("<Return>", lambda _: self._callback())
        self.bind("<space>", lambda _: self._callback())
        self._render(196, 40)

    def set_selected(self, selected):
        if self._selected != selected:
            self._selected = selected
            self._render()

    def _set_hover(self, state):
        self._hover = state
        self._render()

    def _render(self, w=None, h=None):
        w = max(40, int(w or self.winfo_width() or 196))
        h = max(28, int(h or self.winfo_height() or 40))
        self.delete("all")
        if self._selected:
            self._img = rounded_rect_image(
                w, h, 10, SELECTED, "#30363c", RAIL_BG, top_border="#40474f", left_bar=ACCENT
            )
            self.create_image(0, 0, anchor="nw", image=self._img)
            fg_icon, fg_text, weight = ACCENT, INK, "bold"
        elif self._hover:
            self._img = rounded_rect_image(w, h, 10, "#1b1f23", "#252a2f", RAIL_BG, top_border="#2f353b")
            self.create_image(0, 0, anchor="nw", image=self._img)
            fg_icon, fg_text, weight = MIST, MIST, "normal"
        else:
            fg_icon, fg_text, weight = MUTED, MUTED, "normal"

        self.create_text(22, h / 2, text=self._icon, fill=fg_icon, font=(BODY_FONT, 11))
        self.create_text(42, h / 2, anchor="w", text=self._text, fill=fg_text, font=(BODY_FONT, 10, weight))
        if self.focus_get() is self:
            self.create_rectangle(2, 2, w - 3, h - 3, outline=ACCENT)


class GraphiteSwitch(tk.Frame):
    def __init__(self, parent, text, variable, command=None, bg=PAPER):
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0)
        self._var = variable
        self._command = command
        self._bg = bg
        self._pill = tk.Canvas(self, width=42, height=22, bg=bg, bd=0,
                               highlightthickness=0, cursor="hand2", takefocus=1)
        self._pill.pack(side="left", padx=(0, 10))
        self._label = tk.Label(self, text=text, font=(BODY_FONT, 10), fg=INK, bg=bg, cursor="hand2")
        self._label.pack(side="left")
        for widget in (self._pill, self._label):
            widget.bind("<Button-1>", self._toggle)
        self._pill.bind("<Return>", self._toggle)
        self._pill.bind("<space>", self._toggle)
        self._trace_id = self._var.trace_add("write", lambda *_: self._draw())
        self.bind("<Destroy>", self._cleanup, add="+")
        self._draw()

    def _cleanup(self, event):
        if event.widget is self and self._trace_id:
            with suppress(tk.TclError):
                self._var.trace_remove("write", self._trace_id)
            self._trace_id = None

    def _toggle(self, _event=None):
        self._var.set(not self._var.get())
        if self._command:
            self._command()

    def _draw(self):
        if not self._pill.winfo_exists():
            return
        on = bool(self._var.get())
        track_fill = ACCENT if on else FIELD_BG
        track_border = ACCENT if on else "#333940"
        self._track_img = rounded_rect_image(42, 22, 10, track_fill, track_border, self._bg)
        self._pill.delete("all")
        self._pill.create_image(0, 0, anchor="nw", image=self._track_img)
        cx = 31 if on else 11
        thumb_color = ACCENT_INK if on else MUTED
        self._pill.create_oval(cx - 7, 4, cx + 7, 18, fill=thumb_color, outline="")


class GraphiteSlider(tk.Frame):
    def __init__(self, parent, title, variable, minimum, maximum, unit="", bg=PAPER):
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0)
        self._var = variable
        self._min = minimum
        self._max = maximum
        self._unit = unit
        self._bg = bg

        top = tk.Frame(self, bg=bg)
        top.pack(fill="x", pady=(4, 2))
        tk.Label(top, text=title, font=(BODY_FONT, 9), fg=MUTED, bg=bg).pack(side="left")
        self._readout = tk.Label(top, text="", font=(BODY_FONT, 10, "bold"), fg=MIST, bg=bg)
        self._readout.pack(side="right")

        self._canvas = tk.Canvas(self, height=24, bg=bg, bd=0, highlightthickness=1,
                                 highlightbackground=bg, highlightcolor=ACCENT, cursor="hand2", takefocus=True)
        self._canvas.pack(fill="x")
        self._canvas.bind("<Configure>", lambda _: self._draw())
        self._canvas.bind("<Button-1>", self._seek)
        self._canvas.bind("<B1-Motion>", self._seek)
        for key, delta in (("Left", -1), ("Down", -1), ("Right", 1), ("Up", 1)):
            self._canvas.bind(f"<{key}>", lambda _, amount=delta: self._adjust(amount))
        self._canvas.bind("<Home>", lambda _: self._set_limit(self._min))
        self._canvas.bind("<End>", lambda _: self._set_limit(self._max))
        self._trace_id = self._var.trace_add("write", lambda *_: self._draw())
        self.bind("<Destroy>", self._cleanup, add="+")
        self._draw()

    def _cleanup(self, event):
        if event.widget is self and self._trace_id:
            with suppress(tk.TclError):
                self._var.trace_remove("write", self._trace_id)
            self._trace_id = None

    def _seek(self, event):
        self._canvas.focus_set()
        w = max(30, self._canvas.winfo_width())
        pad = 10
        ratio = max(0.0, min(1.0, (event.x - pad) / max(1.0, w - 2 * pad)))
        value = round(self._min + ratio * (self._max - self._min))
        self._var.set(value)

    def _adjust(self, direction):
        step = max(1, (self._max - self._min) // 100)
        return self._set_limit(self._var.get() + direction * step)

    def _set_limit(self, value):
        self._var.set(max(self._min, min(self._max, value)))
        return "break"

    def _draw(self):
        if not self._canvas.winfo_exists():
            return
        val = self._var.get()
        suffix = f" {self._unit}" if self._unit else ""
        self._readout.configure(text=f"{val}{suffix}")
        w = max(60, self._canvas.winfo_width())
        h = 24
        pad = 10
        cy = h // 2
        ratio = (val - self._min) / max(1, self._max - self._min)
        tx = pad + ratio * (w - 2 * pad)
        self._canvas.delete("all")
        self._canvas.create_line(pad, cy, w - pad, cy, fill=FIELD_BG, width=6, capstyle="round")
        self._canvas.create_line(pad, cy, w - pad, cy, fill="#2b3036", width=2, capstyle="round")
        if tx > pad + 1:
            self._canvas.create_line(pad, cy, tx, cy, fill=ACCENT, width=5, capstyle="round")
        self._canvas.create_oval(tx - 7, cy - 7, tx + 7, cy + 7, fill=ACCENT_HOVER, outline="#141719", width=1)


class CircularDPad(tk.Canvas):
    def __init__(self, parent, callback, size=206, bg=PAPER):
        self._callback = callback
        self._size = size
        self._bg = bg
        self._hover_zone = None
        self._pressed = False
        super().__init__(parent, width=size, height=size, bg=bg, bd=0,
                         highlightthickness=0, cursor="hand2")
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._render()

    def _zone_at(self, x, y):
        cx = cy = self._size * 0.5
        dx, dy = x - cx, y - cy
        d = math.hypot(dx, dy)
        if d <= self._size * 0.205:
            return "OK"
        if d > self._size * 0.5 - 3:
            return None
        if abs(dy) >= abs(dx):
            return "UP" if dy < 0 else "DOWN"
        return "LEFT" if dx < 0 else "RIGHT"

    def _on_motion(self, event):
        zone = self._zone_at(event.x, event.y)
        self.configure(cursor="hand2" if zone else "arrow")
        if zone != self._hover_zone:
            self._hover_zone = zone
            self._render()

    def _on_leave(self, _event):
        if self._hover_zone is not None or self._pressed:
            self._hover_zone = None
            self._pressed = False
            self._render()

    def _on_press(self, event):
        zone = self._zone_at(event.x, event.y)
        if zone:
            self._hover_zone = zone
            self._pressed = True
            self._render()

    def _on_release(self, event):
        if not self._pressed:
            return
        pressed_zone = self._hover_zone
        self._pressed = False
        zone = self._zone_at(event.x, event.y)
        self._hover_zone = zone
        self._render()
        if zone and zone == pressed_zone:
            self._callback(zone)

    def _render(self):
        s = self._size
        c = s * 0.5
        offset = s * 0.335
        self._img = dpad_ring_image(s, self._hover_zone, self._pressed, self._bg)
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._img)
        for zone, tx, ty, glyph in (
            ("UP", c, c - offset, "▲"),
            ("DOWN", c, c + offset, "▼"),
            ("LEFT", c - offset, c, "◀"),
            ("RIGHT", c + offset, c, "▶"),
        ):
            fg = INK if self._hover_zone == zone else MIST
            self.create_text(tx, ty, text=glyph, fill=fg, font=(BODY_FONT, 10))
        self.create_text(c, c, text="OK", fill=ACCENT_INK, font=(DISPLAY_FONT, 12, "bold"))


class ControlPanel:
    def __init__(self, root, profiles, *, start_background=True):
        _IMAGE_CACHE.clear()
        self.root = root
        self._after_ids = set()
        self.profiles = profiles
        self.account = Account()
        self.account_busy = False
        self.account_note = tk.StringVar(value="Sign in to manage encrypted TV backups.")
        self.account_mode = "login"
        self.account_identity = None
        self.password_reset = None
        self.supporter_note = tk.StringVar(value="")
        self.sync_key = None
        self.effect = None
        self.effect_target = None
        self.effect_status = tk.StringVar(value="Ready")
        self.tone_frequency = tk.IntVar(value=440)
        self.tone_volume = tk.IntVar(value=8)
        self.tone_continuous = tk.BooleanVar(value=False)
        self.tv_jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="smartcast")
        self.update_jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="updates")
        self.events = queue.SimpleQueue()
        self.pending_commands = 0
        self.refresh_after_commands = False
        self.polling_profile = None
        self.update_busy = False
        self.installing = False
        self.release = None
        self.update_message = "Automatic checks use GitHub Releases."
        self.profile = next(
            (p for p in profiles.devices if p.address == profiles.active),
            next(iter(profiles.devices), None),
        )
        self.connection = "Connecting" if self.profile else "No TV selected"
        self.telemetry = None
        self.navigation = {}
        self.page = ""
        self.status = tk.StringVar(value=profiles.notice or "Ready")
        self.device_text = tk.StringVar()
        self.state_text = tk.StringVar()
        self.clock_text = tk.StringVar()
        self.date_text = tk.StringVar()
        self.rail_clock_text = tk.StringVar()
        self.metrics = {key: tk.StringVar(value="—") for key in ("Power", "Volume", "Current input")}

        self.root.title(f"VizioControl {VERSION}")
        icon = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "VizioControl.ico"
        if icon.exists():
            with suppress(tk.TclError):
                self.root.iconbitmap(str(icon))
        assets = Path(__file__).resolve().parent / "assets"
        if (assets / "logo-small.png").is_file() and (assets / "logo.png").is_file():
            self.brand_small = tk.PhotoImage(file=assets / "logo-small.png")
            self.brand_large = tk.PhotoImage(file=assets / "logo.png")
        else:
            self.brand_small = vx_badge_image(38, RAIL_BG)
            self.brand_large = vx_badge_image(84, "#181b1e")

        self.root.minsize(960, 690)
        self.root.geometry("1100x745")
        self.root.configure(background=BACKGROUND)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.configure_styles()
        apply_windows_graphite_chrome(self.root)
        self.build_shell()
        self.tick_clock()
        self.show("Remote" if self.profile else "TVs")
        self.render_device()
        self.root.bind_all("<KeyPress>", self.shortcut, add="+")
        self._schedule(50, self.dispatch)
        if self.profile and start_background:
            self._schedule(250, self.refresh_state)
        if self.profiles.auto_updates and start_background:
            self._schedule(1600, self.check_for_updates)
        if start_background and self.account.file.is_file() and self.account.sync_file.is_file():
            self._schedule(300, self.resume_cloud_pairings)
        self._schedule(20000, self.poll)

    def startup(self):
        overlay = tk.Canvas(self.root, bg="#131618", highlightthickness=0)
        overlay.place(x=0, y=0, relwidth=1, relheight=1)

        def draw(event):
            w, h = event.width, event.height
            overlay.delete("all")
            steps = 36
            center_bg = "#1c2024"
            for index in range(steps):
                y0 = index * h / steps
                y1 = (index + 1) * h / steps + 1
                t = index / max(1, steps - 1)
                s = math.sin(t * math.pi * 0.85)
                shade_r = int(17 + 11 * s)
                shade_g = int(20 + 12 * s)
                shade_b = int(22 + 14 * s)
                hex_c = f"#{shade_r:02x}{shade_g:02x}{shade_b:02x}"
                if index == steps // 2:
                    center_bg = hex_c
                overlay.create_rectangle(0, y0, w, y1, fill=hex_c, width=0)

            card_w, card_h = 410, 256
            cx, cy = w / 2, h / 2
            overlay._card = rounded_rect_image(
                card_w, card_h, 18, "#181b1e", "#2d3238", center_bg, top_border="#464d55"
            )
            overlay.create_image(cx - card_w / 2, cy - card_h / 2, anchor="nw", image=overlay._card)
            overlay.create_image(cx, cy - 58, image=self.brand_large)
            overlay.create_text(cx, cy + 16, text="VizioControl", fill=INK, font=(self.clock_font, 28))
            overlay.create_text(
                cx, cy + 52, text="Graphite Edition  ·  Preparing remote…", fill=MUTED, font=(BODY_FONT, 10)
            )
            overlay.create_line(cx - 68, cy + 84, cx + 68, cy + 84, fill=BORDER, width=2, capstyle="round")
            overlay.create_line(cx - 68, cy + 84, cx - 10, cy + 84, fill=ACCENT, width=2, capstyle="round")

        overlay.bind("<Configure>", draw)
        overlay.bind("<Button-1>", lambda _: overlay.destroy())
        self._schedule(680, lambda: overlay.destroy() if overlay.winfo_exists() else None)

    def configure_styles(self):
        global DISPLAY_FONT, BODY_FONT
        available = set(font.families(self.root))
        if DISPLAY_FONT not in available:
            DISPLAY_FONT = "Segoe UI" if "Segoe UI" in available else "TkDefaultFont"
        if BODY_FONT not in available:
            BODY_FONT = "Segoe UI" if "Segoe UI" in available else "TkDefaultFont"
        for candidate in ("Segoe UI Variable Display Light", "Segoe UI Light", DISPLAY_FONT):
            if candidate in available or candidate == DISPLAY_FONT:
                self.clock_font = candidate
                break

        font.nametofont("TkDefaultFont").configure(family=BODY_FONT, size=10)
        font.nametofont("TkTextFont").configure(family=BODY_FONT, size=10)
        font.nametofont("TkHeadingFont").configure(family=DISPLAY_FONT, size=10, weight="bold")

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "TEntry",
            padding=(10, 8),
            foreground=INK,
            insertcolor=ACCENT,
            fieldbackground=FIELD_BG,
            bordercolor=BORDER,
            lightcolor=FIELD_BG,
            darkcolor=FIELD_BG,
        )
        style.map("TEntry", bordercolor=[("focus", SPECULAR)])

        self.root.option_add("*TCombobox*Listbox.background", PAPER)
        self.root.option_add("*TCombobox*Listbox.foreground", INK)
        self.root.option_add("*TCombobox*Listbox.selectBackground", SELECTED)
        self.root.option_add("*TCombobox*Listbox.selectForeground", INK)
        style.configure(
            "TCombobox",
            padding=(10, 8),
            fieldbackground=FIELD_BG,
            bordercolor=BORDER,
            lightcolor=FIELD_BG,
            darkcolor=FIELD_BG,
            background=ELEVATED,
            arrowcolor=MIST,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", FIELD_BG), ("disabled", "#15181b")],
            foreground=[("readonly", INK), ("disabled", DIM)],
            bordercolor=[("focus", SPECULAR)],
        )
        style.configure("TSeparator", background=BORDER)
        style.configure(
            "Treeview",
            rowheight=34,
            background=FIELD_BG,
            fieldbackground=FIELD_BG,
            foreground=INK,
            bordercolor=BORDER,
            lightcolor=FIELD_BG,
            darkcolor=FIELD_BG,
        )
        style.configure(
            "Treeview.Heading",
            background=ELEVATED,
            foreground=MIST,
            bordercolor=BORDER,
            padding=(10, 7),
            relief="flat",
        )
        style.map(
            "Treeview",
            background=[("selected", "#272d33")],
            foreground=[("selected", INK)],
        )
        style.map("Treeview.Heading", background=[("active", HOVER)])
        style.configure(
            "Vertical.TScrollbar",
            background=ELEVATED,
            troughcolor=FIELD_BG,
            bordercolor=FIELD_BG,
            arrowcolor=MUTED,
            darkcolor=ELEVATED,
            lightcolor=ELEVATED,
        )

    def label(self, parent, text="", *, size=10, bold=False, light=False, fg=INK, bg=PAPER, variable=None, wrap=0):
        if light:
            chosen_font = (self.clock_font, size)
        else:
            chosen_font = (DISPLAY_FONT if size >= 13 else BODY_FONT, size, "bold" if bold else "normal")
        return tk.Label(
            parent,
            text=text,
            textvariable=variable,
            font=chosen_font,
            fg=fg,
            bg=bg,
            anchor="w",
            justify="left",
            highlightthickness=0,
            wraplength=wrap,
        )

    def button(self, parent, text, callback, *, primary=False, subtle=False, enabled=True, width=None, height=36, outside=PAPER):
        return PillButton(
            parent,
            text,
            callback,
            primary=primary,
            subtle=subtle,
            enabled=enabled,
            width=width,
            height=height,
            outside=outside,
        )

    def surface_box(self, parent, *, fill=PAPER, border=BORDER, top_border=SPECULAR, outside=BACKGROUND,
                    radius=14, padx=18, pady=15):
        outer = tk.Frame(parent, bg=outside, bd=0, highlightthickness=0)
        skin = tk.Label(outer, bg=outside, bd=0, highlightthickness=0)
        skin.place(x=0, y=0, relwidth=1, relheight=1, bordermode="outside")
        inner = tk.Frame(outer, bg=fill, bd=0, highlightthickness=0)
        inner.pack(fill="both", expand=True, padx=padx, pady=pady)

        def paint(event):
            if event.width >= 12 and event.height >= 12:
                size = (event.width, event.height)
                if getattr(outer, "_painted_size", None) != size:
                    outer._painted_size = size
                    skin._img = rounded_rect_image(
                        event.width, event.height, radius, fill, border, outside, top_border=top_border
                    )
                    skin.configure(image=skin._img)

        outer.bind("<Configure>", paint)
        return outer, inner

    def build_shell(self):
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)

        rail_wrap = tk.Frame(self.root, bg=BORDER, padx=0, pady=0)
        rail_wrap.grid(row=0, column=0, sticky="nsew")
        rail = tk.Frame(rail_wrap, bg=RAIL_BG, width=222)
        rail.pack(side="left", fill="both", expand=True, padx=(0, 1))
        rail.pack_propagate(False)

        brand = tk.Frame(rail, bg=RAIL_BG)
        brand.pack(fill="x", padx=18, pady=(22, 22))
        tk.Label(brand, image=self.brand_small, bg=RAIL_BG, borderwidth=0).pack(side="left", padx=(0, 11))
        brand_titles = tk.Frame(brand, bg=RAIL_BG)
        brand_titles.pack(side="left")
        self.label(brand_titles, "VizioControl", size=14, bold=True, bg=RAIL_BG).pack(anchor="w")
        self.label(brand_titles, "GRAPHITE EDITION", size=8, fg=MUTED, bg=RAIL_BG).pack(anchor="w")

        for name in PAGES:
            label_text = TITLES[name]
            item = NavButton(rail, NAV_ICONS[name], label_text, lambda page=name: self.show(page))
            item.pack(fill="x", padx=13, pady=2)
            self.navigation[name] = item

        rail_foot = tk.Frame(rail, bg=RAIL_BG)
        rail_foot.pack(side="bottom", fill="x", padx=20, pady=18)
        self.label(rail_foot, variable=self.rail_clock_text, size=11, light=True, fg=MIST, bg=RAIL_BG).pack(anchor="w")
        self.label(rail_foot, f"Version {VERSION}", size=9, fg=DIM, bg=RAIL_BG).pack(anchor="w", pady=(2, 0))

        main = tk.Frame(self.root, bg=BACKGROUND, padx=28, pady=22)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)

        header = tk.Frame(main, bg=BACKGROUND)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        titles = tk.Frame(header, bg=BACKGROUND)
        titles.pack(side="left", anchor="w")
        self.heading = self.label(titles, size=26, light=True, bg=BACKGROUND)
        self.heading.pack(anchor="w")
        self.subheading = self.label(titles, size=9, fg=MUTED, bg=BACKGROUND)
        self.subheading.pack(anchor="w", pady=(2, 0))

        badge_outer, badge = self.surface_box(
            header, fill=PAPER, border=BORDER, top_border=SPECULAR,
            outside=BACKGROUND, radius=12, padx=15, pady=9
        )
        badge_outer.pack(side="right", anchor="e")
        self.device_label = self.label(badge, bold=True, variable=self.device_text, wrap=230)
        self.device_label.pack(anchor="e")
        status_line = tk.Frame(badge, bg=PAPER)
        status_line.pack(anchor="e", pady=(2, 0))
        self.state_dot = tk.Canvas(status_line, width=8, height=8, bg=PAPER, bd=0, highlightthickness=0)
        self.state_dot.pack(side="left", padx=(0, 6))
        self.state_label = self.label(status_line, size=9, fg=MUTED, variable=self.state_text)
        self.state_label.pack(side="left")

        self.body = tk.Frame(main, bg=BACKGROUND)
        self.body.grid(row=2, column=0, sticky="nsew")

        footer_border = tk.Frame(self.root, bg=BORDER)
        footer_border.grid(row=1, column=0, columnspan=2, sticky="ew")
        footer = tk.Frame(footer_border, bg=RAIL_BG)
        footer.pack(fill="x", pady=(1, 0))
        self.label(footer, size=9, fg=MUTED, bg=RAIL_BG, variable=self.status).pack(
            side="left", fill="x", expand=True, padx=18, pady=7
        )

    def tick_clock(self):
        if not self.root.winfo_exists():
            return
        now = datetime.datetime.now()
        hour_str = now.strftime("%I:%M %p").lstrip("0")
        date_str = f"{now.strftime('%A, %B')} {now.day}"
        self.clock_text.set(hour_str)
        self.date_text.set(date_str)
        self.rail_clock_text.set(f"{hour_str}  ·  {now.strftime('%b')} {now.day}")
        self._schedule(1000, self.tick_clock)

    def card(self, parent, title, row, column, *, span=1, padx=(0, 0), pady=(0, 0), subtitle=""):
        outside = parent.cget("bg")
        outer, inner = self.surface_box(
            parent, fill=PAPER, border=BORDER, top_border=SPECULAR,
            outside=outside, radius=14, padx=18, pady=15
        )
        outer.grid(row=row, column=column, columnspan=span, sticky="new", padx=padx, pady=pady)
        if title:
            self.label(inner, title, size=13, bold=True).pack(fill="x", pady=(0, 2 if subtitle else 10))
        if subtitle:
            self.label(inner, subtitle, size=9, fg=MUTED).pack(fill="x", pady=(0, 10))
        return inner

    def two_columns(self):
        for column in range(2):
            self.body.columnconfigure(column, weight=1, uniform="cards")

    def show(self, page):
        animate = bool(self.page and self.page != page)
        self.page = page
        self.heading.configure(text=TITLES[page])
        self.subheading.configure(text=SUBTITLES.get(page, ""))
        for name, widget in self.navigation.items():
            widget.set_selected(name == page)
        for item in self.body.winfo_children():
            item.destroy()
        for column in range(2):
            self.body.columnconfigure(column, weight=0, uniform="")
        pages = {
            "Remote": self.remote_page,
            "Inputs & apps": self.sources_page,
            "TV Effects": self.effects_page,
            "TVs": self.devices_page,
            "Account": self.account_page,
            "Settings": self.settings_page,
        }
        pages[page]()
        if animate and sys.platform == "win32":
            motion = ctypes.c_int()
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(motion), 0) and motion.value:
                for delay, offset in ((0, 7), (16, 4), (32, 2), (48, 1), (64, 0)):
                    self._schedule(delay, lambda x=offset: self.body.grid_configure(padx=(x, 0)))

    def render_device(self):
        self.device_text.set(self.profile.name if self.profile else "No TV selected")
        self.state_text.set(self.connection if self.profile else "Pair a SmartCast TV")
        if self.connection == "Connected":
            dot_color, text_color = GREEN, GREEN
        elif self.connection in {"Connecting", "Pairing required"}:
            dot_color, text_color = AMBER, AMBER
        else:
            dot_color, text_color = DIM, MUTED
        self.state_label.configure(fg=text_color)
        self.state_dot.delete("all")
        self.state_dot.create_oval(1, 1, 7, 7, fill=dot_color, outline="")

        self.metrics["Power"].set(("On" if self.telemetry.power else "Standby") if self.telemetry else "—")
        if self.telemetry and self.telemetry.volume is not None:
            muted = " · Muted" if self.telemetry.muted else ""
            self.metrics["Volume"].set(f"{self.telemetry.volume}{muted}")
        else:
            self.metrics["Volume"].set("Muted" if self.telemetry and self.telemetry.muted else "—")
        self.metrics["Current input"].set((self.telemetry.active_input or "—") if self.telemetry else "—")

    def remote_page(self):
        if not self.profile:
            self.body.columnconfigure(0, weight=1)
            card = self.card(
                self.body, "Pair a TV to get started", 0, 0,
                subtitle="Connect your SmartCast display and this PC to the same local network."
            )
            self.label(
                card,
                "Once paired with a one-time TV PIN, VizioControl encrypts your token locally with Windows DPAPI "
                "and gives you instant access to navigation, inputs, volume, and the coastal ambient clock.",
                fg=MIST,
                wrap=620,
            ).pack(fill="x")
            self.button(card, "Open TVs", lambda: self.show("TVs"), primary=True).pack(anchor="w", pady=(14, 0))
            return

        self.two_columns()

        hero_outer, hero = self.surface_box(
            self.body, fill=PAPER, border=BORDER, top_border=SPECULAR,
            outside=BACKGROUND, radius=14, padx=20, pady=14
        )
        hero_outer.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        hero.columnconfigure(1, weight=1)

        clock_cluster = tk.Frame(hero, bg=PAPER)
        clock_cluster.grid(row=0, column=0, sticky="w", padx=(0, 22))
        clock_top = tk.Frame(clock_cluster, bg=PAPER)
        clock_top.pack(anchor="w")
        self.label(clock_top, variable=self.clock_text, size=27, light=True, fg=INK).pack(side="left")
        self.button(
            clock_top, "Cast clock", lambda: self.launch_display(0), subtle=True, height=30
        ).pack(side="left", padx=(14, 0))
        self.label(clock_cluster, variable=self.date_text, size=10, fg=MIST).pack(anchor="w", pady=(1, 0))

        metrics_grid = tk.Frame(hero, bg=PAPER)
        metrics_grid.grid(row=0, column=1, sticky="ew")
        for idx, (name, value) in enumerate(self.metrics.items()):
            metrics_grid.columnconfigure(idx, weight=1, uniform="telemetry")
            tile_outer, tile = self.surface_box(
                metrics_grid, fill=FIELD_BG, border="#252a2f", top_border="#2f353b",
                outside=PAPER, radius=10, padx=14, pady=9
            )
            tile_outer.grid(row=0, column=idx, sticky="ew", padx=(6 if idx else 0, 0))
            self.label(tile, name.upper(), size=8, bold=True, fg=MUTED, bg=FIELD_BG).pack(anchor="w")
            self.label(tile, size=14, bold=True, fg=INK, bg=FIELD_BG, variable=value, wrap=160).pack(
                anchor="w", pady=(2, 0)
            )

        navigation = self.card(
            self.body, "Navigation", 1, 0, padx=(0, 7),
            subtitle="Click directional ring or use keyboard arrows"
        )
        pad_holder = tk.Frame(navigation, bg=PAPER)
        pad_holder.pack(fill="x", pady=(2, 12))
        dpad = CircularDPad(pad_holder, self.send_key, size=206, bg=PAPER)
        dpad.pack(anchor="center")

        nav_pills = tk.Frame(navigation, bg=PAPER)
        nav_pills.pack(fill="x", pady=(2, 0))
        for index, (label_text, key) in enumerate((("↩  Back", "BACK"), ("⌂  Home", "SMARTCAST"), ("☰  Menu", "MENU"))):
            nav_pills.columnconfigure(index, weight=1, uniform="navrow")
            self.button(nav_pills, label_text, lambda k=key: self.send_key(k)).grid(
                row=0, column=index, sticky="ew", padx=3
            )
        self.label(
            navigation, "Shortcuts   Arrows · Enter · Backspace · Home", size=9, fg=DIM, wrap=320
        ).pack(fill="x", pady=(11, 0))

        right = tk.Frame(self.body, bg=BACKGROUND)
        right.grid(row=1, column=1, sticky="new", padx=(7, 0))
        right.columnconfigure(0, weight=1)

        power = self.card(right, "Power and sound", 0, 0, pady=(0, 12))
        self.command_row(power, (("⏻  Power on", "POW_ON", True), ("⏼  Standby", "POW_OFF", False)))
        self.command_row(power, (("−  Volume", "VOL_DOWN", False), ("Mute", "MUTE_TOGGLE", False), ("Volume  +", "VOL_UP", False)))

        media = self.card(right, "Playback", 1, 0, pady=(0, 12))
        self.command_row(
            media,
            (("⏮  Rewind", "SEEK_BACK", False), ("▶  Play", "PLAY", False),
             ("⏸  Pause", "PAUSE", False), ("Forward  ⏭", "SEEK_FWD", False)),
        )

        channels = self.card(right, "Channels & status", 2, 0)
        self.command_row(channels, (("Ch −", "CH_DOWN", False), ("Guide", "GUIDE", False), ("Ch +", "CH_UP", False)))
        refresh_row = tk.Frame(channels, bg=PAPER)
        refresh_row.pack(fill="x", pady=(8, 0))
        self.button(refresh_row, "↻  Refresh TV status · F5", self.refresh_state, subtle=True, height=32).pack(side="right")

    def command_row(self, parent, controls):
        row = tk.Frame(parent, bg=PAPER)
        row.pack(fill="x", pady=3)
        for index, item in enumerate(controls):
            label_text, key, is_primary = item if len(item) == 3 else (*item, False)
            row.columnconfigure(index, weight=1, uniform="keys")
            self.button(row, label_text, lambda k=key: self.send_key(k), primary=is_primary).grid(
                row=0, column=index, sticky="ew", padx=3
            )

    def shortcut(self, event):
        if self.page != "Remote" or not self.profile:
            return
        if isinstance(event.widget, (ttk.Entry, ttk.Combobox, tk.Entry)) or event.widget.winfo_toplevel() != self.root:
            return
        if event.keysym == "Return" and isinstance(event.widget, (ttk.Button, PillButton, NavButton)):
            return
        if event.state & (0x4 | 0x8 | 0x20000):
            return
        if event.keysym == "F5":
            self.refresh_state()
            return "break"
        commands = {"plus": "VOL_UP", "minus": "VOL_DOWN", "m": "MUTE_TOGGLE", **KEYBOARD}
        if event.keysym in commands:
            self.send_key(commands[event.keysym])
            return "break"

    def sources_page(self):
        self.two_columns()
        inputs = self.card(
            self.body, "TV inputs", 0, 0, padx=(0, 7),
            subtitle="Switch HDMI, composite, or SmartCast home"
        )
        self.inputs = ttk.Combobox(inputs, state="disabled")
        self.inputs.pack(fill="x", pady=(0, 10))
        self.input_records = []
        row = tk.Frame(inputs, bg=PAPER)
        row.pack(fill="x")
        self.switch_button = self.button(row, "Switch input", self.switch_input, primary=True, enabled=False)
        self.switch_button.pack(side="left")
        self.button(row, "Refresh", self.load_inputs, enabled=bool(self.profile)).pack(side="right")

        apps = self.card(
            self.body, "SmartCast apps", 0, 1, padx=(7, 0),
            subtitle="Catalog filtered for your TV hardware and region"
        )
        self.app_names = []
        self.label(apps, "Search apps", size=9, fg=MUTED).pack(anchor="w")
        self.app_search = ttk.Entry(apps, state="disabled")
        self.app_search.pack(fill="x", pady=(4, 6))
        self.app_search.bind("<KeyRelease>", lambda _: self.filter_apps())
        self.apps = ttk.Combobox(apps, state="disabled")
        self.apps.pack(fill="x", pady=(0, 10))
        row = tk.Frame(apps, bg=PAPER)
        row.pack(fill="x")
        self.launch_button = self.button(row, "Launch app", self.launch_app, primary=True, enabled=False)
        self.launch_button.pack(side="left")
        self.button(row, "Load apps", self.load_apps, enabled=bool(self.profile)).pack(side="right")

        display = self.card(
            self.body, "Ambient display", 1, 0, span=2, pady=(14, 0),
            subtitle="Slate coast  ·  Frosted glass clock & calm focus timer on your TV"
        )
        preview_outer, preview = self.surface_box(
            display, fill=FIELD_BG, border="#2a2f35", top_border="#3a4047",
            outside=PAPER, radius=12, padx=18, pady=12
        )
        preview_outer.pack(fill="x", pady=(0, 12))
        self.label(preview, variable=self.clock_text, size=24, light=True, fg=INK, bg=FIELD_BG).pack(side="left")
        self.label(preview, variable=self.date_text, size=10, fg=MIST, bg=FIELD_BG).pack(side="left", padx=(16, 0))
        self.button(
            preview, "Preview in browser", lambda: webbrowser.open(DISPLAY_URL), outside=FIELD_BG, height=32
        ).pack(side="right")

        row = tk.Frame(display, bg=PAPER)
        row.pack(fill="x")
        for idx, (label_text, duration) in enumerate((("Show clock", 0), ("25 min focus", 25), ("5 min break", 5))):
            self.button(
                row, label_text, lambda m=duration: self.launch_display(m),
                primary=(idx == 0), enabled=bool(self.profile)
            ).pack(side="left", padx=(0, 8))
        self.button(
            row, "Custom focus timer…", self.custom_timer, enabled=bool(self.profile)
        ).pack(side="left")

        if self.profile:
            self.load_inputs()
        else:
            self.status.set("Select a paired TV to use inputs and apps.")

    def effects_page(self):
        self.two_columns()
        scare = self.card(
            self.body, "Scare Mode", 0, 0, padx=(0, 7),
            subtitle="Theatrical update sequence and terminal reveal"
        )
        self.label(
            scare,
            "Starts with a five-second blackout, runs a simulated firmware progress bar, "
            "and concludes automatically after a harmless terminal overlay.",
            fg=MIST,
            wrap=340,
        ).pack(fill="x")
        self.effect_actions(scare, "scare")

        tone = self.card(
            self.body, "Noisy Machine", 0, 1, padx=(7, 0),
            subtitle="Precision sine-wave audio generator"
        )
        self.label(
            tone,
            "Select Play tone on the TV. The panel goes dark during playback; press OK or Back to end.",
            fg=MIST,
            wrap=340,
        ).pack(fill="x", pady=(0, 6))
        GraphiteSlider(tone, "Frequency", self.tone_frequency, 80, 2000, unit="Hz").pack(fill="x", pady=(2, 4))
        GraphiteSlider(tone, "Output level", self.tone_volume, 0, 25, unit="%").pack(fill="x", pady=(2, 8))
        GraphiteSwitch(tone, "Play continuously", self.tone_continuous).pack(anchor="w", pady=(2, 0))
        self.effect_actions(tone, "tone")

        session = self.card(self.body, "Active TV session", 1, 0, span=2, pady=(14, 0))
        self.label(session, variable=self.effect_status, fg=MIST, wrap=640).pack(fill="x", pady=(0, 10))
        self.button(session, "Stop on TV", self.stop_effect).pack(anchor="w")

    def effect_actions(self, parent, mode):
        row = tk.Frame(parent, bg=PAPER)
        row.pack(fill="x", pady=(14, 0))
        self.button(
            row, "Open on TV", lambda: self.launch_effect(mode), primary=True, enabled=bool(self.profile)
        ).pack(side="left")
        self.button(
            row, "Preview on PC", lambda: webbrowser.open(self.effect_url(mode))
        ).pack(side="left", padx=8)

    def effect_url(self, mode):
        url = f"{DISPLAY_URL}modes.html?mode={mode}"
        if mode == "tone":
            url += f"&hz={self.tone_frequency.get()}&volume={self.tone_volume.get()}"
            if self.tone_continuous.get():
                url += "&duration=continuous"
        return url

    def launch_effect(self, mode):
        profile = self.profile
        if not profile:
            return
        if self.effect_target and profile != self.effect_target:
            self.stop_effect()
        url = self.effect_url(mode)
        config = AppConfig(app_id="17", name_space=4, message=url)

        async def open_effect(tv):
            if not await tv.get_power_state():
                return False
            await tv.launch_app_config(config)
            return True

        def launched(opened):
            if not opened:
                self.effect_status.set("Turn on the TV before starting an effect.")
                return
            self.effect = url
            self.effect_target = profile
            self.effect_status.set(f"Opened on {profile.name}. Exit or Home on the TV also ends the effect.")

        self.on_tv(open_effect, launched, "Opening TV effect…")

    def stop_effect(self):
        profile, url = self.effect_target, self.effect
        if not profile:
            self.effect_status.set("No TV effect is running.")
            return

        async def stop():
            async with smartcast.television(profile.address, profile.token) as tv:
                if await tv.get_power_state():
                    current = await tv.get_current_app_config()
                    if current and current.app_id == "17" and (not current.message or current.message == url):
                        await tv.send_key("SMARTCAST")

        def done(_):
            if self.effect == url and self.effect_target == profile:
                self.effect = self.effect_target = None
                self.effect_status.set("TV effect stopped.")

        self.submit(self.tv_jobs, lambda: asyncio.run(stop()), done)

    def custom_timer(self):
        def available(supporter):
            if not supporter:
                self.status.set("Custom timers are available with Community Pro in Account.")
                return
            minutes = simpledialog.askinteger("Focus timer", "Minutes (1–180)", minvalue=1, maxvalue=180, parent=self.root)
            if minutes:
                self.launch_display(minutes)

        self.account_job(self.account.has_supporter, available)

    def launch_display(self, minutes):
        url = DISPLAY_URL + (f"#{minutes}" if minutes else "")
        config = AppConfig(app_id="17", name_space=4, message=url)
        self.on_tv(
            lambda tv: tv.launch_app_config(config),
            lambda _: self.status.set("Ambient display requested. Press Home on the TV to exit."),
            "Opening the ambient display…",
        )

    def load_inputs(self):
        combo = self.inputs

        def loaded(records):
            if not combo.winfo_exists():
                return
            self.input_records = records
            labels = [
                f"{item.meta_name} ({item.name})" if item.meta_name and item.meta_name != item.name else item.name
                for item in records
            ]
            combo.configure(values=labels, state="readonly" if labels else "disabled")
            if labels:
                combo.current(next((n for n, item in enumerate(records) if item.is_current), 0))
                self.switch_button.state(["!disabled"])
            else:
                combo.set("")
                self.switch_button.state(["disabled"])
            self.status.set("Inputs updated." if labels else "The TV reported no inputs.")

        self.on_tv(lambda tv: tv.get_inputs(), loaded, "Loading inputs…")

    def switch_input(self):
        choice = self.inputs.current()
        if choice >= 0:
            item = self.input_records[choice]

            def finished(confirmed):
                self.refresh_state(quiet=True)
                self.status.set(
                    f"Switched to {item.name}." if confirmed else "The TV has not confirmed the new input yet."
                )

            self.on_tv(lambda tv: smartcast.select_input(tv, item), finished, f"Switching to {item.name}…")

    def load_apps(self):
        combo = self.apps

        def loaded(records):
            if not combo.winfo_exists():
                return
            self.app_names = sorted({item.name for item in records}, key=str.casefold)
            self.app_search.configure(state="normal" if self.app_names else "disabled")
            self.filter_apps()
            if not self.app_names:
                self.status.set("No catalog apps are available for this TV.")

        self.on_tv(lambda tv: tv.list_available_apps(), loaded, "Loading the SmartCast app catalog…")

    def filter_apps(self):
        query = self.app_search.get().strip().casefold()
        matches = [name for name in self.app_names if query in name.casefold()]
        selected = self.apps.get()
        self.apps.configure(values=matches, state="readonly" if matches else "disabled")
        if matches:
            self.apps.current(matches.index(selected) if selected in matches else 0)
        else:
            self.apps.set("")
        self.launch_button.state(["!disabled" if matches else "disabled"])
        self.status.set(f"{len(matches)} of {len(self.app_names)} apps shown.")

    def launch_app(self):
        name = self.apps.get()
        if name:
            self.on_tv(
                lambda tv: tv.launch_app(name),
                lambda _: self.status.set(f"Sent launch request for {name}."),
                f"Opening {name}…",
            )

    def devices_page(self):
        self.two_columns()
        saved = self.card(
            self.body, "Saved TVs", 0, 0, padx=(0, 7),
            subtitle="Double-click a paired television to switch active target"
        )
        self.saved_list = self.device_list(saved, height=5)
        for n, item in enumerate(self.profiles.devices):
            active = "  ●" if self.profile and item.address == self.profile.address else ""
            self.saved_list.insert("", "end", iid=str(n), values=(item.name + active, item.address))
            if active:
                self.saved_list.selection_set(str(n))
        self.saved_list.bind("<Double-1>", lambda _: self.use_saved())
        row = tk.Frame(saved, bg=PAPER)
        row.pack(fill="x", pady=(10, 0))
        self.button(row, "Use TV", self.use_saved, primary=True, enabled=bool(self.profiles.devices)).pack(side="left")
        self.button(row, "Read details", self.show_tv_info, enabled=bool(self.profile)).pack(side="left", padx=8)
        self.button(row, "Forget", self.forget_tv, enabled=bool(self.profiles.devices)).pack(side="right")
        self.details = self.label(saved, "", size=9, fg=MIST, wrap=320)
        self.details.pack(fill="x", pady=(10, 0))

        pairing = self.card(
            self.body, "Pair a TV", 0, 1, padx=(7, 0),
            subtitle="Enter a local IPv4 address or discover SmartCast devices"
        )
        self.label(pairing, "Display name", size=9, fg=MIST).pack(fill="x")
        self.tv_name = ttk.Entry(pairing)
        self.tv_name.pack(fill="x", pady=(3, 9))
        self.label(pairing, "TV IPv4 address (optional :port)", size=9, fg=MIST).pack(fill="x")
        self.tv_host = ttk.Entry(pairing)
        self.tv_host.pack(fill="x", pady=(3, 10))
        self.pair_button = self.button(pairing, "Request PIN", self.request_pin, primary=True)
        self.pair_button.pack(anchor="w")

        tk.Frame(pairing, bg=BORDER, height=1).pack(fill="x", pady=14)
        search = tk.Frame(pairing, bg=PAPER)
        search.pack(fill="x", pady=(0, 8))
        self.label(search, "TVs on this network", bold=True).pack(side="left")
        self.search_button = self.button(search, "Find TVs", self.discover_tvs, height=32)
        self.search_button.pack(side="right")
        self.found_list = self.device_list(pairing, height=4)
        self.found_list.bind("<<TreeviewSelect>>", self.fill_pair_form)

    def device_list(self, parent, height):
        container = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
        container.pack(fill="x")
        inner = tk.Frame(container, bg=FIELD_BG)
        inner.pack(fill="x")
        tree = ttk.Treeview(inner, columns=("name", "address"), show="headings", height=height, selectmode="browse")
        tree.heading("name", text="Name", anchor="w")
        tree.heading("address", text="Address", anchor="w")
        tree.column("name", width=160, minwidth=80)
        tree.column("address", width=130, minwidth=110)
        scroll = ttk.Scrollbar(inner, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="x", expand=True)
        return tree

    def selected_profile(self):
        selected = self.saved_list.selection()
        return self.profiles.devices[int(selected[0])] if selected else None

    def use_saved(self):
        if profile := self.selected_profile():
            previous = self.profiles.active
            self.profiles.active = profile.address
            try:
                self.profiles.save()
            except OSError as exc:
                self.profiles.active = previous
                self.report_error(exc)
                return
            self.activate(profile)

    def forget_tv(self):
        if not (profile := self.selected_profile()):
            return
        if not messagebox.askyesno("Forget TV", f"Remove the saved pairing for {profile.name} on this PC?", parent=self.root):
            return
        old_devices, old_active = self.profiles.devices, self.profiles.active
        active_profile = self.profile
        self.profiles.devices = [item for item in old_devices if item.address != profile.address]
        if active_profile and active_profile.address == profile.address:
            active_profile = next(iter(self.profiles.devices), None)
        self.profiles.active = active_profile.address if active_profile else ""
        try:
            self.profiles.save()
        except OSError as exc:
            self.profiles.devices, self.profiles.active = old_devices, old_active
            self.report_error(exc)
            return
        self.activate(active_profile, page="TVs")

    def activate(self, profile, page="Remote"):
        self.profile = profile
        self.telemetry = None
        self.connection = "Connecting" if profile else "No TV selected"
        self.render_device()
        self.show(page)
        if profile:
            self.refresh_state()
        else:
            self.status.set("No TV selected.")

    def fill_pair_form(self, _event):
        if selected := self.found_list.selection():
            name, address = self.found_list.item(selected[0], "values")
            self.set_pair_form(name, address)

    def set_pair_form(self, name, address):
        for entry, value in ((self.tv_name, name), (self.tv_host, address)):
            entry.delete(0, "end")
            entry.insert(0, value)

    def discover_tvs(self):
        button, tree = self.search_button, self.found_list
        button.state(["disabled"])
        self.status.set("Looking for SmartCast TVs on this network…")

        def found(devices):
            if not tree.winfo_exists():
                return
            tree.delete(*tree.get_children())
            seen = set()
            for item in devices:
                try:
                    address = tv_address(item.host)
                except ValueError:
                    continue
                if address not in seen:
                    seen.add(address)
                    tree.insert("", "end", values=((item.name or item.model or "VIZIO TV")[:45], address))
            self.status.set(f"Found {len(seen)} device(s)." if seen else "No TVs found. Enter the TV's address manually.")

        self.submit(self.tv_jobs, lambda: asyncio.run(discover(timeout=4)), found, final=lambda: self.enable(button))

    def request_pin(self):
        try:
            address = tv_address(self.tv_host.get())
        except ValueError as exc:
            self.status.set(str(exc))
            return
        existing = next((item for item in self.profiles.devices if item.address == address), None)
        name = self.tv_name.get().strip()[:45] or (existing.name if existing else "VIZIO TV")
        device_id = self.profiles.device_id
        button = self.pair_button
        button.state(["disabled"])
        self.status.set(f"Requesting a PIN from {name}…")

        def cancel(done="Pairing canceled."):
            self.submit(
                self.tv_jobs,
                lambda: asyncio.run(smartcast.cancel_pair(address, device_id)),
                lambda _: self.status.set(done),
                error=lambda _: self.status.set(done),
                final=lambda: self.enable(button),
            )

        def challenge_ready(challenge):
            if not button.winfo_exists():
                cancel()
                return
            pin = simpledialog.askstring("Pair VizioControl", f"Enter the PIN shown on {name}.", parent=self.root)
            if pin is None:
                cancel()
                return
            pin = pin.strip()
            if not (pin.isascii() and pin.isdecimal() and 4 <= len(pin) <= 8):
                cancel("The PIN must contain only the digits shown on the TV. Request a new PIN.")
                return

            def paired(token):
                profile = Profile(name, address, token)
                self.profiles.set_device(profile)
                self.activate(profile)
                if self.sync_key and not self.account_busy:
                    self.sync_pairings()

            def rejected(exc):
                self.submit(
                    self.tv_jobs,
                    lambda: asyncio.run(smartcast.cancel_pair(address, device_id)),
                    lambda _: None,
                    error=lambda _: None,
                )
                self.report_error(exc, pairing=True)

            self.status.set("Confirming pairing…")
            self.submit(
                self.tv_jobs,
                lambda: asyncio.run(smartcast.finish_pair(address, device_id, challenge, pin)),
                paired,
                error=rejected,
                final=lambda: self.enable(button),
            )

        def begin_failed(exc):
            self.report_error(exc, pairing=True)
            self.enable(button)

        self.submit(self.tv_jobs, lambda: asyncio.run(smartcast.begin_pair(address, device_id)), challenge_ready, error=begin_failed)

    def show_tv_info(self):
        label = self.details
        profile = self.profile

        def loaded(values):
            if label.winfo_exists():
                model, firmware = values
                label.configure(text=f"Model: {model}   ·   Firmware: {firmware}   ·   Address: {profile.address}")
                self.status.set("TV details updated.")

        self.on_tv(smartcast.device_info, loaded, "Reading TV details…")

    def account_page(self):
        self.body.columnconfigure(0, weight=1)
        panel = self.card(self.body, "Manage account" if self.account_identity else "Account", 0, 0)
        self.label(panel, variable=self.account_note, fg=MIST).pack(anchor="w", pady=(0, 10))
        if not self.account_identity and self.account.file.is_file() and self.account_mode == "login" and not self.account_busy:
            self.account_note.set("Checking your saved sign-in…")
            self.account_job(self.account_summary, self.account_ready, failure=self.account_problem)
        if not self.account_identity or self.account_mode == "password":
            self.account_form(panel)
            return
        row = tk.Frame(panel, bg=PAPER)
        row.pack(fill="x")
        self.button(row, "Set or change password", lambda: self.show_account_mode("password")).pack(side="left")
        self.button(row, "Sign out", lambda: self.account_job(self.account.sign_out, self.account_logout)).pack(
            side="left", padx=8
        )

        backup = self.card(
            self.body, "Pairing backup", 1, 0, pady=(12, 0),
            subtitle="End-to-end encrypted with your personal Fernet recovery key"
        )
        self.label(
            backup,
            "Back up paired TVs to your account. Keep your .key file safe to restore pairings on another PC.",
            fg=MIST,
            wrap=640,
        ).pack(anchor="w")
        row = tk.Frame(backup, bg=PAPER)
        row.pack(fill="x", pady=(12, 0))
        for label_text, callback in (
            ("Save a new key", self.save_recovery_key),
            ("Back up TVs", lambda: self.cloud_backup(False)),
            ("Restore TVs", lambda: self.cloud_backup(True)),
        ):
            self.button(row, label_text, callback).pack(side="left", padx=(0, 8))
        self.button(
            row,
            "Disable auto backup" if self.sync_key else "Enable auto backup",
            self.enable_sync,
            primary=not bool(self.sync_key),
        ).pack(side="left")

        community = self.card(self.body, "Community Pro", 2, 0, pady=(12, 0))
        self.label(community, variable=self.supporter_note, bold=True, fg=ACCENT).pack(anchor="w", pady=(0, 3))
        self.label(
            community,
            "Unlock custom ambient focus timers by sharing VizioControl. Optional donations go directly to Direct Relief.",
            fg=MIST,
            wrap=660,
        ).pack(anchor="w")
        row = tk.Frame(community, bg=PAPER)
        row.pack(fill="x", pady=(10, 0))
        self.button(row, "Donate to Direct Relief", lambda: webbrowser.open("https://www.directrelief.org/donate"), primary=True).pack(side="left")
        self.button(row, "Copy project link", self.copy_link).pack(side="left", padx=8)
        self.button(row, "I shared the project", lambda: self.activate_supporter("sharing")).pack(side="left")
        self.button(row, "I donated", lambda: self.activate_supporter("donation")).pack(side="left", padx=8)

    def activate_supporter(self, route):
        def claim():
            self.account.claim_supporter(route)
            return self.account_summary()

        self.account_job(claim, self.account_ready)

    def show_account_mode(self, mode):
        self.account_mode = mode
        self.show("Account")

    def account_form(self, panel):
        mode = self.account_mode
        fields = {
            "login": ("Email", "Password"),
            "create": ("Email", "Password", "Confirm password"),
            "password": ("Current password (if set)", "New password", "Confirm password"),
            "recover": ("Email",),
            "reset": ("Recovery code", "New password", "Confirm password"),
        }[mode]
        entries = {}
        for name in fields:
            self.label(panel, name, size=9, fg=MIST).pack(anchor="w")
            entry = ttk.Entry(panel, show="" if name in {"Email", "Recovery code"} else "•", width=38)
            entry.pack(anchor="w", pady=(3, 9))
            entries[name] = entry

        def submit():
            values = {name: entry.get() for name, entry in entries.items()}
            password = values.get("New password", values.get("Password", ""))
            if "Confirm password" in values and values["Confirm password"] != password:
                self.account_note.set("The passwords don’t match.")
                return
            if mode == "recover":
                email = values["Email"].strip()

                def sent(token):
                    self.password_reset = (email, token)
                    self.account_note.set("If an account exists for this email, a recovery code is on its way.")
                    if self.page == "Account":
                        self.show_account_mode("reset")

                self.account_job(lambda: self.account.request_password_reset(email), sent, failure=self.account_problem)
                return

            def work():
                if mode == "password":
                    self.account.update_password(password, values["Current password (if set)"])
                elif mode == "reset":
                    email, token = self.password_reset
                    self.account.reset_password(email, token, values["Recovery code"], password)
                else:
                    self.account.password_login(values["Email"], password, create=mode == "create")
                return self.account_summary()

            self.account_job(work, self.account_ready, failure=self.account_problem)

        action = {
            "login": "Log in",
            "create": "Create account",
            "password": "Save password",
            "recover": "Send recovery code",
            "reset": "Reset password and log in",
        }[mode]
        btn_row = tk.Frame(panel, bg=PAPER)
        btn_row.pack(anchor="w", pady=(4, 0))
        self.button(btn_row, action, submit, primary=True).pack(side="left")
        alternate = "create" if mode == "login" else "login"
        other = "Create an account" if mode == "login" else "Back"
        self.button(btn_row, other, lambda: self.show_account_mode(alternate)).pack(side="left", padx=8)
        if mode in {"login", "create", "reset"}:
            recover_label = "Request a new code" if mode == "reset" else "Forgot password?"
            self.button(btn_row, recover_label, lambda: self.show_account_mode("recover"), subtle=True).pack(side="left")
        for entry in entries.values():
            entry.bind("<Return>", lambda _: submit())

    def account_problem(self, error):
        if isinstance(error, SessionExpired):
            self.account.clear_session()
            self.account_identity = self.sync_key = None
            self.account_mode = "login"
            if self.page == "Account":
                self.show("Account")
        self.account_note.set(str(error) if isinstance(error, AccountError) else "Could not contact Appwrite.")

    def account_ready(self, result):
        email, backup, active, count, sync_key = result
        self.account_identity = email
        self.password_reset = None
        self.sync_key = sync_key
        self.account_mode = "login"
        self.account_note.set(f"Signed in as {email}  ·  " + ("TV backup saved" if backup else "No TV backup yet"))
        total = f"{count:,} supporter accounts" if count is not None else "Supporter count unavailable"
        self.supporter_note.set(f"{'Community Pro active' if active else 'Free account'}  ·  {total}")
        if self.page == "Account":
            self.show("Account")

    def account_logout(self, _):
        self.account_identity = self.sync_key = None
        self.account_note.set("Signed out on this PC.")
        if self.page == "Account":
            self.show_account_mode("login")

    def copy_link(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(PROJECT_URL)
        self.status.set("Project link copied.")

    def account_summary(self):
        user = self.account.call("GET", "")
        preferences = self.account.call("GET", "/prefs")
        try:
            count = self.account.supporter_count()
        except Exception:
            count = None
        return (
            user["email"],
            bool(preferences.get("tvBackup")),
            preferences.get("supporter") in {"sharing", "donation"},
            count,
            self.account.sync_settings(user["email"]),
        )

    def account_job(self, operation, success, *, failure=None):
        if self.account_busy:
            self.status.set("An account request is already running.")
            return
        self.account_busy = True
        self.status.set("Contacting the account service…")

        def done(result):
            self.account_busy = False
            self.status.set("Account request completed.")
            success(result)

        def failed(error):
            self.account_busy = False
            self.status.set(str(error) if isinstance(error, AccountError) else "Could not complete the account request.")
            if failure:
                failure(error)

        self.submit(self.update_jobs, operation, done, error=failed)

    def enable_sync(self):
        if self.sync_key:
            self.account.sync_file.unlink(missing_ok=True)
            self.sync_key = None
            self.show("Account")
            self.status.set("Automatic backup turned off.")
            return
        path = filedialog.askopenfilename(
            parent=self.root, title="Choose your saved recovery key", filetypes=[("Recovery key", "*.key")]
        )
        if not path:
            return
        try:
            with Path(path).open("rb") as file:
                key = file.read(64).strip()
            Fernet(key)
        except (OSError, ValueError):
            self.status.set("This file does not contain a valid recovery key.")
            return
        if self.profiles.devices:
            self.sync_pairings(key)
        else:
            identity = self.account_identity

            def work():
                devices = self.account.restore(key)
                self.account.save_sync_settings(identity, key)
                return devices

            def restored(devices):
                self.sync_key = key
                self.restore_devices(devices)

            self.account_job(work, restored, failure=self.account_problem)

    def resume_cloud_pairings(self):
        def work():
            summary = self.account_summary()
            key = summary[-1]
            return summary, self.account.restore(key) if key and not self.profiles.devices else []

        def loaded(result):
            summary, devices = result
            self.account_ready(summary)
            if devices and not self.profiles.devices:
                self.profiles.set_device(devices[0])
                for device in devices[1:]:
                    self.profiles.set_device(device)
                self.activate(devices[0])
                self.status.set("Restored your saved TV pairing from Appwrite.")

        self.account_job(work, loaded, failure=self.account_problem)

    def sync_pairings(self, key=None):
        key = key or self.sync_key
        devices = list(self.profiles.devices)
        if not key or not devices:
            return

        def work():
            self.account.backup(devices, self.profiles.device_id, key)
            self.account.save_sync_settings(self.account_identity, key)
            return self.account_summary()

        self.account_job(work, self.account_ready, failure=self.account_problem)

    def save_recovery_key(self):
        path = filedialog.asksaveasfilename(
            parent=self.root,
            initialfile="VizioControl-recovery.key",
            title="Save a new recovery key",
            defaultextension=".key",
        )
        if path:
            try:
                with Path(path).open("xb") as file:
                    file.write(Fernet.generate_key())
                self.status.set("Recovery key saved. Keep it somewhere private.")
            except OSError:
                self.status.set("Choose a new writable file for the recovery key.")

    def cloud_backup(self, restore):
        if not restore and not self.profiles.devices:
            self.status.set("Pair a TV before creating a backup.")
            return
        path = filedialog.askopenfilename(
            parent=self.root, title="Select your VizioControl recovery key", filetypes=[("Recovery key", "*.key")]
        )
        if not path:
            return
        try:
            with Path(path).open("rb") as file:
                key = file.read(64).strip()
            Fernet(key)
        except (ValueError, OSError):
            self.status.set("This file does not contain a valid recovery key.")
            return
        if restore:
            self.account_job(lambda: self.account.restore(key), self.restore_devices)
        else:
            devices = list(self.profiles.devices)
            self.account_job(
                lambda: self.account.backup(devices, self.profiles.device_id, key),
                lambda _: self.account_note.set("Encrypted TV backup saved."),
            )

    def restore_devices(self, recovered):
        if not messagebox.askyesno(
            "Restore pairings",
            f"Merge {len(recovered)} saved TVs into this PC? Matching addresses will be replaced.",
            parent=self.root,
        ):
            return
        old = self.profiles.devices
        combined = {p.address: p for p in old}
        combined.update({p.address: p for p in recovered})
        self.profiles.devices = list(combined.values())
        try:
            self.profiles.save()
        except OSError:
            self.profiles.devices = old
            raise
        active = self.profile.address if self.profile else self.profiles.active
        self.activate(combined.get(active) or next(iter(combined.values()), None), page="TVs")
        self.status.set(f"Restored {len(recovered)} saved TVs.")

    def settings_page(self):
        self.body.columnconfigure(0, weight=1)
        settings = self.card(
            self.body, "Software updates", 0, 0, pady=(0, 14),
            subtitle="SHA-256 verified against official GitHub Release digests"
        )
        self.automatic = tk.BooleanVar(value=self.profiles.auto_updates)
        GraphiteSwitch(
            settings,
            "Automatically install verified updates at startup",
            self.automatic,
            command=self.toggle_updates,
        ).pack(anchor="w")
        self.update_detail = self.label(settings, self.update_message, fg=MIST, wrap=665)
        self.update_detail.pack(fill="x", pady=(10, 12))
        actions = tk.Frame(settings, bg=PAPER)
        actions.pack(fill="x")
        self.check_button = self.button(
            actions, "Check now", lambda: self.check_for_updates(manual=True), enabled=not self.update_busy
        )
        self.check_button.pack(side="left")
        update_label = "Install and restart" if getattr(sys, "frozen", False) else "Open release"
        self.install_button = self.button(
            actions,
            update_label,
            self.install_update,
            primary=True,
            enabled=bool(self.release) and not self.update_busy,
        )
        self.install_button.pack(side="left", padx=8)

        about = self.card(self.body, "About", 1, 0)
        about_head = tk.Frame(about, bg=PAPER)
        about_head.pack(fill="x", pady=(0, 8))
        tk.Label(about_head, image=self.brand_small, bg=PAPER, bd=0).pack(side="left", padx=(0, 12))
        about_titles = tk.Frame(about_head, bg=PAPER)
        about_titles.pack(side="left")
        self.label(about_titles, f"VizioControl {VERSION}  ·  Graphite Edition", bold=True).pack(anchor="w")
        self.label(about_titles, f"Created by The Decrypter (@{OWNER})", size=9, fg=MUTED).pack(anchor="w", pady=(1, 0))
        self.label(
            about,
            "An independent Windows remote and coastal ambient display suite for compatible VIZIO SmartCast TVs.",
            fg=MIST,
            wrap=650,
        ).pack(fill="x", pady=(2, 12))
        self.button(about, "View project on GitHub", lambda: webbrowser.open(PROJECT_URL)).pack(anchor="w")

    def toggle_updates(self):
        previous = self.profiles.auto_updates
        self.profiles.auto_updates = self.automatic.get()
        try:
            self.profiles.save()
        except OSError as exc:
            self.profiles.auto_updates = previous
            self.automatic.set(previous)
            self.report_error(exc)

    def update_ui(self, message):
        self.update_message = message
        if self.page == "Settings":
            self.update_detail.configure(text=message)
            self.check_button.state(["disabled" if self.update_busy else "!disabled"])
            self.install_button.state(["!disabled" if self.release and not self.update_busy else "disabled"])

    def check_for_updates(self, manual=False):
        if self.update_busy:
            return
        self.update_busy = True
        self.update_ui("Checking GitHub Releases…")

        def loaded(release):
            self.update_busy = False
            self.release = release
            message = f"Version {release.tag.removeprefix('v')} is available." if release else "You are up to date."
            self.update_ui(message)
            if release and not manual and self.profiles.auto_updates and getattr(sys, "frozen", False):
                self.install_update()
                return
            if manual or release:
                self.status.set(message + (" Open Settings to update." if release and self.page != "Settings" else ""))

        def failed(_error):
            self.update_busy = False
            self.update_ui("Could not check for updates. Try again later.")
            if manual:
                self.status.set(self.update_message)

        self.submit(self.update_jobs, updates.check, loaded, error=failed)

    def install_update(self):
        release = self.release
        if not release or self.update_busy:
            return
        if not getattr(sys, "frozen", False):
            webbrowser.open(f"{PROJECT_URL}/releases/tag/{release.tag}")
            return
        self.update_busy = self.installing = True
        self.update_ui("Downloading and verifying the update…")
        self.status.set(self.update_message)

        def installed(helper):
            updates.start(helper, release)
            self.close(force=True)

        def failed(error):
            self.update_busy = self.installing = False
            reason = str(error) if isinstance(error, OSError) and error.errno is None else "Try again later."
            self.update_ui(f"Could not install the update. {reason}")
            self.status.set(self.update_message)

        self.submit(self.update_jobs, lambda: updates.stage(release), installed, error=failed)

    def refresh_state(self, quiet=False):
        profile = self.profile
        if not profile or self.polling_profile is profile:
            return
        self.polling_profile = profile

        def loaded(state):
            self.telemetry = state
            self.connection = "Connected"
            self.render_device()
            if not quiet:
                self.status.set("TV status updated.")

        def finished():
            if self.polling_profile is profile:
                self.polling_profile = None

        self.on_tv(smartcast.state, loaded, "" if quiet else "Reading TV status…", final=finished, quiet=quiet)

    def poll(self):
        if not self.pending_commands:
            self.refresh_state(quiet=True)
        self._schedule(20000, self.poll)

    def send_key(self, key):
        if not self.profile or self.pending_commands >= 12:
            return
        self.pending_commands += 1

        def finished():
            self.pending_commands -= 1
            if self.pending_commands == 0 and self.refresh_after_commands:
                self.refresh_after_commands = False
                if self.connection == "Connected":
                    self.refresh_state(quiet=True)

        def sent(_):
            if key.startswith(("MUTE", "VOL", "POW")):
                self.refresh_after_commands = True
            self.status.set("Command sent.")

        self.on_tv(lambda tv: tv.send_key(key), sent, "", final=finished)

    def on_tv(self, operation, success, message, *, final=None, quiet=False):
        profile = self.profile
        if not profile:
            return
        if message:
            self.status.set(message)

        async def run():
            async with smartcast.television(profile.address, profile.token) as tv:
                return await operation(tv)

        def completed(value):
            if self.profile is profile:
                self.connection = "Connected"
                self.render_device()
                success(value)

        def failed(error):
            if self.profile is not profile:
                return
            if isinstance(error, (VizioConnectionError, VizioAuthError)):
                self.connection = "Pairing required" if isinstance(error, VizioAuthError) else "TV unavailable"
                self.telemetry = None
                self.render_device()
            if not quiet:
                self.report_error(error)

        self.submit(self.tv_jobs, lambda: asyncio.run(run()), completed, error=failed, final=final)

    def submit(self, executor, job, success, *, error=None, final=None):
        future = executor.submit(job)
        future.add_done_callback(lambda done: self.events.put((done, success, error or self.report_error, final)))

    def dispatch(self):
        while not self.events.empty():
            future, success, error, final = self.events.get()
            try:
                success(future.result())
            except Exception as exc:
                error(exc)
            finally:
                if final:
                    final()
        if self.root.winfo_exists():
            self._schedule(50, self.dispatch)

    def enable(self, button):
        if button.winfo_exists():
            button.state(["!disabled"])

    def report_error(self, error, pairing=False):
        if isinstance(error, VizioBusyError):
            message = "The TV is busy. Dismiss any pairing dialog, wait a moment and try again."
        elif isinstance(error, VizioAuthError):
            message = "Pairing was refused. Check the TV PIN and try again." if pairing else "Pair this TV again from TVs."
        elif isinstance(error, VizioConnectionError):
            message = "TV unavailable. Check its power, address and network."
        elif isinstance(error, VizioError):
            message = "The TV could not complete this request."
        elif isinstance(error, OSError):
            message = "VizioControl could not save the local settings."
        else:
            logging.getLogger(__name__).error("Operation failed with %s", type(error).__name__)
            message = "The request could not be completed."
        self.status.set(message)

    def _schedule(self, delay_ms, callback):
        if self.root.winfo_exists():
            def invoke():
                self._after_ids.discard(aid)
                callback()
            aid = self.root.after(delay_ms, invoke)
            self._after_ids.add(aid)
            return aid
        return None

    def close(self, force=False):
        if self.installing and not force:
            self.status.set("The update is being prepared. VizioControl will restart shortly.")
            return
        for aid in getattr(self, "_after_ids", ()):
            with suppress(tk.TclError):
                self.root.after_cancel(aid)
        self._after_ids.clear()
        self.tv_jobs.shutdown(wait=False, cancel_futures=True)
        self.update_jobs.shutdown(wait=False, cancel_futures=True)
        self.root.quit()


def verify_install():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        root = tk.Tk()
        root.withdraw()
        panel = ControlPanel(root, Profiles(path, path / "legacy.json"), start_background=False)
        try:
            panel.startup()
            panel.show("TV Effects")
            root.update_idletasks()
        finally:
            panel.close()
            root.destroy()


def main():
    if sys.platform == "win32":
        with suppress(Exception):
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    mutex = kernel.CreateMutexW(None, 0, "Local\\VizioControl-d4a08708")
    already_running = ctypes.get_last_error() == 183
    try:
        root = tk.Tk()
        if already_running:
            root.withdraw()
            messagebox.showinfo("VizioControl", "VizioControl is already running.", parent=root)
        else:
            panel = ControlPanel(root, Profiles())
            panel.startup()
            root.mainloop()
        root.destroy()
    finally:
        if mutex:
            kernel.CloseHandle(mutex)
