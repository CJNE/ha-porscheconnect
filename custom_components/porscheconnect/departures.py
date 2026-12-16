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
        "triggerDateTimeWithOffset": "2026-12-07T07:25:00-05:00",
        ...
    }

"MANUAL" charges within the preferred charging times, "AUTO" is optimized
charging and "OFF" disables charging for the departure. The API only keeps
preferredChargingTimes while the option is "MANUAL".

Every change is one DEPARTURES_EDIT command carrying the complete list, so
edits to one vehicle are serialized with a lock and each edit starts from the
list the previous one sent.
"""

from __future__ import annotations

import copy
import datetime as dt
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar

from homeassistant.exceptions import HomeAssistantError
from pyporscheconnectapi.exceptions import (
    PorscheExceptionError,
    PorscheRemoteServiceError,
)
from pyporscheconnectapi.remote_services import ExecutionState
from pyporscheconnectapi.vehicle import PorscheVehicle

if TYPE_CHECKING:
    from . import PorscheConnectDataUpdateCoordinator

_T = TypeVar("_T")

CHARGING_OFF = "off"
CHARGING_OPTIMIZED = "optimized"
CHARGING_PREFERRED_TIMES = "preferred_times"

# Integration value <-> API chargingOption.
CHARGING_OPTIONS = {
    CHARGING_OFF: "OFF",
    CHARGING_OPTIMIZED: "AUTO",
    CHARGING_PREFERRED_TIMES: "MANUAL",
}
_CHARGING_FROM_API = {api: value for value, api in CHARGING_OPTIONS.items()}

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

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
    return find_departure(get_departures(vehicle), departure_id)


def find_departure(
    departures: list[dict[str, Any]], departure_id: int
) -> dict[str, Any] | None:
    """Return the departure with the given id from a list."""
    return next((d for d in departures if d.get("id") == departure_id), None)


def charging_option(departure: dict[str, Any]) -> str | None:
    """Return the departure's charging option (off, optimized, preferred_times)."""
    return _CHARGING_FROM_API.get(departure.get("chargingOption"))


def format_time(value: dt.time) -> str:
    """Format a time the way the API expects it ("HH:MM")."""
    return value.strftime("%H:%M")


def format_departure_time(value: dt.datetime) -> tuple[str, str]:
    """Return (triggerDateTime, triggerDateTimeWithOffset) for an aware time."""
    value = value.replace(second=0, microsecond=0)
    return value.replace(tzinfo=None).isoformat(), value.isoformat()


def next_departure_id(departures: list[dict[str, Any]]) -> int:
    """Return the lowest id not used by a departure."""
    used = {d.get("id") for d in departures}
    departure_id = 1
    while departure_id in used:
        departure_id += 1
    return departure_id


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


async def async_send_departures(
    vehicle: PorscheVehicle, departures: list[dict[str, Any]]
) -> None:
    """Send a complete list of departures to the vehicle.

    pyporscheconnectapi has no helper for DEPARTURES_EDIT yet, so this goes
    through the library's generic command sender. It is the only place that
    does, so it can switch to a library helper once one is released.
    """
    # pylint: disable-next=protected-access
    status = await vehicle.remote_services._send_command(  # noqa: SLF001
        build_departures_edit_command(departures),
    )
    if status is not None and status.state != ExecutionState.PERFORMED:
        msg = f"Updating departures was not accepted: {status.details}"
        raise PorscheRemoteServiceError(msg)


async def async_edit_departures(
    coordinator: PorscheConnectDataUpdateCoordinator,
    vehicle: PorscheVehicle,
    edit: Callable[[list[dict[str, Any]]], _T],
) -> _T:
    """Edit a vehicle's departures and send the full list as one command.

    edit receives a copy of the current list, changes it in place and returns
    a result for the caller; it may raise to cancel the edit. Edits of one
    vehicle run one at a time, so concurrent calls cannot overwrite each other.
    """
    async with coordinator.departure_locks[vehicle.vin]:
        departures = copy.deepcopy(get_departures(vehicle))
        result = edit(departures)
        try:
            await async_send_departures(vehicle, departures)
        except PorscheExceptionError as ex:
            raise HomeAssistantError(ex) from ex

        # The stored overview fetched after the command can lag behind it.
        # Keep what was sent, so the next edit starts from it.
        vehicle.data.setdefault("DEPARTURES", {})["list"] = departures
        coordinator.async_update_listeners()
        return result
