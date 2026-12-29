"""Linear pre-processing engine: full-size optional astro prep in its own subprocess.

Job JSON: {"fits", "output", "settings", "measurements"}.
Writes `prepped.tif` (16-bit) and `prepped.fits` (32-bit float) beside the linear stack.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from collections.abc import Callable
from pathlib import Path

import numpy as np

from simplestax.finish import Measurements
from simplestax.linear_prep import LinearPrepSettings, apply_linear_prep
from simplestax.output import read_fits, write_fits, write_tiff16

Emit = Callable[[dict], None]


def run(job: dict, emit: Emit) -> dict:
    out = Path(job["output"])
    out.mkdir(parents=True, exist_ok=True)
    settings = LinearPrepSettings.from_dict(job["settings"])
    measurements = Measurements.from_dict(job["measurements"])

    def progress(fraction: float, message: str) -> None:
        emit({"progress": round(0.10 + 0.60 * fraction, 4), "message": message})

    emit({"progress": 0.0, "message": "reading the linear stack"})
    rgb = np.array(read_fits(Path(job["fits"])), np.float32)
    prepped = apply_linear_prep(rgb, settings, measurements, progress=progress)
    del rgb
    tiff_path, fits_path = out / "prepped.tif", out / "prepped.fits"
    tiff_tmp, fits_tmp = out / ".prepped.tif.tmp", out / ".prepped.fits.tmp"
    json_tmp = out / ".prepped.json.tmp"
    try:
        emit({"progress": 0.78, "message": "writing prepped.tif (16-bit)"})
        write_tiff16(tiff_tmp, prepped, 1.0)
        emit({"progress": 0.90, "message": "writing prepped.fits (32-bit)"})
        write_fits(fits_tmp, prepped)
        json_tmp.write_text(json.dumps({"settings": settings.to_dict()}, indent=2))
        os.replace(tiff_tmp, tiff_path)
        os.replace(fits_tmp, fits_path)
        os.replace(json_tmp, out / "prepped.json")
    except BaseException:
        for tmp in (tiff_tmp, fits_tmp, json_tmp):
            tmp.unlink(missing_ok=True)
        raise
    emit({"progress": 1.0, "message": "done"})
    return {"tiff": str(tiff_path), "fits": str(fits_path)}


def main(argv: list[str]) -> int:
    def emit(message: dict) -> None:
        print(json.dumps(message), flush=True)

    if len(argv) != 1:
        print("usage: simplestax --engine linear-prep JOB.json", file=sys.stderr)
        return 2
    try:
        emit({"result": run(json.loads(Path(argv[0]).read_text()), emit)})
    except (OSError, ValueError, KeyError) as error:
        emit({"error": f"{type(error).__name__}: {error}"})
        return 1
    except Exception as error:
        traceback.print_exc()
        emit({"error": f"{type(error).__name__}: {error}"})
        return 1
    return 0
