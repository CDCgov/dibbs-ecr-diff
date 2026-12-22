import pytest
from core.settings import get_entry_authors_enabled


def test_entry_authors_default_to_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DID_ENTRY_AUTHORS_ENABLED", raising=False)

    assert get_entry_authors_enabled() is True


@pytest.mark.parametrize(
    ("setting", "expected"),
    [("true", True), ("false", False), (" TrUe\t", True), (" FaLsE ", False)],
)
def test_entry_authors_setting_parses_boolean_values(
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    expected: bool,
) -> None:
    monkeypatch.setenv("DID_ENTRY_AUTHORS_ENABLED", setting)

    assert get_entry_authors_enabled() is expected


@pytest.mark.parametrize("setting", ["", "yes", "1", "disabled"])
def test_entry_authors_setting_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
) -> None:
    monkeypatch.setenv("DID_ENTRY_AUTHORS_ENABLED", setting)

    with pytest.raises(
        ValueError, match="DID_ENTRY_AUTHORS_ENABLED must be 'true' or 'false'"
    ):
        get_entry_authors_enabled()
