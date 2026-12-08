"""六条默认规则：两个宿主各抄过一份，现在收进 kit 成为唯一一份。

断言写成逐字段的字面值，而不是"和某个对象相等" —— 这些值直接决定用户被打扰的
频率，任何一个改动都应该让这里红，逼着改的人说清楚为什么。
"""
from __future__ import annotations

import pytest

from perceptkit.rules.defaults import default_wake_definitions
from perceptkit.rules.types import Lifecycle

EVERY = Lifecycle(scope="forever", fire="every", rearm="never")
EVERY_60 = Lifecycle(scope="forever", fire="every", rearm="cooldown", cooldown_seconds=60.0)


def _shape(d):
    return (d.definition_id, d.version, d.signal, d.condition_type, d.field_name, d.value,
            d.when, d.event_type, d.wake_enabled, d.dedupe_field, d.lifecycle)


def test_the_six_rules_field_by_field():
    assert [_shape(d) for d in default_wake_definitions("rokku.perception")] == [
        ("rokku.perception.anchor_changed", 2, "proximity_anchor", "changed", "anchor_id", None,
         {"is_connected": True}, "arrived_at_anchor", True, "anchor_id", EVERY_60),
        ("rokku.perception.presence_recovered", 1, "presence_recovery", "occurrence", None, None,
         {}, "unlock_after_absence", True, "source_event_id", EVERY),
        ("rokku.perception.broadcast_opened", 1, "broadcast", "enters", "is_active", True,
         {}, "broadcast_opened", True, "source_event_id", EVERY_60),
        ("rokku.perception.broadcast_closed", 1, "broadcast", "leaves", "is_active", True,
         {}, "broadcast_closed", True, "source_event_id", EVERY_60),
        ("rokku.perception.scene_changed", 1, "screen_change", "occurrence", None, None,
         {}, "scene_change", True, "source_event_id", EVERY),
        ("rokku.perception.photo_added", 1, "photo_library_added", "occurrence", None, None,
         {}, "photo_added", True, "source_event_id", EVERY),
    ]


def test_the_namespace_is_the_only_thing_a_host_chooses():
    io = default_wake_definitions("io.perception")
    rokku = default_wake_definitions("rokku.perception")
    assert [d.definition_id for d in io][0] == "io.perception.anchor_changed"
    assert [_shape(d)[1:] for d in io] == [_shape(d)[1:] for d in rokku]


@pytest.mark.parametrize("namespace", ["", "rokku.perception."])
def test_a_namespace_must_be_a_plain_prefix(namespace):
    with pytest.raises(ValueError):
        default_wake_definitions(namespace)


def test_the_note_reads_the_event_types_the_rules_emit():
    from perceptkit.algorithms.change_note import EVENT_SIGNALS

    emitted = {d.event_type: d.signal for d in default_wake_definitions("x")}
    assert {kind: emitted[kind] for kind in EVENT_SIGNALS} == dict(EVENT_SIGNALS)
