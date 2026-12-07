# smash-ai

Automates N parallel, isolated Ryujinx instances to boot Super Smash Bros.
Ultimate, navigate menus via computer vision (no OCR), and start a fight —
intended as the data/environment layer for training an AI to play the game.

## Prerequisites

- **Windows 10/11.** The automation relies on Win32 APIs (window capture,
  virtual gamepads) and has only been built/tested on Windows.
- **Python 3.12+** and [uv](https://docs.astral.sh/uv/).
- **A working Ryujinx install** with Super Smash Bros. Ultimate already
  playable on it manually: keys (`prod.keys` etc.), firmware, and the game's
  update/DLC registered. This project does not set any of that up — it
  copies/links from your existing install (see "Configuration" below).
- **[ViGEmBus driver](https://github.com/ViGEm/ViGEmBus/releases)**, required
  by `vgamepad` to create virtual Xbox 360 controllers (one per instance).
- The Super Smash Bros. Ultimate `.nsp` file on disk.

## Installation

```
git clone <this repo>
cd smash-ai
uv sync
```

Then install ViGEmBus (GUI installer, one-time, system-wide) from the link
above if you haven't already.

## Configuration

Edit [src/smash_ai/ryujinx/paths.py](src/smash_ai/ryujinx/paths.py) to match your machine:

| Constant | Meaning |
|---|---|
| `RYUJINX_EXE` | Path to `Ryujinx.exe`. |
| `REFERENCE_RYUJINX_DATA_DIR` | Your existing, already-working Ryujinx data dir (default: `%USERPROFILE%\AppData\Roaming\Ryujinx`). Used as a reference to copy keys/save data/shader cache and junction the firmware from. |

Game-specific paths (the Smash Ultimate `.nsp`, its title ID, the templates
directory) live separately in
[src/smash_ai/paths.py](src/smash_ai/paths.py).

Each automated instance gets its own isolated data directory under
`instances/instance_<N>/` (own save data, config, controller binding) so
multiple instances don't collide — see
[src/smash_ai/instance_setup.py](src/smash_ai/instance_setup.py).

An instance's CPU/shader cache is synced with the *shared* one -- the
reference install's own `games/<title_id>/cache`, the same spot it uses
itself -- on every `start_instance()`/`stop_instance()`, not just the first:
`start_instance()` pulls the shared cache in before launching, and
`stop_instance()` pushes the instance's cache back out once Ryujinx has
actually exited (`instance_setup.sync_cache_in`/`sync_cache_out`). Without
this, every instance recompiled every shader from zero as it hit it, which is
the biggest source of in-match stutter -- now manual play and every automated
instance draw from, and feed into, one growing pool. The copy is skipped when
the two already match in size, so a sync with nothing new to move is cheap.

Caveat: this is a last-writer-wins copy, not a merge (Ryujinx's cache files
aren't mergeable outside the emulator itself). Fine for the common case --
one instance at a time, or instances mostly hitting the same content -- but
if two instances run concurrently and each compiles something unique,
whichever stops last overwrites the shared pool with its own version, quietly
dropping the other's unique additions from it (that instance still keeps its
own copy locally until its *next* start pulls the shared one back over it).
Shader recompilation after a Ryujinx version update isn't avoidable this way
either: the cache is tied to the emulator build
(`cache/cpu/<core>/<version>-*.cache`).

### Canonical frame and templates

Every template and coordinate lives in one "canonical" frame: the raw window
capture with Ryujinx's menu/status bars cut off, trimmed to a centred 16:9
(so a wider or taller window never adds black bars), then resized to
1920x1080 (`ryujinx/frame.py`: `capture_game()`). Because of that, navigation
works at any window size (verified from 1000x900 to the default 1920x1137).
The default window is 1920x1137, which leaves a game area of exactly
1920x1080 (plus Ryujinx's 35px menu bar and 22px status bar), i.e. a 1:1 view
of the docked render; on a 1080p monitor Windows clamps the window and the
game area shrinks a little. Pass `window_size=` to change it. The render resolution is set per
instance with `docked` (1080p, or 720p handheld when `False`) and
`resolution_scaling` (`"x1"`..`"x4"`, or `"custom"` together with
`factor=<float>`), e.g.:

```python
SmashInstance(instance_id=0)                                         # docked, x1 = 1080p (default)
SmashInstance(instance_id=0, resolution_scaling="x2")                # supersampled
SmashInstance(instance_id=0, resolution_scaling="custom", factor=0.3)  # ~300p, much cheaper to emulate
```

Navigation was verified down to a ~300p render, since everything is matched
in the canonical frame. `factor` is rejected unless `resolution_scaling` is
`"custom"`.

Image templates live under [templates/](templates/):

- `screens/` -- reference frames per menu screen (`ImageLibrary`).
- `rulesets/` + `ruleset_selected_icon.png` -- the five bundled rulesets
  (`lvl 1`-`lvl 5`) are specific to however rulesets happen to be named on the
  reference install; create/rename rulesets there and recalibrate (see
  `rulesets.py`) if yours differ.
- `char_<slug>_confirmed.png` -- one crop of the bottom-left P1 info panel
  per fighter. The panel shows the *hovered* fighter, so matching it tells
  the navigator exactly where the cursor is (`charselect.identify_hovered_character`)
  without having to track the hand token.

`charselect.CHARACTER_POSITIONS` covers the full 83-character roster
available on the reference save as of 2026-12-06. `pick_character()` /
`start_fight()` take the character name as a lowercase, underscore-separated
slug matching the keys there (e.g. `"pokemon_trainer"`,
`"mr_game_and_watch"`, `"rob"`, `"rosalina_and_luma"`). If your roster
differs (DLC not yet owned, Mii Fighters created, etc.), the grid layout and
panel templates need to be re-captured: hover each fighter, save the panel
crop (`charselect.panel_crop`) as its template and update the positions.

The cursor speed varies with the setup, so `pick_character()` re-measures it
from its own pushes; if the hand is lost off the grid it homes it via the
top-left corner. `scripts/pick_character_test.py` and
`scripts/window_size_test.py` exercise this end to end.

## Running

There's no CLI entry point yet. The
public API is `smash_ai.smash_instance.SmashInstance`:

```python
from smash_ai.smash_instance import SmashInstance

instance = SmashInstance(instance_id=0, output_resolution=(512, 288), output_is_rgb=False)
fight = instance.start_fight("lvl 3", "lucina")  # boots to an active match

frame, frame_id = fight.get_frame()        # (H, W) uint8 grayscale (or (H, W, 3) RGB)
fight.send_smash_input(attack=True, l_stick=(1.0, 0.0))

instance.pause_emulation()                 # Ryujinx's own F5 hotkey
instance.resume_emulation()
```

`SmashInstance`/`RyujinxInstance` also support `with`, which guarantees
`stop_instance()` runs even if the body raises (so a crash mid-script can't
leave an orphaned Ryujinx process running) -- note that `with` itself does
*not* start the instance, you still call `start_instance()` or `start_fight()`
inside the block:

```python
with SmashInstance(instance_id=0) as instance:
    fight = instance.start_fight("lvl 3", "lucina")
    ...
# stop_instance() has already run here, even on an exception
```

`start_instance()` also now refuses to launch a second Ryujinx process
against an `instance_id` whose data directory is already in use by a live
one (raises `RuntimeError` instead of corrupting both).

Construct every `SmashInstance(instance_id=i)` for i = 0..N-1 in a plain sequential loop
*before* starting any of their fights (every example script below does this)
-- see the comment in `ryujinx/instance.py: RyujinxInstance.__init__` for why
this ordering matters for multi-instance use.

Runnable examples:

```
uv run python scripts/example_smash_instance.py        # one instance: start_fight, get_frame, pause/resume
uv run python scripts/example_two_smash_instances.py    # two instances concurrently, one thread each
```

Both boot Title -> Smash -> a named ruleset -> character select (Lucina) ->
match start, driven by `smash_ai.navigator.boot_to_fight`.

`scripts/pick_character_test.py` (hover accuracy over several fighters) and
`scripts/window_size_test.py` (whole flow at a given window size) are the
validation scripts for the navigation code.

## Recording a fight you play yourself

To give the model moves it would never discover on its own, record human play:

```
uv run python scripts/controller_test.py   # once: check your pad's mapping
uv run python scripts/record_fight.py
```

It boots an instance and forwards your real controller to the emulator through
a virtual pad. You drive the menus yourself (pick your character, set up the
match). Recording starts when you press `+` on the "Ready to Fight" screen and
stops automatically when the results screen appears (a few seconds of tail are
kept). Flags: `--matches N` (record several in a row), `--auto` (navigate to
the match with the bot instead of by hand; needs `--character`/`--ruleset`),
`--controller` (pick a pad). Each match writes
`recordings/<timestamp>.../`:

- `video.mp4` -- 1920x1080, constant 60 fps, H.264 (NVENC if available).
- `inputs.npz` -- per video frame: `buttons` (XInput bitmask), `lt`/`rt`
  (0-255), `lx`/`ly`/`rx`/`ry` (int16, y up), `frame_time`, `frame_dup`; plus
  the raw change log (`event_*`). `smash_instance.pad_state_to_smash_input()`
  converts a state to `send_smash_input` arguments.
- `meta.json` -- frame count, duplicated frames, duration, errors.

Notes:

- Controllers are read through SDL (`ryujinx/sdl_controller.py`), so a genuine
  Switch Pro Controller works; XInput pads work too (`ryujinx/input_source.py`).
- Needs `ffmpeg` on PATH and the emulator window fully visible on the primary
  monitor (DXGI desktop duplication via `dxcam`: don't cover or move it).
- If capture falls behind, missing frames repeat the previous one, so video
  time equals wall time. `frame_dup` flags every frame whose pixels are
  identical to the previous one -- that catch-up repeat, but also (usually the
  bigger share) a frame the emulator simply hadn't updated yet, which is
  otherwise invisible since capture timing looks fine. 5-25% is typical for
  this emulator at 60fps capture; it means Ryujinx isn't actually rendering a
  new frame every slot, not that recording/replay is broken. A warm-up stall of
  ~20 duplicated frames at the start is normal on top of that.
- Emulator input lag: a press shows on screen ~8-10 frames (130-170 ms) later.
- End detection (`results.py`) matches the results-screen rank banner.

## Reward / evaluation

`evaluator.MatchEvaluator.update(canonical_frame)` returns the reward since the
previous frame: `0.01 * (damage dealt - damage taken)` in percent, `+/-0.5` per
stock taken/lost, `+0.005` per percent P1 heals (`-0.005` when P2 heals), and `+/-(1 + early)` when the results screen shows who won, where
`early = 0.5 + 0.01 * seconds left` if the fight ended with time on the clock
(else 0; the "TIME!" banner marks a timeout): winning early earns a lot more, losing early costs a lot more. The
clock is read by `timer.read_seconds_left`. Percents
are read by `hud.read_percent` (digit template matching on the HUD, integer part
only); a stock lost is detected as the victim's percent resetting to 0, and
`PercentTracker` keeps readings monotonic so misreads and hit-animation frames
don't create fake damage. `results.p1_won` reads the winner off the results
screen. Assumes the 1v1 HUD layout (P1 left, P2 right). Templates live in
`templates/hud/`, cut from recorded fights.

## Project layout

`src/smash_ai/ryujinx/` is a generic Ryujinx automation layer — nothing in it
is specific to Smash Ultimate, and it's meant to be reusable for automating
any Ryujinx-run game:

- `launcher.py`, `instance_setup.py` — spawns isolated Ryujinx instances
  (`prepare_instance` takes a `title_id` so it isn't tied to any one game).
- `capture.py` — screenshots a window by HWND (PrintWindow-based; see "Known
  limitations" below).
- `background_capture.py` — runs `capture.py` on a dedicated background
  thread per instance, publishing `(frame, frame_id)` so a caller's
  `get_frame()` is a cheap non-blocking read instead of paying the ~35ms
  capture cost inline. This is the capture backend `RyujinxInstance` actually
  uses.
- `frame.py` — crops the captured window down to just the in-game render
  (excluding Ryujinx's own menu/status bars, and trimmed to 16:9) and either
  upscales it to the canonical 1920x1080 frame (`capture_game`) or downsizes
  it to a model-ready observation frame (RGB or grayscale).
- `vision.py`, `classifier.py` — template-matching / KNN classification
  helpers.
- `gamepad.py` — virtual XInput gamepad wrapper (`vgamepad`).
- `keyboard_input.py` — drives Ryujinx's own native UI (menus/dialogs) via
  real keyboard input, for the parts that aren't the emulated game surface.
- `instance.py` — `RyujinxInstance`, the generic per-instance class: launch,
  background capture, virtual gamepad input, pause/resume.

Everything else in `src/smash_ai/` is Smash Ultimate-specific:

- `navigator.py`, `rulesets.py`, `charselect.py` — screen-by-screen
  navigation logic (title/menus, ruleset list, character-select cursor).
- `smash_instance.py` — `SmashInstance` (extends `RyujinxInstance` with
  observation-frame cropping/resizing and a semantic action API) and
  `FightSmashInstance` (the handle `start_fight()` returns once a match has
  actually started). By default `start_fight()` also cycles R a random 0..7
  times before confirming, landing the fighter on a random costume/colour
  each game (`randomize_costume=False` to disable) -- so the model sees its
  fighter in varied skins instead of always the default, which matters once
  it has to recognise its own fighter regardless of player slot. The number
  of R presses used is on the returned handle as `fight.costume`.
- `paths.py` — this game's title ID, NSP path, and templates directory
  (generic paths like `RYUJINX_EXE` live in `ryujinx/paths.py` instead).

`scripts/` holds standalone scripts: examples, validation (`pick_character_test`,
`window_size_test`), calibration (`calibrate_rulesets`) and `record_fight`.

## Known limitations

- **Capture speed**: `capture_window()` (PrintWindow-based) measures at
  ~35ms/call (~28Hz ceiling) on the dev machine, and will be lower across N
  concurrent instances.
  [windows-capture](https://pypi.org/project/windows-capture/) (built on the
  Windows.Graphics.Capture API) was evaluated as a faster alternative and
  dropped -- it was found to reproducibly drop a ~51px-wide strip of the right edge of
  Ryujinx's actual in-game Vulkan render to pure black during real 3D
  gameplay (confirmed across two separate instances; simple 2D UI like
  loading screens captured fine). `ryujinx/background_capture.py` instead
  runs the slower but verified-correct `capture_window()` on a background
  thread, so `get_frame()` is at least a non-blocking read even though raw
  throughput stays ~28-30Hz. Revisit if this is ever root-caused or a
  different capture library is tried (e.g. `dxcam`).
- **`frame_id` counts capture attempts, not unique rendered frames**: because
  `background_capture.py` polls continuously rather than being event-driven,
  `frame_id` keeps advancing at the capture rate even while the emulator is
  genuinely paused. Don't use `frame_id` alone to detect whether the game is
  still actually running/rendering -- compare pixel content instead (see
  `scripts/example_smash_instance.py` for the pattern).
- **Virtual gamepad creation order**: all `vgamepad` Xbox 360 pads share one
  SDL joystick GUID distinguished only by *creation order*, so instance `i`'s
  pad must be the `i`-th one constructed. `RyujinxInstance` creates its pad
  in `__init__` (not lazily in `start_instance()`) specifically so that
  constructing instances in a plain sequential loop keeps this correct even
  when their fights are later started concurrently on separate threads.
  Constructing instances out of order, or on separate threads, can silently
  misassign pads.
- `update_path`/`dlc_path` on `RyujinxInstance.__init__` aren't wired up yet
  -- `prepare_instance` still only registers updates/DLC by copying from a
  pre-existing, already-working reference Ryujinx install
  (`REFERENCE_RYUJINX_DATA_DIR`), rather than from explicit paths passed in.
- No reward-signal extraction (damage %, stocks, match end) exists yet — the
  pipeline currently only gets a match started, it doesn't play or score one.
