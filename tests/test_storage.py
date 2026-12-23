import json
from datetime import timedelta

import pytest

from src.storage import StateStore, due_thresholds


@pytest.fixture
def state_path(tmp_path):
    return tmp_path / "data" / "state.json"


class TestFirstRun:
    def test_missing_file_is_first_run(self, state_path):
        assert StateStore(state_path).is_first_run is True
        assert not state_path.exists()

    def test_baseline_records_without_notifying_and_persists(self, state_path):
        store = StateStore(state_path)
        assert store.record_baseline([1, 2, 3]) == 3
        assert store.is_first_run is False
        assert state_path.exists()

        reloaded = StateStore(state_path)
        assert reloaded.is_first_run is False
        assert all(reloaded.has_seen(i) for i in (1, 2, 3))

    def test_existing_empty_state_is_not_first_run(self, state_path):
        StateStore(state_path).save()
        assert StateStore(state_path).is_first_run is False

    def test_corrupt_file_backed_up_and_treated_as_first_run(self, state_path):
        state_path.parent.mkdir(parents=True)
        state_path.write_text("{not json", encoding="utf-8")
        store = StateStore(state_path)
        assert store.is_first_run is True
        assert state_path.with_name("state.json.corrupt").exists()


class TestDeduplication:
    def test_mark_and_has_seen(self, state_path):
        store = StateStore(state_path)
        assert store.mark_seen([10, "11"]) == 2
        assert store.has_seen("10") and store.has_seen(11)
        assert not store.has_seen(12)

    def test_duplicates_ignored(self, state_path):
        store = StateStore(state_path)
        store.mark_seen([1, 1, "1"])
        assert store.mark_seen([1]) == 0
        assert store.seen_ids == ["1"]

    def test_filter_unseen(self, state_path):
        store = StateStore(state_path)
        store.mark_seen([1, 2])
        assert store.filter_unseen([1, 2, 3, 4, 3]) == ["3", "4"]

    def test_bounded_history_keeps_latest_500(self, state_path):
        store = StateStore(state_path)
        store.mark_seen(range(600))
        assert len(store.seen_ids) == 500
        assert not store.has_seen(0) and not store.has_seen(99)
        assert store.has_seen(100) and store.has_seen(599)
        store.save()
        assert len(StateStore(state_path).seen_ids) == 500

    def test_bound_applied_on_load(self, state_path):
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps({"seen_notification_ids": list(range(50))}), "utf-8")
        store = StateStore(state_path, max_items=10)
        assert store.seen_ids == [str(i) for i in range(40, 50)]


class TestAtomicSave:
    def test_writes_valid_json_without_temp_leftovers(self, state_path):
        store = StateStore(state_path)
        store.mark_seen([1])
        store.mark_reminder_sent(7, 24)
        store.save()
        data = json.loads(state_path.read_text("utf-8"))
        assert data["seen_notification_ids"] == ["1"]
        assert data["sent_reminder_keys"] == ["7:24h"]
        assert [p.name for p in state_path.parent.iterdir()] == ["state.json"]

    def test_failed_write_keeps_old_file(self, state_path, monkeypatch):
        store = StateStore(state_path)
        store.mark_seen([1])
        store.save()

        def boom(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr("src.storage.os.replace", boom)
        store.mark_seen([2])
        with pytest.raises(OSError):
            store.save()
        assert json.loads(state_path.read_text("utf-8"))["seen_notification_ids"] == ["1"]
        assert [p.name for p in state_path.parent.iterdir()] == ["state.json"]


class TestReminders:
    def test_reminder_key_format(self):
        assert StateStore.reminder_key(123, 24) == "123:24h"
        assert StateStore.reminder_key("quiz-9", 3) == "quiz-9:3h"

    def test_mark_and_persist(self, state_path):
        store = StateStore(state_path)
        assert store.mark_reminder_sent(1, 24) is True
        assert store.mark_reminder_sent(1, 24) is False
        assert store.has_sent_reminder(1, 24)
        assert not store.has_sent_reminder(1, 3)
        store.save()
        assert StateStore(state_path).has_sent_reminder(1, 24)

    @pytest.mark.parametrize(
        "remaining, expected",
        [
            (timedelta(hours=30), []),
            (timedelta(hours=24), [24]),
            (timedelta(hours=10), [24]),
            (timedelta(hours=2), [3, 24]),
            (timedelta(0), []),
            (timedelta(hours=-1), []),
        ],
    )
    def test_due_thresholds(self, remaining, expected):
        assert due_thresholds(remaining) == expected

    def test_each_threshold_fires_once(self, state_path):
        store = StateStore(state_path)
        assert store.pending_reminder(1, timedelta(hours=30)) is None

        assert store.pending_reminder(1, timedelta(hours=20)) == 24
        store.record_reminder(1, 24)
        assert store.pending_reminder(1, timedelta(hours=10)) is None

        assert store.pending_reminder(1, timedelta(hours=2)) == 3
        store.record_reminder(1, 3)
        assert store.pending_reminder(1, timedelta(hours=1)) is None

    def test_late_discovery_sends_only_tightest(self, state_path):
        store = StateStore(state_path)
        assert store.pending_reminder(5, timedelta(hours=2)) == 3
        store.record_reminder(5, 3)
        assert store.has_sent_reminder(5, 24) and store.has_sent_reminder(5, 3)

    def test_overdue_never_reminds(self, state_path):
        assert StateStore(state_path).pending_reminder(1, timedelta(minutes=-1)) is None

    def test_reminders_independent_per_assignment(self, state_path):
        store = StateStore(state_path)
        store.record_reminder(1, 24)
        assert store.pending_reminder(2, timedelta(hours=20)) == 24

