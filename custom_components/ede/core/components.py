"""Stable ownership vocabulary shared by publication and diagnostics."""

from enum import StrEnum


class Component(StrEnum):
    SOURCE_MANAGER = "source_manager"
    RULE_MANAGER = "rule_manager"
    HEALTH_MONITOR = "health_monitor"
    INCIDENT_MANAGER = "incident_manager"
    EXECUTION_MANAGER = "execution_manager"
    SYSTEM = "system"

    @property
    def short_name(self) -> str:
        return _SHORT_NAMES[self]

    @property
    def entity_prefix(self) -> str:
        return f"ede_{self.short_name.lower()}_"


_SHORT_NAMES = {
    Component.SOURCE_MANAGER: "SM",
    Component.RULE_MANAGER: "RM",
    Component.HEALTH_MONITOR: "HM",
    Component.INCIDENT_MANAGER: "IM",
    Component.EXECUTION_MANAGER: "EM",
    Component.SYSTEM: "SYS",
}
