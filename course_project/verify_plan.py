"""Opt-in live test. Two paid vision requests plus at most one retry each."""
import argparse
import base64
import io
from tempfile import TemporaryDirectory
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from starlette.testclient import TestClient
from simplecadapi._cpp.occt.STEPControl import STEPControl_Reader
from simplecadapi._cpp.occt.BRepBndLib import BRepBndLib
from simplecadapi._cpp.occt.Bnd import Bnd_Box

from .backend import create_app, Settings


CASES = ((120, 8), (160, 12))


def drilled_drawing(length, diameter):
    """Generate a dimensioned test fixture; the prompt contains no hole data."""
    im = Image.new("RGB", (1000, 600), "white")
    dr = ImageDraw.Draw(im)
    font = ImageFont.truetype("arial.ttf", 32)
    scale = 5
    left, top = 120, 95
    right, bottom = left + length * scale, top + 80 * scale
    dr.rectangle((left, top, right, bottom), outline="black", width=3)
    for x in (left + 75, right - 75):
        for y in (top + 75, bottom - 75):
            r = diameter * scale / 2
            dr.ellipse((x-r, y-r, x+r, y+r), outline="black", width=3)
            dr.line((x-r-10, y, x+r+10, y), fill="black")
            dr.line((x, y-r-10, x, y+r+10), fill="black")
    for pos, text in [(((left+right)//2, 42), f"{length} mm"), ((60, 290), "80"),
                      (((left+right)//2, 265), f"4 x Ø{diameter} THRU"),
                      (((left+right)//2, 318), "15 mm FROM EACH EDGE"),
                      (((left+right)//2, 545), "THICKNESS 8 mm")]:
        dr.text(pos, text, anchor="mm", font=font, fill="black")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def measure(path):
    reader = STEPControl_Reader()
    reader.ReadFile(str(path))
    assert reader.TransferRoots()
    bb = Bnd_Box()
    BRepBndLib.AddOptimal_s(reader.OneShape(), bb)
    bounds = bb.Get()
    return tuple(round(bounds[i + 3] - bounds[i], 4) for i in range(3))


def verify(out):
    with TestClient(create_app(Settings(ai_mode="real", cad_mode="real", output_dir=out))) as client:
        for length, diameter in CASES:
            result = client.post("/api/v1/plan", json={"prompt": "按图建模，只把板厚改为10mm，其他以标注为准。",
                                                     "image": drilled_drawing(length, diameter)}).json()
            print(result)
            assert result["program"] and not result["design"]["questions"]
            model = client.post("/api/v1/plan/build", json=result["design"]).json()
            dims = measure(out / model["model_id"] / "model.step")
            print("STEP mm", dims)
            assert dims == (length, 80, 10)
            holes = model["measurement"]["holes_xy_d_zmin_zmax"]
            print("STEP holes", holes)
            assert len(holes) == 4
            assert sorted(holes) == [[x, y, diameter, 0, 10] for x in (15-length/2, length/2-15)
                                     for y in (-25, 25)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", type=Path, help="Only write the two PNG inputs, no API calls")
    options = parser.parse_args()
    if options.fixtures:
        options.fixtures.mkdir(parents=True, exist_ok=True)
        for i, case in enumerate(CASES, 1):
            data = drilled_drawing(*case).split(",", 1)[1]
            (options.fixtures / f"plate-{i}.png").write_bytes(base64.b64decode(data))
    else:
        with TemporaryDirectory() as tmp:
            verify(Path(tmp))
