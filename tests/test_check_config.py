import check_config


# ------------------------- check_script() -------------------------

def test_check_script_all_keys_present_no_problems():
    cfg = {"master": "master_tracker.csv"}
    problems = check_config.check_script("update_tracker.py", cfg)
    assert problems == []


def test_check_script_missing_key_reported():
    cfg = {}
    problems = check_config.check_script("update_tracker.py", cfg)
    assert len(problems) == 1
    assert "master" in problems[0]
    assert "update_tracker.py" in problems[0]


def test_check_script_scraper_missing_several_keys():
    cfg = {"keywords": ["AI Engineer"]}  # only 1 of 7 required keys present
    problems = check_config.check_script("nvoids_scraper.py", cfg)
    missing = {"hours", "workers", "delay", "skip_extra", "hotlist", "cache_file"}
    assert len(problems) == len(missing)
    for key in missing:
        assert any(key in p for p in problems)


def test_check_script_without_env_requirement_ignores_env(monkeypatch):
    # update_tracker.py never touches .env — a missing .env must not show up here.
    monkeypatch.setattr(check_config, "ENV_PATH", "/definitely/does/not/exist/.env")
    cfg = {"master": "master_tracker.csv"}
    problems = check_config.check_script("update_tracker.py", cfg)
    assert problems == []


# ------------------------- check_env_setup() -------------------------

def test_check_env_setup_missing_file_gives_setup_instructions(monkeypatch, tmp_path):
    fake_env = tmp_path / "nowhere" / ".env"
    monkeypatch.setattr(check_config, "ENV_PATH", str(fake_env))
    problems = check_config.check_env_setup()
    assert any("No .env file found" in p for p in problems)
    assert any("First-time setup" in p for p in problems)


def test_check_env_setup_missing_key_reported(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("WEBHOOK_URL=https://example.com/exec\n", encoding="utf-8")
    monkeypatch.setattr(check_config, "ENV_PATH", str(env_file))
    problems = check_config.check_env_setup()
    assert len(problems) == 1
    assert "WEBHOOK_TOKEN" in problems[0]


def test_check_env_setup_empty_value_treated_as_missing(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("WEBHOOK_URL=https://example.com/exec\nWEBHOOK_TOKEN=\n", encoding="utf-8")
    monkeypatch.setattr(check_config, "ENV_PATH", str(env_file))
    problems = check_config.check_env_setup()
    assert len(problems) == 1
    assert "WEBHOOK_TOKEN" in problems[0]


def test_check_env_setup_all_present_no_problems(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "WEBHOOK_URL=https://example.com/exec\nWEBHOOK_TOKEN=abc123\n", encoding="utf-8"
    )
    monkeypatch.setattr(check_config, "ENV_PATH", str(env_file))
    assert check_config.check_env_setup() == []


def test_check_env_setup_never_prints_the_actual_token_value(monkeypatch, tmp_path, capsys):
    """check_config.py must never leak the secret value into its output."""
    env_file = tmp_path / ".env"
    secret = "fake-test-token-not-a-real-secret-12345"  # never a live value
    env_file.write_text(f"WEBHOOK_URL=https://example.com/exec\nWEBHOOK_TOKEN={secret}\n",
                        encoding="utf-8")
    monkeypatch.setattr(check_config, "ENV_PATH", str(env_file))
    problems = check_config.check_env_setup()
    assert problems == []
    assert secret not in capsys.readouterr().out
