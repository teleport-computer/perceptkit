# perceptkit

[中文](https://github.com/teleport-computer/perceptkit/blob/main/README.md) | English

**The "should I interrupt?" layer of proactive perception: from a device report to "time to nudge the agent."**

Your device hands it what it sensed, in a standard envelope. perceptkit validates,
normalizes, deduplicates, orchestrates persistence, decides by your rules whether
"this counts as something," produces events, delivers them reliably to your agent
runtime, and, when the agent wakes, tells it what changed since it last woke.

You write exactly two interfaces: **where data is stored** (`StoragePort`) and
**who receives events** (`WakePort`).

```python
from perceptkit import PerceptionKit, IngestContext

kit = PerceptionKit(storage=my_storage, wake=my_runtime, definitions=my_rules)

result = kit.ingest(report, context=IngestContext(
    subject_id=user_id,        # from an authenticated connection; never trust the client's claim
    received_at=now,           # your clock
))
# The event is already persisted. Delivery is driven by your own worker:
kit.dispatch_pending(worker_id="w1", now=now)
```

It **does not collect data, implement a database, encrypt, call a model, or read
the clock.** Those belong to the host. It has zero third-party dependencies, and an
AST test enforces that.

**You don't control the ordering, on purpose.** "Persist before delivering,"
"late data never overwrites the current value," "a crash-and-redeliver still notifies
only once": these are correctness properties. Leave them to each host and the same
package wrapped by four hosts ends up with four different reliability levels. So the
ordering is fixed inside the package, and you only fill in the method bodies it calls.
Like writing a React component without deciding when it renders.

---

## What it does, without the code

In one sentence: your agent wakes up because of your life, and once awake, whether it
speaks is its own call.

- **It wakes because something happened, not because of an alarm.** You arrived somewhere
  familiar, came back to the app after a while away, turned on screen sharing, took a new
  photo: these are what wake it (`rules.defaults`, `should_wake`).
- **On waking, it learns what changed.** A new city, the song you're playing, a night's
  sleep, rain starting: compressed into a short note. If nothing changed, nothing is
  written (`change_note`).
- **It gets told, never spoken for.** Going back to sleep, taking a glance, or coming to
  find you is the agent's own choice. The library contains no "time to talk" instruction.
- **No numbers pushed at it.** It receives "sleep changed notably"; if it wants the exact
  figure, it can look it up (`build_perception_glance`).
- **Nothing made up.** Not wearing a watch isn't zero steps; a revoked permission isn't
  "nothing happened" (`classify`).
- **No repeated wake-ups.** Duplicate and jittery reports are filtered out; a run of bad
  days wakes it once, on the first day (dedupe, debounce, `should_trigger`).

---

## Install

```bash
pip install perceptkit        # or: uv add perceptkit
```

Requires Python 3.10 or later.

Run from source (to modify it, or to see how it decides first):

```bash
git clone https://github.com/teleport-computer/perceptkit.git
cd perceptkit
uv run pytest                           # full test suite
uv run python3 examples/quickstart.py   # see how it decides, in one minute
```

Depend on the latest code from `main` in another project:

```toml
# the other project's pyproject.toml
perceptkit = { git = "https://github.com/teleport-computer/perceptkit.git" }
```

Or as a local path dependency (both repos on the same machine):

```bash
uv add --editable ../perceptkit
```

---

## One-minute walkthrough

```bash
uv run python3 examples/quickstart.py
```

No network, no API key, no storage. It walks one concrete scenario: someone has
slept badly for a few nights, and right now their phone detects that they've
arrived at a familiar place, "the office." It goes from a single raw measurement
all the way to "how should this moment be described to the model." The example's
output is in Chinese.

> When running from source, go through `uv run` (or `uv sync` / `pip install -e .` first).
> The package uses a src layout, so a bare `python3 examples/quickstart.py` fails with
> `ModuleNotFoundError: No module named 'perceptkit'`.

Minimal code:

```python
from perceptkit import classify, should_wake, build_perception_glance

# One measurement: a value, an observed zero, not observed, or unavailable?
# The four states are kept apart. Treating "not observed" as "observed as 0"
# feeds the model a very different, and wrong, conclusion.
state = classify(180.0)   # -> "observed"

# Is this arrival worth nudging the agent? (A second arrival 30 s later is debounced.)
ok, reason = should_wake(
    "arrival", enabled_sources=("arrival",),
    last_wake_ts=1000.0, now=1030.0, debounce_sec=60.0,
)                          # -> (False, "debounced")

# Compress the current moment into a glance: only True/False, never a number.
# "公司" means "office"; place labels are whatever the user named the place.
glance = build_perception_glance({"location": {"place_label": "公司"}})
```

---

## What's in the package

```
src/perceptkit/
  kit.py          PerceptionKit: the entry point, ingest / dispatch_pending
  contracts/      envelopes for report / observation / event / receipt, trusted context,
                  logical storage objects, delivery state machine
  manifest/       single declaration point per field (type / unit / TTL / retention /
                  aggregation / trend / privacy) + automatic checks that turn
                  "forgot to declare it" into a red test
  ports/          StoragePort / WakePort: the two interfaces you implement
  processing/     validate → normalize → dedupe → persist → current value →
                  aggregate → evaluate → outbox
  rules/          built-in rules (changed / equals / enters / leaves / threshold_crossing /
                  delta / occurrence / streak / absence) + lifecycle + custom evaluators
                  defaults.py     six optional default change rules
                  daily_steps.py  optional "today's complete step total" rule
  queries/        read side (TTL freshness, trend-model selection, explicit missing data,
                  privacy projection)
  conformance/    consistency-guarantee check suite + in-memory storage (testing tools)
  algorithms/     pure functions:
                  observation   four states: observed / observed-zero / not-observed / unavailable
                  wake          is this worth waking the agent once?
                  glance        a pure-boolean summary of right now
                  change_note   what changed since the last wake, as a short note
                  streaks       an executable definition of "N days in a row"
                  trend_models  three ways to read a trend: fluctuating / drifting / periodic
                  history       daily rollups, notable changes
                  attribution   which local calendar day a measurement belongs to
                  identity      a measurement's dedupe key
  catalog.py      which fields a signal has, and how long it stays fresh
  fields.py       which fields the agent may see + permission checks
  prompts.py      how to describe all this to the model
  retention.py    how long each signal's history is kept
```

**Division of labor in one line:** the package defines which facts are stored, in
what order, under what guarantees; it decides "what changed, and is it worth a wake";
and it ships optional default rules the host can use or replace. The host decides how
to store, how to deliver, and whether to speak once woken.

---

## What it is not

```
Geofencing / system event SDKs     They handle "what was detected" (arrived at a
(Radar, CoreLocation region          place, unlocked, the screen changed). This
monitoring, health / screen-time     package takes the next step: "is this change
frameworks)                          worth nudging the agent?" It detects nothing itself.

Send-time optimization /           Their objective is open rate / engagement.
engagement engines                   This package has no objective function. It
                                     answers a yes/no question, "is it worth it,"
                                     with nothing about "how to get more taps."

Health dashboards / Quantified-    Their core product is showing you numbers
Self apps (Apple Health, Oura,       (heart-rate curves, sleep duration). This
WHOOP, ...)                          package's glance does the opposite: it never
                                     emits a number.

Proactive agent runtimes /         "Should the agent speak once woken, and what
orchestration frameworks             should it say" belongs to the host runtime.
                                     This package stops at "worth a nudge" and goes
                                     not one step further.
```

It is **judgment about whether to interrupt.** It is not a sensing system, a growth
engine, a health app, or a conversation runtime.

---

## Three key decisions

### 1. Woken ≠ time to speak

Once woken, the agent may go back to sleep, take a glance, or speak. These are three
parallel, equally valid outcomes. The package only answers "worth a nudge?" It takes
no part in what happens after, and produces no "time to talk" wording.

```
Before (if wake meant speak)
  user arrives at the office → library decides "speak" → the agent blurts
  "You're at the office!" regardless of context
  → the user is in a meeting, and their phone buzzes with noise

After (what the package actually means)
  user arrives at the office → should_wake() only says "this arrival is worth attention"
  → whether to speak, and what to say, is left entirely to the host runtime
```

### 2. The glance returns booleans, never numbers

```
Before (feeding numbers straight to the model)
  "You slept 5 hours 12 minutes last night"
  → the model recites it back like a medical report instead of deciding whether it cares

After (what build_perception_glance actually returns)
  {"health": {"available": True, "notable_change": True}}
  → the model decides whether "sleep changed notably" deserves a closer look;
    if so, it calls a tool for the exact figure. Now the number is used,
    not read aloud.
```

### 3. The change note: judgment separated from wording

When the agent wakes, hosts often want to tell it what changed on the phone since it
last woke. `detect_changes` returns structured change items, `render_change_note` is
the default English wording, and `change_note` chains the two. Domains that didn't
change get no line at all; if nothing changed in the window, it returns `None`.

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

The note tells the **agent** what changed. It is not something said to the user on the
agent's behalf. To change the wording, render the structured result of `detect_changes`
yourself; no need to wait for a release.

The four signal states (`classify`), debouncing and switches (`should_wake`), hysteresis
for sustained deviations (`should_trigger`), and picking the right trend reading per
metric type (`model_for`) all back these decisions. Details are in each module's
docstring (written in Chinese).

---

## Optional default rules

Hosts that don't want to configure rules from scratch can use the bundled defaults
with their own namespace prefix:

```python
from perceptkit.rules.defaults import default_wake_definitions

rules = default_wake_definitions("myapp")
# arriving at a familiar place, returning to the app after time away,
# screen sharing on / off, scene change, new photo
```

`perceptkit.rules.daily_steps` adds the daily-total qualification and baseline needed
for judgments like "tell me when I hit N steps today." All of these are optional: use
them, replace them, or skip them entirely.
`default_moment_definitions("myapp")` separately offers four optional moment rules
for returning after an absence, changing cities, ending sleep, and ending a workout.

---

## What the library decides for you, and what it doesn't

```
In the library   which fields a signal has, how long it stays fresh (catalog) ·
                 which fields the agent may see (fields) · whether something is
                 happening right now, booleans only (glance) · what changed since
                 the last wake (change_note) · daily rollups and trend changes (history) ·
                 how to describe this to the model (prompts) · whether a change is
                 worth waking the agent once (wake) · whether a measurement is
                 "observed zero" or "not observed at all" (observation) · which local
                 calendar day a measurement belongs to (attribution) · how "N days in
                 a row" breaks and resumes, firing only on entering the abnormal state
                 (streaks) · optional default rules (rules.defaults / rules.daily_steps) ·
                 three trend readings: fluctuating / drifting / periodic (trend_models) ·
                 how long each signal's history is kept (retention) · how a
                 measurement's dedupe key is built (identity)

Not in it        data collection · storage · encryption · account identity and auth ·
                 timers / scheduling · actually calling a model · whether to speak
                 once woken, and what to say to the user
```

---

## Status

Published on PyPI. Versions and what changed in each are in [CHANGELOG.md](CHANGELOG.md)
(written in Chinese). Each entry says whether the release is additive-only or breaking, so you
know before upgrading whether your host needs changes.

The test suite is green, including the AST scan in `test_purity.py` (standard library
only), `test_no_host_leakage.py` (no host-internal traces), and `test_examples.py`,
which keeps `examples/quickstart.py` runnable. The test count isn't written here; it
changes with every commit, and a hard-coded number is guaranteed to drift.

Deeper design trade-offs are in [docs/DECISIONS.md](docs/DECISIONS.md) (in Chinese).

## License

Apache-2.0
