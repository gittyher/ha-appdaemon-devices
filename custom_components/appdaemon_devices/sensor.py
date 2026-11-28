"""Sensoren des Devices "AppDaemon Devices": 'Geräte' (Auto-Discovery der
Shelly-Geräte), 'Status' (Erreichbarkeit der Geräte), 'Zustand' (Health des
AppDaemon-Prozesses), 'Skript-Version' (zentrale Version der Scripts) und
'Apps' (App-Übersicht).

Die Geräte-Liste kommt aus dem Device-/Entity-Registry (Auto-Discovery,
ha-seitig); die Werte kommen per Push von den Apps auf dem AppDaemon-Server
(Services set_state/set_health/set_apps); das Entity-Polling ist deaktiviert.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNKNOWN, EntityCategory
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, EVENT_DEVICES, EVENT_REPORT, UNIQUE_ID
from .health_state import STATE_OFFLINE, HealthState

DEVICE_INFO = DeviceInfo(
    identifiers={(DOMAIN, UNIQUE_ID)},
    name="AppDaemon Devices",
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Erzeugt die Geräte-, Status-, Health-, Skript-Versions- und Apps-Entity."""
    store: dict[str, Any] = hass.data[DOMAIN]
    async_add_entities(
        [
            AppdaemonDevicesDevicesSensor(store),
            AppdaemonDevicesStatusSensor(store),
            AppdaemonDevicesHealthSensor(store["state"]),
            AppdaemonDevicesVersionSensor(store),
            AppdaemonDevicesAppsSensor(store),
        ]
    )


class AppdaemonDevicesDevicesSensor(SensorEntity):
    """Gefundene Shelly-Geräte (Auto-Discovery): Zustand = Anzahl, Attribut
    `devices` = [{name, entities}] – die Schnittstelle für die App."""

    _attr_has_entity_name = True
    _attr_translation_key = "devices"
    _attr_unique_id = f"{UNIQUE_ID}_devices"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:server-network"
    _attr_should_poll = False

    def __init__(self, store: dict[str, Any]) -> None:
        self._store = store
        self._attr_native_value = 0
        self._attr_extra_state_attributes = {"devices": []}
        self._attr_device_info = DEVICE_INFO

    async def async_added_to_hass(self) -> None:
        # Initialen Stand (ggf. bereits entdeckte Geräte) einspielen
        self._handle_update(None)
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_DEVICES, self._handle_update)
        )

    @callback
    def _handle_update(self, _event: Event | None) -> None:
        devices = self._store.get("devices", [])
        self._attr_native_value = len(devices)
        self._attr_extra_state_attributes = {"devices": devices}
        self.async_write_ha_state()


class AppdaemonDevicesStatusSensor(SensorEntity):
    """Erreichbarkeit der Shelly-Geräte: Zustand = ok | error | offline
    (kein frischer Report); Attribute je Gerät.

    Die Werte kommen per Service set_state von der App (AppDaemon-Server):
    `devices_state` (name -> ok/down), `down_since` (name -> ISO-Beginn des
    Ausfalls). `down_devices` wird hier berechnet.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "status"
    _attr_unique_id = f"{UNIQUE_ID}_status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:heart-pulse"
    _attr_should_poll = False

    def __init__(self, store: dict[str, Any]) -> None:
        self._store = store
        self._attr_native_value = STATE_OFFLINE
        self._attr_extra_state_attributes: dict[str, Any] = {}
        self._attr_device_info = DEVICE_INFO

    async def async_added_to_hass(self) -> None:
        # Initialen Zustand (ggf. bereits empfangene Reports) einspielen
        self._handle_report(None)
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_REPORT, self._handle_report)
        )

    @callback
    def _handle_report(self, _event: Event | None) -> None:
        state = self._store["state_devices"]
        self._attr_native_value = state.current()
        devices_state: dict[str, str] = self._store.get("devices_state", {})
        down_since: dict[str, str] = self._store.get("down_since", {})
        report = state.last_report
        sent_at = state.last_report_sent_at
        self._attr_extra_state_attributes = {
            "total_devices": len(devices_state),
            "down_devices": sorted(
                name for name, st in devices_state.items() if st == "down"
            ),
            "devices": dict(sorted(devices_state.items())),
            "down_since": {
                name: since
                for name, since in down_since.items()
                if devices_state.get(name) == "down"
            },
            # Empfangszeit auf HA (UTC) – Basis der Stale-Erkennung
            "last_report": report.isoformat() if report else None,
            # Sendezeit des Reporters (AppDaemon-Server, UTC)
            "last_report_sent": sent_at.isoformat() if sent_at else None,
        }
        self.async_write_ha_state()


class AppdaemonDevicesHealthSensor(SensorEntity):
    """AppDaemon-Prozess-Status: ok | error | offline (kein frischer Report)."""

    _attr_has_entity_name = True
    _attr_translation_key = "health"
    _attr_unique_id = f"{UNIQUE_ID}_health"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:heart-pulse"
    _attr_should_poll = False

    def __init__(self, state: HealthState) -> None:
        self._state_store = state
        self._attr_native_value = STATE_OFFLINE
        self._attr_extra_state_attributes = {
            "last_report": None,
            "last_report_sent": None,
        }
        self._attr_device_info = DEVICE_INFO

    async def async_added_to_hass(self) -> None:
        # Initialen Zustand (ggf. bereits empfangene Reports) einspielen
        self._handle_report(None)
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_REPORT, self._handle_report)
        )

    @callback
    def _handle_report(self, _event: Event | None) -> None:
        self._attr_native_value = self._state_store.current()
        report = self._state_store.last_report
        sent_at = self._state_store.last_report_sent_at
        self._attr_extra_state_attributes = {
            # Empfangszeit auf HA (UTC) – Basis der Stale-Erkennung,
            # ISO-String für Templates/Automations
            "last_report": report.isoformat() if report else None,
            # Sendezeit des Reporters (AppDaemon-Server, UTC)
            "last_report_sent": sent_at.isoformat() if sent_at else None,
        }
        self.async_write_ha_state()


class AppdaemonDevicesVersionSensor(SensorEntity):
    """Zentrale Skript-Version des auf dem AppDaemon-Server laufenden Scripts.

    Wird vom Script mit jedem Report gemeldet (Service-Feld `version`);
    bis zum ersten Report "unknown". Die Version wird beim Deploy automatisch
    aus der Commit-Distance abgeleitet (install/derive_version.sh).
    """

    _attr_has_entity_name = True
    _attr_translation_key = "script_version"
    _attr_unique_id = f"{UNIQUE_ID}_script_version"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:tag-text"
    _attr_should_poll = False

    def __init__(self, store: dict[str, Any]) -> None:
        self._store = store
        self._attr_native_value = STATE_UNKNOWN
        self._attr_device_info = DEVICE_INFO

    async def async_added_to_hass(self) -> None:
        # Initialen Wert (ggf. bereits empfangene Version) einspielen
        self._handle_report(None)
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_REPORT, self._handle_report)
        )

    @callback
    def _handle_report(self, _event: Event | None) -> None:
        version = self._store.get("version")
        self._attr_native_value = version if version is not None else STATE_UNKNOWN
        self.async_write_ha_state()


class AppdaemonDevicesAppsSensor(SensorEntity):
    """App-Übersicht: Zustand = Anzahl laufender Apps; Attribute = Listen.

    Die Werte kommen per Service set_apps vom Reporter (AppDaemon-Server):
    `installed_apps` = in apps.yaml registrierte Apps, `running_apps` =
    Apps mit aktiver initialize()-Instanz. `not_running_apps` wird hier
    berechnet (Differenz). Bis zum ersten set_apps-Report "unknown".
    """

    _attr_has_entity_name = True
    _attr_translation_key = "apps"
    _attr_unique_id = f"{UNIQUE_ID}_apps"
    _attr_icon = "mdi:apps"
    _attr_should_poll = False

    def __init__(self, store: dict[str, Any]) -> None:
        self._store = store
        self._attr_native_value = STATE_UNKNOWN
        self._attr_extra_state_attributes = {
            "installed_apps": [],
            "running_apps": [],
            "not_running_apps": [],
        }
        self._attr_device_info = DEVICE_INFO

    async def async_added_to_hass(self) -> None:
        # Initialen Wert (ggf. bereits empfangene Reports) einspielen
        self._handle_report(None)
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_REPORT, self._handle_report)
        )

    @callback
    def _handle_report(self, _event: Event | None) -> None:
        installed = self._store.get("installed_apps")
        running = self._store.get("running_apps")
        if installed is None or running is None:
            self._attr_native_value = STATE_UNKNOWN
            installed, running = [], []
        else:
            self._attr_native_value = len(running)
        self._attr_extra_state_attributes = {
            "installed_apps": sorted(installed),
            "running_apps": sorted(running),
            "not_running_apps": sorted(set(installed) - set(running)),
        }
        self.async_write_ha_state()
