"""Run from a repository root, with the target course_project on PYTHONPATH.

Example: python -m course_project.benchmark_plan
Older revisions may make paid requests. Never invoke this from normal tests.
"""
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import time

from course_project.cad import generate_model
from course_project.contracts import ModelSpec
from course_project.planning import PlanRequest, plan
from course_project.verify_plan import measure


def benchmark():
    durations = []
    with TemporaryDirectory() as tmp:
        for _ in range(3):
            start = time.perf_counter()
            result = plan(PlanRequest(prompt="创建一块长186mm、宽114mm、厚17mm的底板。"))
            model = generate_model(ModelSpec.model_validate(result["spec"]), Path(tmp))
            dims = measure(model.files.step)
            if dims != (186, 114, 17):
                raise ValueError(f"Unexpected STEP dimensions {dims}")
            durations.append(round((time.perf_counter() - start) * 1000))
            print(result["engine"], result["usage"], durations[-1], "ms", dims)
    print("Median (ms)", median(durations))


if __name__ == "__main__":
    benchmark()
