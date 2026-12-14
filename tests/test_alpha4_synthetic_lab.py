from custom_components.ede.synthetic_lab import SyntheticLab


def test_synthetic_lab_freeze_failover_total_loss_and_recovery() -> None:
    lab = SyntheticLab()
    assert lab.apply("status")["active_source"] == "lab.primary"
    assert lab.apply("freeze", "primary")["active_source"] == "lab.primary"
    assert lab.apply("advance")["active_source"] == "lab.backup"
    assert not lab.apply("unavailable", "backup")["available"]
    restored = lab.apply("restore_all")
    assert restored["active_source"] == "lab.primary"
    assert restored["available"]
