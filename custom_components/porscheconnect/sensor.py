"""Support for the Porsche Connect sensors."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfLength,
    UnitOfPower,
    UnitOfSpeed,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from pyporscheconnectapi.vehicle import PorscheVehicle

from . import DOMAIN as PORSCHE_DOMAIN
from . import (
    PorscheBaseEntity,
    PorscheConnectDataUpdateCoordinator,
)
from .departures import (
    charging_option,
    get_departure,
    get_departures,
    has_departures,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PorscheSensorEntityDescription(SensorEntityDescription):
    """Class describing Porsche Connect sensor entities."""

    measurement_node: str | None = None
    measurement_leaf: str | None = None
    value_fn: Callable[[PorscheVehicle], object] | None = None
    is_available: Callable[[PorscheVehicle], bool] = lambda v: v.has_porsche_connect


SENSOR_TYPES: list[PorscheSensorEntityDescription] = [
    PorscheSensorEntityDescription(
        key="last_updated",
        translation_key="last_updated",
        value_fn=lambda v: v.last_global_update,
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:clock-outline",
    ),
    PorscheSensorEntityDescription(
        key="charging_target",
        translation_key="charging_target",
        measurement_node="CHARGING_SUMMARY",
        measurement_leaf="minSoC",
        device_class=None,
        native_unit_of_measurement=PERCENTAGE,
        state_class=None,
        suggested_display_precision=0,
        icon="mdi:battery-high",
        is_available=lambda v: v.has_electric_drivetrain,
    ),
    PorscheSensorEntityDescription(
        key="charging_status",
        translation_key="charging_status",
        measurement_node="CHARGING_SUMMARY",
        measurement_leaf="status",
        icon="mdi:battery-charging",
        device_class=SensorDeviceClass.ENUM,
        is_available=lambda v: v.has_electric_drivetrain,
    ),
    PorscheSensorEntityDescription(
        key="charging_rate",
        translation_key="charging_rate",
        measurement_node="CHARGING_RATE",
        measurement_leaf="chargingRate-kph",
        icon="mdi:speedometer",
        device_class=SensorDeviceClass.SPEED,
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        is_available=lambda v: v.has_electric_drivetrain,
    ),
    PorscheSensorEntityDescription(
        key="charging_finished",
        translation_key="charging_finished",
        measurement_node="CHARGING_SUMMARY",
        measurement_leaf="targetDateTimeWithOffset",
        icon="mdi:clock-end",
        device_class=SensorDeviceClass.TIMESTAMP,
        is_available=lambda v: v.has_electric_drivetrain,
    ),
    PorscheSensorEntityDescription(
        key="charging_power",
        translation_key="charging_power",
        measurement_node="CHARGING_RATE",
        measurement_leaf="chargingPower",
        icon="mdi:lightning-bolt-circle",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        is_available=lambda v: v.has_electric_drivetrain,
    ),
    PorscheSensorEntityDescription(
        key="remaining_range_electric",
        translation_key="remaining_range_electric",
        measurement_node="E_RANGE",
        measurement_leaf="kilometers",
        icon="mdi:gauge",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: v.has_electric_drivetrain,
    ),
    PorscheSensorEntityDescription(
        key="state_of_charge",
        translation_key="state_of_charge",
        measurement_node="BATTERY_LEVEL",
        measurement_leaf="percent",
        icon="mdi:battery-medium",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: v.has_electric_drivetrain,
    ),
    PorscheSensorEntityDescription(
        key="mileage",
        translation_key="mileage",
        measurement_node="MILEAGE",
        measurement_leaf="kilometers",
        icon="mdi:counter",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=0,
    ),
    PorscheSensorEntityDescription(
        key="remaining_range",
        translation_key="remaining_range",
        measurement_node="RANGE",
        measurement_leaf="kilometers",
        icon="mdi:gas-station",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: v.has_ice_drivetrain,
    ),
    PorscheSensorEntityDescription(
        key="fuel_level",
        translation_key="fuel_level",
        measurement_node="FUEL_LEVEL",
        measurement_leaf="percent",
        icon="mdi:gas-station",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: v.has_ice_drivetrain,
    ),
    # --- Identification ---
    PorscheSensorEntityDescription(
        key="vin",
        translation_key="vin",
        value_fn=lambda v: v.vin,
        icon="mdi:identifier",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    PorscheSensorEntityDescription(
        key="model_year",
        translation_key="model_year",
        value_fn=lambda v: v.model_year,
        icon="mdi:calendar",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    # --- Entretien principal ---
    PorscheSensorEntityDescription(
        key="main_service_range",
        translation_key="main_service_range",
        measurement_node="MAIN_SERVICE_RANGE",
        measurement_leaf="kilometers",
        icon="mdi:wrench-clock",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: "MAIN_SERVICE_RANGE" in v.data,
    ),
    PorscheSensorEntityDescription(
        key="main_service_time",
        translation_key="main_service_time",
        measurement_node="MAIN_SERVICE_TIME",
        measurement_leaf="days",
        icon="mdi:wrench-clock",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: "MAIN_SERVICE_TIME" in v.data,
    ),
    # --- Vidange ---
    PorscheSensorEntityDescription(
        key="oil_service_range",
        translation_key="oil_service_range",
        measurement_node="OIL_SERVICE_RANGE",
        measurement_leaf="kilometers",
        icon="mdi:oil",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: "OIL_SERVICE_RANGE" in v.data,
    ),
    PorscheSensorEntityDescription(
        key="oil_service_time",
        translation_key="oil_service_time",
        measurement_node="OIL_SERVICE_TIME",
        measurement_leaf="days",
        icon="mdi:oil",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: "OIL_SERVICE_TIME" in v.data,
    ),
    # --- Entretien intermediaire ---
    PorscheSensorEntityDescription(
        key="intermediate_service_range",
        translation_key="intermediate_service_range",
        measurement_node="INTERMEDIATE_SERVICE_RANGE",
        measurement_leaf="kilometers",
        icon="mdi:wrench-outline",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: "INTERMEDIATE_SERVICE_RANGE" in v.data,
    ),
    PorscheSensorEntityDescription(
        key="intermediate_service_time",
        translation_key="intermediate_service_time",
        measurement_node="INTERMEDIATE_SERVICE_TIME",
        measurement_leaf="days",
        icon="mdi:wrench-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: "INTERMEDIATE_SERVICE_TIME" in v.data,
    ),
    PorscheSensorEntityDescription(
        key="oil_level",
        translation_key="oil_level",
        measurement_node="OIL_LEVEL_CURRENT",
        measurement_leaf="percent",
        icon="mdi:oil-level",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        is_available=lambda v: "OIL_LEVEL_CURRENT" in v.data,
    ),
]


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensors from config entry."""
    coordinator: PorscheConnectDataUpdateCoordinator = hass.data[PORSCHE_DOMAIN][
        config_entry.entry_id
    ]

    entities = [
        PorscheSensor(coordinator, vehicle, description)
        for vehicle in coordinator.vehicles
        for description in SENSOR_TYPES
        if description.is_available(vehicle)
    ]

    async_add_entities(entities)
    _setup_departure_sensors(hass, config_entry, coordinator, async_add_entities)


def _departure_unique_id(vin: str, departure_id: int) -> str:
    return f"{vin}-departure_{departure_id}"


def _setup_departure_sensors(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    coordinator: PorscheConnectDataUpdateCoordinator,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Keep one sensor per departure timer, as departures come and go."""
    known: dict[str, set[int]] = {}

    @callback
    def _sync_departures() -> None:
        registry = er.async_get(hass)
        new_entities: list[PorscheDepartureSensor] = []
        for vehicle in coordinator.vehicles:
            if not has_departures(vehicle):
                continue
            ids = {d["id"] for d in get_departures(vehicle) if d.get("id") is not None}
            seen = known.get(vehicle.vin, set())
            new_entities.extend(
                PorscheDepartureSensor(coordinator, vehicle, departure_id)
                for departure_id in sorted(ids - seen)
            )
            for departure_id in seen - ids:
                if entity_id := registry.async_get_entity_id(
                    "sensor",
                    PORSCHE_DOMAIN,
                    _departure_unique_id(vehicle.vin, departure_id),
                ):
                    registry.async_remove(entity_id)
            known[vehicle.vin] = ids
        if new_entities:
            async_add_entities(new_entities)

    _sync_departures()
    config_entry.async_on_unload(coordinator.async_add_listener(_sync_departures))


class PorscheSensor(PorscheBaseEntity, SensorEntity):
    """Representation of a Porsche sensor."""

    entity_description: PorscheSensorEntityDescription

    def __init__(
        self,
        coordinator: PorscheConnectDataUpdateCoordinator,
        vehicle: PorscheVehicle,
        description: PorscheSensorEntityDescription,
    ) -> None:
        """Initialize of the sensor."""
        super().__init__(coordinator, vehicle)

        self.entity_description = description
        self._attr_unique_id = f"{vehicle.data['name']}-{description.key}"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if self.entity_description.value_fn:
            state = self.entity_description.value_fn(self.vehicle)
        else:
            state = self.coordinator.get_vechicle_data_leaf(
                self.vehicle,
                self.entity_description.measurement_node,
                self.entity_description.measurement_leaf,
            )

        if type(state) is str and self.entity_description.key != "vin":
            state = state.lower()

        _LOGGER.debug(
            "Updating sensor '%s' of %s with state '%s'",
            self.entity_description.key,
            self.vehicle.data["name"],
            state,
        )

        self._attr_native_value = state
        super()._handle_coordinator_update()


class PorscheDepartureSensor(PorscheBaseEntity, SensorEntity):
    """Next departure time of a departure timer, with its settings."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "departure"

    def __init__(
        self,
        coordinator: PorscheConnectDataUpdateCoordinator,
        vehicle: PorscheVehicle,
        departure_id: int,
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, vehicle)
        self.departure_id = departure_id
        self._attr_unique_id = _departure_unique_id(vehicle.vin, departure_id)
        self._attr_translation_placeholders = {"departure": str(departure_id)}

    @property
    def available(self) -> bool:
        """Return True while the departure exists on the vehicle."""
        return (
            super().available
            and get_departure(self.vehicle, self.departure_id) is not None
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Read the departure from the vehicle data."""
        departure = get_departure(self.vehicle, self.departure_id) or {}
        trigger = departure.get("triggerDateTimeWithOffset")
        self._attr_native_value = dt_util.parse_datetime(trigger) if trigger else None
        self._attr_extra_state_attributes = _departure_attributes(
            self.departure_id, departure
        )
        super()._handle_coordinator_update()


def _departure_attributes(departure_id: int, departure: dict) -> dict[str, Any]:
    times = departure.get("preferredChargingTimes") or {}
    return {
        "departure_id": departure_id,
        "enabled": departure.get("isEnabled") is True,
        "repeat_on": [day.lower() for day in departure.get("repeatOn") or []],
        "charging": charging_option(departure),
        "charging_start": times.get("start"),
        "charging_end": times.get("end"),
        "climatisation": departure.get("isClimatizationEnabled") is True,
    }
