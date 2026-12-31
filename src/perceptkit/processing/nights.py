"""把「一整觉算一天」落到日聚合上。

逐条折叠（``_update_aggregate``）在这里不成立：新到一段可能让**已经折进别的天**
的分段换一天。所以声明了 ``episode_gap_minutes`` 的信号不增量折，而是把受影响的
那几天从明细重新算一遍 —— 乱序、补传、修订、撤回走的是同一条路，结果只取决于
现在有哪些分段。
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Iterable, Mapping, Sequence

from ..algorithms.episodes import episode_bounds, episode_days
from ..contracts.errors import RetryableProjectionError
from ..contracts.records import StoredObservation
from ..manifest.types import SignalDefinition
from ..ports.storage import StoragePort

#: 从哪一版聚合口径开始按整觉归日。更早的 generation 保持每段各归各的，
#: 直到它被整段重算 —— 同一份 generation 里不许混两种口径。
GROUPED_SINCE_VERSION = 3

#: 一段变了，最远会影响到几天外的统计：一觉最长 24 小时，加自己这段最长 24 小时、
#: 间隔、以及两段时区不同带来的一天。读取要再往外同样远，才看得出边上那一觉
#: 到底有没有超过上限。
REACH_DAYS = 4


def groups_nights(sig: SignalDefinition | None, version: int) -> bool:
    return (sig is not None and sig.episode_gap_minutes is not None
            and version >= GROUPED_SINCE_VERSION)


def days_within_reach(days: Iterable[date]) -> set[date]:
    return {day + timedelta(days=offset) for day in days
            for offset in range(-REACH_DAYS, REACH_DAYS + 1)}


def counted_days(rows: Sequence[StoredObservation], sig: SignalDefinition,
                 version: int) -> dict[str, date]:
    """每条观测计入哪一天的统计，按 ``observation_id`` 查。

    ``rows`` 必须已经收敛修订、去掉撤回 —— 一条作废的分段不能把两觉连起来。
    """
    if not groups_nights(sig, version):
        return {row.observation_id: row.effective_local_date for row in rows}
    return episode_days(
        [row for row in rows if row.availability == "observed"],
        gap=timedelta(minutes=sig.episode_gap_minutes),
        bounds=lambda row: episode_bounds(row.typed_value, row.occurred_at),
        key=lambda row: row.observation_id,
        own_day=lambda row: row.effective_local_date,
    )


def _ranges(days: Iterable[date]) -> list[tuple[date, date]]:
    out: list[tuple[date, date]] = []
    for day in sorted(set(days)):
        if out and day <= out[-1][1] + timedelta(days=1):
            out[-1] = (out[-1][0], day)
        else:
            out.append((day, day))
    return out


def _details(storage: StoragePort, *, subject_id: str, signal: str,
             days: set[date]) -> list[StoredObservation]:
    """``days`` 附近的明细。宿主没实现按本地日期读的那个可选方法时读全部。"""
    from .retract import _all_observations

    lookup = getattr(storage, "list_observations_by_local_date", None)
    if lookup is None:
        return _all_observations(storage, subject_id, signal)
    rows: list[StoredObservation] = []
    for start, end in _ranges(days_within_reach(days)):
        cursor = None
        while True:
            page, cursor = lookup(subject_id=subject_id, signal=signal, start_date=start,
                                  end_date=end, cursor=cursor, limit=500)
            rows.extend(page)
            if not cursor:
                break
    if any(row.source_revision is not None for row in rows):
        # 更高的修订可能把这条事实挪到了窗口外；只看窗口会让旧修订复活。
        return _all_observations(storage, subject_id, signal)
    return rows


def refresh_nights(storage: StoragePort, sig: SignalDefinition, *, subject_id: str,
                   changed_days: Iterable[date], default_version: int,
                   updated_at: datetime) -> None:
    """``changed_days`` 上有分段增、改、撤之后，把受影响的几天算对。

    调用方必须已经持有这个信号的 generation 锁和 ``days_within_reach`` 那些天。
    只写结果真的变了的天；本来就没有数据的天不留空行。
    """
    from .recompute import fold_day
    from .retract import canonical_revisions, drop_retracted

    write = days_within_reach(changed_days)
    if not write:
        return

    def active_generation():
        return storage.get_active_aggregate_generation(
            subject_id=subject_id, signal=sig.key, aggregation_kind="daily")

    active = active_generation()
    version = active.aggregation_version if active else default_version
    rows = drop_retracted(
        storage, canonical_revisions(_details(
            storage, subject_id=subject_id, signal=sig.key, days=write), sig),
        subject_id=subject_id, signal=sig.key)
    counted = counted_days(rows, sig, version)
    by_day: dict[date, list[StoredObservation]] = {}
    for row in rows:
        day = counted.get(row.observation_id)
        if day in write:
            by_day.setdefault(day, []).append(row)

    existing: Mapping[date, object] = {}
    if active is not None:
        existing = {
            row.local_date: row
            for start, end in _ranges(write)
            for row in storage.get_aggregate(
                subject_id=subject_id, signal=sig.key, start_date=start, end_date=end,
                aggregation_kind="daily")
            if row.generation_id == active.generation_id
        }

    for day in sorted(write):
        old = existing.get(day)
        members = by_day.get(day, [])
        if old is None and not members:
            continue
        built = fold_day(sig, members, subject_id=subject_id, day=day, version=version,
                         generation_id=active.generation_id if active else None,
                         updated_at=updated_at, recomputed=not members)
        if (old is not None and old.typed_aggregate == built.typed_aggregate
                and old.timezone_attribution == built.timezone_attribution
                and int(old.source_coverage.get("observations", 0)) == len(members)):
            continue
        if active is not None and not (
                active.requested_start_date <= day <= active.requested_end_date):
            storage.account_active_aggregate_range(
                subject_id=subject_id, signal=sig.key, aggregation_kind="daily",
                start_date=min(active.requested_start_date, day),
                end_date=max(active.requested_end_date, day), updated_at=updated_at)
        expected = old.version if old is not None else -1
        if not storage.compare_and_put_aggregate(
                replace(built, version=expected + 1), expected_version=expected):
            raise RetryableProjectionError("aggregate", sig.key, 1)
        active = active_generation()


__all__ = ["GROUPED_SINCE_VERSION", "REACH_DAYS", "counted_days", "days_within_reach",
           "groups_nights", "refresh_nights"]
