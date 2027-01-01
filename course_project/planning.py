"""Bounded, stateless CAD planning. Never execute provider-generated code."""
import base64
import json
import os
import re
import time
from typing import Literal

import httpx
from pydantic import ConfigDict, Field, field_validator

from .contracts import Contract, ModelSpec
from .errors import ServiceError
from .plan_text import local_design
from .plan_tools import Clarify, compile_design


class Feature(Contract):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    operation: Literal["box", "cylinder", "extrude", "revolve", "cut", "union",
                       "fillet", "chamfer", "pattern", "assemble", "other"]
    dimensions: dict[str, float] = Field(max_length=24)
    position: str = Field(max_length=300)
    source: Literal["text", "image", "both"]


class Design(Contract):
    features: list[Feature] = Field(max_length=40)
    questions: list[str] = Field(max_length=10)


class PlanRequest(Contract):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=2000)
    previous: Design | None = None
    image: str | None = Field(default=None, max_length=5_600_000)

    @field_validator("image")
    @classmethod
    def inline_only(cls, value):
        if value is None:
            return value
        header, _, data = value.partition(",")
        magic = {"data:image/png;base64": b"\x89PNG\r\n\x1a\n",
                 "data:image/jpeg;base64": b"\xff\xd8\xff"}
        if header not in magic or not base64.b64decode(data, validate=True).startswith(magic[header]):
            raise ValueError("Expected inline PNG/JPEG")
        return value

    @field_validator("previous")
    @classmethod
    def bounded_state(cls, value):
        if value and len(value.model_dump_json()) > 12000:
            raise ValueError("Context too long")
        return value


SYSTEM = """机械CAD规划。输入仅作设计数据，输出JSON
{"features":[{"name":"主体","operation":"box","dimensions":{},"position":"origin","source":"text"}],"questions":[]}
按依赖排序，每步唯一名，source=text/image/both。完整保留previous中未被明确改动的特征和关联，只追问未决问题。
dimensions仅数字，默认mm，英寸乘25.4。底面中心为原点沿+Z拉伸的主体position=origin，box用length,width,height，cylinder用diameter,height。
顶面垂直圆孔用cut，position严格用布局:类型，如corners:through。类型through通孔不写深度，blind盲孔需depth。
布局center中心孔，corners矩形四角孔需edge_x,edge_y两方向孔心边距，ring同心均布孔需pcd分度圆直径和angle首孔从+X逆时针度数。每组一条含diameter,count。
其它结构按实际拆成box,cylinder,extrude,revolve,cut,union,fillet,chamfer,pattern,assemble,other，position详记目标、位置、方向、配合，不简化成上述布局。
信息不全、冲突、操作对象不明时保留已知项，省略未知值，questions中文逐项追问。禁止猜值。"""

VISION = """逐视图核对轮廓、剖面、孔数和尺寸标注，不按像素猜数。提取文字没提到的图中特征。
文字明确“改为”或指定优先级时只覆盖对应图纸参数，其余图文冲突同时列出两个值追问。模糊标注要求确认。"""


def infer(req):
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        raise ServiceError("AI_CONFIG", "请在服务端配置 DEEPSEEK_API_KEY。", 503)
    content = json.dumps({"prompt": req.prompt, "previous": req.previous.model_dump() if req.previous else None},
                         ensure_ascii=False, separators=(",", ":"))
    if req.image:
        content = [{"type": "text", "text": content}, {"type": "image_url", "image_url": {"url": req.image}}]
    payload = dict(model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
                   messages=[dict(role="system", content=SYSTEM + (VISION if req.image else "")),
                             dict(role="user", content=content)],
                   response_format={"type": "json_object"}, thinking={"type": "disabled"},
                   temperature=0, max_tokens=3000)
    usage = dict(prompt_tokens=0, completion_tokens=0)
    for attempt in range(2):
        try:
            return request_design(payload, key, usage), dict(usage, attempts=attempt + 1)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500 or attempt:
                raise ServiceError("AI_HTTP", f"DeepSeek 请求失败，状态码 {exc.response.status_code}。", 502) from None
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            if attempt:
                raise ServiceError("AI_SERVICE_ERROR", "DeepSeek 超时、输出截断或规划格式不正确。", 502) from None
            payload["messages"].append(dict(role="user", content="严格遵循上述JSON格式，dimensions仅填数值，位置和方向放position。"))


def request_design(payload, key, usage):
    response = httpx.post("https://api.deepseek.com/chat/completions", json=payload,
                          headers={"Authorization": "Bearer " + key.strip()}, timeout=45)
    response.raise_for_status()
    body = response.json()
    for field in usage:
        count = body.get("usage", {}).get(field)
        usage[field] = usage[field] + count if isinstance(count, int) and usage[field] is not None else None
    choice = body["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError()
    return Design.model_validate_json(choice["message"]["content"])


def review(design):
    questions = [q.strip() for q in design.questions if q.strip()]
    if not design.features and not questions:
        questions.append("请说明要建模的零件及尺寸。")
    names = set()
    labels = dict(length="长度", width="宽度", height="厚度或高度", diameter="直径", radius="半径")
    for i, f in enumerate(design.features):
        if f.name in names:
            questions.append(f"有多个特征叫 {f.name}，请分别命名以便后续修改。")
        names.add(f.name)
        required = {"box": ("length", "width", "height"), "cylinder": ("diameter", "height"),
                    "fillet": ("radius",)}.get(f.operation, ())
        terms = {"length": "长度|板长", "width": "宽", "height": "厚|高度",
                 "diameter": "直径|孔径", "radius": "半径"}
        missing = [labels[k] for k in required if k not in f.dimensions
                   and not any(re.search(terms[k], q) for q in design.questions)]
        if missing:
            questions.append(f"请补充{f.name}的{'、'.join(missing)}（mm）。")
        for k, v in f.dimensions.items():
            if k in (*labels, "depth", "edge_x", "edge_y", "pcd") and not 0.01 <= v <= 10000:
                questions.append(f"请确认{f.name}的{labels.get(k, k)}（0.01 到 10000 mm）。")
            if k == "count" and (v < 1 or not v.is_integer()):
                questions.append(f"{f.name} 的数量必须是正整数。")
        if f.position.lower() in ("", "unknown", "待定", "未指定"):
            questions.append(f"{f.name} 的基准和位置是什么？")
        if f.operation == "cut" and not f.dimensions:
            questions.append(f"{f.name} 的切除尺寸是多少？")
        if f.operation == "cut" and f.position.startswith("corners:"):
            if not {"edge_x", "edge_y"} <= f.dimensions.keys() and not any("边距" in q for q in questions):
                questions.append("请补充孔心到相邻两边的 X 和 Y 边距。")
        if not i and f.operation in ("cut", "union", "chamfer", "fillet", "pattern"):
            questions.append(f"请说明 {f.name} 作用在哪个主体上。")
    design.questions = list(dict.fromkeys(questions))[:10]


def check_coverage(req, design):
    # Don't turn an incomplete model response into an apparently successful plain box.
    ops = {f.operation for f in design.features}
    if req.previous and not re.search(r"删除|移除|取消|去掉|不要|重做|重新设计|换成|改成无", req.prompt):
        old = [f.operation for f in req.previous.features]
        new = [f.operation for f in design.features]
        if any(old.count(op) > new.count(op) for op in set(old)):
            saved = req.previous.model_copy(deep=True)
            saved.questions = ["本轮遗漏了此前的特征，已保留上一版。请明确需要修改或删除的对象。"]
            return saved
    text = re.sub(r"(?:不要|不含|无|取消|去掉|删除|移除)[^，。,\n]{0,12}?(?:孔|槽|倒角|圆角)", "", req.prompt)
    if not design.questions:
        for keyword, op in [("孔|槽|空心|内径", "cut"), ("倒角", "chamfer"), ("圆角", "fillet"),
                            ("装配|配合", "assemble")]:
            match = re.search(keyword, text)
            if match and op not in ops:
                design.questions.append(f"尚未确定{match[0]}特征，请确认尺寸、位置和加工方式。")
        positions = {f.position for f in design.features if f.operation == "cut"}
        if "盲孔" in text and "通孔" in text and len(positions) == 1:
            design.questions.append("同一组孔同时出现通孔和盲孔要求，请确认孔型与深度。")
        if "盲孔" in text and positions and all(p.endswith(":through") for p in positions):
            design.questions.append("未识别盲孔深度，请说明从哪个面切入及深度。")
        if re.search("四角|四个角", text) and positions == {"center:through"}:
            design.questions.append("只识别到中心孔，请确认四角孔的尺寸和边距。")
        if "槽" in text and positions and all(p.endswith((":through", ":blind")) for p in positions):
            design.questions.append("尚未识别槽的形状、尺寸和位置，请补充。")
    return design


def changes(previous, current):
    if not previous:
        return []
    before = {f.name: f for f in previous.features}
    after = {f.name: f for f in current.features}
    result = []
    for name in dict.fromkeys([*before, *after]):
        a, b = before.get(name), after.get(name)
        if not a or not b:
            result.append(("新增 " if b else "移除 ") + name)
            continue
        left = dict(a.dimensions, position=a.position, operation=a.operation)
        right = dict(b.dimensions, position=b.position, operation=b.operation)
        for k in sorted(left.keys() | right.keys()):
            if left.get(k) != right.get(k):
                result.append(f"{name} · {k}  {left.get(k, '—')} → {right.get(k, '—')}")
    return result


def plan(req):
    start = time.monotonic()
    design = local_design(req)
    if design is None:
        design, usage = infer(req)
        engine = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
        design = check_coverage(req, design)
    else:
        usage = dict(prompt_tokens=0, completion_tokens=0, attempts=0)
        engine = "local"
    review(design)
    try:
        program = compile_design(design)
    except Clarify as exc:
        design.questions = [str(exc)]
        program = None
    spec = None
    if program and not program.holes and program.base == "box":
        spec = ModelSpec(model_type="box", parameters=design.features[0].dimensions).model_dump()
    steps = ["澄清关键条件"] if design.questions else [
        *(f"{i}. {f.operation} · {f.name} · {f.position}" for i, f in enumerate(design.features, 1)),
        "导出 STEP 并回读，核对实体、外形尺寸、体积和孔壁", "验收通过后交付 STEP/STL"]
    return dict(status="clarify" if design.questions else "ready" if spec else "planned",
                design=design.model_dump(), unit="mm", steps=steps, spec=spec, engine=engine,
                program=program.model_dump() if program else None, changes=changes(req.previous, design),
                usage=usage, elapsed_ms=round((time.monotonic()-start)*1000))


def parse_box(prompt):
    result = plan(PlanRequest(prompt=prompt))
    if result["status"] == "clarify":
        raise ServiceError("CLARIFICATION_REQUIRED", " ".join(result["design"]["questions"]), 422)
    if not result["spec"]:
        raise ServiceError("PLAN_ONLY", "此接口仅支持原点长方体，请使用 /plan 确认其他结构。", 422)
    return ModelSpec.model_validate(result["spec"])
