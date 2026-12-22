"""Environment settings shared by the CLI and Lambda."""

import os


def get_entry_authors_enabled() -> bool:
    """Read whether to emit body-level authors."""
    value = os.environ.get("DID_ENTRY_AUTHORS_ENABLED", "true").strip().lower()

    if value not in {"true", "false"}:
        raise ValueError("DID_ENTRY_AUTHORS_ENABLED must be 'true' or 'false'")

    return value == "true"
