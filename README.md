# perceptkit

中文 | [English](https://github.com/teleport-computer/perceptkit/blob/main/README.en.md)

**主动感知里“要不要打扰”的那层判断：从设备上报，到“该戳一下 agent 了”。**

设备把采到的东西按标准格式交给它，它负责校验、标准化、去重、落库编排、
按你配的规则判断“这算不算一件事”、生成事件、可靠地送到你的 agent runtime，
并在 agent 醒来时告诉它“上次醒来之后变了什么”。

你要写的只有两个接口：**数据存哪儿**（`StoragePort`）和**事件交给谁**（`WakePort`）。

```python
from perceptkit import PerceptionKit, IngestContext

kit = PerceptionKit(storage=my_storage, wake=my_runtime, definitions=my_rules)

result = kit.ingest(report, context=IngestContext(
    subject_id=user_id,        # 从已认证连接来，绝不信客户端自报
    received_at=now,           # 你的钟
))
# 事件已经落地了。投递由你自己的 worker 驱动：
kit.dispatch_pending(worker_id="w1", now=now)
```

它**不采集数据、不实现数据库、不做加解密、不调模型、不读时钟** —— 那些是宿主的事。
零第三方依赖（有 AST 测试盯着这条）。

**顺序不在你手里，这是有意的。** “先落地再投递”“迟到的数据不覆盖当前值”
“同一件事崩溃重投也只提醒一次” —— 这些是正确性问题，留给每个宿主自己发挥的结果是
同一个包装到四个宿主上、四种可靠性。所以顺序在包里定死，你只填被调用的方法体。
就像你写 React 组件但不决定什么时候渲染。

---

## 不写代码的话，它在做什么

一句话：让你的 agent 因为你的生活醒来；醒来以后说不说话，由它自己决定。

- **因为发生了事才醒，不是因为闹钟。** 你到了常去的地方、离开一阵后回到 App、
  打开屏幕共享、拍了新照片 —— 这些才会叫醒它（`rules.defaults`、`should_wake`）。
- **醒来时知道变了什么。** 换了城市、在听什么歌、睡了一觉、下雨了，
  压成一张短纸条交给它；什么都没变，就什么都不写（`change_note`）。
- **只让它知道，不替它开口。** 接着睡、看一眼、还是来找你，是它自己的选择。
  库里没有任何“该说话了”的指令。
- **不把数字塞给它。** 它拿到的是“睡眠有明显变化”，想知道具体多少，
  它可以自己去查（`build_perception_glance`）。
- **不编造。** 没戴表不等于一步没走，关了权限不等于没发生（`classify`）。
- **不反复叫醒。** 重复的、抖动的上报会被拦下；连着几天的异常，
  只在第一天叫醒一次（去重、防抖、`should_trigger`）。

---

## 安装

```bash
pip install perceptkit        # 或 uv add perceptkit
```

需要 Python 3.10 及以上。

从源码跑（想改它、或者想先看看它怎么判断）：

```bash
git clone https://github.com/teleport-computer/perceptkit.git
cd perceptkit
uv run pytest                           # 全部测试
uv run python3 examples/quickstart.py   # 一分钟看它怎么判断
```

想在别的项目里依赖 main 上的最新代码：

```toml
# 另一个项目的 pyproject.toml
perceptkit = { git = "https://github.com/teleport-computer/perceptkit.git" }
```

或者本地路径依赖（两个仓库在同一台机器上时）：

```bash
uv add --editable ../perceptkit
```

---

## 一分钟跑通

```bash
uv run python3 examples/quickstart.py
```

不联网、不需要 API key、不碰任何存储。走一个具体场景：老王最近几晚睡得
不好，此刻手机检测到他到了常去的“公司”—— 从一条原始测量，一路走到
“该怎么把此刻讲给模型听”。

> 从源码跑时请经过 `uv run`（或先 `uv sync` / `pip install -e .`）。
> 本包是 src-layout，直接 `python3 examples/quickstart.py` 会报
> `ModuleNotFoundError: No module named 'perceptkit'`。

最小代码：

```python
from perceptkit import classify, should_wake, build_perception_glance

# 一条测量：有值、测到是零、没测到、还是不可用？四态分开判断，
# 不能拿“没测到”直接当“测到是 0”，两者会喂出截然不同的错误结论。
state = classify(180.0)   # -> "observed"

# 这次到达值不值得戳一下 agent（30 秒内的第二次到达会被防抖拦下）
ok, reason = should_wake(
    "arrival", enabled_sources=("arrival",),
    last_wake_ts=1000.0, now=1030.0, debounce_sec=60.0,
)                          # -> (False, "debounced")

# 此刻的状况压成一份摘要 —— 只有 True/False，没有一个具体数字
glance = build_perception_glance({"location": {"place_label": "公司"}})
```

---

## 包里有什么

```
src/perceptkit/
  kit.py          PerceptionKit：接入口，ingest / dispatch_pending
  contracts/      上报 / 观测 / 事件 / 回执几个信封 + 可信上下文
                  + 逻辑存储对象 + 投递状态机
  manifest/       每个字段的单一声明处（类型 / 单位 / TTL / 保留期 / 聚合 / 趋势 / 隐私）
                  + 自动检查，让“忘了声明”变成一条红色的测试
  ports/          StoragePort / WakePort —— 你要实现的两个接口
  processing/     校验 → 标准化 → 去重 → 落库 → 当前值 → 聚合 → 求值 → 发件箱
  rules/          内置规则（changed / equals / enters / leaves / threshold_crossing /
                  delta / occurrence / streak / absence）+ 生命周期 + 自定义 evaluator
                  defaults.py     可选的六条默认变化规则
                  daily_steps.py  可选的“步数今天的完整日总量”规则
  queries/        读取侧（带 TTL 判定、趋势模型选择、缺数据显式化、隐私投影）
  conformance/    一致性保证的检查套件 + 内存版存储（测试工具）
  algorithms/     纯函数：
                  observation   四态：observed / observed-zero / not-observed / unavailable
                  wake          值不值得叫醒一次 agent
                  glance        此刻的纯 bool 摘要
                  change_note   上次醒来后变了什么，压成一张短纸条
                  streaks       “连续 N 天”的可执行定义
                  trend_models  三种趋势判读方式：波动 / 漂移 / 周期性
                  history       按天汇总、显著变化
                  attribution   一条测量归本地日历的哪一天
                  identity      一条测量的去重键
  catalog.py      信号有哪些字段、多久算新鲜
  fields.py       agent 能看哪些字段 + 权限判断
  prompts.py      该怎么把这些讲给模型
  retention.py    每类信号的历史留多久
```

**一句话分工**：这个包规定存哪些事实、按什么顺序、满足什么保证，判断“变了什么、
值不值得叫醒”，并提供一组可选的默认规则（宿主可用可换）；宿主决定怎么存、怎么投、
被叫醒之后开不开口。

---

## 它跟这几类东西不是一回事

```
地理围栏 / 系统事件检测 SDK   它们负责“测到了什么”（到没到某个地点、
（Radar、CoreLocation region      解没解锁、屏幕有没有变化）；这个包接手
monitoring、系统健康/屏幕时间框架）  的是下一步 —— “测到的这个变化，够不够
                                  资格戳一下 agent”，它自己不做检测。

推送时机优化 / 用户参与度引擎     它们的目标函数是“提高打开率 / 参与度”；
（send-time optimization、          这个包没有目标函数，只回答一道是非题：
engagement 引擎）                    值不值得，不掺杂“怎么让人多点开”。

健康看板 / Quantified-Self App    它们的核心产品就是把数字摆给你看
（Apple 健康、Oura、WHOOP 这类）    （心率曲线、睡眠时长）；这个包的 glance
                                  刻意反过来 —— 从不吐出一个数字。

主动性 agent 运行时 / 编排框架    “戳醒之后该不该开口、开口说什么”，这些
                                  是宿主运行时的职责；这个包只回答到
                                  “值不值得戳”为止，一步都不往前多走。
```

它是**要不要打扰的判断力**，不是感知系统、不是增长引擎、不是健康 App、
也不是对话运行时。

---

## 三个关键判断

### 1. 戳醒 ≠ 该开口了

戳醒之后，agent 继续睡 / 只看一眼 / 开口说话，是三个平行且同等合法的
结局。这个包只回答“值不值得戳一下”，不参与“戳完之后该怎么办”，
也不产出任何“该说话了”式的措辞。

```
之前（如果 wake 直接等于开口）
  用户到公司 → 库判定“该说话” → agent 不管场合硬接一句“你到公司啦”
  → 用户在开会，手机弹了句废话

之后（这个包的实际语义）
  用户到公司 → should_wake() 只回答“这次到达值得关注”
  → 具体开不开口、说不说话，完全交给宿主运行时按当下场合自己判断
```

### 2. 摘要只出布尔值，从不出数字

```
之前（把数字直接喂给模型）
  “你昨晚睡了 5 小时 12 分钟”
  → 模型像念体检报告一样把这句话复述给用户，而不是自己判断要不要在意

之后（build_perception_glance 的实际产出）
  {"health": {"available": True, "notable_change": True}}
  → 模型自己决定“睡眠有显著变化”值不值得多看一眼；
    值得的话，它主动去查工具拿具体数字 —— 这时候数字才是“被用”，
    而不是“被念出来”
```

### 3. 变化纸条：判断和措辞分开

agent 醒来时，宿主常常想告诉它“上次醒来之后手机上变了什么”。
`detect_changes` 给出结构化的变化项，`render_change_note` 是默认的英文措辞，
`change_note` 是两步连起来。没变的领域一个字不写，整个窗口什么都没变就返回 `None`。

```python
from datetime import datetime, timedelta, timezone
from perceptkit import ChangeWindow, ChangeObservation, change_note

now = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
window = ChangeWindow(
    now=now,
    before={"weather": ChangeObservation("weather", now - timedelta(hours=1), {"condition": "cloudy"})},
    during={"weather": (ChangeObservation("weather", now - timedelta(minutes=8), {"condition": "rain"}),)},
)
change_note(window)
# -> "Since your last wake:\n- weather: now rain (was cloudy)"
```

纸条是讲给 **agent** 听的“变了什么”，不是替它对用户说的话。想换措辞，
就拿 `detect_changes` 的结构化结果自己渲染，不必等 kit 发版。

四个信号态（`classify`）、防抖与开关（`should_wake`）、连续偏离的迟滞判断
（`should_trigger`）、按指标类型选对趋势读法（`model_for`）—— 都是在为这些判断兜底，
细节见对应模块的模块级文档字符串。

---

## 可选的默认规则

不想从零配规则的宿主，可以直接用包里的默认规则，并传入自己的命名前缀：

```python
from perceptkit.rules.defaults import default_wake_definitions

rules = default_wake_definitions("myapp")
# 到达常去的地方、离开一段时间后回到 App、屏幕共享开 / 关、画面变化、新照片
```

`perceptkit.rules.daily_steps` 另外提供“今天走到 N 步”这类判断需要的日总量认可与基线。
`default_moment_definitions("myapp")` 另外提供久别归来、换城市、睡醒、运动结束四条可选时刻规则。
这些都是可选的：用、换、或者完全不用，宿主自己决定。

---

## 库替你做的判断，与不替你做的判断

```
在库里    这个信号有哪些字段、多久算新鲜（catalog） · agent 能看哪些字段、
          该不该给（fields） · 此刻是否有事发生，只出 bool（glance） ·
          上次醒来后变了什么（change_note） · 按天汇总、看出什么趋势变化（history） ·
          该怎么把这些讲给模型（prompts） · 这次变化值不值得叫醒一次 agent（wake） ·
          一条测量到底是“测到是零”还是“压根没测到”（observation） ·
          一条测量该记在本地日历的哪一天（attribution） ·
          “连续 N 天”怎么断续、怎么只在跨入异常时触发一次（streaks） ·
          一组可选的默认规则（rules.defaults / rules.daily_steps） ·
          三种趋势判读方式：波动 / 漂移 / 周期性（trend_models） ·
          每类信号的历史该留多久（retention） · 一条测量的去重键怎么造（identity）

不在库里  采集数据 · 存储 · 加解密 · 账号身份与鉴权 · 定时器 / 调度 ·
          真正调模型 · 叫醒之后开不开口、对用户说什么话
```

---

## 现状

已发布到 PyPI，版本和每一版改了什么见 [CHANGELOG.md](CHANGELOG.md)。
每一版都写明是“只加不改”还是有破坏性变化，升级前看一眼就知道要不要改宿主。

测试全绿，包括 `test_purity.py` 的 AST 扫描（本包只依赖标准库）、
`test_no_host_leakage.py`（不带宿主内部痕迹），以及盯着 `examples/quickstart.py`
一直能跑的 `test_examples.py`。条数不写在这里 —— 每次提交都在变，写死了就是保证会漂。

更深的设计取舍在 [docs/DECISIONS.md](docs/DECISIONS.md)。

## 许可

Apache-2.0
