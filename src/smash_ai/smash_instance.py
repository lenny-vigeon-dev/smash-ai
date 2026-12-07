"""Smash Ultimate-specific instance API, built on the generic
smash_ai.ryujinx.instance.RyujinxInstance.

This is the real implementation of the class-based design sketched in
draft.py, wired to the existing, already-validated navigation pipeline in
navigator.py/rulesets.py/charselect.py.
"""

from __future__ import annotations

import numpy as np

from smash_ai.navigator import boot_to_main_hub, enter_smash_rules, pick_character
from smash_ai.navigator import start_fight as _navigator_start_fight
from smash_ai.paths import GAME_FILE, GAME_TITLE_ID
from smash_ai.ryujinx.frame import extract_frame
from smash_ai.ryujinx.gamepad import NINTENDO_A, NINTENDO_B, NINTENDO_X
from smash_ai.ryujinx.instance import RyujinxInstance
from smash_ai.ryujinx.instance_setup import ResolutionScaling
from smash_ai.ryujinx import xinput

# Smash Ultimate's default control scheme (unchanged since Smash 4): Attack
# on A, Special on B, Jump on X (or Y -- X chosen here), Shield on either
# trigger, Grab on either shoulder button. L/R/ZL/ZR aren't affected by
# Ryujinx's A/B/X/Y swap quirk, so they're used directly (no NINTENDO_ alias
# needed for them).
_SHIELD_BUTTON = "zl"
_GRAB_BUTTON = "l"

_TRIGGER_PRESSED = 64  # of 255: how far a trigger must be pulled to count as shield


def pad_state_to_smash_input(state: xinput.PadState) -> dict:
    """Converts a raw controller snapshot (xinput.PadState, e.g. a recorded
    frame) into `SmashInstance.send_smash_input` keyword arguments.

    Buttons are read by position, as Ryujinx maps them: Xbox B is Nintendo A
    (attack), Xbox A is Nintendo B (special), X and Y are both jump, either
    trigger is shield and either shoulder is grab. Everything else (d-pad
    taunts, start, stick clicks) is dropped -- use the raw state if you need it.
    """
    b = state.buttons

    def axis(value: int) -> float:
        return max(-1.0, min(1.0, value / 32767))

    return {
        "l_stick": (axis(state.lx), axis(state.ly)),
        "r_stick": (axis(state.rx), axis(state.ry)),
        "jump": bool(b & (xinput.X | xinput.Y)),
        "attack": bool(b & xinput.B),
        "special": bool(b & xinput.A),
        "shield": state.lt >= _TRIGGER_PRESSED or state.rt >= _TRIGGER_PRESSED,
        "grab": bool(b & (xinput.LEFT_SHOULDER | xinput.RIGHT_SHOULDER)),
    }


class FightSmashInstance:
    """A handle to an in-progress Smash Ultimate match, returned by
    SmashInstance.start_fight(). Thin by design: get_frame/send_smash_input
    just delegate to the parent instance -- see smash_instance.py's history
    in draft.py for why this doesn't own its own frame-timing state."""

    def __init__(self, parent: "SmashInstance", *, costume: int = 0) -> None:
        self.parent = parent
        self.costume = costume  # number of R presses used to pick the fighter's costume/colour

    def get_frame(self) -> tuple[np.ndarray, int]:
        return self.parent.get_frame()

    def send_smash_input(self, **kwargs) -> None:
        self.parent.send_smash_input(**kwargs)


class SmashInstance(RyujinxInstance):
    """Navigation is resolution- and window-size-independent: every template
    and coordinate lives in a canonical 1920x1080 game-only frame (see
    ryujinx/frame.py), so it works from windows of any size/aspect ratio and
    even with the render resolution dropped to ~300p (resolution_scaling=
    "custom", factor=0.3) -- handy for faster emulation with many instances.
    """

    def __init__(
        self,
        *,
        instance_id: int,
        output_resolution: tuple[int, int] = (512, 288),
        output_fps: int = 60,  # informational only -- see FightSmashInstance docstring
        output_is_rgb: bool = False,
        game_path: str = str(GAME_FILE),
        title_id: str = GAME_TITLE_ID,
        window_size: tuple[int, int] = (1920, 1137),
        docked: bool = True,
        resolution_scaling: ResolutionScaling = "x1",
        factor: float = 1.0,
        hide_logs: bool = False,
    ) -> None:
        super().__init__(
            instance_id=instance_id, title_id=title_id, game_path=game_path, window_size=window_size,
            docked=docked, resolution_scaling=resolution_scaling, factor=factor,
            hide_logs=hide_logs,
        )
        self.output_resolution = output_resolution
        self.output_fps = output_fps
        self.output_is_rgb = output_is_rgb

    def get_frame(self) -> tuple[np.ndarray, int]:
        """Overrides RyujinxInstance.get_frame to always crop Ryujinx's
        chrome and apply this instance's configured output resolution/color
        mode -- the generic crop_chrome/raw-resolution version is still
        available via the parent class if ever needed."""
        frame, frame_id = super().get_frame()  # raw: extract_frame does the crop
        mode = "rgb" if self.output_is_rgb else "gray"
        return extract_frame(frame, mode=mode, size=self.output_resolution), frame_id

    def start_fight(
        self, ruleset_name: str, character: str = "lucina", *, debug_view: bool = False, randomize_costume: bool = True,
    ) -> FightSmashInstance:
        """Boots this instance (if not already running -- safe to call
        start_instance() yourself first, e.g. to pause/resume before
        fighting) and navigates Title -> Smash -> `ruleset_name` ->
        character select (`character`) -> match start. `debug_view` draws
        the character-select cursor chase in the terminal. `randomize_costume`
        picks a random costume/colour for the fighter before starting (see
        navigator.start_fight) so the model sees its fighter in different
        skins across games -- useful regardless of which player slot it ends
        up controlling. The costume index used is on the returned
        FightSmashInstance as `.costume`."""
        if self.proc is None:
            self.start_instance()
        boot_to_main_hub(self.hwnd, self.pad)
        enter_smash_rules(self.hwnd, self.pad, ruleset_name)
        pick_character(self.hwnd, self.pad, character, debug_view=debug_view)
        costume = _navigator_start_fight(self.hwnd, self.pad, randomize_costume=randomize_costume)
        return FightSmashInstance(self, costume=costume)

    def send_smash_input(
        self,
        l_stick: tuple[float, float] = (0.0, 0.0),
        r_stick: tuple[float, float] = (0.0, 0.0),
        jump: bool = False,
        attack: bool = False,
        special: bool = False,
        shield: bool = False,
        grab: bool = False,
    ) -> None:
        buttons = set()
        if jump:
            buttons.add(NINTENDO_X)
        if attack:
            buttons.add(NINTENDO_A)
        if special:
            buttons.add(NINTENDO_B)
        if shield:
            buttons.add(_SHIELD_BUTTON)
        if grab:
            buttons.add(_GRAB_BUTTON)
        self.send_input(buttons=frozenset(buttons), left_stick=l_stick, right_stick=r_stick)
