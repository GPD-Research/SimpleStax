"""The steps from an idea to a stacked image, in the order the app walks them."""

from __future__ import annotations

from enum import Enum

from simplestax.subjects import Engine


class Stage(Enum):
    VIDEO = (
        "Video",
        "Pick a video clip, extract & preview the sharpest frames, then stack.",
    )
    PLAN = ("Plan", "What to shoot, with which lens, and how many frames of each kind.")
    SHOOT = (
        "Shoot",
        "A checklist for the night: flats at twilight, lights once dark, then darks and bias.",
    )
    IMPORT = ("Import", "Bring in the frames, sort them by kind and reject unusable ones.")
    CALIBRATE = ("Calibrate", "Build master darks, flats and bias and apply them to the lights.")
    STACK = ("Stack", "Register the lights, reject outliers and combine them.")
    FINISH = (
        "Finish",
        "An automatic finish for the subject, every step on a slider, then export.",
    )

    def __init__(self, title: str, blurb: str) -> None:
        self.title = title
        self.blurb = blurb

    @property
    def guided(self) -> bool:
        """Steps that belong to the wizard and disappear when it is turned off."""
        return self in (Stage.PLAN, Stage.SHOOT)


def visible_stages(
    guided: bool, engine: Engine | None = None, advanced: bool = False
) -> list[Stage]:
    if not advanced and engine is Engine.PLANETARY:
        return [Stage.VIDEO, Stage.FINISH]
    if not advanced and engine is Engine.LUNAR_HDR:
        return [Stage.IMPORT, Stage.STACK, Stage.FINISH]
    return [stage for stage in Stage if stage is not Stage.VIDEO and (guided or not stage.guided)]
