"""Helpers for reading and editing departure timers.

Vehicles that report the DEPARTURES measurement (e.g. Cayenne E3 E-Hybrid)
keep their charging schedule inside each departure timer:

    {
        "id": 1,
        "isEnabled": true,
        "chargingOption": "MANUAL",            # OFF | AUTO | MANUAL
        "preferredChargingTimes": {"start": "23:00", "end": "01:00"},
        "isClimatizationEnabled": true,
        "repeatOn": ["MONDAY", ...],
        "triggerDateTime": "2026-12-07T07:25:00",
        ...
    }

"MANUAL" is the app's scheduled charging (charge within the preferred
charging times), "AUTO" is optimized charging and "OFF" disables charging
for the departure.

pyporscheconnectapi has no helper for the DEPARTURES_EDIT command yet, so the
command is sent through the library's generic command sender.
"""

from __future__ import annotations

import copy
import datetime as dt
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from pyporscheconnectapi.exceptions import (
    PorscheExceptionError,
    PorscheRemoteServiceError,
)
from pyporscheconnectapi.remote_services import ExecutionState
from pyporscheconnectapi.vehicle import PorscheVehicle

from . import PorscheBaseEntity, PorscheConnectDataUpdateCoordinator

CHARGING_OPTION_OFF = "OFF"
CHARGING_OPTION_AUTO = "AUTO"
CHARGING_OPTION_MANUAL = "MANUAL"

# The fields of a departure in DEPARTURES_EDIT, as serialized by the My Porsche
# app. Anything else reported in the measurement (e.g. triggerDateTime without
# offset) is rejected by the API with HTTP 400, so only these are sent.
_EDIT_FIELDS = (
    "id",
    "isEnabled",
    "triggerDateTimeWithOffset",
    "repeatOn",
    "chargingOption",
    "preferredChargingTimes",
    "circle",
    "isClimatizationEnabled",
)


def has_departures(vehicle: PorscheVehicle) -> bool:
    """Return True if the vehicle reports departure timers."""
    return isinstance(vehicle.data.get("DEPARTURES", {}).get("list"), list)


def get_departures(vehicle: PorscheVehicle) -> list[dict[str, Any]]:
    """Return the departure timers reported by the vehicle."""
    return vehicle.data.get("DEPARTURES", {}).get("list") or []


def get_departure(vehicle: PorscheVehicle, departure_id: int) -> dict[str, Any] | None:
    """Return one departure timer by id."""
    return next(
        (d for d in get_departures(vehicle) if d.get("id") == departure_id),
        None,
    )


def parse_time(value: str | None) -> dt.time | None:
    """Parse an API "HH:MM" string."""
    if not value:
        return None
    try:
        return dt.time.fromisoformat(value)
    except ValueError:
        return None


def format_time(value: dt.time) -> str:
    """Format a time the way the API expects it ("HH:MM")."""
    return value.strftime("%H:%M")


def build_departures_edit_command(departures: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the DEPARTURES_EDIT command for a complete list of departures."""
    return {
        "key": "DEPARTURES_EDIT",
        "payload": {
            "list": [
                {k: d[k] for k in _EDIT_FIELDS if d.get(k) is not None}
                for d in departures
            ],
        },
    }


async def async_update_departure(
    vehicle: PorscheVehicle,
    departure_id: int,
    changes: dict[str, Any],
) -> None:
    """Apply changes to one departure and send the full list to the vehicle.

    A key whose value is None is removed from the departure.
    """
    departures = copy.deepcopy(get_departures(vehicle))
    departure = next((d for d in departures if d.get("id") == departure_id), None)
    if departure is None:
        msg = f"Departure {departure_id} not found on vehicle {vehicle.vin}"
        raise PorscheRemoteServiceError(msg)

    for key, value in changes.items():
        if value is None:
            departure.pop(key, None)
        else:
            departure[key] = value

    # pylint: disable-next=protected-access
    status = await vehicle.remote_services._send_command(  # noqa: SLF001
        build_departures_edit_command(departures),
    )
    if status is not None and status.state != ExecutionState.PERFORMED:
        msg = f"Updating departure {departure_id} was not accepted: {status.details}"
        raise PorscheRemoteServiceError(msg)


def charging_times(
    cache: dict[tuple[str, int], dict[str, str]],
    vehicle: PorscheVehicle,
    departure_id: int,
) -> dict[str, str]:
    """Return the scheduled charging window for a departure.

    Uses the vehicle data when it has a window, and remembers it in the cache;
    otherwise falls back to the last remembered window.
    """
    key = (vehicle.vin, departure_id)
    departure = get_departure(vehicle, departure_id) or {}
    times = departure.get("preferredChargingTimes")
    if times and times.get("start") and times.get("end"):
        cache[key] = {"start": times["start"], "end": times["end"]}
    return dict(cache.get(key, {}))


class PorscheDepartureEntity(PorscheBaseEntity):
    """Base for entities that control one departure timer."""

    def __init__(
        self,
        coordinator: PorscheConnectDataUpdateCoordinator,
        vehicle: PorscheVehicle,
        departure_id: int,
        key: str,
    ) -> None:
        """Initialise the entity."""
        super().__init__(coordinator, vehicle)
        self.departure_id = departure_id
        self._attr_unique_id = f"{vehicle.vin}-departure_{departure_id}-{key}"
        self._attr_translation_key = f"departure_{key}"
        self._attr_translation_placeholders = {"departure": str(departure_id)}

    @property
    def departure(self) -> dict[str, Any] | None:
        """Return this entity's departure timer."""
        return get_departure(self.vehicle, self.departure_id)

    @property
    def available(self) -> bool:
        """Return True while the departure exists on the vehicle."""
        return super().available and self.departure is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Describe the departure the entity belongs to."""
        departure = self.departure
        if departure is None:
            return None
        return {
            "departure_id": self.departure_id,
            "departure_time": departure.get("triggerDateTime"),
            "repeat_on": [day.lower() for day in departure.get("repeatOn", [])],
            "charging_option": str(departure.get("chargingOption", "")).lower(),
        }

    def _charging_times(self) -> dict[str, str]:
        """Return the (remembered) scheduled charging window."""
        return charging_times(
            self.coordinator.departure_charging_times,
            self.vehicle,
            self.departure_id,
        )

    async def _async_update(self, changes: dict[str, Any]) -> None:
        """Send changes for this departure and refresh state."""
        try:
            await async_update_departure(self.vehicle, self.departure_id, changes)
        except PorscheExceptionError as ex:
            raise HomeAssistantError(ex) from ex
        self.coordinator.async_update_listeners()


def departure_entities(
    coordinator: PorscheConnectDataUpdateCoordinator,
    entity_classes: list[type[PorscheDepartureEntity]],
) -> list[PorscheDepartureEntity]:
    """Create entities for each departure of each vehicle that has them."""
    entities: list[PorscheDepartureEntity] = []
    for vehicle in coordinator.vehicles:
        if not (has_departures(vehicle) and vehicle.has_remote_services):
            continue
        for departure in get_departures(vehicle):
            if (departure_id := departure.get("id")) is None:
                continue
            entities.extend(
                entity_class(coordinator, vehicle, departure_id)
                for entity_class in entity_classes
            )
    return entities
