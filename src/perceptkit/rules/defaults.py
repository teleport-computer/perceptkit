"""默认的六条变化规则 —— 宿主可以直接用，也可以不用。

**来历**：io 从它更早的线上唤醒路径一条一条抄成 kit 规则，Rokku 再从 io 原样抄了
一份；两份除了 ``definition_id`` 的前缀（``io.perception.*`` / ``rokku.perception.*``）
一字不差。现在收进 kit，成为唯一一份；前缀由宿主传进来，所以每个宿主已有的规则状态
和事件 id 不受影响（它们都以 ``definition_id`` 和 ``version`` 为键）。

**分工**：kit 判断「变了什么、值不值得叫醒」，并提供这组**可选**默认规则 —— 宿主可以
直接用、可以换成自己的 ``EventDefinition``；被叫醒之后开不开口、说什么，由宿主决定。
想要不同的规则就在宿主里写自己的，不要改这里 —— 这里的任何改动都会同时改变所有
采用它的宿主打扰用户的频率。

这些值背后的理由：

- 锚点只在**变了**时触发。断网不该被读成"到了某处"：manifest 把 ``anchor_id`` 声明为
  非空，非 observed 的样本到不了规则求值，``when={"is_connected": True}`` 让断开的上报
  对这条规则不可见。被跳过的上报不推进规则的前值，所以迟到的「之前那个锚点断开」既不
  会被读成到了那里，也不会吞掉之后真正的回来。v2 就是加了这个前置条件（kit 0.7.0）；
  版本进状态键，新版本从干净状态开始。
- ``broadcast`` 拆成开、关两条，因为下游节流按事件类型配；合成一种会让开和关共用一个闸。
  kit 0.7.0 起同一对前后值重复发生也会再次触发，那是 kit 的修复、规则本身没变，所以仍是 v1
  —— 加版本只会清掉每个用户的前值，把上线后第一次真实开/关当基线吞掉。
- 照片没有冷却：连拍已经在照片入口按 30 秒成簇，这里再防抖会吞掉两次真实拍照中的一次。
- 事件类型字符串会一路传进路由、日志和节流，沿用最早那条线上路径的用词。
- 规则不面向用户配置，那是另一个产品功能。
"""
from __future__ import annotations

from .types import EventDefinition, Lifecycle

#: 锚点和屏幕共享两类规则的冷却（秒）。取自最早那条线上路径的目录，不是重新拍的。
ANCHOR_COOLDOWN_SECONDS = 60.0
BROADCAST_COOLDOWN_SECONDS = 60.0

ARRIVED_AT_ANCHOR = "arrived_at_anchor"
UNLOCK_AFTER_ABSENCE = "unlock_after_absence"
BROADCAST_OPENED = "broadcast_opened"
BROADCAST_CLOSED = "broadcast_closed"
SCENE_CHANGE = "scene_change"
PHOTO_ADDED = "photo_added"


def _every_time(cooldown_seconds: float = 0.0) -> Lifecycle:
    """每次条件成立都算一件事，可选一个冷却。

    ``scope="forever"``：没有「一天一次」这回事，换了锚点就是换了。冷却为 0 时用
    ``rearm="never"`` —— 契约不允许 ``rearm="cooldown"`` 配 0 秒。
    """
    if cooldown_seconds > 0:
        return Lifecycle(
            scope="forever", fire="every", rearm="cooldown", cooldown_seconds=cooldown_seconds
        )
    return Lifecycle(scope="forever", fire="every", rearm="never")


def default_wake_definitions(namespace: str) -> tuple[EventDefinition, ...]:
    """六条默认规则，``definition_id`` 为 ``f"{namespace}.<名字>"``。

    ``namespace`` 必须是宿主一直在用的那个前缀（如 ``"rokku.perception"``）：
    换前缀等于换规则，所有用户的规则状态会从头开始。
    """
    if not namespace or namespace.endswith("."):
        raise ValueError("namespace must be a non-empty prefix without a trailing dot")
    return (
        # 到了另一个 Wi-Fi 锚点。
        EventDefinition(
            definition_id=f"{namespace}.anchor_changed",
            version=2,
            signal="proximity_anchor",
            condition_type="changed",
            field_name="anchor_id",
            when={"is_connected": True},
            event_type=ARRIVED_AT_ANCHOR,
            wake_enabled=True,
            # 每个锚点各自去重：从家到公司再回家，是两件事。
            dedupe_field="anchor_id",
            lifecycle=_every_time(ANCHOR_COOLDOWN_SECONDS),
        ),
        # 离开 App 一阵之后回来。
        EventDefinition(
            definition_id=f"{namespace}.presence_recovered",
            version=1,
            signal="presence_recovery",
            condition_type="occurrence",
            event_type=UNLOCK_AFTER_ABSENCE,
            wake_enabled=True,
            lifecycle=_every_time(),
        ),
        EventDefinition(
            definition_id=f"{namespace}.broadcast_opened",
            version=1,
            signal="broadcast",
            condition_type="enters",
            field_name="is_active",
            value=True,
            event_type=BROADCAST_OPENED,
            wake_enabled=True,
            lifecycle=_every_time(BROADCAST_COOLDOWN_SECONDS),
        ),
        EventDefinition(
            definition_id=f"{namespace}.broadcast_closed",
            version=1,
            signal="broadcast",
            condition_type="leaves",
            field_name="is_active",
            value=True,
            event_type=BROADCAST_CLOSED,
            wake_enabled=True,
            lifecycle=_every_time(BROADCAST_COOLDOWN_SECONDS),
        ),
        # 采集到的画面变了。
        EventDefinition(
            definition_id=f"{namespace}.scene_changed",
            version=1,
            signal="screen_change",
            condition_type="occurrence",
            event_type=SCENE_CHANGE,
            wake_enabled=True,
            lifecycle=_every_time(),
        ),
        # 相册新增了照片。
        EventDefinition(
            definition_id=f"{namespace}.photo_added",
            version=1,
            signal="photo_library_added",
            condition_type="occurrence",
            event_type=PHOTO_ADDED,
            wake_enabled=True,
            lifecycle=_every_time(),
        ),
    )


__all__ = [
    "ANCHOR_COOLDOWN_SECONDS",
    "ARRIVED_AT_ANCHOR",
    "BROADCAST_CLOSED",
    "BROADCAST_COOLDOWN_SECONDS",
    "BROADCAST_OPENED",
    "PHOTO_ADDED",
    "SCENE_CHANGE",
    "UNLOCK_AFTER_ABSENCE",
    "default_wake_definitions",
]
