"""一整晚睡眠归到醒来那天，而不是每段各归各的。

来源把一晚拆成几十条分段上报。之前每段单独归日，于是零点前睡的那部分
留在前一天：

    23:00–23:50、23:50–02:00、02:00–07:00（共 480 分钟）
    之前：前一天 50，当天 430
    现在：前一天没有这一晚，当天 480

下面每条反例都要求同一件事：**结果只取决于现在有哪些分段**，和它们怎么到的无关。
"""
from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from itertools import permutations
from zoneinfo import ZoneInfo

import pytest

from perceptkit import IngestContext, PerceptionKit
from perceptkit.conformance import InMemoryStorage
from perceptkit.contracts.mutation import aggregate_key
from perceptkit.contracts.retraction import Retraction
from perceptkit.manifest import MINIMAL_SIGNALS, validate_manifest
from perceptkit.processing.pipeline import aggregation_version_for
from perceptkit.processing.recompute import _facts_by_day
from perceptkit.rules import EventDefinition

SH = "Asia/Shanghai"
D1 = date(2026, 12, 29)
D2 = date(2026, 12, 30)
D3 = date(2026, 12, 31)
#: 晚于所有样本：补传是正常的，未来时间才会被拒。
NOW = datetime(2027, 1, 5, 9, tzinfo=timezone.utc)


def at(day, hhmm, tz=SH):
    hour, minute = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZoneInfo(tz))


def segment(eid, start, end, *, stage="core", tz=SH, revision=None, signal="health_sleep", **extra):
    minutes = (end - start).total_seconds() / 60
    value = {"duration_minutes": minutes, "start_at": start.isoformat(),
             "end_at": end.isoformat(), **extra}
    if signal == "health_sleep":
        value["stage"] = stage
    return dict(signal=signal, signal_schema_version=1, occurred_at=end.isoformat(),
                availability="observed", timezone=tz, source_event_id=eid,
                source_revision=revision, value=value)


NIGHT = [
    segment("a", at(D1, "23:00"), at(D1, "23:50")),
    segment("b", at(D1, "23:50"), at(D2, "02:00"), stage="deep"),
    segment("c", at(D2, "02:00"), at(D2, "07:00"), stage="rem"),
]


def make(storage=None):
    return PerceptionKit(storage=storage if storage is not None else InMemoryStorage())


def send(kit, observations, report_id="r", now=NOW):
    out = kit.ingest(dict(schema_version=1, report_id=report_id, producer="ios",
                          observations=list(observations)), context=IngestContext("u", now))
    assert not out.rejected and not out.conflicts, (out.rejected, out.conflicts)
    return out


def totals(kit, signal="health_sleep", field="duration_minutes"):
    views = kit.get_daily(subject_id="u", signal=signal,
                          start=date(2026, 1, 1), end=date(2028, 1, 1))
    assert all(view.completeness == "complete" for view in views)
    return {date.fromisoformat(view.date): view.value[field]["total"] for view in views}


def rebuild(kit, *, start=D1, end=D3, version=None):
    out = kit.recompute_aggregates(subject_id="u", signal="health_sleep",
                                   start=start, end=end, now=NOW, version=version)
    assert out.activated, out
    return out


# ---------------------------------------------------------------------------
# 到达方式不影响结果
# ---------------------------------------------------------------------------

def test_a_night_crossing_midnight_counts_once_on_the_wake_day():
    kit = make()
    send(kit, NIGHT)
    assert totals(kit) == {D2: 480}


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_segments_arriving_one_report_at_a_time_in_any_order(order):
    kit = make()
    for n, index in enumerate(order):
        send(kit, [NIGHT[index]], f"r{n}")
    assert totals(kit) == {D2: 480}


def test_the_part_before_midnight_leaves_yesterday_once_sleep_continues():
    """23:55 同步过一次：那一刻它确实是前一天的 50 分钟；后半夜到了再挪走。"""
    kit = make()
    send(kit, NIGHT[:1], "before-midnight")
    assert totals(kit) == {D1: 50}
    send(kit, NIGHT, "morning")            # iOS 每次重报最近 24 小时
    assert totals(kit) == {D2: 480}


def test_a_late_bridge_joins_two_sleeps_that_looked_separate():
    kit = make()
    send(kit, [segment("a", at(D1, "20:00"), at(D1, "21:00")),
               segment("c", at(D2, "01:30"), at(D2, "07:00"))], "early")
    assert totals(kit) == {D1: 60, D2: 330}
    send(kit, [segment("b", at(D1, "23:00"), at(D2, "00:00"))], "late")
    assert totals(kit) == {D2: 450}


def test_live_result_equals_a_full_rebuild():
    kit = make()
    for n, index in enumerate((2, 0, 1)):
        send(kit, [NIGHT[index]], f"r{n}")
    send(kit, [segment("nap", at(D2, "13:00"), at(D2, "13:30")),
               segment("next", at(D2, "23:30"), at(D3, "06:30"))], "more")
    live = totals(kit)
    assert live == {D2: 510, D3: 420}
    rebuild(kit)
    assert totals(kit) == live


# ---------------------------------------------------------------------------
# 撤回和修订
# ---------------------------------------------------------------------------

def retract(kit, *eids):
    return kit.apply_retractions(
        [Retraction("u", "health_sleep", eid, "ios", NOW) for eid in eids], now=NOW)


def test_retracting_one_segment_keeps_the_rest_on_the_wake_day():
    kit = make()
    send(kit, NIGHT)
    retract(kit, "b")
    assert totals(kit) == {D2: 350}        # 间隔 2 小时 10 分，仍是同一晚
    retract(kit, "a")
    assert totals(kit) == {D2: 300}


def test_retracting_the_bridge_splits_the_night_again():
    kit = make()
    send(kit, [segment("a", at(D1, "20:00"), at(D1, "21:00")),
               segment("b", at(D1, "23:00"), at(D2, "00:00")),
               segment("c", at(D2, "01:30"), at(D2, "07:00"))])
    assert totals(kit) == {D2: 450}
    retract(kit, "b")
    assert totals(kit) == {D1: 60, D2: 330}


def test_retracting_the_wake_part_returns_the_rest_to_yesterday():
    kit = make()
    send(kit, NIGHT)
    retract(kit, "b", "c")
    assert totals(kit) == {D1: 50}
    retract(kit, "a")
    assert totals(kit) == {}


def test_a_higher_revision_moves_the_whole_night():
    kit = make()
    send(kit, [replace_revision(o, 1) for o in NIGHT])
    # 醒来时间改到前一天之内：整晚都不再碰到 12-30。
    send(kit, [segment("b", at(D1, "23:50"), at(D1, "23:55"), revision=2),
               segment("c", at(D1, "23:55"), at(D1, "23:59"), revision=2)], "fix")
    assert totals(kit) == {D1: 59}


def replace_revision(observation, revision):
    return {**observation, "source_revision": revision}


def test_a_correction_and_a_new_segment_in_one_report():
    kit = make()
    send(kit, [replace_revision(o, 1) for o in NIGHT[:2]], "night")
    send(kit, [replace_revision(NIGHT[2], 1),
               segment("a", at(D1, "22:00"), at(D1, "23:50"), revision=2)], "morning")
    assert totals(kit) == {D2: 110 + 130 + 300}


def test_a_fact_whose_newer_revision_left_the_window_is_not_counted_twice():
    kit = make()
    send(kit, [segment("moved", at(D1, "23:00"), at(D1, "23:50"), revision=1)], "first")
    far = date(2026, 11, 1)
    send(kit, [segment("moved", at(far, "02:00"), at(far, "03:00"), revision=2)], "moved")
    send(kit, [segment("c", at(D2, "01:00"), at(D2, "07:00"), revision=1)], "night")
    assert totals(kit) == {far: 60, D2: 360}


@pytest.mark.parametrize("companion", [True, False])
def test_a_first_revision_far_away_replaces_the_unrevised_segment(companion):
    """没版本号的旧分段还在窗口里，带版本号的更正在两个月外：旧的不许复活。"""
    kit = make(InMemoryStorage() if companion else AdapterWithoutCompanion())
    send(kit, NIGHT[:1], "r0")
    far = date(2026, 11, 1)
    send(kit, [segment("a", at(far, "01:00"), at(far, "02:00"), revision=1)], "r1")
    send(kit, NIGHT[1:], "r2")
    assert totals(kit) == {far: 60, D2: 430}


@pytest.mark.parametrize("companion", [True, False])
def test_a_segment_without_its_start_is_placed_where_it_was_filed(companion):
    """没给开始时间就按 occurred_at 归日，那分组也得按它：两处各用各的会算两遍。"""
    kit = make(InMemoryStorage() if companion else AdapterWithoutCompanion())
    late = date(2027, 1, 4)
    odd = segment("a", at(D1, "23:00"), at(D1, "23:50"))
    del odd["value"]["start_at"]
    odd["occurred_at"] = at(late, "08:00").isoformat()
    send(kit, [odd], "r0")
    send(kit, NIGHT[1:], "r1")
    live = totals(kit)
    assert live == {D2: 430, late: 50}
    rebuild(kit, end=late)
    assert totals(kit) == live


class LockAuditedStorage(InMemoryStorage):
    def put_aggregate(self, row):
        if self._mutation_locks:
            assert aggregate_key(row.subject_id, row.signal, row.local_date, "daily",
                                 row.aggregation_version) in self._mutation_locks
        super().put_aggregate(row)


@pytest.mark.parametrize("seed", range(60))
def test_any_history_of_uploads_ends_where_a_full_rebuild_would(seed):
    """随机分段（长短、间隔、时区、重叠）× 随机到达、修订、撤回。

    增量算出来的每一步都要等于"把现有明细从头重算"，否则结果就取决于顺序；
    顺带断言每次写入都事先占住了那一天。
    """
    rng = random.Random(seed)
    kit = make(LockAuditedStorage())
    zones = [SH, "America/New_York", "Pacific/Auckland"]
    revisions: dict[str, int] = {}
    use_revisions = seed % 2 == 0
    first_revision = rng.choice([1, None])      # 有的来源第一版不带版本号
    spread = rng.choice([9, 45])                # 更正可能挪到窗口外很远
    for step in range(14):
        batch = []
        for _ in range(rng.randint(1, 4)):
            eid = f"s{rng.randint(0, 25)}"
            if eid in revisions and not use_revisions:
                continue
            if any(o["source_event_id"] == eid for o in batch):
                continue
            revisions[eid] = revisions.get(eid, 0) + 1
            start = at(D1, "00:00") + timedelta(minutes=rng.randint(0, spread * 1440))
            length = timedelta(minutes=rng.choice([5, 40, 90, 200, 480, 1400]))
            revision = revisions[eid] if use_revisions else None
            item = segment(eid, start, start + length, tz=rng.choice(zones),
                           revision=first_revision if revision == 1 else revision)
            if rng.random() < 0.1:
                del item["value"]["start_at"]
                item["occurred_at"] = (start + timedelta(days=rng.randint(0, 9))).isoformat()
            batch.append(item)
        if batch:
            send(kit, batch, f"r{step}", now=NOW + timedelta(days=60))
        if rng.random() < 0.3 and revisions:
            retract(kit, rng.choice(sorted(revisions)))
        live = totals(kit)
        rows = _facts_by_day(kit.storage, MINIMAL_SIGNALS["health_sleep"],
                             subject_id="u", version=3)
        assert live == {day: sum(r.typed_value["duration_minutes"] for r in members)
                        for day, members in rows.items()}


# ---------------------------------------------------------------------------
# 哪些算同一晚
# ---------------------------------------------------------------------------

def test_one_whole_night_segment():
    kit = make()
    send(kit, [segment("night", at(D1, "23:00"), at(D2, "07:00"), stage="asleep")])
    assert totals(kit) == {D2: 480}


def test_a_nap_is_its_own_sleep_on_its_own_day():
    kit = make()
    send(kit, [*NIGHT, segment("nap", at(D2, "14:00"), at(D2, "14:45")),
               segment("evening", at(D2, "19:00"), at(D2, "19:20"))])
    assert totals(kit) == {D2: 480 + 45 + 20}
    # 当晚 23:30 再睡：离 19:20 超过 3 小时，不会把傍晚那段拖到第二天。
    send(kit, [segment("next", at(D2, "23:30"), at(D3, "07:00"))], "next")
    assert totals(kit) == {D2: 545, D3: 450}


@pytest.mark.parametrize("resume,expected", [("02:50", {D2: 300}), ("02:51", {D1: 50, D2: 249})])
def test_three_hours_is_the_inclusive_boundary(resume, expected):
    kit = make()
    send(kit, [NIGHT[0], segment("c", at(D2, resume), at(D2, "07:00"))])
    assert totals(kit) == expected


def test_awake_time_stays_in_its_own_bucket():
    kit = make()
    send(kit, [NIGHT[0], segment("w", at(D1, "23:50"), at(D2, "00:10"), stage="awake"),
               segment("c", at(D2, "00:10"), at(D2, "07:00"))])
    view, = kit.get_daily(subject_id="u", signal="health_sleep", start=D1, end=D3)
    assert view.date == D2.isoformat()
    assert view.value["minutes"] == {"core": 460, "awake": 20}


def test_sleep_that_never_stops_does_not_chain_across_days():
    """每 4 小时睡 2 小时连着三天：任意两段都 ≤3 小时，但这不是一晚。"""
    kit = make()
    first = at(D1, "00:00")
    chain = [segment(f"s{n}", first + timedelta(hours=4 * n), first + timedelta(hours=4 * n + 2))
             for n in range(18)]
    for n, item in enumerate(chain):
        send(kit, [item], f"r{n}")
    assert totals(kit) == {D1: 720, D2: 720, D3: 720}
    rebuild(kit)
    assert totals(kit) == {D1: 720, D2: 720, D3: 720}


def test_one_impossible_segment_does_not_break_the_night_it_overlaps():
    kit = make()
    bogus = segment("bogus", at(D1, "01:00"), at(D2, "09:00"))
    bogus["value"]["duration_minutes"] = 1.0
    send(kit, [*NIGHT, bogus])
    assert totals(kit) == {D2: 481}


# ---------------------------------------------------------------------------
# 时区
# ---------------------------------------------------------------------------

def test_the_day_is_where_the_sleeper_woke_up():
    kit = make()
    tokyo = "Asia/Tokyo"
    start = at(D1, "23:00", "America/Los_Angeles")
    middle, end = start + timedelta(hours=4), start + timedelta(hours=8)
    send(kit, [segment("a", start, middle, tz="America/Los_Angeles"),
               segment("b", middle, end, tz=tokyo)])
    woke = end.astimezone(ZoneInfo(tokyo)).date()
    assert totals(kit) == {woke: 480}
    [row] = [row for (_, _, day, *_), row in kit.storage.aggregates.items() if day == woke]
    assert row.timezone_attribution == tokyo


def test_producer_sending_utc_timestamps_still_uses_the_local_day():
    kit = make()
    utc = [segment(o["source_event_id"],
                   datetime.fromisoformat(o["value"]["start_at"]).astimezone(timezone.utc),
                   datetime.fromisoformat(o["value"]["end_at"]).astimezone(timezone.utc))
           for o in NIGHT]
    send(kit, utc)
    assert totals(kit) == {D2: 480}


def test_the_hour_repeated_by_daylight_saving_is_one_night():
    kit = make()
    ny = "America/New_York"
    first, second = date(2026, 10, 31), date(2026, 11, 1)
    start, middle = at(first, "23:00", ny), at(second, "00:30", ny)
    end = at(second, "07:00", ny)
    minutes = (end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds() / 60
    assert minutes == 540                  # 墙上 8 小时，实际 9 小时
    split = [segment("a", start, middle, tz=ny), segment("b", middle, end, tz=ny)]
    split[1]["value"]["duration_minutes"] = 450.0
    send(kit, split)
    assert totals(kit) == {second: 540}


# ---------------------------------------------------------------------------
# 不该变的
# ---------------------------------------------------------------------------

def test_workouts_keep_their_own_day():
    kit = make()
    send(kit, [segment("w1", at(D1, "22:50"), at(D1, "23:40"), signal="health_workout",
                       workout_type="run"),
               segment("w2", at(D1, "23:50"), at(D2, "00:30"), signal="health_workout",
                       workout_type="walk")])
    assert totals(kit, "health_workout") == {D1: 50, D2: 40}


def test_timeline_still_reports_each_segment_as_it_happened():
    kit = make()
    send(kit, NIGHT)
    rows, _ = kit.list_timeline(subject_id="u", signal="health_sleep")
    assert sorted(row["local_date"] for row in rows) == [
        D1.isoformat(), D2.isoformat(), D2.isoformat()]


# ---------------------------------------------------------------------------
# 新旧口径的切换
# ---------------------------------------------------------------------------

def old_generation_kit():
    """一个 0.13 时代就在用的用户：当前生效的是第 2 版统计。"""
    storage = InMemoryStorage()
    kit = make(storage)
    send(kit, NIGHT[:1], "old")
    rebuild(kit, start=D1, end=D1, version=2)
    send(kit, NIGHT[1:], "old-2")
    return kit


def test_an_old_generation_keeps_its_old_meaning_until_rebuilt():
    kit = old_generation_kit()
    assert totals(kit) == {D1: 50, D2: 430}
    rebuild(kit, start=D1, end=D2)
    assert totals(kit) == {D2: 480}
    send(kit, [segment("next", at(D2, "23:10"), at(D2, "23:50")),
               segment("next2", at(D2, "23:50"), at(D3, "07:00"))], "after")
    assert totals(kit) == {D2: 480, D3: 470}


def test_rolling_back_is_another_rebuild_and_keeps_nights_added_since():
    kit = old_generation_kit()
    rebuild(kit, start=D1, end=D2)
    send(kit, [segment("next", at(D2, "23:10"), at(D2, "23:50")),
               segment("next2", at(D2, "23:50"), at(D3, "07:00"))], "after")
    rebuild(kit, version=2)
    assert totals(kit) == {D1: 50, D2: 430 + 40, D3: 430}
    retract(kit, "a")
    assert totals(kit) == {D2: 470, D3: 430}


def test_only_sleep_changes_its_version():
    assert {key for key, sig in MINIMAL_SIGNALS.items()
            if aggregation_version_for(sig) != 2} == {"health_sleep"}
    assert aggregation_version_for(MINIMAL_SIGNALS["health_sleep"]) == 3


# ---------------------------------------------------------------------------
# 读取量
# ---------------------------------------------------------------------------

class CountingStorage(InMemoryStorage):
    def __init__(self):
        super().__init__()
        self.rows_read = 0

    def list_observations(self, **kw):
        rows, cursor = super().list_observations(**kw)
        self.rows_read += len(rows)
        return rows, cursor

    def list_observations_by_local_date(self, **kw):
        rows, cursor = super().list_observations_by_local_date(**kw)
        self.rows_read += len(rows)
        return rows, cursor


class AdapterWithoutCompanion(CountingStorage):
    def __getattribute__(self, name):
        if name == "list_observations_by_local_date":
            raise AttributeError(name)
        return super().__getattribute__(name)


def year(kit, nights):
    for n in range(nights):
        day = D1 - timedelta(days=nights - n)
        send(kit, [segment(f"{day}-a", at(day, "23:00"), at(day, "23:50")),
                   segment(f"{day}-b", at(day, "23:50"), at(day + timedelta(days=1), "07:00"))],
             f"y{n}")


def test_a_new_night_reads_nearby_days_not_the_whole_history():
    storage = CountingStorage()
    kit = make(storage)
    year(kit, 60)
    storage.rows_read = 0
    send(kit, NIGHT)
    assert 0 < storage.rows_read <= 40


def test_an_adapter_without_the_companion_gets_the_same_answer():
    kits = [make(CountingStorage()), make(AdapterWithoutCompanion())]
    for kit in kits:
        year(kit, 12)
        send(kit, NIGHT)
    assert totals(kits[0]) == totals(kits[1])


def test_a_rebuild_reads_the_history_once_not_once_per_day():
    storage = CountingStorage()
    kit = make(storage)
    year(kit, 60)
    storage.rows_read = 0
    out = kit.recompute_aggregates(subject_id="u", signal="health_sleep",
                                   start=D1 - timedelta(days=60), end=D1, now=NOW)
    assert out.activated
    assert storage.rows_read == 120


# ---------------------------------------------------------------------------
# 用到按天统计的规则，以及声明检查
# ---------------------------------------------------------------------------

def test_streak_depends_on_the_segments_of_the_nights_it_counted():
    rule = EventDefinition.parse({
        "id": "short_nights", "version": 1,
        "source": {"signal": "health_sleep", "field": "duration_minutes"},
        "condition": {"type": "streak", "operator": "lt", "value": 500, "params": {"periods": 1}},
        "event": {"type": "health.short_sleep_streak"},
    })
    storage = InMemoryStorage()
    kit = PerceptionKit(storage=storage, definitions=[rule])
    send(kit, [*NIGHT, segment("next", at(D2, "23:30"), at(D2, "23:50")),
               segment("next2", at(D2, "23:50"), at(D3, "06:00"))])
    out = kit.evaluate_daily(subject_id="u", local_date=D2, now=NOW)
    assert len(out.events) == 1
    entry, = storage.outbox.values()
    ids = {ref["source_event_id"] for ref in entry.fact_dependencies if ref.get("source_event_id")}
    assert ids == {"a", "b", "c"}          # "next" 在 12-30 结束，但属于 12-31 那一晚


def test_manifest_rejects_a_gap_that_could_not_be_rebuilt():
    sleep = MINIMAL_SIGNALS["health_sleep"]
    assert sleep.episode_gap_minutes == 180
    assert MINIMAL_SIGNALS["health_workout"].episode_gap_minutes is None
    assert not [p for p in validate_manifest(dict(MINIMAL_SIGNALS)) if "episode_gap" in p]
    for broken in (replace(sleep, history_retention_days=365),
                   replace(sleep, attribution_strategy="instant"),
                   replace(sleep, episode_gap_minutes=0),
                   replace(sleep, fields=tuple(f for f in sleep.fields if f.key != "end_at"))):
        problems = validate_manifest({"health_sleep": broken})
        assert any("episode_gap_minutes" in p for p in problems), problems
