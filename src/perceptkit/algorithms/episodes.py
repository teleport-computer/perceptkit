"""哪些分段属于同一觉，这一觉算哪一天。

来源（HealthKit）不会说"这是一晚"，只给几十条分段。每段单独归日的话，一晚会
在零点被切成两半：23:00–23:50 留在前一天，其余归第二天。

**相邻两段间隔不超过 ``gap``，就是同一觉；整觉归最后醒来那天。**

「属于哪一觉」由现在有哪些分段决定，不写进观测里 —— 晚到的一段能把两觉连成
一觉，撤回一段又能拆开；写死在某条观测上就会随到达顺序漂移。

★ 零 I/O、不读时钟。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable, Mapping, TypeVar

from ..contracts import _time

T = TypeVar("T")

#: 一觉最长多久。超过就不是一觉（全天断断续续地睡、来源给了脏区间），退回每段
#: 各归各的结束日。没有上限的话，相邻都不到 ``gap`` 的分段能一直连成几周，
#: 全部记到最后一天头上。
MAX_EPISODE = timedelta(hours=24)


def _instant(raw: Any) -> datetime | None:
    try:
        return _time.parse_timestamp(raw)
    except _time.TimestampError:
        return None


def episode_bounds(value: Mapping[str, Any] | None, occurred_at: datetime,
                   ) -> tuple[datetime, datetime]:
    """一段的起止。起止没给全就以发生时刻为结束，缺开始用时长倒推。

    「没给全就用发生时刻」必须和归日（``normalize`` 的 ``episode_end``）一致：
    只给了 ``end_at`` 时，归日看发生时刻、分组看 ``end_at``，同一段会出现在两天。
    """
    value = value or {}
    start = _instant(value.get("start_at"))
    complete = isinstance(value.get("start_at"), str) and isinstance(value.get("end_at"), str)
    end = (_instant(value["end_at"]) if complete else None) or occurred_at
    if start is None:
        try:
            start = end - timedelta(minutes=float(value.get("duration_minutes") or 0))
        except (TypeError, ValueError, OverflowError):
            start = end
    return start, end


def group_episodes(items: Iterable[T], *, gap: timedelta,
                   bounds: Callable[[T], tuple[datetime, datetime]],
                   key: Callable[[T], str]) -> list[list[T]]:
    """按开始时间排好、间隔不超过 ``gap`` 的连成一组。``key`` 只用来定死同刻的先后。

    拿**目前为止最晚的结束**去比，不是上一段的结束：来源的分段会重叠，
    一段长的盖住几段短的时，按上一段比会把同一觉拆开。
    """
    groups: list[list[T]] = []
    latest_end: datetime | None = None
    for item in sorted(items, key=lambda i: (bounds(i)[0], key(i))):
        start, end = bounds(item)
        if latest_end is None or start > latest_end + gap:
            groups.append([item])
            latest_end = end
        else:
            groups[-1].append(item)
            latest_end = max(latest_end, end)
    return groups


def episode_days(items: Iterable[T], *, gap: timedelta,
                 bounds: Callable[[T], tuple[datetime, datetime]],
                 key: Callable[[T], str], own_day: Callable[[T], date]) -> dict[str, date]:
    """每一段计入哪一天，按 ``key`` 查。``own_day`` 是它单独看时的结束日。"""
    days: dict[str, date] = {}
    sane = []
    for item in items:
        start, end = bounds(item)
        if end - start > MAX_EPISODE:
            days[key(item)] = own_day(item)     # 脏区间不许把正常的一晚拖下水
        else:
            sane.append(item)
    for group in group_episodes(sane, gap=gap, bounds=bounds, key=key):
        last = max(group, key=lambda i: (bounds(i)[1], key(i)))
        one_sleep = bounds(last)[1] - bounds(group[0])[0] <= MAX_EPISODE
        for item in group:
            days[key(item)] = own_day(last if one_sleep else item)
    return days


__all__ = ["MAX_EPISODE", "episode_bounds", "episode_days", "group_episodes"]
