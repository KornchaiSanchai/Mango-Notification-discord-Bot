"""Persistent bot state stored in ``data/state.json``.

Tracks:
* ``seen_notification_ids`` - activity-stream item IDs already handled
* ``sent_reminder_keys``    - ``"<assignment_id>:<threshold>h"`` reminders already sent

Writes are atomic (temp file + ``os.replace``) and each list is bounded to the
most recent ``max_items`` entries.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

log = logging.getLogger(__name__)

DEFAULT_MAX_ITEMS = 500
REMINDER_THRESHOLDS_HOURS: tuple[int, ...] = (24, 3)
STATE_VERSION = 1


def due_thresholds(
    remaining: timedelta, thresholds: Iterable[int] = REMINDER_THRESHOLDS_HOURS
) -> list[int]:
    """Thresholds (in hours, ascending) that ``remaining`` has already crossed."""
    if remaining <= timedelta(0):
        return []
    return sorted(t for t in thresholds if remaining <= timedelta(hours=t))


class StateStore:
    def __init__(self, path: str | Path, *, max_items: int = DEFAULT_MAX_ITEMS) -> None:
        self.path = Path(path)
        self.max_items = max_items
        self.is_first_run = True
        self._seen: list[str] = []
        self._seen_set: set[str] = set()
        self._reminders: list[str] = []
        self._reminder_set: set[str] = set()
        self.load()

    # ------------------------------------------------------------------ io
    def load(self) -> None:
        if not self.path.exists():
            self.is_first_run = True
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("state root must be an object")
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            backup = self.path.with_name(self.path.name + ".corrupt")
            log.error("State file %s is unreadable (%s); backing up to %s", self.path, exc, backup)
            try:
                os.replace(self.path, backup)
            except OSError:
                log.exception("Could not back up corrupt state file")
            self.is_first_run = True
            return

        self._seen = [str(x) for x in raw.get("seen_notification_ids", [])][-self.max_items:]
        self._seen_set = set(self._seen)
        self._reminders = [str(x) for x in raw.get("sent_reminder_keys", [])][-self.max_items:]
        self._reminder_set = set(self._reminders)
        self.is_first_run = False

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": STATE_VERSION,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "seen_notification_ids": self._seen,
            "sent_reminder_keys": self._reminders,
        }
        fd, tmp_name = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self.is_first_run = False

    # ------------------------------------------------------------------ helpers
    def _append_bounded(self, items: list[str], index: set[str], value: str) -> bool:
        if value in index:
            return False
        items.append(value)
        index.add(value)
        while len(items) > self.max_items:
            index.discard(items.pop(0))
        return True

    # ------------------------------------------------------------------ notifications
    @property
    def seen_ids(self) -> list[str]:
        return list(self._seen)

    def has_seen(self, item_id: object) -> bool:
        return str(item_id) in self._seen_set

    def filter_unseen(self, item_ids: Iterable[object]) -> list[str]:
        result: list[str] = []
        for item_id in item_ids:
            key = str(item_id)
            if key not in self._seen_set and key not in result:
                result.append(key)
        return result

    def mark_seen(self, item_ids: Iterable[object]) -> int:
        """Mark IDs as seen; returns how many were newly added."""
        return sum(self._append_bounded(self._seen, self._seen_set, str(i)) for i in item_ids)

    def record_baseline(self, item_ids: Iterable[object]) -> int:
        """First-run: remember current items without notifying, then persist."""
        added = self.mark_seen(item_ids)
        self.save()
        return added

    # ------------------------------------------------------------------ reminders
    @staticmethod
    def reminder_key(assignment_id: object, threshold_hours: int) -> str:
        return f"{assignment_id}:{int(threshold_hours)}h"

    @property
    def sent_reminder_keys(self) -> list[str]:
        return list(self._reminders)

    def has_sent_reminder(self, assignment_id: object, threshold_hours: int) -> bool:
        return self.reminder_key(assignment_id, threshold_hours) in self._reminder_set

    def mark_reminder_sent(self, assignment_id: object, threshold_hours: int) -> bool:
        return self._append_bounded(
            self._reminders, self._reminder_set, self.reminder_key(assignment_id, threshold_hours)
        )

    def pending_reminder(
        self,
        assignment_id: object,
        remaining: timedelta,
        thresholds: Iterable[int] = REMINDER_THRESHOLDS_HOURS,
    ) -> int | None:
        """Return the threshold to remind about now, or ``None``.

        Only the tightest crossed threshold is returned, so an assignment first
        seen with 2h left produces a single "3h" reminder (not 24h + 3h).
        """
        crossed = due_thresholds(remaining, thresholds)
        if not crossed:
            return None
        tightest = crossed[0]
        if self.has_sent_reminder(assignment_id, tightest):
            return None
        return tightest

    def record_reminder(
        self,
        assignment_id: object,
        threshold_hours: int,
        thresholds: Iterable[int] = REMINDER_THRESHOLDS_HOURS,
    ) -> None:
        """Mark ``threshold_hours`` and every looser threshold as sent."""
        for t in thresholds:
            if t >= threshold_hours:
                self.mark_reminder_sent(assignment_id, t)

