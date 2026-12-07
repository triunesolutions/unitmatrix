"""Reversible soft deletion for detected floor tags."""
from __future__ import annotations

from copy import deepcopy
from typing import Any


def delete_floor_tag(tags: list[dict[str, Any]], tag_id: str,
                     deleted: list[dict[str, Any]],
                     corrections: dict[str, int], *,
                     correction_key: str | None = None,
                     decrement: int = 1) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Archive one occurrence and reduce any group correction by its contribution."""
    return archive_record_delete(tags, tag_id, deleted, corrections,
                                 category="floor", correction_key=correction_key,
                                 decrement=decrement)[:3]


def archive_record_delete(records: list[dict[str, Any]], record_id: str,
                          deleted: list[dict[str, Any]],
                          corrections: dict[str, int], *, category: str,
                          correction_key: str | None = None, decrement: int = 1,
                          matching_state: dict[str, Any] | None = None,
                          batch_id: str | None = None
                          ) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                                     dict[str, int], dict[str, Any] | None]:
    """Archive one active record together with correction and assignment state."""
    index = next((i for i, item in enumerate(records)
                 if str(item.get("tag_id", "")) == str(record_id)), None)
    if index is None:
        return records, deleted, corrections, matching_state

    updated_records = list(records)
    item = deepcopy(updated_records.pop(index))
    updated_corrections = dict(corrections)
    had_correction = correction_key is not None and correction_key in corrections
    prior_correction = corrections.get(correction_key) if had_correction else None
    if had_correction:
        updated_corrections[correction_key] = max(
            0, int(prior_correction) - max(0, int(decrement)))
    archive_entry = {
        "tag": item,
        "category": category,
        "correction_key": correction_key,
        "had_correction": had_correction,
        "prior_correction": prior_correction,
        "matching_state": deepcopy(matching_state),
    }
    if batch_id is not None:
        archive_entry["batch_id"] = batch_id
    return updated_records, [*deleted, archive_entry], updated_corrections, matching_state


def archive_record_batch(records: list[dict[str, Any]], record_ids: list[str],
                         deleted: list[dict[str, Any]], corrections: dict[str, int], *,
                         category: str, correction_keys: dict[str, str], batch_id: str,
                         matching_state: dict[str, Any] | None = None
                         ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Archive selected records from one workflow as one reversible deletion batch."""
    active, archive, updated_corrections = list(records), list(deleted), dict(corrections)
    seen: set[str] = set()
    for record_id in record_ids:
        record_id = str(record_id)
        if record_id in seen:
            continue
        seen.add(record_id)
        active, archive, updated_corrections, _ = archive_record_delete(
            active, record_id, archive, updated_corrections, category=category,
            correction_key=correction_keys.get(record_id), matching_state=matching_state,
            batch_id=batch_id)
    return active, archive, updated_corrections


def undo_floor_tag_delete(tags: list[dict[str, Any]],
                          deleted: list[dict[str, Any]],
                          corrections: dict[str, int]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Restore the most recently deleted occurrence and its previous correction."""
    active, archive, updated_corrections, _matching_state = restore_record_delete(
        tags, deleted, corrections)
    return active, archive, updated_corrections


def restore_record_delete(records: list[dict[str, Any]],
                          deleted: list[dict[str, Any]],
                          corrections: dict[str, int]
                          ) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                                     dict[str, int], dict[str, Any] | None]:
    """Restore the latest deleted record and its associated editable state."""
    if not deleted:
        return records, deleted, corrections, None
    updated_archive = list(deleted)
    entry = updated_archive.pop()
    restored = deepcopy(entry["tag"])
    updated_records = list(records)
    if not any(str(item.get("tag_id", "")) == str(restored.get("tag_id", ""))
               for item in updated_records):
        updated_records.append(restored)
    updated_corrections = dict(corrections)
    key = entry.get("correction_key")
    if key is not None:
        if entry.get("had_correction"):
            updated_corrections[key] = int(entry["prior_correction"])
        else:
            updated_corrections.pop(key, None)
    return updated_records, updated_archive, updated_corrections, deepcopy(
        entry.get("matching_state"))
