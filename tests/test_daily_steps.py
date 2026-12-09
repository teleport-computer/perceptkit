"""步数日总量规则（rules/daily_steps）—— 从 Rokku 线上搬来，行为逐条钉住。

用例走真实的 ``PerceptionKit.ingest`` + 内存存储，再像宿主一样对 ``outcome.applied``
调 ``emit_daily_totals``。
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from perceptkit import IngestContext, PerceptionKit
from perceptkit.conformance.memory import InMemoryStorage
from perceptkit.manifest import MINIMAL_SIGNALS
from perceptkit.manifest.types import FieldDefinition
from perceptkit.rules.daily_steps import (
    Baseline,
    emit_daily_totals,
    parse_daily_total,
    state_scope,
    steps_daily_total_definition,
)
from perceptkit.rules.types import EventDefinition, Lifecycle

UTC = timezone.utc
TZ = "Asia/Shanghai"
NOW = datetime(2026, 12, 9, 6, 0, tzinfo=UTC)  # 上海 14:00
RULE = steps_daily_total_definition("host.perception")


def _sample(count=10000, *, at=None, tz=TZ, window=True, n=[0], **changes):
    at = at or NOW - timedelta(minutes=1)
    day = at.astimezone(ZoneInfo(tz)).date()
    value = {"step_count": count}
    if window:
        value.update(
            local_date=day.isoformat(),
            window_started_at=datetime.combine(day, time.min, ZoneInfo(tz)).isoformat(),
            window_ended_at=at.isoformat(),
        )
    value.update(changes)
    n[0] += 1
    return {
        "signal": "steps", "signal_schema_version": 1, "occurred_at": at.isoformat(),
        "availability": "observed", "timezone": tz, "value": value,
        "source_event_id": f"step-{n[0]}",
    }


class Host:
    def __init__(self, account_tz=TZ):
        self.storage = InMemoryStorage()
        self.kit = PerceptionKit(storage=self.storage, signals=MINIMAL_SIGNALS)
        self.tz = account_tz
        self.archived = []

    def send(self, *observations, now=NOW):
        outcome = self.kit.ingest(
            {"schema_version": 1, "report_id": observations[0]["source_event_id"], "producer": "ios",
             "observations": list(observations)},
            context=IngestContext("u", now),
        )
        return emit_daily_totals(
            self.storage, outcome.applied, definition=RULE, signal=MINIMAL_SIGNALS["steps"],
            timezone=self.tz, now=now, archive_definition=self._archive,
        )

    def _archive(self, definition):
        # 宿主要把规则存进自己的定义历史档；否则下一次 ingest 认不出这条规则状态的来历。
        self.archived.append(definition)
        self.kit._archive_definition(definition)

    def baseline(self):
        raw = self.storage.get_rule_state(
            subject_id="u", definition_id=RULE.definition_id, scope_key=state_scope(RULE))
        return Baseline.from_state(raw) if raw else None

    def events(self):
        return [e for e in self.storage.list_events(subject_id="u", event_type=RULE.event_type)]


def test_definition_is_rokkus_v1_under_the_hosts_prefix() -> None:
    assert steps_daily_total_definition("rokku.perception") == EventDefinition(
        definition_id="rokku.perception.steps_daily_total",
        version=1,
        signal="steps",
        condition_type="steps_daily_total",
        field_name="step_count",
        event_type="steps_daily_total",
        lifecycle=Lifecycle(scope="forever", fire="every", rearm="never"),
    )
    assert state_scope(RULE) == "forever@v1"
    for bad in ("", "rokku.perception."):
        with pytest.raises(ValueError):
            steps_daily_total_definition(bad)


def test_steps_declares_the_three_optional_window_fields() -> None:
    fields = MINIMAL_SIGNALS["steps"].fields
    assert [f.key for f in fields] == [
        "step_count", "counter_epoch_id", "local_date", "window_started_at", "window_ended_at"]
    assert fields[2:] == tuple(
        FieldDefinition(key=k, value_type="string", privacy_class="sensitive")
        for k in ("local_date", "window_started_at", "window_ended_at"))


def test_first_total_then_only_changes_emit() -> None:
    host = Host()
    base = NOW - timedelta(minutes=5)
    assert len(host.send(_sample(10000, at=base))) == 1
    assert host.send(_sample(10000, at=base + timedelta(seconds=1))) == ()
    assert len(host.send(_sample(9900, at=base + timedelta(seconds=2)))) == 1
    assert len(host.send(_sample(10100, at=base + timedelta(seconds=3)))) == 1
    assert host.baseline().fact.step_count == 10100
    assert host.archived == [RULE] * 4


def test_fact_snapshot_shape() -> None:
    host = Host()
    at = (NOW - timedelta(minutes=5)).replace(microsecond=123456)
    (event_id,) = host.send(_sample(10000, at=at))
    (entry,) = host.events()
    assert entry.event_id == event_id and entry.dedupe_key == event_id
    assert entry.occurred_at == at and entry.source_event_id is not None
    assert entry.fact_dependencies_complete and len(entry.fact_dependencies) == 1
    assert entry.fact_snapshot == host.baseline().fact.as_fact() == {
        "step_count": 10000,
        "local_date": "2026-12-09",
        "timezone": TZ,
        "window_started_at": "2026-12-09T00:00:00+08:00",
        "window_ended_at": "2026-12-09T05:55:00.123Z",
    }


@pytest.mark.parametrize("invalid", ["missing", "timezone", "midnight", "end", "yesterday", "future"])
def test_unqualified_windows_emit_nothing_and_leave_no_baseline(invalid) -> None:
    host = Host()
    at = NOW - timedelta(minutes=1)
    day = at.astimezone(ZoneInfo(TZ)).date()
    options = {
        "missing": {"window": False},
        "timezone": {"tz": "UTC"},
        "midnight": {"window_started_at": datetime.combine(day, time(0, 1), ZoneInfo(TZ)).isoformat()},
        "end": {"window_ended_at": (at - timedelta(seconds=1)).isoformat()},
        "yesterday": {"at": at - timedelta(days=1)},
        "future": {"at": NOW + timedelta(minutes=5)},
    }[invalid]
    assert host.send(_sample(**options)) == ()
    assert host.baseline() is None


def test_older_total_never_moves_the_baseline() -> None:
    host = Host()
    late = NOW - timedelta(minutes=30)
    assert len(host.send(_sample(10000, at=NOW - timedelta(minutes=1)))) == 1
    assert host.send(_sample(8000, at=late)) == ()
    assert host.baseline().fact.step_count == 10000


def test_unqualified_sample_never_suppresses_a_later_valid_total() -> None:
    host = Host()
    assert host.send(_sample(12000, window=False)) == ()
    assert len(host.send(_sample(11000))) == 1


def test_withdrawn_baseline_lets_the_same_count_emit_again() -> None:
    host = Host()
    at = NOW - timedelta(minutes=5)
    host.send(_sample(10000, at=at))
    # 撤回是宿主存储里的更新：把基线的 fact 置空。
    raw = dict(host.storage.get_rule_state(
        subject_id="u", definition_id=RULE.definition_id, scope_key=state_scope(RULE)))
    raw["fact"] = None
    host.storage.put_rule_state(
        subject_id="u", definition_id=RULE.definition_id, scope_key=state_scope(RULE), state=raw)
    assert host.baseline().fact is None
    assert len(host.send(_sample(10000, at=at + timedelta(seconds=1)))) == 1


def test_account_in_another_zone_ignores_this_zones_window() -> None:
    host = Host(account_tz="America/Los_Angeles")
    assert host.send(_sample()) == ()
    la = host.send(_sample(tz="America/Los_Angeles"))
    assert len(la) == 1


@pytest.mark.parametrize("text", [
    "2026-12-09T00:00:00+08:00", "2026-12-08T16:00:00Z", "2026-12-08T16:00:00.000Z",
    "2026-12-08 16:00:00+00:00", "2026-12-09T00:00+08:00", "2026-12-09T00:00:00+0800",
    "2026-12-08T16:00:00z", "1796745600", "1796745600000",
])
def test_window_start_accepts_the_same_spellings_as_before(text) -> None:
    fact = {"step_count": 1, "local_date": "2026-12-09", "timezone": TZ,
            "window_started_at": text, "window_ended_at": "2026-12-09T05:00:00Z"}
    assert parse_daily_total(fact) is not None


@pytest.mark.parametrize("text", [
    "2026-12-09T00:00:00", "2026-12-09", "2026-12-09T00:00:00+08", "garbage", "", None, 0,
])
def test_window_start_rejects_naive_or_malformed(text) -> None:
    fact = {"step_count": 1, "local_date": "2026-12-09", "timezone": TZ,
            "window_started_at": text, "window_ended_at": "2026-12-09T05:00:00Z"}
    assert parse_daily_total(fact) is None


@pytest.mark.parametrize("count", [-1, True, 2**63, "100", 1.0, None])
def test_step_count_must_be_a_real_non_negative_int64(count) -> None:
    fact = {"step_count": count, "local_date": "2026-12-09", "timezone": TZ,
            "window_started_at": "2026-12-09T00:00:00+08:00",
            "window_ended_at": "2026-12-09T05:00:00Z"}
    assert parse_daily_total(fact) is None


def test_baseline_round_trips() -> None:
    host = Host()
    host.send(_sample(10000, at=(NOW - timedelta(minutes=5)).replace(microsecond=5)))
    raw = host.storage.get_rule_state(
        subject_id="u", definition_id=RULE.definition_id, scope_key=state_scope(RULE))
    assert Baseline.from_state(raw).as_state() == raw
    assert raw["observed_at"].endswith("Z")
    with pytest.raises(ValueError):
        Baseline.from_state({"fact": {"step_count": 1}, "observed_at": raw["observed_at"]})
