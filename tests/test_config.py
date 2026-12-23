import pytest

from src.config import ConfigError, load_config, mask_token

VALID = {
    "DISCORD_TOKEN": "discord-secret-token-abcd",
    "DISCORD_CHANNEL_ID": "123456789012345678",
    "CANVAS_TOKEN": "1234~canvas-secret-wxyz",
}


def test_valid_minimal_config_uses_defaults():
    cfg = load_config(environ=VALID)
    assert cfg.discord_channel_id == 123456789012345678
    assert cfg.discord_guild_id is None
    assert cfg.poll_interval_minutes == 5
    assert cfg.canvas_base_url == "https://mango-cmu.instructure.com"


def test_base_url_normalized():
    cfg = load_config(environ={**VALID, "CANVAS_BASE_URL": "https://mango.cmu.ac.th/api/v1/"})
    assert cfg.canvas_base_url == "https://mango.cmu.ac.th"


def test_missing_values_reported_together():
    with pytest.raises(ConfigError) as exc:
        load_config(environ={})
    msg = str(exc.value)
    for name in ("DISCORD_TOKEN", "CANVAS_TOKEN", "DISCORD_CHANNEL_ID"):
        assert name in msg


@pytest.mark.parametrize("key, value", [("DISCORD_GUILD_ID", "abc"), ("POLL_INTERVAL_MINUTES", "0")])
def test_invalid_ints(key, value):
    with pytest.raises(ConfigError):
        load_config(environ={**VALID, key: value})


def test_secrets_not_in_repr_or_summary():
    cfg = load_config(environ=VALID)
    for text in (repr(cfg), cfg.safe_summary()):
        assert VALID["DISCORD_TOKEN"] not in text
        assert VALID["CANVAS_TOKEN"] not in text


def test_mask_token():
    assert mask_token("") == "<empty>"
    assert mask_token("short") == "****"
    assert mask_token("abcdefghijkl") == "****ijkl"

