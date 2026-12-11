"""Collision names and atomic ownership errors shared by org catalog stores."""

import hashlib

from pydantic import BaseModel


class EntryOwnershipConflict(ValueError):
    pass


def catalog_mutation_fence(entry: BaseModel) -> tuple[str, dict, dict]:
    """Bind a write to the owner and incarnation/revision already authorized.

    Legacy items have neither entry_id nor revision. Their first successful
    mutation assigns an id; every newly created item has a fresh id, so a
    deleted legacy item cannot be replaced underneath an authorized request.
    """
    if not entry.owner_sub:
        raise EntryOwnershipConflict("The catalog entry has no owner.")
    names = {"#owner": "owner_sub", "#entry_id": "entry_id", "#revision": "revision"}
    values = {":owner": entry.owner_sub}
    parts = ["#owner = :owner"]
    if entry.entry_id:
        parts.append("#entry_id = :entry_id")
        values[":entry_id"] = entry.entry_id
    else:
        parts.append("(attribute_not_exists(#entry_id) OR #entry_id = :legacy_entry_id)")
        values[":legacy_entry_id"] = ""
    if entry.revision:
        parts.append("#revision = :revision")
        values[":revision"] = entry.revision
    else:
        parts.append("(attribute_not_exists(#revision) OR #revision = :revision)")
        values[":revision"] = 0
    return " AND ".join(parts), names, values


def owner_slug(base: str, owner_sub: str) -> str:
    suffix = hashlib.sha256(owner_sub.encode("utf-8")).hexdigest()[:16]
    return f"{base[:111]}-{suffix}"
