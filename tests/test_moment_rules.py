"""可选的四条时刻规则走真实 ingest 与内存存储。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from perceptkit import IngestContext, PerceptionKit
from perceptkit.conformance import InMemoryStorage
from perceptkit.rules.defaults import default_moment_definitions, default_wake_definitions


NOW = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)


def _kit(*, include_defaults=False):
    storage = InMemoryStorage()
    rules = default_moment_definitions("rokku.perception")
    if include_defaults:
        rules += default_wake_definitions("rokku.perception")
    return PerceptionKit(storage=storage, definitions=rules)


def _observation(signal, value, at, eid):
    return {
        "signal": signal, "signal_schema_version": 1,
        "occurred_at": at.isoformat(), "availability": "observed",
        "timezone": "UTC", "source_event_id": eid, "value": value,
    }


def _ingest(kit, rid, *observations, now=NOW):
    outcome = kit.ingest({
        "schema_version": 1, "report_id": rid, "producer": "ios",
        "observations": list(observations),
    }, context=IngestContext("u", now))
    assert not outcome.rejected, outcome.rejected
    return outcome.events


def _sleep(i, hours_ago):
    end = NOW - timedelta(hours=hours_ago)
    start = end - timedelta(minutes=10)
    return _observation("health_sleep", {
        "stage": "core", "duration_minutes": 10,
        "start_at": start.isoformat(), "end_at": end.isoformat(),
    }, end, f"sleep-{i}")


def test_sleep_batch_fires_once_for_fresh_fragment_in_report_order():
    kit = _kit()
    samples = list(reversed([_sleep(i, 8 - i * (7 + 5 / 6) / 29)
                             for i in range(30)]))
    events = _ingest(kit, "sleep-batch", *samples)
    assert len(events) == 1
    assert events[0].type == "sleep_ended"
    assert NOW - events[0].occurred_at <= timedelta(hours=4)
    assert events[0].occurred_at.isoformat() == samples[0]["occurred_at"]
    assert events[0].current == events[0].occurred_at.isoformat()


def test_old_sleep_batch_fires_nothing():
    kit = _kit()
    samples = [_sleep(i, 8 - i * 3 / 29) for i in range(30)]
    assert _ingest(kit, "old-sleep", *samples) == []


def test_presence_emits_old_and_new_rules_with_absence_in_current():
    kit = _kit(include_defaults=True)
    at = NOW - timedelta(seconds=5)
    events = _ingest(kit, "presence", _observation("presence_recovery", {
        "recovered_at": at.isoformat(), "absence_seconds": 12000,
        "absence_quality": "measured", "evidence": "app_entered_foreground",
    }, at, "presence-1"))
    assert {e.type for e in events} == {"back_after_absence", "unlock_after_absence"}
    new = next(e for e in events if e.type == "back_after_absence")
    assert new.current == 12000
    assert new.to_dict()["field"] == "absence_seconds"
    assert next(e for e in events if e.type == "unlock_after_absence").current is None


def test_city_change_requires_previous_and_cools_down():
    kit = _kit()
    def city(name, minute):
        at = NOW + timedelta(minutes=minute)
        return _ingest(kit, f"city-{minute}", _observation("location_city", {
            "locality": name, "country_code": "CN",
        }, at, f"city-{minute}"), now=at)

    assert city("A", 0) == []
    changed = city("B", 1)
    assert len(changed) == 1 and changed[0].type == "city_changed"
    assert (changed[0].previous, changed[0].current) == ("A", "B")
    assert city("A", 2) == []


def test_workout_only_fires_when_recent():
    kit = _kit()
    def workout(eid, hours_ago):
        end = NOW - timedelta(hours=hours_ago)
        return _ingest(kit, eid, _observation("health_workout", {
            "workout_type": "running", "duration_minutes": 30,
            "start_at": (end - timedelta(minutes=30)).isoformat(),
            "end_at": end.isoformat(),
        }, end, eid))

    assert workout("old", 3) == []
    fresh = workout("fresh", 1)
    assert len(fresh) == 1 and fresh[0].type == "workout_ended"
    assert fresh[0].current == "running"
