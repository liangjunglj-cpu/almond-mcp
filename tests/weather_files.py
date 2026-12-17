"""Real weather files for the tests: fetched, checked against a SHA-256, never redistributed.

The NREL TMY3 files are free to download, but no licence text that allows shipping them in this repository
was found, so they are not part of it. ``fetch`` looks in ``ALMOND_TEST_WEATHER`` (default: a folder in the
system's temporary directory), then downloads. Offline, or with ``ALMOND_TEST_OFFLINE=1``, the test is
skipped; ``ALMOND_TEST_REQUIRE_WEATHER=1`` turns that skip into a failure (use it before a release). A file
with the wrong checksum always fails."""
from __future__ import annotations

import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path

import pytest

FILES = {
    "denver_tmy3": (           # the weather of the ASHRAE 140 / BESTEST building fabric cases
        "USA_CO_Denver.Intl.AP.725650_TMY3.epw",
        "https://energyplus-weather.s3.amazonaws.com/north_and_central_america_wmo_region_4/USA/CO/"
        "USA_CO_Denver.Intl.AP.725650_TMY3/USA_CO_Denver.Intl.AP.725650_TMY3.epw",
        "434a76232cbfb4cf57dcb9b6e3329534aa5c0cd95c1d2d343bd18d06c0a6d860"),
}


def fetch(key: str) -> Path:
    name, url, sha = FILES[key]
    folder = Path(os.environ.get("ALMOND_TEST_WEATHER") or Path(tempfile.gettempdir()) / "almond-test-weather")
    path = folder / name
    if not path.is_file():
        try:
            if os.environ.get("ALMOND_TEST_OFFLINE") == "1":
                raise OSError("ALMOND_TEST_OFFLINE=1")
            with urllib.request.urlopen(url, timeout=30) as r:             # noqa: S310 (fixed https address)
                raw = r.read(4_000_000)
        except OSError as e:
            message = f"{name} is not available ({e})"
            if os.environ.get("ALMOND_TEST_REQUIRE_WEATHER") == "1":
                pytest.fail(message)
            pytest.skip(message)
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f".{os.getpid()}.part")
        part.write_bytes(raw)
        part.replace(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        pytest.fail(f"{path} does not have the expected SHA-256: delete it and check the source")
    return path
