# ==============================================================================
# Remote Dash Hub - Valt87 theme
# Web dashboard for OpenRGB lighting, LibreHardwareMonitor sensors, Steam launcher,
# media and weather. Run:  python Valt87_RDH.py   then open http://localhost:5010
# Setup guide: README.md
# ==============================================================================

import os
import sys
import time
import threading
import datetime
import re
import json
import subprocess
import psutil
import requests
from flask import Flask, jsonify, Response, request
from flask_socketio import SocketIO, emit
from openrgb import OpenRGBClient
from openrgb.utils import RGBColor

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or os.urandom(16).hex()

socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# ---- Settings (override with environment variables if you like) ----
OPENRGB_HOST = os.environ.get('OPENRGB_HOST', '127.0.0.1')       # OpenRGB SDK server
OPENRGB_PORT = int(os.environ.get('OPENRGB_PORT', 6742))
LHM_URL = os.environ.get('LHM_URL', 'http://localhost:8085/data.json')   # LibreHardwareMonitor web server
WEB_PORT = int(os.environ.get('PORT', 5010))                      # dashboard port
APP_VERSION = '1.0.12'
UPDATE_REPO = os.environ.get('UPDATE_REPO', 'skydev1975-coder/Valt87_RemoteDashHub')                   # 'user/repo' on GitHub; only used when someone clicks 'Check for updates'

orgb_client = None
is_connected = False
lock = threading.Lock()
_rgb_write_lock = threading.Lock()   # only one thread talks to OpenRGB at a time
_direct_mode_done = set()           # devices already switched to Direct mode (reset on reconnect)

# Safely initialize NVIDIA GPU library
try:
    from pynvml import *
    nvmlInit()
    HAS_NVIDIA = True
except Exception:
    HAS_NVIDIA = False

# Default lighting state
TEMPORARY_PRIMARY_STATE = {
    'deviceId': 'all',
    'zoneId': 'all',
    'color': '#FFAA00',
    'brightness': 100
}

PRIMARY_VIBRANT_SWATCHES = [
    {"name": "Safe Blackout", "hex": "#000000"},
    {"name": "Neon Pink", "hex": "#FF007F"},
    {"name": "Cyan", "hex": "#00F0FF"},
    {"name": "Acid Green", "hex": "#39FF14"},
    {"name": "Electric Purple", "hex": "#D500F9"},
    {"name": "Overclock Orange", "hex": "#FFAA00"},
    {"name": "Deep Cobalt", "hex": "#0044FF"},
    {"name": "Solid White", "hex": "#FFFFFF"},
]

def get_rgb_client():
    """Thread-safe client initialization with connection pooling."""
    global orgb_client, is_connected
    with lock:
        if not is_connected or orgb_client is None:
            try:
                orgb_client = OpenRGBClient(OPENRGB_HOST, OPENRGB_PORT, name="OpenRGB-AnimatedUI")
                _direct_mode_done.clear()
                is_connected = True
                print(f"[OpenRGB] Connected to SDK Server at {OPENRGB_HOST}:{OPENRGB_PORT}")
            except Exception as e:
                is_connected = False
                orgb_client = None
                print(f"[OpenRGB] SDK Connection Attempt Failed: {e}")
    return orgb_client

def hex_to_rgb(hex_str):
                                                              
    try:
        hex_str = hex_str.lstrip('#')
        return tuple(int(hex_str[i:i+2], 16) for i in (0, 2, 4))
    except Exception:
        return (255, 176, 0)

def set_device_direct_mode(dev_obj):
                                                                     
    if id(dev_obj) in _direct_mode_done:
        return
    try:
        _direct_mode_done.add(id(dev_obj))
        if hasattr(dev_obj, 'modes') and dev_obj.modes:
            current_mode = getattr(dev_obj, 'active_mode', None)
            if current_mode is not None and isinstance(current_mode, int) and current_mode < len(dev_obj.modes):
                current_name = getattr(dev_obj.modes[current_mode], 'name', '').lower()
                if current_name in ['direct', 'static', 'custom']:
                    return

            for mode_idx, mode in enumerate(dev_obj.modes):
                mode_name = getattr(mode, 'name', '').lower()
                if mode_name in ['direct', 'static', 'custom']:
                    dev_obj.set_mode(mode_idx)
                    break
    except Exception:
        pass

def apply_color_to_target(device_id, zone_id, r, g, b):
                                                                 
    global is_connected
    client = get_rgb_client()
    if not client or not is_connected:
        return
    
    try:
        rgb_color = RGBColor(r, g, b)
        raw_devices = getattr(client, 'devices', []) or []

        if device_id == 'all':
            for dev_obj in raw_devices:
                set_device_direct_mode(dev_obj)
                zones = getattr(dev_obj, 'zones', [])
                if zones:
                    for zone in zones:
                        leds = getattr(zone, 'leds', [])
                        for led in leds:
                            try:
                                led.set_color(rgb_color)
                            except Exception:
                                pass
                else:
                    try:
                        dev_obj.set_color(rgb_color)
                    except Exception:
                        pass
        else:
            d_idx = int(device_id)
            if d_idx < len(raw_devices):
                dev_obj = raw_devices[d_idx]
                set_device_direct_mode(dev_obj)
                zones = getattr(dev_obj, 'zones', [])
                if str(zone_id) == 'all':
                    # whole device: every zone, or the device itself when it has no zones
                    if zones:
                        for zone in zones:
                            for led in getattr(zone, 'leds', []):
                                try:
                                    led.set_color(rgb_color)
                                except Exception:
                                    pass
                    else:
                        try:
                            dev_obj.set_color(rgb_color)
                        except Exception:
                            pass
                else:
                    z_idx = int(zone_id)
                    if zones and z_idx < len(zones):
                        for led in getattr(zones[z_idx], 'leds', []):
                            try:
                                led.set_color(rgb_color)
                            except Exception:
                                pass
    except Exception as err:
        print(f"[OpenRGB Error] Device write failed: {err}")
        is_connected = False

# ---- Color updates: the newest request wins. A fast slider sends many events; only the latest
#      value per target is written, one at a time, so OpenRGB is never flooded or hit from two threads. ----
_color_pending = {}
_color_pending_lock = threading.Lock()
_color_event = threading.Event()

def queue_color_update(device_id, zone_id, r, g, b):
    key = (device_id, zone_id)
    with _color_pending_lock:
        _color_pending.pop(key, None)          # re-insert so the newest request is applied last
        _color_pending[key] = (r, g, b)
    _color_event.set()

def _color_worker():
    while True:
        _color_event.wait()
        time.sleep(0.04)                       # let a burst of slider events collapse into one write
        with _color_pending_lock:
            batch = list(_color_pending.items())
            _color_pending.clear()
            _color_event.clear()
        for (device_id, zone_id), (r, g, b) in batch:
            try:
                with _rgb_write_lock:
                    apply_color_to_target(device_id, zone_id, r, g, b)
            except Exception as err:
                print(f"[OpenRGB Error] color worker: {err}")

threading.Thread(target=_color_worker, daemon=True).start()

def fetch_profiles_list(client):
                                                           
    profiles = []
    try:
        if hasattr(client, 'get_profiles'):
            client.get_profiles()
        if hasattr(client, 'profiles') and client.profiles:
            profiles = [p.name if hasattr(p, 'name') else str(p) for p in client.profiles]
    except Exception:
        pass
    return profiles

DASHBOARD_HTML = """

<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Remote Dash Hub - Valt87</title>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/socket.io/4.7.2/socket.io.min.js"></script>
    <script src="https://cdn.tailwindcss.com"></script>
    <script>
        // Theme colors: every gray in the page reads these variables, so a theme recolors buttons, badges, sliders and the Live Rig too.
        tailwind.config = { theme: { extend: { colors: {
            neutral: Object.fromEntries(["50","100","200","300","400","500","600","700","800","900","950"].map(s => [s, "rgb(var(--n-" + s + ") / <alpha-value>)"])),
            "rd-body": "rgb(var(--rd-body) / <alpha-value>)", "rd-card": "rgb(var(--rd-card) / <alpha-value>)",
            "rd-accent": "rgb(var(--rd-accent) / <alpha-value>)", "rd-sub": "rgb(var(--rd-sub) / <alpha-value>)",
            "rd-text": "rgb(var(--rd-text) / <alpha-value>)"
        } } } };
    </script>
    <style>
        :root { --n-50: 254 252 232; --n-100: 254 249 195; --n-200: 254 240 138; --n-300: 253 224 71; --n-400: 250 204 21; --n-500: 234 179 8; --n-600: 202 138 4; --n-700: 161 98 7; --n-800: 133 77 14; --n-900: 113 63 18; --n-950: 66 32 6; --rd-body: 15 13 3; --rd-card: 26 22 0; --rd-accent: 212 175 55; --rd-sub: 255 215 0; --rd-text: 255 232 117; }
        body * { text-shadow: none !important; }
        
        body {
            --font-scale-multiplier: 1;
            font-size: calc(0.875rem * var(--font-scale-multiplier));
            transition: background-color 0.4s ease, color 0.4s ease;
            position: relative;
            border-radius: 0px;
        }
        
        h1, h2, h3, h4, h5, h6, span, p, label, button, input, select {
            font-size: calc(1em * var(--font-scale-multiplier, 1));
        }

        .glow-box { transition: all 0.3s ease; }
        .glow-box:hover { box-shadow: 0 0 14px var(--accent-glow, rgb(var(--n-400) / 0.4)); }
        
        .action-btn {
            padding: 8px 12px !important;
            font-size: 0.75rem !important;
            line-height: 1rem !important;
            border-radius: 4px !important;
            font-weight: 700 !important;
            letter-spacing: 0.025em;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 6px;
            text-align: center;
            transition: all 0.2s ease;
        }

        @keyframes spinSlow { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
        @keyframes liquidFlow { 
            0% { background-position: 0% 50%; } 
            50% { background-position: 100% 50%; } 
            100% { background-position: 0% 50%; } 
        }
        .animate-spin-slow { animation: spinSlow 4s linear infinite; }
        .animated-reservoir {
            background: linear-gradient(180deg, rgba(255,255,255,0.6), currentColor, rgba(200,200,200,0.8), currentColor);
            background-size: 200% 200%;
            animation: liquidFlow 3s ease infinite;
        }
        
        @keyframes vaporFlow {
            0% { transform: translate(-5%, -5%) scale(1); opacity: 0.12; }
            50% { transform: translate(5%, 3%) scale(1.1); opacity: 0.22; }
            100% { transform: translate(-5%, -5%) scale(1); opacity: 0.12; }
        }
        .vapor-overlay {
            position: absolute;
            inset: -20%;
            background: radial-gradient(circle at 30% 40%, rgb(var(--n-400) / 0.12), transparent 50%),
                        radial-gradient(circle at 70% 60%, rgb(var(--n-500) / 0.10), transparent 50%),
                        radial-gradient(circle at 50% 80%, rgb(var(--n-300) / 0.08), transparent 50%);
            filter: blur(25px);
            pointer-events: none;
            animation: vaporFlow 12s ease-in-out infinite;
            z-index: 2;
        }
        
        .theme-card { transition: background-color 0.4s ease, border-color 0.4s ease, color 0.4s ease, opacity 0.3s ease; opacity: 0.95 !important; border-radius: 6px !important; }
        .theme-card:hover { opacity: 1 !important; }
        
        .dash-card { user-select: none; transition: transform 0.2s ease, opacity 0.2s ease, background-color 0.4s ease; border-radius: 6px !important; }
        .dash-card.dragging { opacity: 0.4 !important; transform: scale(0.98); }
        .dash-card.drag-over { border-style: dashed !important; border-color: rgb(var(--rd-accent)) !important; }
        
        .drag-handle { cursor: grab; }
        .drag-handle:active { cursor: active; }
        /* finger dragging: the handle must not scroll the page */
        .drag-handle, .sub-drag { touch-action: none; -webkit-user-select: none; user-select: none; }
        .sub-drag { cursor: grab; padding: 0 0.25rem; margin-left: -0.25rem; }
        .sub-card.dragging { opacity: 0.45; transform: scale(0.98); }
        .sub-card.drag-over { border-style: dashed !important; border-color: rgb(var(--rd-accent)) !important; }
        .fan-edit { padding: 0 0.35rem; line-height: 1.2rem; border-radius: 0.25rem; border: 1px solid rgb(64 64 64 / 0.5); font-size: 0.7rem; opacity: 0.75; }
        .fan-edit:hover { opacity: 1; }
        @media (pointer: coarse) { .drag-handle, .sub-drag { padding: 0.35rem 0.45rem; margin: -0.35rem -0.2rem -0.35rem -0.45rem; } }

        .no-scrollbar::-webkit-scrollbar { display: none; }
        .no-scrollbar { -ms-overflow-style: none; scrollbar-width: none; }
        
        .slider-deadzone-wrapper { padding: 8px 0px; cursor: pointer; }

    /* === SLIM COLLAPSED CARDS: when a card is hidden show only name + buttons === */
    .dash-card:has(.card-content.hidden) {
        padding-top: 0.6rem;
        padding-bottom: 0.6rem;
    }
    .dash-card:has(.card-content.hidden) .border-b {
        border-bottom-width: 0 !important;
        padding-bottom: 0 !important;
        margin-bottom: 0 !important;
    }
    .dash-card:has(.card-content.hidden) .flex.justify-between.items-center {
        margin-bottom: 0 !important;
    }

    /* === LIVE RIG PARTS === */
    .rig-fan-blades {
        background: repeating-conic-gradient(currentColor 0deg 24deg, transparent 24deg 60deg);
        opacity: 0.6;
        animation: spinSlow 1.6s linear infinite;
    }
    .rig-radiator::before {
        content: "";
        position: absolute;
        inset: 0;
        background: repeating-linear-gradient(90deg, rgb(var(--n-400) / 0.20) 0px, rgb(var(--n-400) / 0.20) 2px, transparent 2px, transparent 6px);
        pointer-events: none;
    }


    /* === SYSTEM SENSOR OFF === */
    #card-telemetry.sensors-off .card-content { display: none; }
    #card-telemetry.sensors-off #sensors-off-note { display: block; }

    /* === DEVICES & ZONES TARGET BUTTONS === */
    .target-btn { background: rgb(var(--n-400) / 0.15); color: rgb(var(--rd-text)); border-color: rgb(var(--n-500) / 0.6); }
    .target-btn:hover { background: rgb(var(--n-400) / 0.25); }
    .target-btn.is-active { background: rgb(var(--n-300) / 0.30); border-color: rgb(var(--n-300)); color: rgb(var(--rd-text)); }

    /* === HIDE / SHOW EFFECT === */
    @keyframes cardOpen  { from { opacity: 0; transform: translateY(-8px); } to { opacity: 1; transform: none; } }
    @keyframes cardClose { from { opacity: 1; transform: none; } to { opacity: 0; transform: translateY(-8px); } }
    .card-content.card-opening { animation: cardOpen 0.26s ease both; }
    .card-content.card-closing { animation: cardClose 0.18s ease both; }
    .dash-card button[onclick^="toggleCardHide"] svg { transition: transform 0.2s ease; }
    .dash-card button[onclick^="toggleCardHide"]:active svg { transform: scale(0.85); }

    /* === CARD HEADERS: one line when there is room, buttons pushed to the right; wraps only when needed === */
    .dash-card .flex:has(> .flex > .drag-handle) { flex-wrap: wrap; row-gap: 0.4rem; }
    .dash-card .flex:has(> .drag-handle) { flex: 1 1 auto; min-width: 0; }
    .dash-card .flex:has(> .drag-handle) + .flex { flex: 0 1 auto; flex-wrap: wrap; justify-content: flex-end; margin-left: auto; }

    /* === MOBILE / PORTRAIT (tuned for Galaxy S23, ~360px wide) === */
    @media (max-width: 767px), (orientation: portrait) and (max-width: 900px) {
        html, body { overflow-x: hidden; -webkit-text-size-adjust: 100%; }
        body { padding: 0.5rem; }
        #grid-container { gap: 0.6rem; }
        #grid-container > * { min-width: 0; max-width: 100%; }
        #grid-container > .dash-card { padding: 0.75rem; }
        #grid-container > .dash-card:has(.card-content.hidden) { padding-top: 0.5rem; padding-bottom: 0.5rem; }

        /* header card */
        #header-card { padding: 0.75rem; }
        #header-card .flex.items-start.gap-3 { flex-wrap: wrap; }
        #header-icon { width: 2.5rem; height: 2.5rem; }
        #header-icon svg { width: 1.75rem; height: 1.75rem; }
        #header-card .space-y-2.flex-1 { display: contents; }
        #header-card .space-y-1 { flex: 1 1 0; min-width: 0; }
        #header-card h1 { flex-wrap: wrap; font-size: 1rem; row-gap: 0.25rem; }
        #header-card .space-y-2.flex-1 > .flex.flex-wrap { flex: 1 1 100%; flex-direction: column; flex-wrap: nowrap; align-items: center; gap: 0.4rem; }
        #header-card .space-y-2.flex-1 > .flex.flex-wrap > .flex { flex: 0 0 auto; width: 11rem; max-width: 100%; justify-content: space-between; padding: 0.25rem 0.5rem; gap: 0.25rem; }
        #header-card div[class*="min-w-"] { align-items: center; }
        #header-card button[onclick="resetLayout()"] { width: 11rem; max-width: 100%; }
        #header-card .space-y-2.flex-1 > .flex.flex-wrap > .flex > span { font-size: 10px; }
        #header-card .space-y-2.flex-1 > .flex.flex-wrap > .flex > .flex { gap: 0.25rem; }
        #header-card .space-y-2.flex-1 > .flex.flex-wrap button { width: 1.4rem; height: 1.4rem; }
        #header-card div[class*="min-w-"] { min-width: 0; width: 100%; }

        /* quick action bar */
        .action-btn { padding: 0.5rem 0.4rem; font-size: 0.7rem; }

        /* card headers: title on its own line, badge / Span / Hide stacked underneath */
        .dash-card .flex:has(> .drag-handle) + .flex { gap: 0.4rem; }
        .dash-card .flex:has(> .drag-handle) + .flex button { min-height: 1.9rem; }
    }
    /* very narrow phones: when the buttons wrap, keep them left under the title */
    @media (max-width: 400px) {
        .dash-card .flex:has(> .drag-handle) + .flex { margin-left: 0; justify-content: flex-start; }
    }


    /* === CRT TERMINAL EFFECT (themes with crt: true) === */
    @keyframes crtScanlineSlow { 0% { transform: translateY(-160px); opacity: 0; } 50% { opacity: 0.05; } 100% { transform: translateY(110vh); opacity: 0; } }
    .crt-overlay { position: fixed; inset: 0; pointer-events: none; z-index: 9999; display: none;
        background: linear-gradient(rgba(18, 16, 16, 0) 50%, rgba(0, 0, 0, 0.22) 50%); background-size: 100% 4px; }
    .crt-scanline { position: fixed; top: 0; left: 0; width: 100%; height: 160px; pointer-events: none; z-index: 10000; display: none;
        background: linear-gradient(to bottom, transparent 0%, rgb(var(--n-300) / 0.06) 50%, transparent 100%);
        animation: crtScanlineSlow 18s linear infinite; }
    body.fx-crt .crt-overlay, body.fx-crt .crt-scanline { display: block; }
    @media (prefers-reduced-motion: reduce) { .crt-scanline { animation: none; display: none !important; } }
    /* light themes: the Live Rig glow and dark cores need a lighter touch */
    body.fx-light .vapor-overlay { display: none; }
    body.fx-light .rig-dark-core { background-color: rgb(var(--n-200)) !important; }

    /* === VALT87 TERMINAL FINISH === */
    body.fx-crt h1, body.fx-crt .dash-card h2, body.fx-crt .dash-card h3, body.fx-crt #sub-header-text {
        text-shadow: 0 0 6px rgb(var(--n-400) / 0.55), 0 0 1px rgb(var(--n-300) / 0.8) !important; }
    body.fx-crt .dash-card h2, body.fx-crt .dash-card h3 { text-transform: uppercase; letter-spacing: 0.08em; }
    body.fx-crt .action-btn { text-transform: uppercase; letter-spacing: 0.06em; }
    body.fx-crt .dash-card, body.fx-crt #header-card { position: relative; }
    body.fx-crt .dash-card::before, body.fx-crt .dash-card::after,
    body.fx-crt #header-card::before, body.fx-crt #header-card::after {
        content: ""; position: absolute; width: 12px; height: 12px; pointer-events: none; z-index: 5; }
    body.fx-crt .dash-card::before, body.fx-crt #header-card::before {
        top: -1px; left: -1px; border-top: 2px solid rgb(var(--n-300)); border-left: 2px solid rgb(var(--n-300)); }
    body.fx-crt .dash-card::after, body.fx-crt #header-card::after {
        bottom: -1px; right: -1px; border-bottom: 2px solid rgb(var(--n-300)); border-right: 2px solid rgb(var(--n-300)); }
    body.fx-crt .crt-overlay {
        background: radial-gradient(ellipse at center, transparent 62%, rgba(0, 0, 0, 0.38) 100%),
                    linear-gradient(rgba(18, 16, 16, 0) 50%, rgba(0, 0, 0, 0.18) 50%);
        background-size: 100% 100%, 100% 4px; }
    @keyframes valtBlink { 0%, 49% { opacity: 1; } 50%, 100% { opacity: 0; } }
    .valt-cursor { animation: valtBlink 1.1s steps(1) infinite; }
    body.fx-crt input[type="range"] { accent-color: rgb(var(--n-400)); }
    body.fx-crt ::selection { background: rgb(var(--n-400) / 0.35); }
    @media (max-width: 767px), (orientation: portrait) and (max-width: 900px) {
        #header-card button[onclick="checkUpdates()"], #header-card button[onclick="openSupport()"] { width: 11rem; max-width: 100%; align-self: center; }
        .valt-boot { display: none; }
    }
    @media (prefers-reduced-motion: reduce) { .valt-cursor { animation: none; } }

    /* === VALT87 VAULT DOOR === */
    .valt-switch { display: flex; align-items: center; justify-content: space-between; gap: 0.6rem; padding: 0.35rem 0.6rem;
        border: 1px solid rgb(var(--n-500) / 0.6); border-radius: 4px; background: rgb(var(--n-950) / 0.6); color: rgb(var(--n-300));
        font-weight: 800; font-size: 11px; letter-spacing: 0.12em; text-transform: uppercase; cursor: pointer; }
    .valt-switch-label { white-space: nowrap; }
    .valt-switch:disabled { opacity: 0.6; cursor: wait; }
    .valt-switch-track { position: relative; width: 4.2rem; height: 1.5rem; border-radius: 3px; flex: 0 0 auto;
        background: repeating-linear-gradient(135deg, rgb(var(--n-900)) 0 6px, rgb(var(--n-950)) 6px 12px);
        border: 1px solid rgb(var(--n-600)); box-shadow: inset 0 0 6px rgba(0,0,0,0.8); }
    .valt-switch-text { position: absolute; top: 50%; transform: translateY(-50%); font-size: 9px; font-weight: 900; }
    .valt-on-txt { left: 0.45rem; color: rgb(var(--n-200)); text-shadow: 0 0 6px rgb(var(--n-400)) !important; }
    .valt-off-txt { right: 0.4rem; color: #ef4444; }
    .valt-switch-knob { position: absolute; top: 2px; bottom: 2px; width: 1.7rem; right: 2px; border-radius: 2px;
        background: linear-gradient(180deg, rgb(var(--n-300)), rgb(var(--n-600))); border: 1px solid rgb(var(--n-700));
        box-shadow: 0 0 8px rgb(var(--n-400) / 0.7); transition: right 0.35s cubic-bezier(.6,-0.3,.4,1.3), background 0.3s; }
    .valt-switch[aria-checked="true"] .valt-off-txt, .valt-switch[aria-checked="false"] .valt-on-txt { opacity: 0; }
    .valt-switch[aria-checked="false"] .valt-switch-knob { right: calc(100% - 1.7rem - 2px); background: linear-gradient(180deg, #7f1d1d, #3f0a0a); box-shadow: 0 0 8px rgba(239,68,68,0.6); }

    #valt-stage { display: none; flex-direction: column; align-items: center; gap: 0.6rem; padding: 1.2rem 0 0.4rem; overflow: hidden; }
    body.valt-sealed #valt-stage, body.valt-moving #valt-stage { display: flex; }
    body.valt-sealed #grid-container { display: none; }
    .valt-hole { position: relative; width: min(15rem, 62vw); aspect-ratio: 1; border-radius: 50%;
        background: radial-gradient(circle, #000 55%, rgb(var(--n-950)) 70%, rgb(var(--n-900)) 100%);
        border: 6px solid rgb(var(--n-800)); box-shadow: inset 0 0 30px #000, 0 0 0 2px rgb(var(--n-600) / 0.6), 0 0 24px rgb(var(--n-500) / 0.25); }
    .valt-hole-light { position: absolute; inset: 12%; border-radius: 50%; opacity: 0; transition: opacity 0.6s;
        background: radial-gradient(circle, rgb(var(--n-200) / 0.55), rgb(var(--n-400) / 0.15) 55%, transparent 72%); }
    .valt-door { position: absolute; inset: 4%; border-radius: 50%; color: rgb(var(--n-300)); z-index: 2;
        background: radial-gradient(circle at 35% 30%, rgb(var(--n-600)), rgb(var(--n-800)) 55%, rgb(var(--n-950)) 100%);
        border: 3px solid rgb(var(--n-500)); box-shadow: 0 6px 18px rgba(0,0,0,0.8), inset 0 0 18px rgba(0,0,0,0.7); }
    .valt-door-ring { position: absolute; inset: 9%; border-radius: 50%; border: 2px dashed rgb(var(--n-500) / 0.7); }
    .valt-bolts { position: absolute; inset: 3%; border-radius: 50%;
        background: radial-gradient(circle, rgb(var(--n-300)) 0 2.2px, transparent 3px) 0 0 / 100% 100%; }
    .valt-wheel { position: absolute; left: 25%; top: 25%; width: 50%; height: 50%; filter: drop-shadow(0 0 6px rgb(var(--n-400) / 0.6)); }
    .valt-door-num { position: absolute; bottom: 9%; left: 50%; transform: translateX(-50%); font-weight: 900; font-size: 0.85rem;
        letter-spacing: 0.15em; color: rgb(var(--n-200)); text-shadow: 0 0 6px rgb(var(--n-400)) !important; }
    .valt-status { font-size: 11px; font-weight: 900; letter-spacing: 0.3em; color: rgb(var(--n-300));
        text-shadow: 0 0 8px rgb(var(--n-400) / 0.7) !important; }
    body.valt-sealed .valt-status::after { content: "_"; animation: valtBlink 1.1s steps(1) infinite; }

    @keyframes valtWheelSpin { to { transform: rotate(540deg); } }
    @keyframes valtWheelBack { from { transform: rotate(540deg); } to { transform: rotate(0deg); } }
    @keyframes valtRollOut { 0% { transform: none; } 15% { transform: translateX(-4%); } 100% { transform: translateX(118%) rotate(260deg); } }
    @keyframes valtRollIn { 0% { transform: translateX(118%) rotate(260deg); } 88% { transform: translateX(-3%) rotate(-8deg); } 100% { transform: none; } }
    @keyframes valtThunk { 0%,100% { transform: none; } 25% { transform: translate(-3px, 2px); } 50% { transform: translate(3px, -2px); } 75% { transform: translate(-2px, 1px); } }
    @keyframes valtDrop { 0% { opacity: 0; transform: translateY(-70px) scale(0.6); filter: brightness(2.2) blur(3px); }
        60% { opacity: 1; transform: translateY(8px) scale(1.01); filter: brightness(1.3) blur(0); }
        80% { transform: translateY(-3px); } 100% { opacity: 1; transform: none; filter: none; } }
    @keyframes valtBurn {
        0%   { filter: none; transform: none; opacity: 1; }
        25%  { filter: brightness(1.6) sepia(1) saturate(4) hue-rotate(-25deg); box-shadow: 0 0 30px #ff6a00, inset 0 0 40px rgba(255,90,0,0.6); }
        55%  { filter: url(#valt-burn-filter) brightness(1.3) sepia(1) saturate(3) hue-rotate(-30deg) contrast(1.3); opacity: 0.85; transform: scale(0.97); }
        100% { filter: url(#valt-burn-filter) brightness(0.4) blur(2px); opacity: 0; transform: translateY(-90px) scale(0.15); } }
    .dash-card.valt-dropping { animation: valtDrop 0.75s cubic-bezier(.2,.7,.3,1) both; }
    .dash-card.valt-burning  { animation: valtBurn 1.15s ease-in both; pointer-events: none; }
    .valt-ember { position: fixed; width: 4px; height: 4px; border-radius: 50%; pointer-events: none; z-index: 20;
        background: #ffb347; box-shadow: 0 0 6px #ff6a00, 0 0 12px #ff3d00; animation: valtEmber var(--d, 1s) ease-out forwards; }
    @keyframes valtEmber { 0% { opacity: 1; transform: translate(0, 0) scale(1); } 100% { opacity: 0; transform: translate(var(--x, 0px), var(--y, -80px)) scale(0.2); } }
    body.valt-moving #grid-container { pointer-events: none; }
    @media (max-width: 767px), (orientation: portrait) and (max-width: 900px) {
        .valt-switch { width: 11rem; max-width: 100%; align-self: center; letter-spacing: 0.06em; padding: 0.3rem 0.45rem; }
        .valt-switch-track { width: 3.6rem; }
        .valt-switch-knob { width: 1.45rem; }
        .valt-switch[aria-checked="false"] .valt-switch-knob { right: calc(100% - 1.45rem - 2px); }
    }
    @media (prefers-reduced-motion: reduce) {
        .dash-card.valt-dropping, .dash-card.valt-burning, .valt-ember { animation-duration: 0.01s !important; }
    }
    </style>
    
</head>
<body id="app-body" class="bg-rd-body text-rd-text font-mono min-h-screen p-3 md:p-6 flex flex-col justify-between leading-relaxed">
    <div class="crt-overlay"></div>
    <div class="crt-scanline"></div>
    <svg width="0" height="0" style="position:absolute" aria-hidden="true"><filter id="valt-burn-filter"><feTurbulence type="fractalNoise" baseFrequency="0.035" numOctaves="2" seed="87"/><feDisplacementMap in="SourceGraphic" scale="28" xChannelSelector="R" yChannelSelector="G"/></filter></svg>
    <div class="max-w-[1150px] mx-auto space-y-5 w-full relative z-10">
        
        <!-- Header -->
        <header id="header-card" class="theme-card bg-rd-card border border-rd-accent/50 p-4 md:p-5 rounded-md shadow-2xl transition-all duration-300">
            <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div class="flex items-start gap-3">
                    <div id="header-icon" class="w-12 h-12 rounded bg-rd-accent/20 border border-rd-accent/60 flex items-center justify-center text-rd-accent shrink-0 mt-0.5 shadow-[0_0_12px_rgb(var(--n-400)/0.3)] overflow-hidden p-1 font-mono font-bold tracking-tighter">
                        <!-- Hub logo: radiation hazard mark -->
                        <svg viewBox="0 0 100 100" class="w-9 h-9 drop-shadow-md" aria-label="Valt87 logo">
                            <circle cx="50" cy="50" r="46" fill="none" stroke="currentColor" stroke-width="5"/>
                            <path d="M50 50 L50 12 A38 38 0 0 1 82.9 31 Z" fill="currentColor"/>
                            <path d="M50 50 L82.9 69 A38 38 0 0 1 50 88 Z" fill="currentColor"/>
                            <path d="M50 50 L17.1 69 A38 38 0 0 1 17.1 31 Z" fill="currentColor"/>
                            <circle cx="50" cy="50" r="14" fill="#0d0b00"/>
                            <circle cx="50" cy="50" r="8" fill="currentColor"/>
                        </svg>
                    </div>
                    <div class="space-y-2 flex-1">
                        <div class="space-y-1">
                            <h1 class="font-bold tracking-wider flex items-center gap-2 text-lg">
                                Remote Dash Hub <span id="theme-badge" class="px-2.5 py-0.5 rounded bg-rd-accent/20 text-rd-sub border border-rd-accent/50 font-mono text-xs">Valt87</span>
                            </h1>
                            <p id="sub-header-text" class="text-rd-sub/90 font-bold text-xs tracking-widest uppercase">Vault 87 // Power Grid</p>
                            <p class="valt-boot text-[10px] text-neutral-500 font-mono tracking-wider">&gt; OVERSEER TERMINAL READY<span class="valt-cursor">_</span></p>
                            <div id="connection-status" class="text-neutral-400 font-bold flex items-center gap-1.5 pt-0.5 text-xs">
                                <span class="w-2.5 h-2.5 rounded-full bg-neutral-400 animate-pulse"></span> Linking to reactor...
                            </div>
                        </div>

                        <!-- Left Top Menu DPI & Font Scale Controls -->
                        <div class="flex flex-wrap items-center gap-2 pt-1">
                            <div class="flex items-center justify-between bg-rd-body card-inner border border-neutral-700/50 rounded px-2.5 py-1.5 gap-2">
                                <span class="font-bold text-neutral-300 uppercase tracking-wider text-xs">DPI:</span>
                                <div class="flex items-center gap-1.5">
                                    <button onclick="adjustDpiScale(-1)" class="no-drag w-6 h-6 bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 rounded font-bold flex items-center justify-center transition shadow-sm" title="Decrease by 1%">-</button>
                                    <span id="dpi-scale-value" class="font-mono text-neutral-400 font-bold min-w-[32px] text-center text-xs">100%</span>
                                    <button onclick="adjustDpiScale(1)" class="no-drag w-6 h-6 bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 rounded font-bold flex items-center justify-center transition shadow-sm" title="Increase by 1%">+</button>
                                </div>
                            </div>

                            <div class="flex items-center justify-between bg-rd-body card-inner border border-neutral-700/50 rounded px-2.5 py-1.5 gap-2">
                                <span class="font-bold text-neutral-300 uppercase tracking-wider text-xs">FONTS:</span>
                                <div class="flex items-center gap-1.5">
                                    <button onclick="adjustFontScale(-1)" class="no-drag w-6 h-6 bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 rounded font-bold flex items-center justify-center transition shadow-sm" title="Decrease font scale by 1%">-</button>
                                    <span id="font-scale-value" class="font-mono text-neutral-400 font-bold min-w-[36px] text-center text-xs">100%</span>
                                    <button onclick="adjustFontScale(1)" class="no-drag w-6 h-6 bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 rounded font-bold flex items-center justify-center transition shadow-sm" title="Increase font scale by 1%">+</button>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>

                <div class="flex flex-col gap-2.5 min-w-[280px]">
                    <button id="valt-switch" type="button" role="switch" aria-checked="true" onclick="toggleVaultDoor()" class="no-drag valt-switch" title="Open or seal the vault">
                        <span class="valt-switch-label">Vault Door</span>
                        <span class="valt-switch-track"><span class="valt-switch-text valt-on-txt">ON</span><span class="valt-switch-text valt-off-txt">OFF</span><span class="valt-switch-knob"></span></span>
                    </button>
                    <button onclick="resetLayout()" class="no-drag w-full px-2.5 py-1.5 bg-neutral-950/40 hover:bg-neutral-900/60 border border-rd-accent/40 text-rd-sub rounded font-bold transition flex items-center justify-center gap-1.5 shadow-sm text-[11px]">
                        <span>🔄</span> Reset Dashboard
                    </button>
                    <button onclick="checkUpdates()" id="update-btn" title="Looks at your GitHub releases page when clicked. Nothing is downloaded or installed." class="no-drag w-full px-2.5 py-1 bg-transparent hover:bg-neutral-900/60 border border-rd-accent/30 text-neutral-500 rounded transition text-[10px] font-mono">Check for updates</button>
                    <button onclick="openSupport()" class="no-drag w-full px-2.5 py-1.5 bg-neutral-950/40 hover:bg-neutral-900/60 border border-rd-accent/40 text-rd-sub rounded font-bold transition flex items-center justify-center gap-1.5 shadow-sm text-[11px]">&#9749; Support this project</button>
                </div>
            </div>
        </header>

        <!-- Quick Action Bar -->
        <div class="grid grid-cols-2 md:grid-cols-4 gap-3">
            <button onclick="quickAction('off')" class="theme-card action-btn bg-rd-card hover:bg-neutral-950/50 border border-rd-accent/30 glow-box group">
                <span class="text-red-500 font-bold text-sm">⏻</span>
                <span>Vault Blackout</span>
            </button>
            <button onclick="quickAction('white')" class="theme-card action-btn bg-rd-card hover:bg-neutral-950/50 border border-rd-accent/30 glow-box group">
                <span class="text-neutral-300 font-bold text-sm">☀</span>
                <span>Bunker Lights 30%</span>
            </button>
            <button onclick="quickAction('brightness_max')" class="theme-card action-btn bg-rd-card hover:bg-neutral-950/50 border border-rd-accent/30 glow-box group">
                <span class="text-neutral-400 font-bold text-sm">⚡</span>
                <span>Full Reactor 100%</span>
            </button>
            <button onclick="syncDevices()" class="theme-card action-btn bg-rd-card hover:bg-neutral-950/50 border border-rd-accent/30 glow-box group">
                <span class="text-neutral-300 font-bold text-sm">🔄</span>
                <span>Sync Vault Rig</span>
            </button>
        </div>

        <!-- REORDERABLE CONTAINER -->
        <!-- Vault Door stage -->
        <section id="valt-stage" aria-live="polite">
            <div class="valt-hole">
                <div class="valt-hole-light"></div>
                <div id="valt-door" class="valt-door">
                    <div class="valt-door-ring"></div>
                    <div class="valt-bolts"></div>
                    <svg id="valt-wheel" class="valt-wheel" viewBox="0 0 100 100" aria-hidden="true">
                        <circle cx="50" cy="50" r="40" fill="none" stroke="currentColor" stroke-width="6"/>
                        <g stroke="currentColor" stroke-width="6" stroke-linecap="round">
                            <line x1="50" y1="14" x2="50" y2="86"/><line x1="14" y1="50" x2="86" y2="50"/>
                            <line x1="24.5" y1="24.5" x2="75.5" y2="75.5"/><line x1="75.5" y1="24.5" x2="24.5" y2="75.5"/>
                        </g>
                        <circle cx="50" cy="50" r="11" fill="currentColor"/>
                    </svg>
                    <div class="valt-door-num">87</div>
                </div>
            </div>
            <div id="valt-status" class="valt-status">VAULT SEALED</div>
        </section>

        <div id="grid-container" class="grid grid-cols-1 md:grid-cols-2 gap-5">

            <!-- System Sensor Telemetry Box -->
            <div id="card-telemetry" class="dash-card theme-card bg-rd-card border border-rd-accent/40 p-5 md:p-6 rounded-md shadow-xl space-y-4 md:col-span-2">
                <div class="flex justify-between items-center border-b border-rd-accent/30 pb-3">
                    <div class="flex items-center gap-2">
                        <span class="drag-handle text-neutral-500 hover:text-neutral-300 transition" title="Drag Card">⋮⋮</span>
                        <h2 class="font-bold flex items-center gap-2 text-neutral-300 text-sm md:text-base">
                            📟 Vault Diagnostics
                        </h2>
                    </div>
                    <div class="flex items-center gap-3">
                        <div id="polling-status" class="text-neutral-400 font-bold flex items-center gap-1.5 font-mono text-xs">
                            <span id="polling-dot" class="w-2 h-2 rounded-full bg-neutral-400 animate-pulse"></span> <span id="polling-text">Telemetry Live</span>
                        </div>
                        <button onclick="toggleSensors()" id="sensors-switch-btn" class="no-drag px-2.5 py-1 rounded bg-neutral-950/80 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Turn system monitoring on or off. Off reads no sensors and saves memory.">
                            <span id="sensors-switch-dot" class="w-2 h-2 rounded-full bg-neutral-300"></span>
                            <span id="sensors-switch-label">Sensors On</span>
                        </button>
                        <button onclick="toggleHalfWidth('card-telemetry')" class="no-drag px-2.5 py-1 rounded bg-neutral-950/80 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Grid Width">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg>
                            <span>Span</span>
                        </button>
                        <button onclick="toggleCardHide('card-telemetry')" id="toggleDashBtn" class="no-drag px-2.5 py-1 rounded bg-neutral-950/80 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Dashboard Visibility">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z"/></svg>
                            <span>Hide</span>
                        </button>
                    </div>
                </div>

                <div id="sensors-off-note" class="hidden text-neutral-500 italic text-xs">System monitoring is off. No sensor data is being read.</div>

                <div class="card-content space-y-4">
                    <div class="bg-rd-body card-inner border border-neutral-700/50 rounded p-3 text-neutral-300 font-mono flex flex-wrap items-center justify-between gap-3 shadow-inner text-xs">
                        <span id="specsBannerText"><strong>Vault Hardware:</strong> Loading specs...</span>
                        <div class="flex items-center gap-2 flex-wrap">
                            <button onclick="toggleSensorSubCard('cpu')" id="btn-toggle-cpu" class="no-drag px-2.5 py-1 rounded bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 font-bold text-xs transition flex items-center gap-1.5">
                                CPU <span id="status-cpu" class="text-neutral-400 font-mono">hide</span>
                            </button>
                            <button onclick="toggleSensorSubCard('gpu')" id="btn-toggle-gpu" class="no-drag px-2.5 py-1 rounded bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 font-bold text-xs transition flex items-center gap-1.5">
                                GPU <span id="status-gpu" class="text-neutral-400 font-mono">hide</span>
                            </button>
                            <button onclick="toggleSensorSubCard('ram')" id="btn-toggle-ram" class="no-drag px-2.5 py-1 rounded bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 font-bold text-xs transition flex items-center gap-1.5">
                                DDR <span id="status-ram" class="text-neutral-400 font-mono">hide</span>
                            </button>
                            <button onclick="toggleSensorSubCard('cooling')" id="btn-toggle-cooling" class="no-drag px-2.5 py-1 rounded bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 font-bold text-xs transition flex items-center gap-1.5">
                                Cooling <span id="status-cooling" class="text-neutral-400 font-mono">hide</span>
                            </button>
                            <button onclick="toggleSensorSubCard('storage')" id="btn-toggle-storage" class="no-drag px-2.5 py-1 rounded bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 text-neutral-300 font-bold text-xs transition flex items-center gap-1.5">
                                Storage <span id="status-storage" class="text-neutral-400 font-mono">hide</span>
                            </button>
                        </div>
                    </div>

                    <div id="sensor-grid-container" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-xs">
                        <!-- CPU Sub-Card -->
                        <div id="sensor-card-cpu" data-key="cpu" class="sub-card bg-rd-body card-inner border border-neutral-700/40 p-4 rounded space-y-2 relative shadow-sm">
                            <div class="flex justify-between items-center border-b border-neutral-700/30 pb-1.5">
                                <h3 class="text-neutral-400 font-bold flex items-center gap-1.5"><span class="sub-drag text-neutral-500 hover:text-neutral-300" title="Drag to move">⋮⋮</span>CPU</h3>
                                <button onclick="toggleSensorSubCard('cpu')" class="no-drag px-2 py-0.5 rounded bg-neutral-950/80 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition">Hide</button>
                            </div>
                            <div class="flex justify-between"><span>Clock Speed:</span><span id="cpuFreq" class="font-bold text-neutral-300">0 GHz</span></div>
                            <div class="flex justify-between"><span>Core Temp:</span><span id="cpuTemp" class="font-bold text-neutral-300">0 °C</span></div>
                            <div class="flex justify-between"><span>Wattage:</span><span id="cpuPower" class="font-bold text-neutral-300">N/A</span></div>
                            <div class="flex justify-between"><span>Usage:</span><span id="cpuUsage" class="font-bold text-neutral-300">0%</span></div>
                            <div class="flex justify-between"><span>Voltage:</span><span id="cpuVolt" class="font-bold text-neutral-300">N/A</span></div>
                        </div>

                        <!-- GPU Sub-Card -->
                        <div id="sensor-card-gpu" data-key="gpu" class="sub-card bg-rd-body card-inner border border-neutral-700/40 p-4 rounded space-y-2 relative shadow-sm">
                            <div class="flex justify-between items-center border-b border-neutral-700/30 pb-1.5">
                                <h3 class="text-neutral-400 font-bold flex items-center gap-1.5"><span class="sub-drag text-neutral-500 hover:text-neutral-300" title="Drag to move">⋮⋮</span>GPU</h3>
                                <button onclick="toggleSensorSubCard('gpu')" class="no-drag px-2 py-0.5 rounded bg-neutral-950/80 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition">Hide</button>
                            </div>
                            <div class="flex justify-between"><span>Core Clock:</span><span id="gpuClock" class="font-bold text-neutral-300">0 MHz</span></div>
                            <div class="flex justify-between"><span>Core Temp:</span><span id="gpuTemp" class="font-bold text-neutral-300">0 °C</span></div>
                            <div class="flex justify-between" id="row-gpuHotSpot"><span>Hot Spot:</span><span id="gpuHotSpot" class="font-bold text-neutral-300">N/A</span></div>
                            <div class="flex justify-between" id="row-gpuMemJunction"><span>Memory Junction:</span><span id="gpuMemJunction" class="font-bold text-neutral-300">N/A</span></div>
                            <div class="flex justify-between"><span>Power Draw:</span><span id="gpuPower" class="font-bold text-neutral-300">0 W</span></div>
                            <div class="flex justify-between"><span>Memory Clock:</span><span id="gpuMemClock" class="font-bold text-neutral-300">0 MHz</span></div>
                            <div class="flex justify-between"><span>VRAM Usage:</span><span id="gpuVram" class="font-bold text-neutral-300">0%</span></div>
                            <div class="flex justify-between" id="row-gpuFan1"><span>GPU fan 1:</span><span id="gpuFan1" class="font-bold text-neutral-300">N/A</span></div>
                            <div class="flex justify-between" id="row-gpuFan2"><span>GPU fan 2:</span><span id="gpuFan2" class="font-bold text-neutral-300">N/A</span></div>
                            <div class="flex justify-between" id="row-gpuFan3"><span>GPU fan 3:</span><span id="gpuFan3" class="font-bold text-neutral-300">N/A</span></div>
                        </div>

                        <!-- DDR Sub-Card -->
                        <div id="sensor-card-ram" data-key="ram" class="sub-card bg-rd-body card-inner border border-neutral-700/40 p-4 rounded space-y-2 relative shadow-sm">
                            <div class="flex justify-between items-center border-b border-neutral-700/30 pb-1.5">
                                <h3 class="text-neutral-400 font-bold flex items-center gap-1.5"><span class="sub-drag text-neutral-500 hover:text-neutral-300" title="Drag to move">⋮⋮</span>DDR</h3>
                                <button onclick="toggleSensorSubCard('ram')" class="no-drag px-2 py-0.5 rounded bg-neutral-950/80 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition">Hide</button>
                            </div>
                            <div class="flex justify-between"><span>Model:</span><span id="ramBrand" class="font-bold text-neutral-300 text-right truncate ml-2">N/A</span></div>
                            <div class="flex justify-between"><span>Total Memory:</span><span id="ramTotal" class="font-bold text-neutral-300">0 GB</span></div>
                            <div class="flex justify-between"><span>Memory Speed:</span><span id="ramSpeed" class="font-bold text-neutral-300">N/A</span></div>
                            <div class="flex justify-between" id="row-ramTemp1"><span>RAM Stick #1 Temp:</span><span id="ramTemp1" class="font-bold text-neutral-300">N/A</span></div>
                            <div class="flex justify-between" id="row-ramTemp2"><span>RAM Stick #2 Temp:</span><span id="ramTemp2" class="font-bold text-neutral-300">N/A</span></div>
                            <div class="flex justify-between"><span>Voltage:</span><span id="ramVolt" class="font-bold text-neutral-300">N/A</span></div>
                        </div>

                        <!-- Cooling Sub-Card -->
                        <div id="sensor-card-cooling" data-key="cooling" class="sub-card bg-rd-body card-inner border border-neutral-700/40 p-4 rounded space-y-2 relative shadow-sm">
                            <div class="flex justify-between items-center border-b border-neutral-700/30 pb-1.5">
                                <h3 class="text-neutral-400 font-bold flex items-center gap-1.5"><span class="sub-drag text-neutral-500 hover:text-neutral-300" title="Drag to move">⋮⋮</span>Cooling</h3>
                                <button onclick="toggleSensorSubCard('cooling')" class="no-drag px-2 py-0.5 rounded bg-neutral-950/80 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition">Hide</button>
                            </div>
                            <div class="flex justify-between items-center gap-2" id="row-fan1"><span class="flex items-center gap-1.5 min-w-0" id="fanlbl-fan1"><span id="lbl-fan1" class="truncate">Fan #1:</span><button class="fan-edit no-drag" onclick="startFanRename('fan1')" title="Rename">✎</button></span><span id="fan1" class="font-bold text-neutral-300 shrink-0">N/A</span></div>
                            <div class="flex justify-between items-center gap-2" id="row-fan2"><span class="flex items-center gap-1.5 min-w-0" id="fanlbl-fan2"><span id="lbl-fan2" class="truncate">Dual Pump:</span><button class="fan-edit no-drag" onclick="startFanRename('fan2')" title="Rename">✎</button></span><span id="fan2" class="font-bold text-neutral-300 shrink-0">N/A</span></div>
                            <div class="flex justify-between items-center gap-2" id="row-fan3"><span class="flex items-center gap-1.5 min-w-0" id="fanlbl-fan3"><span id="lbl-fan3" class="truncate">Fan #3:</span><button class="fan-edit no-drag" onclick="startFanRename('fan3')" title="Rename">✎</button></span><span id="fan3" class="font-bold text-neutral-300 shrink-0">N/A</span></div>
                            <div class="flex justify-between items-center gap-2" id="row-fan4"><span class="flex items-center gap-1.5 min-w-0" id="fanlbl-fan4"><span id="lbl-fan4" class="truncate">Fan #4:</span><button class="fan-edit no-drag" onclick="startFanRename('fan4')" title="Rename">✎</button></span><span id="fan4" class="font-bold text-neutral-300 shrink-0">N/A</span></div>
                            <div class="flex justify-between items-center gap-2" id="row-fan5"><span class="flex items-center gap-1.5 min-w-0" id="fanlbl-fan5"><span id="lbl-fan5" class="truncate">Fan #5:</span><button class="fan-edit no-drag" onclick="startFanRename('fan5')" title="Rename">✎</button></span><span id="fan5" class="font-bold text-neutral-300 shrink-0">N/A</span></div>
                            <div class="flex justify-between items-center gap-2" id="row-fan6"><span class="flex items-center gap-1.5 min-w-0" id="fanlbl-fan6"><span id="lbl-fan6" class="truncate">Fan #6:</span><button class="fan-edit no-drag" onclick="startFanRename('fan6')" title="Rename">✎</button></span><span id="fan6" class="font-bold text-neutral-300 shrink-0">N/A</span></div>
                            <div class="flex justify-between items-center gap-2" id="row-fan7"><span class="flex items-center gap-1.5 min-w-0" id="fanlbl-fan7"><span id="lbl-fan7" class="truncate">Fan #7:</span><button class="fan-edit no-drag" onclick="startFanRename('fan7')" title="Rename">✎</button></span><span id="fan7" class="font-bold text-neutral-300 shrink-0">N/A</span></div>
                        </div>

                        <!-- Storage Sub-Card: every connected drive (letter + temperature) -->
                        <div id="sensor-card-storage" data-key="storage" class="sub-card bg-rd-body card-inner border border-neutral-700/40 p-4 rounded space-y-2 relative shadow-sm sm:col-span-2 lg:col-span-4">
                            <div class="flex justify-between items-center border-b border-neutral-700/30 pb-1.5">
                                <h3 class="text-neutral-400 font-bold flex items-center gap-1.5"><span class="sub-drag text-neutral-500 hover:text-neutral-300" title="Drag to move">⋮⋮</span>Storage</h3>
                                <button onclick="toggleSensorSubCard('storage')" class="no-drag px-2 py-0.5 rounded bg-neutral-950/80 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition">Hide</button>
                            </div>
                            <div id="storage-list" class="flex flex-wrap gap-2">
                                <div class="text-neutral-500 italic">Scanning drives...</div>
                            </div>
                        </div>
                    </div>
                </div>
            </div>

            <!-- Hub RGB Control Box -->
            <div id="card-color" class="dash-card theme-card bg-rd-card border border-rd-accent/40 p-5 md:p-6 rounded-md shadow-xl space-y-5 md:col-span-2">
                <div class="flex flex-wrap justify-between items-center gap-2 border-b border-rd-accent/30 pb-3">
                    <div class="flex items-center gap-2">
                        <span class="drag-handle text-neutral-500 hover:text-neutral-300 transition" title="Drag Card">⋮⋮</span>
                        <h2 class="font-bold flex items-center gap-2 text-neutral-300 text-sm md:text-base"><svg class="w-4 h-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="9" cy="9" r="5.2" fill="currentColor" fill-opacity="0.12"/><circle cx="15" cy="9" r="5.2" fill="currentColor" fill-opacity="0.12"/><circle cx="12" cy="14.6" r="5.2" fill="currentColor" fill-opacity="0.12"/></svg>Reactor Lighting</h2>
                    </div>
                    <div class="flex items-center gap-2">
                        <button onclick="toggleHalfWidth('card-color')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Grid Width">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg>
                            <span>Span</span>
                        </button>
                        <button onclick="toggleCardHide('card-color')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Visibility">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z"/></svg>
                            <span>Hide</span>
                        </button>
                    </div>
                </div>

                <div class="card-content space-y-4 text-xs">
                    <div class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 items-end">
                        <label class="ui-sublabel block font-bold text-neutral-300">Color</label>
                        <label class="ui-sublabel block font-bold text-neutral-300">Brightness (<span id="brightness-val">100</span>%)</label>
                        <input type="color" id="color-picker" value="#FFAA00" class="no-drag w-12 h-11 bg-rd-body card-input border border-neutral-700/50 rounded cursor-pointer p-1">
                        <div class="slider-deadzone-wrapper">
                            <input type="range" id="brightness-slider" min="0" max="100" value="100" class="no-drag w-full accent-neutral-400 cursor-pointer">
                        </div>
                    </div>

                    <div>
                        <label class="ui-sublabel block font-bold text-neutral-300 mb-2">Reactor Swatches</label>
                        <div class="flex gap-1.5 flex-nowrap items-center">
                            <div onclick="setSwatch('#000000')" class="no-drag flex-1 min-w-0 max-w-8 aspect-square rounded bg-black border-2 border-neutral-500 shadow-[0_0_10px_rgb(var(--n-400)/0.35)] cursor-pointer hover:scale-110 transition" title="Blackout"></div>
                            <div onclick="setSwatch('#FFB000')" class="no-drag flex-1 min-w-0 max-w-8 aspect-square rounded bg-[#FFB000] border-2 border-transparent shadow-[0_0_10px_#FFB000] cursor-pointer hover:scale-110 transition" title="Reactor Amber"></div>
                            <div onclick="setSwatch('#FFD700')" class="no-drag flex-1 min-w-0 max-w-8 aspect-square rounded bg-[#FFD700] border-2 border-transparent shadow-[0_0_10px_#FFD700] cursor-pointer hover:scale-110 transition" title="Vault Yellow"></div>
                            <div onclick="setSwatch('#CCFF00')" class="no-drag flex-1 min-w-0 max-w-8 aspect-square rounded bg-[#CCFF00] border-2 border-transparent shadow-[0_0_10px_#CCFF00] cursor-pointer hover:scale-110 transition" title="Rad Green"></div>
                            <div onclick="setSwatch('#0077FF')" class="no-drag flex-1 min-w-0 max-w-8 aspect-square rounded bg-[#0077FF] border-2 border-transparent shadow-[0_0_10px_#0077FF] cursor-pointer hover:scale-110 transition" title="Vault Blue"></div>
                            <div onclick="setSwatch('#D35400')" class="no-drag flex-1 min-w-0 max-w-8 aspect-square rounded bg-[#D35400] border-2 border-transparent shadow-[0_0_10px_#D35400] cursor-pointer hover:scale-110 transition" title="Rust Orange"></div>
                            <div onclick="setSwatch('#2E8B57')" class="no-drag flex-1 min-w-0 max-w-8 aspect-square rounded bg-[#2E8B57] border-2 border-transparent shadow-[0_0_10px_#2E8B57] cursor-pointer hover:scale-110 transition" title="Corroded Copper"></div>
                            <div class="ml-auto shrink-0 flex items-center gap-1 w-24 bg-rd-body card-input border border-neutral-700/50 rounded px-2 py-1.5 font-mono font-bold text-neutral-300">
                                <span class="text-neutral-500">#</span>
                                <input type="text" id="hex-input" value="FFAA00" maxlength="6" spellcheck="false" autocomplete="off" aria-label="Hex color" class="no-drag w-full min-w-0 bg-transparent outline-none uppercase text-neutral-300 font-mono font-bold">
                            </div>
                        </div>
                    </div>

                    <div class="bg-rd-body card-inner border border-rd-accent/30 p-3.5 rounded space-y-2 shadow-inner">
                        <div class="flex justify-between items-center">
                            <label class="ui-sublabel block font-bold text-neutral-300 flex items-center gap-1.5">
                                📁 Stored Profiles
                            </label>
                            <span class="ui-sublabel text-neutral-400 font-medium text-xs">Local Disk Profiles</span>
                        </div>
                        <select id="profiles-select" onchange="loadProfile(this.value)" class="no-drag w-full bg-rd-card card-input border border-neutral-700/50 rounded p-2.5 text-neutral-200 focus:ring-2 focus:ring-neutral-500 outline-none font-medium">
                            <option value="">Select a profile to load...</option>
                        </select>
                    </div>


                    <div>
                        <div class="flex justify-between items-center mb-2">
                            <label class="ui-sublabel block font-bold text-neutral-300">Sectors &amp; Zones</label>
                            <span id="hw-count-badge" class="px-2 py-0.5 rounded bg-neutral-500/20 text-neutral-300 border border-neutral-500/40 font-mono font-bold text-xs">0 devices</span>
                        </div>
                        <div class="flex gap-2">
                            <button id="target-all-btn" onclick="selectTarget('all', 'all')" class="target-btn no-drag flex-1 px-3 py-2 rounded border font-bold text-xs transition">⚡ All Devices &amp; Headers (Sync)</button>
                            <button onclick="socket.emit('rescan_hardware')" title="Re-read devices from OpenRGB (after plugging in or removing hardware)" class="target-btn no-drag px-3 py-2 rounded border font-bold text-xs transition">🔄 Rescan</button>
                        </div>
                        <div id="device-list-container" class="space-y-2 max-h-[320px] overflow-y-auto pr-1 mt-2 text-xs">
                            <p class="text-neutral-500 italic">Scanning vault sectors...</p>
                        </div>
                        <p class="text-[10px] text-neutral-500 mt-1.5">Tap the pencil to name a header (Fans, Radiator...). Names are saved on the PC in zone_names.json.</p>
                    </div>
                </div>
            </div>

            <!-- Live Rig Monitor -->
            <div id="card-rig" class="dash-card theme-card bg-rd-card border border-rd-accent/40 p-5 rounded-md shadow-xl relative overflow-hidden space-y-4 md:col-span-2">
                <div class="flex justify-between items-center border-b border-rd-accent/30 pb-3">
                    <div class="flex items-center gap-2">
                        <span class="drag-handle text-neutral-500 hover:text-neutral-300 transition" title="Drag Card">⋮⋮</span>
                        <h3 class="font-bold flex items-center gap-2 text-neutral-300 text-sm md:text-base">
                            🛠️ Vault Rig Schematic
                        </h3>
                    </div>
                    <div class="flex items-center gap-2">
                        <button onclick="toggleHalfWidth('card-rig')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Grid Width">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg>
                            <span>Span</span>
                        </button>
                        <button onclick="toggleCardHide('card-rig')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Visibility">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z"/></svg>
                            <span>Hide</span>
                        </button>
                    </div>
                </div>
                
                <div id="preview-box" class="card-content flex flex-col gap-3 relative overflow-hidden transition-all duration-500 shadow-inner">
                    <div class="vapor-overlay"></div>
                    <div id="rig-overlay" class="absolute inset-0 bg-gradient-to-tr from-neutral-500/10 to-transparent pointer-events-none"></div>

                    <!-- Row 1: Exhaust Fan / CPU / Memory / Coolant Tank -->
                    <div class="grid grid-cols-4 gap-2 items-end justify-items-center z-10 px-1">
                        <div class="flex flex-col items-center gap-1">
                            <div id="rig-exhaust" class="rig-component w-14 h-14 rounded-full border-2 border-neutral-700 shadow-md flex items-center justify-center relative transition-all duration-300">
                                <div class="rig-fan-blades animate-spin-slow text-neutral-400 w-10 h-10 rounded-full"></div><div class="rig-dark-core absolute w-3 h-3 bg-neutral-950/80 rounded-full"></div>
                            </div>
                            <span class="rig-sublabel text-[9px] text-neutral-400 uppercase tracking-tight font-black">VENT FAN</span>
                        </div>

                        <div class="flex flex-col items-center gap-1">
                            <div id="rig-cpu" class="rig-component w-14 h-14 rounded border-2 border-neutral-700 flex items-center justify-center relative shadow-lg transition-all duration-300">
                                <div class="w-10 h-10 rounded-full absolute animate-spin-slow border-2 border-dashed border-neutral-500/60"></div>
                                <div class="rig-dark-core w-5 h-5 bg-neutral-950/80 rounded-md"></div>
                            </div>
                            <span class="rig-sublabel text-[9px] text-neutral-400 uppercase tracking-tight font-black">CORE CPU</span>
                        </div>

                        <div class="flex flex-col items-center gap-1">
                            <div id="rig-ram-housing" class="rig-component flex gap-1 bg-black/60 p-1.5 rounded border-2 border-neutral-800 shadow-sm">
                                <div id="rig-ram1" class="w-2.5 h-11 rounded-sm bg-neutral-700/60 border border-neutral-600/60 shadow-sm transition-all duration-300 flex items-center justify-center">
                                    <div class="rig-dark-core w-1 h-7 bg-neutral-950/80 rounded-full"></div>
                                </div>
                                <div id="rig-ram2" class="w-2.5 h-11 rounded-sm bg-neutral-700/60 border border-neutral-600/60 shadow-sm transition-all duration-300 flex items-center justify-center">
                                    <div class="rig-dark-core w-1 h-7 bg-neutral-950/80 rounded-full"></div>
                                </div>
                            </div>
                            <span class="rig-sublabel text-[9px] text-neutral-400 uppercase tracking-tight font-black">MEMORY BANK</span>
                        </div>

                        <div class="flex flex-col items-center gap-1">
                            <div id="rig-reservoir" class="rig-component w-9 h-14 rounded border-2 border-neutral-700 overflow-hidden shadow-inner animated-reservoir relative flex items-center justify-center transition-all duration-300">
                                <span id="rig-resrv-label" class="text-[7px] font-mono font-black z-20 bg-black/80 px-1 py-0.5 rounded text-neutral-300 shadow-sm tracking-wider">COOLANT</span>
                            </div>
                            <span class="rig-sublabel text-[9px] text-neutral-400 uppercase tracking-tight font-black">COOLANT TANK</span>
                        </div>
                    </div>

                    <!-- Row 2: GPU -->
                    <div class="z-10 px-1">
                        <div id="rig-gpu" class="rig-component w-full h-9 rounded border-2 border-neutral-700 shadow-md flex items-center justify-between gap-3 px-4 transition-all duration-300">
                            <span id="rig-gpu-text" class="text-[10px] font-mono text-neutral-300 tracking-widest font-black uppercase">GPU // GRAPHICS CORE</span>
                            <div class="flex items-center gap-2">
                                <div class="relative w-5 h-5 rounded-full border border-neutral-600 flex items-center justify-center bg-black/60"><div class="rig-fan-blades animate-spin-slow text-neutral-400 w-3.5 h-3.5 rounded-full"></div><div class="rig-dark-core absolute w-1 h-1 bg-neutral-950/80 rounded-full"></div></div>
                                <div class="relative w-5 h-5 rounded-full border border-neutral-600 flex items-center justify-center bg-black/60"><div class="rig-fan-blades animate-spin-slow text-neutral-400 w-3.5 h-3.5 rounded-full"></div><div class="rig-dark-core absolute w-1 h-1 bg-neutral-950/80 rounded-full"></div></div>
                                <div class="relative w-5 h-5 rounded-full border border-neutral-600 flex items-center justify-center bg-black/60"><div class="rig-fan-blades animate-spin-slow text-neutral-400 w-3.5 h-3.5 rounded-full"></div><div class="rig-dark-core absolute w-1 h-1 bg-neutral-950/80 rounded-full"></div></div>
                            </div>
                            <div id="rig-gpu-bar" class="rig-dark-core w-14 h-2 bg-neutral-950/80 rounded-full shadow-inner"></div>
                        </div>
                    </div>

                    <!-- Row 3: Radiator (3 fans) -->
                    <div class="z-10 px-1 flex flex-col items-center gap-1">
                        <div id="rig-radiator" class="rig-component rig-radiator w-full h-11 rounded border-2 border-neutral-700 shadow-md flex items-center justify-around px-4 relative overflow-hidden transition-all duration-300">
                            <div id="rig-bottom-fan1" class="relative z-10 w-8 h-8 rounded-full border border-neutral-600 bg-black/70 flex items-center justify-center transition-all duration-300"><div class="rig-fan-blades animate-spin-slow text-neutral-400 w-6 h-6 rounded-full"></div><div class="rig-dark-core absolute w-2 h-2 bg-neutral-950/80 rounded-full"></div></div>
                            <div id="rig-bottom-fan2" class="relative z-10 w-8 h-8 rounded-full border border-neutral-600 bg-black/70 flex items-center justify-center transition-all duration-300"><div class="rig-fan-blades animate-spin-slow text-neutral-400 w-6 h-6 rounded-full"></div><div class="rig-dark-core absolute w-2 h-2 bg-neutral-950/80 rounded-full"></div></div>
                            <div id="rig-bottom-fan3" class="relative z-10 w-8 h-8 rounded-full border border-neutral-600 bg-black/70 flex items-center justify-center transition-all duration-300"><div class="rig-fan-blades animate-spin-slow text-neutral-400 w-6 h-6 rounded-full"></div><div class="rig-dark-core absolute w-2 h-2 bg-neutral-950/80 rounded-full"></div></div>
                        </div>
                        <span class="rig-sublabel text-[9px] text-neutral-400 uppercase tracking-tight font-black">RADIATOR</span>
                    </div>
                </div>
            </div>

            <!-- Media Player Card -->
            <div id="card-media" class="dash-card theme-card bg-rd-card border border-rd-accent/40 p-5 rounded-md shadow-xl space-y-4">
                <div class="flex justify-between items-center border-b border-rd-accent/30 pb-3">
                    <div class="flex items-center gap-2">
                        <span class="drag-handle text-neutral-500 hover:text-neutral-300 transition" title="Drag Card">⋮⋮</span>
                        <h3 class="font-bold flex items-center gap-2 text-neutral-300 text-sm md:text-base">
                            📼 Archive Tape Deck
                        </h3>
                    </div>
                    <div class="flex items-center gap-2">
                        <button onclick="toggleHalfWidth('card-media')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Grid Width">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg>
                            <span>Span</span>
                        </button>
                        <button onclick="toggleCardHide('card-media')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Visibility">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z"/></svg>
                            <span>Hide</span>
                        </button>
                    </div>
                </div>

                <div class="card-content space-y-3 text-xs">
                    <input type="file" id="audio-file-input" accept="audio/*,video/*" onchange="loadAudioFile(event)" class="hidden">
                    <input type="file" id="audio-dir-input" webkitdirectory directory multiple onchange="loadAudioDirectory(event)" class="hidden">
                    
                    <div class="grid grid-cols-2 gap-2">
                        <button id="vlc-btn-file" onclick="document.getElementById('audio-file-input').click()" class="no-drag w-full py-2.5 px-3 bg-neutral-500/20 hover:bg-neutral-500/30 border border-neutral-500/50 rounded text-neutral-300 font-bold transition flex items-center justify-center gap-1.5 text-xs">
                            📂 Open Audio File
                        </button>
                        <button id="vlc-btn-dir" onclick="document.getElementById('audio-dir-input').click()" class="no-drag w-full py-2.5 px-3 bg-neutral-500/20 hover:bg-neutral-500/30 border border-neutral-500/50 rounded text-neutral-300 font-bold transition flex items-center justify-center gap-1.5 text-xs">
                            📁 Load Folder
                        </button>
                    </div>

                    <p class="text-[10px] text-neutral-500">All common music formats supported: MP3, FLAC, WAV, OGG, M4A, AAC, Opus and more.</p>

                    <div>
                        <label class="ui-sublabel block font-bold text-neutral-300 mb-1">Playlist Queue</label>
                        <select id="playlist-select" onchange="onPlaylistSelect(this.value)" class="no-drag w-full bg-rd-body card-input border border-neutral-700/50 rounded p-2 text-neutral-300 outline-none focus:ring-1 focus:ring-neutral-500 font-mono">
                            <option value="">No media loaded</option>
                        </select>
                    </div>
                    
                    <div id="audio-title" class="font-mono text-neutral-300 truncate text-center font-bold bg-rd-body card-inner py-2 px-3 rounded border border-neutral-800/60 shadow-inner">
                        No media loaded
                    </div>

                    <audio id="vlc-audio-engine" class="hidden"></audio>

                    <div class="space-y-1">
                        <div class="slider-deadzone-wrapper">
                            <input type="range" id="audio-seek" value="0" min="0" max="100" oninput="seekAudio(this.value)" class="no-drag w-full accent-neutral-400 cursor-pointer">
                        </div>
                        <div class="flex justify-between font-mono text-neutral-500 text-xs">
                            <span id="audio-current-time">00:00</span>
                            <span id="audio-duration">00:00</span>
                        </div>
                    </div>

                    <div class="flex justify-between items-center gap-1.5 pt-1">
                        <button id="vlc-btn-prev" onclick="prevTrack()" class="no-drag p-2 bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 rounded text-neutral-300 font-bold transition flex-1 text-xs">⏮ Prev</button>
                        <button id="vlc-btn-rw" onclick="rewindAudio()" class="no-drag p-2 bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 rounded text-neutral-300 font-bold transition text-xs">⏪</button>
                        <button id="audio-play-btn" onclick="toggleAudioPlay()" class="no-drag p-2.5 bg-neutral-400 text-black hover:bg-neutral-300 rounded font-extrabold transition px-4 flex-1 text-xs">▶ PLAY</button>
                        <button id="vlc-btn-ff" onclick="forwardAudio()" class="no-drag p-2 bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 rounded text-neutral-300 font-bold transition text-xs">⏩</button>
                        <button id="vlc-btn-next" onclick="nextTrack()" class="no-drag p-2 bg-neutral-950/80 hover:bg-neutral-900 border border-neutral-700/50 rounded text-neutral-300 font-bold transition flex-1 text-xs">Next ⏭</button>
                    </div>
                </div>
            </div>

            <!-- Spotify Plugin Card -->
            <div id="card-spotify" class="dash-card theme-card bg-rd-card border border-rd-accent/40 p-5 rounded-md shadow-xl space-y-4 transition-all duration-300">
                <div class="flex justify-between items-center border-b border-rd-accent/30 pb-3">
                    <div class="flex items-center gap-2">
                        <span class="drag-handle text-neutral-500 hover:text-neutral-300 transition" title="Drag Card">⋮⋮</span>
                        <h3 class="font-bold flex items-center gap-2 text-neutral-300 text-sm md:text-base">
                            📻 Vault Radio
                        </h3>
                        </div>
                        <div class="flex items-center gap-2">
                        <button onclick="toggleHalfWidth('card-spotify')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Grid Width">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg>
                            <span>Span</span>
                        </button>
                        <button onclick="toggleCardHide('card-spotify')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Visibility">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z"/></svg>
                            <span>Hide</span>
                        </button>
                    </div>
                </div>

                <div class="card-content space-y-3 text-xs">

                    <div class="w-full overflow-hidden rounded border border-neutral-700/40 bg-rd-body card-inner shadow-inner">
                        <iframe id="spotify-iframe" style="border-radius:12px" src="about:blank" data-src="https://open.spotify.com/embed/playlist/5f2ymn1EYtOuPbSOesGMvW" width="100%" height="152" frameBorder="0" allow="autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture" loading="lazy"></iframe>
                    </div>

                    <div class="flex gap-2">
                        <input type="text" id="spotify-url-input" placeholder="Paste Spotify Broadcast Link..." class="no-drag w-full bg-rd-body card-input border border-neutral-700/50 rounded p-2 text-neutral-200 outline-none focus:ring-1 focus:ring-neutral-500 text-xs">
                        <button id="spotify-load-btn" onclick="updateSpotifyEmbed()" class="no-drag px-3 py-2 bg-neutral-500/20 hover:bg-neutral-500/40 text-neutral-300 border border-neutral-500/50 rounded font-bold transition text-xs">Tune</button>
                        <button id="spotify-reset-btn" onclick="resetSpotifyEmbed()" title="Back to the default playlist" class="no-drag px-3 py-2 bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 rounded font-bold transition text-xs">Reset</button>
                    </div>
                    <p id="spotify-status" class="text-[10px] text-neutral-500">Tune saves your playlist, and it loads every time the hub starts. Reset returns to the default.</p>
                </div>
            </div>

            <!-- Hub Steam Launcher Card (Lua scanner) -->
            <div id="card-steam" class="dash-card theme-card bg-rd-card border border-rd-accent/40 p-5 rounded-md shadow-xl flex flex-col justify-between space-y-4">
                <div class="flex justify-between items-center border-b border-rd-accent/30 pb-3">
                    <div class="flex items-center gap-2">
                        <span class="drag-handle text-neutral-500 hover:text-neutral-300 transition" title="Drag Card">⋮⋮</span>
                        <h3 class="font-bold flex items-center gap-2 text-neutral-300 text-sm md:text-base">
                            🎮 Game Locker <span id="steam-count-badge" class="text-neutral-500 font-mono font-normal text-xs"></span>
                        </h3>
                    </div>
                    <div class="flex items-center gap-2">
                        <button onclick="toggleHalfWidth('card-steam')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Grid Width">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg>
                            <span>Span</span>
                        </button>
                        <button onclick="toggleCardHide('card-steam')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Visibility">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z"/></svg>
                            <span>Hide</span>
                        </button>
                    </div>
                </div>

                <div class="card-content space-y-3 text-xs">
                    <div class="flex items-center gap-2">
                        <input type="text" id="steam-filter" oninput="renderSteamListSoon()" placeholder="Search installed games..." class="no-drag w-full bg-rd-body card-input border border-neutral-700/50 rounded p-2 text-neutral-200 outline-none text-xs">
                        <button onclick="loadSteamGames(true)" class="no-drag px-3 py-2 bg-neutral-500/20 hover:bg-neutral-500/40 text-neutral-300 border border-neutral-500/50 rounded font-bold transition text-xs">Rescan</button>
                    </div>
                    <div id="steam-status" class="text-neutral-500 font-mono text-[10px]">Open this card to scan your Steam libraries</div>
                    <div id="steam-list" class="space-y-1.5 max-h-[260px] overflow-y-auto pr-1"></div>
                </div>
            </div>

            <!-- Weather & Chrono Card -->
            <div id="card-weather" class="dash-card theme-card bg-rd-card border border-rd-accent/40 p-5 rounded-md shadow-xl flex flex-col justify-between space-y-4">
                <div class="flex justify-between items-center border-b border-rd-accent/30 pb-3">
                    <div class="flex items-center gap-2">
                        <span class="drag-handle text-neutral-500 hover:text-neutral-300 transition" title="Drag Card">⋮⋮</span>
                        <h3 class="font-bold flex items-center gap-2 text-neutral-300 text-sm md:text-base">
                            📡 Surface Radar
                        </h3>
                    </div>
                    <div class="flex items-center gap-2">
                        <button onclick="toggleCastStream()" id="cast-stream-btn" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Turn the Hub Cast weather + clock stream on or off to save data and memory">
                            <span id="cast-stream-dot" class="w-2 h-2 rounded-full bg-neutral-300"></span>
                            <span id="cast-stream-label">Stream On</span>
                        </button>
                        <button onclick="toggleHalfWidth('card-weather')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Grid Width">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg>
                            <span>Span</span>
                        </button>
                        <button onclick="toggleCardHide('card-weather')" class="no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition flex items-center gap-1.5" title="Toggle Visibility">
                            <svg class="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24"><path d="M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z"/></svg>
                            <span>Hide</span>
                        </button>
                    </div>
                </div>

                <div class="card-content space-y-4 text-xs">
                    <div class="space-y-1">
                        <label class="ui-sublabel block font-bold text-neutral-300 uppercase tracking-wider text-xs">3-Day Outlook</label>
                        <div id="forecast-container" class="flex gap-2 overflow-x-auto no-scrollbar py-1">
                            <div class="text-neutral-500 italic p-2 text-xs">Fetching regional telemetry...</div>
                        </div>
                    </div>

                    <div class="flex items-center gap-2 pt-1">
                        <input type="text" id="zipcode-input" placeholder="US Zip Code..." maxlength="10" class="no-drag w-full bg-rd-body card-input border border-neutral-700/50 rounded p-2 text-neutral-200 outline-none focus:ring-1 focus:ring-neutral-500 font-mono text-xs">
                        <button onclick="handleZipCodeLookup()" class="no-drag px-3 py-2 bg-neutral-500/20 hover:bg-neutral-500/40 text-neutral-300 border border-neutral-500/50 rounded font-bold transition text-xs">Scan</button>
                    </div>

                    <div id="weather-clock-box" class="bg-rd-body card-inner border border-neutral-700/50 rounded p-3.5 flex items-center justify-between shadow-inner">
                        <div>
                            <div id="live-time-display" class="text-xl md:text-2xl font-mono font-bold text-neutral-300">00:00:00 AM</div>
                            <div id="live-date-display" class="font-mono text-neutral-400 mt-0.5 text-xs">Loading Date...</div>
                        </div>
                        <div class="text-right">
                            <div id="city-temp-display" class="text-lg font-bold text-neutral-400">--°F / Seeking</div>
                            <div id="city-name-display" class="font-mono text-neutral-300 text-xs">Detecting location...</div>
                        </div>
                    </div>
                </div>
            </div>

        </div>
    </div>

    <footer class="mt-8 pt-4 border-t border-neutral-800/40 text-center text-neutral-500 flex flex-wrap justify-center items-center gap-6 font-medium relative z-10 text-xs">
        <a href="https://github.com/skydev1975-coder/" target="_blank" rel="noopener noreferrer" class="italic opacity-70 hover:opacity-100 hover:text-neutral-300 transition" title="My GitHub">Remote Dash Hub</a>
        <a href="https://square.link/u/V0XEInQx" target="_blank" rel="noopener noreferrer" class="hover:text-neutral-300 transition opacity-90 hover:opacity-100">Square</a>
        <span class="text-neutral-700 font-bold">&bull;</span>
        <button type="button" onclick="openSupport()" class="hover:text-neutral-300 transition opacity-90 hover:opacity-100 font-semibold">Support &amp; Bitcoin</button>
    </footer>

    <!-- Support pop-up: opens only when clicked -->
    <div id="support-modal" class="fixed inset-0 z-50 hidden items-center justify-center bg-black/70 p-4" onclick="if (event.target === this) closeSupport()">
        <div class="w-full max-w-sm bg-rd-card border border-rd-accent/40 rounded-md shadow-xl p-5 space-y-4" role="dialog" aria-modal="true" aria-label="Support this project">
            <div class="flex justify-between items-center border-b border-rd-accent/30 pb-3">
                <h3 class="font-bold text-neutral-300 text-sm md:text-base">&#9749; Support Remote Dash Hub</h3>
                <button type="button" onclick="closeSupport()" class="px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 text-xs font-bold transition" aria-label="Close">&#10005;</button>
            </div>
            <p class="text-xs text-neutral-400">Remote Dash Hub is free. If it is useful to you, a small donation helps me keep improving it. Thank you!</p>
            <div class="grid grid-cols-2 gap-2">
                <a href="https://buymeacoffee.com/skydev1975n" target="_blank" rel="noopener noreferrer" class="px-3 py-2 text-center bg-neutral-500/20 hover:bg-neutral-500/40 text-neutral-200 border border-neutral-500/50 rounded font-bold transition text-xs">&#9749; Buy Me a Coffee</a>
                <a href="https://square.link/u/V0XEInQx" target="_blank" rel="noopener noreferrer" class="px-3 py-2 text-center bg-neutral-500/20 hover:bg-neutral-500/40 text-neutral-200 border border-neutral-500/50 rounded font-bold transition text-xs">Donate with Square</a>
            </div>
            <div class="space-y-1.5">
                <label class="ui-sublabel block font-bold text-neutral-300 text-xs">Bitcoin address</label>
                <div class="flex items-center gap-2">
                    <input type="text" id="btc-address" readonly value="3KTYCLkBbWiJEiszsNtQheNNH8Gmxtk2LE" onclick="this.select()" class="no-drag w-full min-w-0 bg-rd-body border border-neutral-700/50 rounded p-2 text-neutral-300 font-mono text-[11px] outline-none">
                    <button type="button" id="btc-copy-btn" onclick="copyBtc()" class="no-drag px-3 py-2 bg-neutral-500/20 hover:bg-neutral-500/40 text-neutral-200 border border-neutral-500/50 rounded font-bold transition text-xs">Copy</button>
                </div>
            </div>
        </div>
    </div>

    <script>
        const socket = io({ reconnection: true, reconnectionAttempts: Infinity, reconnectionDelay: 1000 });
        const gridContainer = document.getElementById('grid-container');
        const colorPicker = document.getElementById('color-picker');
        const hexInput = document.getElementById('hex-input');
        const brightnessSlider = document.getElementById('brightness-slider');
        const brightnessVal = document.getElementById('brightness-val');

        document.querySelectorAll('input, select, button, .slider-deadzone-wrapper').forEach(elem => {
            elem.addEventListener('mousedown', (e) => e.stopPropagation());
            elem.addEventListener('touchstart', (e) => e.stopPropagation());
            elem.addEventListener('pointerdown', (e) => e.stopPropagation());
        });

        const sensorSubCardsState = {
            cpu: true,
            gpu: true,
            ram: true,
            cooling: true,
            storage: true
        };

        function toggleSensorSubCard(cardKey) {
            sensorSubCardsState[cardKey] = !sensorSubCardsState[cardKey];
            applySensorSubCardsState();
            saveSensorSubCardsState();
        }

        function applySensorSubCardsState() {
            let allHidden = true;
            for (const key in sensorSubCardsState) {
                const cardEl = document.getElementById(`sensor-card-${key}`);
                const statusSpan = document.getElementById(`status-${key}`);
                const isVisible = sensorSubCardsState[key];
                
                if (cardEl) {
                    if (isVisible) {
                        cardEl.classList.remove('hidden');
                        allHidden = false;
                    } else {
                        cardEl.classList.add('hidden');
                    }
                }
                if (statusSpan) {
                    statusSpan.innerText = isVisible ? 'hide' : 'show';
                }
            }

            const gridContainerEl = document.getElementById('sensor-grid-container');
            if (gridContainerEl) {
                if (allHidden) {
                    gridContainerEl.classList.add('hidden');
                } else {
                    gridContainerEl.classList.remove('hidden');
                }
            }
        }

        function saveSensorSubCardsState() {
            localStorage.setItem('remotedash_sensor_subcards_state_v2', JSON.stringify(sensorSubCardsState));
        }

        function restoreSensorSubCardsState() {
            const saved = localStorage.getItem('remotedash_sensor_subcards_state_v2');
            if (saved) {
                try {
                    const parsed = JSON.parse(saved);
                    for (const key in parsed) {
                        if (sensorSubCardsState.hasOwnProperty(key)) {
                            sensorSubCardsState[key] = parsed[key];
                        }
                    }
                } catch(e) {}
            }
            applySensorSubCardsState();
        }

        // ===== Fan names (saved on the PC in fan_names.json, like the RGB header names) =====
        const FAN_DEFAULTS = { fan1: 'Fan #1', fan2: 'Dual Pump', fan3: 'Fan #3', fan4: 'Fan #4', fan5: 'Fan #5', fan6: 'Fan #6', fan7: 'Fan #7' };
        let fanNames = {};
        function fanLabel(slot) { return fanNames[slot] || FAN_DEFAULTS[slot]; }
        function renderFanLabels() {
            for (const slot in FAN_DEFAULTS) {
                const box = document.getElementById('fanlbl-' + slot);
                if (!box || box.dataset.editing === '1') continue;
                const lbl = document.createElement('span');
                lbl.id = 'lbl-' + slot; lbl.className = 'truncate'; lbl.textContent = fanLabel(slot) + ':';
                const btn = document.createElement('button');
                btn.className = 'fan-edit no-drag'; btn.title = 'Rename'; btn.textContent = '✎';
                btn.addEventListener('click', () => startFanRename(slot));
                box.replaceChildren(lbl, btn);
            }
        }
        function startFanRename(slot) {
            const box = document.getElementById('fanlbl-' + slot);
            if (!box || box.dataset.editing === '1') return;
            box.dataset.editing = '1';
            const input = document.createElement('input');
            input.type = 'text'; input.maxLength = 24; input.placeholder = FAN_DEFAULTS[slot];
            input.value = fanNames[slot] || '';
            input.className = 'no-drag w-full min-w-0 bg-rd-body card-input border border-neutral-600 rounded px-2 py-1 text-neutral-200 outline-none text-xs';
            const save = document.createElement('button');
            save.className = 'no-drag px-2 py-1 rounded bg-neutral-300 text-black border border-neutral-300 font-bold text-xs'; save.textContent = 'Save';
            const cancel = document.createElement('button');
            cancel.className = 'no-drag px-2 py-1 rounded bg-neutral-950/60 text-neutral-300 border border-neutral-700/50 font-bold text-xs'; cancel.textContent = 'Cancel';
            const done = () => { box.dataset.editing = '0'; renderFanLabels(); };
            const commit = () => {
                const name = input.value.trim().slice(0, 24);
                if (name) fanNames[slot] = name; else delete fanNames[slot];
                socket.emit('save_fan_name', { slot: slot, name: name });
                done();
            };
            save.addEventListener('click', commit);
            cancel.addEventListener('click', done);
            input.addEventListener('keydown', (e) => { if (e.key === 'Enter') commit(); else if (e.key === 'Escape') done(); });
            [input, save, cancel].forEach(el => { el.addEventListener('pointerdown', ev => ev.stopPropagation()); el.addEventListener('mousedown', ev => ev.stopPropagation()); });
            box.replaceChildren(input, save, cancel);
            input.focus();
        }

        // ===== Vault Diagnostics panels: drag to reorder, order remembered in this browser =====
        const SUB_ORDER_KEY = 'valt87_sensor_order';
        function saveSubCardOrder() {
            const order = Array.from(document.querySelectorAll('#sensor-grid-container > .sub-card')).map(c => c.dataset.key);
            try { localStorage.setItem(SUB_ORDER_KEY, JSON.stringify(order)); } catch (e) {}
        }
        function restoreSubCardOrder() {
            const box = document.getElementById('sensor-grid-container');
            let order = null;
            try { order = JSON.parse(localStorage.getItem(SUB_ORDER_KEY) || 'null'); } catch (e) {}
            if (!box || !Array.isArray(order)) return;
            order.forEach(key => {
                const card = box.querySelector(':scope > .sub-card[data-key="' + String(key).replace(/[^a-z]/g, '') + '"]');
                if (card) box.appendChild(card);
            });
        }

        // Drag with a finger (and optionally a mouse): hold the handle and move; the page scrolls at the edges.
        function makeSortable(container, itemSel, handleSel, onDone, withMouse) {
            if (!container) return;
            container.addEventListener('pointerdown', (e) => {
                if (e.button > 0 || (e.pointerType === 'mouse' && !withMouse)) return;
                const handle = e.target.closest(handleSel);
                if (!handle || !container.contains(handle)) return;
                const item = handle.closest(itemSel);
                if (!item || item.parentElement !== container) return;
                e.preventDefault();
                let x = e.clientX, y = e.clientY, raf = 0, over = null;
                item.classList.add('dragging');
                const root = document.documentElement, oldAnchor = root.style.overflowAnchor;
                root.style.overflowAnchor = 'none';          // stop the page from jumping while cards move
                const place = () => {
                    const hit = document.elementFromPoint(x, y);
                    const target = hit && hit.closest(itemSel);
                    if (over && over !== target) over.classList.remove('drag-over');
                    over = (target && target !== item && target.parentElement === container) ? target : null;
                    if (!over) return;
                    over.classList.add('drag-over');
                    const items = Array.from(container.querySelectorAll(':scope > ' + itemSel));
                    if (items.indexOf(item) < items.indexOf(over)) over.after(item); else over.before(item);
                };
                const tick = () => {
                    const edge = 70, h = window.innerHeight;
                    let dy = 0;
                    if (y < edge) dy = -Math.ceil((edge - y) / 4);
                    else if (y > h - edge) dy = Math.ceil((y - (h - edge)) / 4);
                    if (dy) { window.scrollBy(0, dy); place(); }
                    raf = requestAnimationFrame(tick);
                };
                raf = requestAnimationFrame(tick);
                const move = (ev) => { if (ev.pointerId !== e.pointerId) return; x = ev.clientX; y = ev.clientY; place(); };
                // listen on the whole page: moving the card in the page makes the browser drop the handle's grip
                const end = (ev) => {
                    if (ev.pointerId !== e.pointerId) return;
                    cancelAnimationFrame(raf);
                    document.removeEventListener('pointermove', move);
                    document.removeEventListener('pointerup', end);
                    document.removeEventListener('pointercancel', end);
                    item.classList.remove('dragging');
                    if (over) over.classList.remove('drag-over');
                    root.style.overflowAnchor = oldAnchor;
                    onDone();
                };
                document.addEventListener('pointermove', move);
                document.addEventListener('pointerup', end);
                document.addEventListener('pointercancel', end);
            });
        }

        function toggleHalfWidth(cardId) {
            const card = document.getElementById(cardId);
            if (!card) return;
            if (card.classList.contains('md:col-span-2')) {
                card.classList.remove('md:col-span-2');
                card.classList.add('md:col-span-1');
            } else {
                card.classList.remove('md:col-span-1');
                card.classList.add('md:col-span-2');
            }
            saveLayoutState();
        }

        const EYE_ON_PATH = "M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z";
        const EYE_OFF_PATH = "M12 7c2.76 0 5 2.24 5 5 0 .65-.13 1.26-.36 1.83l2.92 2.92c1.51-1.26 2.7-2.89 3.43-4.75-1.73-4.39-6-7.5-11-7.5-1.4 0-2.74.25-3.98.7l2.16 2.16C10.74 7.13 11.35 7 12 7zM2 4.27l2.28 2.28.46.46C3.08 8.3 1.78 10.02 1 12c1.73 4.39 6 7.5 11 7.5 1.55 0 3.03-.3 4.38-.84l.42.42L19.73 22 21 20.73 3.27 3 2 4.27zM7.53 9.8l1.55 1.55c-.05.21-.08.43-.08.65 0 1.66 1.34 3 3 3 .22 0 .44-.03.65-.08l1.55 1.55c-.67.33-1.41.53-2.2.53-2.76 0-5-2.24-5-5 0-.79.2-1.53.53-2.2zm4.31-.78l3.15 3.15.02-.16c0-1.66-1.34-3-3-3l-.17.01z";

        function syncHideButton(card, isHidden) {
            const btn = card.querySelector('button[onclick^="toggleCardHide"]');
            if (!btn) return;
            const label = btn.querySelector('span');
            const path = btn.querySelector('svg path');
            if (label) label.innerText = isHidden ? 'Show' : 'Hide';
            if (path) path.setAttribute('d', isHidden ? EYE_OFF_PATH : EYE_ON_PATH);
        }

        function toggleCardHide(cardId) {
            const card = document.getElementById(cardId);
            if (!card) return;
            const content = card.querySelector('.card-content');
            if (!content || content.dataset.busy === '1') return;
            const willHide = !content.classList.contains('hidden');
            syncHideButton(card, willHide);
            content.dataset.busy = '1';
            if (willHide) {
                content.classList.add('card-closing');
                setTimeout(() => {
                    content.classList.remove('card-closing');
                    content.classList.add('hidden');
                    content.dataset.busy = '0';
                    saveLayoutState();
                    syncLazyContent();
                }, 180);
            } else {
                content.classList.remove('hidden');
                syncLazyContent();
                content.classList.add('card-opening');
                setTimeout(() => {
                    content.classList.remove('card-opening');
                    content.dataset.busy = '0';
                    saveLayoutState();
                }, 260);
            }
        }

        let dragSrcEl = null;
        function initDragAndDrop() {
            document.querySelectorAll('.dash-card').forEach(card => {
                const handle = card.querySelector('.drag-handle');
                if (handle) {
                    handle.addEventListener('mousedown', () => { card.setAttribute('draggable', 'true'); });
                    handle.addEventListener('mouseup', () => { card.setAttribute('draggable', 'false'); });
                }

                card.addEventListener('dragstart', (e) => {
                    dragSrcEl = card;
                    card.classList.add('dragging');
                    e.dataTransfer.effectAllowed = 'move';
                });
                card.addEventListener('dragover', (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; });
                card.addEventListener('dragenter', () => { if (card !== dragSrcEl) card.classList.add('drag-over'); });
                card.addEventListener('dragleave', () => card.classList.remove('drag-over'));
                card.addEventListener('drop', (e) => {
                    e.stopPropagation();
                    if (dragSrcEl && dragSrcEl !== card) {
                        const allCards = Array.from(gridContainer.querySelectorAll('.dash-card'));
                        if (allCards.indexOf(dragSrcEl) < allCards.indexOf(card)) card.after(dragSrcEl);
                        else card.before(dragSrcEl);
                        saveLayoutState();
                    }
                });
                card.addEventListener('dragend', () => {
                    card.classList.remove('dragging');
                    card.setAttribute('draggable', 'false');
                    document.querySelectorAll('.dash-card').forEach(c => c.classList.remove('drag-over'));
                });
            });
        }

        function saveLayoutState() {
            const state = Array.from(gridContainer.querySelectorAll('.dash-card')).map(c => ({
                id: c.id,
                hidden: c.querySelector('.card-content')?.classList.contains('hidden') || false,
                isHalf: c.classList.contains('md:col-span-1')
            }));
            localStorage.setItem('remotedash_dash_layout_v3', JSON.stringify(state));
        }

        function restoreLayoutState() {
            const saved = localStorage.getItem('remotedash_dash_layout_v3');
            if (!saved) return;
            try {
                JSON.parse(saved).forEach(item => {
                    const card = document.getElementById(item.id);
                    if (card) {
                        gridContainer.appendChild(card);
                        if (item.hidden) { card.querySelector('.card-content')?.classList.add('hidden'); syncHideButton(card, true); }
                        if (item.isHalf) { card.classList.remove('md:col-span-2'); card.classList.add('md:col-span-1'); }
                    }
                });
            } catch(e) {}
        }

        function resetLayout() {
            localStorage.removeItem('remotedash_dash_layout_v3');
            localStorage.removeItem('remotedash_sensor_subcards_state_v2');
            localStorage.removeItem(SUB_ORDER_KEY);
            location.reload();
        }

        function syncDevices() {
            socket.emit('request_hardware_data');
            sendColorUpdate();
        }

        function handleZipCodeLookup() {
            const zipInput = document.getElementById('zipcode-input').value.trim();
            if (zipInput && castStreamOn) socket.emit('fetch_weather', { zip: zipInput });
        }

        socket.on('weather_update', (data) => {
            if (!castStreamOn || !data || data.error) return;
            document.getElementById('city-temp-display').innerText = `${data.temp}°F / ${data.desc}`;
            document.getElementById('city-name-display').innerText = `${data.city} (${data.zip || 'Local'})`;
            const forecastBox = document.getElementById('forecast-container');
            if (data.daily && data.daily.length > 0) {
                forecastBox.innerHTML = '';
                data.daily.forEach((day) => {
                    const card = document.createElement('div');
                    card.className = "forecast-item flex-1 min-w-[76px] bg-rd-body card-inner border border-neutral-800/60 rounded p-2 text-center flex flex-col justify-between shadow-sm";
                    card.innerHTML = `<div class="font-mono font-bold text-neutral-300 uppercase text-xs"><span>${day.day_name}</span></div><div class="my-0.5"><span>${day.icon}</span></div><div class="font-mono font-bold text-neutral-200 text-xs"><span>${day.max_temp}°</span></div><div class="font-mono text-neutral-600 text-xs"><span>${day.min_temp}°</span></div>`;
                    forecastBox.appendChild(card);
                });
            }
        });

        socket.on('connect', () => {
            if (castStreamOn) socket.emit('fetch_weather', {});
            socket.emit('request_hardware_data');
        });

        // live clock now lives in startClock()/stopClock() (Hub Cast stream switch)

        async function updateSpotifyEmbed() {
            const val = document.getElementById('spotify-url-input').value.trim();
            const status = document.getElementById('spotify-status');
            if (!val) return;
            try {
                const res = await fetch('/spotify/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: val }) });
                const data = await res.json();
                if (!data.ok) { status.textContent = data.error || 'Could not save'; return; }
                document.getElementById('spotify-iframe').dataset.src = data.url;
                status.textContent = 'Saved. This playlist loads every time the hub starts.';
                syncLazyContent();
            } catch (e) { status.textContent = 'Could not save. Is the hub running?'; }
        }
        async function resetSpotifyEmbed() {
            const status = document.getElementById('spotify-status');
            try {
                const data = await (await fetch('/spotify/reset', { method: 'POST' })).json();
                if (!data.ok) { status.textContent = data.error || 'Could not reset'; return; }
                document.getElementById('spotify-url-input').value = '';
                document.getElementById('spotify-iframe').dataset.src = data.url;
                status.textContent = 'Back to the default playlist.';
                syncLazyContent();
            } catch (e) { status.textContent = 'Could not reset. Is the hub running?'; }
        }

        const audioEngine = document.getElementById('vlc-audio-engine');
        const playBtn = document.getElementById('audio-play-btn');
        let playlist = [], currentTrackIndex = 0, currentAudioUrl = null;
        const AUDIO_EXTS = ['.mp3', '.flac', '.wav', '.ogg', '.oga', '.m4a', '.aac', '.opus', '.weba', '.webm', '.wma', '.aif', '.aiff', '.alac', '.ape', '.mka', '.mid', '.midi'];

        function loadAudioFile(e) {
            if (e.target.files[0]) { 
                playlist = Array.from(e.target.files);
                populatePlaylistSelect();
                playTrack(0); 
            }
        }
        function loadAudioDirectory(e) {
            playlist = Array.from(e.target.files).filter(f => AUDIO_EXTS.some(ext => f.name.toLowerCase().endsWith(ext)));
            if (playlist.length > 0) {
                populatePlaylistSelect();
                playTrack(0);
            }
        }
        function populatePlaylistSelect() {
            const pSelect = document.getElementById('playlist-select');
            pSelect.innerHTML = '';
            playlist.forEach((track, idx) => {
                const opt = document.createElement('option');
                opt.value = idx;
                opt.innerText = `${idx + 1}. ${track.name}`;
                pSelect.appendChild(opt);
            });
        }
        function onPlaylistSelect(val) {
            if (val !== "") {
                playTrack(parseInt(val, 10));
            }
        }
        function playTrack(idx) {
            if (idx < 0 || idx >= playlist.length) return;
            currentTrackIndex = idx;
            document.getElementById('playlist-select').value = idx;
            if (currentAudioUrl) URL.revokeObjectURL(currentAudioUrl);   // free the previous track's memory
            currentAudioUrl = URL.createObjectURL(playlist[idx]);
            audioEngine.src = currentAudioUrl;
            const p = audioEngine.play();
            if (p && p.catch) p.catch(() => { playBtn.innerText = "▶ PLAY"; });
            playBtn.innerText = "⏸ PAUSE";
            document.getElementById('audio-title').innerText = playlist[idx].name;
        }
        function rewindAudio() { if (audioEngine.src) audioEngine.currentTime = Math.max(0, audioEngine.currentTime - 10); }
        function forwardAudio() { if (audioEngine.src && audioEngine.duration) audioEngine.currentTime = Math.min(audioEngine.duration, audioEngine.currentTime + 10); }
        function toggleAudioPlay() {
            if (!audioEngine.src) return;
            if (audioEngine.paused) { audioEngine.play(); playBtn.innerText = "⏸ PAUSE"; }
            else { audioEngine.pause(); playBtn.innerText = "▶ PLAY"; }
        }
        function prevTrack() { if (playlist.length > 0) playTrack((currentTrackIndex - 1 + playlist.length) % playlist.length); }
        function nextTrack() { if (playlist.length > 0) playTrack((currentTrackIndex + 1) % playlist.length); }
        function seekAudio(val) { if (audioEngine.duration) audioEngine.currentTime = (val / 100) * audioEngine.duration; }

        audioEngine.addEventListener('error', () => {
            if (audioEngine.src) {
                document.getElementById('audio-title').innerText = "Can't play this file in your browser";
                playBtn.innerText = "▶ PLAY";
            }
        });

        audioEngine.addEventListener('ended', () => {
            if (playlist.length > 0) {
                nextTrack();
            }
        });

        audioEngine.addEventListener('timeupdate', () => {
            if (audioEngine.duration) {
                document.getElementById('audio-seek').value = (audioEngine.currentTime / audioEngine.duration) * 100;
                document.getElementById('audio-current-time').innerText = new Date(audioEngine.currentTime * 1000).toISOString().substr(14, 5);
                document.getElementById('audio-duration').innerText = new Date(audioEngine.duration * 1000).toISOString().substr(14, 5);
            }
        });

        function setDpiScale(val) {
            const scale = parseInt(val, 10);
            document.getElementById('dpi-scale-value').innerText = scale + '%';
            document.body.style.zoom = scale + '%';
            localStorage.setItem('remotedash_ui_dpi_scale', scale);
        }

        function adjustDpiScale(amount) {
            let current = parseInt(localStorage.getItem('remotedash_ui_dpi_scale') || '100', 10) + amount;
            current = Math.max(50, Math.min(200, current));
            setDpiScale(current);
        }

        function setFontScale(val) {
            const scale = parseInt(val, 10);
            document.getElementById('font-scale-value').innerText = scale + '%';
            const multiplier = scale / 100;
            document.body.style.setProperty('--font-scale-multiplier', multiplier);
            localStorage.setItem('remotedash_ui_font_scale', scale);
        }

        function adjustFontScale(amount) {
            let current = parseInt(localStorage.getItem('remotedash_ui_font_scale') || '100', 10) + amount;
            current = Math.max(50, Math.min(200, current));
            setFontScale(current);
        }

        // ===== Themes (see docs/ADDING_A_THEME.md). ramp = the 11 shades that replace every gray in the page. =====
        const UI_THEMES = {
            valt87: { name: "Valt87", bodyBg: "#0f0d03", cardBg: "#1a1600", innerBg: "#0d0b00", borderColor: "#ffd700", textColor: "#ffe875", subTextColor: "#ffd700", accentColor: "#d4af37", defaultColor: "#FFB000", defaultBrightness: 80, crt: true, light: false,
                ramp: {"50":"254 252 232","100":"254 249 195","200":"254 240 138","300":"253 224 71","400":"250 204 21","500":"234 179 8","600":"202 138 4","700":"161 98 7","800":"133 77 14","900":"113 63 18","950":"66 32 6"} }
        };
        const DEFAULT_THEME = 'valt87';

        function changeUITheme(themeKey) {
            if (!UI_THEMES[themeKey]) themeKey = DEFAULT_THEME;
            const theme = UI_THEMES[themeKey];
            const appBody = document.getElementById('app-body');
            const rootStyle = document.documentElement.style;
            const rgb = h => { h = h.replace('#', ''); return [0, 2, 4].map(i => parseInt(h.substr(i, 2), 16)).join(' '); };

            Object.entries(theme.ramp).forEach(([step, val]) => rootStyle.setProperty('--n-' + step, val));
            rootStyle.setProperty('--rd-body', rgb(theme.bodyBg));
            rootStyle.setProperty('--rd-card', rgb(theme.cardBg));
            rootStyle.setProperty('--rd-accent', rgb(theme.accentColor));
            rootStyle.setProperty('--rd-sub', rgb(theme.subTextColor));
            rootStyle.setProperty('--rd-text', rgb(theme.textColor));
            appBody.classList.toggle('fx-crt', !!theme.crt);
            appBody.classList.toggle('fx-light', !!theme.light);

            appBody.style.backgroundColor = theme.bodyBg;
            appBody.style.color = theme.textColor;

            const headerCard = document.getElementById('header-card');
            if (headerCard) {
                headerCard.style.backgroundColor = theme.cardBg;
                headerCard.style.borderColor = theme.borderColor;
                headerCard.style.color = theme.textColor;
            }

            const badge = document.getElementById('theme-badge');
            if (badge) {
                if (badge.tagName === 'SELECT') badge.value = themeKey; else badge.innerText = theme.name;
                badge.style.backgroundColor = "rgb(var(--n-400) / 0.2)";
                badge.style.color = theme.subTextColor;
                badge.style.borderColor = theme.borderColor;
            }

            document.querySelectorAll('.theme-card').forEach(c => {
                c.style.backgroundColor = theme.cardBg;
                c.style.borderColor = theme.borderColor;
                c.style.color = theme.textColor;
            });
            document.querySelectorAll('.card-inner, .card-input').forEach(c => {
                c.style.backgroundColor = theme.innerBg;
                c.style.borderColor = theme.borderColor;
                c.style.color = theme.textColor;
            });

            if (theme.defaultBrightness !== undefined) {
                brightnessSlider.value = theme.defaultBrightness;
                brightnessVal.innerText = theme.defaultBrightness;
            }
            colorPicker.value = theme.defaultColor;
            hexInput.value = theme.defaultColor.replace('#', '').toUpperCase();
            updatePreview(theme.defaultColor, false);
            try { localStorage.setItem('remotedash_theme', themeKey); } catch (e) {}
        }

        // ===== Devices & Zones (merged target picker + hardware list + header names) =====
        let activeTarget = { deviceId: 'all', zoneId: 'all' };
        let hwDevices = [];
        let zoneNames = {};

        function mk(tag, cls, text) {
            const e = document.createElement(tag);
            if (cls) e.className = cls;
            if (text !== undefined) e.textContent = text;
            return e;
        }
        function zoneLabel(dev, zone) {
            return (zoneNames[dev.key] && zoneNames[dev.key][zone.key]) || '';
        }
        function setLocalZoneName(devKey, zoneKey, name) {
            if (!zoneNames[devKey]) zoneNames[devKey] = {};
            if (name) zoneNames[devKey][zoneKey] = name;
            else { delete zoneNames[devKey][zoneKey]; if (!Object.keys(zoneNames[devKey]).length) delete zoneNames[devKey]; }
        }
        function styleTargetBtn(btn, on) {
            btn.classList.add('target-btn');
            btn.classList.toggle('is-active', on);
        }
        function selectTarget(deviceId, zoneId) {
            activeTarget = { deviceId: String(deviceId), zoneId: String(zoneId) };
            renderDevices();
            sendColorUpdate();
        }
        function startZoneRename(dev, zone, left, actions) {
            const input = mk('input', 'no-drag w-full bg-rd-body card-input border border-neutral-600 rounded px-2 py-1 text-neutral-200 outline-none text-xs');
            input.type = 'text';
            input.maxLength = 24;
            input.placeholder = 'Name (e.g. Fans)';
            input.value = zoneLabel(dev, zone);
            const save = mk('button', 'no-drag px-2 py-1 rounded bg-neutral-300 text-black border border-neutral-300 font-bold text-xs', 'Save');
            const cancel = mk('button', 'no-drag px-2 py-1 rounded bg-neutral-950/60 text-neutral-300 border border-neutral-700/50 font-bold text-xs', 'Cancel');
            const commit = () => {
                const name = input.value.trim().slice(0, 24);
                setLocalZoneName(dev.key, zone.key, name);
                socket.emit('save_zone_name', { device: dev.key, zone: zone.key, name: name });
                renderDevices();
            };
            save.addEventListener('click', commit);
            cancel.addEventListener('click', renderDevices);
            input.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') commit();
                else if (e.key === 'Escape') renderDevices();
            });
            left.replaceChildren(input);
            actions.replaceChildren(save, cancel);
            input.focus();
            input.select();
        }
        function renderDevices() {
            const box = document.getElementById('device-list-container');
            document.getElementById('hw-count-badge').innerText = hwDevices.length + (hwDevices.length === 1 ? ' device' : ' devices');
            styleTargetBtn(document.getElementById('target-all-btn'), activeTarget.deviceId === 'all');
            const frag = document.createDocumentFragment();
            if (!hwDevices.length) {
                frag.appendChild(mk('p', 'text-neutral-500 italic', 'No OpenRGB devices found. Is the OpenRGB SDK server running?'));
            }
            hwDevices.forEach((dev, dIdx) => {
                const wrap = mk('div', 'bg-rd-body border border-neutral-800/50 rounded p-2.5 space-y-1.5 text-neutral-300');
                const head = mk('div', 'flex items-center justify-between gap-2');
                const title = mk('div', 'min-w-0');
                title.append(mk('div', 'font-bold text-neutral-300 truncate', dev.name),
                             mk('div', 'text-[10px] text-neutral-500 font-mono', (dev.type ? dev.type.toLowerCase() + ' - ' : '') + dev.zones.length + (dev.zones.length === 1 ? ' zone' : ' zones')));
                const devBtn = mk('button', 'no-drag shrink-0 px-2 py-1 rounded border font-bold transition text-xs', 'Whole device');
                styleTargetBtn(devBtn, activeTarget.deviceId === String(dIdx) && activeTarget.zoneId === 'all');
                devBtn.addEventListener('click', () => selectTarget(dIdx, 'all'));
                head.append(title, devBtn);
                wrap.appendChild(head);

                dev.zones.forEach((zone, zIdx) => {
                    const row = mk('div', 'flex items-center justify-between gap-2 rounded border border-neutral-800/60 px-2 py-1.5');
                    const left = mk('div', 'min-w-0 flex-1');
                    const label = zoneLabel(dev, zone);
                    left.append(mk('div', 'font-bold text-neutral-300 truncate', label || zone.name),
                                mk('div', 'text-[10px] text-neutral-500 font-mono truncate', (label ? zone.name + ' - ' : '') + 'Zone ' + (zIdx + 1)));
                    const actions = mk('div', 'flex items-center gap-1.5 shrink-0');
                    const edit = mk('button', 'no-drag px-2 py-1 rounded bg-neutral-950/60 hover:bg-neutral-900 text-neutral-300 border border-neutral-700/50 font-bold transition text-xs', '✎');
                    edit.title = 'Rename this header';
                    edit.addEventListener('click', () => startZoneRename(dev, zone, left, actions));
                    const tgt = mk('button', 'no-drag px-2 py-1 rounded border font-bold transition text-xs', 'Target');
                    styleTargetBtn(tgt, activeTarget.deviceId === String(dIdx) && activeTarget.zoneId === String(zIdx));
                    tgt.addEventListener('click', () => selectTarget(dIdx, zIdx));
                    actions.append(edit, tgt);
                    row.append(left, actions);
                    wrap.appendChild(row);
                });
                frag.appendChild(wrap);
            });
            box.replaceChildren(frag);
        }
        socket.on('zone_names_update', (names) => { zoneNames = names || {}; renderDevices(); });
        socket.on('fan_names_update', (names) => { fanNames = names || {}; renderFanLabels(); });

        function setSwatch(hex) { colorPicker.value = hex; hexInput.value = hex.replace('#', '').toUpperCase(); updatePreview(hex, true); }
        function applyHexBox(final) {
            let h = hexInput.value.replace(/[^0-9a-fA-F]/g, '').slice(0, 6).toUpperCase();
            hexInput.value = h;
            if (final && h.length === 3) { h = h.split('').map(c => c + c).join(''); hexInput.value = h; }
            if (h.length === 6) { colorPicker.value = '#' + h; updatePreview('#' + h, true); }
            else if (final) hexInput.value = colorPicker.value.replace('#', '').toUpperCase();
        }
        hexInput.addEventListener('input', () => applyHexBox(false));
        hexInput.addEventListener('blur', () => applyHexBox(true));
        hexInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') { applyHexBox(true); hexInput.blur(); } });

        function updatePreview(hex, triggerUpdate = true) {
            document.querySelectorAll('.rig-component').forEach(el => { el.style.borderColor = hex; el.style.boxShadow = `0 0 12px ${hex}`; });
            if (triggerUpdate) sendColorUpdate();
        }

        // Sends at most ~11 updates per second while dragging; the final value is always sent.
        let colorSendTimer = null, colorSendLast = 0;
        function sendColorUpdate() {
            clearTimeout(colorSendTimer);
            const wait = Math.max(0, 90 - (Date.now() - colorSendLast));
            colorSendTimer = setTimeout(() => {
                colorSendLast = Date.now();
                socket.emit('update_color_state', { deviceId: activeTarget.deviceId, zoneId: activeTarget.zoneId, color: colorPicker.value, brightness: parseInt(brightnessSlider.value, 10) });
            }, wait);
        }

        colorPicker.addEventListener('input', () => { hexInput.value = colorPicker.value.replace('#', '').toUpperCase(); updatePreview(colorPicker.value, true); });
        brightnessSlider.addEventListener('input', () => { brightnessVal.innerText = brightnessSlider.value; sendColorUpdate(); });

        function quickAction(type) {
            if (type === 'off') setSwatch('#000000');
            else if (type === 'white') { brightnessSlider.value = 30; brightnessVal.innerText = '30'; setSwatch('#FFFFFF'); }
            else if (type === 'brightness_max') { brightnessSlider.value = 100; brightnessVal.innerText = '100'; sendColorUpdate(); }
        }

        function loadProfile(pName) { if (pName) socket.emit('load_openrgb_profile', { name: pName }); }

        socket.on('hardware_data_update', (data) => {
            const statusEl = document.getElementById('connection-status');
            if (data.is_connected) {
                statusEl.innerHTML = '<span class="w-2.5 h-2.5 rounded-full bg-emerald-400"></span> Reactor link online';
                statusEl.className = 'text-emerald-400 font-bold flex items-center gap-1.5 pt-0.5 text-xs';
            }
            if (data.profiles) {
                const pSelect = document.getElementById('profiles-select');
                pSelect.innerHTML = '<option value="">Select a profile to load...</option>';
                data.profiles.forEach(p => { const opt = document.createElement('option'); opt.value = p; opt.innerText = p; pSelect.appendChild(opt); });
            }
            if (data.zone_names) zoneNames = data.zone_names;
            if (data.fan_names) { fanNames = data.fan_names; renderFanLabels(); }
            if (data.devices) {
                hwDevices = data.devices;
                if (activeTarget.deviceId !== 'all' && !hwDevices[parseInt(activeTarget.deviceId, 10)]) activeTarget = { deviceId: 'all', zoneId: 'all' };
                renderDevices();
            }
        });

        function updateRowVisibility(rowId, valText) {
            const row = document.getElementById('row-' + rowId) || document.getElementById(rowId)?.closest('div');
            if (!row) return;
            if (!valText || valText === 'N/A' || valText === '0 RPM' || valText === '0 °C' || valText === '0 MHz' || valText === '0 W' || valText === '0%') {
                row.style.display = 'none';
            } else {
                row.style.display = 'flex';
            }
        }

        let telemetryBusy = false;
        async function updateTelemetryDashboard() {
            if (telemetryBusy || !sensorsOn || document.body.classList.contains('valt-sealed')) return;
            telemetryBusy = true;
            try {
                const res = await fetch('/metrics');
                const data = await res.json();

                document.getElementById('specsBannerText').innerHTML = `<strong>CPU:</strong> ${data.specs.cpu_name} | <strong>GPU:</strong> ${data.specs.gpu_name}`;

                document.getElementById('cpuFreq').innerText = data.cpu.freq ? data.cpu.freq + ' GHz' : 'No Data';
                document.getElementById('cpuTemp').innerText = data.cpu.temp ? data.cpu.temp + ' °C' : '0 °C';
                document.getElementById('cpuPower').innerText = data.cpu.power ? data.cpu.power + ' W' : 'N/A';
                document.getElementById('cpuUsage').innerText = data.cpu.percent + '%';
                document.getElementById('cpuVolt').innerText = data.cpu.voltage ? data.cpu.voltage + ' V' : 'N/A';

                document.getElementById('ramBrand').innerText = data.ram.brand ? data.ram.brand : 'N/A';
                document.getElementById('ramTotal').innerText = data.ram.total + ' GB';
                document.getElementById('ramSpeed').innerText = data.ram.speed ? data.ram.speed : 'N/A';
                document.getElementById('ramTemp1').innerText = data.ram.temp1 ? data.ram.temp1 + ' °C' : 'N/A';
                document.getElementById('ramTemp2').innerText = data.ram.temp2 ? data.ram.temp2 + ' °C' : 'N/A';
                document.getElementById('ramVolt').innerText = data.ram.voltage ? data.ram.voltage : 'N/A';

                updateRowVisibility('ramTemp1', document.getElementById('ramTemp1').innerText);
                updateRowVisibility('ramTemp2', document.getElementById('ramTemp2').innerText);

                if (data.gpu.available) {
                    document.getElementById('gpuClock').innerText = data.gpu.clock ? data.gpu.clock + ' MHz' : '0 MHz';
                    document.getElementById('gpuTemp').innerText = data.gpu.temp ? data.gpu.temp + ' °C' : '0 °C';
                    document.getElementById('gpuHotSpot').innerText = data.gpu.hot_spot ? data.gpu.hot_spot + ' °C' : 'N/A';
                    document.getElementById('gpuMemJunction').innerText = data.gpu.mem_junction ? data.gpu.mem_junction + ' °C' : 'N/A';
                    document.getElementById('gpuPower').innerText = data.gpu.power ? data.gpu.power + ' W' : '0 W';
                    document.getElementById('gpuMemClock').innerText = data.gpu.mem_clock ? data.gpu.mem_clock + ' MHz' : '0 MHz';
                    document.getElementById('gpuVram').innerText = data.gpu.vram_percent !== undefined ? data.gpu.vram_percent + '%' : '0%';
                    document.getElementById('gpuFan1').innerText = data.gpu.fan1 ? data.gpu.fan1 : 'N/A';
                    document.getElementById('gpuFan2').innerText = data.gpu.fan2 ? data.gpu.fan2 : 'N/A';
                    document.getElementById('gpuFan3').innerText = data.gpu.fan3 ? data.gpu.fan3 : 'N/A';
                } else {
                    document.getElementById('gpuTemp').innerText = "No GPU detected";
                }

                const fans = [
                    { id: 'fan1', val: data.cooling.fan1 },
                    { id: 'fan2', val: data.cooling.fan2 },
                    { id: 'fan3', val: data.cooling.fan3 },
                    { id: 'fan4', val: data.cooling.fan4 },
                    { id: 'fan5', val: data.cooling.fan5 },
                    { id: 'fan6', val: data.cooling.fan6 },
                    { id: 'fan7', val: data.cooling.fan7 }
                ];

                fans.forEach(f => {
                    const displayVal = f.val ? f.val : 'N/A';
                    document.getElementById(f.id).innerText = displayVal;
                    updateRowVisibility(f.id, displayVal);
                });

                updateRowVisibility('gpuHotSpot', document.getElementById('gpuHotSpot').innerText);
                updateRowVisibility('gpuMemJunction', document.getElementById('gpuMemJunction').innerText);
                updateRowVisibility('gpuFan1', document.getElementById('gpuFan1').innerText);
                updateRowVisibility('gpuFan2', document.getElementById('gpuFan2').innerText);
                updateRowVisibility('gpuFan3', document.getElementById('gpuFan3').innerText);

                renderStorage(data.storage || []);

            } catch (e) {
                console.error("Telemetry fetch error:", e);
            } finally {
                telemetryBusy = false;
            }
        }

        setInterval(() => {
            if (!sensorsOn || document.hidden || !isCardVisible('card-telemetry')) return;   // nothing to show -> no polling
            updateTelemetryDashboard();
        }, 2000);
        document.addEventListener('visibilitychange', () => { if (!document.hidden) updateTelemetryDashboard(); });


        // ===== System Sensor on/off (off = no polling, no sensor reads, less memory) =====
        let sensorsOn = localStorage.getItem('remotedash_sensors') !== 'off';
        function applySensors(on) {
            sensorsOn = on;
            localStorage.setItem('remotedash_sensors', on ? 'on' : 'off');
            const card = document.getElementById('card-telemetry');
            if (card) card.classList.toggle('sensors-off', !on);
            document.getElementById('sensors-switch-label').innerText = on ? 'Sensors On' : 'Sensors Off';
            const dot = document.getElementById('sensors-switch-dot');
            dot.classList.toggle('bg-neutral-300', on);
            dot.classList.toggle('bg-neutral-600', !on);
            document.getElementById('sensors-switch-btn').classList.toggle('opacity-70', !on);
            document.getElementById('polling-text').innerText = on ? 'Telemetry Live' : 'Telemetry Off';
            document.getElementById('polling-dot').classList.toggle('animate-pulse', on);
            if (on) { lastStorageSig = ''; updateTelemetryDashboard(); }
            else { lastStorageSig = ''; document.getElementById('storage-list').replaceChildren(); }
        }
        function toggleSensors() { applySensors(!sensorsOn); }

        // ===== Hub Cast stream switch (weather + clock) =====
        let castStreamOn = localStorage.getItem('remotedash_cast_stream') !== 'off';
        let clockTimer = null;
        function tickClock() {
            const now = new Date();
            document.getElementById('live-time-display').innerText = now.toLocaleTimeString('en-US', { hour12: true });
            document.getElementById('live-date-display').innerText = now.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
        }
        function startClock() { if (!clockTimer) { tickClock(); clockTimer = setInterval(tickClock, 1000); } }
        function stopClock() { if (clockTimer) { clearInterval(clockTimer); clockTimer = null; } }

        function applyCastStream(on, fetchNow) {
            castStreamOn = on;
            localStorage.setItem('remotedash_cast_stream', on ? 'on' : 'off');
            const label = document.getElementById('cast-stream-label');
            const dot = document.getElementById('cast-stream-dot');
            const btn = document.getElementById('cast-stream-btn');
            if (label) label.innerText = on ? 'Stream On' : 'Stream Off';
            if (dot) { dot.classList.toggle('bg-neutral-300', on); dot.classList.toggle('bg-neutral-600', !on); }
            if (btn) btn.classList.toggle('opacity-70', !on);
            if (on) {
                startClock();
                if (fetchNow && socket.connected) {
                    const zip = document.getElementById('zipcode-input').value.trim();
                    socket.emit('fetch_weather', zip ? { zip: zip } : {});
                }
            } else {
                stopClock();
                document.getElementById('live-time-display').innerText = '--:--:--';
                document.getElementById('live-date-display').innerText = 'Clock paused';
                document.getElementById('city-temp-display').innerText = '--°F / Stream off';
                document.getElementById('city-name-display').innerText = 'No data being used';
                const fb = document.getElementById('forecast-container');
                fb.replaceChildren();
                const note = document.createElement('div');
                note.className = 'text-neutral-500 italic p-2 text-xs';
                note.textContent = 'Stream off - weather requests paused to save data.';
                fb.appendChild(note);
            }
        }
        function toggleCastStream() { applyCastStream(!castStreamOn, true); }

        // ===== Storage sub-card =====
        let lastStorageSig = '';
        let storageEditing = false;       // while a drive is being renamed, the card is not redrawn under the cursor
        function renameDrive(d, labelBox) {
            storageEditing = true;
            const input = document.createElement('input');
            input.type = 'text';
            input.maxLength = 24;
            input.value = d.label || '';
            input.placeholder = 'Drive ' + d.letter;
            input.className = 'no-drag w-full min-w-0 bg-neutral-900 border border-neutral-600 rounded px-1.5 py-0.5 text-neutral-200 text-xs font-mono';
            let done = false;
            const finish = (save) => {
                if (done) return;
                done = true;
                const finishUp = () => { storageEditing = false; lastStorageSig = ''; updateTelemetryDashboard(); };
                if (!save) { finishUp(); return; }
                fetch('/drives/rename', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ letter: d.letter, name: input.value })
                }).catch(() => {}).finally(finishUp);
            };
            input.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') finish(true);
                else if (e.key === 'Escape') finish(false);
            });
            input.addEventListener('blur', () => finish(true));
            labelBox.replaceChildren(input);
            input.focus();
            input.select();
        }
        function renderStorage(list) {
            if (storageEditing) return;
            const sig = JSON.stringify(list);
            if (sig === lastStorageSig) return;
            lastStorageSig = sig;
            const box = document.getElementById('storage-list');
            if (!box) return;
            const frag = document.createDocumentFragment();
            list.forEach(d => {
                const chip = document.createElement('div');
                chip.className = 'bg-neutral-950/60 border border-neutral-800/60 rounded px-3 py-2 min-w-[150px] flex-1 space-y-1.5';
                const tip = [d.name, d.total_gb ? d.used_gb + ' GB of ' + d.total_gb + ' GB used' : ''].filter(Boolean).join(' - ');
                if (tip) chip.title = tip;
                const top = document.createElement('div');
                top.className = 'flex items-center justify-between gap-3';
                const l = document.createElement('span');
                l.className = 'flex items-center gap-1.5 min-w-0';
                const ltxt = document.createElement('span');
                ltxt.className = 'truncate';
                ltxt.textContent = d.label || ('Drive ' + d.letter);
                const pen = document.createElement('button');
                pen.type = 'button';
                pen.className = 'no-drag text-neutral-500 hover:text-neutral-200 text-xs leading-none';
                pen.title = 'Rename this drive';
                pen.textContent = '\u270E';
                pen.addEventListener('click', () => renameDrive(d, l));
                l.append(ltxt, pen);
                const t = document.createElement('span');
                t.className = 'font-bold text-neutral-300';
                t.textContent = d.temp ? d.temp + ' °C' : 'N/A';
                top.append(l, t);
                chip.appendChild(top);
                if (d.used_pct !== null && d.used_pct !== undefined) {
                    const bar = document.createElement('div');
                    bar.className = 'h-1.5 rounded-sm bg-neutral-800 overflow-hidden';
                    const fill = document.createElement('div');
                    fill.className = 'h-full bg-neutral-400';
                    fill.style.width = Math.min(100, d.used_pct) + '%';
                    bar.appendChild(fill);
                    const pct = document.createElement('div');
                    pct.className = 'text-[10px] text-neutral-400 font-mono';
                    pct.textContent = d.used_pct + '% used';
                    chip.append(bar, pct);
                }
                if (d.read_pct !== null && d.read_pct !== undefined) {
                    const io = document.createElement('div');
                    io.className = 'text-[10px] text-neutral-400 font-mono';
                    io.title = 'Live disk activity, same as Task Manager';
                    io.textContent = 'Read ' + d.read_pct + '%  Write ' + d.write_pct + '%';
                    chip.appendChild(io);
                }
                frag.appendChild(chip);
            });
            if (!list.length) {
                const e = document.createElement('div');
                e.className = 'text-neutral-500 italic';
                e.textContent = 'No storage detected';
                frag.appendChild(e);
            }
            box.replaceChildren(frag);
        }

        // ===== Steam launcher (list comes from the Lua scanner on the PC) =====
        let steamLoaded = false, steamGames = [], steamFilterTimer = null;
        async function loadSteamGames(force) {
            const status = document.getElementById('steam-status');
            status.innerText = 'Scanning Steam libraries...';
            try {
                const res = await fetch('/steam/games' + (force ? '?refresh=1' : ''));
                const data = await res.json();
                steamGames = data.games || [];
                steamLoaded = true;
                status.innerText = data.error ? data.error : steamGames.length + ' installed - scanned by ' + data.engine;
                document.getElementById('steam-count-badge').innerText = steamGames.length ? '(' + steamGames.length + ')' : '';
                renderSteamList();
            } catch (e) {
                status.innerText = 'Steam scan failed';
            }
        }
        function renderSteamListSoon() {
            clearTimeout(steamFilterTimer);
            steamFilterTimer = setTimeout(renderSteamList, 150);
        }
        function renderSteamList() {
            const q = document.getElementById('steam-filter').value.trim().toLowerCase();
            const frag = document.createDocumentFragment();
            steamGames.forEach(g => {
                if (q && !g.name.toLowerCase().includes(q)) return;
                const row = document.createElement('div');
                row.className = 'bg-rd-body card-inner border border-neutral-800/50 p-2 rounded flex justify-between items-center gap-2 text-xs';
                const nm = document.createElement('span');
                nm.className = 'font-bold text-neutral-300 truncate min-w-0';
                nm.textContent = g.name;
                const btn = document.createElement('button');
                btn.dataset.appid = g.appid;
                btn.className = 'no-drag shrink-0 px-2.5 py-1 rounded bg-neutral-500/20 hover:bg-neutral-500/40 text-neutral-300 border border-neutral-500/50 font-bold transition text-xs';
                btn.textContent = '▶ Launch';
                row.append(nm, btn);
                frag.appendChild(row);
            });
            document.getElementById('steam-list').replaceChildren(frag);
        }
        async function launchSteamGame(appid, btn) {
            const status = document.getElementById('steam-status');
            const old = btn.textContent;
            btn.textContent = 'Launching...';
            try {
                const res = await fetch('/steam/launch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ appid: appid }) });
                const data = await res.json();
                status.innerText = data.ok ? 'Launching ' + data.name + '...' : (data.error || 'Launch failed');
            } catch (e) {
                status.innerText = 'Launch failed';
            }
            setTimeout(() => { btn.textContent = old; }, 2500);
        }
        document.getElementById('steam-list').addEventListener('click', (e) => {
            const b = e.target.closest('button[data-appid]');
            if (b) launchSteamGame(b.dataset.appid, b);
        });

        function openSupport() { const m = document.getElementById('support-modal'); m.classList.remove('hidden'); m.classList.add('flex'); }
        function closeSupport() { const m = document.getElementById('support-modal'); m.classList.add('hidden'); m.classList.remove('flex'); }
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSupport(); });
        async function copyBtc() {
            const input = document.getElementById('btc-address'), btn = document.getElementById('btc-copy-btn');
            try { await navigator.clipboard.writeText(input.value); }
            catch (e) { input.select(); try { document.execCommand('copy'); } catch (e2) {} }
            btn.textContent = 'Copied!';
            setTimeout(() => { btn.textContent = 'Copy'; }, 1800);
        }

        async function checkUpdates() {
            const btn = document.getElementById('update-btn');
            btn.textContent = 'Checking...';
            try {
                const d = await (await fetch('/update/check')).json();
                if (!d.ok) btn.textContent = d.error;
                else if (d.newer) { btn.textContent = 'v' + d.latest + ' available - open releases'; btn.onclick = () => window.open(d.url, '_blank', 'noopener'); return; }
                else btn.textContent = 'Up to date (v' + d.current + ')';
            } catch (e) { btn.textContent = 'Check failed'; }
            setTimeout(() => { btn.textContent = 'Check for updates'; }, 4000);
        }

        // ===== Lazy / lean content: only load heavy things while their card is visible =====
        function isCardVisible(cardId) {
            if (document.body.classList.contains('valt-sealed')) return false;
            const c = document.querySelector('#' + cardId + ' .card-content');
            return !!c && !c.classList.contains('hidden');
        }
        function syncLazyContent() {
            const f = document.getElementById('spotify-iframe');
            if (f) {
                if (isCardVisible('card-spotify')) {
                    if (f.dataset.src && f.getAttribute('src') !== f.dataset.src) f.src = f.dataset.src;
                } else if (f.getAttribute('src') !== 'about:blank') {
                    f.src = 'about:blank';
                }
            }
            if (isCardVisible('card-steam') && !steamLoaded) loadSteamGames(false);
        }

        // ===== Valt87 Vault Door: ON drops the cards out, OFF burns them back in and seals =====
        let vaultOpen = (function () { try { return localStorage.getItem('valt87_door') !== 'closed'; } catch (e) { return true; } })();
        let vaultBusy = false;
        const vWait = ms => new Promise(r => setTimeout(r, ms));
        const vCards = () => Array.from(document.querySelectorAll('#grid-container > .dash-card'));
        function vPlay(el, anim) { el.style.animation = 'none'; void el.offsetWidth; el.style.animation = anim; }

        function setVaultUI(open, statusText) {
            const sw = document.getElementById('valt-switch');
            if (sw) sw.setAttribute('aria-checked', open ? 'true' : 'false');
            document.getElementById('valt-status').innerText = statusText;
        }

        function applyVaultInstant(open) {
            document.body.classList.toggle('valt-sealed', !open);
            document.getElementById('valt-door').style.animation = 'none';
            document.getElementById('valt-door').style.transform = open ? 'translateX(118%) rotate(260deg)' : '';
            setVaultUI(open, open ? 'VAULT OPEN' : 'VAULT SEALED');
        }

        function spawnEmbers(card) {
            const r = card.getBoundingClientRect(), w = r.width, h = r.height, n = Math.min(18, 8 + Math.round(h / 60));
            for (let i = 0; i < n; i++) {
                const e = document.createElement('span');
                e.className = 'valt-ember';
                e.style.left = (r.left + Math.random() * w) + 'px';
                e.style.top = (r.top + h * 0.3 + Math.random() * h * 0.7) + 'px';
                e.style.setProperty('--x', ((Math.random() - 0.5) * 60) + 'px');
                e.style.setProperty('--y', (-(40 + Math.random() * 110)) + 'px');
                e.style.setProperty('--d', (0.7 + Math.random() * 0.8) + 's');
                document.body.appendChild(e);
                setTimeout(() => e.remove(), 1700);
            }
        }

        async function openVault() {
            const door = document.getElementById('valt-door'), wheel = document.getElementById('valt-wheel');
            const light = document.querySelector('.valt-hole-light'), stage = document.getElementById('valt-stage');
            document.body.classList.add('valt-moving');
            setVaultUI(true, 'UNSEALING');
            vPlay(wheel, 'valtWheelSpin 0.9s cubic-bezier(.5,0,.3,1) both');
            await vWait(900);
            vPlay(door, 'valtThunk 0.25s linear');
            await vWait(250);
            light.style.opacity = '1';
            setVaultUI(true, 'VAULT OPEN');
            vPlay(door, 'valtRollOut 1s cubic-bezier(.45,0,.3,1) both');
            await vWait(750);
            document.body.classList.remove('valt-sealed');
            const cards = vCards();
            cards.forEach((c, i) => { c.style.animationDelay = (i * 110) + 'ms'; c.classList.add('valt-dropping'); });
            syncLazyContent();
            stage.scrollIntoView({ block: 'start', behavior: 'smooth' });
            await vWait(750 + cards.length * 110);
            door.style.transform = 'translateX(118%) rotate(260deg)';
            cards.forEach(c => { c.classList.remove('valt-dropping'); c.style.animationDelay = ''; });
            light.style.opacity = '0';
            document.body.classList.remove('valt-moving');
        }

        async function sealVault() {
            const door = document.getElementById('valt-door'), wheel = document.getElementById('valt-wheel');
            const light = document.querySelector('.valt-hole-light'), stage = document.getElementById('valt-stage');
            document.body.classList.add('valt-moving');
            setVaultUI(false, 'PURGING');
            light.style.opacity = '1';
            const cards = vCards().reverse();
            cards.forEach((c, i) => {
                c.style.animationDelay = (i * 130) + 'ms';
                c.classList.add('valt-burning');
                setTimeout(() => spawnEmbers(c), i * 130 + 200);
            });
            await vWait(1150 + cards.length * 130);
            document.body.classList.add('valt-sealed');
            cards.forEach(c => { c.classList.remove('valt-burning'); c.style.animationDelay = ''; });
            syncLazyContent();
            stage.scrollIntoView({ block: 'center', behavior: 'smooth' });
            setVaultUI(false, 'SEALING');
            door.style.transform = '';
            vPlay(door, 'valtRollIn 1s cubic-bezier(.3,0,.3,1) both');
            await vWait(1000);
            light.style.opacity = '0';
            vPlay(door, 'valtThunk 0.3s linear');
            vPlay(wheel, 'valtWheelBack 0.9s cubic-bezier(.5,0,.3,1) both');
            await vWait(900);
            setVaultUI(false, 'VAULT SEALED');
            document.body.classList.remove('valt-moving');
        }

        async function toggleVaultDoor() {
            if (vaultBusy) return;
            vaultBusy = true;
            const sw = document.getElementById('valt-switch');
            sw.disabled = true;
            vaultOpen = !vaultOpen;
            try { localStorage.setItem('valt87_door', vaultOpen ? 'open' : 'closed'); } catch (e) {}
            try {
                if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { applyVaultInstant(vaultOpen); syncLazyContent(); }
                else if (vaultOpen) await openVault(); else await sealVault();
            } finally {
                sw.disabled = false;
                vaultBusy = false;
                if (vaultOpen && sensorsOn) updateTelemetryDashboard();
            }
        }

        window.addEventListener('DOMContentLoaded', () => {
            applyVaultInstant(vaultOpen);
            restoreLayoutState();
            restoreSubCardOrder();
            restoreSensorSubCardsState();
            initDragAndDrop();
            makeSortable(gridContainer, '.dash-card', '.drag-handle', saveLayoutState, false);
            makeSortable(document.getElementById('sensor-grid-container'), '.sub-card', '.sub-drag', saveSubCardOrder, true);
            syncLazyContent();
            applySensors(sensorsOn);
            applyCastStream(castStreamOn, false);
            changeUITheme((function () { try { return localStorage.getItem('remotedash_theme'); } catch (e) { return null; } })() || DEFAULT_THEME);
            
            const savedScale = localStorage.getItem('remotedash_ui_dpi_scale');
            if (savedScale) setDpiScale(savedScale);
            const savedFontScale = localStorage.getItem('remotedash_ui_font_scale');
            if (savedFontScale) setFontScale(savedFontScale);

        });
    </script>
</body>
</html>
"""

# ---- Music Streamer playlist: remembered in spotify_playlist.json next to the script ----
DEFAULT_SPOTIFY_URL = 'https://open.spotify.com/embed/playlist/5f2ymn1EYtOuPbSOesGMvW'
SPOTIFY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spotify_playlist.json")
_SPOTIFY_RE = re.compile(r'^https://open\.spotify\.com/(?:embed/)?(?:intl-[a-z]{2}/)?(playlist|album|track|artist|show|episode)/([A-Za-z0-9]{10,40})(?:[/?#].*)?$')
_spotify_lock = threading.Lock()

def normalize_spotify_url(url):
    """Any open.spotify.com link -> its embed address, or None if it is not a Spotify link."""
    m = _SPOTIFY_RE.match(str(url).strip())
    return f"https://open.spotify.com/embed/{m.group(1)}/{m.group(2)}" if m else None

def load_spotify_url():
    try:
        with open(SPOTIFY_FILE, encoding="utf-8") as f:
            url = normalize_spotify_url(json.load(f).get("url", ""))
        return url or DEFAULT_SPOTIFY_URL
    except (OSError, ValueError, AttributeError):
        return DEFAULT_SPOTIFY_URL

def save_spotify_url(url):
    tmp = SPOTIFY_FILE + ".tmp"
    with _spotify_lock:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"url": url}, f)
        os.replace(tmp, SPOTIFY_FILE)

@app.route('/spotify/save', methods=['POST'])
def spotify_save():
    url = normalize_spotify_url((request.get_json(silent=True) or {}).get('url', ''))
    if not url:
        return jsonify({"ok": False, "error": "Paste a Spotify link (open.spotify.com/...)"}), 400
    try:
        save_spotify_url(url)
    except OSError:
        return jsonify({"ok": False, "error": "Could not save. Is the hub folder writable?"}), 500
    return jsonify({"ok": True, "url": url})

@app.route('/spotify/reset', methods=['POST'])
def spotify_reset():
    try:
        with _spotify_lock:
            os.remove(SPOTIFY_FILE)
    except FileNotFoundError:
        pass
    except OSError:
        return jsonify({"ok": False, "error": "Could not reset"}), 500
    return jsonify({"ok": True, "url": DEFAULT_SPOTIFY_URL})

@app.route('/')
def index():
    # page has no template tags, so serve it as-is (skips compiling a 120 KB Jinja template on every load)
    saved = load_spotify_url()
    html = DASHBOARD_HTML if saved == DEFAULT_SPOTIFY_URL else DASHBOARD_HTML.replace(DEFAULT_SPOTIFY_URL, saved, 1)
    return Response(html, mimetype='text/html')

# =====================================================================
#  LEAN BACKEND HELPERS (memory / CPU savers, Steam launcher, storage)
# =====================================================================
psutil.cpu_percent(interval=None)      # prime the counter so the first reading is real
_http = requests.Session()          # one keep-alive connection for LibreHardwareMonitor instead of a new one per poll

# ---- RAM details never change: read them once in the background, not on every poll ----
_ram_wmi_cache = {"brand": None, "volt": None, "speed": None}

def _load_ram_wmi():
    if sys.platform != "win32":
        return
    try:
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "Get-CimInstance Win32_PhysicalMemory | Select-Object Manufacturer, PartNumber, ConfiguredVoltage, Speed | ConvertTo-Json -Compress"]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10, creationflags=0x08000000)
        if result.returncode == 0 and result.stdout.strip():
            wmi_data = json.loads(result.stdout.strip())
            stick = wmi_data[0] if isinstance(wmi_data, list) else wmi_data
            mfg = (stick.get("Manufacturer") or "").strip()
            part = (stick.get("PartNumber") or "").strip()
            if mfg or part:
                _ram_wmi_cache["brand"] = f"{mfg} {part}".strip()
            conf_volt = stick.get("ConfiguredVoltage")
            if conf_volt:
                v_val = float(conf_volt)
                if v_val > 10:
                    v_val = v_val / 1000.0
                _ram_wmi_cache["volt"] = f"{round(v_val, 2)} V"
            if stick.get("Speed"):
                _ram_wmi_cache["speed"] = f"{stick.get('Speed')} MHz"
    except Exception as e:
        print("WMI RAM Error:", e)

threading.Thread(target=_load_ram_wmi, daemon=True).start()

# ---- Storage devices: drive letter + temperature (temps come from LibreHardwareMonitor) ----
_disk_map = {"sig": None, "letters": {}, "sizes": {}, "busy": False, "retry_at": 0.0}     # "C" -> physical disk name / size in GB
_disk_map_lock = threading.Lock()

def _norm_name(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())

def _refresh_disk_map():
    """Windows: which physical disk owns which drive letter. Runs only when the set of drives changes."""
    letters = {}
    sizes = {}
    try:
        ps = ("$disks = @{}; Get-Disk | ForEach-Object { $disks[[int]$_.Number] = $_ }; "
              "Get-Partition | Where-Object { $_.DriveLetter } | ForEach-Object { "
              "$d = $disks[[int]$_.DiskNumber]; "
              "[pscustomobject]@{L=[string]$_.DriveLetter; N=$d.FriendlyName; S=[double]$d.Size} } | ConvertTo-Json -Compress")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, timeout=60, creationflags=0x08000000)
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout.strip())
            for item in (data if isinstance(data, list) else [data]):
                letters[str(item.get("L", "")).upper()] = item.get("N") or ""
                try:
                    sizes[str(item.get("L", "")).upper()] = float(item.get("S") or 0) / 1024**3
                except (TypeError, ValueError):
                    pass
    except Exception as e:
        print("Disk map error:", e)
    with _disk_map_lock:
        _disk_map["busy"] = False
        if letters:
            _disk_map["letters"] = letters
            _disk_map["sizes"] = sizes
        else:                                       # nothing came back: try again in 30 s instead of never
            _disk_map["sig"] = None
            _disk_map["retry_at"] = time.time() + 30

# ---- Live disk Read / Write activity (%), Windows performance counters, same numbers as Task Manager ----
_pdh = {"state": 0, "q": None, "r": None, "w": None}     # state: 0 not started, 1 ready, -1 unavailable

def _pdh_setup():
    import ctypes
    H, P, U = ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t
    d = ctypes.WinDLL("pdh")
    d.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, U, P]
    d.PdhAddEnglishCounterW.argtypes = [H, ctypes.c_wchar_p, U, P]
    d.PdhCollectQueryData.argtypes = [H]
    d.PdhGetFormattedCounterArrayW.argtypes = [H, ctypes.c_uint32, P, P, ctypes.c_void_p]
    q = ctypes.c_void_p()
    st = d.PdhOpenQueryW(None, 0, ctypes.byref(q))
    if st != 0:
        raise OSError("PdhOpenQuery 0x%X" % (st & 0xFFFFFFFF))
    r = ctypes.c_void_p()
    w = ctypes.c_void_p()
    st = d.PdhAddEnglishCounterW(q, "\\PhysicalDisk(*)\\% Disk Read Time", 0, ctypes.byref(r))
    st2 = d.PdhAddEnglishCounterW(q, "\\PhysicalDisk(*)\\% Disk Write Time", 0, ctypes.byref(w))
    if st != 0 or st2 != 0:
        raise OSError("PdhAddCounter 0x%X 0x%X" % (st & 0xFFFFFFFF, st2 & 0xFFFFFFFF))
    d.PdhCollectQueryData(q)
    _pdh.update(state=1, d=d, q=q, r=r, w=w)

def _pdh_values(counter):
    """{instance name: percent} for one counter."""
    import ctypes

    class _Val(ctypes.Structure):
        _fields_ = [("CStatus", ctypes.c_uint32), ("v", ctypes.c_double)]

    class _Item(ctypes.Structure):
        _fields_ = [("name", ctypes.c_wchar_p), ("val", _Val)]

    d = _pdh["d"]
    size = ctypes.c_uint32(0)
    count = ctypes.c_uint32(0)
    d.PdhGetFormattedCounterArrayW(counter, 0x200, ctypes.byref(size), ctypes.byref(count), None)   # 0x200 = double
    if not size.value:
        return {}
    buf = ctypes.create_string_buffer(size.value)
    if d.PdhGetFormattedCounterArrayW(counter, 0x200, ctypes.byref(size), ctypes.byref(count), buf) != 0:
        return {}
    items = ctypes.cast(buf, ctypes.POINTER(_Item))
    return {items[i].name: items[i].val.v for i in range(count.value)}

def disk_activity_by_letter():
    """Windows: {"C": (read %, write %)}. Empty if the counters are not available; the card then just hides the line."""
    if sys.platform != "win32" or _pdh["state"] == -1:
        return {}
    try:
        if _pdh["state"] == 0:
            _pdh_setup()
        _pdh["d"].PdhCollectQueryData(_pdh["q"])
        return _parse_activity(_pdh_values(_pdh["r"]), _pdh_values(_pdh["w"]))
    except Exception as e:
        print("Disk activity unavailable:", e, flush=True)
        _pdh["state"] = -1
        return {}

def _parse_activity(reads, writes):
    """Counter instances look like '0 C:' or '1 D: E:' (disk number, then its drive letters)."""
    out = {}
    for inst, rv in reads.items():
        wv = writes.get(inst, 0.0)
        for tok in inst.split()[1:]:
            if tok.endswith(":"):
                out[tok[:-1].upper()] = (min(100, max(0, int(round(rv)))), min(100, max(0, int(round(wv)))))
    return out

# ---- Drive names: rename a drive card (saved next to this script in drive_names.json, same for every browser) ----
DRIVE_NAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "drive_names.json")
_drive_names_lock = threading.Lock()
_drive_names = None

def load_drive_names():
    global _drive_names
    with _drive_names_lock:
        if _drive_names is None:
            try:
                with open(DRIVE_NAMES_FILE, encoding="utf-8") as f:
                    data = json.load(f)
                _drive_names = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
            except Exception:
                _drive_names = {}
        return dict(_drive_names)

def save_drive_name(key, name):
    """Empty name = back to the default 'Drive X:' label."""
    load_drive_names()
    with _drive_names_lock:
        if name:
            _drive_names[key] = name
        else:
            _drive_names.pop(key, None)
        tmp = DRIVE_NAMES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_drive_names, f, indent=2, ensure_ascii=False)
        os.replace(tmp, DRIVE_NAMES_FILE)

@app.route('/drives/rename', methods=['POST'])
def drives_rename():
    data = request.get_json(silent=True) or {}
    key = str(data.get('letter', '')).strip()[:64]
    name = re.sub(r"[\x00-\x1f<>]", "", str(data.get('name', ''))).strip()[:24]
    if not key:
        return jsonify({"ok": False}), 400
    try:
        save_drive_name(key, name)
    except OSError as e:
        print("Drive name save error:", e, flush=True)
        return jsonify({"ok": False}), 500
    return jsonify({"ok": True, "name": name})

def extract_lhm_storage(root):
    """Walk the LibreHardwareMonitor tree and return [(device_name, temp_float_or_None, size_gb_or_None)]."""
    found = []

    def leaves(n):
        for c in n.get("Children") or []:
            if c.get("Children"):
                yield from leaves(c)
            else:
                yield c

    def temp_of(n):
        best = None
        for l in leaves(n):
            txt = (l.get("Text") or "").strip().lower()
            if "temperature" in txt or (l.get("SensorType") or "").lower() == "temperature":
                m = re.search(r"-?\d+(?:[.,]\d+)?", l.get("Value") or "")
                if m:
                    v = float(m.group(0).replace(",", "."))
                    if txt == "temperature":
                        return v
                    if best is None:
                        best = v
        return best

    def total_of(n):
        """Size of the disk in GB from the 'Total Space' sensor (used to match USB drives whose Windows name differs)."""
        for l in leaves(n):
            if (l.get("Text") or "").strip().lower() == "total space":
                m = re.search(r"(\d+(?:[.,]\d+)?)\s*([KMGT]?B)", l.get("Value") or "", re.I)
                if m:
                    mult = {"KB": 1 / 1024**2, "MB": 1 / 1024, "GB": 1, "TB": 1024}.get(m.group(2).upper(), 1)
                    return float(m.group(1).replace(",", ".")) * mult
        return None

    def walk(node):
        children = node.get("Children") or []
        img = (node.get("ImageURL") or "").lower()
        hid = (node.get("HardwareId") or "").lower()
        if children and (any(k in img for k in ("hdd", "ssd", "nvme")) or hid.startswith(("/hdd", "/ssd", "/nvme", "/storage"))):
            found.append(((node.get("Text") or "").strip(), temp_of(node), total_of(node)))
            return True
        hit = False
        for c in children:
            if walk(c):
                hit = True
        if hit:
            return True
        # fallback marker: storage hardware owns a "Used Space" load sensor
        if any(c.get("Children") for c in children) and \
           any((l.get("Text") or "").strip().lower() == "used space" for l in leaves(node)):
            found.append(((node.get("Text") or "").strip(), temp_of(node), total_of(node)))
            return True
        return False

    try:
        walk(root)
    except Exception as e:
        print("Storage parse error:", e)
    return found

def build_storage_list(lhm_storage):
    """Every connected drive: letter, space used (%) and temperature. New / removed drives show up on the next poll."""
    try:
        parts = psutil.disk_partitions(all=False)
    except Exception:
        parts = []
    drives = {}                                   # label -> mount point
    for p in parts:
        if sys.platform == "win32":
            if "cdrom" in (p.opts or "").lower() or not p.fstype:
                continue
            drives[p.device.rstrip("\\")] = p.mountpoint      # "C:"
        else:
            if "loop" in p.device:
                continue
            drives[p.mountpoint] = p.mountpoint
    sig = tuple(sorted(drives))
    with _disk_map_lock:
        changed = sig != _disk_map["sig"] and not _disk_map["busy"] and time.time() >= _disk_map["retry_at"]
        if changed:
            _disk_map["sig"] = sig
            _disk_map["busy"] = True
    if changed and sys.platform == "win32":
        threading.Thread(target=_refresh_disk_map, daemon=True).start()
    elif changed:
        with _disk_map_lock:
            _disk_map["busy"] = False
    with _disk_map_lock:
        letter_to_disk = dict(_disk_map["letters"])
        letter_to_size = dict(_disk_map["sizes"])
    # LibreHardwareMonitor drives that no Windows disk name matches (USB enclosures report the bridge name, e.g. "SABRENT")
    win_names = [_norm_name(n) for n in letter_to_disk.values() if n]
    unclaimed = [(n, t, g) for n, t, g in lhm_storage
                 if not any(_norm_name(n) and (_norm_name(n) == w or _norm_name(n) in w or w in _norm_name(n)) for w in win_names)]

    activity = disk_activity_by_letter()
    custom = load_drive_names()
    result = []
    for lt in sorted(drives):
        disk = letter_to_disk.get(lt.rstrip(":").upper(), "")
        temp = None
        if disk:
            nd = _norm_name(disk)
            for name, t, _g in lhm_storage:
                nn = _norm_name(name)
                if nn and (nn == nd or nn in nd or nd in nn):
                    temp = t
                    break
            if temp is None:                       # name did not match: use the disk size instead (within 2%)
                sz = letter_to_size.get(lt.rstrip(":").upper())
                if sz:
                    for name, t, g in unclaimed:
                        if g and abs(g - sz) <= 0.02 * sz:
                            temp = t
                            break
        if temp is None and len(lhm_storage) == 1 and len(set(letter_to_disk.values())) <= 1:
            temp = lhm_storage[0][1]
        used_pct = used_gb = total_gb = None
        try:
            du = psutil.disk_usage(drives[lt])
            if not du.total:
                raise OSError("no capacity")
            used_pct = int(round(du.percent))
            used_gb = round(du.used / 1024**3, 1)
            total_gb = round(du.total / 1024**3, 1)
        except Exception:
            pass                                   # drive not ready (empty card reader, sleeping network share)
        rw = activity.get(lt.rstrip(":").upper())
        result.append({"letter": lt, "label": custom.get(lt, ""), "temp": (str(int(round(temp))) if temp is not None else None), "name": disk,
                       "used_pct": used_pct, "used_gb": used_gb, "total_gb": total_gb,
                       "read_pct": rw[0] if rw else None, "write_pct": rw[1] if rw else None})
    return result

# ---- Steam: a Lua script reads the library files, Python only provides folder listing + launching ----
STEAM_LUA = r'''-- steam_games.lua : read every installed Steam game (all library folders)
-- Called from Remote Dash Hub:  scan_steam(steam_path, list_dir)
--   steam_path : Steam install folder
--   list_dir   : host function, list_dir(path) -> file names joined by newlines
-- Returns one line per game:  appid <TAB> name
local function read_file(path)
  local f = io.open(path, "rb")
  if not f then return nil end
  local s = f:read("*a")
  f:close()
  return s
end

local function is_tool(appid, name)
  if appid == "228980" then return true end                 -- Steamworks Common Redistributables
  local n = name:lower()
  return n:find("^proton") or n:find("^steam linux runtime") or n:find("^steamworks")
end

function scan_steam(steam_path, list_dir)
  local libs, seen, games = {}, {}, {}

  local function add_lib(p)
    p = p:gsub("\\\\", "\\")
    local key = p:lower()
    if not seen[key] then
      seen[key] = true
      libs[#libs + 1] = p
    end
  end

  add_lib(steam_path)
  local vdf = read_file(steam_path .. "/steamapps/libraryfolders.vdf")
  if vdf then
    for p in vdf:gmatch('"path"%s+"([^"]+)"') do add_lib(p) end
  end

  for _, lib in ipairs(libs) do
    local dir = lib .. "/steamapps"
    for file in list_dir(dir):gmatch("[^\n]+") do
      if file:match("^appmanifest_%d+%.acf$") then
        local acf = read_file(dir .. "/" .. file)
        if acf then
          local appid = acf:match('"appid"%s+"(%d+)"')
          local name  = acf:match('"name"%s+"([^"]*)"')
          local flags = tonumber(acf:match('"StateFlags"%s+"(%d+)"') or "4")
          -- StateFlags bit 4 = fully installed
          if appid and name and math.floor(flags / 4) % 2 == 1 and not is_tool(appid, name) then
            games[#games + 1] = { appid = appid, name = (name:gsub('\\"', '"')) }
          end
        end
      end
    end
  end

  table.sort(games, function(a, b) return a.name:lower() < b.name:lower() end)
  local out = {}
  for _, g in ipairs(games) do out[#out + 1] = g.appid .. "\t" .. g.name end
  return table.concat(out, "\n")
end
'''

_steam_cache = {"t": 0.0, "games": [], "engine": "", "error": None}
_steam_lock = threading.Lock()

def find_steam_path():
    cands = []
    if sys.platform == "win32":
        try:
            import winreg as _wr
            for hive, key, val in ((_wr.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                                   (_wr.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
                try:
                    with _wr.OpenKey(hive, key) as k:
                        cands.append(_wr.QueryValueEx(k, val)[0])
                except OSError:
                    pass
        except ImportError:
            pass
        cands += [r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"]
    else:
        home = os.path.expanduser("~")
        cands += [home + "/.steam/steam", home + "/.local/share/Steam",
                  home + "/.var/app/com.valvesoftware.Steam/.local/share/Steam",
                  home + "/Library/Application Support/Steam"]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "steamapps")):
            return os.path.normpath(c)
    return None

def _list_dir(path):                 # handed to Lua
    try:
        return "\n".join(os.listdir(path))
    except OSError:
        return ""

def _load_steam_lua_source():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "steam_games.lua")
    if os.path.isfile(p):            # optional: an editable steam_games.lua next to this script wins
        with open(p, encoding="utf-8") as f:
            return f.read()
    return STEAM_LUA

def scan_steam_lua(steam_path):
    from lupa import LuaRuntime      # imported only when needed, keeps idle memory low
    try:
        lua = LuaRuntime(register_eval=False, register_builtins=False)
    except TypeError:
        lua = LuaRuntime(register_eval=False)
    lua.execute(_load_steam_lua_source())
    out = lua.globals().scan_steam(steam_path, _list_dir)
    games = []
    for line in str(out or "").split("\n"):
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[0].isdigit():
            games.append({"appid": parts[0], "name": parts[1]})
    del lua
    return games

def scan_steam_python(steam_path):   # fallback when lupa is not installed
    libs, seen, games = [], set(), []
    def add(p):
        p = p.replace("\\\\", "\\")
        if p.lower() not in seen:
            seen.add(p.lower())
            libs.append(p)
    add(steam_path)
    try:
        with open(os.path.join(steam_path, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="ignore") as f:
            for p in re.findall(r'"path"\s+"([^"]+)"', f.read()):
                add(p)
    except OSError:
        pass
    for lib in libs:
        d = os.path.join(lib, "steamapps")
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for fn in names:
            if not re.fullmatch(r"appmanifest_\d+\.acf", fn):
                continue
            try:
                with open(os.path.join(d, fn), encoding="utf-8", errors="ignore") as f:
                    acf = f.read()
            except OSError:
                continue
            a = re.search(r'"appid"\s+"(\d+)"', acf)
            n = re.search(r'"name"\s+"([^"]*)"', acf)
            s = re.search(r'"StateFlags"\s+"(\d+)"', acf)
            if not (a and n):
                continue
            if (int(s.group(1)) if s else 4) // 4 % 2 != 1:
                continue
            low = n.group(1).lower()
            if a.group(1) == "228980" or low.startswith(("proton", "steam linux runtime", "steamworks")):
                continue
            games.append({"appid": a.group(1), "name": n.group(1).replace('\\"', '"')})
    games.sort(key=lambda g: g["name"].lower())
    return games

def get_steam_games(force=False):
    with _steam_lock:
        if not force and _steam_cache["engine"] and time.time() - _steam_cache["t"] < 60:
            return dict(_steam_cache)
        steam_path = find_steam_path()
        if not steam_path:
            _steam_cache.update(t=time.time(), games=[], engine="none", error="Steam folder not found")
            return dict(_steam_cache)
        games, engine = [], ""
        try:
            games = scan_steam_lua(steam_path)
            engine = "Lua"
        except ImportError:
            engine = "Python (pip install lupa to use Lua)"
        except Exception as e:
            print("[Steam] Lua scan failed:", e)
            engine = "Python (Lua failed)"
        if not games:
            games = scan_steam_python(steam_path)
            if not engine:
                engine = "Python"
        _steam_cache.update(t=time.time(), games=games, engine=engine,
                            error=None if games else "No installed Steam games found")
        return dict(_steam_cache)

@app.route("/steam/games")
def steam_games():
    info = get_steam_games(force=request.args.get("refresh") == "1")
    return jsonify({"games": info["games"], "engine": info["engine"], "error": info["error"]})

@app.route("/steam/launch", methods=["POST"])
def steam_launch():
    data = request.get_json(silent=True) or {}
    appid = str(data.get("appid", "")).strip()
    if not re.fullmatch(r"[0-9]{1,10}", appid):
        return jsonify({"ok": False, "error": "Invalid AppID"}), 400
    known = {g["appid"]: g["name"] for g in get_steam_games()["games"]}
    if appid not in known:
        known = {g["appid"]: g["name"] for g in get_steam_games(force=True)["games"]}
    if appid not in known:
        return jsonify({"ok": False, "error": "Game not found in your Steam libraries"}), 404
    url = f"steam://rungameid/{appid}"
    try:
        if sys.platform == "win32":
            os.startfile(url)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", url])
        else:
            subprocess.Popen(["xdg-open", url])
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "name": known[appid]})

# ---- Update check: runs only when the user clicks the button. Reads one GitHub page, installs nothing. ----
@app.route("/update/check")
def update_check():
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", UPDATE_REPO):
        return jsonify({"ok": False, "current": APP_VERSION,
                        "error": "Set UPDATE_REPO (user/repo) to enable update checks"})
    try:
        r = requests.get(f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
                         headers={"Accept": "application/vnd.github+json"}, timeout=6)
        if r.status_code == 404:
            return jsonify({"ok": False, "current": APP_VERSION, "error": "No releases published yet"})
        r.raise_for_status()
        j = r.json()
        latest = str(j.get("tag_name", "")).lstrip("vV")
        def nums(v): return [int(x) for x in re.findall(r"\d+", v)][:3]
        newer = nums(latest) > nums(APP_VERSION)
        return jsonify({"ok": True, "current": APP_VERSION, "latest": latest, "newer": newer,
                        "url": j.get("html_url", f"https://github.com/{UPDATE_REPO}/releases")})
    except Exception:
        return jsonify({"ok": False, "current": APP_VERSION, "error": "Could not reach GitHub"})

# ---- /metrics: one computation shared by every open tab / phone (1.5 s cache) ----
_metrics_cache = {"t": 0.0, "body": None}
_metrics_lock = threading.Lock()

@app.route("/metrics")
def metrics():
    with _metrics_lock:
        if _metrics_cache["body"] is None or time.monotonic() - _metrics_cache["t"] > 1.5:
            _metrics_cache["body"] = _metrics_compute().get_data()
            _metrics_cache["t"] = time.monotonic()
        return Response(_metrics_cache["body"], mimetype="application/json")

def _metrics_compute():

    cpu_percent = psutil.cpu_percent(interval=None)
    cpu_name = "Intel / AMD System"

    cpu_freq_ghz = 0.0
    cpu_temp = None
    cpu_voltage = None
    cpu_power = None
    clocks_found = []

    ram_brand = None
    ram_speed = None
    ram_temp1 = None
    ram_temp2 = None
    ram_volt = None
    ram_temp_count = 0

    ram_brand = _ram_wmi_cache["brand"]
    ram_volt = _ram_wmi_cache["volt"]
    if _ram_wmi_cache["speed"] and not ram_speed:
        ram_speed = _ram_wmi_cache["speed"]

    lhm_gpu_name = None
    lhm_gpu_clock = None
    lhm_gpu_temp = None
    lhm_gpu_hot_spot = None
    lhm_gpu_mem_junction = None
    lhm_gpu_power = None
    lhm_gpu_mem_clock = None
    lhm_gpu_vram_used = None
    lhm_gpu_vram_total = None
    lhm_gpu_vram_percent = None
    gpu_fan1 = None
    gpu_fan2 = None
    gpu_fan3 = None
    gpu_fan_count = 0

    fan1 = None
    fan2 = None
    fan3 = None
    fan4 = None
    fan5 = None
    fan6 = None
    fan7 = None
    fan_counter = 0
    lhm_storage = []

    try:
        lhm_res = _http.get(LHM_URL, timeout=1.0).json()

        def parse_universal_legacy_tree(node, parent_category=""):
            nonlocal cpu_freq_ghz, cpu_temp, cpu_voltage, cpu_power
            nonlocal ram_brand, ram_speed, ram_temp1, ram_temp2, ram_volt, ram_temp_count
            nonlocal lhm_gpu_name, lhm_gpu_clock, lhm_gpu_temp, lhm_gpu_hot_spot, lhm_gpu_mem_junction, lhm_gpu_power
            nonlocal lhm_gpu_mem_clock
            nonlocal lhm_gpu_vram_used, lhm_gpu_vram_total, lhm_gpu_vram_percent
            nonlocal gpu_fan1, gpu_fan2, gpu_fan3, gpu_fan_count
            nonlocal fan1, fan2, fan3, fan4, fan5, fan6, fan7, fan_counter

            text = node.get("Text", "").strip()
            sensor_type = node.get("SensorType", "").strip()
            val_str = node.get("Value", "").strip()
            lower_text = text.lower()
            lower_type = sensor_type.lower()
            category = parent_category

            if "ram" in lower_text or "memory" in lower_text:
                if node.get("Children"):
                    category = "ram"

            if any(g in lower_text for g in ["gpu", "graphics", "radeon", "nvidia", "geforce", "arc"]):
                if any(brand in lower_text for brand in ["radeon", "rtx", "gtx", "rx", "arc", "nvidia"]) and len(text) > 3:
                    lhm_gpu_name = text
                category = "gpu"

            if val_str:
                try:
                    is_ram_node = (category == "ram") or any(k in lower_text for k in ["ram", "dimm", "memory"])
                    is_gpu_node = (category == "gpu") or any(g in lower_text for g in ["gpu", "graphics", "radeon", "vram"])

                    if is_ram_node and not is_gpu_node:
                        if "clock" in lower_type or "speed" in lower_text or "mhz" in val_str.lower():
                            if "vram" not in lower_text:
                                clean_s = val_str.replace(" MHz", "").replace("MHz", "").replace(",", "").strip()
                                try:
                                    val_f = float(clean_s)
                                    if 800 <= val_f < 9000:
                                        ram_speed = f"{int(val_f)} MHz"
                                except:
                                    pass

                        if lower_type == "temperature" or "°c" in val_str.lower():
                            if "gpu" not in lower_text:
                                ram_temp_val = val_str.replace("°C", "").strip()
                                ram_temp_count += 1
                                if ram_temp_count == 1:
                                    ram_temp1 = ram_temp_val
                                elif ram_temp_count == 2:
                                    ram_temp2 = ram_temp_val

                        if lower_type == "voltage" or "v" in val_str.lower():
                            if not ram_volt and any(v_key in lower_text for v_key in ["vdd", "vdimm", "voltage", "ram", "memory"]):
                                ram_volt = val_str

                    if is_gpu_node:
                        clean_val_str = val_str.split()[0].replace(",", ".").replace("°C", "").replace("MHz", "").replace("W", "").replace("%", "").replace("GB", "").strip()
                        val_f = float(clean_val_str) if clean_val_str else 0.0

                        if "clock" in lower_type or "mhz" in val_str.lower() or "core" in lower_text:
                            if "memory" in lower_text or "video" in lower_text:
                                if 200 < val_f < 15000:
                                    lhm_gpu_mem_clock = int(val_f)
                            elif "core" in lower_text or "shader" in lower_text:
                                if 200 < val_f < 4000:
                                    lhm_gpu_clock = int(val_f)

                        if lower_type == "temperature" or "°c" in val_str.lower():
                            clean_temp = val_str.replace("°C", "").strip()
                            if "hot spot" in lower_text:
                                lhm_gpu_hot_spot = clean_temp
                            elif "memory junction" in lower_text or "junction" in lower_text:
                                lhm_gpu_mem_junction = clean_temp
                            elif "core" in lower_text or "gpu temperature" in lower_text or lhm_gpu_temp is None:
                                lhm_gpu_temp = clean_temp

                        if lower_type == "power" or "w" in val_str.lower():
                            if 1.0 < val_f < 700.0:
                                lhm_gpu_power = round(val_f, 1)

                        if "fan" in lower_type or "rpm" in val_str.lower():
                            gpu_fan_count += 1
                            if gpu_fan_count == 1:
                                gpu_fan1 = val_str
                            elif gpu_fan_count == 2:
                                gpu_fan2 = val_str
                            elif gpu_fan_count == 3:
                                gpu_fan3 = val_str

                        if "load" in lower_type or "%" in val_str.lower():
                            if "memory" in lower_text or "vram" in lower_text:
                                lhm_gpu_vram_percent = round(val_f, 1)

                        if "data" in lower_type or "gb" in val_str.lower():
                            if "used" in lower_text:
                                lhm_gpu_vram_used = round(val_f, 2)

                    if lower_type == "fan" or "rpm" in val_str.lower():
                        if not any(g in lower_text for g in ["gpu", "graphics"]):
                            fan_counter += 1
                            if fan_counter == 1:
                                fan1 = val_str
                            elif fan_counter == 2:
                                fan2 = val_str
                            elif fan_counter == 3:
                                fan3 = val_str
                            elif fan_counter == 4:
                                fan4 = val_str
                            elif fan_counter == 5:
                                fan5 = val_str
                            elif fan_counter == 6:
                                fan6 = val_str
                            elif fan_counter >= 7:
                                fan7 = val_str

                    clean_val = val_str.split()[0].replace(",", ".").replace("V", "").replace("W", "").replace("MHz", "").replace("GHz", "").replace("°C", "")
                    val = float(clean_val)

                    if "mhz" in val_str.lower() or "ghz" in val_str.lower() or "clock" in lower_type:
                        if 800 < val < 7000:
                            clocks_found.append(val)

                    if lower_type == "temperature" or "°c" in val_str.lower():
                        if not is_gpu_node and not is_ram_node:
                            if any(c_key in lower_text for c_key in ["cpu", "core", "package", "tctl", "tdie"]):
                                if 10 < val < 115 and not cpu_temp:
                                    cpu_temp = val_str.replace("°C", "").strip()

                    if "v" in val_str.lower() or "voltage" in lower_type:
                        if "core" in lower_text or "cpu" in lower_text:
                            if 0.5 < val < 2.0:
                                cpu_voltage = round(val, 3)

                    if "w" in val_str.lower() or "power" in lower_type:
                        if "package" in lower_text or "cpu" in lower_text:
                            if 1.0 < val < 350.0:
                                cpu_power = round(val, 1)
                except Exception:
                    pass

            for child in node.get("Children", []):
                parse_universal_legacy_tree(child, category)

        parse_universal_legacy_tree(lhm_res)
        lhm_storage = extract_lhm_storage(lhm_res)

        if clocks_found:
            max_mhz = max(clocks_found)
            cpu_freq_ghz = round(max_mhz / 1000.0, 2)

    except Exception as e:
        print("LHM Parse Error:", e)

    ram = psutil.virtual_memory()
    ram_total = round(ram.total / (1024**3), 2)

    gpu_data = {"available": False}
    gpu_name = lhm_gpu_name if lhm_gpu_name else "Graphics Card"

    if HAS_NVIDIA:
        try:
            handle = nvmlDeviceGetHandleByIndex(0)
            raw_gpu_name = nvmlDeviceGetName(handle)
            gpu_name = raw_gpu_name.decode("utf-8") if isinstance(raw_gpu_name, bytes) else str(raw_gpu_name)

            temp = nvmlDeviceGetTemperature(handle, NVML_TEMPERATURE_GPU)
            clock = nvmlDeviceGetClockInfo(handle, NVML_CLOCK_GRAPHICS)
            mem_clock = nvmlDeviceGetClockInfo(handle, NVML_CLOCK_MEM)
            power = nvmlDeviceGetPowerUsage(handle) / 1000.0

            vram = nvmlDeviceGetMemoryInfo(handle)
            vram_total = round(vram.total / (1024**3), 2)
            vram_used = round(vram.used / (1024**3), 2)
            vram_percent = round((vram.used / vram.total) * 100, 1)

            gpu_data = {
                "available": True,
                "name": gpu_name,
                "temp": temp,
                "hot_spot": lhm_gpu_hot_spot,
                "mem_junction": lhm_gpu_mem_junction,
                "clock": clock,
                "mem_clock": mem_clock,
                "power": round(power, 1),
                "vram_used": vram_used,
                "vram_total": vram_total,
                "vram_percent": vram_percent,
                "fan1": gpu_fan1,
                "fan2": gpu_fan2,
                "fan3": gpu_fan3,
            }
        except Exception as e:
            print("NVML Error, falling back to LHM:", e)

    if not gpu_data["available"] and (lhm_gpu_clock or lhm_gpu_temp):
        gpu_data = {
            "available": True,
            "name": gpu_name,
            "temp": lhm_gpu_temp,
            "hot_spot": lhm_gpu_hot_spot,
            "mem_junction": lhm_gpu_mem_junction,
            "clock": lhm_gpu_clock,
            "mem_clock": lhm_gpu_mem_clock,
            "power": lhm_gpu_power,
            "vram_used": lhm_gpu_vram_used or 0.0,
            "vram_percent": lhm_gpu_vram_percent or 0.0,
            "fan1": gpu_fan1,
            "fan2": gpu_fan2,
            "fan3": gpu_fan3,
        }

    cooling_data = {
        "fan1": fan1,
        "fan2": fan2,
        "fan3": fan3,
        "fan4": fan4,
        "fan5": fan5,
        "fan6": fan6,
        "fan7": fan7,
    }

    return jsonify({
        "specs": {"cpu_name": cpu_name, "gpu_name": gpu_name},
        "cpu": {
            "percent": cpu_percent,
            "freq": cpu_freq_ghz if cpu_freq_ghz > 0 else None,
            "temp": cpu_temp,
            "voltage": cpu_voltage,
            "power": cpu_power,
        },
        "ram": {
            "total": ram_total,
            "brand": ram_brand,
            "speed": ram_speed,
            "temp1": ram_temp1,
            "temp2": ram_temp2,
            "voltage": ram_volt,
        },
        "gpu": gpu_data,
        "cooling": cooling_data,
        "storage": build_storage_list(lhm_storage),
    })

# ---- Header (zone) names: saved next to this script in zone_names.json so every browser sees the same names ----
ZONE_NAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "zone_names.json")
_zone_names_lock = threading.Lock()

def load_zone_names():
    """{"Device name": {"Zone name": "My label"}} - tiny file, re-read on connect so hand edits are picked up."""
    try:
        with open(ZONE_NAMES_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    clean = {}
    if isinstance(raw, dict):
        for dev, zones in raw.items():
            if isinstance(zones, dict):
                names = {str(z): str(n)[:24] for z, n in zones.items() if isinstance(n, str) and n.strip()}
                if names:
                    clean[str(dev)] = names
    return clean

def save_zone_names(names):
    tmp = ZONE_NAMES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(names, f, indent=2, ensure_ascii=False)
    os.replace(tmp, ZONE_NAMES_FILE)

# ---- Fan names (Cooling card): saved next to this script in fan_names.json ----
FAN_NAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fan_names.json")
FAN_SLOTS = tuple(f"fan{i}" for i in range(1, 8))
_fan_names_lock = threading.Lock()

def load_fan_names():
    # {"fan1": "CPU Fan", ...} - re-read each time so hand edits are picked up
    try:
        with open(FAN_NAMES_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: str(v).strip()[:24] for k, v in raw.items() if k in FAN_SLOTS and isinstance(v, str) and v.strip()}

def save_fan_names(names):
    tmp = FAN_NAMES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(names, f, indent=2, ensure_ascii=False)
    os.replace(tmp, FAN_NAMES_FILE)

def build_devices_payload(client):
    """Devices + zones as the page needs them. 'key' values are the names used in zone_names.json."""
    devices, seen = [], {}
    for d_idx, dev in enumerate(getattr(client, 'devices', []) or []):
        name = getattr(dev, 'name', f"Device #{d_idx}")
        seen[name] = seen.get(name, 0) + 1
        dev_key = name if seen[name] == 1 else f"{name} #{seen[name]}"
        zone_seen, zones = {}, []
        for z_idx, z in enumerate(getattr(dev, 'zones', []) or []):
            z_name = getattr(z, 'name', f"Zone #{z_idx}")
            zone_seen[z_name] = zone_seen.get(z_name, 0) + 1
            z_key = z_name if zone_seen[z_name] == 1 else f"{z_name} #{zone_seen[z_name]}"
            zones.append({"id": z_idx, "name": z_name, "key": z_key})
        d_type = getattr(dev, 'type', None)
        devices.append({"id": d_idx, "name": name, "key": dev_key,
                        "type": getattr(d_type, 'name', str(d_type or '')), "zones": zones})
    return devices

def _hardware_payload():
    client = get_rgb_client()
    devices_data, profiles = [], []
    if client and is_connected:
        profiles = fetch_profiles_list(client)
        try:
            devices_data = build_devices_payload(client)
        except Exception:
            pass
    return {'is_connected': is_connected, 'devices': devices_data,
            'profiles': profiles, 'zone_names': load_zone_names(), 'fan_names': load_fan_names()}

@socketio.on('connect')
def handle_connect():
    emit('hardware_data_update', _hardware_payload())

@socketio.on('rescan_hardware')
def handle_rescan_hardware():
    """Drop the cached OpenRGB connection and read the device list again (new / removed hardware)."""
    global orgb_client, is_connected
    with lock:
        old, orgb_client, is_connected = orgb_client, None, False
    try:
        if old is not None:
            with _rgb_write_lock:
                old.disconnect()
    except Exception:
        pass
    _direct_mode_done.clear()
    socketio.emit('hardware_data_update', _hardware_payload())

@socketio.on('request_hardware_data')
def handle_request_hw():
    handle_connect()

@socketio.on('save_zone_name')
def handle_save_zone_name(data):
    if not isinstance(data, dict):
        return
    dev_key = str(data.get('device', ''))[:200]
    zone_key = str(data.get('zone', ''))[:200]
    name = re.sub(r'[\x00-\x1f\x7f]', '', str(data.get('name', ''))).strip()[:24]
    client = get_rgb_client()
    if not client or not is_connected:
        return
    valid = {(d['key'], z['key']) for d in build_devices_payload(client) for z in d['zones']}
    if (dev_key, zone_key) not in valid:          # only names for hardware OpenRGB really reports
        return
    with _zone_names_lock:
        names = load_zone_names()
        if name:
            names.setdefault(dev_key, {})[zone_key] = name
        else:
            names.get(dev_key, {}).pop(zone_key, None)
            if dev_key in names and not names[dev_key]:
                del names[dev_key]
        try:
            save_zone_names(names)
        except OSError as e:
            print("[Zone names] could not save:", e)
    socketio.emit('zone_names_update', names)

@socketio.on('save_fan_name')
def handle_save_fan_name(data):
    if not isinstance(data, dict):
        return
    slot = str(data.get('slot', ''))
    if slot not in FAN_SLOTS:
        return
    name = re.sub(r'[\x00-\x1f\x7f]', '', str(data.get('name', ''))).strip()[:24]
    with _fan_names_lock:
        names = load_fan_names()
        if name:
            names[slot] = name
        else:
            names.pop(slot, None)
        try:
            save_fan_names(names)
        except OSError as e:
            print("[Fan names] could not save:", e)
    socketio.emit('fan_names_update', names)

@socketio.on('update_color_state')
def handle_color_update(data):
    if data:
        r, g, b = hex_to_rgb(data.get('color', '#FFAA00'))
        factor = int(data.get('brightness', 100)) / 100.0
        factor = max(0.0, min(1.0, factor))
        queue_color_update(str(data.get('deviceId', 'all')), str(data.get('zoneId', 'all')), int(r * factor), int(g * factor), int(b * factor))

@socketio.on('load_openrgb_profile')
def handle_profile_load(data):
    client = get_rgb_client()
    if client and is_connected and data.get('name'):
        try:
            with _rgb_write_lock:
                client.load_profile(data.get('name'))
        except Exception: pass

_zip_cache = {}

def lookup_us_zip(zip_code):
    """US ZIP -> (city, state, lat, lon) using zippopotam.us; None when it is not a US ZIP or the lookup fails."""
    m = re.match(r'^\d{5}', zip_code)
    if not m:
        return None
    z = m.group(0)
    if z in _zip_cache:
        return _zip_cache[z]
    try:
        r = requests.get(f"https://api.zippopotam.us/us/{z}", timeout=3)
        if r.status_code == 200:
            pl = r.json()['places'][0]
            _zip_cache[z] = (pl['place name'], pl['state abbreviation'], pl['latitude'], pl['longitude'])
            return _zip_cache[z]
    except Exception:
        pass
    return None

@socketio.on('fetch_weather')
def handle_weather(data):
    zip_code = data.get('zip', '10001') if data else '10001'
    zip_code = re.sub(r'[^A-Za-z0-9 ,.\-]', '', str(zip_code))[:20] or '10001'
    place = lookup_us_zip(zip_code)
    try:
        query = f"{place[2]},{place[3]}" if place else zip_code
        res = requests.get(f"https://wttr.in/{query}?format=j1", timeout=3.5)
        if res.status_code == 200:
            w = res.json()
            curr = w.get('current_condition', [{}])[0]
            emit('weather_update', {
                'temp': curr.get('temp_F', '72'),
                'desc': curr.get('weatherDesc', [{}])[0].get('value', 'Optimal'),
                'city': (f"{place[0]}, {place[1]}" if place else w.get('nearest_area', [{}])[0].get('areaName', [{}])[0].get('value', 'Hub')),
                'zip': zip_code,
                'daily': [{'day_name': datetime.datetime.strptime(d.get('date'), '%Y-%m-%d').strftime('%a'), 'max_temp': d.get('maxtempF'), 'min_temp': d.get('mintempF'), 'icon': '⚡'} for d in w.get('weather', [])[:3]]
            })
            return
    except Exception:
        pass
    emit('weather_update', {
        'temp': '72', 'desc': 'Weather unavailable', 'city': 'Hub', 'zip': zip_code,
        'daily': [{'day_name': 'Mon', 'max_temp': '75', 'min_temp': '60', 'icon': '⚡'}]
    })

# =====================================================================
#  SYSTEM TRAY (Windows). Starting the script hides the console window and leaves an icon near the clock.
#  Needs:  pip install pystray pillow     (without them the app runs in the console exactly as before)
#  Troubleshooting: run  python Valt87_RDH.py --console  to keep the console window and skip the tray.
# =====================================================================
TRAY_NAME = 'Valt87_RDH'
_IS_WIN = (os.name == 'nt')
_tray_mutex = None

def _tray_svg_polys(d, k, ox, oy):
    """Tiny SVG path reader (absolute M, C, Z only) -> list of point lists in pixels."""
    toks = re.findall(r'[MCZ]|-?\d+(?:\.\d+)?', d)
    polys, cur, i = [], [], 0
    while i < len(toks):
        t = toks[i]
        if t == 'M':
            cur = [(float(toks[i + 1]), float(toks[i + 2]))]
            i += 3
        elif t == 'C':
            i += 1
            while i < len(toks) and not toks[i].isalpha():
                (x0, y0), (x1, y1, x2, y2, x3, y3) = cur[-1], [float(v) for v in toks[i:i + 6]]
                for n in range(1, 49):
                    u = n / 48.0
                    a, b, c, e = (1 - u) ** 3, 3 * u * (1 - u) ** 2, 3 * u * u * (1 - u), u ** 3
                    cur.append((a * x0 + b * x1 + c * x2 + e * x3, a * y0 + b * y1 + c * y2 + e * y3))
                i += 6
        elif t == 'Z':
            polys.append(cur)
            cur = []
            i += 1
        else:
            i += 1
    if len(cur) > 1:
        polys.append(cur)
    return [[(ox + x * k, oy + y * k) for x, y in p] for p in polys]

def _tray_icon_image(size=64):
    """The tray icon, drawn in code so no image file is needed next to the script."""
    from PIL import Image, ImageDraw
    S = 512
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    def layer(draw_fn):
        lay = Image.new('RGBA', (S, S), (0, 0, 0, 0))
        draw_fn(ImageDraw.Draw(lay))
        img.alpha_composite(lay)
    amber, dark = (232, 190, 40, 255), (13, 11, 0, 255)
    d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.2), fill=(15, 13, 3, 255), outline=(212, 175, 55, 255), width=int(S * 0.03))
    k, o = S / 100.0 * 0.84, S * 0.08
    box = lambda r: (o + (50 - r) * k, o + (50 - r) * k, o + (50 + r) * k, o + (50 + r) * k)
    d.ellipse(box(46), outline=amber, width=max(2, int(5 * k)))
    for a, b in ((270, 330), (30, 90), (150, 210)):
        d.pieslice(box(38), a, b, fill=amber)
    d.ellipse(box(14), fill=dark)
    d.ellipse(box(8), fill=amber)
    return img.resize((size, size), Image.LANCZOS)

def _tray_lan_ip():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('10.255.255.255', 1))
        return s.getsockname()[0]
    except Exception:
        return '127.0.0.1'
    finally:
        s.close()

class _CappedLog:
    """Stands in for stdout/stderr when there is no console; keeps the log file small."""
    encoding = 'utf-8'
    errors = 'replace'
    def __init__(self, path, cap=300000):
        self.path, self.cap, self.size, self.lock = path, cap, 0, threading.Lock()
        self.f = open(path, 'w', encoding='utf-8', errors='replace', buffering=1)
    def write(self, s):
        try:
            with self.lock:
                self.f.write(s)
                self.size += len(s)
                if self.size > self.cap:
                    self.f.close()
                    with open(self.path, 'r', encoding='utf-8', errors='replace') as r:
                        tail = r.read()[-(self.cap // 4):]
                    self.f = open(self.path, 'w', encoding='utf-8', errors='replace', buffering=1)
                    self.f.write(tail)
                    self.size = len(tail)
        except Exception:
            pass
        return len(s)
    def flush(self):
        try:
            self.f.flush()
        except Exception:
            pass
    def isatty(self):
        return False

def _tray_log_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), TRAY_NAME + '.log')

def _tray_hold_instance():
    """True if this is the only running copy (a named Windows mutex). A restart waits for the old copy to exit."""
    import ctypes
    global _tray_mutex
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    for _ in range(40 if os.environ.get('RDH_RESTART') else 1):
        h = k.CreateMutexW(None, False, 'Local\\' + TRAY_NAME + '_tray')
        if ctypes.get_last_error() != 183:      # 183 = already exists
            _tray_mutex = h
            return True
        k.CloseHandle(ctypes.c_void_p(h))
        time.sleep(0.5)
    return False

def _tray_instance_running():
    import ctypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenMutexW.restype = ctypes.c_void_p
    h = k.OpenMutexW(0x00100000, False, 'Local\\' + TRAY_NAME + '_tray')
    if h:
        k.CloseHandle(ctypes.c_void_p(h))
        return True
    return False

_RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'

def _tray_pythonw():
    exe = sys.executable
    if os.path.basename(exe).lower() == 'pythonw.exe':
        return exe
    return os.path.join(os.path.dirname(exe), 'pythonw.exe')

def _tray_startup_on():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.QueryValueEx(key, TRAY_NAME)
        return True
    except Exception:
        return False

def _tray_startup_toggle(icon=None, item=None):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if _tray_startup_on():
            winreg.DeleteValue(key, TRAY_NAME)
        else:
            winreg.SetValueEx(key, TRAY_NAME, 0, winreg.REG_SZ, '"%s" "%s"' % (_tray_pythonw(), os.path.abspath(__file__)))

def _tray_detached_flags():
    return 0x00000008 | 0x00000200 | 0x08000000     # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW

def _tray_run_icon():
    import webbrowser
    import pystray
    here = os.path.dirname(os.path.abspath(__file__))
    url = 'http://localhost:%d' % WEB_PORT
    state = {}
    def say(msg):
        try:
            state['icon'].notify(msg, TRAY_NAME)
        except Exception:
            pass
    def open_dash(icon=None, item=None):
        webbrowser.open(url)
    def copy_link(icon=None, item=None):
        link = 'http://%s:%d' % (_tray_lan_ip(), WEB_PORT)
        try:
            subprocess.run(['clip'], input=link.encode('ascii'), creationflags=0x08000000, timeout=5)
            say('Copied ' + link + ' (paste it into a browser or phone).')
        except Exception:
            say('Hub address: ' + link)
    def open_log(icon=None, item=None):
        try:
            os.startfile(_tray_log_path())
        except Exception:
            say('No log file yet.')
    def open_folder(icon=None, item=None):
        os.startfile(here)
    def toggle_startup(icon=None, item=None):
        try:
            _tray_startup_toggle()
            say('Starts with Windows: ' + ('on' if _tray_startup_on() else 'off'))
        except Exception as e:
            say('Could not change startup: %s' % e)
    def restart(icon=None, item=None):
        subprocess.Popen([sys.executable, os.path.abspath(__file__)] + sys.argv[1:], cwd=here,
                         env=dict(os.environ, RDH_RESTART='1'), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=_tray_detached_flags())
        icon.stop()
        os._exit(0)
    def quit_app(icon=None, item=None):
        icon.stop()
        os._exit(0)
    menu = pystray.Menu(
        pystray.MenuItem('%s  v%s  (port %d)' % (TRAY_NAME, APP_VERSION, WEB_PORT), None, enabled=False),
        pystray.MenuItem('Open dashboard', open_dash, default=True),
        pystray.MenuItem('Copy Hub address', copy_link),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('Open log', open_log),
        pystray.MenuItem('Open app folder', open_folder),
        pystray.MenuItem('Start with Windows', toggle_startup, checked=lambda item: _tray_startup_on()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('Restart', restart),
        pystray.MenuItem('Exit', quit_app))
    icon = pystray.Icon(TRAY_NAME, _tray_icon_image(64), '%s v%s' % (TRAY_NAME, APP_VERSION), menu)
    state['icon'] = icon
    def ready(ic):
        ic.visible = True
        say('Running. Right-click this icon for options.')
    icon.run_detached(setup=ready)

def _tray_boot():
    """Windows only: relaunch without a console, then show the tray icon. Any problem falls back to the console."""
    if not _IS_WIN or '--console' in sys.argv or os.environ.get('RDH_CONSOLE'):
        return
    try:
        import pystray                      # noqa: F401
        from PIL import Image               # noqa: F401
    except Exception:
        print('Tip: run  pip install pystray pillow  to hide this window in the system tray.')
        return
    if sys.stdout is not None and os.path.basename(sys.executable).lower() != 'pythonw.exe':
        pyw = _tray_pythonw()
        if not os.path.exists(pyw):
            return
        try:
            child = subprocess.Popen([pyw, os.path.abspath(__file__)] + sys.argv[1:], cwd=os.path.dirname(os.path.abspath(__file__)),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     close_fds=True, creationflags=_tray_detached_flags())
        except OSError:
            return
        print('%s is moving to the system tray (look near the clock)...' % TRAY_NAME)
        for _ in range(60):                 # wait up to 15 s for the tray copy to report in
            time.sleep(0.25)
            if _tray_instance_running():
                sys.exit(0)
            if child.poll() is not None:
                print('Could not start in the tray, so it will run in this window. Use --console to skip the tray.')
                return
        sys.exit(0)
    # this is the windowless copy
    try:
        log = _CappedLog(_tray_log_path())
    except OSError:
        log = open(os.devnull, 'w')
    sys.stdout = sys.stderr = log
    import logging
    logging.getLogger('werkzeug').setLevel(logging.WARNING)     # no line per page request in the log
    if not _tray_hold_instance():
        import webbrowser
        webbrowser.open('http://localhost:%d' % WEB_PORT)       # already running: just open it
        os._exit(0)
    try:
        _tray_run_icon()
    except Exception as e:
        print('Tray icon failed: %s' % e)

if __name__ == '__main__':
    _tray_boot()     # Windows: moves the app into the system tray (does nothing without pystray + pillow)
    # debug/reloader off: the reloader starts a second copy of Python (double the memory)
    try:
        socketio.run(app, host='0.0.0.0', port=WEB_PORT, debug=False, use_reloader=False, allow_unsafe_werkzeug=True)
    except TypeError:        # older Flask-SocketIO does not know allow_unsafe_werkzeug
        socketio.run(app, host='0.0.0.0', port=WEB_PORT, debug=False, use_reloader=False)