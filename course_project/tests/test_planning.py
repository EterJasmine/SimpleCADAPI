import httpx
import pytest
from starlette.testclient import TestClient

from course_project import backend, planning
from course_project.config import Settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only")
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("unexpected network access"))
    with TestClient(backend.create_app(Settings(ai_mode="real", cad_mode="real", output_dir=tmp_path))) as c:
        yield c


def test_local_plan_to_real_cad(client):
    assert client.get("/plan").status_code == 200
    body = {"prompt": "矩形板 12×6×0.8 cm"}
    plan = client.post("/api/v1/plan", json=body).json()
    assert plan["spec"]["parameters"] == dict(length=120, width=60, height=8)
    assert plan["usage"]["prompt_tokens"] == 0
    result = client.post("/api/v1/generate", json=body).json()
    assert result["parameters"] == plan["spec"]["parameters"]
    assert b"ISO-10303-21" in client.get(result["files"]["step"]).content


@pytest.mark.parametrize("image", ["http://localhost/x", "data:image/png;base64,AA=="])
def test_invalid_image(client, image):
    assert client.post("/api/v1/plan", json=dict(prompt="图", image=image)).status_code == 422


def test_clarify_then_modify(client, monkeypatch):
    def infer(req):
        dims = dict(length=80, width=40)
        if req.previous:
            assert req.previous.features[0].dimensions == dims
            dims.update(height=6)
        f = planning.Feature(name="板", dimensions=dims, operation="box", source="text", position="origin")
        return planning.Design(features=[f], questions=[]), {}
    monkeypatch.setattr(planning, "infer", infer)
    first = client.post("/api/v1/plan", json=dict(prompt="长80宽40的板")).json()
    assert first["status"] == "clarify" and not first["spec"]
    second = client.post("/api/v1/plan", json=dict(prompt="厚6", previous=first["design"])).json()
    assert second["spec"]["parameters"]["height"] == 6


def test_never_drop_holes(client, monkeypatch):
    box = planning.Feature(name="板", operation="box", position="origin", source="image",
                           dimensions=dict(length=80, width=40, height=10))
    hole = planning.Feature(name="孔", operation="cut", position="顶面中心贯穿", source="text",
                            dimensions=dict(diameter=5))
    monkeypatch.setattr(planning, "infer", lambda req: (planning.Design(features=[box, hole], questions=[]), {}))
    body = dict(prompt="开孔")
    result = client.post("/api/v1/plan", json=body).json()
    assert result["status"] == "planned" and result["spec"] is None
    assert client.post("/api/v1/generate", json=body).json()["error"]["code"] == "PLAN_ONLY"


def test_bad_output_bounded(client, monkeypatch):
    calls = []
    def invalid(url, **kwargs):
        calls.append(url)
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": []})
    monkeypatch.setattr(httpx, "post", invalid)
    response = client.post("/api/v1/plan", json=dict(prompt="厚5"))
    assert len(calls) == 2 and response.status_code == 502
    assert "test-only" not in response.text
