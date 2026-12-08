"""上次醒来之后，设备上真变了什么 —— 压成一张给模型读的短纸条。

吃的是 manifest 新格式（按信号存的观测 + 规则产出的事件），不是旧的按日
文档；旧面板 ``history.cross_domain_recent`` / ``glance`` 原样保留，给仍钉
旧版本、仍喂旧形状的宿主用。

纯函数：不碰存储、不读时钟。分两步：``detect_changes`` 判断哪些领域变了、变成了什么
（结构化的 ``Change``，不带措辞）；``render_change_note`` 是默认的英文措辞。宿主想改措辞
就自己渲染 ``Change``，不必等 kit 发版。``change_note`` = 两步连起来。

宿主把这个窗口里的事件和观测读好交进来，这里只决定哪些领域变了、每个领域最多写一行。没变的领域一个字不写；整个窗口
什么都没变，就没有纸条（返回 ``None``）。

这里**不重新判断**"算不算到了一个地方""算不算回来了"：那是规则层已经做过
的决定，产出了事件。这里只看两件事：

    状态类信号（城市、在听什么、天气、专注）   窗口开始前的值 ≠ 窗口里最新的值
    记录类信号（睡眠、运动……）                 窗口里到了新记录

记录类观测交进来之前，宿主已经把它们化成"有效事实"：修订过的只算一次，
撤回的不交进来。窗口里的事件如果被宿主截断了（只取了前 N 条），用
``events_truncated`` 告诉这里，数量会写成 "N+" 而不是假装是总数。

纸条的文字是**给模型看的**，改任何一个字都会改变模型的输入；宿主依赖它
逐字稳定（也依赖它稳定来命中 prompt cache）。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

#: 从用户起的名字（地点、歌名、App）里最多抄多少字。
TEXT_LIMIT = 80
#: 短于这个的睡眠是小憩或还在同步的碎片，不算"一晚"。
SLEEP_MINIMUM_MINUTES = 20

STATE_SIGNALS = ("location_city", "music_playback", "weather", "focus_state")
RECORD_SIGNALS = (
    "proximity_anchor",
    "presence_recovery",
    "health_sleep",
    "health_workout",
)
#: 宿主要为一张纸条读的全部信号（事件依赖的信号见 ``EVENT_SIGNALS``）。
NOTE_SIGNALS = STATE_SIGNALS + RECORD_SIGNALS

#: 每种事件依赖哪个信号的权限：权限撤了，宿主就不该把这类事件交进来。
#: 事件类型来自 ``rules.defaults`` 的默认规则；宿主用自己的规则时，事件类型得和它们同名。
EVENT_SIGNALS: Mapping[str, str] = {
    "arrived_at_anchor": "proximity_anchor",
    "unlock_after_absence": "presence_recovery",
    "photo_added": "photo_library_added",
    "broadcast_opened": "broadcast",
    "broadcast_closed": "broadcast",
}

_STAGED_SLEEP = frozenset({"core", "deep", "rem"})
#: 用户没给地点起名时，设备拿来当标签的占位词。
_UNNAMED_ANCHORS = frozenset({"wifi", "bluetooth"})


@dataclass(frozen=True, slots=True)
class ChangeEvent:
    """窗口里的一条事件：类型、发生时间、规则产出的 fact。"""

    kind: str
    occurred_at: datetime
    fact: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ChangeObservation:
    """一条观测：哪个信号、什么时候、值（manifest 新格式的 typed value）。"""

    signal: str
    occurred_at: datetime
    value: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ChangeWindow:
    """一次醒来看到的窗口：窗口里收到的事件和记录，以及每个状态在窗口开始前的值。"""

    now: datetime
    events: Sequence[ChangeEvent] = ()
    events_truncated: bool = False
    before: Mapping[str, ChangeObservation] = field(default_factory=dict)
    during: Mapping[str, Sequence[ChangeObservation]] = field(default_factory=dict)


def _text(value: Any) -> str | None:
    """用户起的名字压成一行；没东西可写时返回 None。"""

    if not isinstance(value, str):
        return None
    flat = " ".join(value.split())
    if not flat:
        return None
    return flat if len(flat) <= TEXT_LIMIT else flat[: TEXT_LIMIT - 1].rstrip() + "…"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def _duration(minutes: float) -> str:
    whole = int(minutes)
    hours, rest = divmod(whole, 60)
    if hours and rest:
        return f"{hours}h {rest}m"
    return f"{hours}h" if hours else f"{rest}m"


def _ago(now: datetime, then: datetime) -> str:
    minutes = max(0, int((now - then).total_seconds() // 60))
    return "just now" if minutes < 1 else f"{_duration(minutes)} ago"


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _latest(window: ChangeWindow, signal: str) -> ChangeObservation | None:
    rows = window.during.get(signal) or ()
    return max(rows, key=lambda row: row.occurred_at) if rows else None


def _state(window: ChangeWindow, signal: str) -> ChangeObservation | None:
    """状态类信号在窗口里的最新读数 —— 除非基线比它还新。

    迟到同步上来的读数描述的是更早的时刻：不能把它当成"现在"，再报成一次
    "从已知状态变走了"。
    """

    latest, previous = _latest(window, signal), window.before.get(signal)
    if latest is None or (previous is not None and latest.occurred_at <= previous.occurred_at):
        return None
    return latest


def _of_kind(window: ChangeWindow, *kinds: str) -> list[ChangeEvent]:
    return sorted(
        (event for event in window.events if event.kind in kinds), key=lambda e: e.occurred_at
    )


def _anchor_name(value: Any) -> str | None:
    name = _text(value)
    return None if name is None or name.casefold() in _UNNAMED_ANCHORS else name


# ---------------------------------------------------------------------------
# 判断：每个领域变没变，变成了什么 —— 结构化，不带措辞
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Change:
    """一个领域的一次变化。

    ``line``   哪一种（``NOTE_LINES`` 里的名字）
    ``at``     变化发生的时刻（渲染成"多久前"用；城市、天气、在听不写时间）
    ``facts``  变成了什么，按领域：

        arrival       place: 用户起的地点名，没起名为 None
        city          now, was: 城市名
        back          away_seconds: 离开了多久，不可信时为 None
        photos        count: 张数；at_least: 事件被截断，count 只是下限
        music         title, artist: 至少一个不为 None
        sleep         minutes: 睡了多久；ended_at: 结束时刻，未知为 None
        workout       kind: 运动类型或 None；minutes: 时长或 None；ended_at: 结束时刻
        weather       now, was: 天气状况
        focus         active: 现在开着没有
        screen_share  active: 现在在共享没有

    用户起的名字（地点、歌名、城市、运动类型）已经压成一行、截到 ``TEXT_LIMIT``。
    """

    line: str
    at: datetime | None
    facts: Mapping[str, Any]


def _arrival(window: ChangeWindow) -> Change | None:
    arrivals = _of_kind(window, "arrived_at_anchor")
    if not arrivals:
        return None
    last = arrivals[-1]
    anchor = last.fact.get("current")
    label = next(
        (
            _text(row.value.get("label"))
            for row in sorted(
                window.during.get("proximity_anchor") or (),
                key=lambda row: row.occurred_at,
                reverse=True,
            )
            if row.value.get("anchor_id") == anchor and _anchor_name(row.value.get("label"))
        ),
        None,
    )
    return Change("arrival", last.occurred_at, {"place": label})


def _city(window: ChangeWindow) -> Change | None:
    latest, previous = _state(window, "location_city"), window.before.get("location_city")
    if latest is None or previous is None:
        return None
    now_in, was_in = _text(latest.value.get("locality")), _text(previous.value.get("locality"))
    if now_in is None or was_in is None or now_in.casefold() == was_in.casefold():
        return None
    return Change("city", latest.occurred_at, {"now": now_in, "was": was_in})


def _back(window: ChangeWindow) -> Change | None:
    returns = _of_kind(window, "unlock_after_absence")
    if not returns:
        return None
    record = _latest(window, "presence_recovery")
    away = _number(record.value.get("absence_seconds")) if record is not None else None
    return Change("back", returns[-1].occurred_at, {"away_seconds": away})


def _photos(window: ChangeWindow) -> Change | None:
    added = _of_kind(window, "photo_added")
    if not added:
        return None
    return Change(
        "photos",
        added[-1].occurred_at,
        {"count": len(added), "at_least": window.events_truncated},
    )


def _music(window: ChangeWindow) -> Change | None:
    latest = _state(window, "music_playback")
    if latest is None or latest.value.get("playback_state") != "playing":
        return None
    title, artist = _text(latest.value.get("title")), _text(latest.value.get("artist"))
    if title is None and artist is None:
        return None
    previous = window.before.get("music_playback")
    if previous is not None and previous.value.get("playback_state") == "playing":
        was = _text(previous.value.get("artist"))
        # 同一个艺人接着放是同一段收听，不算变化。
        if artist is not None and was is not None and artist.casefold() == was.casefold():
            return None
    return Change("music", latest.occurred_at, {"title": title, "artist": artist})


def _sleep(window: ChangeWindow) -> Change | None:
    rows = [
        row
        for row in window.during.get("health_sleep") or ()
        if row.value.get("stage") not in (None, "awake", "unknown")
    ]
    # 一个来源报一晚，要么按分期报，要么报一整段 "asleep"；两种都算会翻倍。
    staged = [row for row in rows if row.value.get("stage") in _STAGED_SLEEP]
    counted = staged or rows
    minutes = sum(_number(row.value.get("duration_minutes")) or 0.0 for row in counted)
    if minutes < SLEEP_MINIMUM_MINUTES:
        return None
    ended = max(
        (end for row in counted if (end := _timestamp(row.value.get("end_at"))) is not None),
        default=None,
    )
    return Change("sleep", ended, {"minutes": minutes, "ended_at": ended})


def _workout(window: ChangeWindow) -> Change | None:
    latest = _latest(window, "health_workout")
    if latest is None:
        return None
    ended = _timestamp(latest.value.get("end_at")) or latest.occurred_at
    facts = {
        "kind": _text(latest.value.get("workout_type")),
        "minutes": _number(latest.value.get("duration_minutes")),
        "ended_at": ended,
    }
    return Change("workout", ended, facts)


def _weather(window: ChangeWindow) -> Change | None:
    latest, previous = _state(window, "weather"), window.before.get("weather")
    if latest is None or previous is None:
        return None
    now_is, was = _text(latest.value.get("condition")), _text(previous.value.get("condition"))
    if now_is is None or was is None or now_is.casefold() == was.casefold():
        return None
    return Change("weather", latest.occurred_at, {"now": now_is, "was": was})


def _focus(window: ChangeWindow) -> Change | None:
    latest, previous = _state(window, "focus_state"), window.before.get("focus_state")
    if latest is None or previous is None:
        return None
    now_on, was_on = latest.value.get("is_active"), previous.value.get("is_active")
    if not isinstance(now_on, bool) or not isinstance(was_on, bool) or now_on == was_on:
        return None
    return Change("focus", latest.occurred_at, {"active": now_on})


def _screen_share(window: ChangeWindow) -> Change | None:
    edges = _of_kind(window, "broadcast_opened", "broadcast_closed")
    if not edges:
        return None
    last = edges[-1]
    return Change("screen_share", last.occurred_at, {"active": last.kind == "broadcast_opened"})


_DETECT = {
    "arrival": _arrival,
    "city": _city,
    "back": _back,
    "photos": _photos,
    "music": _music,
    "sleep": _sleep,
    "workout": _workout,
    "weather": _weather,
    "focus": _focus,
    "screen_share": _screen_share,
}
#: 纸条能写的每一种行，按写出的顺序。宿主可以关掉任意几种。
NOTE_LINES = tuple(_DETECT)


def detect_changes(
    window: ChangeWindow, *, lines: Sequence[str] = NOTE_LINES
) -> tuple[Change, ...]:
    """这个窗口里变了的领域，按 ``NOTE_LINES`` 的顺序；``lines`` 之外的一概不看。"""

    return tuple(
        change for name, detect in _DETECT.items() if name in lines and (change := detect(window))
    )


# ---------------------------------------------------------------------------
# 默认渲染：英文纸条。宿主想换措辞就自己渲染 Change，不必改 kit。
# ---------------------------------------------------------------------------


def _render_arrival(change: Change, now: datetime) -> str:
    place = change.facts["place"] or "a place they have not named"
    return f"arrived at {place} ({_ago(now, change.at)})"


def _render_city(change: Change, now: datetime) -> str:
    return f"city: now {change.facts['now']} (was {change.facts['was']})"


def _render_back(change: Change, now: datetime) -> str:
    away = change.facts["away_seconds"]
    after = f"after {_duration(away / 60)} away" if away and away >= 60 else "after time away"
    return f"back in the app {after} ({_ago(now, change.at)})"


def _render_photos(change: Change, now: datetime) -> str:
    count = str(change.facts["count"]) + ("+" if change.facts["at_least"] else "")
    noun = "photo" if count == "1" else "photos"
    return f"{count} {noun} added to their library ({_ago(now, change.at)})"


def _render_music(change: Change, now: datetime) -> str:
    parts = (change.facts["title"], change.facts["artist"])
    return f"listening to {' by '.join(part for part in parts if part)}"


def _render_sleep(change: Change, now: datetime) -> str:
    ended = change.facts["ended_at"]
    tail = f", ended {_ago(now, ended)}" if ended is not None and ended <= now else ""
    return f"new sleep record: about {_duration(change.facts['minutes'])} asleep{tail}"


def _render_workout(change: Change, now: datetime) -> str:
    kind = change.facts["kind"] or "workout"
    minutes = change.facts["minutes"]
    length = f", {_duration(minutes)}" if minutes and minutes >= 1 else ""
    ended = change.facts["ended_at"]
    when = f", ended {_ago(now, ended)}" if ended <= now else ""
    return f"new workout record: {kind}{length}{when}"


def _render_weather(change: Change, now: datetime) -> str:
    return f"weather: now {change.facts['now']} (was {change.facts['was']})"


def _render_focus(change: Change, now: datetime) -> str:
    return f"Focus turned {'on' if change.facts['active'] else 'off'} ({_ago(now, change.at)})"


def _render_screen_share(change: Change, now: datetime) -> str:
    verb = "started" if change.facts["active"] else "ended"
    return f"screen sharing {verb} ({_ago(now, change.at)})"


_RENDER = {
    "arrival": _render_arrival,
    "city": _render_city,
    "back": _render_back,
    "photos": _render_photos,
    "music": _render_music,
    "sleep": _render_sleep,
    "workout": _render_workout,
    "weather": _render_weather,
    "focus": _render_focus,
    "screen_share": _render_screen_share,
}

HEADING = "Since your last wake:"


def render_change_note(changes: Sequence[Change], *, now: datetime) -> str | None:
    """默认措辞：标题一行 + 每个变化一行；没有变化返回 None。"""

    if not changes:
        return None
    return "\n".join((HEADING, *(f"- {_RENDER[change.line](change, now)}" for change in changes)))


def change_note(window: ChangeWindow, *, lines: Sequence[str] = NOTE_LINES) -> str | None:
    """这次醒来的纸条（默认措辞）；什么都没变时返回 None。

    ``lines`` 指定哪些种类的变化可以出现；不在里面的，设备报了什么都不写。
    """

    return render_change_note(detect_changes(window, lines=lines), now=window.now)


__all__ = [
    "Change",
    "EVENT_SIGNALS",
    "HEADING",
    "NOTE_LINES",
    "NOTE_SIGNALS",
    "RECORD_SIGNALS",
    "SLEEP_MINIMUM_MINUTES",
    "STATE_SIGNALS",
    "TEXT_LIMIT",
    "ChangeEvent",
    "ChangeObservation",
    "ChangeWindow",
    "change_note",
    "detect_changes",
    "render_change_note",
]
