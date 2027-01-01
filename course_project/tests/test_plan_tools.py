"""Exercise real SCA, with external inference disabled unless simulated explicitly."""
from copy import deepcopy
import math

import pytest
from starlette.testclient import TestClient

from course_project import backend, planning, plan_runner
from course_project.config import Settings
from course_project.plan_tools import compile_design

PLATE = "创建 160×100×12 mm 底板，四角各开直径 8 mm 通孔，孔心距相邻边 15 mm"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("Unexpected network call")
    monkeypatch.setattr(planning.httpx, "post", reject)


@pytest.fixture
def client(tmp_path):
    with TestClient(backend.create_app(Settings(ai_mode="real", cad_mode="real", output_dir=tmp_path))) as c:
        yield c


def ask(prompt, previous=None):
    return planning.plan(planning.PlanRequest(prompt=prompt, previous=previous))


@pytest.mark.parametrize("prompt, size", [
    ("请帮我创建一块长20厘米、宽0.12米、厚1.5厘米的矩形板。", [200, 120, 15]),
    ("矩形板，尺寸为L=200、W=120、T=15", [200, 120, 15]),
    ("BOX 1.5in x 25.4mm x 0.2cm", [38.1, 25.4, 2]),
    ("长方体 １２×８×１ 厘米", [120, 80, 10]),
])
def test_local_units(prompt, size):
    result = ask(prompt)
    assert result["engine"] == "local" and result["usage"]["attempts"] == 0
    assert list(result["program"]["size"]) == size


def test_recover_conflicting_height():
    first = ask("底板长100宽80厚8厚9")
    assert first["status"] == "clarify" and not first["program"]
    assert "height" not in first["design"]["features"][0]["dimensions"]
    assert ask("1cm", first["design"])["spec"]["parameters"]["height"] == 10


def test_missing_multiple_conditions_and_revision():
    first = ask("矩形板长180宽90，四角各开直径10通孔")
    assert len(first["design"]["questions"]) == 2
    second = ask("厚度12", first["design"])
    assert not second["program"]
    third = ask("边距20", second["design"])
    assert len(third["program"]["holes"]) == 4


def test_edit_does_not_mutate_other_features():
    original = ask(PLATE)
    first = ask("增加中心直径20通孔", original["design"])
    second = ask("四角孔径改为1cm", first["design"])
    third = ask("厚度改为16，其他保持不变", second["design"])
    last = ask("删除中心孔", third["design"])
    assert len(first["program"]["holes"]) == 5
    assert [h["diameter"] for h in third["program"]["holes"]] == [10]*4 + [20]
    assert len(last["program"]["holes"]) == 4
    assert all(h["depth"] == 16 for h in last["program"]["holes"])
    assert original["program"]["holes"][0]["diameter"] == 8
    assert any("height" in change for change in third["changes"])


def test_conflicting_geometry_recover(client):
    original = ask(PLATE)
    bad = ask("边距改为4", original["design"])
    assert bad["status"] == "clarify" and bad["program"] is None
    assert client.post("/api/v1/plan/build", json=bad["design"]).status_code == 422
    bad["design"]["questions"] = []
    assert client.post("/api/v1/plan/build", json=bad["design"]).status_code == 422
    assert ask("边距改为16", bad["design"])["program"]


def test_ambiguous_edit_requires_choice():
    before = ask("增加中心直径20通孔", ask(PLATE)["design"])
    ambiguous = ask("孔径改为12", before["design"])
    assert ambiguous["status"] == "clarify" and not ambiguous["program"]
    assert ambiguous["design"]["features"] == before["design"]["features"]
    final = ask("中心孔径改为12", ambiguous["design"])
    assert [h["diameter"] for h in final["program"]["holes"]] == [8]*4 + [12]


def test_contradictory_prompt_and_unmodelled_slot(monkeypatch):
    for prompt in ("四角开通孔，同时这些孔深度5mm为盲孔", "在板上开四角孔并增加一条槽"):
        partial = planning.Design(**ask(PLATE)["design"])
        monkeypatch.setattr(planning, "infer", lambda _: (partial, {}))
        assert ask(prompt)["status"] == "clarify"


@pytest.mark.parametrize("bad", ["底板160×100×0", "长方体1×2×10001", "底板长1宽-6厚5"])
def test_invalid_sizes(bad):
    assert ask(bad)["status"] == "clarify"


def test_provider_omission_cannot_erase_holes(monkeypatch):
    original = ask(PLATE)["design"]
    partial = planning.Design(**ask("底板160×100×15")["design"])
    monkeypatch.setattr(planning, "infer", lambda _: (partial, {}))
    r = ask("把材料改为铝，其余不变", original)
    assert r["design"]["features"] == original["features"]
    assert r["status"] == "clarify" and not r["program"]
    assert ask("做一块带安装孔的矩形板")["status"] == "clarify"


@pytest.mark.parametrize("prompt", ["底板160×100×12，四角倒角2", "底板120×60×10，中心开槽",
                                    "底板10cm×5×2", "矩形板100×80×10，增加加强筋"])
def test_unconsumed_constraints_never_take_local_shortcut(prompt):
    assert planning.local_design(planning.PlanRequest(prompt=prompt)) is None


def test_rebuild_real_step_and_detect_wrong_locations(client, tmp_path):
    r = client.post("/api/v1/plan", json={"prompt": PLATE}).json()
    assert r["spec"] is None and r["program"]
    result = client.post("/api/v1/plan/build", json=r["design"]).json()
    m = result["measurement"]
    assert m["size_mm"] == [160, 100, 12] and m["solids"] == 1
    assert m["holes_xy_d_zmin_zmax"][0] == [-65, -35, 8, 0, 12]
    assert m["volume_mm3"] == pytest.approx((160*100 - 4*math.pi*16)*12)
    for url in result["files"].values():
        assert client.get(url).status_code == 200
    design = planning.Design.model_validate(client.get(result["files"]["design"]).json())
    assert plan_runner.execute(design, tmp_path)["measurement"] == m
    wrong = deepcopy(design)
    wrong.features[1].dimensions.update(edge_x=16)
    with pytest.raises(ValueError, match="placement"):
        plan_runner.inspect_step(tmp_path / result["model_id"] / "model.step", compile_design(wrong))


def test_blind_hole_depth_tracks_top():
    design = ask(PLATE)["design"]
    cut = design["features"][1]
    cut["position"] = "corners:blind"
    cut["dimensions"]["depth"] = 5
    assert not ask("厚度改为4", design)["program"]
    assert ask("厚度改为20", design)["program"]["holes"][0]["depth"] == 5


def test_circular_pattern_and_center(client):
    design = dict(questions=[], features=[
        dict(name="法兰", source="image", operation="cylinder", position="origin",
             dimensions=dict(diameter=100, height=12)),
        dict(name="内孔", source="image", operation="cut", position="center:through",
             dimensions=dict(diameter=30)),
        dict(name="螺栓孔", source="text", operation="cut", position="ring:blind",
             dimensions=dict(diameter=8, count=6, depth=5, pcd=74, angle=0)),
    ])
    result = client.post("/api/v1/plan/build", json=design).json()
    holes = result["measurement"]["holes_xy_d_zmin_zmax"]
    assert len(holes) == 7 and holes[1] == [37, 0, 8, 7, 12]
    for bad in (dict(count=2.5), dict(pcd=25), dict(depth=12), dict(count=33)):
        changed = deepcopy(design)
        changed["features"][2]["dimensions"].update(bad)
        assert client.post("/api/v1/plan/build", json=changed).status_code == 422


def test_no_mock_or_unplanned_geometry(client):
    design = ask(PLATE)["design"]
    with TestClient(backend.create_app(Settings())) as mock:
        assert mock.post("/api/v1/plan/build", json=design).status_code == 503
    design["features"][1]["position"] = "side:blind"
    assert client.post("/api/v1/plan/build", json=design).status_code == 422
    assert client.post("/api/v1/plan/build", json={"program": {}}).status_code == 422
