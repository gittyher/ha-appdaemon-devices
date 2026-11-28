"""AppDaemon Devices – Device "AppDaemon Devices" mit Health-, Status-,
Skript-Versions-, App-Übersichts- und Sammel-Schalter-Entities.

Vereint die früheren Integrationen health_checker (Shelly-Geräte-Überwachung)
und python_script_server (Health-/Apps-Reporting + Sammel-Schalter) unter einem
Device. Die Entities werden von den Apps auf dem AppDaemon-Server per Service
gesetzt:
- appdaemon_devices.set_health: Health des AppDaemon-Prozesses (mit
  Stale-Check, ohne frischen Report "offline") + zentrale Skript-Version.
- appdaemon_devices.set_apps: die installierten und laufenden Apps (Listen),
  angezeigt im Apps-Sensor.
- appdaemon_devices.set_state: Erreichbarkeit der Shelly-Geräte (Auto-
  Discovery) je Gerät + Gesamtstatus (Stale-Check wie bei set_health).
- appdaemon_devices.set_switches / set_switch_state: Sammel-Schalter
  (Feature-Toggles aus apps.yaml, Status-Mirror) als Switch-Entities unter
  demselben Gerät.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import event as ha_event
from homeassistant.util import dt as dt_util

from .const import (
    CONF_STALE_TIMEOUT,
    DEFAULT_STALE_TIMEOUT,
    DOMAIN,
    EVENT_DEVICES,
    EVENT_REPORT,
    EVENT_SWITCH_STATE,
    EVENT_SWITCHES,
    MANUFACTURER_FILTER,
    PLATFORMS,
    SERVICE_SET_APPS,
    SERVICE_SET_HEALTH,
    SERVICE_SET_STATE,
    SERVICE_SET_SWITCH_STATE,
    SERVICE_SET_SWITCHES,
    STALE_CHECK_INTERVAL,
    VALID_REGISTRATION_STATES,
    VALID_STATES,
    VALID_UPDATE_STATES,
)
from .health_state import HealthState

_LOGGER = logging.getLogger(__name__)

# Registry-Update-Events (Geräte-/Entity-Registry) – Typen der Event-Payloads
RegistryEvent = Event[dr.EventDeviceRegistryUpdatedData] | Event[
    er.EventEntityRegistryUpdatedData
]


def _validate_timestamp(value: Any) -> str:
    """Validiert einen ISO-8601-Zeitstempel (z. B. vom AppDaemon-Server)."""
    if not isinstance(value, str):
        raise vol.Invalid("timestamp muss eine ISO-8601-String sein")
    try:
        datetime.fromisoformat(value)
    except ValueError as err:
        raise vol.Invalid(f"Ungültiger ISO-8601-Zeitstempel: {value!r}") from err
    return value


def _validate_switch_key(value: Any) -> str:
    """Validiert den Schalter-Key (wird als Entity-ID-Suffix verwendet)."""
    key = cv.string(value)
    if not key or not all(c.isalnum() or c == "_" for c in key):
        raise vol.Invalid(
            "key muss aus [a-z0-9_]+ bestehen (nur Buchstaben, Ziffern, Unterstrich)"
        )
    return key


def _discover_shelly_devices(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Findet die Shelly-Geräte im Device-/Entity-Registry (Auto-Discovery).

    Ein Gerät zählt als Shelly, wenn sein Hersteller MANUFACTURER_FILTER
    enthält (case-insensitive). Liefert pro Gerät den Anzeigenamen und die
    zugehörigen aktiven Entities – die App prüft daraus die Erreichbarkeit.
    """
    dreg = dr.async_get(hass)
    ereg = er.async_get(hass)
    devices: list[dict[str, Any]] = []
    for device in dreg.devices.values():
        manufacturer = (device.manufacturer or "").lower()
        if MANUFACTURER_FILTER not in manufacturer:
            continue
        entity_ids = sorted(
            entry.entity_id
            for entry in ereg.entities.values()
            if entry.device_id == device.id and not entry.disabled_by
        )
        if not entity_ids:
            continue
        name = device.name_by_user or device.name or "Shelly-Gerät"
        devices.append({"name": name, "entities": entity_ids})
    devices.sort(key=lambda d: d["name"].lower())
    return devices


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Integration wird nur per Config-Entry eingerichtet (UI)."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Registriert die Services, entdeckt Shelly-Geräte, Stale-Check."""
    stale = timedelta(
        minutes=entry.data.get(CONF_STALE_TIMEOUT, DEFAULT_STALE_TIMEOUT)
    )
    # Zwei getrennte States: `state` = Prozess-Health (set_health),
    # `state_devices` = Geräte-Erreichbarkeit (set_state) – sonst überschreibt
    # der eine Report den jeweils anderen (Status- vs. Health-Entity).
    state = HealthState(stale)
    state_devices = HealthState(stale)
    store: dict[str, Any] = {
        "state": state,
        "state_devices": state_devices,
        "version": None,
        "installed_apps": None,
        "running_apps": None,
        "devices": [],
        "devices_state": {},
        "down_since": {},
        "switches": {},  # key -> Anzeigename
        "switch_states": {},  # key -> "on"|"off"|"unknown"
        "unsub_stale": None,
        "unsub_registry": [],
    }
    store["devices"] = _discover_shelly_devices(hass)
    hass.data[DOMAIN] = store

    async def _handle_set_health(call: ServiceCall) -> None:
        sent_at: datetime | None = None
        if (raw := call.data.get("timestamp")) is not None:
            # Vom Schema bereits validiert (ISO-8601)
            sent_at = datetime.fromisoformat(raw)
        if (version := call.data.get("version")) is not None:
            store["version"] = version
        state.set(call.data["state"], sent_at)
        hass.bus.async_fire(EVENT_REPORT)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_HEALTH,
        _handle_set_health,
        schema=vol.Schema(
            {
                vol.Required("state"): vol.In(list(VALID_STATES)),
                vol.Optional("timestamp"): _validate_timestamp,
                vol.Optional("version"): cv.string,
            }
        ),
    )

    async def _handle_set_apps(call: ServiceCall) -> None:
        # Partial-Update: nur mitgegebene Felder überschreiben, damit ein
        # Report ohne Felder den zuletzt gemeldeten Stand nicht löscht.
        if (apps := call.data.get("installed_apps")) is not None:
            store["installed_apps"] = apps
        if (apps := call.data.get("running_apps")) is not None:
            store["running_apps"] = apps
        hass.bus.async_fire(EVENT_REPORT)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_APPS,
        _handle_set_apps,
        schema=vol.Schema(
            {
                vol.Optional("installed_apps"): [cv.string],
                vol.Optional("running_apps"): [cv.string],
            }
        ),
    )

    async def _handle_set_state(call: ServiceCall) -> None:
        sent_at: datetime | None = None
        if (raw := call.data.get("timestamp")) is not None:
            # Vom Schema bereits validiert (ISO-8601)
            sent_at = datetime.fromisoformat(raw)
        if (overall := call.data.get("overall")) is not None:
            state_devices.set(overall, sent_at)
        elif sent_at is not None:
            # Partial ohne overall: Zustand behalten, Stale-Zeit auffrischen
            state_devices.touch(sent_at)
        if (devices := call.data.get("devices")) is not None:
            # Voll-Report der App: Geräte-Zustände komplett neu aufbauen,
            # damit nicht mehr gemeldete Geräte nicht hängen bleiben.
            devices_state: dict[str, str] = {}
            down_since: dict[str, str] = {}
            for device in devices:
                name = device["name"]
                device_state = device["state"]
                devices_state[name] = device_state
                if device_state == "down":
                    down_since[name] = device.get("since") or store["down_since"].get(
                        name
                    )
            store["devices_state"] = devices_state
            store["down_since"] = down_since
        hass.bus.async_fire(EVENT_REPORT)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_STATE,
        _handle_set_state,
        schema=vol.Schema(
            {
                vol.Optional("devices"): [
                    vol.Schema(
                        {
                            vol.Required("name"): cv.string,
                            vol.Required("state"): vol.In(["ok", "down"]),
                            vol.Optional("since"): _validate_timestamp,
                        }
                    )
                ],
                vol.Optional("overall"): vol.In(list(VALID_STATES)),
                vol.Optional("timestamp"): _validate_timestamp,
            }
        ),
    )

    async def _handle_set_switches(call: ServiceCall) -> None:
        # Full-List-Replacement: die Liste ist die Source of Truth. Nicht mehr
        # gemeldete Schalter werden aus dem Store entfernt (die Switch-Platform
        # räumt die Entities auf); neue/geänderte werden übernommen.
        new_registry: dict[str, str] = {}
        new_states: dict[str, str] = {}
        for sw in call.data["switches"]:
            new_registry[sw["key"]] = sw["name"]
            new_states[sw["key"]] = sw["state"]
        store["switches"] = new_registry
        store["switch_states"] = new_states
        hass.bus.async_fire(EVENT_SWITCHES)
        hass.bus.async_fire(EVENT_SWITCH_STATE)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_SWITCHES,
        _handle_set_switches,
        schema=vol.Schema(
            {
                vol.Required("switches"): [
                    vol.Schema(
                        {
                            vol.Required("key"): _validate_switch_key,
                            vol.Required("name"): cv.string,
                            vol.Required("state"): vol.In(VALID_REGISTRATION_STATES),
                        }
                    )
                ]
            }
        ),
    )

    async def _handle_set_switch_state(call: ServiceCall) -> None:
        key = call.data["key"]
        if key not in store["switches"]:
            _LOGGER.warning(
                "set_switch_state für unbekannten Schalter %r ignoriert", key
            )
            return
        store["switch_states"][key] = call.data["state"]
        hass.bus.async_fire(EVENT_SWITCH_STATE)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_SWITCH_STATE,
        _handle_set_switch_state,
        schema=vol.Schema(
            {
                vol.Required("key"): _validate_switch_key,
                vol.Required("state"): vol.In(VALID_UPDATE_STATES),
            }
        ),
    )

    # Auto-Discovery live halten: bei Änderungen am Device-/Entity-Registry
    # (neues Shelly-Gerät, Entity umgezogen) die Geräteliste neu berechnen.
    @callback
    def _handle_registry_update(_event: RegistryEvent) -> None:
        store["devices"] = _discover_shelly_devices(hass)
        hass.bus.async_fire(EVENT_DEVICES)

    store["unsub_registry"] = [
        hass.bus.async_listen(
            dr.EVENT_DEVICE_REGISTRY_UPDATED, _handle_registry_update
        ),
        hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, _handle_registry_update
        ),
    ]

    # Stale-Check: stellt die Status-/Health-Entity ohne frischen Report auf
    # "offline" um. Beide States (Prozess-Health + Geräte-Erreichbarkeit)
    # getrennt überwachen; ein Wechsel auf "offline" löst den Report aus.
    last_published: str | None = None

    # HA ruft die Action mit Local-Time auf; für die Terminierung
    # (point_in_time erwartet UTC) immer fresh UTC-Now verwenden
    async def _check_stale(now: datetime) -> None:
        nonlocal last_published
        current = f"{state.current()}|{state_devices.current()}"
        if current != last_published:
            last_published = current
            hass.bus.async_fire(EVENT_REPORT)
        store["unsub_stale"] = ha_event.async_track_point_in_time(
            hass,
            _check_stale,
            dt_util.utcnow() + timedelta(seconds=STALE_CHECK_INTERVAL),
        )

    store["unsub_stale"] = ha_event.async_track_point_in_time(
        hass, _check_stale, dt_util.utcnow() + timedelta(seconds=STALE_CHECK_INTERVAL)
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Entfernt Plattformen, Registry-Listener, Stale-Check und die Services."""
    store = hass.data.get(DOMAIN)
    if store:
        if store.get("unsub_stale"):
            store["unsub_stale"]()
        for unsub in store.get("unsub_registry", []):
            unsub()
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data.pop(DOMAIN, None)
        for service in (
            SERVICE_SET_HEALTH,
            SERVICE_SET_APPS,
            SERVICE_SET_STATE,
            SERVICE_SET_SWITCHES,
            SERVICE_SET_SWITCH_STATE,
        ):
            hass.services.async_remove(DOMAIN, service)
    return unloaded
