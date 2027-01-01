"""Rebuild a confirmed planning JSON without an API key or generated Python."""
import argparse
import json
import math
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

from .cad import _kernel_lock
from .plan_tools import compile_design, Clarify
from .planning import Design


def bounds(shape):
    from simplecadapi._cpp.occt.BRepBndLib import BRepBndLib
    from simplecadapi._cpp.occt.Bnd import Bnd_Box

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box)
    return box.Get()


def inspect_step(path, program):
    """Read actual STEP geometry. Measure each cylindrical wall, not just the box."""
    from simplecadapi._cpp.occt.BRepAdaptor import BRepAdaptor_Surface
    from simplecadapi._cpp.occt.BRepCheck import BRepCheck_Analyzer
    from simplecadapi._cpp.occt.BRepGProp import BRepGProp
    from simplecadapi._cpp.occt.GeomAbs import GeomAbs_Cylinder
    from simplecadapi._cpp.occt.GProp import GProp_GProps
    from simplecadapi._cpp.occt.STEPControl import STEPControl_Reader
    from simplecadapi._cpp.occt.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from simplecadapi._cpp.occt.TopExp import TopExp_Explorer
    from simplecadapi._cpp.occt.TopoDS import TopoDS

    def parts(shape, kind):
        explorer = TopExp_Explorer(shape, kind)
        while explorer.More():
            yield explorer.Current()
            explorer.Next()

    reader = STEPControl_Reader()
    reader.ReadFile(str(path))
    if not reader.TransferRoots():
        raise ValueError("STEP transfer failed")
    solid = reader.OneShape()
    if len(list(parts(solid, TopAbs_SOLID))) != 1 or not BRepCheck_Analyzer(solid).IsValid():
        raise ValueError("Invalid or fragmented STEP")
    box = bounds(solid)
    size = [box[i+3] - box[i] for i in range(3)]
    length, width, height = program.size
    if math.dist(size, program.size) > 0.001:
        raise ValueError("Unexpected extents")
    area = length * width if program.base == "box" else math.pi * (length / 2)**2
    target = area * height - sum(math.pi * (h.diameter / 2)**2 * h.depth for h in program.holes)
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid, props)
    if not math.isclose(props.Mass(), target, rel_tol=1e-6, abs_tol=1e-7):
        raise ValueError("Unexpected volume")

    walls = []
    for part in parts(solid, TopAbs_FACE):
        face = TopoDS.Face_s(part)
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Cylinder:
            cylinder = surface.Cylinder()
            center = cylinder.Location()
            extents = bounds(face)
            walls.append((center.X(), center.Y(), cylinder.Radius()*2, extents[2], extents[5]))
    expected = [(h.x, h.y, h.diameter, height-h.depth, height) for h in program.holes]
    if program.base == "cylinder":
        expected.append((0, 0, length, 0, height))
    if len(expected) != len(walls):
        raise ValueError("Unexpected wall count")
    measured = []
    for goal in expected:
        wall = min(walls, key=lambda w: math.dist(w, goal))
        if math.dist(wall, goal) > 0.001:
            raise ValueError("Unexpected wall placement")
        measured.append([round(n, 5) for n in wall])
        walls.remove(wall)
    return dict(size_mm=[round(n, 5) for n in size], volume_mm3=round(props.Mass(), 6),
                holes_xy_d_zmin_zmax=measured[:len(program.holes)], valid=True, solids=1)


def execute(design, output_dir):
    # Never accept coordinates, instructions or a previously compiled program from the client.
    from .planning import review
    review(design)
    program = compile_design(design)
    if not program:
        raise Clarify("设计仍需确认或包含未支持的操作。")
    import simplecadapi as sca
    from simplecadapi.kernel.ocp_export import export_step_shapes, export_stl_shape

    model_id = str(uuid4())
    folder = output_dir / model_id
    folder.mkdir(parents=True)
    x, y, z = program.size
    with _kernel_lock:
        if program.base == "box":
            solid = sca.make_box_rsolid(x, y, z)
            calls = [dict(tool="make_box_rsolid", args=[x, y, z])]
        else:
            solid = sca.make_cylinder_rsolid(x/2, z)
            calls = [dict(tool="make_cylinder_rsolid", args=[x/2, z])]
        for hole in program.holes:
            bottom = -1 if hole.through else z - hole.depth
            args = [hole.diameter/2, z-bottom+1, (hole.x, hole.y, bottom)]
            cutter = sca.make_cylinder_rsolid(*args)
            solid = sca.cut_rsolid(solid, cutter, skip_non_intersecting=False)
            calls.extend([dict(tool="make_cylinder_rsolid", args=args), dict(tool="cut_rsolid")])
        step = folder / "model.step"
        export_step_shapes([solid.wrapped], str(step))
        measurement = inspect_step(step, program)
        export_stl_shape(solid.wrapped, str(folder / "model.stl"))
    report = dict(model_id=model_id, sca_version=version("simplecadapi"), calls=calls,
                  measurement=measurement)
    (folder / "design.json").write_text(design.model_dump_json(indent=2), encoding="utf-8")
    (folder / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("design", type=Path)
    parser.add_argument("--output", type=Path, default=Path("course_project/outputs"))
    args = parser.parse_args()
    result = execute(Design.model_validate_json(args.design.read_bytes()), args.output)
    print(args.output / result["model_id"], result["measurement"])
