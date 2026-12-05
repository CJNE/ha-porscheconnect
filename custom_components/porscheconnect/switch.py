"""Support for the Porsche Connect switch entities."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from pyporscheconnectapi.exceptions import PorscheExceptionError
from pyporscheconnectapi.vehicle import PorscheVehicle

from . import (
    PorscheBaseEntity,
    PorscheConnectDataUpdateCoordinator,
)
from .const import DOMAIN
from .departures import (
    CHARGING_OPTION_MANUAL,
    CHARGING_OPTION_OFF,
    PorscheDepartureEntity,
    departure_entities,
)


@dataclass(frozen=True, kw_only=True)
class PorscheSwitchEntityDescription(SwitchEntityDescription):
    """Class describing Porsche Connect switch entities."""

    value_fn: Callable[[PorscheVehicle], bool]
    remote_service_on: Callable[[PorscheVehicle], Coroutine[Any, Any, Any]]
    remote_service_off: Callable[[PorscheVehicle], Coroutine[Any, Any, Any]]
    is_available: Callable[[PorscheVehicle], bool] = lambda _: False


NUMBER_TYPES: list[PorscheSwitchEntityDescription] = [
    PorscheSwitchEntityDescription(
        key="direct_charging",
        translation_key="direct_charging",
        is_available=lambda v: v.has_direct_charge and v.has_remote_services,
        value_fn=lambda v: v.direct_charge_on,
        remote_service_on=lambda v: v.remote_services.direct_charge_on(),
        remote_service_off=lambda v: v.remote_services.direct_charge_off(),
    ),
]


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Porsche switch from config entry."""
    coordinator: PorscheConnectDataUpdateCoordinator = hass.data[DOMAIN][
        config_entry.entry_id
    ]

    entities: list[SwitchEntity] = []
    entity_registry = er.async_get(hass)

    for vehicle in coordinator.vehicles:
        # The climatisation switch was replaced by the climate entity.
        if entity_id := entity_registry.async_get_entity_id(
            "switch", DOMAIN, f"{vehicle.vin}-climatise"
        ):
            entity_registry.async_remove(entity_id)
        entities.extend(
            [
                PorscheSwitch(coordinator, vehicle, description)
                for description in NUMBER_TYPES
                if description.is_available(vehicle)
            ],
        )
    entities.extend(
        departure_entities(
            coordinator,
            [
                PorscheDepartureSwitch,
                PorscheDepartureScheduledChargingSwitch,
                PorscheDepartureClimatisationSwitch,
            ],
        )
    )
    async_add_entities(entities)


class PorscheSwitch(PorscheBaseEntity, SwitchEntity):
    """Representation of Porsche switch."""

    entity_description: PorscheSwitchEntityDescription

    def __init__(
        self,
        coordinator: PorscheConnectDataUpdateCoordinator,
        vehicle: PorscheVehicle,
        description: PorscheSwitchEntityDescription,
    ) -> None:
        """Initialize an Porsche Switch."""
        super().__init__(coordinator, vehicle)
        self.entity_description = description
        self._attr_unique_id = f"{vehicle.vin}-{description.key}"

    @property
    def is_on(self) -> bool:
        """Return the entity value to represent the entity state."""
        return self.entity_description.value_fn(self.vehicle)

    async def async_turn_on(self) -> None:
        """Turn the switch on."""
        try:
            await self.entity_description.remote_service_on(self.vehicle)
        except PorscheExceptionError as ex:
            raise HomeAssistantError(ex) from ex

        self.coordinator.async_update_listeners()

    async def async_turn_off(self) -> None:
        """Turn the switch off."""
        try:
            await self.entity_description.remote_service_off(self.vehicle)
        except PorscheExceptionError as ex:
            raise HomeAssistantError(ex) from ex

        self.coordinator.async_update_listeners()


class PorscheDepartureSwitch(PorscheDepartureEntity, SwitchEntity):
    """Enable or disable a departure timer."""

    def __init__(
        self,
        coordinator: PorscheConnectDataUpdateCoordinator,
        vehicle: PorscheVehicle,
        departure_id: int,
    ) -> None:
        """Initialise the switch."""
        super().__init__(coordinator, vehicle, departure_id, "enabled")

    @property
    def is_on(self) -> bool | None:
        """Return True if the departure timer is enabled."""
        if (departure := self.departure) is None:
            return None
        return departure.get("isEnabled") is True

    async def async_turn_on(self, **_kwargs: object) -> None:
        """Enable the departure timer."""
        await self._async_update({"isEnabled": True})

    async def async_turn_off(self, **_kwargs: object) -> None:
        """Disable the departure timer."""
        await self._async_update({"isEnabled": False})


class PorscheDepartureScheduledChargingSwitch(PorscheDepartureEntity, SwitchEntity):
    """Turn scheduled charging (preferred charging times) on or off."""

    def __init__(
        self,
        coordinator: PorscheConnectDataUpdateCoordinator,
        vehicle: PorscheVehicle,
        departure_id: int,
    ) -> None:
        """Initialise the switch."""
        super().__init__(coordinator, vehicle, departure_id, "scheduled_charging")

    @property
    def is_on(self) -> bool | None:
        """Return True if the departure charges within its preferred times."""
        if (departure := self.departure) is None:
            return None
        return departure.get("chargingOption") == CHARGING_OPTION_MANUAL

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Add the charging window to the departure attributes."""
        attributes = super().extra_state_attributes
        if attributes is not None:
            times = self._charging_times()
            attributes["charging_start"] = times.get("start")
            attributes["charging_end"] = times.get("end")
        return attributes

    async def async_turn_on(self, **_kwargs: object) -> None:
        """Charge within the preferred charging times."""
        times = self._charging_times()
        if not (times.get("start") and times.get("end")):
            msg = (
                f"Set the scheduled charging start and end for departure "
                f"{self.departure_id} before turning scheduled charging on"
            )
            raise HomeAssistantError(msg)
        await self._async_update(
            {
                "chargingOption": CHARGING_OPTION_MANUAL,
                "preferredChargingTimes": times,
            }
        )

    async def async_turn_off(self, **_kwargs: object) -> None:
        """Turn charging off for the departure."""
        # Remember the window so turning back on restores it.
        self._charging_times()
        await self._async_update(
            {"chargingOption": CHARGING_OPTION_OFF, "preferredChargingTimes": None}
        )


class PorscheDepartureClimatisationSwitch(PorscheDepartureEntity, SwitchEntity):
    """Pre-climatise the cabin for a departure.

    The departure uses the vehicle's shared climatisation target temperature;
    the API has no per-departure temperature or seat zones.
    """

    def __init__(
        self,
        coordinator: PorscheConnectDataUpdateCoordinator,
        vehicle: PorscheVehicle,
        departure_id: int,
    ) -> None:
        """Initialise the switch."""
        super().__init__(coordinator, vehicle, departure_id, "climatisation")

    @property
    def is_on(self) -> bool | None:
        """Return True if the departure pre-climatises the cabin."""
        if (departure := self.departure) is None:
            return None
        return departure.get("isClimatizationEnabled") is True

    async def async_turn_on(self, **_kwargs: object) -> None:
        """Enable pre-climatisation for the departure."""
        await self._async_update({"isClimatizationEnabled": True})

    async def async_turn_off(self, **_kwargs: object) -> None:
        """Disable pre-climatisation for the departure."""
        await self._async_update({"isClimatizationEnabled": False})
