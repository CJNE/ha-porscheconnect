"""Support for the Porsche Connect time entities (scheduled charging window)."""

from __future__ import annotations

import datetime as dt

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from pyporscheconnectapi.vehicle import PorscheVehicle

from . import PorscheConnectDataUpdateCoordinator
from .const import DOMAIN
from .departures import (
    CHARGING_OPTION_MANUAL,
    PorscheDepartureEntity,
    departure_entities,
    format_time,
    parse_time,
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Porsche time entities from config entry."""
    coordinator: PorscheConnectDataUpdateCoordinator = hass.data[DOMAIN][
        config_entry.entry_id
    ]
    async_add_entities(
        departure_entities(
            coordinator,
            [PorscheChargingStartTime, PorscheChargingEndTime],
        )
    )


class PorscheChargingTime(PorscheDepartureEntity, TimeEntity, RestoreEntity):
    """Start or end of a departure's scheduled charging window.

    While scheduled charging is off the vehicle does not keep the window, so
    a new value is only remembered locally and sent to the vehicle when
    scheduled charging is turned on.
    """

    _field: str

    def __init__(
        self,
        coordinator: PorscheConnectDataUpdateCoordinator,
        vehicle: PorscheVehicle,
        departure_id: int,
    ) -> None:
        """Initialise the time entity."""
        super().__init__(
            coordinator, vehicle, departure_id, f"scheduled_charging_{self._field}"
        )

    async def async_added_to_hass(self) -> None:
        """Seed the remembered window from the last state after a restart."""
        await super().async_added_to_hass()
        key = (self.vin, self.departure_id)
        cache = self.coordinator.departure_charging_times
        if self._field in cache.get(key, {}):
            return
        if (last_state := await self.async_get_last_state()) is None:
            return
        if (value := parse_time(last_state.state)) is not None:
            cache.setdefault(key, {})[self._field] = format_time(value)

    @property
    def native_value(self) -> dt.time | None:
        """Return the scheduled charging start or end."""
        return parse_time(self._charging_times().get(self._field))

    async def async_set_value(self, value: dt.time) -> None:
        """Change the scheduled charging start or end."""
        times = self._charging_times()
        times[self._field] = format_time(value)
        departure = self.departure or {}

        if (
            departure.get("chargingOption") == CHARGING_OPTION_MANUAL
            and times.get("start")
            and times.get("end")
        ):
            await self._async_update({"preferredChargingTimes": times})

        self.coordinator.departure_charging_times[(self.vin, self.departure_id)] = times
        self.async_write_ha_state()


class PorscheChargingStartTime(PorscheChargingTime):
    """Start of the scheduled charging window."""

    _field = "start"


class PorscheChargingEndTime(PorscheChargingTime):
    """End of the scheduled charging window."""

    _field = "end"
