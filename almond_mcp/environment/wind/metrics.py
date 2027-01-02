"""What a wind study can show, in one table: the live view, the saved arrays, the pictures, the drawing in Rhino and
the texts all read it. A new result is one entry here and one in ``studies.DISPLAY`` (unit, range, colours, title);
tests/test_wind_contract.py then names the lists outside Python (the tool, the plug-in, the page) that must offer it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .. import studies


@dataclass(frozen=True)
class Metric:
    array: str                                      # its name in the saved run, and in studies.DISPLAY
    # from a plane (``speed`` m/s and ``vector``, both by row and column) and the open-ground speed at its height;
    # called for every live frame and for the final mean
    values: Callable[[dict, float], np.ndarray]
    live_max: Callable[[float], float]              # top of the live view's colour range, from the open-ground speed
    explained: Callable[[float, float], str]        # for a height (m) and the open-ground speed

    @property
    def unit(self) -> str:
        return studies.DISPLAY[self.array][0]

    @property
    def title(self) -> str:
        return studies.DISPLAY[self.array][4]


METRICS: dict[str, Metric] = {                      # by the name used for ``display``
    "ratio": Metric(
        "wind_ratio", lambda plane, ref: np.asarray(plane["speed"], float) / ref, lambda ref: 2.0,
        lambda height, ref: f"mean speed at {height:g} m divided by the undisturbed approach-flow speed at the same height "
                            f"({ref:.2f} m/s): above 1 = windier than open ground, below 1 = sheltered"),
    "speed": Metric(
        "wind_speed", lambda plane, ref: np.asarray(plane["speed"], float), lambda ref: max(2.0, math.ceil(2.0 * ref)),
        lambda height, ref: f"mean wind speed at {height:g} m above the ground, m/s"),
}
ARRAYS = [m.array for m in METRICS.values()]


def get(display: str) -> Metric:
    if display not in METRICS:
        raise ValueError(f"display must be one of {list(METRICS)}")
    return METRICS[display]
