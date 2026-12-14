"""Independently tracked EDE component releases."""

# Version tracking begins with this readout; these are not historical release numbers.
INTEGRATION_LAYER_VERSION = "1.1.0"
MAPPING_LAYER_VERSION = "1.1.0"
FAULT_SIMULATOR_VERSION = "1.0.0"


def dashboard_versions(manifest_version: object) -> dict[str, str]:
    """Report the package version exactly as loaded by Home Assistant."""
    return {
        "release": manifest_version if isinstance(manifest_version, str) else "",
        "integration_layer": INTEGRATION_LAYER_VERSION,
        "mapping_layer": MAPPING_LAYER_VERSION,
        "fault_simulator": FAULT_SIMULATOR_VERSION,
    }
