"""Opt-in live test. Uses two paid vision requests plus at most one retry each."""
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


def drawing(length):
    im = Image.new("RGB", (800, 440), "white")
    dr = ImageDraw.Draw(im)
    dr.rectangle((100, 90, 100 + 4 * length, 330), outline="black", width=3)
    font = ImageFont.truetype("arial.ttf", 32)
    for pt, label in [((70 + 2 * length, 38), f"{length} mm"), ((10, 180), "60"),
                      ((180, 360), "Thickness 8 mm")]:
        dr.text(pt, label, font=font, fill="black")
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
        for length in (120, 160):
            result = client.post("/api/v1/plan", json={"prompt": "按图生成矩形板，单位mm",
                                                     "image": drawing(length)}).json()
            print(result)
            assert result["status"] == "ready"
            model = client.post("/api/v1/rebuild", json=result["spec"]).json()
            dims = measure(out / model["model_id"] / "model.step")
            print("STEP mm", dims)
            assert dims == (length, 60, 8)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        verify(Path(tmp))
