"""Generic scoped consumer snapshots retain evidence but never restore stale values."""

from datetime import timedelta

import pytest

from custom_components.ede.core.assurance import Assurance
from custom_components.ede.core.consumer import (
    CONSUMER_API_VERSION,
    ConsumerSnapshot,
    project_consumer_reading,
)
from custom_components.ede.core.history import SQLiteHistory
from custom_components.ede.core.normalization import SourceReport
from custom_components.ede.core.reliability import Evidence
from tests.unit.test_assurance import LOGICAL, PRIMARY, at, configuration


def test_consumer_projection_withholds_and_preserves_evidence_timestamps() -> None:
    store = SQLiteHistory(":memory:")
    conf = configuration()
    try:
        a = Assurance(conf, store, at(0))
        unknown = project_consumer_reading(a.result(LOGICAL), at(0))
        assert unknown.value is None and unknown.eligible_at(at(0)) is None
        a.report(PRIMARY, SourceReport(22, "\u00b0C", at(1)), evidence=Evidence.PROVIDER)
        a.report(PRIMARY, SourceReport(22, "\u00b0C", at(2)), evidence=Evidence.PROVIDER)
        a.advance(at(2))
        row = project_consumer_reading(a.result(LOGICAL), at(2))
        assert row.value == 22 and row.eligible_at(at(2)) == 22
        assert row.received_at == at(2) and row.observed_at == at(2)
        assert row.source_entity == "sensor.synthetic_primary"
        assert row.valid_until is not None
        assert row.eligible_at(row.valid_until) is None
        assert row.eligible_at(at(2) - timedelta(seconds=1)) is None
        stale = project_consumer_reading(a.result(LOGICAL), row.valid_until)
        assert stale.value is None and stale.observed_at == row.observed_at
        snap = ConsumerSnapshot(CONSUMER_API_VERSION, "test", conf.revision, at(2), (row,))
        assert snap.reading(LOGICAL) is row
        with pytest.raises(KeyError):
            snap.reading("custom.unknown")
    finally:
        store.close()
