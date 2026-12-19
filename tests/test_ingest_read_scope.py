"""Ingest reads must not grow with a subject's permanent history.

A ``singleton`` Fact (battery, screen_change) gains one durable revision per
sample and those revisions are kept forever. Planning Current ownership used to
read every one of them on every observation, and scope repair read every Event
of the subject twice per signal. Both are pinned here by read counts.
"""
from dataclasses import replace
from datetime import timedelta

from perceptkit import IngestContext, PerceptionKit
from perceptkit.conformance import InMemoryStorage

from test_acceptance_regressions_0_9 import T

PRIOR = 50


class CountingStorage(InMemoryStorage):
    def __init__(self):
        super().__init__()
        self.reads = []

    def list_identities(self, **kw):
        rows = super().list_identities(**kw)
        self.reads.append(("list_identities", kw.get("signal"), len(rows)))
        return rows

    def list_identities_outside_dimension(self, **kw):
        rows = super().list_identities_outside_dimension(**kw)
        self.reads.append(("outside_dimension", kw.get("signal"), len(rows)))
        return rows

    def list_events(self, **kw):
        self.reads.append(("list_events", None, 0))
        return super().list_events(**kw)

    def list_rule_states(self, **kw):
        self.reads.append(("list_rule_states", None, 0))
        return super().list_rule_states(**kw)


class AdapterWithoutCompanion(CountingStorage):
    """A host adapter written before the optional companion existed."""

    def __getattribute__(self, name):
        if name == "list_identities_outside_dimension":
            raise AttributeError(name)
        return super().__getattribute__(name)


def battery(n, *, level=0.5):
    at = T + timedelta(minutes=5 * n)
    return dict(signal="battery", signal_schema_version=1, occurred_at=at.isoformat(),
                availability="observed", timezone="UTC",
                value={"level_ratio": level, "is_charging": False})


def report(kit, n, observations):
    at = T + timedelta(minutes=5 * n)
    out = kit.ingest(dict(schema_version=1, report_id=f"r{n}", producer="ios",
                          observations=observations), context=IngestContext("u", at))
    assert not out.rejected, out.rejected
    return out


def fill(storage, count=PRIOR):
    kit = PerceptionKit(storage)
    for n in range(count):
        report(kit, n, [battery(n, level=(n % 10) / 10)])
    return kit


def battery_revisions(storage):
    return [r for r in storage.identity_records.values() if r.signal == "battery"]


def test_singleton_observation_does_not_read_its_revision_history():
    s = CountingStorage()
    kit = fill(s)
    assert len(battery_revisions(s)) == PRIOR
    s.reads.clear()
    report(kit, PRIOR, [battery(PRIOR)])
    identity_reads = [r for r in s.reads if r[0] in ("list_identities", "outside_dimension")]
    assert identity_reads == [("outside_dimension", "battery", 0)]
    assert len(battery_revisions(s)) == PRIOR + 1


def test_adapter_without_companion_keeps_the_previous_full_read():
    s = AdapterWithoutCompanion()
    kit = fill(s)
    s.reads.clear()
    report(kit, PRIOR, [battery(PRIOR)])
    identity_reads = [r for r in s.reads if r[0] in ("list_identities", "outside_dimension")]
    assert identity_reads == [("list_identities", "battery", PRIOR)]


def test_unknown_singleton_partition_is_still_backfilled_structurally():
    for storage in (CountingStorage(), AdapterWithoutCompanion()):
        kit = fill(storage, 3)
        legacy = {key: replace(row, dimension_key=None)
                  for key, row in storage.identity_records.items() if row.signal == "battery"}
        storage.identity_records.update(legacy)
        report(kit, 3, [battery(3)])
        assert {r.dimension_key for r in battery_revisions(storage)} == {"battery"}


def test_singleton_revision_in_another_partition_is_still_owned():
    for storage in (CountingStorage(), AdapterWithoutCompanion()):
        kit = fill(storage, 2)
        key = next(k for k, r in storage.identity_records.items() if r.signal == "battery")
        storage.identity_records[key] = replace(storage.identity_records[key],
                                                dimension_key="battery\x1fold")
        acquired = []
        original = storage.mutation_transaction

        def recording(original=original, acquired=acquired):
            from contextlib import contextmanager

            @contextmanager
            def wrapper():
                with original() as owner:
                    class Recorded:
                        def acquire(self, keys):
                            acquired.extend(keys)
                            owner.acquire(keys)
                    yield Recorded()
            return wrapper()

        storage.mutation_transaction = recording
        report(kit, 2, [battery(2)])
        assert ("20_current", "u", "battery", "battery\x1fold") in acquired
        assert ("20_current", "u", "battery", "battery") in acquired


def test_scope_repair_reads_events_once_per_pass_not_per_signal():
    s = CountingStorage()
    kit = PerceptionKit(s)
    s.reads.clear()
    report(kit, 0, [
        battery(0),
        dict(signal="screen_change", signal_schema_version=1, occurred_at=T.isoformat(),
             availability="observed", timezone="UTC", value={"changed": True}),
        dict(signal="health_weight", signal_schema_version=1, occurred_at=T.isoformat(),
             availability="observed", timezone="UTC", source_event_id="w1",
             value={"weight_kg": 70}),
    ])
    planning = [name for name, _, _ in s.reads if name in ("list_events", "list_rule_states")]
    # Pre-claim check, owned planning and post-lock revalidation each read the
    # subject's Events and RuleStates once for all three signals.
    assert planning.count("list_events") == 3
    assert planning.count("list_rule_states") == 3
