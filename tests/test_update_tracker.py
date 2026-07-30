import json
import os
from datetime import date, timedelta

import update_tracker


# ------------------------- prune_backups() -------------------------

def _touch_backup(folder, base, days_old):
    d = (date.today() - timedelta(days=days_old)).isoformat()
    path = os.path.join(folder, f"{base}.bak_{d}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("x")
    return path


def test_prune_backups_noop_when_none_exist(tmp_path):
    master = tmp_path / "master_tracker.csv"
    master.write_text("header\n", encoding="utf-8")
    deleted = update_tracker.prune_backups(str(master), retention_days=14)
    assert deleted == 0


def test_prune_backups_keeps_recent_deletes_old(tmp_path):
    master = tmp_path / "master_tracker.csv"
    master.write_text("header\n", encoding="utf-8")
    recent = _touch_backup(str(tmp_path), "master_tracker.csv", days_old=5)
    old = _touch_backup(str(tmp_path), "master_tracker.csv", days_old=20)

    deleted = update_tracker.prune_backups(str(master), retention_days=14)

    assert deleted == 1
    assert os.path.exists(recent)
    assert not os.path.exists(old)


def test_prune_backups_boundary_14_days_is_kept(tmp_path):
    """A backup exactly at the retention boundary (14 days old) must NOT be
    deleted — only backups STRICTLY OLDER than the cutoff are pruned."""
    master = tmp_path / "master_tracker.csv"
    master.write_text("header\n", encoding="utf-8")
    boundary = _touch_backup(str(tmp_path), "master_tracker.csv", days_old=14)
    just_over = _touch_backup(str(tmp_path), "master_tracker.csv", days_old=15)

    deleted = update_tracker.prune_backups(str(master), retention_days=14)

    assert os.path.exists(boundary), "exactly-14-days-old backup should be kept"
    assert not os.path.exists(just_over)
    assert deleted == 1


def test_prune_backups_ignores_unrelated_files(tmp_path):
    master = tmp_path / "master_tracker.csv"
    master.write_text("header\n", encoding="utf-8")
    unrelated = tmp_path / "other_file.bak_2020-01-01"
    unrelated.write_text("x", encoding="utf-8")

    update_tracker.prune_backups(str(master), retention_days=14)

    assert unrelated.exists(), "prune_backups must only touch this master's own backups"


# ------------------------- load_config() / master fallback -------------------------

def test_load_config_missing_file_returns_empty_dict(tmp_path, monkeypatch):
    monkeypatch.setattr(update_tracker, "CONFIG_PATH", str(tmp_path / "does_not_exist.json"))
    cfg = update_tracker.load_config()
    assert cfg == {}
    # Regression check: must match the SAME fallback default as app.py/sheet_sync.py.
    assert cfg.get("master", "master_tracker.csv") == "master_tracker.csv"


def test_load_config_reads_master_key(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"master": "my_custom_master.csv"}), encoding="utf-8")
    monkeypatch.setattr(update_tracker, "CONFIG_PATH", str(config_path))
    cfg = update_tracker.load_config()
    assert cfg.get("master", "master_tracker.csv") == "my_custom_master.csv"


def test_load_config_missing_master_key_falls_back(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"hours": 24}), encoding="utf-8")
    monkeypatch.setattr(update_tracker, "CONFIG_PATH", str(config_path))
    cfg = update_tracker.load_config()
    assert cfg.get("master", "master_tracker.csv") == "master_tracker.csv"
