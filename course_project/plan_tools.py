"""Compile a small, explicit subset of design constraints to SCA calls.

Noncanonical plans remain available for downstream planners. Never approximate an
unsupported feature by cutting it out of the feature list.
"""
from itertools import combinations, product
from math import cos, sin, tau, radians, hypot

from .contracts import Contract


class Drill(Contract):
    x: float
    y: float
    diameter: float
    depth: float
    through: bool


class Program(Contract):
    base: str
    size: tuple[float, float, float]
    holes: list[Drill]


class Clarify(ValueError):
    """The family is supported but one of its constraints is unsatisfied."""


def centers(layout, d, length, width):
    if layout == "center":
        return [(0, 0)]
    if layout == "corners":
        if "edge_x" not in d or "edge_y" not in d:
            raise Clarify("请补充孔心到相邻两边的 X 和 Y 边距。")
        a, b = length / 2 - d["edge_x"], width / 2 - d["edge_y"]
        if min(a, b) <= 0:
            raise Clarify("四角孔边距必须小于对应边长的一半。")
        return list(product((-a, a), (-b, b)))
    if layout == "ring":
        count = d.get("count", 0)
        if not 2 <= count <= 32 or count != int(count) or d.get("pcd", 0) <= 0:
            raise Clarify("请确认分度圆直径及均布孔数（2 到 32 个）。")
        if "angle" not in d:
            raise Clarify("首孔相对 +X 轴的逆时针角度是多少？")
        start, r = radians(d["angle"]), d["pcd"] / 2
        return [(r * cos(start + tau*i/count), r * sin(start + tau*i/count))
                for i in range(int(count))]


def compile_design(design):
    """Return None for a plan requiring another executor, raise for a conflict."""
    if design.questions or not design.features:
        return None
    base, *cuts = design.features
    if base.operation not in ("box", "cylinder") or base.position != "origin":
        return None
    rectangular = base.operation == "box"
    d = base.dimensions
    keys = {"length", "width", "height"} if rectangular else {"diameter", "height"}
    if set(d) != keys:
        return None
    if any(not 0.01 <= n <= 10000 for n in d.values()):
        raise Clarify("主体尺寸超出规划工具范围，请确认各边均在 0.01 到 10000 mm 内。")
    length = d["length"] if rectangular else d["diameter"]
    width = d["width"] if rectangular else d["diameter"]
    height = d["height"]
    holes = []
    for f in cuts:
        layout, _, kind = f.position.partition(":")
        args = {"center": set(), "corners": {"edge_x", "edge_y"}, "ring": {"pcd", "angle"}}
        if (f.operation != "cut" or layout not in args or kind not in ("through", "blind")
                or (layout == "corners" and not rectangular)):
            return None
        d = f.dimensions
        if d.keys() - args[layout] - {"diameter", "count", "depth"}:
            return None
        through = kind == "through"
        depth = d.get("depth", height)
        if through and depth != height:
            raise Clarify(f"{f.name} 的孔深与贯穿要求冲突，请确认通孔或盲孔。")
        if not through and not 0.01 <= depth < height:
            raise Clarify(f"{f.name} 从顶面向下的盲孔深度是多少？必须小于主体厚度。")
        diameter = d.get("diameter", 0)
        if diameter < 0.01:
            raise Clarify(f"请确认 {f.name} 的直径（至少 0.01 mm）。")
        points = centers(layout, d, length, width)
        if d.get("count", len(points)) != len(points):
            raise Clarify(f"{f.name} 的孔数与布局不一致，请确认。")
        if len(holes) + len(points) > 32:
            return None
        for x, y in points:
            clearance = (min(length/2 - abs(x), width/2 - abs(y)) if rectangular
                         else length/2 - hypot(x, y))
            if clearance <= diameter/2:
                raise Clarify(f"{f.name} 接触或越过外轮廓，请减小直径或调整孔位。")
            holes.append(Drill(x=x, y=y, diameter=diameter, depth=depth, through=through))
    for a, b in combinations(holes, 2):
        if hypot(a.x - b.x, a.y - b.y) <= (a.diameter + b.diameter)/2:
            raise Clarify("孔之间相交或相切，请调整孔距、数量或直径。")
    return Program(base=base.operation, size=(length, width, height), holes=holes)
