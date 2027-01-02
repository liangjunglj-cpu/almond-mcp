"""What the study asks of a solver, and the one place that builds one.

Another solver (CUDA, Metal, a remote machine) needs the methods below, an entry in ``make`` and a rule in
``run.pick_backend``. tests/test_wind_contract.py checks the methods; validation.py and the agreement test in
tests/test_wind.py check that it computes the same wind.
"""
from __future__ import annotations

from typing import Protocol

import numpy as np

from . import backend_cl, backend_numba, lattice as L


class Backend(Protocol):
    """A lattice of cells (``lattice.Setup``) that steps in time. Cells are addressed by flat index x + nx (y + ny z);
    velocities are in lattice units along and across the wind."""
    kind: str
    steps: int                                                              # done so far

    @property
    def label(self) -> str: ...                                             # shown to the user

    def init_equilibrium(self) -> None: ...                                 # start from the approach flow

    def set_inlet(self, uin: np.ndarray) -> None: ...

    def step(self, count: int = 1) -> None: ...

    def sync(self) -> None: ...                                             # wait until the steps are really done

    def sample(self, idx: np.ndarray, name: str = "_") -> np.ndarray: ...   # velocity now

    def accumulate(self, idx: np.ndarray, name: str) -> None: ...           # add to the named sum: velocity, |u|^2

    def read_accumulated(self, name: str) -> tuple[np.ndarray, int]: ...    # that sum and its number of samples

    def reset_accumulated(self, name: str) -> None: ...

    def populations(self) -> np.ndarray: ...

    def close(self) -> None: ...


def make(kind: str, setup: L.Setup, device: dict | None = None) -> Backend:
    if kind == "opencl":
        return backend_cl.OpenCLBackend(setup, device)
    if kind == "numba":
        return backend_numba.NumbaBackend(setup)
    raise ValueError(f"No wind solver called {kind!r}")
