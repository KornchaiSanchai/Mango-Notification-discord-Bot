from src.bot import is_allowed_channel


def test_only_configured_channel_allowed():
    assert is_allowed_channel(111, 111) is True
    assert is_allowed_channel(222, 111) is False


def test_missing_channel_rejected():
    assert is_allowed_channel(None, 111) is False

