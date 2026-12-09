"""步数「今天的完整日总量」—— 一条宿主可选用的内置规则。

**它回答什么**：手机报上来的这条步数，是不是「今天从零点到此刻的完整累计」？
是的话，且和上一次认可的日总量不同，就发一件 ``steps_daily_total`` 事件。
宿主拿它做「今天走到 8000 步提醒我」这类按日总量判断的自动化。

为什么不走普通的规则引擎：普通的 ``steps`` 观测可能是一段区间的样本、可能来自
将来（时钟错了）、可能是昨天的补报。这些都要照常进历史，但**不能**当成今天的
日总量去比较 —— 否则一条时钟错到明天的样本会把基线顶上去，之后真正的日总量
全被当成"没变"吞掉。所以这条规则有**自己的基线**（只记被认可过的日总量），
不和普通当前值共用。

一条观测被认可为日总量，必须同时满足：

- ``availability == "observed"``，且观测时区就是宿主传进来的账户时区；
- 带齐 ``local_date`` / ``window_started_at`` / ``window_ended_at`` 三个可选字段；
- 窗口从 ``local_date`` 当地零点开始、在同一个当地日期内结束、不早于开始；
- 窗口结束时刻 == 观测时刻，观测时刻不在将来，``local_date`` 是账户时区的今天。

认可之后：比上一条认可的更早 → 丢弃（不动基线）；否则更新基线；只有日期、时区、
步数三者任一变化才发事件（同一个数重复报不再发）。

**来历**：这是 Rokku 线上的规则（``rokku.perception.steps_daily_total`` v1），
2026-12-09 原样收进 kit。三个字段的解析沿用了 Rokku 线上的宽松度（ISO 8601 的几种
常见写法，以及纯数字的 Unix 时间戳），所以同一条上报在搬家前后的认可结果相同。
撤回（用户删掉那条步数）时把基线里的 ``fact`` 置空，那是宿主存储里的一条更新，
留在宿主。
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from typing import Any
from zoneinfo import ZoneInfo

from ..contracts.delivery import PENDING
from ..contracts.records import EventOutboxEntry, StoredObservation
from ..manifest.types import SignalDefinition
from .types import EventDefinition, Lifecycle

STEPS_DAILY_TOTAL = "steps_daily_total"
#: ``steps`` 信号上这条规则要的三个可选字段（kit 0.12.0 起在 manifest 里声明）。
WINDOW_FIELDS = ("local_date", "window_started_at", "window_ended_at")

_UTC = dt_timezone.utc
_INT64_MAX = 2**63 - 1


def steps_daily_total_definition(namespace: str) -> EventDefinition:
    """规则定义，``definition_id`` 为 ``f"{namespace}.steps_daily_total"``，v1。

    ``namespace`` 必须是宿主一直在用的前缀：换前缀等于换规则，基线从头开始。
    """
    if not namespace or namespace.endswith("."):
        raise ValueError("namespace must be a non-empty prefix without a trailing dot")
    return EventDefinition(
        definition_id=f"{namespace}.{STEPS_DAILY_TOTAL}",
        version=1,
        signal="steps",
        condition_type=STEPS_DAILY_TOTAL,
        field_name="step_count",
        event_type=STEPS_DAILY_TOTAL,
        lifecycle=Lifecycle(scope="forever", fire="every", rearm="never"),
    )


def state_scope(definition: EventDefinition) -> str:
    """基线在规则状态里的 ``scope_key``。"""
    return f"forever@v{definition.version}"


@dataclass(frozen=True)
class DailyStepsTotal:
    """一条被认可的日总量。"""

    step_count: int
    local_date: date
    timezone: str
    window_started_at: datetime
    window_ended_at: datetime

    def as_fact(self) -> dict[str, Any]:
        """事件 ``fact_snapshot`` / 基线里存的 JSON 形状。"""
        return {
            "step_count": self.step_count,
            "local_date": self.local_date.isoformat(),
            "timezone": self.timezone,
            "window_started_at": _json_time(self.window_started_at),
            "window_ended_at": self.window_ended_at.astimezone(_UTC)
            .isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        }


# ---------------------------------------------------------------------------
# 解析：三个字段是字符串，写法沿用线上的宽松度
# ---------------------------------------------------------------------------

_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_DATETIME = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?"
    r"(?:([Zz])|([+-])(\d{2}):?(\d{2}))?"
)
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
# 大于这个数的纯数字按毫秒算，否则按秒（与线上解析器相同的分界）。
_MS_THRESHOLD = 20_000_000_000


def _parse_datetime(value: Any, *, aware: bool = True) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = _datetime_from_text(value)
        if parsed is None:
            return None
    else:
        return None
    if aware and (parsed.tzinfo is None or parsed.utcoffset() is None):
        return None
    return parsed


def _datetime_from_text(text: str) -> datetime | None:
    if _NUMBER.fullmatch(text):
        number = float(text)
        if abs(number) > _MS_THRESHOLD:
            number /= 1000
        try:
            return datetime(1970, 1, 1, tzinfo=_UTC) + timedelta(seconds=number)
        except OverflowError:
            return None
    match = _DATETIME.fullmatch(text)
    if match is None:
        return None
    year, month, day, hour, minute, second, fraction, zulu, sign, off_h, off_m = match.groups()
    tz = None
    if zulu:
        tz = _UTC
    elif sign:
        offset = timedelta(hours=int(off_h), minutes=int(off_m))
        if offset >= timedelta(hours=24):
            return None
        tz = dt_timezone(-offset if sign == "-" else offset)
    try:
        return datetime(
            int(year), int(month), int(day), int(hour), int(minute), int(second or 0),
            int((fraction or "0")[:6].ljust(6, "0")), tzinfo=tz,
        )
    except ValueError:
        return None


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date() if value.time() == time.min else None
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    match = _DATE.fullmatch(value)
    if match:
        try:
            return date(*(int(part) for part in match.groups()))
        except ValueError:
            return None
    parsed = _DATETIME.fullmatch(value) and _datetime_from_text(value)
    if parsed and parsed.time() == time.min:
        return parsed.date()
    return None


def _zone(name: Any) -> ZoneInfo | None:
    if not isinstance(name, str) or name == "localtime":
        return None
    try:
        return ZoneInfo(name)
    except (ValueError, OSError, KeyError):
        return None


def _json_time(value: datetime) -> str:
    text = value.isoformat()
    return text[:-6] + "Z" if value.utcoffset() == timedelta(0) and text.endswith("+00:00") else text


def parse_daily_total(fact: Mapping[str, Any] | None) -> DailyStepsTotal | None:
    """把一份日总量 JSON（来自上报字段或基线）解析回来；不成立返回 ``None``。"""
    if not isinstance(fact, Mapping):
        return None
    count = fact.get("step_count")
    if type(count) is not int or not 0 <= count <= _INT64_MAX:
        return None
    local_date = _parse_date(fact.get("local_date"))
    zone = _zone(fact.get("timezone"))
    start = _parse_datetime(fact.get("window_started_at"))
    end = _parse_datetime(fact.get("window_ended_at"))
    if local_date is None or zone is None or start is None or end is None:
        return None
    midnight = datetime.combine(local_date, time.min, zone).astimezone(_UTC)
    if start.astimezone(_UTC) != midnight or end.astimezone(_UTC) < start.astimezone(_UTC):
        return None
    if end.astimezone(zone).date() != local_date:
        return None
    return DailyStepsTotal(count, local_date, fact["timezone"], start, end.astimezone(_UTC))


def qualify_daily_total(
    row: StoredObservation, *, timezone: str, now: datetime,
) -> DailyStepsTotal | None:
    """这条 ``steps`` 观测能不能算账户时区「今天」的完整日总量（见模块说明）。"""
    if row.availability != "observed" or row.timezone != timezone:
        return None
    values = row.typed_value or {}
    total = parse_daily_total({
        "step_count": values.get("step_count"),
        "local_date": values.get("local_date"),
        "timezone": row.timezone,
        "window_started_at": values.get("window_started_at"),
        "window_ended_at": values.get("window_ended_at"),
    })
    if total is None:
        return None
    zone = ZoneInfo(timezone)
    if (
        total.window_ended_at != row.occurred_at
        or row.occurred_at > now
        or total.local_date != now.astimezone(zone).date()
    ):
        return None
    return total


# ---------------------------------------------------------------------------
# 基线与事件
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Baseline:
    """规则状态里存的基线：最后一条被认可的日总量（撤回后 ``fact`` 为空）。"""

    fact: DailyStepsTotal | None
    observed_at: datetime
    source_event_id: str | None

    def as_state(self) -> dict[str, Any]:
        return {
            "fact": self.fact.as_fact() if self.fact is not None else None,
            "observed_at": _json_time(self.observed_at),
            "source_event_id": self.source_event_id,
        }

    @classmethod
    def from_state(cls, state: Mapping[str, Any]) -> Baseline:
        observed_at = _parse_datetime(state.get("observed_at"))
        raw_fact = state.get("fact")
        fact = parse_daily_total(raw_fact) if raw_fact is not None else None
        if observed_at is None or (raw_fact is not None and fact is None):
            raise ValueError("malformed steps_daily_total baseline")
        return cls(fact, observed_at, state.get("source_event_id"))


def emit_daily_totals(
    storage: Any,
    observations: Sequence[Any],
    *,
    definition: EventDefinition,
    signal: SignalDefinition,
    timezone: str,
    now: datetime,
    archive_definition: Callable[[EventDefinition], None] | None = None,
) -> tuple[str, ...]:
    """对一批**刚接受、未撤回**的观测跑这条规则，返回新入发件箱的事件 id。

    ``storage`` 是 kit 的 StoragePort（用到 ``get_rule_state`` / ``put_rule_state`` /
    ``enqueue_event``）；宿主在与这批观测相同的事务里调用。``observations`` 的每一项
    带 ``.stored``（``StoredObservation``），即 ingest 产出的 ``NormalizedObservation``。
    ``archive_definition`` 传宿主的规则定义历史档（kit 的 definitions provider 上那个
    同名方法）：写规则状态和事件之前先存档，之后的 ingest 才认得出这份规则状态的来历。
    """
    from ..processing.dispatch import event_id_for
    from ..processing.rule_repair import fact_reference

    emitted = []
    scope = state_scope(definition)
    for item in observations:
        row = item.stored
        if row.signal != definition.signal:
            continue
        total = qualify_daily_total(row, timezone=timezone, now=now)
        if total is None:
            continue
        raw = storage.get_rule_state(
            subject_id=row.subject_id, definition_id=definition.definition_id, scope_key=scope,
        )
        old = Baseline.from_state(raw) if raw else None
        if old is not None and row.occurred_at.astimezone(_UTC) < old.observed_at.astimezone(_UTC):
            continue
        if archive_definition is not None:
            archive_definition(definition)
        storage.put_rule_state(
            subject_id=row.subject_id, definition_id=definition.definition_id, scope_key=scope,
            state=Baseline(total, row.occurred_at, row.source_event_id).as_state(),
        )
        if (
            old is not None
            and old.fact is not None
            and old.fact.local_date == total.local_date
            and old.fact.timezone == total.timezone
            and old.fact.step_count == total.step_count
        ):
            continue
        event_id = event_id_for(
            subject_id=row.subject_id, definition=definition, scope=scope,
            trigger=row.observation_id,
        )
        entry = EventOutboxEntry(
            event_id=event_id,
            subject_id=row.subject_id,
            definition_id=definition.definition_id,
            definition_version=definition.version,
            event_type=definition.event_type,
            occurred_at=row.occurred_at,
            detected_at=row.received_at,
            delivery_state=PENDING,
            fact_snapshot=total.as_fact(),
            source=row.source,
            source_event_id=row.source_event_id,
            dedupe_key=event_id,
            fact_dependencies=(fact_reference(row, signal),),
            fact_dependencies_complete=True,
            created_at=row.received_at,
        )
        if storage.enqueue_event(entry):
            emitted.append(event_id)
    return tuple(emitted)


__all__ = [
    "STEPS_DAILY_TOTAL", "WINDOW_FIELDS", "Baseline", "DailyStepsTotal",
    "emit_daily_totals", "parse_daily_total", "qualify_daily_total",
    "state_scope", "steps_daily_total_definition",
]
