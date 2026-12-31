"""来源撤回的处理：记下来、当前值重选、受影响那天重算。

三个动作**必须在同一个事务里**。分开提交会出现"撤回记下了，但当前值还显示着
被删的数值"，而下一轮不会去修 —— 它以为上一轮成功了。

## 当前值重选，和 ``unavailable`` 正好相反

    unavailable   传感器暂时读不到 → **保留**上一个可靠值当 last_known
                  agent 能说"你上次是 70kg，现在读不到了"

    撤回          用户把那条记录删了 → **重选**下一条仍然有效的
                  agent 不该再知道那个数值。那天的趋势有个缺口，
                  不是"那天是 70kg"

所以不能复用 ``availability`` 那条路 —— 那条路的既有行为会把被删的数值
当成 last_known 继续显示，正是撤回最不该发生的事。

## 重选挑哪一条

同一维度上，剩下的观测里 ``occurred_at`` 最新的那条 ``observed``。
一条都不剩就写成"没有有效样本"，**不是**留着旧值。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Iterable, Sequence

from ..contracts.records import CurrentProjection
from ..contracts.retraction import Retraction
from ..manifest.types import SignalDefinition
from ..ports.storage import StoragePort
from ..contracts.errors import RetryableProjectionError
from ..contracts.mutation import (current_key, aggregate_generation_key,
                                  aggregate_key, canonical_keys, event_key)


#: 当前值写入撞车时重读重判几次。和 ingest 那条路同一个数量级 ——
#: 撤回和一次正常上报同时到达是完全正常的。
_MAX_CAS_RETRIES = 3


@dataclass
class RetractionOutcome:
    """这一轮做了什么。

    ``affected_days`` 是 ``(subject, signal, day)`` 三元组，**不是计数** ——
    调用方要拿它去重算那几天的聚合。只给数字的话它知道"有三天要重算"
    却不知道是哪三天。
    """

    recorded: int = 0
    reselected: int = 0
    #: Legacy compatibility field, always 0: exhausted CAS now raises and rolls
    #: back the entire retraction, rather than returning a partially applied job.
    contended: int = 0
    affected_days: set[tuple[str, str, date]] = field(default_factory=set)
    #: 同事务失效并脱敏的事件数；端口缺失/失败会回滚整个操作。
    scrubbed_events: int = 0
    #: 撤回记下了，但信号不在 manifest 里，没法重选。
    unknown_signals: list[str] = field(default_factory=list)


def apply_retractions(
    storage: StoragePort,
    retractions: Sequence[Retraction],
    *,
    signals: dict[str, SignalDefinition],
    now: datetime,
    on_affected_day: Callable[[str, str, date], None] | None = None,
    definitions_for=None, definition_at=None, extra_evaluators=None,
) -> RetractionOutcome:
    """记下撤回，重选当前值，报出受影响的日期。

    **受影响日期是返回值的一部分，不只是个计数。** 调用方要拿它去
    ``recompute_aggregates`` —— 只给个数字的话，它知道"有三天要重算"却
    不知道是哪三天，于是要么全量重算、要么什么都不做。早先就是后者：
    撤回记下了，而已经存着的日聚合原封不动。
    """
    outcome = RetractionOutcome()

    from .pipeline import aggregation_version_for
    from .mutation import _written_days, persisted_current_dimensions, retraction_fact_identity

    # Preflight the complete batch before a transaction or any write. The
    # raw-source-ID deletion protocol cannot operate on fallback Fact identity.
    identities = {r: retraction_fact_identity(r, signals.get(r.signal)) for r in retractions}

    with storage.mutation_transaction() as mutation:
        mutation.acquire(canonical_keys([key for key, _ in identities.values()]))
        affected = {(r.subject_id, r.signal, r.source, r.source_event_id): _affected_days(storage, r)
                    for r in retractions}
        # Detail retention can make _affected_days empty. Durable Fact identity
        # still knows which projection date became suspect; include it before
        # aggregate locks so the same transaction can mark coverage incomplete.
        for r in retractions:
            key = (r.subject_id, r.signal, r.source, r.source_event_id)
            for identity in storage.list_identities(
                    subject_id=r.subject_id, signal=r.signal, source=r.source,
                    fact_key=identities[r][1]):
                if identity.fact_key == identities[r][1] and identity.effective_local_date:
                    affected[key].add(identity.effective_local_date)
        current_resources = set()
        backfills = {}
        for r in retractions:
            sig = signals.get(r.signal)
            if sig is None:
                continue
            dimensions, updates = persisted_current_dimensions(
                storage, sig, subject=r.subject_id, source=r.source,
                event_id=r.source_event_id,
                fact_digest=identities[r][1])
            current_resources.update(current_key(r.subject_id, r.signal, dimension)
                                     for dimension in dimensions)
            for update in updates:
                backfills[(update.subject_id, update.signal, update.source,
                           update.source_event_identity_digest)] = update
        mutation.acquire(canonical_keys(list(current_resources)))
        mutation.acquire(canonical_keys([
            aggregate_generation_key(r.subject_id, r.signal, "daily")
            for r in retractions
        ]))
        active_versions = {}
        for r in retractions:
            active = storage.get_active_aggregate_generation(
                subject_id=r.subject_id, signal=r.signal, aggregation_kind="daily")
            active_versions[(r.subject_id, r.signal)] = (
                active.aggregation_version if active else aggregation_version_for(signals.get(r.signal)))
        mutation.acquire(canonical_keys([
            aggregate_key(subject, signal, day, "daily", active_versions[(subject, signal)])
            for subject, signal, day in _written_days(
                {(r.subject_id, r.signal, day) for r in retractions
                 for day in affected[(r.subject_id, r.signal, r.source, r.source_event_id)]},
                signals, active_versions)
        ]))
        from .rule_repair import repair_scopes, repair_keys, rebuild_rules
        plans = {}
        planned_days = {}
        for r in retractions:
            # Includes durable dates even when details expired.
            days = set(affected[(r.subject_id, r.signal, r.source, r.source_event_id)])
            plans[r] = repair_scopes(storage, subject=r.subject_id, signal=r.signal,
                                     definitions=definitions_for(r.subject_id) if definitions_for else (),
                                     definition_at=definition_at, days=days or None)
            planned_days[r] = days or None
        mutation.acquire(canonical_keys([key for r, scopes in plans.items()
                                          for key in repair_keys(r.subject_id, scopes)]))
        mutation.acquire(canonical_keys([event_key(r.subject_id, r.signal) for r in retractions]))
        from ..contracts.errors import RetryableMutationError
        for r in retractions:
            refreshed = repair_scopes(storage, subject=r.subject_id, signal=r.signal,
                                       definitions=definitions_for(r.subject_id) if definitions_for else (),
                                       definition_at=definition_at, days=planned_days[r])
            if not set(repair_keys(r.subject_id, refreshed)) <= set(repair_keys(r.subject_id, plans[r])):
                raise RetryableMutationError("RuleState scope set changed during retraction planning")
        for update in backfills.values():
            storage.backfill_identity(update)
        for r in retractions:
            # 🔴 已经记过**不等于收尾做完了**。
            #
            #    原来是 `记过了 → continue`：而第一次很可能正是崩在后面的
            #    重算那一步 —— 撤回提交了、聚合还是被删掉的那个数字，重试
            #    进来直接跳过，于是永远补不回来（外部审查 F3）。
            #    下面这些（重选当前值、报受影响日期、重算）都是幂等的，
            #    重做一遍没有副作用；跳过才有。
            outcome.recorded += 1 if storage.record_retraction(r) else 0
            sig = signals.get(r.signal)
            if sig is None:
                # 信号不在 manifest 里：撤回照样记下（它是事实），
                # 但没法重选 —— 不知道这个信号的当前值长什么样。
                outcome.unknown_signals.append(r.signal)
                continue
            for day in affected[(r.subject_id, r.signal, r.source, r.source_event_id)]:
                outcome.affected_days.add((r.subject_id, r.signal, day))
                if on_affected_day is not None:
                    # 🔴 **在同一个事务里重算。** 放到事务外面的话，撤回提交了、
                    #    重算崩了，两边就再也对不上，而下一轮以为上一轮成功了。
                    on_affected_day(r.subject_id, r.signal, day)
            # Required: remove every previous/current dependency and prevent
            # an unstarted event from escaping to WakePort in the same commit.
            outcome.scrubbed_events += storage.scrub_event_snapshots(
                subject_id=r.subject_id, signal=r.signal, source=r.source,
                source_event_id=r.source_event_id, now=now,
            )

            state = _reselect_current(storage, r, sig, now=now)
            if state == "reselected":
                outcome.reselected += 1

        # Batch tombstones land before replay, so order cannot change the result.
        for subject, signal in {(r.subject_id, r.signal) for r in retractions}:
            sig = signals.get(signal)
            if sig is None:
                continue
            scopes = {(did, scope): (did, scope, definition)
                      for r, plan in plans.items() if (r.subject_id, r.signal) == (subject, signal)
                      for did, scope, definition in plan}
            rebuild_rules(storage, subject=subject, signal=sig, scopes=list(scopes.values()),
                          extra_evaluators=extra_evaluators)

    return outcome


def _affected_days(storage: StoragePort, r: Retraction) -> set[date]:
    """被撤回的那条事实落在哪几天。

    一条事实通常只落一天，但跨午夜的睡眠/运动会被切成两天 ——
    只重算一天会留下另一半错的。

    ``current_only`` 的信号没有观测，返回空集：它们本来也没有日聚合。
    """
    if not hasattr(storage, "list_observations"):
        return set()
    page = _all_observations(storage, r.subject_id, r.signal)
    return {o.effective_local_date for o in page
            if (o.source, o.source_event_id) == (r.source, r.source_event_id)}


def _all_observations(storage: StoragePort, subject_id: str, signal: str) -> list:
    rows, cursor = storage.list_observations(
        subject_id=subject_id, signal=signal, cursor=None, limit=500)
    page = list(rows)
    while cursor:
        more, cursor = storage.list_observations(
            subject_id=subject_id, signal=signal, cursor=cursor, limit=500)
        page.extend(more)
    return page


def _value_digest(value, availability: str) -> str:
    """和正常写入那条路用同一个算法算内容指纹 —— 两边算不一样就没意义了。"""
    from .normalize import _canonical, _digest

    return _digest(_canonical(value or {}), availability)


def _reselect_current(storage: StoragePort, r: Retraction,
                      sig: SignalDefinition, *, now: datetime) -> str:
    """把当前值重选成下一条仍然有效的。返回做了什么。

    靠 ``CurrentProjection`` 自己带的 ``(source, source_event_id)`` 定位 ——
    **不反查观测**：``current_only`` 的信号压根不写观测，反查得到空，
    于是撤回记下了、当前值纹丝不动。
    """
    for _ in range(_MAX_CAS_RETRIES):
        existing = storage.get_current(
            subject_id=r.subject_id, signals=[r.signal]).get(r.signal) or ()
        hit = [c for c in existing
               if (c.source, c.source_event_id) == (r.source, r.source_event_id)]
        if not hit:
            return "untouched"              # 被撤回的那条不是当前值

        page = (_all_observations(storage, r.subject_id, r.signal)
                if hasattr(storage, "list_observations") else [])
        # 同一条事实的多个修订先收敛成最新那版，再挑候选。
        # 只按时间挑的话，用户**已经改掉**的旧版本可能被选回来当当前值
        # （外部审查 F10）。和重算用的是同一条规则，不各挑各的。
        page = canonical_revisions(page, sig)
        retracted = {(x.source, x.source_event_id)
                     for x in storage.list_retractions(
                         subject_id=r.subject_id, signal=r.signal)}

        lost = False
        for current in hit:
            pool = [o for o in page
                    if o.availability == "observed"
                    and (o.source, o.source_event_id) not in retracted
                    and sig.dimension_key_for(o.typed_value) == current.dimension_key]
            pool.sort(key=lambda o: (o.occurred_at, o.observation_id))
            winner = pool[-1] if pool else None
            ok = storage.compare_and_put_current(
                CurrentProjection(
                    subject_id=r.subject_id,
                    signal=r.signal,
                    dimension_key=current.dimension_key,
                    # 🔴 一条都不剩时写 None，**不是**留着被撤回的那个值。
                    # 留着的话 agent 会继续说出一个用户已经删掉的数字。
                    typed_value=winner.typed_value if winner else None,
                    availability="observed" if winner else "no_data",
                    observed_at=winner.occurred_at if winner else r.observed_at,
                    received_at=now,
                    # 🔴 按**这个值自己的观测时刻**算过期，不是写死 None。
                    #    写死 None 等于说"这个值永远算数"：用户 2026 年称过
                    #    一次、2028 年问"我现在多重"，agent 会把那个两年前的
                    #    数字当成现在的说出来（外部审查 F10）。
                    expires_at=(
                        winner.occurred_at + timedelta(seconds=sig.current_ttl_sec)
                        if winner is not None and sig.current_ttl_sec > 0 else None
                    ),
                    source_observation_id=winner.observation_id if winner else None,
                    source=winner.source if winner else None,
                    source_event_id=winner.source_event_id if winner else None,
                    source_revision=winner.source_revision if winner else None,
                    timezone=winner.timezone if winner else None,
                    timezone_source=winner.timezone_source if winner else "missing",
                    source_units=winner.source_units if winner else {},
                    source_values=winner.source_values if winner else {},
                    version=current.version + 1,
                    # 指纹描述的必须是**它自己**。照抄被删掉那条的指纹，
                    # 等于给靠指纹判"值变没变"的下游一个错的判据。
                    content_digest=_value_digest(
                        winner.typed_value if winner else None,
                        "observed" if winner else "no_data",
                    ),
                ),
                expected_version=current.version,
            )
            if not ok:
                # 有人在我们读之后写了。**不能报告成功** —— 早先忽略这个
                # 返回值，于是并发下会出现"撤回说重选完了、当前值还是旧的"。
                lost = True
                break
        if not lost:
            return "reselected"
    raise RetryableProjectionError("current", r.signal, _MAX_CAS_RETRIES)


__all__ = ["apply_retractions", "RetractionOutcome"]


def drop_retracted(storage: StoragePort, rows: list, *,
                    subject_id: str, signal: str) -> list:
    """去掉来源已经撤回的那些观测。

    **不是把观测删掉，是折聚合时不算它。** 观测留着，"那天曾经有条记录、
    后来被来源删了"才答得出来；抹掉的话那天只是凭空少一块，没人说得清为什么。

    宿主没实现撤回端口时原样返回 —— 那等于"从不撤回"，是安全的那一边：
    宁可多留一条已经被删的旧数据，也不要因为端口缺失把好数据当成撤回删掉。
    """
    ids = {o.source_event_id for o in rows if o.source_event_id}
    if not ids:
        return rows
    lookup = getattr(storage, "list_retractions", None)
    if lookup is None:
        return rows
    # 🔴 (source, id) 成对比，不能只比 id。同一个 subject 下 iOS 和 Google
    # 完全可能用同一个 source_event_id —— 只比 id 的话，撤回 iOS 那条会
    # 把 Google 那条一起从聚合里踢掉。
    retracted = {(r.source, r.source_event_id) for r in lookup(
        subject_id=subject_id, signal=signal, source_event_ids=sorted(ids))}
    if not retracted:
        return rows
    return [o for o in rows
            if (o.source, o.source_event_id) not in retracted]


def is_retracted(storage: StoragePort, *, subject_id: str, signal: str,
                 source: str, source_event_id: str | None) -> bool:
    """这条事实是不是已经被来源撤回过了。

    用在**收数据的入口**：撤回先到、原样本后到是常态（重传、乱序、补传）。
    不查的话这条后到的样本会被当成一条新事实，当前值和日聚合又变回那个
    已经被用户删掉的数 —— 用户在健康 app 里删了，过一会儿它自己回来了
    （外部审查 F2）。
    """
    if not source_event_id:
        return False
    lookup = getattr(storage, "list_retractions", None)
    if lookup is None:
        return False
    return any(
        x.source == source and x.source_event_id == source_event_id
        for x in lookup(subject_id=subject_id, signal=signal,
                        source_event_ids=[source_event_id])
    )


def _revision_key(raw: object) -> tuple[int, str]:
    """修订号的比较键。数字按数字比，其余按字符串比，两者不混。

    ``"10"`` 和 ``10`` 是不同的东西：全按字符串比的话 ``"10" < "9"``，
    第 10 版会被第 9 版盖掉。所以数字排一档、字符串排另一档，
    并且**数字档永远小于字符串档**——不给两个不可比的值编一个假的顺序。
    """
    if raw is None:
        return (0, "")
    text = str(raw)
    try:
        return (1, f"{int(text):020d}")
    except ValueError:
        return (2, text)


def canonical_revisions(rows: list, sig: SignalDefinition) -> list:
    """同一件源事实的多个修订，只留最新那一版。

    ``source_revision`` 原来只用在当前值上（高版本替换低版本），**历史和聚合
    完全没用它**。于是修订过的那天会同时折进错值和改正值：

        体重 70.5kg（revision 1）→ 用户在健康 app 里改成 68.5（revision 2）
        重算那天 → 两条都在 → 平均值 69.5，一个从来没发生过的数字

    而且这个错**只有重算时才现形**：当前值那条路是对的，所以"改过之后当前
    显示对了"会让人以为整条链路都对了。

    只对按 ``source_event_id`` 定身份的信号生效 —— 别的信号一条观测就是
    一件独立的事，本来就不该合并。
    """
    if sig.identity_strategy != "source_event_id":
        return rows
    # 🔴 分组键必须带 **source**，和「哪条被撤回了」用的是同一个身份边界。
    # 只按 id 分组：同一个 subject 下 iOS 和 Google 碰巧用了同一个
    # source_event_id 时，Google 那条会被当成 iOS 那条的旧修订丢掉；
    # 等后面再按 (source,id) 排除被撤回的 iOS，有效的 Google 已经不在了,
    # 那天的聚合直接变空（外部审查 F7）。
    groups: dict[tuple[str, str], list] = {}
    for o in rows:
        if o.source_event_id is not None:       # 没有源身份的，各算各的
            groups.setdefault((o.source, o.source_event_id), []).append(o)

    winners = set()
    for key, members in groups.items():
        # **一组里全都没有修订号 = 没有"哪版更新"的信息，一条都不合并。**
        # 合并的话就等于替这些观测编一个"后来的覆盖先来的"的顺序，而那正好
        # 是 `cumulative` 现在**不**采用的规则（它取 max）—— 重算和增量折叠
        # 会给出两个不同的数，同一份数据看你从哪条路读。
        # 修订语义该不该改成"最新的赢"是另一件事，得先定，不能从这里溜进去。
        if all(o.source_revision is None for o in members):
            winners.update(id(o) for o in members)
            continue
        best = max(members, key=lambda o: (_revision_key(o.source_revision),
                                           o.occurred_at, o.observation_id))
        winners.add(id(best))
    return [o for o in rows if o.source_event_id is None or id(o) in winners]
