"""Acceptance tests for the adapter's pure publication planning boundary."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.ede.core.configuration import EDEConfiguration, load_configuration
from custom_components.ede.core.contracts import DataType, LogicalInputContract, PublicationOptions
from custom_components.ede.core.errors import ConfigurationError, ContractError
from custom_components.ede.core.normalization import ReportIssue, SourceReport
from custom_components.ede.core.observation import ObservationStatus
from custom_components.ede.core.source_manager import SourceManager
from custom_components.ede.publication import (
    EntityPlatform,
    describe_input,
    prepare_publication,
    project_state,
)

NOW = datetime(2026, 12, 3, tzinfo=UTC)
LOGICAL = "custom.synthetic.value"


def config(
    *,
    logical: dict[str, object] | None = None,
    source: dict[str, object] | None = None,
    fallback: bool = False,
) -> EDEConfiguration:
    definition: dict[str, object] = {
        "identifier": LOGICAL,
        "domain": "custom",
        "display_name": "Synthetic observation",
        "data_type": "text",
        "measurement_semantics": "Synthetic sample",
    } | (logical or {})
    primary: dict[str, object] = {
        "identifier": "mapping.synthetic.primary",
        "logical_input_id": definition["identifier"],
        "physical_source_id": "synthetic.primary",
        "integration_domain": "synthetic",
        "entity_id": "sensor.synthetic_primary",
        "data_type": definition["data_type"],
        "source_unit": definition.get("unit"),
        "measurement_boundary": "synthetic measurement",
        "semantically_verified": True,
        "priority": 1,
        "freshness_seconds": 5,
    } | (source or {})
    mappings = [primary]
    if fallback:
        mappings.append(
            primary
            | {
                "identifier": "mapping.synthetic.secondary",
                "physical_source_id": "synthetic.secondary",
                "entity_id": "sensor.synthetic_secondary",
                "priority": 2,
                "freshness_seconds": 30,
            }
        )
    return load_configuration(
        {
            "schema_version": 1,
            "revision": "synthetic",
            "logical_inputs": [definition],
            "source_mappings": mappings,
        }
    )


@pytest.mark.parametrize(
    ("device_class", "unit"),
    [
        ("temperature", "°F"),
        ("power", "W"),
        ("battery", "%"),
    ],
)
def test_numeric_descriptor_display_metadata(device_class: str, unit: str) -> None:
    configuration = config(
        logical={
            "data_type": "number",
            "unit": unit,
            "measurement_kind": "instantaneous",
            "publication": {
                "display_name": "Synthetic measurement",
                "suggested_entity_id": "sensor.synthetic_resolved",
                "platform": "sensor",
                "device_class": device_class,
                "state_class": "measurement",
                "suggested_display_precision": 2,
                "profile": {"maximum_age_seconds": 8},
            },
        }
    )
    (plan,) = prepare_publication(configuration, "instance")
    assert plan.platform is EntityPlatform.SENSOR
    assert plan.suggested_entity_id == "sensor.synthetic_resolved"
    assert plan.name == "Synthetic measurement"
    assert plan.signature.device_class == device_class
    assert plan.signature.unit == unit
    assert plan.signature.state_class == "measurement"
    assert plan.suggested_display_precision == 2
    assert load_configuration(configuration.to_dict()) == configuration


def test_boolean_false_and_disabled_optional_attributes() -> None:
    configuration = config(
        logical={
            "data_type": "boolean",
            "publication": {
                "platform": "binary_sensor",
                "device_class": "occupancy",
                "diagnostics": False,
            },
        }
    )
    (plan,) = prepare_publication(configuration, "instance")
    assert plan.platform is EntityPlatform.BINARY_SENSOR
    assert plan.signature.device_class == "occupancy"
    manager = SourceManager(configuration)
    manager.ingest("mapping.synthetic.primary", SourceReport("off", None, NOW))
    result = project_state(plan, manager.resolve(LOGICAL, NOW, "publication"))
    assert result.available and result.value is False
    assert result.attributes == (("ede_source", "source_manager"),)
    with pytest.raises(ContractError, match="does not match"):
        project_state(plan, manager.resolve(LOGICAL, NOW))


def test_enum_uses_contract_vocabulary_and_filters_unexpected_and_unknown_values() -> None:
    configuration = config(
        logical={"data_type": "categorical", "allowed_values": ["standing", "sitting"]},
        source={"categorical_mapping": {"SIT": "sitting"}},
    )
    (plan,) = prepare_publication(configuration, "instance")
    assert plan.signature.device_class == "enum"
    assert plan.signature.options == ("sitting", "standing")
    manager = SourceManager(configuration)
    base = SourceReport("SIT", None, NOW)
    manager.ingest("mapping.synthetic.primary", base)
    result = manager.resolve(LOGICAL, NOW, "publication")
    assert project_state(plan, result).value == "sitting"
    later = NOW + timedelta(seconds=1)
    manager.ingest(
        "mapping.synthetic.primary", replace(base, value="UNKNOWN CATEGORY", received_at=later)
    )
    result = manager.resolve(LOGICAL, later, "publication")
    assert result.sources[0].report_issue is ReportIssue.UNEXPECTED_CATEGORY
    assert not project_state(plan, result).available
    later += timedelta(seconds=1)
    manager.ingest(
        "mapping.synthetic.primary",
        replace(
            base,
            value="unknown",
            status=ObservationStatus.UNKNOWN,
            received_at=later,
        ),
    )
    assert not manager.resolve(LOGICAL, later, "publication").available


def test_additive_v1_defaults_and_publication_opt_out() -> None:
    legacy = config()
    (plan,) = prepare_publication(legacy, "instance")
    assert plan.signature.state_class is None
    assert plan.signature.device_class is None
    serialized = legacy.to_dict()
    assert serialized["schema_version"] == 1
    assert load_configuration(serialized) == legacy
    assert (
        prepare_publication(config(logical={"publication": {"enabled": False}}), "instance") == ()
    )
    with pytest.raises(ConfigurationError, match="stable configuration"):
        prepare_publication(legacy, "")


def test_registry_identity_survives_replacement_name_priority_and_restart() -> None:
    first = config()
    (plan,) = prepare_publication(first, "stable-instance")
    edited = config(
        logical={
            "display_name": "A renamed display",
            "publication": {
                "suggested_entity_id": "sensor.synthetic_new_default",
            },
        },
        source={
            "priority": 35,
            "entity_id": "sensor.synthetic_replacement",
            "physical_source_id": "synthetic.replacement",
        },
    )
    (revised,) = prepare_publication(
        edited,
        "stable-instance",
        retained_signatures={plan.unique_id: plan.signature},
        registry_entities={"sensor.synthetic_user_rename": LOGICAL},
    )
    assert revised.unique_id == plan.unique_id
    assert revised.signature == plan.signature
    assert revised.suggested_entity_id != plan.suggested_entity_id
    assert prepare_publication(edited, "stable-instance") == (revised,)
    (separate,) = prepare_publication(edited, "second-instance")
    assert separate.unique_id != plan.unique_id
    manager = SourceManager(edited)
    manager.ingest("mapping.synthetic.primary", SourceReport("still valid", None, NOW))
    result = manager.resolve(LOGICAL, NOW, "publication")
    assert result.selected_source_id == "synthetic.replacement"
    assert project_state(revised, result).value == "still valid"


def test_generated_names_are_unambiguous_and_explicit_collisions_fail() -> None:
    contract = LogicalInputContract(
        "custom.a_b.c", "First", "custom", DataType.TEXT, measurement_semantics="Synthetic"
    )
    first = describe_input(contract, "instance")
    other = describe_input(replace(contract, identifier="custom.a.b_c"), "instance")
    assert first is not None and other is not None
    assert first.suggested_entity_id != other.suggested_entity_id
    assert first.unique_id != other.unique_id
    configuration = config(
        logical={"publication": {"suggested_entity_id": other.suggested_entity_id}}
    )
    with pytest.raises(ConfigurationError, match="collides"):
        prepare_publication(
            configuration,
            "instance",
            registry_entities={
                other.suggested_entity_id: other.logical_input,
            },
        )


@pytest.mark.parametrize(
    "publication",
    [
        {"platform": "select"},
        {"device_class": "temperature"},
        {"suggested_display_precision": 2},
        {"suggested_entity_id": "binary_sensor.synthetic"},
        {"suggested_entity_id": "sensor._synthetic"},
    ],
)
def test_incompatible_text_metadata_is_rejected(publication: dict[str, object]) -> None:
    with pytest.raises(ConfigurationError, match="publication"):
        prepare_publication(config(logical={"publication": publication}), "instance")


@pytest.mark.parametrize(
    ("data_type", "device_class", "unit"),
    [
        ("categorical", "battery", None),
        ("boolean", "made_up", None),
        ("number", "temperature", "W"),
        ("number", "custom", "W"),
    ],
)
def test_device_class_must_match_kind_and_unit(
    data_type: str,
    device_class: str,
    unit: str | None,
) -> None:
    configuration = config(
        logical={
            "data_type": data_type,
            "unit": unit,
            "publication": {"device_class": device_class},
            "allowed_values": ["normal"] if data_type == "categorical" else [],
        }
    )
    with pytest.raises(ConfigurationError, match="device class"):
        prepare_publication(configuration, "instance")


@pytest.mark.parametrize("reserved", ["unavailable", " Unknown ", "x" * 256])
def test_unpublishable_native_states(reserved: str) -> None:
    configuration = config(logical={"data_type": "categorical", "allowed_values": [reserved]})
    with pytest.raises(ConfigurationError, match="enum options"):
        prepare_publication(configuration, "instance")
    plain = config()
    (plan,) = prepare_publication(plain, "instance")
    manager = SourceManager(plain)
    manager.ingest("mapping.synthetic.primary", SourceReport(reserved, None, NOW))
    assert not project_state(plan, manager.resolve(LOGICAL, NOW, "publication")).available


@pytest.mark.parametrize("state_class", ["total", "total_increasing", "measurement"])
def test_counter_publication_refuses_statistics(state_class: str) -> None:
    configuration = config(
        logical={
            "unit": "kWh",
            "data_type": "number",
            "measurement_kind": "accumulated",
            "publication": {"device_class": "energy", "state_class": state_class},
        }
    )
    with pytest.raises(ConfigurationError, match="statistics"):
        prepare_publication(configuration, "instance")


def test_counter_failover_reset_and_replacement_publish_levels_without_statistics() -> None:
    fields: dict[str, object] = {
        "data_type": "number",
        "unit": "kWh",
        "measurement_kind": "resettable_counter",
        "publication": {"device_class": "energy"},
    }
    configuration = config(logical=fields, fallback=True)
    (plan,) = prepare_publication(configuration, "instance")
    assert plan.signature.state_class is None
    manager = SourceManager(configuration)
    manager.ingest("mapping.synthetic.primary", SourceReport(999, "kWh", NOW))
    manager.ingest("mapping.synthetic.secondary", SourceReport(5, "kWh", NOW))
    later = NOW + timedelta(seconds=6)
    assert project_state(plan, manager.resolve(LOGICAL, later, "publication")).value == 5
    later += timedelta(seconds=1)
    manager.ingest("mapping.synthetic.secondary", SourceReport(0, "kWh", later))
    assert project_state(plan, manager.resolve(LOGICAL, later, "publication")).value == 0
    changed = config(logical=fields, source={"entity_id": "sensor.synthetic_meter_replacement"})
    assert prepare_publication(
        changed,
        "instance",
        retained_signatures={
            plan.unique_id: plan.signature,
        },
    ) == (plan,)
    wrong_boundary = config(
        logical=fields, source={"measurement_boundary": "different meter scope"}
    )
    with pytest.raises(ConfigurationError, match="migration"):
        prepare_publication(
            wrong_boundary,
            "instance",
            retained_signatures={
                plan.unique_id: plan.signature,
            },
        )


def test_observed_state_projection_changes_on_equal_value_failover_but_not_each_receipt() -> None:
    configuration = config(fallback=True)
    (plan,) = prepare_publication(configuration, "instance")
    manager = SourceManager(configuration)
    manager.ingest("mapping.synthetic.primary", SourceReport("same", None, NOW))
    manager.ingest("mapping.synthetic.secondary", SourceReport("same", None, NOW))
    first = project_state(plan, manager.resolve(LOGICAL, NOW, "publication"))
    later = NOW + timedelta(seconds=2)
    manager.ingest("mapping.synthetic.primary", SourceReport("same", None, later))
    assert project_state(plan, manager.resolve(LOGICAL, later, "publication")) == first
    later += timedelta(seconds=7)
    selected = project_state(plan, manager.resolve(LOGICAL, later, "publication"))
    assert selected.value == first.value and selected != first
    attrs = dict(selected.attributes)
    assert attrs["active_source"] == "synthetic.secondary" and attrs["fallback_active"] is True
    assert set(attrs) == {
        "ede_source",
        "logical_input",
        "active_source",
        "preferred_source",
        "source_priority",
        "fallback_active",
        "source_quality",
        "selection_reason",
        "observation_scope",
    }


def test_feedback_direct_custom_alias_and_indirect_renamed_dependencies() -> None:
    with pytest.raises(ConfigurationError, match="circular"):
        config(logical={"publication": {"suggested_entity_id": "sensor.synthetic_primary"}})
    configuration = config(source={"depends_on_entities": ["sensor.synthetic_template"]})
    with pytest.raises(ConfigurationError, match="circular"):
        prepare_publication(
            configuration,
            "instance",
            registry_entities={"sensor.synthetic_renamed": LOGICAL},
            external_dependencies={"sensor.synthetic_template": ["sensor.synthetic_renamed"]},
        )
    assert prepare_publication(
        configuration,
        "instance",
        external_dependencies={
            "sensor.synthetic_dashboard": ["sensor.synthetic_template"],
            "sensor.synthetic_template": ["sensor.synthetic_weather"],
        },
    )


def test_incompatible_signature_survives_optout_tombstone() -> None:
    (plan,) = prepare_publication(config(), "instance")
    retained = {plan.unique_id: plan.signature}
    disabled = config(logical={"publication": {"enabled": False}})
    assert prepare_publication(disabled, "instance", retained_signatures=retained) == ()
    with pytest.raises(ConfigurationError, match="migration"):
        prepare_publication(
            config(logical={"data_type": "boolean"}), "instance", retained_signatures=retained
        )
    assert prepare_publication(config(), "instance", retained_signatures=retained) == (plan,)
    bare_document = config().to_dict()
    bare_document["source_mappings"] = []
    assert prepare_publication(
        load_configuration(bare_document), "instance", retained_signatures=retained
    ) == (plan,)


def test_direct_typed_descriptor_opt_out() -> None:
    contract = LogicalInputContract(
        LOGICAL,
        "Synthetic",
        "custom",
        DataType.TEXT,
        measurement_semantics="Example",
        publication=PublicationOptions(enabled=False),
    )
    assert describe_input(contract, "entry") is None
