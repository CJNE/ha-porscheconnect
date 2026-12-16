"""Porsche Connect services."""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pyporscheconnectapi.exceptions import PorscheExceptionError
from pyporscheconnectapi.vehicle import PorscheVehicle

from . import (
    PorscheConnectDataUpdateCoordinator,
)
from .const import DOMAIN
from .departures import (
    CHARGING_OPTIONS,
    CHARGING_PREFERRED_TIMES,
    WEEKDAYS,
    async_edit_departures,
    find_departure,
    format_departure_time,
    format_time,
    has_departures,
    next_departure_id,
)

LOGGER = logging.getLogger(__name__)

ATTR_VEHICLE = "vehicle"

ATTR_TEMPERATURE = "temperature"
ATTR_FRONT_LEFT = "front_left"
ATTR_FRONT_RIGHT = "front_right"
ATTR_REAR_LEFT = "rear_left"
ATTR_REAR_RIGHT = "rear_right"

SERVICE_VEHICLE_SCHEMA = vol.Schema(
    {
        vol.Required("vehicle"): cv.string,
    }
)

SERVICE_CLIMATISATION_START_SCHEMA = SERVICE_VEHICLE_SCHEMA.extend(
    {
        vol.Optional(ATTR_TEMPERATURE): cv.positive_float,
        vol.Optional(ATTR_FRONT_LEFT): cv.boolean,
        vol.Optional(ATTR_FRONT_RIGHT): cv.boolean,
        vol.Optional(ATTR_REAR_LEFT): cv.boolean,
        vol.Optional(ATTR_REAR_RIGHT): cv.boolean,
    }
)

ATTR_DEPARTURE_ID = "departure_id"
ATTR_ENABLED = "enabled"
ATTR_DEPARTURE_TIME = "departure_time"
ATTR_REPEAT_ON = "repeat_on"
ATTR_CHARGING = "charging"
ATTR_CHARGING_START = "charging_start"
ATTR_CHARGING_END = "charging_end"
ATTR_CLIMATISATION = "climatisation"

SERVICE_SET_DEPARTURE_SCHEMA = SERVICE_VEHICLE_SCHEMA.extend(
    {
        vol.Optional(ATTR_DEPARTURE_ID): cv.positive_int,
        vol.Optional(ATTR_ENABLED): cv.boolean,
        vol.Optional(ATTR_DEPARTURE_TIME): cv.datetime,
        vol.Optional(ATTR_REPEAT_ON): vol.All(cv.ensure_list, [vol.In(WEEKDAYS)]),
        vol.Optional(ATTR_CHARGING): vol.In(list(CHARGING_OPTIONS)),
        vol.Optional(ATTR_CHARGING_START): cv.time,
        vol.Optional(ATTR_CHARGING_END): cv.time,
        vol.Optional(ATTR_CLIMATISATION): cv.boolean,
    }
)

SERVICE_REMOVE_DEPARTURE_SCHEMA = SERVICE_VEHICLE_SCHEMA.extend(
    {
        vol.Required(ATTR_DEPARTURE_ID): cv.positive_int,
    }
)

SERVICE_CLIMATISATION_START = "climatisation_start"
SERVICE_SET_DEPARTURE = "set_departure"
SERVICE_REMOVE_DEPARTURE = "remove_departure"

SERVICES = [
    SERVICE_CLIMATISATION_START,
    SERVICE_SET_DEPARTURE,
    SERVICE_REMOVE_DEPARTURE,
]


def apply_departure_changes(
    departures: list[dict[str, Any]],
    data: Mapping[str, Any],
) -> int:
    """Apply set_departure fields to a list of departures, in place.

    Without a departure id a new departure is added. Fields that are left out
    keep their current value. Returns the id of the departure.
    """
    departure_id: int | None = data.get(ATTR_DEPARTURE_ID)
    if departure_id is None:
        if ATTR_DEPARTURE_TIME not in data:
            msg = "A departure time is required to add a departure"
            raise ServiceValidationError(msg)
        departure_id = next_departure_id(departures)
        departure: dict[str, Any] = {
            "id": departure_id,
            "isEnabled": True,
            "repeatOn": [],
            "chargingOption": CHARGING_OPTIONS["optimized"],
            "isClimatizationEnabled": False,
        }
        departures.append(departure)
    elif (found := find_departure(departures, departure_id)) is None:
        msg = f"Departure {departure_id} not found"
        raise ServiceValidationError(msg)
    else:
        departure = found

    if ATTR_ENABLED in data:
        departure["isEnabled"] = data[ATTR_ENABLED]
    if ATTR_CLIMATISATION in data:
        departure["isClimatizationEnabled"] = data[ATTR_CLIMATISATION]
    if ATTR_REPEAT_ON in data:
        departure["repeatOn"] = [
            day.upper() for day in WEEKDAYS if day in data[ATTR_REPEAT_ON]
        ]
    if ATTR_DEPARTURE_TIME in data:
        value: dt.datetime = data[ATTR_DEPARTURE_TIME]
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt_util.get_default_time_zone())
        (
            departure["triggerDateTime"],
            departure["triggerDateTimeWithOffset"],
        ) = format_departure_time(dt_util.as_local(value))
    if ATTR_CHARGING in data:
        departure["chargingOption"] = CHARGING_OPTIONS[data[ATTR_CHARGING]]

    _apply_charging_times(departure, data)
    return departure_id


def remove_departure_from(departures: list[dict[str, Any]], departure_id: int) -> None:
    """Remove a departure from a list of departures, in place."""
    if (departure := find_departure(departures, departure_id)) is None:
        msg = f"Departure {departure_id} not found"
        raise ServiceValidationError(msg)
    departures.remove(departure)


def _apply_charging_times(departure: dict[str, Any], data: Mapping[str, Any]) -> None:
    """Set or drop the preferred charging window to match the charging option."""
    times = dict(departure.get("preferredChargingTimes") or {})
    for attr, key in ((ATTR_CHARGING_START, "start"), (ATTR_CHARGING_END, "end")):
        if attr in data:
            times[key] = format_time(data[attr])

    if departure.get("chargingOption") != CHARGING_OPTIONS[CHARGING_PREFERRED_TIMES]:
        if ATTR_CHARGING_START in data or ATTR_CHARGING_END in data:
            msg = (
                "A charging start or end can only be set "
                f"with charging '{CHARGING_PREFERRED_TIMES}'"
            )
            raise ServiceValidationError(msg)
        # The vehicle keeps no window for other charging options.
        departure.pop("preferredChargingTimes", None)
        return

    if not (times.get("start") and times.get("end")):
        msg = f"Charging '{CHARGING_PREFERRED_TIMES}' needs a charging start and end"
        raise ServiceValidationError(msg)
    departure["preferredChargingTimes"] = {
        "start": times["start"],
        "end": times["end"],
    }


def _departures_vehicle(vehicle: PorscheVehicle) -> PorscheVehicle:
    """Return the vehicle if it supports editing departure timers."""
    if not (has_departures(vehicle) and vehicle.has_remote_services):
        msg = f"{vehicle.data.get('name', vehicle.vin)} has no departure timers"
        raise ServiceValidationError(msg)
    return vehicle


def setup_services(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
) -> None:
    """Register the Porsche Connect service actions."""
    coordinator: PorscheConnectDataUpdateCoordinator = hass.data[DOMAIN][
        config_entry.entry_id
    ]

    async def climatisation_start(service_call: ServiceCall) -> None:
        """Start climatisation."""
        temperature: float = service_call.data.get(ATTR_TEMPERATURE)
        front_left: bool = service_call.data.get(ATTR_FRONT_LEFT)
        front_right: bool = service_call.data.get(ATTR_FRONT_RIGHT)
        rear_left: bool = service_call.data.get(ATTR_REAR_LEFT)
        rear_right: bool = service_call.data.get(ATTR_REAR_RIGHT)

        LOGGER.debug(
            "Starting climatisation: %s, %s, %s, %s, %s",
            temperature,
            front_left,
            front_right,
            rear_left,
            rear_right,
        )
        vehicle = get_vehicle(service_call.data)
        try:
            await vehicle.remote_services.climatise_on(
                target_temperature=293.15
                if temperature is None
                else temperature + 273.15,
                front_left=front_left or False,
                front_right=front_right or False,
                rear_left=rear_left or False,
                rear_right=rear_right or False,
            )
            coordinator.async_set_updated_data(vehicle.data)
        except PorscheExceptionError as ex:
            raise HomeAssistantError(ex) from ex

    hass.services.async_register(
        DOMAIN,
        SERVICE_CLIMATISATION_START,
        climatisation_start,
        schema=SERVICE_CLIMATISATION_START_SCHEMA,
    )

    async def set_departure(service_call: ServiceCall) -> ServiceResponse:
        """Add a departure timer, or change one."""
        vehicle = _departures_vehicle(get_vehicle(service_call.data))
        departure_id = await async_edit_departures(
            coordinator,
            vehicle,
            lambda departures: apply_departure_changes(departures, service_call.data),
        )
        return {ATTR_DEPARTURE_ID: departure_id}

    async def remove_departure(service_call: ServiceCall) -> None:
        """Remove a departure timer."""
        vehicle = _departures_vehicle(get_vehicle(service_call.data))
        await async_edit_departures(
            coordinator,
            vehicle,
            lambda departures: remove_departure_from(
                departures, service_call.data[ATTR_DEPARTURE_ID]
            ),
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_DEPARTURE,
        set_departure,
        schema=SERVICE_SET_DEPARTURE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REMOVE_DEPARTURE,
        remove_departure,
        schema=SERVICE_REMOVE_DEPARTURE_SCHEMA,
    )

    def get_vehicle(service_call_data: Mapping) -> PorscheVehicle:
        """Get vehicle from service_call data."""
        device_registry = dr.async_get(hass)
        device_id = service_call_data[ATTR_VEHICLE]
        device_entry = device_registry.async_get(device_id)

        if device_entry is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_device_id",
                translation_placeholders={"device_id": device_id},
            )

        for vehicle in coordinator.vehicles:
            if (DOMAIN, vehicle.vin) in device_entry.identifiers:
                return vehicle

        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="no_config_entry_for_device",
            translation_placeholders={"device_id": device_entry.name or device_id},
        )
