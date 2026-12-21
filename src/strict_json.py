"""Reject ambiguous objects at JSON trust boundaries."""


class DuplicateKeyError(ValueError):
    """Multiple names decode to the same key in one object."""


def unique_object(pairs):
    """Use with object_pairs_hook so nested duplicates survive until checked."""
    result = {}
    for key, value in pairs:
        if key in result:
            # Avoid echoing untrusted keys in diagnostics.
            raise DuplicateKeyError("Duplicate JSON key")
        result[key] = value
    return result
