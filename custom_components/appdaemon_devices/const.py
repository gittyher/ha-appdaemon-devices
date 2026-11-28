"""Konstanten für die appdaemon_devices-Integration.

Vereint die früheren Integrationen health_checker (Shelly-Geräte-Überwachung)
und python_script_server (Health-/Apps-/Sammel-Schalter-Reporting) unter einem
Device "AppDaemon Devices".
"""

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN, Platform

from .health_state import STATE_ERROR, STATE_OK

CONF_STALE_TIMEOUT = "stale_timeout"  # Minuten ohne Report -> "offline"

DOMAIN = "appdaemon_devices"
NAME = "AppDaemon Devices"

UNIQUE_ID = "appdaemon_devices"
DEFAULT_STALE_TIMEOUT = 5  # Minuten
STALE_CHECK_INTERVAL = 60  # Sekunden

# --- Services (von den Apps aufgerufen) ---
# health_checker-App: Geräte-Erreichbarkeit
SERVICE_SET_STATE = "set_state"
# python_script_server-App: Prozess-Health, App-Übersicht, Sammel-Schalter
SERVICE_SET_HEALTH = "set_health"
SERVICE_SET_APPS = "set_apps"
SERVICE_SET_SWITCHES = "set_switches"
SERVICE_SET_SWITCH_STATE = "set_switch_state"

EVENT_REPORT = f"{DOMAIN}_report"
EVENT_DEVICES = f"{DOMAIN}_devices"
EVENT_SWITCHES = f"{DOMAIN}_switches"
EVENT_SWITCH_STATE = f"{DOMAIN}_switch_state"

# Geräte-Erkennung im Device-Registry: nur Geräte dieses Herstellers
# (case-insensitive) werden als Shelly-Gerät übernommen.
MANUFACTURER_FILTER = "shelly"

# Per-Gerät-Zustände, die die App meldet (Service-Feld `state`)
DEVICE_STATE_OK = "ok"
DEVICE_STATE_DOWN = "down"

VALID_STATES = (STATE_OK, STATE_ERROR)

# Sammel-Schalter (Feature-Toggles, von der App aus apps.yaml registriert):
# Registrierung (set_switches) darf auch "unknown" sein (Ziel beim Start noch
# nicht lesbar); Updates (set_switch_state) nur "on"/"off" (Status-Mirror).
VALID_REGISTRATION_STATES = (STATE_ON, STATE_OFF, STATE_UNKNOWN)
VALID_UPDATE_STATES = (STATE_ON, STATE_OFF)

PLATFORMS = [Platform.SENSOR, Platform.SWITCH]
