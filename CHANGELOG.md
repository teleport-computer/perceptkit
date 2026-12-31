# 变更记录

## 0.14.0 — 2026-12-31

睡眠的按天统计改成按整晚归日。**已有用户的历史要重算一次才会变**，步骤见下。

用户看到的变化：

    一晚三段：23:00–23:50、23:50–02:00、02:00–07:00，共 480 分钟
    之前  每段单独归日：前一天 50 分钟，当天 430 分钟
    之后  前一天没有这一晚，当天 480 分钟

- **改动** 相邻分段间隔不超过 3 小时（含）算同一觉，整觉计入最后醒来那天。午睡和夜里
  隔得更远，是另一觉，计入它自己醒来那天；同一天的几觉照旧相加。首尾超过 24 小时的一串
  不当成一觉，退回每段各归各的结束日。
- **改动** 乱序、补传、修订、撤回都会把受影响的几天从明细重算，结果只取决于现在有哪些
  分段。一批上报算一次；读取量只和附近几天有关，不随历史增长。
- **新增** `SignalDefinition.episode_gap_minutes`：只有 `health_sleep` 声明了（180）。运动
  没声明，仍按每次运动自己的结束日。声明它的信号必须永久保留明细，`validate_manifest` 会查。
- **新增** `algorithms.episodes`（`group_episodes` / `episode_days` / `episode_bounds`）：宿主
  要自己挑「最近一晚」时用同一条规则，不用再写一份。
- **新增可选端口** `list_observations_by_local_date`：按本地日期读明细，连同这些记录的其他
  修订。没实现时每批读一遍这个信号的全部明细，结果相同。
- **改动** `recompute_aggregates` 整段只读一遍明细，不再每天读一遍。
- 时间线不变：每段仍显示它自己的日期。

**升级已有用户**：睡眠的统计口径是第 3 版（`aggregation_version_for`），其余信号仍是第 2 版。
正在生效的第 2 版不会被改写，新来的分段也继续按旧口径折进去，直到对这个用户调用

    kit.recompute_aggregates(subject_id=…, signal="health_sleep",
                             start=最早一天, end=最晚一天, now=…)

算完并核对齐全才切换，中途失败继续读旧的；重跑无害。回滚是同一个调用加 `version=2`。范围要盖住
现有统计**和**明细的全部日期。必须等所有进程都升级之后再重算：0.13 的进程会把新分段按旧口径
折进第 3 版。

## 0.13.1 — 2026-12-19

只改读法不改结果：ingest 有两处读取会随用户的永久历史越读越多，改成不再随历史增长。
锁集合、补填、事件、回执都与 0.13.0 逐项相同；没实现新可选端口的宿主行为不变。

用户看到的变化：

    之前  电量、画面变化这类 singleton 信号每来一条，规划 Current 锁时都把这个
          事实的全部历史版本读出来（版本永久保留，每条采样多一条）；一批里每个
          信号还要把这个用户的全部事件和规则状态各读两遍，claim 前再读一遍
    之后  无维度的 latest 信号只读分区未知或不在结构分区里的版本（宿主实现
          可选端口后，正常情况下返回 0 行）；事件和规则状态每个阶段每个用户只读一次

- **新增可选端口** `list_identities_outside_dimension(*, subject_id, signal, source,
  fact_key, dimension_key)`：返回这个事实中 `dimension_key` 为空或不等于给定值的版本。
  宿主没实现时退回 `list_identities` 全量读，再在 kit 里过滤，结果相同。
  `InMemoryStorage` 已实现。
- **改动** `rule_repair.repair_scopes` 接受可选的 `inputs`（`repair_inputs(storage,
  subject)` 的结果）；ingest 的 claim 前检查、加锁规划、加锁后复核三个阶段各读一次，
  由同一批的所有信号共用。加锁后复核仍然重新读取。
- 背景：Rokku 线上一个用户 5 天积累了 7233 条电量版本、649 条事件，
  单次上报 p50 从 1.3 s 涨到 4.2 s。

## 0.13.0 — 2026-12-09

只加不改：新增四条可选的时刻规则和 occurrence 新鲜度上限；原有六条默认规则不变，
钉在旧版本或只选六条的宿主不受影响。

用户看到的变化：

    之前  回到 App 的事件不带离开秒数；睡眠和运动片段迟到补报也可能触发 occurrence
    之后  宿主可另选 `default_moment_definitions(namespace)`，回到 App 的新事件带离开
          秒数；睡眠、运动只在发生时间够近时触发，连续片段由冷却合并

- **新增** `rules.defaults.default_moment_definitions(namespace)`：久别归来、换城市、
  睡醒、运动结束四条规则，由宿主自行加入；`default_wake_definitions` 保持六条原样。
- **新增** occurrence 的可选 `max_age_seconds` 参数：按观测发生时间与接收时间判断，
  过期或缺少可解析发生时间时不触发，也不占用去重键。

## 0.12.0 — 2026-12-09

只加不改：Rokku 线上的「步数今天的完整日总量」规则收进 kit，外加一句文档口径对齐。
钉在旧版本的宿主不受影响。

用户看到的变化：

    之前  「今天走到 8000 步提醒我」要判断一条步数上报是不是今天零点到此刻的完整
          累计 —— 这段判断和基线只在 Rokku 里有一份，steps 的三个窗口字段也是
          Rokku 自己往 manifest 上补的
    之后  `rules.daily_steps`：`steps_daily_total_definition(namespace)`、
          `qualify_daily_total`、`emit_daily_totals`；steps 在 manifest 里正式声明
          `local_date` / `window_started_at` / `window_ended_at` 三个可选字段

- **新增** `perceptkit.rules.daily_steps`。认可条件、自带基线（只记被认可过的日总量，
  不和普通当前值共用）、事件快照形状、基线 JSON 形状都与 Rokku 线上
  `rokku.perception.steps_daily_total` v1 逐字相同：用 Rokku 旧实现对拍 32 万条随机
  上报（含各种时间写法、畸形值、乱序、时区不符），认可结果、基线、事件、存档调用全部
  一致。撤回时把基线 `fact` 置空仍是宿主存储里的一条更新，留在宿主。
- **新增** `steps` 的三个可选字段（`string`、`sensitive`）。不带的老生产方照常可用，
  只是不会被认可为日总量。
- **文档**：README「一句话分工」和「库替你做的判断」改成与实现一致 —— kit 判断变化、
  提供可选默认规则（宿主可用可换），被叫醒之后开不开口由宿主决定。


## 0.11.0 — 2026-12-09

只加不改：两个宿主里各自重复的通用感知逻辑收进 kit —— 变化纸条（判断 + 默认措辞）、
六条默认变化规则；外加天气的一处声明修正。钉在旧版本的宿主不受影响；旧面板
（`history.cross_domain_recent`、`glance`）原样保留。

用户看到的变化：

    之前  宿主想在 agent 醒来时告诉它「上次醒来后手机上变了什么」，kit 只有吃
          旧按日文档的面板；按 manifest 新格式存数据的宿主只能自己再写一份
    之后  `detect_changes(window)` 给出结构化的变化项，`render_change_note` 是默认
          英文措辞（`change_note` = 两步连起来）；宿主想换措辞就自己渲染，不必等 kit 发版

    之前  六条变化规则（到达、回到 App、屏幕共享开/关、画面变化、新照片）在 io 和
          Rokku 里各抄一份，只差 definition_id 前缀
    之后  `rules.defaults.default_wake_definitions(namespace)`，宿主传自己的前缀，
          规则状态和事件 id 不变

    之前  白天「多云 → 下雨」不进时间线（被当成保活重复），纸条的天气行几乎从不出现
    之后  天气状况变了就记一条明细；同一状态的保活上报照旧只刷新当前值

- **新增** `perceptkit.algorithms.change_note`：`ChangeWindow` / `ChangeEvent` /
  `ChangeObservation`（输入）、`Change`（结构化变化项）、`detect_changes`、
  `render_change_note`、`change_note`。纯函数、零 I/O、不读时钟。十种行：到达、城市、
  回到 App、照片、在听、睡眠、运动、天气、专注、屏幕共享；`lines=` 可关掉任意几种。
  默认措辞逐字沿用第一个宿主线上的版本（测试里带验收原文做金标准）。
- **新增** `perceptkit.rules.defaults`：`default_wake_definitions(namespace)` 与事件类型、
  冷却常量。逐字段与两个宿主现有的六条一致（测试逐字段写死）。
- **修正** `weather.condition` 的 `comparison_strategy` 由 `exact` 改为
  `state_change`。原来唯一声明 `state_change` 的字段是 `is_daylight`，于是只要白天
  / 黑夜没变，天气状况变了也只刷新当前值、不写明细。payload 形状、保留期、聚合
  都不变；升级后天气明细会比以前多（每次状况变化一条，上限仍是 7 天保留）。

## 0.10.0 — 2026-09-29

This release closes the D01–D14 consistency contract. User-visible outcomes:

- Multiple real facts no longer disappear because they share a timestamp or
  signal. Current, timeline and daily aggregates each keep their own declared
  meaning.
- Reports are immutable delivery batches; corrections belong to fact revisions.
  Exact retries are durable duplicates, while changed content under the same
  report ID fails as a typed conflict.
- Ingest, correction and retraction use one transactional ownership protocol.
  A failed projection cannot leave an accepted fact with stale Current,
  aggregate, rule state or outbox state.
- Retracting or correcting a trigger rebuilds RuleState, invalidates unsent
  effects, and removes stale values from delivered-event snapshots while
  retaining the external-delivery audit.
- Aggregate generations publish only after complete coverage is proven and an
  atomic active-generation switch succeeds. Irrecoverable history is explicitly
  incomplete and excluded from trend baselines.
- Definition history is a production persistence contract, so a restarted Kit
  can still explain events produced by an older rule version.

### Current/export cutover

- Public Current has one shape: `signal -> entries[]`, ordered by dimension key;
  TTL, availability and privacy remain independent per dimension. Last-known also
  returns entries, and empty/no-current signals return `[]`.
- Export preserves all Current dimensions, renames `pending_events` to `events`
  (all delivery states), drains every collection or proves cap+1 before reporting
  truncation, and applies explicit time windows to aggregates/events/conflicts.
- Conflict and aggregate storage reads add optional bounded pagination. Full
  contract and Host migration checklist: [v0.10 Current/export](docs/current-export-v010.md).
- Report receipts now persist sanitized per-observation failures. Mixed and
  all-invalid Reports are accepted durable outcomes; valid siblings commit and
  exact replay returns duplicate/applied=0 with the original item evidence.
  Each item carries one closed machine code; diagnostic text never drives
  recovery. Whole-batch preflight rejection and Report digest conflict remain
  separate. A two-phase restart conformance must run from separate interpreters
  over the same durable backend, so module/global caches cannot create a false
  durability result.

### Conflict, units and timezone contract

- Pending Fact/anomaly conflicts now persist as queryable ConflictRecords;
  strictly higher valid source revisions resolve them atomically with acceptance.
- Per-field `units` converts before canonical range/jump checks. Original unit
  evidence persists separately; implausible jumps cannot advance projections.
- Explicit invalid IANA timezone rejects one observation; only omission can use
  Host fallback, with persisted attribution source. Adapter migrations and
  conformance obligations: [conflicts, units and timezone](docs/conflicts-units-timezone.md).

## 0.9.0 — 2026-09-23

**外部审查（2026-09-14 / 09-17 / 09-21）里能在库内修的，全部修完。**

用户看到的变化：

    之前  在健康 app 里删掉一条体重 → 历史和导出里那个数字照样在；
          删完手机补传一次，它自己变回当前值
    之后  历史里留一条"这里有过记录、被删了"，没有数字；补传也不会复活

    之前  昨晚 30 分钟 + 45 分钟两段 → 说"睡了 30 分钟"；补传一次 → 说"60 分钟"
    之后  75 分钟，补传多少次都是 75

    之前  "导出我的全部数据" 第 501 条起静默消失，永久保存的日统计一条不给
    之后  全给；真设了上限会逐项标出来

    之前  两年前称过一次、中间删过一条 → 问"我现在多重"，报两年前那个数
    之后  过期了就说是哪年的，不冒充现在

逐条（原报告编号）：

- **F1** 同一晚两段同阶段睡眠只留第一段。`state_change` 去重本意是挡 iOS 每 5
  分钟一次的保活上报，但带稳定样本 id 的信号每条都是独立事实 —— 那类不再走
  状态去重。
- **F2** 撤回之后历史/导出仍返回原值，且迟到样本能把它复活。读取侧改成
  行留着、数值不给（标 `retracted`）；收取侧入口先查撤回记录。
- **F3** 记撤回和重算分两个事务，重试还直接跳过收尾。改成同一个事务，
  且重复撤回不跳过幂等收尾。
- **F4** `evaluate_daily` / `evaluate_absence` 没包事务，状态先提交、事件写
  失败后那次提醒永远不发。两个入口都包上。
- **F5** 投递身份含 `occurred_at`，宿主重传换个时刻就重复累加。带稳定样本 id
  时身份不含时刻。**连带改了 `observation_id`**，入口同时查新旧两个摘要兜住
  已落库的数据。
- **F7** 折聚合按 id 分组不看来源，撤回一个来源会清空另一个来源的当天聚合。
  分组键改成 `(source, source_event_id)`。
- **F9** 导出只取第一页、且不含日聚合。改成读到底 + 带上日聚合；截断时在
  `truncated` 里逐项列出。
- **F10** 撤回后重选出来的当前值：永不过期、指纹照抄被删那条、候选没先收敛
  修订。三处都按正常写入的规矩重做。
- **F11** 换一份规则之后旧版本查不到，历史事件无从解释。kit 自己留历史档。
  **留的是回看、不是继续生效。**
- **F12** README 还写着"没发布到 PyPI"。

另外落地一条产品决定（hx 2026-09-17）：**用户删掉一条数据后，引用它的提醒
记录里的原值也抹掉**，只留"有过一条已被删除的数据触发过"。

⚠️ **宿主要配合两件事**：

1. 发件箱表加两列 `source` / `source_event_id`，写入时填上 —— 否则上面那条
   抹不掉（kit 会跳过，不报错）。
2. 实现可选端口 `scrub_event_snapshots`。没实现 = 已知缺口，不是故障。

**破坏性**：`observation_id` 的算法变了（只影响新写入的行）。升级路径已在
入口用新旧双查兜住，过一个保留周期后可以删掉旧那一路。

**没做、留给宿主或待拍板**：F6（宿主后台常驻投递）、F8（io 的日历空全量快照、
iOS 的提醒缺稳定 id）、F11 的接口契约三题（改规则的版本冲突、默认与私人规则
同名谁赢、回看要不要带人）。

## 0.8.0 — 2026-09-17

**补三块宿主真正在用、kit 却没有定义的感知：播放类型和时长、屏幕采集的「暂停」、
用户命名的地点。只加不改 —— 已上线宿主今天的上报，跑出来的结果和 0.7.0 逐字节一样。**

    之前  用户在听播客 → kit 只知道「在放东西」，播客还是音乐、多长，发了也被丢掉
          屏幕采集暂停了 → kit 只有 is_active=true，看不出和「正在采集」的区别
          用户到了自己设的「公司」围栏 → kit 没地方放，只能塞进城市或丢掉
    之后  三件都有字段可以放；不发这些字段的宿主，行为一个字节都不变

### 新增的定义

| 位置 | 字段 | 类型 | 说明 |
|---|---|---|---|
| `music_playback` | `media_type` | 枚举，可空 | `music` `podcast` `audio_book` `audio_itunes_u` `audio` `movie` `tv_show` `music_video` `video_podcast` `video_itunes_u` `home_video` `video` `unknown`（iOS `MPMediaType` 的 12 档 + `unknown`） |
| `music_playback` | `duration_seconds` | 数值 ≥ 0，秒，可空 | **曲目总长**，不是播放进度（那是 `position_seconds`）。客户端用 0 表示「没在放 / 不知道」时，适配层应**不发**而不是发 0 |
| `broadcast` | `broadcast_state` | 枚举，可空 | `idle` / `broadcasting` / `paused`。`is_active` 语义不变（暂停仍是 `true`），已有开/关规则不受影响 |
| 新信号 `place_zone` | `is_inside_known_zone` | 布尔，必填 | 有定位时是否落在用户配置的某个区域里 |
| 新信号 `place_zone` | `zone_label` | 文本，可空 | 区域名（home / work…），只在上一格为 `true` 时有值 |

`place_zone`：`capability="location"`、当前 + 7 天明细（同 `proximity_anchor`）、
TTL 900s、确定性身份、`source_profile="location"`、隐私级别 `personal`。
**「没定位」不是一个标签**，用 `availability=no_data` 表达 —— 它不会覆盖最后一次
可靠的位置；`unknown` / `unknown_place` 这类占位词不许当地点名存。细粒度地点
不进 `location_city`（那个信号永久保留，等于把「家在哪」永久存下来）。

`DECLINED_SIGNALS` 新增 `app_presence`：**App 前后台 / 当前 tab / 聊天页开没开不进 kit。**
那是宿主自己 app 的界面状态，不是对人的感知，tab 词表每家不同，没有任何感知规则
需要它。要它的宿主放在自己的设备会话里。

### 几个决定和理由

- **不升 `signal_schema_version`**（`music_playback` / `broadcast` 仍是 1）。加可空
  字段不破坏任何已有 payload；升了只会让每个老 producer 每次上报都刷一条
  「版本不一致」警告（版本不一致本来就只警告不拒收）。
- **枚举严格，不悄悄收下认不出的值。** `media_type` 自带 `unknown`，宿主把平台
  新出的类型先落到 `unknown`，kit 再加值（加值是放宽，安全）。代价：发了不在表里
  的值，**整条观测被拒**（同批其他观测不受影响）—— 所以宿主的词表翻译必须在
  适配层做，比如某客户端设备事件里的 `on` / `off` / `paused` 要译成
  `broadcasting` / `idle` / `paused`。
- `broadcast_state` 和 `place_zone` 两个字段标成 `state_change`：发了的话，
  暂停 / 恢复、家 → 公司会各留一条明细；不发的 producer 比较的是 `None == None`，
  明细写入逐字节不变。`broadcast_state` 不挂聚合，时长统计仍只按 `is_active`。
- `place_zone` 的驻留时长挂在 `is_inside_known_zone` 上（区域里 / 区域外各多少分钟），
  **不挂在 `zone_label` 上**：区域外那条不带标签，挂在标签上的话上一个区域的驻留
  结束不了（家 09:00 → 区域外 09:10 → 公司 09:20 会把家算成 20 分钟）。按区域分的
  时长留作后续。

### 这一版没做的

- **撤回的性能问题**（每条撤回全量重读该信号的明细；一个宿主实测明细一万条时二十条
  撤回 2.6 秒）。试过「受影响日期和重选当前值共用一次读取」，审查构造出了反例：
  Postgres 默认 READ COMMITTED 下，读完明细后并发提交一条比被撤回值旧、比其他候选
  新的迟到观测，它不推进当前值版本，CAS 不会失败，重选就会静默选错。**所以没放进
  这一版。** 正经修法是给 `StoragePort` 加一个可选的按 `(source, source_event_id)`
  定位观测的方法，并把「重选时的并发保证」一起定清楚。

### 怎么证明「只加不改」

- `tests/test_io_compat.py`：拿已上线宿主适配层**原样代码**生成的一整段上报
  （快照、重传、开关屏幕采集、锚点 A→B→A→B、照片、离开后回来、app 开关、
  屏幕画面变化、今天就会被拒的 `playback_state=unknown`……），跑完把每一步的标准化结果、事件、
  规则状态、当前值、明细、聚合、发件箱全部序列化（宿主六条唤醒规则都真的触发过），**和 v0.7.0 源码跑同一段序列的
  快照逐字节比对**。已验证它有牙：把新字段改成必填、或收窄已有枚举，都会变红。
- 同一个文件钉住 `perceptkit.catalog` 的 sha256 = v0.7.0（宿主直接转引里面的常量）。
- 一致性套件 14 条照旧全过；撤回路径没有改动。

### 🔴 宿主升级须知

**io**（pin 在 wheel URL + `requirements.lock`）：

1. 同一个 PR 里：改 pin 到 0.8.0，**并**把 5 个新字段登记进
   `compare.KIT_ONLY`（`test_perceptkit_compare.py` 要求 manifest 每个字段都有交代，
   不登记 CI 必红）：
   `("music_playback","media_type")`、`("music_playback","duration_seconds")`、
   `("broadcast","broadcast_state")`、`("place_zone","is_inside_known_zone")`、
   `("place_zone","zone_label")`。`place_zone` 会落进覆盖报告的「只观测不比对」那一桶，
   `NOT_SHADOWED` 保持为空。
2. 按 `requirements.lock` 文件头的命令重新生成锁文件（CI 装的是 lock 不是 txt）。
3. 适配层**继续丢弃** `media_type` / `duration` / `state`，不产出 `place_zone` →
   **线上行为零变化**。唤醒规则、规则版本都不用动。影子报告的「从没见过的信号」
   里会多出 `place_zone`，这是预期。
4. 之后分阶段接：放开适配层 —— 光从丢弃表里删掉不够，**名字也要对上**：
   快照里的 `duration` → `duration_seconds`（为 0 时不发）、`state` → `broadcast_state`
   要加进别名表，否则会被当成未声明字段静默丢掉；设备事件里的 on/off/paused 在
   适配层翻译成 broadcasting/idle/paused；地点标签 `unknown` → `no_data`、
   `unknown_place` → `is_inside_known_zone=false` → 登记为配对进对照 → 对照干净后再把 `now_playing` /
   `broadcast_state` / 地点标签切到从 kit 读。

**Rokku**（按原始观测格式上报，`value` 透传给 kit）：

1. 升级 pin；上报契约不用改（`value` 本来就是透传）。
2. 接入文档里「暂不支持」那几行改成已支持，注明词表：`media_type` 用上面 13 个值，
   `broadcast_state` 用 `idle/broadcasting/paused`，地点用 `place_zone`（没定位发
   `no_data`，不在区域里发 `is_inside_known_zone=false`）。`app_presence` 仍然不进 kit。
3. iOS 端开始发这些字段之前，确认发的值都在词表里 —— 不在表里会整条被拒。

### 为什么是 0.8.0 而不是 0.7.1

新增了公开定义（一个新信号、三个新字段、`MEDIA_TYPES`），而且对**已经在发同名
字段**的 producer 是可观察的变化：以前这几个名字是未声明字段、静默丢弃，现在要过
校验，值不对会被拒。io 和 Rokku 的现有 producer 都不发这些名字（已核对），但按
`~=0.7.0` 锁版本的宿主不该在补丁升级里悄悄拿到它。

## 0.7.0 — 2026-09-16

**同一个跳变第二次发生，被当成重复静默丢掉；规则只能看一个字段。两件一起修。**

    之前  周一 家 -> 公司，叫醒一次。周二 家 -> 公司，不叫 —— 此后每天都不叫
          屏幕采集 关->开->关->开->关->开，只叫醒 2 次（应该 5 次）
          "家里 Wi-Fi 断开"晚到一步 → 被讲成"到家了"；真正到家那次反而说"没变"
    之后  每一次真实的到达各叫一次；同一份上报重传仍然只算一次
          规则可以写 source.when = {"is_connected": true}，断开的上报不算数、
          也不会把真正到家那一次吞掉

### 缺陷一：事件身份只看"旧值->新值"

值变化型规则（`changed` / `enters` / `leaves` / `threshold_crossing` /
`delta` / `equals`）的事件 id 由 ``(subject, 定义, 范围, "旧值->新值")`` 算出。
`scope="forever"` 时第二天的 ``'home'->'office'`` 和第一天同一个 id，宿主发件箱
``ON CONFLICT (event_id) DO NOTHING`` 把它当重复吞掉。**引擎每次都报了
`fired=True`，丢的只是身份**，所以没有任何地方报错。换成 `scope="local_day"`
也救不了：同一天内第二次同样跳变照样撞；跨午夜又会清掉前值、丢掉那次跳变。

修法：触发依据改成**是哪一条观测触发的** —— 这条观测的投递身份
``identity_digest``，也就是第 ③ 步拿来挡重传的那个值。两条性质因此是同一件事：

    客户端重传同一份上报   同一个投递身份 → 同一个 id（本来就在 ③ 挡下）
    真的又发生了一次       另一条观测 → 另一个 id

`occurrence` 规则**逐字节不变**（它从来就按上游事件 id 算，没有这个缺陷）。

### 缺陷二：规则只能看一个字段

盯 `proximity_anchor.anchor_id` 的规则没法同时要求 `is_connected=True`。
新增 **前置条件** `EventDefinition.when`（dict 写法在 `source.when`）：

    {"source": {"signal": "proximity_anchor", "field": "anchor_id",
                "when": {"is_connected": true}}, ...}

语义只有一句：**不满足时，这条观测对这条规则不存在** —— 不求值、**不推进前值**、
不写规则状态，`rule_misses` 里记一条"前置条件不满足"。前值要是被推进成 home，
之后真正回到家那一次就成了"没变"。

只做"字段 == 标量"的合取、严格比较（`1` 不等于 `True`，观测里没有这个字段 =
不满足）。配在 `streak` / `absence`（时钟驱动、没有观测可看）上、值不是标量、
字段名为空，**构造时就拒**。新增 `perceptkit.rules.precondition_met`。

**为什么两件必须一起发**：只修身份的话，此前被身份碰撞"意外吞掉"的那部分
迟到断开会全部变成真实的叫醒。

### 🔴 宿主升级须知（Rokku / io：Postgres 发件箱 + `ON CONFLICT (event_id) DO NOTHING`）

- **已存的事件 id 不变，不需要数据迁移。** 发件箱里的老行照旧投递、照旧查。
  规则状态的存储格式没变。
- **新产生的事件 id 换了算法**（非 `occurrence` 规则）。跨升级不会重复叫醒：
  同一条观测的事件和它的去重身份在同一个事务里提交，已经处理过的观测在 ③
  就被挡下，走不到算 id 这一步。
- **叫醒次数会变多 —— 这就是修复本身。** 0.6.0 下 `forever` 范围的锚点 /
  屏幕采集规则，同一个用户、同一对（旧值, 新值）只叫醒过一次，之后永远被
  当成重复。原有冷却照常生效。
- `equals` + `fire="every"` 以前会因为反复出现同样的 ``"a"->"a"`` 被折叠，
  现在每条满足的观测各算一次（受冷却约束）。io 和 Rokku 的规则集里没有 `equals`。
- 时钟驱动的 `streak` / `absence` 的 id 从 ``"2->3"`` 变成按 **(信号, 日期)**：
  同一天重跑同一个 id，换一天是新的。已触发过的状态照旧挡住重复，不会补发。
- **给锚点规则加 `when={"is_connected": True}` 时把规则 `version` 加一。**
  规则加了前置条件就是行为变了；状态键带版本，新版本从干净状态开始
  （第一条观测按惯例不算变化）。
- 一致性套件新增 **⑭**：跑整条管线，家->公司->家->公司 必须留下 3 个事件、
  重传不多、同一条观测从同一状态重放只入队一次。宿主发件箱若按
  (规则, 前值, 现值) 之类自拼的键去重，这一条会红。
  若宿主测试里写死了 `len(GUARANTEES) == 13`，改成 14。

### 为什么现在是 0.7.0 而不是 0.6.1

新增了公开接口（`EventDefinition.when`、`precondition_met`、一致性保证 ⑭），
且事件 id 算法和叫醒频率对宿主是可观察的变化 —— 按 `~=0.6.0` 锁版本的宿主
不该在一次补丁升级里悄悄拿到它。

## 0.6.0 — 2026-09-12

**拆查询能力只拆了一半：健康指标存得进、到不了 agent。**

    之前  用户在健康 app 里有心率/血氧/HRV/体重/血糖/步数，库也收了也存了，
          但 agent 一条都看不到 —— 问"我最近心率怎么样"答不出来
    之后  看得到

0.4.0 把健康能力拆成两种角色：**报告闸**（客户端按 HealthKit 授权分组一次报
一整包，闸按包来）和**查询档**（agent 按单个指标问，按指标各占一行）。
拆了存储侧、没拆上报侧 —— 12 条查询档声明了却没有任何信号指向它们，
拆出去的单指标信号 capability 仍然留在整包上，步数连查询档都没有。

于是宿主照老规矩拼「查这个信号的能力、看它能不能被查询」，拿到的是报告闸，
而报告闸本来就不该有 `query_tool`。**数据照收照存、接口照样 200、测试全绿**，
六天没人发现。

修法不是给宿主再补一张对照表 —— 那就又是一份会漂的手抄。这条规则收回库里：

    新增 perceptkit.routing   上报字段 → 存储信号/字段 → 查询档，唯一一张路由图
    routing.snapshot_fields() 宿主只问「这次快照该出哪些字段」，不自己拼规则

手写的只剩三条**改过名**的字段（体脂上报 pct / 存储 ratio，血压存储加
`_mmhg` 后缀），其余全部从 manifest 推导。拆分来源由 `_split_off` 自己登记
（``SPLIT_SOURCES``），**不按同名猜** —— ``active_energy_kcal`` 同时属于
活动量（全天）和运动（单次），同名不同义，猜一次就把全天活动量路由到运动的
查询档上去了（第一版真这么错过，是守卫抓出来的）。

算不出落点时如实返回 ``None``，不拿同名去编一个：电量上报叫 ``battery_level``、
存储叫 ``level_ratio``，编出来的落点正是这张图要消灭的东西。

**破坏性**：``SignalDefinition.capability`` 对 12 条拆分信号换了值（从整包闸
换成各自的查询档），并新增 ``health_steps``。宿主若把「没见过的能力」默认关闭，
升级后会**当场把这些数据全挡掉** —— 升级时先确认能力白名单，别让它静默关门。

守卫按**角色**查，不是按「有没有人引用过」（后者正是漏掉这个 bug 的判据）：
标了可查询的必须真有字段从它查、标了常驻上下文的必须真有字段进快照、
整包闸自己不许再标 ``query_tool``、每个上报字段都必须有一条到 agent 的路、
内部字段不许泄进投影。

## 0.5.0 — 2026-09-07

**EventDefinition 动态装配**（外部复核的 P0：「核心产品能力，不能只补说明文档」）。

    之前  规则只能在构造 kit 时传一份固定的表；「用户自己配规则」这件事的
          存储、版本、按人加载、热更新、删除后仍可解释，全靠每家宿主自己发明
    之后  一个窄接口 DefinitionProviderPort，kit 只问两件事：
          「这个人现在有哪些规则」和「按 id+版本回看一条已经不在用的规则」

kit **仍然不拥有宿主的配置存储** —— 规则存哪张表、谁能改、怎么缓存，都还是
宿主的事。定这个接口是因为"宿主自己看着办"的实际后果是几件事做错了**不报错**：

    按 subject 漏筛     把别人的规则用在这个人身上
    改规则不换版本      历史事件再也解释不清是哪条规则产出的
    删除后无从追溯      事件只记 id+version，回看不出来就是一串死 id
    要重启才生效        用户配完规则没反应

`PerceptionKit(definitions=[...])` 的老用法**一行不用改**：序列会被包成
`StaticDefinitions`，和 provider 走同一条代码路径。按 subject 的筛选
（`subject_id=None` 是宿主级、带 id 的只给那个人）现在由 kit 负责。

### 另外三条（外部复核标"另行排期"，这次一并做掉）

**presence_recovery 现在必须说清凭什么。** 新增 `evidence` 字段
（`app_entered_foreground` / `app_became_active` /
`protected_data_became_available` / `unknown`，必填）。

这不是"补个字段"，是**防一句编出来的话**：app 回到前台只说明 app 回到了
前台，手机可能一直没锁过。没有这一格，下游只有"回来了"可说，而实际发生过的
是有人把它讲成"用户刚刚解锁了手机"。三种证据没有一种能证明解锁 —— 真出现
解锁 producer 时它该是**独立信号**，不是往这里塞第四个值。认不出的证据一律
`unknown`，**不往强了猜**。

**Workout 三投影。** `duration_minutes` / `active_energy_kcal` / `distance_m`
改用新的 `daily_sum`：

    之前  duration_minutes 是 daily_total（取 max）→ 跑 30 分钟又跑 45 分钟，
          「今天运动多久」答 45。消耗和距离压根不聚合，当日总量答不出来
    之后  75 分钟 / 520 千卡 / 13 公里，外加 count=2（"分两趟"是另一件事）

`daily_sum` 和 `daily_total` 的区别是关键：后者服务**同一个计数器**的反复
上报（步数 3000→5000，当天是 5000 不是 8000），前者服务**各自独立的事件**。

⚠️ 求和的去重完全依赖生产方发身份：带 `source_event_id` 的重传在落库那层
就被挡掉；不带时身份退回含 occurred_at 的摘要，同一次运动换个时刻重报**会被
加两遍**。这不是策略缺陷，是"没有身份就没有去重"的既有后果。

**累计型允许向下修订 + 计数器纪元。**

    同一纪元 + 更新的版本/时刻   替换，**即使变小** ——「同一天重新查一次
                                 HealthKit 得到更小的数」那个才是权威结果
    同一纪元 + 更旧的迟到观测     忽略，不覆盖较新的权威结果
    换了纪元（counter_epoch_id）  从新值重来 ——**重置不是修订**，混在一起
                                 「重置到 0」会被单调假设当成错值吃掉
    什么都不带                    退回取 max（单调计数器唯一安全的猜法，
                                 所以老生产方零行为变化）

`counter_epoch_id` 是 `steps` / `health_activity` 上新增的可空字段。

### 新增

- `perceptkit.DefinitionProviderPort` / `perceptkit.StaticDefinitions`
- `PerceptionKit.definitions_for(subject_id)` / `.definition_at(id, version)`

### 行为

- `definitions` 改成**惰性解析**：宿主在运行时 `kit.definitions = [...]`
  换规则仍然立刻生效。构造时缓存的话那种赋值会悄悄失效 —— 用户改了规则
  却没反应，而且没有任何地方报错（既有回归测试盯着这一条）。


## 0.4.1 — 2026-09-07

**睡眠的每一条真实数据此前都被拒收，现在能进来了 —— 而且总数是对的。**

    之前：用户问「我最近睡得怎么样」→ 答不出来（数据一条都没进）
    之后：答得出来，而且「昨晚睡了多久」是 430 分钟（各阶段之和），不是 250

iOS 送的是当天各阶段的分钟总数，manifest 要的是「一条观测 = 一个睡眠阶段」，
`stage` 必填 → 整条拒收。宿主侧把它摊成每阶段一条之后，暴露出聚合这一层的
两个错误声明：

- 🔴 **`duration_minutes` 声明成 `daily_total`，而那个走 CUMULATIVE、当天
  代表值取 max 不是求和。** core 250 / deep 70 / rem 110 会被答成「睡了
  250 分钟」。不报错、不拒收，就是个错数字。
- 🔴 **`stage` 声明成 `duration_by_state`，那是驻留算法** —— 靠相邻两条观测
  的时间差反推时长，服务的是连续状态流（motion / focus / audio_route）。
  睡眠一次上报里几条观测的时刻完全相同，差值为 0，桶被写成 `{"core": 0.0}`：
  **比空的更糟，它看起来像数据。**

### 新增

- **聚合策略 `duration_sum_by_state`**：时长由观测直接给出，按状态分桶求和，
  同时维护 `duration_minutes.total = 各桶之和`。它是**唯一的跨字段策略**
  （状态标签和时长在两个字段里），所以聚合层对它显式开了一个口子 ——
  「一次只喂一个字段」那条纪律对其余所有策略仍然有效，那条纪律是拿事故换来的。
- `health_sleep.dimension_fields = ("stage",)`：一个阶段是一条并列的事实。
  不分维度的话三条阶段观测落到同一个 dimension_key 上互相覆盖。
- `read_trend(..., shape=...)`：manifest 驱动的调用方**必须**显式给出 shape。
  不给就会回落到 `history.SHAPE` —— 那张表是按 iOS 上报键建索引的老表，
  和 manifest 是两套词表，回落的结果是趋势读到空，不报错。

### 破坏性

- **`AGGREGATION_VERSION` 1 → 2。** 聚合语义变了就必须升，否则新旧口径的行
  会混在一起被读出来，而两边看起来都是合法 JSON。
  🔴 **宿主读日聚合时必须挑最高版本** —— 两版是并排存着的（旧的留着供对照
  和回滚），不挑就会同一条曲线上半段一个口径、下半段另一个。

### 谢

方案阶段的外部复核（Codex）挑出 5 条 Critical，上面每一条都是其中之一，
我逐条复现确认过 —— 没有一条是过保守或搞错。按当时的方案直接写下去，
交付的会是「聚合看起来有值但语义错」，比现在这个「聚合为空」更难发现。


## 0.4.0 — 2026-09-06

**信号拆成单指标（破坏性）。** `health_body` / `health_vitals` /
`health_metabolic` 三个多指标信号拆成十二个，23 个信号 → 32 个。

    health_body      → health_weight / health_bmi / health_body_fat / health_height
    health_vitals    → health_resting_hr / health_hrv / health_respiratory
                       health_oxygen / health_vo2max / health_current_hr
    health_metabolic → health_glucose / health_blood_pressure

**为什么必须拆**：保留期、身份策略、当前值有效期是**整个信号共用**的，
而这些指标的生命周期本来就不一样。更要命的是逐条样本天然一次只带一个指标 ——
实测：送一条新体重，同信号的 BMI 和体脂**从当前值里静默消失**。

**血压是唯一保留两个字段的**：来源侧它是一次读数（correlation），拆开就丢了
「这是同一次量的」，撤回时两条各自被删、中间失败就留半条。

### 拆分暴露的旧账（都已修）

- **四个指标存了明细但没人读**：身高、实时心率、呼吸率、血氧的字段都没有
  聚合策略，靠同信号的兄弟字段蒙混过了 manifest 校验。
- **呼吸率和血氧声明了趋势却读不到**：趋势是从日聚合读的，没聚合 →
  「最近血氧怎么样」永远是空的。现在给了 `numeric_dist`。
- **身高和实时心率本来就不该存历史**：改成 `current_only`。
- **manifest 校验器自己会崩**：`history_retention_days` 为 `None` 时拿去比
  大小抛 `TypeError` —— 校验器崩掉比漏报更糟，调用方拿到的是异常不是问题清单。


**来源撤回。** 用户在健康 app 里删掉一条记录之后，这边跟着不作数。

    之前：用户删掉那次难看的心率 → 我们不知道 → agent 继续说那个数
    之后：那条从当前值和趋势里消失，而"那天曾经有条记录、后来被删了"仍然答得出来

### 修复（外部复核 2026-09-06 复现的两条，我也复现了）

- **tombstone 只按裸 id 删，会连坐同名的兄弟条目。** 同一个来源系统里两个
  账户各自的日历完全可能用同一个 event id —— 那是两件不同的事。用户删掉
  工作账户的一个会，私人日历里同 id 的安排**一起消失**，不可逆。
  改成结构化的 `DeletedItem`（account + collection + item），范围五段全比。
- **空 items 批次绕过 `collection_kind` 校验。** 校验写在
  `if not items: return 0` 后面 = 永远走不到。一个空批次带着未知的种类能
  一路走完：什么都没写，但全量收尾照样执行、游标照样推进，下一轮增量
  以为上一轮成功了。**"什么都没发生"是最难发现的一种失败。**
- **一致性套件加第 ⑬ 条：删除只命中自己的范围。** 两种删除都不可逆，
  而且内存实现上很容易"看起来对" —— 真实存储要自己写 SQL，少一个 AND
  就是删过头，测试只放一条数据是发现不了的。所以每个宿主自己证明。

### 新增

- `contracts.retraction.Retraction`、`StoragePort.record_retraction` /
  `list_retractions`、`PerceptionKit.apply_retractions`。

- **刻意不做成 `availability` 的第四个状态。** 那个状态位回答的是
  「这次到底有没有拿到数」，撤回回答的是「之前那条还作不作数」——
  两个正交的问题。混在一起会同时坏两头：

      塞进去  `availability` 当初刻意避开的坑回来了（多一个非 observed
              状态要每个消费方记住，迟早有人漏）
      不塞    旧宿主把不认识的状态 normalize 成 unavailable，
              而 unavailable 的既有行为是**保留上一个可靠值当 last_known**
              —— 被删掉的数值继续显示，正是撤回最不该发生的事

  走独立通道之后，没实现的宿主就是「从不撤回」（fail-closed）。

- **胜负规则是「观察即支配」，不用时间戳排序。** 来源的删除对象是临时的、
  客户端时钟可以被改、增量游标不透明不保证可比较 —— 拿这三样中任何一个
  排序，都会出现"先删后传的旧读数把当前值复活"。

### 行为

- 撤回**不就地删除观测**，只是折聚合时不算它。抹掉的话「这天为什么少一块」
  再也答不出来。
- 当前值重选到剩下的观测里最新那条 `observed`；一条不剩写成没有有效样本，
  **不是**留着被撤回的值。
- `purge_subject` 带上撤回记录 —— 漏一类就是删不干净。

### 修复（外部复核第二轮，2026-09-06）

- 🔴 **上报键跟着信号一起拆了 —— 整包健康数据被判 unknown_signal 退回。**
  能力目录（`catalog.SIGNALS`）是按 **iOS 上报键**建索引的，客户端仍然按
  HealthKit 的授权分组一次送 `health_vitals` / `health_body` /
  `health_metabolic` 一整包。拆分时把这三个键也改成了拆完的名字，宿主
  查表查不到就整包退回，返回的还是 200 —— 客户端不重试，用户只会发现
  体征、体重、血压从某天起再也没更新过。**存储侧怎么拆和上报契约无关。**
  顺带：`step_count` 在这次误改里从目录中整个消失了。
- **主信号的字段被拆光时，仍然发一条 `observed` + 空值。** 只测了血压
  没测血糖的那趟上报，会替设备说一句「我看了血糖，结果是空」——
  下游当成一次真实测量：当前值被没有数值的记录顶掉、日聚合多算一次，
  而且不报错。现在这种情况不发主信号。
- 🔴 **四张声明表跟着拆了 —— 健康数据整类不再进历史，趋势和摘要一起变空。**
  `history.SHAPE` / `attribution.ATTRIBUTION` / `trend_models.TREND_MODEL` /
  `retention.RETENTION_DAYS` 按**上报键**建索引，唯一的消费方是宿主的
  legacy 路径。拆完之后 `is_historized("health_vitals")` 返回 False，
  于是「我最近睡得比以前少吗」「体重趋势」全部读到空 —— **而且不报错**：
  调用方老老实实先问 `is_historized`，得到 False 就跳过，一切看起来正常。
  同一个根因（上报契约 ≠ 存储契约）的第三次发作，现在有测试专门盯着
  这四张表里有没有混进存储侧的信号名。

- **参考适配器（`examples/ios_adapter.py`）没有拆包。** 注释写着"见下"，
  下面没有。照它接的宿主会把 BMI / 体脂 / 身高 / 血压跟着主信号一起送，
  manifest 没声明这些字段 → 静默过滤掉。现在参考实现带完整的 `SPLIT_OFF`、
  单位换算（体脂 18.4% → 0.184）和血压合并，iOS 样本里也补了这三包数据，
  端到端跑进 kit 验收。
- **一致性第 ⑬ 条的撤回那半只放了一条数据。** 少写一个 `AND` 的实现照样
  全绿。现在每个范围维度都放一条"长得几乎一样"的兄弟数据：同 id 不同用户、
  同 id 不同信号、同 id 不同来源 —— 最后一个漏了就是连坐，撤 iOS 的一条，
  Google 里同 id 的事实跟着没。

## 0.3.0 — 2026-09-03

外部审查（2026-09-03）里**不需要产品拍板的那批契约漏洞**。其中三条是审查者
自己复现的，一条是我们没发现的双重真相。

### ⚠️ 破坏性变更

- **``CalendarEventMirror`` / ``ReminderItemMirror`` 新增必填字段 ``source``。**
  它是唯一身份的一部分，不是标签 —— 少了它，一次 ``source="ios"`` 的全量同步
  会把概念上属于 Google 的日程一起删掉（快照收尾删的是"这轮没见到的"，
  而另一个来源的条目当然没在这轮里）。用户会发现自己另一个日历账户的日程
  凭空消失，且不可逆。
  走 ``sync_source_mirror`` 的调用方不用改：kit 会用这一批声明的 ``source``
  盖上去，和 ``sync_id`` 同一个道理。
- **``StoragePort`` 新增 ``delete_source_items``**（见下）。

### 修复

- **增量同步执行来源明确的删除（§8.1）。** 早先把增量定义成"一条都不许删"，
  防住了"拿局部列表当全量"，但同时堵死了另一条：来源的 change feed 明确
  传来一条删除时，那是**确定的事实**，不是推断。结果是用户在手机上删掉的
  日程，在 agent 眼里永远还在，还会一直出现在"接下来有什么安排"里。
  ``SyncBatch.deleted_item_ids`` + ``StoragePort.delete_source_items``；
  和全量收尾的删除**分开计数**，否则分不清某次异常删除是范围判断出错
  还是来源真的删了。
- **来源进入镜像唯一身份（§8.2）。** 见上面的破坏性变更。
- **``collection_kind`` 与条目类型交叉校验（§8.3）。**
  ``collection_kind="reminders"`` 配一批日历条目原本会被照单全收：日历表
  被写进去了，而**提醒的游标往前推进了** —— 数据和游标从此互相矛盾，
  下一轮增量提醒同步会以为上一轮成功了，那段提醒永远补不回来。
- **镜像条目的 subject 一律用可信上下文覆盖（§8.4）。** 条目是宿主从来源
  数据翻译出来的，它自带的 ``subject_id`` 最好的情况是冗余、最坏的情况是
  把 A 的日程写进 B 的花园。可信 subject 只有一个来源：``IngestContext``。
- **``retention_days()`` / ``stores_history()`` 改从 manifest 查（§9）。**
  它们原本读本模块顶上那张旧表，和 manifest **七条全对不上**：
  ``focus_state`` 抛 KeyError（manifest 说 365）、``audio_route`` 返回 90
  （manifest 说 7）。接入方和工程 AI 调公开 API 会拿到错的结论，而且没有
  任何地方报错 —— 两个真相各自自洽，只是不一样。
  旧名（``focus`` / ``playback`` / ``location_signal``）作为显式的、
  受测试的别名保留；那张旧表降级成历史记录，不再是任何查询的依据。

  🔴 ``retention_days()`` 对不进历史表的信号**仍然抛 ``KeyError``，
  不返回 ``None``** —— 这条早先的决策改用 manifest 之后理由更硬了：
  旧词表里 ``None`` 是「永久保存」，静默返回 ``None`` 会让照旧词表理解的
  调用方把「根本不存历史」读成「永久保留」，两个意思正好相反。

## 0.2.8 — 2026-09-02

- **来源镜像的同步终于有了和 ``ingest()`` 对等的入口（P0-2）。**
  写入侧原本只有四个原语，于是每个宿主自己拼「收数据 → upsert → 写同步状态
  → 全量按范围删 → 处理失败」这一串。而这条路上**每个坑错了都不报错，
  且大多不可逆**：

      增量当全量删       用户发现自己去年的日程凭空消失了，系统一切正常
      失败还推进游标     那段数据永远不会再被同步一次，也没人记得它缺过
      失败还删条目       来源临时不可达被当成"来源侧删光了"
      删了但没提交       镜像少一批、状态说成功，下轮增量不会补
      没有覆盖范围就删   "全量"是相对某个范围说的，没范围就是删全部
      条目没打这轮的 id  刚写进去的被自己的快照收尾删掉，一次"成功"的
                         全量同步把镜像清空了（写这个模块时真踩到的）

  ``SyncBatch`` 的字段就是审查里列的那份契约（source / collection_kind /
  sync_id / snapshot_kind / coverage_start / coverage_end / cursor / items /
  attempted_at / completed_at / error_code）。
  ``PerceptionKit.sync_source_mirror(batch, context=...)`` 编排 upsert、
  范围内删除和同步状态，三个动作在同一个事务里。

  **不解析来源格式** —— 苹果日历、Google、Exchange 的条目长得完全不一样，
  翻译成标准镜像记录仍然是宿主的活。

## 0.2.7 — 2026-09-02

- **跳过原因带上稳定的 `code`（`SkippedSignal`）。** 0.2.6 的清理计划里，
  跳过理由只有一句中文 —— 这个包的注释都是中文，但**宿主的运维界面不一定是**，
  直接印进一个英文报告里就成了半中半英。一个库不该替宿主决定报告用什么语言：
  `code` 稳定、机器可读，文案归宿主。`SkippedSignal` 仍然能按 `(signal, detail)`
  解包，老调用方不用改。
  （0.2.6 发出去之后接 io 时当场撞到的 —— 那份英文运维报告里蹦出中文。）

## 0.2.6 — 2026-09-02

外部审查那份清单里剩下的两条（P0-1 / P0-6 的可做部分）。

### 新增

- **`PerceptionKit.run_retention()` —— 清理终于有了统一入口（P0-1）。**
  以前包里只有保留期表和查询函数，没有任何东西真的执行，于是每个宿主自己
  照 manifest 推导一遍。**什么时候跑仍然是宿主的事**（这里没有调度），
  但规则只该有一份 —— 这条路上每个坑错了都不报错：明细和聚合是两个保留期、
  PERMANENT 要跳过、没声明的不许猜一个、去重身份不能跟着明细删。
  默认 `dry_run=True`：这是包里唯一会永久删用户数据的动作。
- **`StoragePort.delete_aggregates()`。** 端口原来只有明细的删除口，
  日聚合根本删不掉 —— 宿主要么自己写 SQL，要么干脆不清，而
  「有限保留期的聚合永远不删」不会报错，只会让库一直长。

### 修复

- **修订过的那天，重算会把错值和改正值一起折进去（P0-6 的一半）。**
  `source_revision` 原来**只**用在当前值上，历史和聚合完全没读它：
  心率 90（revision 1）被改成 60（revision 2），重算那天折出来是 75 ——
  一个从来没发生过的数字。而这个错只有重算时才现形，当前值那条路是对的，
  所以"改完之后当前显示对了"会让人以为整条链路都对了。
  修订号按数字比不按字符串比（否则 `"10" < "9"`，第 10 版被第 9 版盖掉）。
  **一组观测全都没有修订号时一条都不合并** —— 那等于替它们编一个
  "后来的覆盖先来的"顺序，而那恰好不是 `cumulative` 现在的规则（它取 max）。

### 已知未做

- **来源侧删除没有 tombstone 契约。** 修订带着 `availability` 一起来时，
  上面那条已经能把事实从当天移掉；但 HealthKit 真正的删除走的是
  `deletedObjects`，那是一条完全没接的路。
- **`cumulative` 取 max，分不清「迟到的旧数据」和「向下的修正」。**
  用户删掉一次运动、当日活动能量从 500 降到 300 —— 当前值会跟着降，
  日聚合停在 500，同一天同一个指标两个数。改成"最新的赢"能修这个，
  但会让来源侧的一次归零（比如重装后当日步数从头算）把那天清掉。
  两种规则各有一个失败模式，要产品拍板，不从代码里溜进去。

## 0.2.5 — 2026-09-02

**外部审查（2026-09-02）逐条核出来的。** 四条里三条是"查询静默给错答案"，
不是崩溃 —— 这类最贵，因为看上去一切正常。

### 修复

- **排查查不到终态事件。** `list_events` 的文档自己写着「答案往往不是
  pending，而是 suppressed 或 rejected」，下一行却调了只看待投递的端口，
  而那两个恰好都是终态。于是「为什么没提醒我」这个问题，代码保证答不出来 ——
  排查看到的是"压根没产生过这个事件"，方向直接错。新增 `StoragePort.list_events`
  （任何投递状态，状态/类型/时间窗全部下推），旧的 `list_pending_events`
  仍然只给 worker 用。
- **日历和提醒最多只能看到 500 条。** 从存储取一个固定上限、再在内存里切页：
  游标只在那一批里打转，第 501 条永远取不到，而且不报错 —— 用户看到的是
  "我八月没有日程"。`offset` 现在真的下推给存储；日历因为要展开重复规则，
  用 `(读到第几条:那一条消费到第几个)` 的复合游标，翻页不会把同一条日程重给一遍。
- **Python 3.10 上两位小数秒的时间戳整条被拒。** 归属那一层自己调了
  `fromisoformat`，绕开了包里那个宽解析器；3.10 的 `fromisoformat` 只认三位或
  六位小数秒，而真机 producer 发的是 `23:59:59.96+08:00`。冷却判定也走了同一条
  窄路 —— 那里解析失败会**静默当作没冷却过**，同一件事反复叫醒 agent。
  两处都改走 `contracts._time`。

- **「今天新增了几张照片」永远答 1。** `photo_library_added.count` 的声明是
  `valid_range=(1,1)`（一张照片一条 count=1）配 `daily_total`（当天取 max）——
  max 恒等于 1。用户拍了二十张，聚合里写着 1，而这条聚合是**永久**保存的。
  这是第二次：`app_usage.open_count` 先踩过同一个坑，教训写进了注释、
  例子都写着「用户开了二十次，答案还是 1 次」，但隔壁的照片没人回头看。
  **一条只写在注释里的纪律，保护不了下一个信号** —— 所以同时加了
  `check_counting_strategies_can_actually_count`：取 max 的策略配上「取值范围
  只有一个数」的字段，是可以机械证明的矛盾，直接在 `validate_manifest` 里拦掉。
  写完这个检查的当下它就把照片这条抓出来了。
  ⚠️ 已经落库的历史数字修不回来：明细只留 7 天，更早的日子连重算的原料都没有。

### 新增

- **一致性套件第 ⑫ 条：终态可查与翻页下推。** 前两条修的是包内实现，但同样的
  错宿主也会犯：把 `offset` 加进签名、body 里照旧忽略 —— 签名对了、行为没变，
  而 Protocol 不会告诉你。所以这条验的是行为。
- `tests/test_docs_match_code.py`：文档里声称的信号数量、CHANGELOG 顶上的版本，
  和代码对不上就红。

### 文档

- manifest 开头不再说"五个信号"（实际 23 个），`PerceptionKit` 的默认值注释同步。
- README 去掉写死的测试条数 —— 每次提交都在变，写死了就是保证会漂。
- `pyproject` 的描述不再说"不碰存储"：不选数据库，但存储编排在包内。

## 0.2.4 — 2026-09-01

**第一批真机数据跑出来的。** 4052 次比对里三处不一致，这是其中属于内核的那一处。

### 修复

- **「音乐停了」这个状态进不了系统。** `track_key` 声明成必填，而播放器停着的
  时候没有曲目 —— 于是那条观测因「缺必填字段」被**整条拒掉**：在放什么记得住，
  停了永远记不住。而「他刚把音乐关了」恰恰是这个信号最有用的那一半。
  真机上 83 次上报，83 次都是这个。

  规范 §5.3 把 `track_id` 列为字段，没说它任何时候都必须有值。


## 0.2.3 — 2026-09-01

**七个「声明了、但没有代码做」的修复。** 都是拿规范逐条跑代码跑出来的，
不是照着清单打勾 —— 清单把这七条全判成了成立，因为它核的是 manifest 怎么写的。

### 修复

- 🔴 **归属日期用的是时间戳自带的 offset，不是观测声明的 IANA 时区。**
  producer 完全可以用 UTC 发 `occurred_at`、把时区另放在观测里（参考的 iOS
  适配层就是这么发的）。上海用户本地 00:00–08:00 的数据**每天全部落到前一天**，
  "昨天走了多少步""昨晚睡了几小时"跟着一起偏。

- 🔴 **去重身份问错了保留期。** `DurableDedupeIdentity` 单独成表的全部理由是
  「明细会过期、聚合可能永久」，而标记它的条件问的是**明细**永不永久 ——
  于是恰好在它唯一有用的四个信号上（照片、focus、motion、music）判成不用守。
  身份先于聚合被清掉之后，一次重传把永久聚合多加一遍，**明细已经不在，
  算不回去**。

- 🔴 **`comparison_strategy="state_change"` 声明了，没有任何代码读它。**
  保活上报每 5 分钟一次，「还在专注」一天写出几百条一模一样的记录。
  只跳过明细，**当前值和聚合照常走** —— `duration_by_state` 靠相邻观测的
  时间差累计，跳过聚合是拿一个 bug 换另一个。

- 🔴 **一个信号只能有一条当前值。** `dimension_key` 在主键里、却永远等于信号名。
  同时连着两个 Wi-Fi 锚点只剩一个；用户搬家、新旧网络都叫 "home" 会被合并，
  之后历史再也分不开哪段是哪个家。信号现在可以声明 `dimension_fields`，
  不声明的行为逐字节不变。

- **「今天打开了几次」永远答 1。** `open_count` 声明的是 `daily_total`（取 max），
  而每次打开各贡献 1 —— 一列 1 取最大值还是 1。新增 `occurrence_count`（求和），
  和 `cumulative` 并排放、把差别写在定义旁边。

- **每日照片数量按明细的保留期过期。** 明细和聚合是两个数，只写了一个，
  于是聚合继承了 7 天 ——「8月1日新增 5 张」是发生过的事实，不是"现在还剩几张"。

- conformance 补第 ⑪ 条已在 0.2.1；本版把上面这些各配一条会红的回归测试。


## 0.2.2 — 2026-09-01

**代码没有变化。** 这一版只换了「怎么发出去」。

### 变更

- **发版改由 CI 在 tag 上构建，并带 GitHub 签发的出处凭证。**
  0.2.0 / 0.2.1 是在本机编好、手工传上去的。宿主的哈希锁只能证明
  「装进镜像的字节 = 发布页上那份字节」，**证不了这份字节是那个 tag 的源码
  编出来的** —— 有仓库权限的人可以传一个跟源码对不上的 wheel，
  而看源码的人看不出问题。现在任何人都能独立验：

      gh attestation verify perceptkit-0.2.2-py3-none-any.whl \
          --repo teleport-computer/perceptkit

- **开始发 PyPI**（`pip install perceptkit`），走 Trusted Publishing，
  仓库里不存 token。GitHub Release 照旧发**同一批字节** —— 宿主目前钉的是
  Release 的 wheel URL，换成 PyPI 是另一件事。


## 0.2.1 — 2026-08-31

### 新增

- **conformance 多了第 ⑪ 条：两个来源镜像都要能往返。**
  这一条是从一个真实现上倒推出来的 —— 宿主的 Postgres adapter 写提醒时读了
  `r.source_created_at`、读回来时又把它当构造参数传回去，而
  `ReminderItemMirror` 上根本没有这个字段（`CalendarEventMirror` 有，
  它是照那个写的）。**写会抛、读也会抛，整条提醒镜像从来没通过过一次**，
  而这套套件全绿。

  原因是 ⑧ 一直在用日历，所以日历那半始终被覆盖着，提醒那半一次都没被碰过。
  **一个只测一半的套件，给出的是「都测过了」的印象。**


## 0.2.0 — 2026-08-31

**这一版有破坏性变更。** 宿主升级时要改 import，见下。

### 破坏性

- **纯计算的八个模块搬进 `perceptkit.algorithms`**
  （`attribution` / `glance` / `history` / `identity` / `observation` /
  `streaks` / `trend_models` / `wake`）。

  ```python
  # 之前
  from perceptkit import trend_models
  from perceptkit.history import ...

  # 之后
  from perceptkit.algorithms import trend_models
  from perceptkit.algorithms.history import ...
  ```

  产品规范 §18 要求这一层单独存在（「不能再把 contract、算法、存储、
  宿主 runtime 接线混成一层」）。先前它们和 `kit.py`（装配和接线）平级。

  `catalog` / `fields` / `retention` / `prompts` **留在顶层没动** ——
  它们是声明表和待定项，不是算法。

- **`list_events` 改为返回 `(事件, 下一页游标)`**，不再是一个列表。
  产品规范 §15 要求所有 list 查询分页或有明确上限。

### 新增

- `list_definitions()` —— 当前配了哪些规则（规范 §15 列了它，先前完全没有）。
- `list_events(status=...)` —— 按投递状态筛。「为什么没提醒我」的答案
  往往是 suppressed 或 rejected，不是 pending。
- `export_subject()` —— 按人导出。规范 §8 要的是「定位、导出、删除」，
  导出那一半先前是空的。
- `recompute_aggregates()` —— 聚合算法升级后重算历史。**默认拒绝重算
  明细可能已被保留期清理的日子**：拿残缺明细折出来的永久统计会错一个
  数量级，而且旧值已被覆盖。
- 重复日程按查询窗口滚动展开（确定的子集；不认识的规则明确拒绝，不猜日期）。
- `run_wake_conformance()` / `run_report_conformance()` —— 规范 §20 并列的
  三种 adapter conformance，先前只有 storage 那一套。
- manifest 的第五条自动检查：投影不漂移。它抓的一类是泄漏 ——
  声明了「永不给 agent」的字段如果 wake_eligible，前后值会随事件信封
  存下来、投出去、进模型上下文。
- manifest 拆出 `aggregate_retention_days`：明细和聚合是两个保留期。
- 新增信号：`proximity_anchor` / `music_playback` / `app_usage`。
- 事件信封的 `context` 带上触发字段的单位。

### 修复

- **同一个信号里两种聚合算法会互相覆盖，当天第二条上报直接崩。**
  聚合分派把**整条 payload** 递给了每个字段的 merger，于是一个字段声明的
  算法写到了所有字段头上。`health_vitals` 同时有 `numeric_dist`（静息心率）
  和 `main_of_day`（vo2_max）：后者把字段写成裸数字，前者下一条进来读
  `cell["min"]` 抛 `AttributeError` —— **每个用户每天第二次上报都会踩**。
  同一个原因还让声明 `none` 的字段凭空长出聚合（`weather` 只声明了
  `temperature_c`，紫外线、湿度、体感温度全被写了 min/max/sum/count）。
  现在每个 merger 只拿到它自己那个字段。

  没被单测抓到，是因为所有单测用的信号都只声明了一种算法；影子第一次接
  真数据当天就炸了。

- **`unavailable` 现在会写进当前值。** 先前撤销权限后查询仍报 `fresh` ——
  把一个已经读不到的值当成当前事实。现在状态记下来、最后可靠值留作
  `last_known`。
- **设备时钟明显错误的判据**：超过 24 小时的未来时间拒收（过去不限，
  离线补传是正常的）。先前没有任何判据，手机时间设成明年会把今天的数据
  写进明年，不报错。
- **事件 `context` 的白名单和长度上限真的实现了** —— 先前只写在文档里。
- **日历/提醒的读取走端口**，不再摸具体实现的私有属性（那会让任何真实
  存储静默返回空）。
- **一致性套件自己不再摸内存实现的内部** —— 先前它对每个真 adapter
  都报一个假失败。
- 接受规范 §7.1 用的字段名 `state` / `sample_id` 作为别名。照那份文档
  实现的 producer 先前每一条观测都被拒。

## 0.1.0

首个公开版本：判断内核（纯函数）。
